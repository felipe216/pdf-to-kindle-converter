"""Fast, lossless native digital PDF extractor using PyMuPDF (fitz)."""

from __future__ import annotations

import io
import re
from collections import Counter
from pathlib import Path

import pymupdf
from PIL import Image

from pdf_to_kindle.extractors.base import DocumentExtractor
from pdf_to_kindle.models import (
    BBox,
    BlockRole,
    ExtractedDocument,
    PageData,
    TextBlock,
    TextSpan,
    TocEntry,
)

_PAGE_NUM_RE = re.compile(r"^[\s\-–—]*(\d{1,5}|[ivxlcdmIVXLCDM]{1,8})[\s\-–—]*$")
_FOOTNOTE_START_RE = re.compile(r"^\s*(?:\[(\d{1,4})\]|(\d{1,4})[.)]?)\s+\S")
_NUMERIC_MARKER_RE = re.compile(r"^\d{1,4}$")


def _is_bold(flags: int, font_name: str) -> bool:
    if flags & 16:
        return True
    lower = font_name.lower()
    return any(tok in lower for tok in ("bold", "black", "semibold", "demi", "heavy"))


def _is_italic(flags: int, font_name: str) -> bool:
    if flags & 2:
        return True
    lower = font_name.lower()
    return any(tok in lower for tok in ("italic", "oblique", "slant"))


def _detect_footnote_divider_y(page: pymupdf.Page) -> float | None:
    """Find a horizontal rule in the lower half of the page separating footnotes."""
    page_w = page.rect.width
    page_h = page.rect.height
    candidates: list[float] = []

    for drawing in page.get_drawings():
        rect = drawing.get("rect")
        if rect is None:
            continue
        width = rect.width
        height = rect.height
        # Thin horizontal line in lower 65% of page (not right at page edge)
        if (
            height <= 2.5
            and page_w * 0.08 <= width <= page_w * 0.92
            and page_h * 0.35 <= rect.y0 <= page_h * 0.90
        ):
            candidates.append(float(rect.y0))

    return min(candidates) if candidates else None


def _extract_cover_jpeg(page: pymupdf.Page) -> tuple[bytes, str] | tuple[None, None]:
    """Render page 1 to a Kindle-friendly JPEG cover image."""
    pix = page.get_pixmap(dpi=150, alpha=False)
    img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
    img.thumbnail((1200, 1800), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=85, optimize=True)
    return buf.getvalue(), "image/jpeg"


class PyMuPDFExtractor(DocumentExtractor):
    """Extracts exact native digital text spans and geometric layout roles."""

    name = "fast"

    def extract(
        self,
        pdf_path: Path,
        *,
        title: str | None = None,
        author: str | None = None,
        language: str = "pt-BR",
        extract_cover: bool = True,
    ) -> ExtractedDocument:
        doc = pymupdf.open(pdf_path)
        try:
            meta = doc.metadata or {}
            resolved_title = (title or meta.get("title") or pdf_path.stem).strip()
            resolved_author = (author or meta.get("author") or "Autor Desconhecido").strip()

            toc: list[TocEntry] = []
            for level, entry_title, page_num in doc.get_toc(simple=True):
                if page_num >= 1 and entry_title.strip():
                    toc.append(
                        TocEntry(level=level, title=entry_title.strip(), page_number=page_num)
                    )

            body_font_size, body_left_margin = self._estimate_body_metrics(doc)

            cover_bytes: bytes | None = None
            cover_media_type: str | None = None
            if extract_cover and doc.page_count > 0:
                cover_bytes, cover_media_type = _extract_cover_jpeg(doc[0])

            pages: list[PageData] = []
            for idx in range(doc.page_count):
                page = doc[idx]
                page_data = self._extract_page(
                    page,
                    page_number=idx + 1,
                    body_font_size=body_font_size,
                    body_left_margin=body_left_margin,
                )
                pages.append(page_data)

            return ExtractedDocument(
                title=resolved_title,
                author=resolved_author,
                language=language,
                page_count=doc.page_count,
                body_font_size=body_font_size,
                toc=toc,
                pages=pages,
                cover_bytes=cover_bytes,
                cover_media_type=cover_media_type,
            )
        finally:
            doc.close()

    def _estimate_body_metrics(self, doc: pymupdf.Document) -> tuple[float, float]:
        """Estimate dominant body font size and left text margin across pages."""
        font_counts: Counter[float] = Counter()
        left_margins: Counter[int] = Counter()

        sample_step = max(1, doc.page_count // 40)
        for idx in range(0, doc.page_count, sample_step):
            page = doc[idx]
            raw = page.get_text("dict", flags=pymupdf.TEXTFLAGS_TEXT)
            for block in raw.get("blocks", []):
                if block.get("type") != 0:
                    continue
                for line in block.get("lines", []):
                    x0 = round(line["bbox"][0] / 4) * 4
                    for span in line.get("spans", []):
                        text = span.get("text", "").strip()
                        if not text:
                            continue
                        size = round(float(span.get("size", 11.0)) * 2) / 2
                        font_counts[size] += len(text)
                        left_margins[x0] += len(text)

        body_size = font_counts.most_common(1)[0][0] if font_counts else 11.0
        body_left = float(left_margins.most_common(1)[0][0]) if left_margins else 72.0
        return body_size, body_left

    def _extract_page(
        self,
        page: pymupdf.Page,
        *,
        page_number: int,
        body_font_size: float,
        body_left_margin: float,
    ) -> PageData:
        page_w = float(page.rect.width)
        page_h = float(page.rect.height)
        divider_y = _detect_footnote_divider_y(page)

        raw = page.get_text("dict", flags=pymupdf.TEXTFLAGS_TEXT)
        blocks: list[TextBlock] = []

        for raw_block in raw.get("blocks", []):
            if raw_block.get("type") != 0:
                continue
            lines = raw_block.get("lines", [])
            if not lines:
                continue

            spans = self._extract_block_spans(lines)
            if not any(s.text.strip() for s in spans):
                continue

            bx0, by0, bx1, by1 = raw_block["bbox"]
            bbox = BBox(x0=bx0, y0=by0, x1=bx1, y1=by1)
            blocks.append(
                TextBlock(
                    page_number=page_number,
                    bbox=bbox,
                    role=BlockRole.BODY,
                    spans=spans,
                    line_count=len(lines),
                )
            )

        # Sort in natural top-to-bottom, left-to-right reading order
        blocks.sort(key=lambda b: (round(b.bbox.y0, 1), round(b.bbox.x0, 1)))

        self._classify_blocks_geometrically(
            blocks,
            page_h=page_h,
            divider_y=divider_y,
            body_font_size=body_font_size,
            body_left_margin=body_left_margin,
        )

        return PageData(
            page_number=page_number,
            width=page_w,
            height=page_h,
            blocks=blocks,
            footnote_divider_y=divider_y,
        )

    def _extract_block_spans(self, lines: list[dict]) -> list[TextSpan]:
        """Extract formatted spans from PyMuPDF lines, preserving superscripts."""
        spans: list[TextSpan] = []

        for line_idx, line in enumerate(lines):
            raw_spans = line.get("spans", [])
            if not raw_spans:
                continue

            # Line baseline & dominant font size for superscript detection
            non_empty = [s for s in raw_spans if s.get("text", "").strip()]
            if not non_empty:
                continue

            line_sizes = sorted(float(s["size"]) for s in non_empty)
            line_median_size = line_sizes[len(line_sizes) // 2]
            line_baseline_y = max(float(s["bbox"][3]) for s in non_empty)

            for raw_span in raw_spans:
                text = raw_span.get("text", "")
                if not text:
                    continue
                size = float(raw_span.get("size", line_median_size))
                flags = int(raw_span.get("flags", 0))
                font_name = str(raw_span.get("font", ""))
                span_bottom_y = float(raw_span["bbox"][3])

                # Dual superscript detection: explicit PDF flag OR smaller raised digit
                stripped = text.strip()
                is_raised = (line_baseline_y - span_bottom_y) >= line_median_size * 0.16
                is_smaller = size <= line_median_size * 0.85
                is_super = bool(flags & 1) or (
                    bool(_NUMERIC_MARKER_RE.match(stripped)) and is_smaller and is_raised
                )

                spans.append(
                    TextSpan(
                        text=text,
                        font_size=size,
                        bold=_is_bold(flags, font_name),
                        italic=_is_italic(flags, font_name),
                        superscript=is_super,
                        font_name=font_name,
                    )
                )

            if line_idx < len(lines) - 1:
                spans.append(TextSpan(text="\n", font_size=line_median_size))

        return spans

    def _classify_blocks_geometrically(
        self,
        blocks: list[TextBlock],
        *,
        page_h: float,
        divider_y: float | None,
        body_font_size: float,
        body_left_margin: float,
    ) -> None:
        """Assign BlockRole using typography, margins, and footnote divider geometry."""
        in_footnote_zone = False

        for block in blocks:
            text = block.plain_text
            avg_size = block.avg_font_size
            y0, y1 = block.bbox.y0, block.bbox.y1

            # 1. Running page header
            if y1 <= page_h * 0.095 and len(text) <= 120 and avg_size <= body_font_size * 1.05:
                block.role = BlockRole.PAGE_HEADER
                continue

            # 2. Running page footer / standalone page number
            if y0 >= page_h * 0.905 and (
                _PAGE_NUM_RE.match(text) or (len(text) <= 90 and block.line_count <= 2)
            ):
                block.role = BlockRole.PAGE_FOOTER
                continue

            # 3. Footnote zone: strictly below divider line OR smaller font in bottom region
            if divider_y is not None and y0 >= divider_y - 2.0:
                block.role = BlockRole.FOOTNOTE
                in_footnote_zone = True
                continue

            is_smaller_text = avg_size <= body_font_size * 0.89
            if in_footnote_zone and is_smaller_text:
                block.role = BlockRole.FOOTNOTE
                continue

            if y0 >= page_h * 0.58 and is_smaller_text and _FOOTNOTE_START_RE.match(text):
                block.role = BlockRole.FOOTNOTE
                in_footnote_zone = True
                continue

            # 4. Heading detection (larger font or bold standalone short block)
            if avg_size >= body_font_size * 1.18 and len(text) <= 180:
                block.role = BlockRole.HEADING
                block.heading_level = 1 if avg_size >= body_font_size * 1.35 else 2
                continue

            all_bold = all(s.bold for s in block.spans if s.text.strip())
            if all_bold and block.line_count <= 2 and len(text) <= 100 and not text.endswith("."):
                block.role = BlockRole.HEADING
                block.heading_level = 2
                continue

            # 5. Blockquote (indented significantly from left margin)
            if (
                block.bbox.x0 >= body_left_margin + 18.0
                and avg_size <= body_font_size * 0.98
                and block.line_count >= 2
            ):
                block.role = BlockRole.BLOCKQUOTE
                continue

            block.role = BlockRole.BODY
