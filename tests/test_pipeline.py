"""End-to-end and unit tests for the PDF to Kindle-native EPUB 3 pipeline."""

from __future__ import annotations

import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pymupdf

from pdf_to_kindle.extractors.docling_extractor import _docling_bbox_to_topleft, _map_docling_label
from pdf_to_kindle.models import BlockRole
from pdf_to_kindle.pipeline import convert_pdf_to_epub


def _create_theology_sample_pdf(pdf_path: Path) -> Path:
    """Create a realistic 3-page digital theology PDF with long cross-page footnotes."""
    doc = pymupdf.open()

    # --- Page 1: Chapter 1, body with superscript ref 1, long footnote 1 starting ---
    p1 = doc.new_page(width=595, height=842)
    # Running header
    p1.insert_text((72, 42), "História da Teologia Cristã", fontsize=9, fontname="helv")
    # Chapter heading
    p1.insert_text((72, 110), "Capítulo 1: A Tradição Patrística", fontsize=16, fontname="hebo")
    # Body paragraph with italic + superscript "1" + hyphenated word
    p1.insert_text(
        (72, 155),
        "A doutrina patrística moldou profundamente a teolo-",
        fontsize=11,
        fontname="helv",
    )
    p1.insert_text(
        (72, 171),
        "gia ocidental segundo ",
        fontsize=11,
        fontname="helv",
    )
    p1.insert_text((188, 171), "Agostinho de Hipona", fontsize=11, fontname="heit")
    # Raised smaller superscript "1"
    p1.insert_text((294, 166), "1", fontsize=7, fontname="helv")
    p1.insert_text(
        (300, 171),
        ", cujo pensamento atravessou os séculos.",
        fontsize=11,
        fontname="helv",
    )
    # Paragraph intentionally broken across page 1 -> page 2 (no terminal period)
    p1.insert_text(
        (72, 210),
        "Nos concílios ecumênicos dos primeiros séculos, os bispos debateram",
        fontsize=11,
        fontname="helv",
    )

    # Footnote divider line
    p1.draw_line(pymupdf.Point(72, 680), pymupdf.Point(240, 680), width=0.8)
    # Long footnote 1 starting on page 1
    p1.insert_text(
        (72, 700),
        "1. Veja AGOSTINHO, Confissões, Livro VII, onde o autor discute",
        fontsize=8.5,
        fontname="helv",
    )
    p1.insert_text(
        (72, 712),
        "a natureza do mal e sua relação com a filosofia neoplatô-",
        fontsize=8.5,
        fontname="helv",
    )
    # Page number footer
    p1.insert_text((295, 810), "1", fontsize=9, fontname="helv")

    # --- Page 2: Body continuation, superscript ref 2, footnote 1 continuation + footnote 2 ---
    p2 = doc.new_page(width=595, height=842)
    p2.insert_text((72, 42), "História da Teologia Cristã", fontsize=9, fontname="helv")
    # Continuation of paragraph from page 1
    p2.insert_text(
        (72, 110),
        "intensamente a formulação trinitária clássica.",
        fontsize=11,
        fontname="helv",
    )
    # New paragraph with superscript "2"
    p2.insert_text(
        (72, 145),
        "Essa formulação foi consolidada em Niceia e Constantinopla",
        fontsize=11,
        fontname="helv",
    )
    p2.insert_text((366, 140), "2", fontsize=7, fontname="helv")
    p2.insert_text((372, 145), ".", fontsize=11, fontname="helv")

    # Footnote divider line
    p2.draw_line(pymupdf.Point(72, 675), pymupdf.Point(240, 675), width=0.8)
    # Continuation of footnote 1 (NO leading number!)
    p2.insert_text(
        (72, 695),
        "nica de Plotino em grande profundidade histórica.",
        fontsize=8.5,
        fontname="helv",
    )
    # Footnote 2 on page 2
    p2.insert_text(
        (72, 715),
        "2. KELLY, J. N. D. Doutrinas Centrais da Fé Cristã, p. 192.",
        fontsize=8.5,
        fontname="helv",
    )
    p2.insert_text((295, 810), "2", fontsize=9, fontname="helv")

    # --- Page 3: Chapter 2 ---
    p3 = doc.new_page(width=595, height=842)
    p3.insert_text((72, 42), "História da Teologia Cristã", fontsize=9, fontname="helv")
    p3.insert_text((72, 110), "Capítulo 2: A Escolástica Medieval", fontsize=16, fontname="hebo")
    p3.insert_text(
        (72, 155),
        "No século XIII, Tomás de Aquino sintetizou Aristóteles e a fé cristã.",
        fontsize=11,
        fontname="helv",
    )
    p3.insert_text((295, 810), "3", fontsize=9, fontname="helv")

    doc.set_metadata({"title": "História da Teologia Cristã", "author": "Autor Teste"})
    doc.set_toc(
        [
            [1, "Capítulo 1: A Tradição Patrística", 1],
            [1, "Capítulo 2: A Escolástica Medieval", 3],
        ]
    )
    doc.save(pdf_path)
    doc.close()
    return pdf_path


def test_end_to_end_conversion_with_long_footnotes(tmp_path: Path) -> None:
    pdf_path = _create_theology_sample_pdf(tmp_path / "teologia.pdf")
    epub_path = tmp_path / "teologia.epub"

    out_path, report = convert_pdf_to_epub(pdf_path, epub_path, engine="fast")

    assert out_path == epub_path.resolve()
    assert out_path.exists()
    assert report.total_pages == 3
    assert report.chapters_count == 2
    assert report.total_footnotes == 2
    assert report.linked_footnotes == 2
    assert report.stitched_multipage_footnotes == 1
    assert report.orphan_footnotes == []
    assert report.unlinked_references == []

    # Verify EPUB 3 zip structure and XML validity
    with zipfile.ZipFile(out_path, "r") as zf:
        infos = zf.infolist()
        assert infos[0].filename == "mimetype"
        assert infos[0].compress_type == zipfile.ZIP_STORED
        assert zf.read("mimetype") == b"application/epub+zip"

        # Parse all XML/XHTML entries to ensure strict XML well-formedness
        for name in zf.namelist():
            if name.endswith((".xml", ".opf", ".ncx", ".xhtml")):
                ET.fromstring(zf.read(name))

        ch1_xhtml = zf.read("OEBPS/text/chapter-001.xhtml").decode("utf-8")
        ch2_xhtml = zf.read("OEBPS/text/chapter-002.xhtml").decode("utf-8")

        # Kindle popup footnote markup
        assert 'epub:type="noteref"' in ch1_xhtml
        assert 'epub:type="footnote"' in ch1_xhtml
        # Hyphenation repaired in body and in stitched footnote
        assert "teologia ocidental" in ch1_xhtml
        assert "neoplatônica de Plotino" in ch1_xhtml
        # Cross-page paragraph stitched seamlessly
        assert "debateram intensamente a formulação trinitária clássica." in ch1_xhtml
        # Formatting preserved
        assert "<em>Agostinho de Hipona</em>" in ch1_xhtml
        # Running header stripped from body
        assert "História da Teologia Cristã</p>" not in ch1_xhtml
        # Chapter 2 content present
        assert "Tomás de Aquino" in ch2_xhtml


def test_docling_label_and_bbox_mapping() -> None:
    assert _map_docling_label("footnote") == BlockRole.FOOTNOTE
    assert _map_docling_label("page_header") == BlockRole.PAGE_HEADER
    assert _map_docling_label("section_header") == BlockRole.HEADING

    raw_bbox = SimpleNamespace(l=50.0, r=500.0, t=700.0, b=650.0, coord_origin="BOTTOMLEFT")
    converted = _docling_bbox_to_topleft(raw_bbox, page_height=842.0)
    assert converted.x0 == 50.0
    assert converted.x1 == 500.0
    assert converted.y0 == 142.0
    assert converted.y1 == 192.0
