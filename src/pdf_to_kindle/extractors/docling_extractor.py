"""Hybrid GPU extractor: Docling neural layout + PyMuPDF lossless native spans."""

from __future__ import annotations

from pathlib import Path

from pdf_to_kindle.extractors.base import DocumentExtractor
from pdf_to_kindle.extractors.pymupdf_extractor import PyMuPDFExtractor
from pdf_to_kindle.models import BBox, BlockRole, ExtractedDocument


def _map_docling_label(label_value: str) -> BlockRole | None:
    """Map Docling DocItemLabel string values to our domain BlockRole."""
    normalized = label_value.lower()
    mapping = {
        "footnote": BlockRole.FOOTNOTE,
        "page_header": BlockRole.PAGE_HEADER,
        "page_footer": BlockRole.PAGE_FOOTER,
        "title": BlockRole.HEADING,
        "section_header": BlockRole.HEADING,
        "caption": BlockRole.CAPTION,
        "text": BlockRole.BODY,
        "paragraph": BlockRole.BODY,
        "list_item": BlockRole.BODY,
    }
    return mapping.get(normalized)


def _docling_bbox_to_topleft(bbox_obj: object, page_height: float) -> BBox:
    """Convert Docling BoundingBox (BOTTOMLEFT or TOPLEFT) to PyMuPDF top-left BBox."""
    left = float(getattr(bbox_obj, "l", 0.0))
    right = float(getattr(bbox_obj, "r", 0.0))
    top = float(getattr(bbox_obj, "t", 0.0))
    bottom = float(getattr(bbox_obj, "b", 0.0))

    origin = str(getattr(bbox_obj, "coord_origin", "BOTTOMLEFT")).upper()
    if "BOTTOMLEFT" in origin:
        y0 = page_height - top
        y1 = page_height - bottom
    else:
        y0 = top
        y1 = bottom

    return BBox(x0=min(left, right), y0=min(y0, y1), x1=max(left, right), y1=max(y0, y1))


class DoclingHybridExtractor(DocumentExtractor):
    """Combines Docling neural layout segmentation (GPU) with PyMuPDF exact text spans.

    Why hybrid?
    - Docling's neural layout model excels at distinguishing footnotes, headers,
      footers, captions, and section titles even on tricky academic layouts.
    - PyMuPDF extracts 100% lossless native digital text with exact italics,
      bold, and superscript footnote markers (zero OCR hallucination).
    """

    name = "docling"

    def __init__(self, *, device: str = "auto") -> None:
        self._device = device
        self._pymupdf = PyMuPDFExtractor()

    def extract(
        self,
        pdf_path: Path,
        *,
        title: str | None = None,
        author: str | None = None,
        language: str = "pt-BR",
        extract_cover: bool = True,
    ) -> ExtractedDocument:
        # Step 1: Extract exact native text spans, TOC, cover, and divider hints
        extracted = self._pymupdf.extract(
            pdf_path,
            title=title,
            author=author,
            language=language,
            extract_cover=extract_cover,
        )

        # Step 2: Run Docling layout analysis on GPU (with OCR disabled for digital PDFs)
        layout_by_page = self._run_docling_layout(pdf_path, extracted)

        # Step 3: Reconcile Docling neural roles onto PyMuPDF native text blocks
        for page in extracted.pages:
            docling_items = layout_by_page.get(page.page_number, [])
            if not docling_items:
                continue

            for block in page.blocks:
                # Preserve strong geometric footnote divider signal
                if (
                    page.footnote_divider_y is not None
                    and block.bbox.y0 >= page.footnote_divider_y - 2.0
                    and block.role != BlockRole.PAGE_FOOTER
                ):
                    block.role = BlockRole.FOOTNOTE
                    continue

                best_role: BlockRole | None = None
                best_overlap = 0.0
                for d_bbox, d_role in docling_items:
                    overlap = block.bbox.overlap_ratio(d_bbox)
                    if overlap > best_overlap:
                        best_overlap = overlap
                        best_role = d_role

                if best_role is not None and best_overlap >= 0.35:
                    # Keep geometric BLOCKQUOTE if Docling only calls it generic BODY
                    if best_role == BlockRole.BODY and block.role == BlockRole.BLOCKQUOTE:
                        continue
                    block.role = best_role
                    if best_role == BlockRole.HEADING and block.heading_level == 0:
                        block.heading_level = (
                            1 if block.avg_font_size >= extracted.body_font_size * 1.3 else 2
                        )

        return extracted

    def _run_docling_layout(
        self,
        pdf_path: Path,
        extracted: ExtractedDocument,
    ) -> dict[int, list[tuple[BBox, BlockRole]]]:
        """Run Docling's PDF pipeline (layout-only, no OCR) and collect per-page bboxes."""
        from docling.datamodel.accelerator_options import AcceleratorDevice, AcceleratorOptions
        from docling.datamodel.base_models import InputFormat
        from docling.datamodel.pipeline_options import PdfPipelineOptions
        from docling.document_converter import DocumentConverter, PdfFormatOption

        device_map = {
            "auto": AcceleratorDevice.AUTO,
            "cuda": AcceleratorDevice.CUDA,
            "cpu": AcceleratorDevice.CPU,
        }
        accel_device = device_map.get(self._device.lower(), AcceleratorDevice.AUTO)

        pipeline_options = PdfPipelineOptions(
            do_ocr=False,
            do_table_structure=False,
            accelerator_options=AcceleratorOptions(device=accel_device),
        )

        converter = DocumentConverter(
            format_options={
                InputFormat.PDF: PdfFormatOption(pipeline_options=pipeline_options),
            }
        )
        result = converter.convert(str(pdf_path))
        dl_doc = result.document

        page_heights = {p.page_number: p.height for p in extracted.pages}
        layout_by_page: dict[int, list[tuple[BBox, BlockRole]]] = {}

        for item, _level in dl_doc.iterate_items():
            label_obj = getattr(item, "label", None)
            label_val = getattr(label_obj, "value", str(label_obj or ""))
            role = _map_docling_label(label_val)
            if role is None:
                continue

            for prov in getattr(item, "prov", []) or []:
                page_no = int(getattr(prov, "page_no", 0))
                bbox_obj = getattr(prov, "bbox", None)
                if page_no <= 0 or bbox_obj is None:
                    continue
                page_h = page_heights.get(page_no)
                if page_h is None:
                    continue
                bbox = _docling_bbox_to_topleft(bbox_obj, page_h)
                layout_by_page.setdefault(page_no, []).append((bbox, role))

        return layout_by_page
