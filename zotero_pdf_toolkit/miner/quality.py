"""Check layout output against the text of the same PDF page."""

from __future__ import annotations

import re
import unicodedata
from collections import Counter, defaultdict

from markdown_it import MarkdownIt

from . import sciformat
from .plain_text import page_lines, page_rows


_MARKDOWN = MarkdownIt("commonmark").enable("table")
_SYMBOLS = set("±μΩ°" + sciformat.SUP_CHARS + sciformat.SUB_CHARS)


def table_count(markdown: str) -> int:
    """Count tables a Markdown reader can actually render, excluding code."""
    if "|" not in markdown:
        return 0
    return sum(token.type == "table_open" for token in _MARKDOWN.parse(markdown))


def symbols(text: str) -> Counter:
    text = unicodedata.normalize("NFC", sciformat.convert_scripts(text)).replace("µ", "μ")
    return Counter(c for c in text if c in _SYMBOLS)


_NOTATION = re.compile(r"(?<!\w)(?<!\d[.,])[\w⁺⁻₊₋]+(?:[−-]\d+)?(?!\w|[.,]\d)")


def _flat(value):
    value = unicodedata.normalize("NFKC", value)
    return value.replace("μ", "u").replace("−", "-")


def restore_notation(reference: str, text: str) -> tuple[str, int]:
    """Reapply unambiguous typesetting from a healthy digital layer after forced OCR.

    All digits must match exactly. A flat spelling must have only one meaning
    on this page and occur at least as often in the source as in the OCR.
    """
    forms = defaultdict(set)
    expected = Counter()
    for token in _NOTATION.findall(reference):
        key = _flat(token)
        forms[key].add(token)
        expected[key] += 1
    actual = Counter(map(_flat, _NOTATION.findall(text)))
    changes = 0

    def restore(match):
        nonlocal changes
        token = match[0]
        key = _flat(token)
        if len(key) < 2 or actual[key] > expected[key] or len(forms[key]) != 1:
            return token
        original = next(iter(forms[key]))
        if not symbols(original) or symbols(token) or not any(c.isdigit() or c in "µμ" for c in original):
            return token
        changes += 1
        return original

    return _NOTATION.sub(restore, text), changes


def _tokens(text):
    # For comparisons only. Check explicit scripts separately, before NFKC
    # flattens them. Preserve the case of unit symbols and decimal points.
    text = re.sub(r"(?<=[a-z])[-\u00ad][ \t]*\n\s*(?=[a-z])", "", text)
    text = re.sub(r"</?su[bp]>|<br\s*/?>", " ", text)
    text = unicodedata.normalize("NFKC", text)
    return re.findall(r"\d+(?:[.,]\d+)*|[^\W\d_]+|[±+°%−]", text)


def fallback_reason(raw: str, markdown: str, *, check_order: bool = False) -> str:
    """Return a short diagnostic without including any article content."""
    if not markdown.strip():
        return "empty layout"
    if symbols(raw) - symbols(markdown):
        return "missing scientific symbols"
    expected, actual = _tokens(raw), _tokens(markdown)
    lost = Counter(expected) - Counter(actual)
    # Running headers, page numbers and figure labels may have been removed
    # deliberately. A single character-count cutoff rejects compact tables.
    if expected and (not actual or lost.total() > len(expected) * .30):
        return "incomplete text"
    numbers = sum(t[0].isdigit() for t in expected)
    missing = sum(n for t, n in lost.items() if t[0].isdigit())
    if missing and (missing > numbers * .20 or missing == numbers):
        return "missing numbers"
    if check_order:
        # Without geometry, require all source tokens in reading order for
        # table-only pages. Extra labels from the layout engine are allowed.
        stream = iter(actual)
        if any(token not in stream for token in expected):
            return "unverified table cells"
    return ""


def _grid(lines, bbox):
    """Only accept unambiguous rows of separate, horizontally aligned cells."""
    x0, y0, x1, y1 = bbox
    cells = [line for line in lines if x0 <= (line.left + line.right) / 2 <= x1 and y0 <= line.y <= y1]
    rows = list(page_rows(cells))
    if len(rows) < 2 or len(rows[0]) < 2 or any(len(row) != len(rows[0]) for row in rows):
        return []
    columns = list(zip(*rows))
    if any(max(c.right for c in left) + 2 >= min(c.left for c in right)
           for left, right in zip(columns, columns[1:])):
        return []
    return [[c.text for c in row] for row in rows]


def _cell_key(text):
    text = sciformat.convert_scripts(text)
    text = unicodedata.normalize("NFC", text).replace("µ", "μ")
    return re.sub(r"\s+|[*_]|<br\s*/?>", "", text).replace(r"\|", "|")


def _markdown_grid(rows):
    def row(values):
        return "|" + "|".join(values) + "|"

    result = [row(cell.replace("\xa0", " ").replace("|", r"\|") for cell in cells) for cells in rows]
    result.insert(1, row(["---"] * len(rows[0])))
    return "\n".join(result)


def _data_grid(rows):
    """Require a header and repeated numeric columns in an unlabelled region."""
    if len(rows) < 3 or len(rows[0]) < 3 or any(len(cell) > 60 for row in rows for cell in row):
        return False
    header, *data = rows
    if sum(any(c.isalpha() for c in cell) for cell in header) < 2:
        return False
    return sum(all(re.search(r"\d", cell) for cell in col) for col in zip(*data)) >= 2


def repair_tables(page, chunk: dict, markdown: str) -> tuple[str, int]:
    """Recover collapsed or misplaced cells only with corroborating PDF geometry.

    The converter's offsets refer to the unmodified chunk. Formula recovery
    may already have shifted them, so use a unique copy of the original region.
    """
    lines = None
    repairs = 0
    for box in chunk.get("page_boxes", ()):
        kind = box.get("class")
        if kind not in ("table", "text") or not box.get("bbox") or not box.get("pos"):
            continue
        start, end = box["pos"]
        original = (chunk.get("text") or "")[start:end].strip()
        if not original or (kind == "text" and len(re.findall(r"\d+", original)) < 4):
            continue
        if markdown.count(original) != 1:
            continue
        if lines is None:
            lines = list(page_lines(page))
        rows = _grid(lines, box["bbox"])
        if not rows or (kind == "text" and not _data_grid(rows)):
            continue
        # Never discard a title, a note, extra values, or text outside the
        # proposed grid. Compare flattened text as well as cell boundaries.
        values = [cell for row in rows for cell in row]
        source = " ".join(values)
        layout_tokens = Counter(_tokens(original))
        source_tokens = Counter(_tokens(source))
        if layout_tokens - source_tokens or (kind == "text" and layout_tokens != source_tokens):
            continue
        cells = [t.content for t in _MARKDOWN.parse(original) if t.type == "inline"]
        if (list(map(_cell_key, cells)) == list(map(_cell_key, values))
                and len(original.splitlines()) == len(rows) + 1):
            continue
        if symbols(original) - symbols(source):
            continue
        markdown = markdown.replace(original, "\n\n" + _markdown_grid(rows) + "\n\n")
        repairs += 1
    return markdown, repairs
