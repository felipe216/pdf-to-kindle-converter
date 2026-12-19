"""Semantic reconstruction engine for digital PDFs with long footnotes."""

from __future__ import annotations

import re

from pdf_to_kindle.models import (
    AuditIssue,
    BlockRole,
    BookDocument,
    Chapter,
    ConversionReport,
    ExtractedDocument,
    Footnote,
    Paragraph,
    TextBlock,
    TextSpan,
)

_TERMINAL_PUNCT = frozenset(".!?:;»”\"'")
_FOOTNOTE_NUM_PREFIX_RE = re.compile(r"^\s*(?:\[(\d{1,4})\]|(\d{1,4})[.)]?)(?:\s+|$)")
_NUMERIC_REF_RE = re.compile(r"^\s*(\d{1,4})\s*$")


def _merge_adjacent_spans(spans: list[TextSpan]) -> list[TextSpan]:
    """Merge consecutive spans with identical inline formatting."""
    merged: list[TextSpan] = []
    for span in spans:
        if not span.text:
            continue
        if (
            merged
            and merged[-1].bold == span.bold
            and merged[-1].italic == span.italic
            and merged[-1].superscript == span.superscript
            and merged[-1].footnote_ref_id == span.footnote_ref_id
            and merged[-1].footnote_ref_anchor == span.footnote_ref_anchor
        ):
            merged[-1] = merged[-1].model_copy(update={"text": merged[-1].text + span.text})
        else:
            merged.append(span.model_copy())
    return merged


def _join_span_lists(left: list[TextSpan], right: list[TextSpan]) -> list[TextSpan]:
    """Join two span lists, repairing soft hyphenation across line or page breaks."""
    if not left:
        return [s.model_copy() for s in right]
    if not right:
        return [s.model_copy() for s in left]

    left_copy = [s.model_copy() for s in left]
    right_copy = [s.model_copy() for s in right]

    last_text = left_copy[-1].text.rstrip(" ")
    first_text = right_copy[0].text.lstrip(" ")

    # Soft hyphenation repair: word ending with letter + "-" followed by lowercase letter
    if (
        len(last_text) >= 2
        and last_text.endswith("-")
        and last_text[-2].isalpha()
        and first_text
        and first_text[0].islower()
    ):
        left_copy[-1] = left_copy[-1].model_copy(update={"text": last_text[:-1]})
        right_copy[0] = right_copy[0].model_copy(update={"text": first_text})
        return _merge_adjacent_spans(left_copy + right_copy)

    # Normal space join
    needs_space = (
        bool(left_copy[-1].text)
        and not left_copy[-1].text.endswith((" ", "\t"))
        and bool(right_copy[0].text)
        and not right_copy[0].text.startswith((" ", "\t", ",", ".", ";", ":", ")", "]"))
    )
    if needs_space:
        left_copy.append(TextSpan(text=" ", font_size=left_copy[-1].font_size))
    return _merge_adjacent_spans(left_copy + right_copy)


def _normalize_block_spans(raw_spans: list[TextSpan]) -> list[TextSpan]:
    """Convert line-break '\n' spans into clean flowing text with hyphenation repair."""
    lines: list[list[TextSpan]] = [[]]
    for span in raw_spans:
        if span.text == "\n":
            lines.append([])
        else:
            lines[-1].append(span)

    result: list[TextSpan] = []
    for line in lines:
        if not line:
            continue
        result = _join_span_lists(result, line)

    # Trim leading/trailing whitespace on the whole block
    if result:
        result[0] = result[0].model_copy(update={"text": result[0].text.lstrip()})
    if result:
        result[-1] = result[-1].model_copy(update={"text": result[-1].text.rstrip()})
    return [s for s in result if s.text]


def _split_footnote_block_lines(raw_spans: list[TextSpan]) -> list[list[TextSpan]]:
    """Split a footnote block into individual line-level span lists."""
    lines: list[list[TextSpan]] = [[]]
    for span in raw_spans:
        if span.text == "\n":
            lines.append([])
        else:
            lines[-1].append(span)
    return [line for line in lines if any(s.text.strip() for s in line)]


def _extract_leading_footnote_number(
    line_spans: list[TextSpan],
) -> tuple[str | None, list[TextSpan]]:
    """Detect if a footnote line starts with a footnote number (superscript or plain prefix).

    Returns (number_label, remaining_spans).
    """
    # Skip leading whitespace-only spans
    idx = 0
    while idx < len(line_spans) and not line_spans[idx].text.strip():
        idx += 1
    if idx >= len(line_spans):
        return None, []

    first = line_spans[idx]
    rest = line_spans[idx + 1 :]

    # Case 1: Leading superscript numeric marker (e.g. "¹" or superscript "12")
    if first.superscript:
        m = _NUMERIC_REF_RE.match(first.text)
        if m:
            num = m.group(1)
            cleaned_rest = [s.model_copy() for s in rest]
            if cleaned_rest:
                cleaned_rest[0] = cleaned_rest[0].model_copy(
                    update={"text": cleaned_rest[0].text.lstrip(" .)\t")}
                )
            return num, [s for s in cleaned_rest if s.text]

    # Case 2: Plain text prefix like "12. Texto..." or "12 Texto..." or "[12] Texto..."
    m = _FOOTNOTE_NUM_PREFIX_RE.match(first.text)
    if m:
        num = m.group(1) or m.group(2)
        remainder_text = first.text[m.end() :]
        new_spans: list[TextSpan] = []
        if remainder_text:
            new_spans.append(first.model_copy(update={"text": remainder_text}))
        new_spans.extend(s.model_copy() for s in rest)
        return num, [s for s in new_spans if s.text]

    return None, [s.model_copy() for s in line_spans]


def _should_continue_paragraph(prev_para: Paragraph, next_spans: list[TextSpan]) -> bool:
    """Heuristic to decide if the first body block on a new page continues prev_para."""
    if prev_para.role != BlockRole.BODY:
        return False
    prev_text = prev_para.plain_text
    next_text = "".join(s.text for s in next_spans).strip()
    if not prev_text or not next_text:
        return False

    # Soft hyphen at page break almost always means continuation
    if prev_text.endswith("-") and len(prev_text) >= 2 and prev_text[-2].isalpha():
        return True

    # Previous paragraph didn't end with terminal punctuation AND next starts lowercase
    return prev_text[-1] not in _TERMINAL_PUNCT and next_text[0].islower()


def _normalize_title_compare(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().casefold()


def reconstruct_book(
    extracted: ExtractedDocument,
    *,
    engine_name: str = "fast",
) -> tuple[BookDocument, ConversionReport]:
    """Reconstruct semantic chapters, stitched paragraphs, and linked footnotes."""
    # Build page -> TOC chapter title map using top-level bookmarks
    toc_by_page: dict[int, str] = {}
    if extracted.toc:
        min_level = min(entry.level for entry in extracted.toc)
        for entry in extracted.toc:
            if entry.level == min_level and entry.page_number not in toc_by_page:
                toc_by_page[entry.page_number] = entry.title

    chapters: list[Chapter] = []
    current_chapter: Chapter | None = None
    active_footnote: Footnote | None = None
    footnote_seq = 0
    stitched_multipage_footnotes = 0
    # Track footnote origin page for each footnote id to help page-scoped matching
    footnote_first_page: dict[str, int] = {}
    # Track paragraph origin page for body paragraphs
    para_pages: dict[tuple[int, int], int] = {}

    def start_chapter(title: str, page_number: int) -> Chapter:
        nonlocal current_chapter, active_footnote
        active_footnote = None
        ch = Chapter(
            index=len(chapters) + 1,
            title=title.strip() or f"Capítulo {len(chapters) + 1}",
            start_page=page_number,
        )
        chapters.append(ch)
        current_chapter = ch
        return ch

    for page in extracted.pages:
        page_num = page.page_number

        # Start chapter from PDF bookmark if present on this page
        toc_title_on_page = toc_by_page.get(page_num)
        if toc_title_on_page is not None:
            start_chapter(toc_title_on_page, page_num)

        if current_chapter is None:
            start_chapter(extracted.title, page_num)

        body_blocks_on_page: list[TextBlock] = []
        footnote_blocks_on_page: list[TextBlock] = []

        for block in page.blocks:
            if block.role in (BlockRole.PAGE_HEADER, BlockRole.PAGE_FOOTER):
                continue
            if block.role == BlockRole.FOOTNOTE:
                footnote_blocks_on_page.append(block)
            else:
                body_blocks_on_page.append(block)

        # 1. Process body / heading / blockquote blocks
        first_body_seen = False
        for block in body_blocks_on_page:
            spans = _normalize_block_spans(block.spans)
            if not spans:
                continue
            plain = "".join(s.text for s in spans).strip()
            if not plain:
                continue

            if block.role == BlockRole.HEADING:
                # Avoid repeating the chapter title if TOC already opened this chapter
                if (
                    toc_title_on_page is not None
                    and not current_chapter.paragraphs
                    and _normalize_title_compare(plain)
                    == _normalize_title_compare(toc_title_on_page)
                ):
                    continue

                # If no PDF TOC exists, level-1 headings start new chapters
                if not toc_by_page and block.heading_level == 1 and current_chapter.paragraphs:
                    start_chapter(plain, page_num)
                    continue

                current_chapter.paragraphs.append(
                    Paragraph(
                        role=BlockRole.HEADING,
                        spans=spans,
                        heading_level=max(2, block.heading_level),
                    )
                )
                para_pages[(current_chapter.index, len(current_chapter.paragraphs) - 1)] = page_num
                first_body_seen = True
                continue

            # Cross-page paragraph stitching for the first BODY block on this page
            if (
                not first_body_seen
                and block.role == BlockRole.BODY
                and current_chapter.paragraphs
                and _should_continue_paragraph(current_chapter.paragraphs[-1], spans)
            ):
                last_para = current_chapter.paragraphs[-1]
                last_para.spans = _join_span_lists(last_para.spans, spans)
                first_body_seen = True
                continue

            current_chapter.paragraphs.append(Paragraph(role=block.role, spans=spans))
            para_pages[(current_chapter.index, len(current_chapter.paragraphs) - 1)] = page_num
            first_body_seen = True

        # 2. Process footnote blocks & stitch long footnotes spanning pages
        if not footnote_blocks_on_page:
            active_footnote = None
            continue

        for fn_block in footnote_blocks_on_page:
            lines = _split_footnote_block_lines(fn_block.spans)
            for line_spans in lines:
                num_label, content_spans = _extract_leading_footnote_number(line_spans)

                if num_label is not None:
                    # Start a new footnote
                    footnote_seq += 1
                    fn_id = f"fn-ch{current_chapter.index}-{footnote_seq}"
                    fn = Footnote(
                        id=fn_id,
                        number_label=num_label,
                        chapter_index=current_chapter.index,
                        spans=_merge_adjacent_spans(content_spans),
                        source_pages=[page_num],
                    )
                    current_chapter.footnotes.append(fn)
                    footnote_first_page[fn_id] = page_num
                    active_footnote = fn
                elif active_footnote is not None:
                    # Continuation line of the current footnote (same page or next page!)
                    if page_num not in active_footnote.source_pages:
                        active_footnote.source_pages.append(page_num)
                        stitched_multipage_footnotes += 1
                    active_footnote.spans = _join_span_lists(active_footnote.spans, content_spans)
                else:
                    # Rare case: unnumbered footnote block with no active footnote
                    footnote_seq += 1
                    fn_id = f"fn-ch{current_chapter.index}-{footnote_seq}"
                    fn = Footnote(
                        id=fn_id,
                        number_label="*",
                        chapter_index=current_chapter.index,
                        spans=_merge_adjacent_spans(content_spans),
                        source_pages=[page_num],
                    )
                    current_chapter.footnotes.append(fn)
                    footnote_first_page[fn_id] = page_num
                    active_footnote = fn

    # 3. Link superscript references in body text to footnotes within each chapter
    total_footnotes = 0
    linked_footnotes = 0
    orphan_footnotes: list[AuditIssue] = []
    unlinked_references: list[AuditIssue] = []

    for chapter in chapters:
        total_footnotes += len(chapter.footnotes)
        # Index available footnotes by number_label (preserving document order)
        available_by_num: dict[str, list[Footnote]] = {}
        for fn in chapter.footnotes:
            available_by_num.setdefault(fn.number_label, []).append(fn)

        linked_ids: set[str] = set()

        for p_idx, para in enumerate(chapter.paragraphs):
            if para.role == BlockRole.HEADING:
                continue
            p_page = para_pages.get((chapter.index, p_idx), chapter.start_page)

            for s_idx, span in enumerate(para.spans):
                if not span.superscript:
                    continue
                m = _NUMERIC_REF_RE.match(span.text)
                if not m:
                    continue

                num_label = m.group(1)
                candidates = available_by_num.get(num_label, [])
                # Prefer an unlinked footnote closest to the paragraph's page
                chosen: Footnote | None = None
                unlinked_candidates = [fn for fn in candidates if fn.id not in linked_ids]
                if unlinked_candidates:
                    unlinked_candidates.sort(
                        key=lambda fn: abs(footnote_first_page.get(fn.id, p_page) - p_page)
                    )
                    chosen = unlinked_candidates[0]

                if chosen is not None:
                    anchor_id = f"ref-{chosen.id}"
                    para.spans[s_idx] = span.model_copy(
                        update={
                            "footnote_ref_id": chosen.id,
                            "footnote_ref_anchor": anchor_id,
                        }
                    )
                    chosen.backlink_id = anchor_id
                    linked_ids.add(chosen.id)
                    linked_footnotes += 1
                else:
                    preview = para.plain_text[:90]
                    unlinked_references.append(
                        AuditIssue(
                            page_number=p_page,
                            number_label=num_label,
                            preview=preview,
                        )
                    )

        for fn in chapter.footnotes:
            if fn.id not in linked_ids:
                orphan_footnotes.append(
                    AuditIssue(
                        page_number=fn.source_pages[0] if fn.source_pages else chapter.start_page,
                        number_label=fn.number_label,
                        preview=fn.plain_text[:90],
                    )
                )

    warnings: list[str] = []
    if not chapters:
        warnings.append("Nenhum capítulo com texto foi extraído do PDF.")
    if orphan_footnotes:
        warnings.append(
            f"{len(orphan_footnotes)} nota(s) de rodapé não encontraram referência no texto."
        )
    if unlinked_references:
        warnings.append(
            f"{len(unlinked_references)} referência(s) sobrescrita(s) "
            "não encontraram nota correspondente."
        )

    book = BookDocument(
        title=extracted.title,
        author=extracted.author,
        language=extracted.language,
        chapters=chapters,
        cover_bytes=extracted.cover_bytes,
        cover_media_type=extracted.cover_media_type,
    )

    report = ConversionReport(
        engine=engine_name,
        total_pages=extracted.page_count,
        chapters_count=len(chapters),
        total_footnotes=total_footnotes,
        linked_footnotes=linked_footnotes,
        stitched_multipage_footnotes=stitched_multipage_footnotes,
        orphan_footnotes=orphan_footnotes,
        unlinked_references=unlinked_references,
        warnings=warnings,
    )

    return book, report
