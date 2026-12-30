"""Transfer PDF glyph and script positions into a matching Markdown region."""

from __future__ import annotations

import re
import unicodedata
from difflib import SequenceMatcher

from . import pdf_hints, sciformat


_MARKUP = re.compile(
    r"(?m)^[ \t]*\|(?:[ \t]*:?-+:?[ \t]*\|)+[ \t]*$"
    r"|</?su[bp]>|<br\s*/?>|(?<=\])\([^\n)]*\)|(?=\\\|)\\"
)
_UNMAPPED = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ue000-\uf8ff]")


def _key(ch):
    """Width and ligatures may differ. Never equate Greek with Latin."""
    if ch.isspace() or ch in "*_|[]\u00ad":
        return ""
    if ch in ("–", "−"):
        return "-"
    if _UNMAPPED.fullmatch(ch):
        return "�"
    return unicodedata.normalize("NFKC", ch)


def _target(markdown):
    """Index visible characters without disturbing emphasis, links or cell breaks."""
    stream, offsets = [], []
    start, tag = 0, ""
    for match in [*_MARKUP.finditer(markdown), None]:
        end = match.start() if match else len(markdown)
        for i in range(start, end):
            key = _key(markdown[i])
            stream.append(key)
            offsets.extend([(i, tag)] * len(key))
        if match:
            start = match.end()
            if match[0] in ("<sub>", "<sup>"):
                tag = match[0][1:4]
            elif match[0] in ("</sub>", "</sup>"):
                tag = ""
    return "".join(stream), offsets


def _source(rows, fonts):
    """Get edits by character offsets, never by the first matching spelling."""
    stream, edits = [], []
    for row in rows:
        for line in row:
            if not line.detail:
                return "", []
            parts = pdf_hints.formatted_spans(line.detail, fonts)
            for span, part in zip(line.detail["spans"], parts):
                raw = span.get("original", span["text"])
                start = len(stream)
                for ch in raw:
                    stream.extend(_key(ch))
                if not part.strip() or start == len(stream):
                    continue
                tag = re.fullmatch(r"<(su[bp])>([^<>]+)</\1>", part.strip())
                if tag or part.strip() != raw.strip():
                    edits.append((start, len(stream), tag[1] if tag else "", part.strip()))
            # A line-end hyphen may have been discarded on reflow.
            if line.text.endswith("-") and stream and stream[-1] == "-":
                stream[-1] = "\x00"
    return "".join(stream), edits


def _align(source, target, offsets):
    """Map unchanged runs; a moved footnote or heading cannot shift later cells."""
    if source.replace("\x00", "-") == target:
        return offsets
    plain = source.replace("\x00", "")
    if plain == target:
        matched = offsets
    elif len(plain) >= 16 and target.count(plain) == 1:
        start = target.index(plain)
        matched = offsets[start:start + len(plain)]
    else:
        # Bound the cost of matching tables and reject unrelated regions.
        if (min(len(plain), len(target)) < 12 or max(len(plain), len(target)) > 4096
                or abs(len(plain) - len(target)) > .1 * len(plain)):
            return None
        blocks = SequenceMatcher(None, plain, target, autojunk=False).get_matching_blocks()
        if sum(b.size for b in blocks) < .85 * max(len(plain), len(target)):
            return None
        matched = [None] * len(plain)
        for a, b, size in blocks:
            # A short run between displaced footnotes is usable when its
            # offset is unchanged and the same text occurs nowhere else.
            if size < (6 if a == b else 12):
                continue
            part = plain[a:a+size]
            if plain.find(part) == plain.rfind(part) and target.find(part) == target.rfind(part):
                matched[a:a+size] = offsets[b:b+size]
    stream = iter(matched)
    return [next(stream) if c != "\x00" else None for c in source]


def _accent_line(spans):
    """Return decoded text and positions of consumed, unmapped accent glyphs."""
    parts, marks = [], []
    length = 0
    for span in spans:
        part = span["text"]
        if not part.strip():
            if _UNMAPPED.search(span.get("original", "")):
                marks.append(length)
            # MuPDF can insert a space after an overprinted accent even
            # when the actual base letters touch. Keep genuine spaces.
            chars = span.get("chars", ())
            if (any(not c["c"] for c in chars)
                    and all(not c["c"] or c.get("synthetic") for c in chars)):
                continue
        parts.append(part)
        length += len(part)
    return "".join(parts), marks


def _accent_links(text, lines):
    """A displaced accent may follow the entire Markdown link, even a long one."""
    def restore(match):
        label = match[1]
        found = []
        for source, marks in lines:
            for pos in marks:
                # Require the accent at this position in the actual PDF.
                base = sciformat.skeleton(source[pos:pos+1])
                if len(base) != 1 or base == source[pos]:
                    continue
                # An earlier glyph pass may already have fixed the letter.
                for variant in (source, source[:pos] + base + source[pos+1:]):
                    start = variant.find(label, max(0, pos - len(label) + 1), pos + len(label))
                    if start != -1 and variant.count(label) == 1:
                        found.append(source[start:start+len(label)])
        if len(found) != 1:
            return match[0]
        return "[" + found[0] + match[2]

    return re.sub(r"(?<!!)\[([^\[\]\n]+)(\]\([^\n)]*\))<sup>�</sup>", restore, text)


def compose_accents(rows, text):
    """Rejoin a word split by styling around an overprinted accent."""
    if "�" not in text:
        return text
    words, lines = {}, []
    for row in rows:
        for line in row:
            if not line.detail:
                continue
            source, marks = _accent_line(line.detail["spans"])
            lines.append((source, marks))
            if not marks:
                continue
            for word in re.findall(r"[^\W\d_]+", source):
                key = sciformat.skeleton(word)
                if key != word:
                    words.setdefault(key, set()).add(word)
    if not words:
        return text

    if "](" in text:
        text = _accent_links(text, lines)
    visible = " ".join(source for source, _ in lines)
    accent = rf"<sup>[{sciformat._ACC}]</sup>"
    leading_mark = re.compile(rf".<sup>([{sciformat._ACC}])</sup>")

    def restore(match):
        # A leading letter can already be composed while its spacing
        # accent remains in a separate superscript. Require both to agree.
        value = match[1]
        initial = ""
        mark = leading_mark.match(value)
        if mark:
            initial = sciformat.compose(sciformat.skeleton(value[0]), sciformat.SPACING_ACCENTS[mark[1]])
            if not initial or value[0] not in (initial, sciformat.skeleton(initial)):
                return match[0]
            value = initial + value[mark.end():]

        def lookup(part):
            key = sciformat.skeleton(re.sub(r"[�* ]", "", part))
            options = words.get(key, ())
            if len(options) == 1:
                word = next(iter(options))
                if word.startswith(initial):
                    return word

        word = lookup(value)
        if word:
            return word + (match[2] if match.lastindex == 2 else "")
        # A bold, accented final letter can be followed by the next
        # word. Verify that boundary explicitly in the source text.
        split = re.fullmatch(r"(.+\*\*)( +[^\W\d_]+)", value)
        if split:
            candidate = lookup(split[1])
            if candidate and candidate + " " + split[2].lstrip() in visible:
                return candidate + split[2]
        return match[0]

    # Accept only exact words for which this very region has a single
    # composed spelling. Keep punctuation outside the word.
    letter = r"[^\W\d_]"
    text = re.sub(rf"((?:{letter}{accent} *)?{letter}+(?:� *\*\*{letter}\*\*(?: *{letter}+)?)+)", restore, text)
    return re.sub(r"([^\W\d_]+)([,.;]?)(?:<sup>�</sup>|�(?!\w))", restore, text)


def transfer(rows, original, fonts):
    """Patch only exact, unambiguous reading-order matches within one region.

    A PDF may break a sentence into many physical lines and fonts. The
    converter can also supply links, citation brackets and superscripts.
    Keep that structure even when it precludes rebuilding a plain paragraph.
    """
    if not rows or "\x60" in original or "<!--" in original:
        return None
    source, edits = _source(rows, fonts)
    if not edits:
        return None
    target, offsets = _target(original)
    offsets = _align(source, target, offsets)
    if offsets is None:
        return None

    changes = []
    for a, b, tag, rendered in edits:
        positions = offsets[a:b]
        if not positions or None in positions:
            continue
        left, right = positions[0][0], positions[-1][0] + 1
        segment = original[left:right]
        # An edit must never swallow column separators, styling or links.
        if (re.search(r"[|*_\[\]<>\n]", segment)
                or len({t for _, t in positions}) > 1
                or any(c in sciformat.SUP_CHARS + sciformat.SUB_CHARS for c in segment)):
            continue
        if tag and positions[0][1]:
            if tag != positions[0][1]:
                continue
            rendered = rendered[5:-6]  # the layout already supplied this tag
        if segment != rendered:
            changes.append((left, right, rendered))
    if not changes:
        return None
    result = original
    boundary = len(original)
    for left, right, value in reversed(changes):
        if right > boundary:
            return None
        result = result[:left] + value + result[right:]
        boundary = left
    return result
