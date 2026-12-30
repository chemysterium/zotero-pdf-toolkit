"""Check layout output against the text of the same PDF page."""

from __future__ import annotations

import re
import unicodedata
from collections import Counter, defaultdict

from markdown_it import MarkdownIt

from . import sciformat, layout


_MARKDOWN = MarkdownIt("commonmark").enable("table")
_SYMBOLS = set("±°" + sciformat.SUP_CHARS + sciformat.SUB_CHARS)
for _block in (range(0x0370, 0x0400), range(0x1F00, 0x2000)):
    _SYMBOLS.update(c for c in map(chr, _block) if c.isalpha() and unicodedata.name(c, "").startswith("GREEK "))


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
        marked, current = symbols(original), symbols(token)
        if not current < marked or not any(c.isdigit() or c in "µμ" for c in original):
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


def repair_tables(page, chunk: dict, markdown: str) -> tuple[str, int]:
    """Repair tables independently of the rest of the PDF extraction pipeline."""
    result = layout.localize(page, chunk, markdown)
    return result.restore(result.text), result.repairs
