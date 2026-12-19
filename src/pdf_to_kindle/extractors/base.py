"""Abstract interface for PDF extraction engines."""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path

from pdf_to_kindle.models import ExtractedDocument


class DocumentExtractor(ABC):
    """Contract for extracting structured pages from a digital PDF."""

    name: str = "base"

    @abstractmethod
    def extract(
        self,
        pdf_path: Path,
        *,
        title: str | None = None,
        author: str | None = None,
        language: str = "pt-BR",
        extract_cover: bool = True,
    ) -> ExtractedDocument:
        """Extract pages, blocks, TOC, metadata, and optional cover from a PDF."""
