"""High-level conversion pipeline orchestrating extraction, semantics, and EPUB 3 build."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pdf_to_kindle.builder.epub3 import build_epub3
from pdf_to_kindle.extractors import DoclingHybridExtractor, DocumentExtractor, PyMuPDFExtractor
from pdf_to_kindle.models import ConversionReport
from pdf_to_kindle.semantics import reconstruct_book

EngineChoice = Literal["docling", "fast"]


def create_extractor(
    engine: EngineChoice = "docling",
    *,
    device: str = "auto",
) -> DocumentExtractor:
    if engine == "docling":
        return DoclingHybridExtractor(device=device)
    if engine == "fast":
        return PyMuPDFExtractor()
    raise ValueError(f"Engine desconhecida: {engine}")


def convert_pdf_to_epub(
    pdf_path: Path,
    output_path: Path | None = None,
    *,
    engine: EngineChoice = "docling",
    device: str = "auto",
    title: str | None = None,
    author: str | None = None,
    language: str = "pt-BR",
    extract_cover: bool = True,
) -> tuple[Path, ConversionReport]:
    """Convert a digital PDF into a Kindle-native EPUB 3 file and return an audit report."""
    pdf_path = pdf_path.resolve()
    if not pdf_path.exists():
        raise FileNotFoundError(f"Arquivo PDF não encontrado: {pdf_path}")

    resolved_output = (output_path or pdf_path.with_suffix(".epub")).resolve()

    extractor = create_extractor(engine=engine, device=device)
    extracted = extractor.extract(
        pdf_path,
        title=title,
        author=author,
        language=language,
        extract_cover=extract_cover,
    )
    book, report = reconstruct_book(extracted, engine_name=extractor.name)
    build_epub3(book, resolved_output)

    return resolved_output, report
