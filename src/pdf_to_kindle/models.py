"""Domain models for the PDF to Kindle-native EPUB 3 pipeline."""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, Field


class BlockRole(StrEnum):
    BODY = "body"
    HEADING = "heading"
    FOOTNOTE = "footnote"
    BLOCKQUOTE = "blockquote"
    PAGE_HEADER = "page_header"
    PAGE_FOOTER = "page_footer"
    CAPTION = "caption"
    UNKNOWN = "unknown"


class BBox(BaseModel):
    """Axis-aligned bounding box in top-left PDF coordinates (points)."""

    x0: float
    y0: float
    x1: float
    y1: float

    @property
    def width(self) -> float:
        return max(0.0, self.x1 - self.x0)

    @property
    def height(self) -> float:
        return max(0.0, self.y1 - self.y0)

    @property
    def area(self) -> float:
        return self.width * self.height

    def intersection_area(self, other: BBox) -> float:
        ix0 = max(self.x0, other.x0)
        iy0 = max(self.y0, other.y0)
        ix1 = min(self.x1, other.x1)
        iy1 = min(self.y1, other.y1)
        if ix1 <= ix0 or iy1 <= iy0:
            return 0.0
        return (ix1 - ix0) * (iy1 - iy0)

    def overlap_ratio(self, container: BBox) -> float:
        """Fraction of self's area that falls inside container."""
        if self.area <= 0:
            return 0.0
        return self.intersection_area(container) / self.area


class TextSpan(BaseModel):
    """Inline text run with formatting and optional footnote link target."""

    text: str
    font_size: float = 11.0
    bold: bool = False
    italic: bool = False
    superscript: bool = False
    font_name: str = ""
    footnote_ref_id: str | None = None
    footnote_ref_anchor: str | None = None


class TextBlock(BaseModel):
    """A classified layout block on a single PDF page."""

    page_number: int  # 1-based
    bbox: BBox
    role: BlockRole = BlockRole.BODY
    spans: list[TextSpan] = Field(default_factory=list)
    heading_level: int = 0
    line_count: int = 1

    @property
    def plain_text(self) -> str:
        return "".join(s.text for s in self.spans).strip()

    @property
    def avg_font_size(self) -> float:
        weighted = sum(s.font_size * len(s.text) for s in self.spans if s.text.strip())
        chars = sum(len(s.text) for s in self.spans if s.text.strip())
        return weighted / chars if chars else 11.0


class TocEntry(BaseModel):
    """Outline / bookmark entry extracted from the PDF."""

    level: int
    title: str
    page_number: int  # 1-based


class PageData(BaseModel):
    """Extracted blocks and geometric hints for a single page."""

    page_number: int  # 1-based
    width: float
    height: float
    blocks: list[TextBlock] = Field(default_factory=list)
    footnote_divider_y: float | None = None


class ExtractedDocument(BaseModel):
    """Intermediate representation produced by an extractor."""

    title: str
    author: str
    language: str = "pt-BR"
    page_count: int
    body_font_size: float
    toc: list[TocEntry] = Field(default_factory=list)
    pages: list[PageData] = Field(default_factory=list)
    cover_bytes: bytes | None = None
    cover_media_type: str | None = None


class Footnote(BaseModel):
    """Reconstructed footnote, potentially stitched across multiple pages."""

    id: str
    number_label: str
    chapter_index: int
    spans: list[TextSpan] = Field(default_factory=list)
    source_pages: list[int] = Field(default_factory=list)
    backlink_id: str | None = None

    @property
    def plain_text(self) -> str:
        return "".join(s.text for s in self.spans).strip()


class Paragraph(BaseModel):
    """Semantic paragraph inside a chapter."""

    role: BlockRole = BlockRole.BODY
    spans: list[TextSpan] = Field(default_factory=list)
    heading_level: int = 0

    @property
    def plain_text(self) -> str:
        return "".join(s.text for s in self.spans).strip()


class Chapter(BaseModel):
    """Semantic chapter ready for EPUB 3 serialization."""

    index: int  # 1-based
    title: str
    start_page: int
    paragraphs: list[Paragraph] = Field(default_factory=list)
    footnotes: list[Footnote] = Field(default_factory=list)


class BookDocument(BaseModel):
    """Final semantic book representation ready for EPUB 3 packaging."""

    title: str
    author: str
    language: str = "pt-BR"
    chapters: list[Chapter] = Field(default_factory=list)
    cover_bytes: bytes | None = None
    cover_media_type: str | None = None


class AuditIssue(BaseModel):
    """Audit entry for unlinked or orphan footnotes."""

    page_number: int
    number_label: str
    preview: str


class ConversionReport(BaseModel):
    """Quality audit report generated after every conversion."""

    engine: str
    total_pages: int
    chapters_count: int
    total_footnotes: int
    linked_footnotes: int
    stitched_multipage_footnotes: int
    orphan_footnotes: list[AuditIssue] = Field(default_factory=list)
    unlinked_references: list[AuditIssue] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
