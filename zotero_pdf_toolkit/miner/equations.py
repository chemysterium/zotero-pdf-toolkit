"""Detect omitted layout formulas and optionally retain marked text excerpts.

These are text-layer excerpts, not reconstructed LaTeX or mathematical syntax.
Keep them out of prose cleanup: a caret or an underscore can carry meaning.
"""

from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import dataclass, field
from uuid import uuid4

from . import advent
from . import pdf_hints
from . import sciformat


@dataclass
class FormulaRecovery:
    text: str
    excerpts: dict[str, str] = field(default_factory=dict)
    recovered: int = 0
    omitted: int = 0
    sources: dict[str, str] = field(default_factory=dict)
    boxes: list = field(default_factory=list)

    def for_comparison(self, markdown: str) -> str:
        for token, source in self.sources.items():
            markdown = markdown.replace(token, source)
        return markdown


def formula_text(page, bbox, raw_symbol_fonts: set[str], font_cache: dict | None = None) -> str:
    """Read source glyphs within a formula box, keeping the extracted lines.

    Font and baseline repairs use the same pre-pass as article text. Always
    prefer Unicode scripts in these literal, fixed-width excerpts. Characters
    without Unicode script forms keep explicit HTML tags as literal notation.
    """
    import pymupdf

    if len(bbox) != 4 or not all(math.isfinite(float(value)) for value in bbox):
        raise ValueError("Invalid formula bounding box")
    clip = pymupdf.Rect(bbox)
    if clip.is_empty or clip.is_infinite:
        raise ValueError("Empty formula bounding box")
    flags = pymupdf.TEXTFLAGS_RAWDICT & ~pymupdf.TEXT_PRESERVE_IMAGES
    raw = page.get_text("rawdict", clip=clip, flags=flags, sort=True)
    decoder = advent.PageDecoder(page.parent, page, font_cache)
    hints = pdf_hints.PdfHints(raw_symbol_fonts=set(raw_symbol_fonts))
    lines = []
    for block in raw.get("blocks", []):
        for line in block.get("lines", []):
            pdf_hints.decode_line(line, hints, decoder)
            text = pdf_hints.format_line(line, hints.raw_symbol_fonts)
            text = sciformat.fix_degrees(sciformat.convert_scripts(text))
            if text.strip():
                lines.append(text.rstrip())
    return unicodedata.normalize("NFC", "\n".join(lines))


def _excerpt(text: str) -> str:
    # A source formula containing backticks cannot close its own fence.
    fence = "`" * max(3, 1 + max((len(run) for run in re.findall(r"`+", text)), default=0))
    return ("\n\n> PDF formula text — original layout is not reconstructed.\n\n"
            f"{fence}text\n{text}\n{fence}\n\n")


def recover_formulas(page, chunk: dict, raw_symbol_fonts: set[str], mode: str) -> FormulaRecovery:
    """Recover omitted formulas, including those marked for picture removal."""
    result = FormulaRecovery(chunk.get("text") or "")
    replacements = []
    font_cache = {}
    previous_end = -1
    for box in chunk.get("page_boxes", []):
        if box.get("class") != "formula":
            continue
        position = box.get("pos", ())
        valid = (isinstance(position, (list, tuple)) and len(position) == 2
                 and all(isinstance(value, int) for value in position)
                 and 0 <= position[0] <= position[1] <= len(result.text))
        if not valid or position[0] < previous_end:
            result.omitted += 1
            continue
        start, end = position
        previous_end = end
        existing = result.text[start:end].strip()
        hidden = sciformat._FIGURE_TEXT.fullmatch(existing)
        if existing and not hidden:
            continue  # A converter that already emitted text or an image needs no fallback.
        if mode != "text":
            if hidden:
                replacements.append((start, end, "\n\n"))
            result.omitted += 1
            continue
        try:
            text = formula_text(page, box.get("bbox", ()), raw_symbol_fonts, font_cache)
        except (ValueError, TypeError, RuntimeError):
            text = ""
        if not text.strip() and hidden:
            text = hidden.group(1).strip()
        if not text.strip():
            result.omitted += 1
            continue
        token = "ZOTEROPDFFORMULA" + uuid4().hex.upper()
        result.excerpts[token] = _excerpt(text)
        # Compare the same encoding as the surrounding layout. Decoding
        # a legacy minus sign can otherwise look like a lost numeral.
        result.sources[token] = hidden.group(1) if hidden else text
        if box.get("bbox"):
            result.boxes.append(box["bbox"])
        replacements.append((start, end, token))
        result.recovered += 1
    for start, end, token in reversed(replacements):
        result.text = result.text[:start] + token + result.text[end:]
    return result
