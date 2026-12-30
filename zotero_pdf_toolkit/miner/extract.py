"""PDF -> Markdown for scientific papers.

Three stages:

  1. pre-pass   (pdf_hints)  read glyph sizes, baselines, fonts and accent
                             positions straight from the PDF
  2. extraction (pymupdf4llm) structure-aware Markdown, one chunk per page
  3. post-pass  (sciformat)  apply the pre-pass edits to each page, then
                             normalise scripts, degrees, numbers and spacing
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from . import equations, layout, pdf_hints, quality, sciformat
from .plain_text import plain_page_text as _plain_page_text
from .uncertainty import restore_uncertainty
from ..article import Analysis

# Leftovers from unmapped font encodings must be visible, not invisible
# control codes or private-use characters with an undefined meaning.
_UNKNOWN_GLYPH = re.compile(
    r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ue000-\uf8ff"
    r"\U000f0000-\U000ffffd\U00100000-\U0010fffd]"
)


class ExtractionError(Exception):
    """The PDF could not be turned into useful text."""


@dataclass(frozen=True)
class OcrSource:
    """Evidence from a page before this run replaced its text layer."""
    reference: str
    invisible: bool
    reliable: bool = False


def original_layer(page, text: str, reliable: bool) -> OcrSource:
    """Keep local evidence for the comparison with the new OCR layer."""
    invisible = bool(text) and _is_invisible_text_layer(page)
    if not reliable or invisible or not text:
        return OcrSource(text, invisible)
    number = page.number
    hints = pdf_hints.collect_hints(page.parent, [number])
    if hints.edits[number] or hints.glyph_edits[number]:
        positioned = layout.plain_with_notation(page, (), hints.raw_symbol_fonts)
        if positioned:
            return OcrSource(sciformat.convert_scripts(positioned), invisible, reliable=True)
    text, _ = pdf_hints.apply_edits(text, hints.glyph_edits[number], in_tags=True)
    text, _ = pdf_hints.apply_edits(text, hints.edits[number])
    return OcrSource(sciformat.convert_scripts(text), invisible, reliable=True)


@dataclass
class Result:
    markdown: str
    pages: int
    edits_applied: int
    edits_found: int
    metadata: dict
    textless_pages: list[int]  # 1-based pages with no text layer (scans)
    ocr_layer_pages: list[int]  # 1-based pages read from an invisible OCR layer
    unresolved_glyphs: int = 0
    omitted_formulas: int = 0
    omitted_formula_pages: list[int] = field(default_factory=list)
    recovered_formulas: int = 0
    text_fallback_pages: list[int] = field(default_factory=list)
    article: Analysis = field(default_factory=Analysis)
    tables: int = 0
    column_warnings: list[int] = field(default_factory=list)
    existing_ocr_pages: list[int] = field(default_factory=list)
    ocr_processed_pages: list[int] = field(default_factory=list)
    fallback_reasons: dict[int, str] = field(default_factory=dict)
    table_regions: int = 0
    table_repairs: int = 0
    symbol_repairs: int = 0
    symbol_warnings: list[int] = field(default_factory=list)
    reread_cells: dict[int, int] = field(default_factory=dict)

    def page_info(self) -> dict:
        return {
            "original_pages": self.pages,
            "exported_pages": self.pages - len(self.article.excluded),
            "excluded_pages": self.article.excluded,
            "article_start_page": self.article.article_start,
            "ocr_pages": self.ocr_layer_pages,
            "existing_ocr_pages": self.existing_ocr_pages,
            "ocr_processed_pages": self.ocr_processed_pages,
            "text_fallback_pages": self.text_fallback_pages,
            "text_fallback_reasons": self.fallback_reasons,
            "table_regions": self.table_regions,
            "markdown_tables": self.tables,
            "tables_repaired": self.table_repairs,
            "ocr_cells_corrected": self.reread_cells,
            "symbols_repaired": self.symbol_repairs,
            "symbol_review_pages": self.symbol_warnings,
            "zotero_metadata_check": self.article.status,
        }


def pdf_to_markdown(
    path: Path,
    scripts: str = "unicode",
    keep_figure_text: bool = False,
    page_separators: bool = False,
    guess_glyphs: bool = False,
    equation_mode: str = "warn",
    article: Analysis | None = None,
    ocr_sources: dict[int, OcrSource] | None = None,
    scan_language: str | None = None,
) -> Result:
    import pymupdf
    import pymupdf4llm

    if equation_mode not in ("warn", "text"):
        raise ValueError("equation_mode must be 'warn' or 'text'")

    # MuPDF prints warnings such as broken ICC colour profiles in figures
    # straight to stderr; they say nothing about the text.
    pymupdf.TOOLS.mupdf_display_errors(False)
    try:
        doc = pymupdf.open(str(path))
    except Exception as exc:
        raise ExtractionError(f"Cannot open {path.name}: {exc}") from None

    with doc:
        if doc.needs_pass:
            raise ExtractionError(f"{path.name} is password-protected.")
        article = article or Analysis()
        selected = [n for n in range(doc.page_count) if n + 1 not in article.excluded]
        if not selected:
            raise ExtractionError("No pages left to export.")
        hints = pdf_hints.collect_hints(doc, selected)
        chunks = pymupdf4llm.to_markdown(
            doc,
            pages=selected,
            page_chunks=True,
            header=False,  # drop running page headers/footers
            footer=False,
            use_ocr=False,
            show_progress=False,
        )
        if len(chunks) != len(selected):
            raise ExtractionError("Unexpected number of PDF pages returned by the Markdown converter.")
        metadata = dict(doc.metadata or {})
        page_count = doc.page_count
        processed = ocr_sources or {}
        existing_pages = []
        reread_cells = {}
        invisible_pages = []
        fallback_reasons = {}
        column_warnings = []
        symbol_warnings = []
        symbol_repairs = table_regions = table_repairs = 0
        omitted_formulas = recovered_formulas = 0
        omitted_formula_pages = []
        has_text = False
        pages_md = []
        applied = 0
        residual = hints.residual_map() if guess_glyphs else {}

        for index, chunk in zip(selected, chunks):
            number = index + 1
            page = doc[index]
            raw = page.get_text().strip()
            has_text |= bool(raw)
            invisible = bool(raw) and _is_invisible_text_layer(page)
            source = processed.get(number)
            if invisible:
                invisible_pages.append(number)
            had_invisible_text = source.invisible if source else invisible
            if had_invisible_text:
                existing_pages.append(number)

            boxes = chunk.get("page_boxes", [])
            regions = [b for b in boxes if b.get("class") == "table"]
            table_regions += len(regions)
            recovery = equations.recover_formulas(page, chunk, hints.raw_symbol_fonts, equation_mode)
            edits = hints.edits.get(index, [])
            glyph_edits = hints.glyph_edits.get(index, [])
            # A recovered formula has its own positional transcription.
            # Its hints must never bind to a matching number in the prose.
            if recovery.boxes:
                edits = [e for e in edits if not any(layout._contains(b, e.point) for b in recovery.boxes)]
                glyph_edits = [e for e in glyph_edits if not any(layout._contains(b, e.point) for b in recovery.boxes)]
            located = layout.localize(
                page, chunk, recovery.text, edits, glyph_edits, hints.raw_symbol_fonts,
                scan_language=scan_language if invisible and not source else None,
            )
            # For verified regions compare like with like: the raw PDF has
            # neither the script tags nor the decoded Symbol-font characters.
            text = located.restore(located.text, raw=True)
            # When no table coordinates are available we can still check
            # reading order against a single sequence of table cells.
            check_order = bool(regions) and not any(b.get("bbox") and b.get("pos") for b in regions)
            # Some scans are classified as one large figure. Assess what
            # would actually remain after removing figure captions.
            keep_page_figures = keep_figure_text
            candidate = sciformat.without_figure_text(text) if invisible and not keep_page_figures else text
            candidate = recovery.for_comparison(candidate)
            reason = quality.fallback_reason(raw, candidate, check_order=check_order) if raw else ""
            if (reason and invisible and regions and not keep_page_figures
                    and quality.table_count(located.restore(located.text))):
                # OCR layouts may put an entire column next to the table
                # inside a picture. Preserve it if that restores coverage.
                complete = recovery.for_comparison(text)
                if not quality.fallback_reason(raw, complete, check_order=check_order):
                    keep_page_figures = True
                    reason = ""
            if reason:
                positioned = ""
                if edits or glyph_edits:
                    positioned = layout.plain_with_notation(page, boxes, hints.raw_symbol_fonts)
                if positioned:
                    applied += len(edits) + len(glyph_edits)
                    edits, glyph_edits = [], []
                text = positioned or _plain_page_text(page, boxes) or raw
                fallback_reasons[number] = reason
            else:
                text = located.text
                table_repairs += located.repairs
                if located.reread_cells:
                    reread_cells[number] = located.reread_cells
                applied += len(edits) - len(located.remaining)
                edits = located.remaining
                applied += len(glyph_edits) - len(located.glyphs)
                glyph_edits = located.glyphs
                recovered_formulas += recovery.recovered
                omitted_formulas += recovery.omitted
                if recovery.omitted:
                    omitted_formula_pages.append(number)
                if _interleaved_columns(boxes, page.rect.width):
                    column_warnings.append(number)

            text, glyphs = pdf_hints.apply_edits(text, glyph_edits, in_tags=True)
            text, placed = pdf_hints.apply_edits(text, edits)
            if not reason:
                text = located.restore(text)
            applied += glyphs + placed
            for ch, decoded in residual.items():
                text = text.replace(ch, decoded)
            review = False
            reference = source.reference if source and source.reliable else ""
            if invisible:
                text, restored, review = restore_uncertainty(page, text, reference)
                symbol_repairs += restored
            if reference:
                text, restored = quality.restore_notation(reference, text)
                symbol_repairs += restored
            text = _UNKNOWN_GLYPH.sub("\ufffd", text)
            if keep_page_figures and not keep_figure_text:
                # The recovered column belongs to the article. Drop the
                # layout engine's wrapper, retaining the text inside.
                text = sciformat._FIGURE_TEXT.sub(lambda m: "\n\n" + m[1].strip() + "\n\n", text)
            text = sciformat.postprocess(
                text, accent_words=hints.accent_words,
                extra_accents={"�" if ord(ch) < 32 else ch for ch in hints.accent_chars},
                scripts=scripts, keep_figure_text=keep_page_figures,
                fffd_guess=hints.fffd_guess(), guess_glyphs=guess_glyphs,
            )
            if not reason:
                for token, excerpt in recovery.excerpts.items():
                    text = text.replace(token, excerpt)
            expected = quality.symbols(raw)
            expected |= quality.symbols(" ".join(e.replacement for e in hints.edits.get(index, ())))
            if source:
                expected |= quality.symbols(source.reference)
            if review or expected - quality.symbols(text):
                symbol_warnings.append(number)
            if page_separators:
                text = f"<!-- page {number} -->\n\n{text}"
            pages_md.append(text.strip())

    body = "\n\n".join(pages_md).strip()
    if len(pages_md) > 1:
        body = sciformat.restore_hyphens(body)
    body = _UNKNOWN_GLYPH.sub("\ufffd", body) + "\n"
    if not has_text or not body.strip():
        raise ExtractionError(
            f"Could not extract text from {path.name}."
        )
    return Result(
        markdown=body,
        pages=page_count,
        edits_applied=applied,
        edits_found=sum(len(e) for e in hints.edits.values())
        + sum(len(e) for e in hints.glyph_edits.values()),
        metadata=metadata,
        article=article,
        table_regions=table_regions,
        table_repairs=table_repairs,
        reread_cells=reread_cells,
        tables=quality.table_count(body),
        column_warnings=column_warnings,
        textless_pages=hints.textless_pages,
        ocr_layer_pages=invisible_pages,
        existing_ocr_pages=existing_pages,
        ocr_processed_pages=sorted(processed),
        text_fallback_pages=list(fallback_reasons),
        fallback_reasons=fallback_reasons,
        symbol_repairs=symbol_repairs,
        symbol_warnings=symbol_warnings,
        unresolved_glyphs=body.count("\ufffd"),
        omitted_formulas=omitted_formulas,
        omitted_formula_pages=omitted_formula_pages,
        recovered_formulas=recovered_formulas,
    )


def _interleaved_columns(boxes, width):
    """Flag alternating wide left/right paragraphs in the converter's reading order."""
    previous, switches = None, 0
    for box in boxes:
        if box.get("class") != "text" or not box.get("bbox"):
            continue
        left, top, right, bottom = box["bbox"]
        if right - left < width * 0.24 or bottom - top < 18:
            continue
        side = "left" if right <= width * 0.52 else "right" if left >= width * 0.48 else None
        if side is None:
            previous, switches = None, 0
        else:
            if previous and side != previous:
                switches += 1
                if switches >= 3:
                    return True
            previous = side
    return False


def _is_invisible_text_layer(page) -> bool:
    """An all-invisible text layer is consistent with text added by OCR.

    Visible text that a layout parser omitted must not be reported as OCR.
    MuPDF's trace type 3 means invisible text (PDF rendering mode 3).
    """
    spans = [span for span in page.get_texttrace() if span.get("chars")]
    return bool(spans) and all(span.get("type") == 3 for span in spans)
