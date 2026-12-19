"""Kindle-native EPUB 3.0 builder with popup footnotes (epub:type='noteref'/'footnote')."""

from __future__ import annotations

import html
import uuid
import zipfile
from datetime import UTC, datetime
from pathlib import Path

from pdf_to_kindle.models import BlockRole, BookDocument, Chapter, Footnote, Paragraph, TextSpan

_KINDLE_CSS = """\
/* Minimalist Kindle-native stylesheet (preserves user font, size, margins & dark mode) */
body {
  line-height: 1.5;
  margin: 0;
  padding: 0;
}

h1, h2, h3 {
  line-height: 1.25;
  margin-top: 1.6em;
  margin-bottom: 0.7em;
  page-break-after: avoid;
  break-after: avoid;
  text-align: left;
}

h1 {
  font-size: 1.45em;
  border-bottom: 1px solid currentColor;
  padding-bottom: 0.25em;
}

h2 {
  font-size: 1.2em;
}

p {
  margin: 0 0 0.45em 0;
  text-indent: 1.25em;
  text-align: justify;
  hyphens: auto;
}

h1 + p, h2 + p, h3 + p, blockquote + p {
  text-indent: 0;
}

blockquote {
  margin: 0.9em 1.2em;
  padding-left: 0.8em;
  border-left: 2px solid currentColor;
  font-size: 0.94em;
}

blockquote p {
  text-indent: 0;
}

a.noteref {
  text-decoration: none;
  font-weight: normal;
  padding: 0 0.1em;
}

a.noteref sup {
  font-size: 0.72em;
  line-height: 0;
  vertical-align: super;
}

section.footnotes {
  margin-top: 2.2em;
  font-size: 0.88em;
}

hr.fn-rule {
  border: 0;
  border-top: 1px solid currentColor;
  width: 35%;
  margin: 1.5em 0 1em 0;
}

aside.footnote p {
  text-indent: 0;
  margin-bottom: 0.6em;
}

a.fn-back {
  text-decoration: none;
  font-weight: bold;
  margin-right: 0.3em;
}

.cover-page {
  text-align: center;
  margin: 0;
  padding: 0;
}

.cover-page img {
  max-width: 100%;
  max-height: 100%;
}
"""


def _render_span_xhtml(span: TextSpan) -> str:
    escaped = html.escape(span.text, quote=False)

    if span.footnote_ref_id:
        ref_id = html.escape(span.footnote_ref_id, quote=True)
        anchor_attr = (
            f' id="{html.escape(span.footnote_ref_anchor, quote=True)}"'
            if span.footnote_ref_anchor
            else ""
        )
        return (
            f'<a class="noteref" epub:type="noteref"{anchor_attr} '
            f'href="#{ref_id}"><sup>{escaped.strip()}</sup></a>'
        )

    out = escaped
    if span.bold:
        out = f"<strong>{out}</strong>"
    if span.italic:
        out = f"<em>{out}</em>"
    if span.superscript:
        out = f"<sup>{out}</sup>"
    return out


def _render_spans_xhtml(spans: list[TextSpan]) -> str:
    return "".join(_render_span_xhtml(s) for s in spans)


def _render_paragraph_xhtml(para: Paragraph) -> str:
    inner = _render_spans_xhtml(para.spans)
    if para.role == BlockRole.HEADING:
        level = min(3, max(2, para.heading_level or 2))
        return f"    <h{level}>{inner}</h{level}>"
    if para.role == BlockRole.BLOCKQUOTE:
        return f"    <blockquote><p>{inner}</p></blockquote>"
    if para.role == BlockRole.CAPTION:
        return f'    <p class="caption"><em>{inner}</em></p>'
    return f"    <p>{inner}</p>"


def _render_footnote_xhtml(fn: Footnote) -> str:
    fn_id = html.escape(fn.id, quote=True)
    num = html.escape(fn.number_label, quote=False)
    inner = _render_spans_xhtml(fn.spans)
    if fn.backlink_id:
        back_href = html.escape(fn.backlink_id, quote=True)
        prefix = f'<a class="fn-back" href="#{back_href}">{num}.</a> '
    else:
        prefix = f"<strong>{num}.</strong> "
    return (
        f'    <aside epub:type="footnote" id="{fn_id}" class="footnote">\n'
        f"      <p>{prefix}{inner}</p>\n"
        f"    </aside>"
    )


def _render_chapter_xhtml(chapter: Chapter, language: str) -> str:
    lang = html.escape(language, quote=True)
    title = html.escape(chapter.title, quote=False)
    body_lines = [_render_paragraph_xhtml(p) for p in chapter.paragraphs]

    footnotes_block = ""
    if chapter.footnotes:
        fn_items = "\n".join(_render_footnote_xhtml(fn) for fn in chapter.footnotes)
        footnotes_block = (
            '\n  <section class="footnotes" epub:type="footnotes">\n'
            '    <hr class="fn-rule"/>\n'
            f"{fn_items}\n"
            "  </section>"
        )

    body_content = "\n".join(body_lines)
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        "<!DOCTYPE html>\n"
        f'<html xmlns="http://www.w3.org/1999/xhtml" '
        f'xmlns:epub="http://www.idpf.org/2007/ops" xml:lang="{lang}" lang="{lang}">\n'
        "<head>\n"
        f"  <title>{title}</title>\n"
        '  <link rel="stylesheet" type="text/css" href="../styles/kindle.css"/>\n'
        "</head>\n"
        "<body>\n"
        f'  <section epub:type="chapter" id="ch-{chapter.index}">\n'
        f"    <h1>{title}</h1>\n"
        f"{body_content}\n"
        "  </section>"
        f"{footnotes_block}\n"
        "</body>\n"
        "</html>\n"
    )


def _render_cover_xhtml(title: str, language: str, image_filename: str) -> str:
    lang = html.escape(language, quote=True)
    escaped_title = html.escape(title, quote=False)
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        "<!DOCTYPE html>\n"
        f'<html xmlns="http://www.w3.org/1999/xhtml" '
        f'xmlns:epub="http://www.idpf.org/2007/ops" xml:lang="{lang}" lang="{lang}">\n'
        "<head>\n"
        f"  <title>{escaped_title}</title>\n"
        '  <link rel="stylesheet" type="text/css" href="../styles/kindle.css"/>\n'
        "</head>\n"
        '<body class="cover-page">\n'
        f'  <img src="../images/{image_filename}" alt="{escaped_title}"/>\n'
        "</body>\n"
        "</html>\n"
    )


def _render_nav_xhtml(book: BookDocument, chapter_files: list[tuple[Chapter, str]]) -> str:
    lang = html.escape(book.language, quote=True)
    title = html.escape(book.title, quote=False)
    items = "\n".join(
        f'        <li><a href="text/{fname}">{html.escape(ch.title, quote=False)}</a></li>'
        for ch, fname in chapter_files
    )
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        "<!DOCTYPE html>\n"
        f'<html xmlns="http://www.w3.org/1999/xhtml" '
        f'xmlns:epub="http://www.idpf.org/2007/ops" xml:lang="{lang}" lang="{lang}">\n'
        "<head>\n"
        f"  <title>Sumário — {title}</title>\n"
        '  <link rel="stylesheet" type="text/css" href="styles/kindle.css"/>\n'
        "</head>\n"
        "<body>\n"
        '  <nav epub:type="toc" id="toc">\n'
        "    <h1>Sumário</h1>\n"
        "    <ol>\n"
        f"{items}\n"
        "    </ol>\n"
        "  </nav>\n"
        "</body>\n"
        "</html>\n"
    )


def _render_toc_ncx(
    book: BookDocument,
    book_uuid: str,
    chapter_files: list[tuple[Chapter, str]],
) -> str:
    title = html.escape(book.title, quote=False)
    nav_points = "\n".join(
        f'    <navPoint id="navPoint-{idx}" playOrder="{idx}">\n'
        f"      <navLabel><text>{html.escape(ch.title, quote=False)}</text></navLabel>\n"
        f'      <content src="text/{fname}"/>\n'
        "    </navPoint>"
        for idx, (ch, fname) in enumerate(chapter_files, start=1)
    )
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">\n'
        "  <head>\n"
        f'    <meta name="dtb:uid" content="urn:uuid:{book_uuid}"/>\n'
        '    <meta name="dtb:depth" content="1"/>\n'
        '    <meta name="dtb:totalPageCount" content="0"/>\n'
        '    <meta name="dtb:maxPageNumber" content="0"/>\n'
        "  </head>\n"
        f"  <docTitle><text>{title}</text></docTitle>\n"
        "  <navMap>\n"
        f"{nav_points}\n"
        "  </navMap>\n"
        "</ncx>\n"
    )


def _render_package_opf(
    book: BookDocument,
    book_uuid: str,
    chapter_files: list[tuple[Chapter, str]],
    cover_filename: str | None,
) -> str:
    modified = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    title = html.escape(book.title, quote=False)
    author = html.escape(book.author, quote=False)
    lang = html.escape(book.language, quote=False)

    cover_meta = '    <meta name="cover" content="cover-image"/>\n' if cover_filename else ""

    manifest_items = [
        '    <item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>',
        '    <item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>',
        '    <item id="css" href="styles/kindle.css" media-type="text/css"/>',
    ]
    spine_items: list[str] = []

    if cover_filename:
        media_type = book.cover_media_type or "image/jpeg"
        manifest_items.append(
            f'    <item id="cover-image" href="images/{cover_filename}" '
            f'media-type="{media_type}" properties="cover-image"/>'
        )
        manifest_items.append(
            '    <item id="cover-page" href="text/cover.xhtml" media-type="application/xhtml+xml"/>'
        )
        spine_items.append('    <itemref idref="cover-page" linear="no"/>')

    for ch, fname in chapter_files:
        item_id = f"ch-{ch.index:03d}"
        manifest_items.append(
            f'    <item id="{item_id}" href="text/{fname}" media-type="application/xhtml+xml"/>'
        )
        spine_items.append(f'    <itemref idref="{item_id}"/>')

    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="pub-id">\n'
        '  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">\n'
        f'    <dc:identifier id="pub-id">urn:uuid:{book_uuid}</dc:identifier>\n'
        f"    <dc:title>{title}</dc:title>\n"
        f"    <dc:creator>{author}</dc:creator>\n"
        f"    <dc:language>{lang}</dc:language>\n"
        f'    <meta property="dcterms:modified">{modified}</meta>\n'
        f"{cover_meta}"
        "  </metadata>\n"
        "  <manifest>\n"
        + "\n".join(manifest_items)
        + "\n  </manifest>\n"
        '  <spine toc="ncx">\n'
        + "\n".join(spine_items)
        + "\n  </spine>\n"
        "</package>\n"
    )


_CONTAINER_XML = """\
<?xml version="1.0" encoding="utf-8"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles>
    <rootfile full-path="OEBPS/package.opf" media-type="application/oebps-package+xml"/>
  </rootfiles>
</container>
"""


def build_epub3(book: BookDocument, output_path: Path) -> Path:
    """Package a BookDocument into a valid, Kindle-native EPUB 3.0 file."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    book_uuid = str(uuid.uuid4())

    chapter_files = [(ch, f"chapter-{ch.index:03d}.xhtml") for ch in book.chapters]
    cover_filename: str | None = None
    if book.cover_bytes:
        cover_filename = "cover.png" if book.cover_media_type == "image/png" else "cover.jpg"

    with zipfile.ZipFile(output_path, "w") as zf:
        # EPUB spec requirement: mimetype must be the first entry and stored uncompressed
        zf.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        zf.writestr(
            "META-INF/container.xml",
            _CONTAINER_XML,
            compress_type=zipfile.ZIP_DEFLATED,
        )
        zf.writestr(
            "OEBPS/styles/kindle.css",
            _KINDLE_CSS,
            compress_type=zipfile.ZIP_DEFLATED,
        )

        if cover_filename and book.cover_bytes:
            zf.writestr(
                f"OEBPS/images/{cover_filename}",
                book.cover_bytes,
                compress_type=zipfile.ZIP_DEFLATED,
            )
            zf.writestr(
                "OEBPS/text/cover.xhtml",
                _render_cover_xhtml(book.title, book.language, cover_filename),
                compress_type=zipfile.ZIP_DEFLATED,
            )

        for ch, fname in chapter_files:
            zf.writestr(
                f"OEBPS/text/{fname}",
                _render_chapter_xhtml(ch, book.language),
                compress_type=zipfile.ZIP_DEFLATED,
            )

        zf.writestr(
            "OEBPS/nav.xhtml",
            _render_nav_xhtml(book, chapter_files),
            compress_type=zipfile.ZIP_DEFLATED,
        )
        zf.writestr(
            "OEBPS/toc.ncx",
            _render_toc_ncx(book, book_uuid, chapter_files),
            compress_type=zipfile.ZIP_DEFLATED,
        )
        zf.writestr(
            "OEBPS/package.opf",
            _render_package_opf(book, book_uuid, chapter_files, cover_filename),
            compress_type=zipfile.ZIP_DEFLATED,
        )

    return output_path
