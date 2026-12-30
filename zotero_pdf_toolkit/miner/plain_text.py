"""Reconstruct a single page when the Markdown layout is unreliable."""
from __future__ import annotations

from dataclasses import dataclass
import re


@dataclass
class PageLine:
    left: float
    top: float
    right: float
    bottom: float
    text: str
    block: int
    table: bool = False
    detail: dict | None = None

    @property
    def height(self):
        return self.bottom - self.top

    @property
    def y(self):
        return (self.bottom + self.top) / 2


def page_lines(page, *, spans=False):
    """Yield the text and bounding box of each nonempty line of the text layer."""
    # A MuPDF block can contain several adjacent cells on the *same* row.
    # Keep their actual coordinates and avoid loading the scanned page image.
    if hasattr(type(page), "get_textpage"):
        import pymupdf

        flags = pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_PRESERVE_IMAGES
        data = page.get_text("rawdict" if spans else "dict", sort=True, flags=flags)
        for i, block in enumerate(data["blocks"]):
            for line in block.get("lines", ()):
                if spans:
                    for span in line["spans"]:
                        span["text"] = "".join(c["c"] for c in span["chars"])
                text = "".join(span["text"] for span in line["spans"]).strip()
                if text:
                    yield PageLine(*line["bbox"], text, i, detail=line if spans else None)
        return

    # Block-only readers do not expose individual line coordinates.
    for i, block in enumerate(page.get_text("blocks", sort=True)):
        if block[6] != 0:
            continue
        left, top, right, bottom, text = block[:5]
        parts = text.strip().splitlines()
        for n, part in enumerate(parts):
            height = (bottom - top) / len(parts)
            if part.strip():
                yield PageLine(left, top + n * height, right, top + (n + 1) * height, part.strip(), i)


def _column_order(lines, width):
    """Only reorder overlapping columns with several prose lines on each side."""
    left = [line for line in lines if line.left < width * .48]
    right = [line for line in lines if line.left >= width * .48]

    def prose(column):
        return sum(line.right - line.left >= width * .2 and " " in line.text for line in column) >= 2

    if (prose(left) and prose(right)
            and max(left[0].top, right[0].top) < min(left[-1].bottom, right[-1].bottom)
            and max(line.right for line in left) < min(line.left for line in right)):
        return left + right
    return lines


def _short_mark(a, b):
    """A dash can have a tiny ink box but the same baseline as its row."""
    if not a.detail or not b.detail:
        return False
    small, other = sorted((a, b), key=lambda c: c.height)
    if small.height > .6 * other.height:
        return False
    spans = small.detail["spans"]
    if len(spans) != 1 or spans[0]["text"].strip() not in ("-", "−", "–", "—"):
        return False
    body = max(other.detail["spans"], key=lambda s: s["size"])
    return abs(spans[0]["origin"][1] - body["origin"][1]) <= .1 * body["size"]


def page_rows(lines):
    """Keep side-by-side cells in x order despite small OCR baseline offsets."""
    row = []
    for line in sorted(lines, key=lambda line: line.y):
        if (row and line.y - row[0].y >= .4 * min(row[0].height, line.height)
                and not _short_mark(row[0], line)):
            yield sorted(row, key=lambda cell: cell.left)
            row = []
        row.append(line)
    if row:
        yield sorted(row, key=lambda cell: cell.left)


def _reading_order(lines, width, tables):
    # Full-width headings and tables delimit independent two-column regions.
    run = []
    for row in page_rows(lines):
        for line in row:
            x = (line.left + line.right) / 2
            line.table = len(row) > 2 or any(
                x0 <= x <= x1 and y0 <= line.y <= y1 for x0, y0, x1, y1 in tables
            )
        if any(line.table or line.left < width * .48 and line.right > width * .52 for line in row):
            yield from _column_order(run, width)
            run.clear()
            yield from row
        else:
            run.extend(row)
    yield from _column_order(run, width)


def _adjacent(a, b):
    if a.table or b.table:
        return False
    height = min(a.height, b.height)
    if height <= 0:
        return a.block == b.block
    return (
        max(a.height, b.height) <= 1.7 * height
        and .4 * height < b.y - a.y
        and b.top - a.bottom <= .8 * height
        and abs(a.left - b.left) <= 1.5 * height
        and max(a.left, b.left) < min(a.right, b.right)
    )


_COMPOUND_PREFIXES = {"high", "low", "well", "long", "short", "real", "full", "self", "cross"}


def _word_break(a, b, compounds):
    first = re.search(r"([^\W\d_]+)([-\u00ad‐‑])$", a.text)
    second = re.match(r"[^\W\d_]+", b.text)
    if not first or not second or not second[0][0].islower():
        return None
    word, mark = first.groups()
    if mark == "\u00ad":
        return ""
    # Keep explicit typographic hyphens, qualifiers (X-ray, p-type),
    # common compounds and spellings attested elsewhere on this page.
    if (mark != "-" or len(word) == 1 or not word.islower()
            or word in _COMPOUND_PREFIXES or (word, second[0]) in compounds):
        return mark
    return ""


def plain_page_text(page, page_boxes=(), *, lines=None) -> str:
    """Join wrapped words only within this page, column and text region."""
    if lines is None:
        lines = list(page_lines(page))
    if not lines:
        return ""
    width = getattr(getattr(page, "rect", None), "width", None)
    if not isinstance(width, (int, float)):
        width = min(line.left for line in lines) + max(line.right for line in lines)
    tables = [box["bbox"] for box in page_boxes if box.get("class") == "table" and box.get("bbox")]
    ordered = list(_reading_order(lines, width, tables))
    compounds = set(re.findall(r"([^\W\d_]+)-([^\W\d_]+)", "\n".join(line.text for line in lines).casefold()))
    parts = [ordered[0].text]
    for prev, line in zip(ordered, ordered[1:]):
        mark = _word_break(prev, line, compounds) if _adjacent(prev, line) else None
        if mark is not None:
            parts[-1] = parts[-1][:-1] + mark
        elif prev.block != line.block:
            parts.append("\n\n")
        elif (prev.table or line.table) and line.y - prev.y > .4 * prev.height:
            parts.append("\n")
        else:
            parts.append(" ")
        parts.append(line.text)
    return "".join(parts)
