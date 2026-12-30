"""Bind scientific notation and table cells to their physical PDF locations."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field, replace
import re
from statistics import median, median_high
import unicodedata
from uuid import uuid4

from markdown_it import MarkdownIt

from . import advent, pdf_hints, positioned, rotated, sciformat, side_caption
from .plain_text import page_lines, page_rows, plain_page_text


_PARSER = MarkdownIt("commonmark").enable("table")
_CAPTION = re.compile(r"^(?:table|tab\.?|tabulka|tabelle|tableau)\s+(?:S?\d+|[IVX]+)\b", re.I)


def _contains(bbox, point):
    if not point:
        return False
    x0, y0, x1, y1 = bbox
    x, y = point
    return x0 <= x <= x1 and y0 <= y <= y1


def _stacked(prev, line):
    """Reunite a charge and a count printed above and below the same x."""
    spans = prev.detail["spans"]
    lower, *tail = line.detail["spans"]
    last = spans[-1]["text"].strip()
    sign = last in ("−", "-", "+")
    if not lower["text"].strip().isdigit() or not (sign or len(last) == 1 and last.isalpha()):
        return None
    split = len(spans) - 1
    if (sign and split and spans[split-1]["text"].strip().isdigit()
            and spans[split-1]["size"] <= 1.1 * spans[-1]["size"]):
        split -= 1
    if not split:
        return None
    base = max(spans[:split], key=lambda s: s["size"] if s["text"].strip() else 0)
    size, y = base["size"], base["origin"][1]
    upper = spans[split:]
    if (not .08 * size <= lower["origin"][1] - y <= .7 * size
            or abs(lower["origin"][0] - upper[0]["origin"][0]) > .18 * size
            or max(s["size"] for s in [lower, *upper]) > size * pdf_hints.SCRIPT_SIZE_RATIO
            or not all(.15 * size <= y - s["origin"][1] <= .7 * size for s in upper)):
        return None
    # Markdown writes the lower index first. Keep both original and
    # decoded glyphs in this order for local alignment.
    ordered = [*spans[:split], dict(lower, stacked=len(upper)), *upper, *tail]
    stacks = prev.detail.get("stacks", []) + [
        (lower["text"].strip(), "".join(s["text"].strip() for s in upper))
    ]
    return replace(prev, right=max(prev.right, line.right), top=min(line.top, prev.top),
                   bottom=max(line.bottom, prev.bottom),
                   text="".join(s.get("original", s["text"]) for s in ordered).strip(),
                   detail=dict(prev.detail, spans=ordered, stacks=stacks))


def _join_scripts(lines):
    """MuPDF may break a line between a lowered digit and a raised charge."""
    joined = []
    for line in sorted(lines, key=lambda l: l.left):
        if line.detail and re.match(r"[0-9+−-]", line.text):
            first = line.detail["spans"][0]
            for i, prev in enumerate(joined):
                if not prev.detail or line.left - prev.right > 1.5:
                    continue
                # When a subscript is printed below a charge the two
                # may share the same starting x coordinate.
                prior = prev.detail["spans"][-1]
                overlaps = abs(first["origin"][0] - prior["origin"][0]) <= 1.5
                if line.left < prev.right - 1:
                    if prev.top < line.bottom and prev.bottom > line.top:
                        stacked = _stacked(prev, line)
                        if stacked:
                            joined[i] = stacked
                            break
                    if not overlaps:
                        continue
                spans = prev.detail["spans"]
                base = max(spans, key=lambda s: s["size"])
                last = spans[-1]
                size, y = base["size"], base["origin"][1]
                if (max(first["size"], last["size"]) <= size * pdf_hints.SCRIPT_SIZE_RATIO
                        and pdf_hints.SUB_SHIFT * size <= last["origin"][1] - y <= .7 * size
                        and pdf_hints.SUP_SHIFT * size <= y - first["origin"][1] <= .7 * size):
                    joined[i] = replace(prev, right=line.right, top=min(line.top, prev.top),
                                        bottom=max(line.bottom, prev.bottom), text=prev.text + line.text,
                                        detail=dict(prev.detail, spans=spans + line.detail["spans"]))
                    break
            else:
                joined.append(line)
        else:
            joined.append(line)
    return list(page_rows(joined))


_SPLIT_CHARGE = re.compile(
    r"<sup>(\d{1,3})(?:</sup>[ \t]*(\d{1,3})<sup>(�|[+−-])([^<>|\n]*)</sup>"
    r"|(�|[+−-])</sup><br\s*/?>(\d{1,3})[ \t]*<sup>([)\]])</sup>)"
)


def _stacked_markup(rows, original):
    """Repair a misplaced closing tag only for confirmed stacked indices."""
    stacks = [pair for row in rows for c in row if c.detail
              for pair in c.detail.get("stacks", ()) if len(pair[1]) > 1]
    if not stacks:
        return original
    matches = list(_SPLIT_CHARGE.finditer(original))
    if len(matches) != len(stacks):
        return original
    for m, (sub, sup) in zip(matches, stacks):
        if (m[2] or m[6]) != sub or m[1] != sup[:-1] or (m[3] or m[5]) not in ("�", sup[-1]):
            return original
    for m, (sub, sup) in reversed(list(zip(matches, stacks))):
        value = f"<sub>{sub}</sub><sup>{sup}</sup>{m[4] if m[4] is not None else m[7]}"
        original = original[:m.start()] + value + original[m.end():]
    return original


def _decoded_lines(page, fonts):
    """Keep the original text for alignment, but render the decoded glyphs."""
    hints = pdf_hints.PdfHints(raw_symbol_fonts=set(fonts))
    decoder = None
    for line in page_lines(page, spans=True):
        if line.detail:
            if decoder is None:
                decoder = advent.PageDecoder(page.parent, page, {})
            pdf_hints.decode_line(line.detail, hints, decoder)
        yield line


def plain_with_notation(page, boxes, fonts):
    """Keep local script and font evidence even when layout extraction fails."""
    rows = _join_scripts(_decoded_lines(page, fonts))
    lines = [line for row in rows for line in row]
    if not lines or any(line.detail is None for line in lines):
        return ""
    for line in lines:
        line.text = pdf_hints.format_line(line.detail, fonts).strip()
    return plain_page_text(page, boxes, lines=lines)


def _render(line, fonts):
    if not line.detail:
        return line.text
    parts = pdf_hints.formatted_spans(line.detail, fonts)
    spans = line.detail["spans"]
    # A raised full-size period in a bracketed unit is a multiplication
    # dot. A true decimal point sits on the baseline and stays untouched.
    if "[" in line.text and "]" in line.text and "." in line.text:
        body = pdf_hints._body_span(spans)
        for i, span in enumerate(spans):
            if (span["text"].strip() == "." and parts[i].strip() == "." and 0 < i < len(parts)-1
                    and span["size"] >= .95 * body["size"] > 0
                    and .12 <= (pdf_hints._baseline(body) - pdf_hints._baseline(span)) / body["size"] <= .35
                    and spans[i+1]["text"].lstrip()[:1].isalpha()):
                parts[i] = parts[i].replace(".", "·")
    value = "".join(parts).strip()
    # Keep whole-cell emphasis without splitting a molecule into fragments
    # such as _H_2_O_ that leave literal underscores in Markdown readers.
    size = max(s["size"] for s in spans)
    flags = [s["flags"] for s in spans if s["size"] > size * pdf_hints.SCRIPT_SIZE_RATIO and s["text"].strip()]
    if flags and all(f & 16 for f in flags):
        return "**" + value + "**"
    if flags and all(f & 2 for f in flags):
        return "_" + value + "_"
    return value


def _align(rows):
    """Fit sparse rows to the anchors of complete rows, leaving gaps empty."""
    width = max(map(len, rows))
    full = [row for row in rows if len(row) == width]
    if width < 2 or (len(full) < 2 and len(full) < len(rows)):
        return []
    columns = list(zip(*full))
    bounds = [(min(c.left for c in col), max(c.right for c in col)) for col in columns]
    if any(a[1] + 2 >= b[0] for a, b in zip(bounds, bounds[1:])):
        return []
    result = []
    for row in rows:
        if len(row) == width:
            result.append(row)
            continue
        aligned = [None] * width
        for cell in row:
            # At least one edge or the centre must agree with a known column.
            choices = []
            for j, (left, right) in enumerate(bounds):
                if j and cell.left <= bounds[j - 1][1] + 2:
                    continue
                # A stand-alone group label can reach right up to the
                # second column when all its data cells are empty.
                clearance = 0 if len(row) == 1 and j == 0 else 2
                if j + 1 < width and cell.right >= bounds[j + 1][0] - clearance:
                    continue
                if min(abs(cell.left - left), abs(cell.right - right),
                       abs(cell.left + cell.right - left - right) / 2) <= cell.height:
                    choices.append(j)
            if len(choices) != 1 or aligned[choices[0]] is not None:
                return []
            aligned[choices[0]] = cell
        result.append(aligned)
    return result


def _wrapped_label(previous, row):
    """A hanging indent below a row label, not a new group or a footnote."""
    if len(previous) < 2 or len(row) != 1:
        return False
    label, line = previous[0], row[0]
    return (line.text[:1].islower() and label.text[:1].isalpha()
            and .45 * label.height <= line.left - label.left <= 1.55 * label.height
            and .8 * label.height <= line.height <= 1.2 * label.height
            and line.y - label.y <= 1.4 * label.height and line.right < previous[1].left)


def _grid(rows, fonts, parsed):
    # A two-level header can put a shared title over the rightmost
    # columns and a separate row of labels over the left ones. Do not
    # split that title at a column boundary in the middle of a word.
    if (len(rows) >= 5 and len(rows[0]) == 1 and len(rows[1]) >= 2
            and len(rows[1]) + 2 <= len(rows[2]) and parsed
            and len(parsed[0]) == len(rows[2])):
        title, labels, units = rows[0][0], rows[1], rows[2]
        first = next((i for i, c in enumerate(units) if c.left >= title.left - 2), len(units))
        if (len(labels) <= first <= len(units) - 2
                and abs(title.left + title.right - units[first].left - units[-1].right) <= title.height
                and labels[-1].right < title.left
                and rows[2][0].y - title.y <= 2.2 * title.height
                and all(abs(a.left + a.right - b.left - b.right) <= 1.5 * title.height
                        or abs(a.left - b.left) <= 2 for a, b in zip(labels, units))
                and _align(rows[2:])):
            head = [_render(c, fonts) for c in labels] + [""] * (len(units) - len(labels))
            head[first] = _render(title, fonts)
            grid = _grid(rows[2:], fonts, [])
            grid[0] = [(a + "<br>" if a else "") + b for a, b in zip(head, grid[0])]
            return grid
    aligned = _align(rows)
    if not aligned:
        return []
    centres = [median(c.y for c in row) for row in rows]
    gaps = [b - a for a, b in zip(centres, centres[1:])]
    spacing = median_high(gaps)
    result = []
    for i, row in enumerate(aligned):
        values = [_render(c, fonts) if c else "" for c in row]
        # A compact table can have identical spacing inside the heading
        # and between records. Preserve a matching multi-line heading.
        header_wrap = (i == 1 and parsed and len(parsed[0]) == len(row)
                       and any("<br" in cell for cell in parsed[0])
                       and all(_flat(a + b) == _flat(c)
                               for a, b, c in zip(result[0], values, parsed[0])))
        # A second line of units or a wrapped label must be much closer
        # than a data row and must continue an occupied cell.
        # A two-column table can have a heading centered above just the
        # second column. The following line supplies the labels or units.
        upper_label = (i == 1 and len(row) == 2 and not aligned[0][0]
                       and all(row) and gaps[0] <= 1.4 * rows[0][0].height
                       and len(rows) >= 4 and parsed and len(parsed[0]) == 1)
        if upper_label:
            result[-1] = [values[0], result[-1][1] + "<br>" + values[1]]
        elif header_wrap or (i > 1 and row[0] and _wrapped_label(rows[i-1], rows[i])) or (
                i and len(gaps) >= 2 and gaps[i-1] < .6 * spacing
                and all(not v or prev for v, prev in zip(values, result[-1]))
                and not any(re.match(r"[*_\s]*[+−-]?\d", v) for v in values)
                and (i == 1 or len(rows[i]) < len(row))):
            for j, value in enumerate(values):
                if value:
                    result[-1][j] += "<br>" + value
        else:
            result.append(values)
    return result


def _visible(text):
    text = unicodedata.normalize("NFC", sciformat.convert_scripts(text)).replace("µ", "μ")
    text = re.sub(r"<br\s*/?>", " ", text).replace(r"\|", "|")
    return " ".join(re.sub(r"[*_]", "", text).split())


def _key(text):
    return _visible(text).replace(" ", "")


def _flat(text):
    plain = re.sub(r"</?su[bp]>", "", _key(text))
    return unicodedata.normalize("NFKC", plain).replace("−", "-")


def _scripts(text):
    """Include explicit HTML for scripts that have no Unicode equivalent."""
    marked = sciformat.convert_scripts(text)
    result = Counter(c for c in marked if c in sciformat.SUP_CHARS + sciformat.SUB_CHARS)
    result.update(re.findall(r"<(su[bp])>([^<>]+)</\1>", marked))
    return result


def _data_grid(rows, caption):
    if len(rows) < 3 or any(len(cell) > 60 for row in rows for cell in row):
        return False
    header, *data = rows
    if sum(any(c.isalpha() for c in cell) for cell in header) < 2:
        return False
    numeric = sum(all(re.search(r"\d", cell) for cell in col) for col in zip(*data))
    return (len(header) >= 3 and numeric >= 2) or (caption and numeric >= 1)


def _markdown_grid(grid):
    def row(values):
        return "|" + "|".join(values) + "|"

    result = [row(cell.replace("\xa0", " ").replace("|", r"\|") for cell in cells) for cells in grid]
    result.insert(1, row(["---"] * len(grid[0])))
    return "\n".join(result)


def _parsed_grid(original):
    result = []
    for token in _PARSER.parse(original):
        if token.type == "tr_open":
            result.append([])
        elif token.type == "inline":
            if not result or token.level < 3:
                return []
            result[-1].append(token.content)
    return result


def _decoded_layout(rows, original):
    """Compare missing layout glyphs against their known PDF font mappings."""
    if "�" not in original:
        return original
    decoded = []
    for row in rows:
        for cell in row:
            if not cell.detail or not _BAD_CODE.search(cell.text):
                continue
            text = "".join(s["text"] for s in cell.detail["spans"]).strip()
            if len(text) != len(cell.text):
                return original
            decoded.extend(b for a, b in zip(cell.text, text) if _BAD_CODE.fullmatch(a))
    if len(decoded) == original.count("�") and len(set(decoded)) == 1 and decoded[0].isprintable():
        return original.replace("�", decoded[0])
    return original


def _prose_table(parsed, rows, fonts):
    """Recognize figure captions and the article-info/abstract layout."""
    if not parsed:
        return None
    if (len(parsed[0]) == 1 and all(len(r) == 1 for r in rows)
            and re.match(r"^(?:fig\.?|figure)\s*\d+", _visible(parsed[0][0]), re.I)):
        prose = " ".join(r[0].replace("<br>", " ") for r in parsed)
        if _flat(prose) == _flat(" ".join(row[0].text for row in rows)):
            return prose
    if (len(parsed) == 2 and [_flat(c).lower() for c in parsed[0]] == ["articleinfo", "abstract"]
            and "keywords" in _flat(parsed[1][0]).lower() and len(parsed[1][1]) > 200):
        aligned = _align(rows)
        if aligned and len(aligned[0]) == 2:
            return "\n\n".join(" ".join(_render(c, fonts) for c in column if c)
                               for column in zip(*aligned))
    return None


def _table(rows, original, labelled, caption, fonts):
    if len(rows) < 2:
        return None
    if labelled:
        separated = side_caption.recover(rows, original, fonts)
        if separated:
            return separated
    parsed = _parsed_grid(original) if labelled else []
    prose = _prose_table(parsed, rows, fonts)
    if prose and len(parsed[0]) == 1:
        return prose
    if max(map(len, rows)) < 2:
        return None
    before = after = ""
    if len(rows[0]) == 1 and _CAPTION.match(rows[0][0].text):
        # The layout engine may pack an entire multi-line caption into
        # the same cell as a narrow table. Keep the caption outside it.
        start = 1
        first = rows[0][0]
        while (start < len(rows) and len(rows[start]) == 1
               and abs(rows[start][0].left - first.left) < first.height
               and rows[start][0].y - rows[start-1][0].y < 1.6 * first.height):
            start += 1
        before = " ".join(_render(row[0], fonts) for row in rows[:start])
        rows = rows[start:]
        caption = True
    if (len(rows) > 1 and len(rows[-1]) == 1 and len(rows[-1][0].text.split()) >= 5
            and not _wrapped_label(rows[-2], rows[-1])):
        after = rows[-1][0].text
        rows = rows[:-1]
    if len(rows) < 2:
        return None
    grid = _grid(rows, fonts, parsed)
    if not grid or (not labelled and not _data_grid(grid, caption)):
        return None
    values = [_visible(c) for row in grid for c in row]
    cells = [_visible(c) for row in parsed for c in row]
    same_shape = len(parsed) == len(grid) and len(cells) == len(values)
    if same_shape and cells == values and not (before or after):
        return original
    # Avoid flattening explicit markup when the text layer has no usable
    # baseline information for an index supplied by the layout engine.
    # A script containing an unmapped code can be checked against the
    # decoded cell values only after the font has supplied that code.
    required = _scripts(_decoded_layout(rows, _stacked_markup(rows, original)))
    rendered = _scripts(" ".join(values))
    missing = required - rendered
    if missing:
        # A lost code in a script must have an independently positioned
        # replacement in the same kind of script, including adjacent digits.
        extra = rendered - required
        for token, count in missing.items():
            if not isinstance(token, tuple) or "�" not in token[1]:
                return None
            alphabet = sciformat.SUP_CHARS if token[0] == "sup" else sciformat.SUB_CHARS
            for ch in sorted(token[1], key=lambda v: v == "�"):
                replacement = next((v for v in extra if extra[v] >= count and isinstance(v, str) and v in alphabet
                                    and (ch == "�" or unicodedata.normalize("NFKC", v) == ch)), None)
                if replacement is None:
                    return None
                extra[replacement] -= count
    # Do not silently drop a caption, extra value or attached note. Permit
    # one corrupted reading only when the rest of the table aligns exactly.
    raw = before + "".join(c.text for row in rows for c in row) + after
    raw = _BAD_CODE.sub("�", raw)
    source = before + "".join(values) + after
    body = re.sub(r"(?m)^\s*\|(?:\s*:?-+:?\s*\|)+\s*$", "", original)
    content = Counter(_flat(body).replace("|", ""))
    # A raw Symbol font may appear as Latin codes in the layout. Either
    # those exact codes or their decoded Greek characters are legitimate.
    expected = [Counter(_flat(s).replace("|", "")) for s in (source, raw)]
    if not any(content == e or (labelled and content < e) for e in expected):
        mismatches = [(a, b) for a, b in zip(cells, values) if a != b]
        if not (same_shape and len(values) >= 6 and len(mismatches) == 1
                and all(mismatches[0]) and (content - expected[0]).total() <= 2
                and (expected[0] - content).total() > 0):
            return None
    return prose or "\n\n".join(s for s in (before, _markdown_grid(grid), after) if s)


_BAD_CODE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ue000-\uf8ff]")


def _keeps_scripts(old, new):
    """Compare tag positions, even if a publisher encodes a charge as a digit."""
    if not _scripts(old) - _scripts(new):
        return True
    if any(ch in sciformat.SUP_CHARS + sciformat.SUB_CHARS for ch in old):
        return False
    _, before = positioned._target(old)
    _, after = positioned._target(new)
    return len(before) == len(after) and all(
        not a or a == b or (old[i] == "." and new[j] == "·")
        for (i, a), (j, b) in zip(before, after)
    )


def _local_cells(rows, original, current, fonts):
    """Repair individual cells when the complete table could not be rebuilt."""
    parsed = _parsed_grid(original)
    if not parsed or not rows or len(parsed[0]) < 2:
        return current
    result = _parsed_grid(current)
    if list(map(len, parsed)) != list(map(len, result)):
        return current
    changed = False
    width = len(parsed[0])

    def raw(c):
        return _flat(_BAD_CODE.sub("�", c.text))

    # A complete row with identical raw text in every cell establishes
    # correspondence even when another row has an ambiguous footnote.
    if len(rows) == len(parsed):
        for physical, source, out in zip(rows, parsed, result):
            if len(physical) != width or list(map(raw, physical)) != list(map(_flat, source)):
                continue
            for j, (c, old) in enumerate(zip(physical, source)):
                if not c.detail or re.search(r"\]\(|<br|\x60|\\\|", old):
                    continue
                new = _render(c, fonts)
                if (_visible(new) != _visible(out[j]) and _keeps_scripts(old, new)
                        and (_scripts(new) or any(s.get("original", s["text"]) != s["text"]
                                                  for s in c.detail["spans"]))):
                    out[j] = new
                    changed = True

    # A spanning title is sometimes cut into two or more unrelated
    # fragments. Only join an exact, unique PDF line in the header.
    header = parsed[0]
    candidates = [c for r in rows[:2] for c in r]
    counts = Counter(raw(c) for c in candidates)
    for cell in candidates:
        key = raw(cell)
        if not key or counts[key] != 1 or not any(ch.isalpha() for ch in key):
            continue
        runs = []
        for start in range(width):
            token = ""
            for end in range(start, width):
                part = header[end]
                if not part or re.search(r"\]\(|\x60|\\\|", part):
                    break
                token += _flat(part)
                if not key.startswith(token):
                    break
                if key == token:
                    runs.append((start, end))
                    break
        if len(runs) != 1:
            continue
        start, end = runs[0]
        old = "".join(header[start:end+1])
        if start == end and "<br" not in old:
            continue
        if end > start and (cell not in rows[0] or len(rows[0]) >= width):
            continue
        new = _render(cell, fonts)
        if _keeps_scripts(old, new) and _visible(new):
            result[0][start:end+1] = [new] + [""] * (end-start)
            changed = True
    return _markdown_grid(result) if changed else current


def _stacked_paragraph(rows, original, formatted):
    """Verify a damaged paragraph even if the PDF interleaves stacked digits."""
    if "�" not in original or "<sup>" not in original or not any(
        r[0].detail and r[0].detail.get("stacks") for r in rows
    ):
        return None
    target = _flat(original)
    cursor = 0
    lines = formatted.split("\n")
    if len(lines) != len(rows):
        return None
    for j, row in enumerate(rows):
        if not row[0].detail:
            return None
        spans = row[0].detail["spans"]
        skip = 0
        join_next = False
        for i, span in enumerate(spans):
            if skip:
                skip -= 1
                continue
            skip = span.get("stacked", 0)
            parts = [_flat(_BAD_CODE.sub("�", s.get("original", s["text"]))) for s in spans[i:i+1+skip]]
            if skip:
                # Only co-located indices can change order, never the
                # surrounding values, bases or signs within a charge.
                variants = ["".join(parts), "".join(parts[1:]) + parts[0]]
                if skip == 2:
                    variants.append(parts[1] + parts[0] + parts[2])
            else:
                variants = parts
            if not target.startswith(tuple(variants), cursor):
                if (i == len(spans)-1 and j+1 < len(rows) and parts[0].endswith("-")
                        and lines[j].endswith("-") and target.startswith(parts[0][:-1], cursor)):
                    lines[j] = lines[j][:-1]
                    join_next = True
                    cursor += len(parts[0])-1
                    continue
                return None
            cursor += sum(map(len, parts))
        if not join_next:
            lines[j] += " "
    return "".join(lines).strip() if cursor == len(target) else None


def _paragraph(rows, original, fonts):
    # Only replace plain prose in exact reading order. Keep layout formatting
    # for links, lists, multiple columns and paragraphs with missing text.
    heading = re.match(r"^#{1,6}\s+", original)
    prefix = heading[0] if heading else ""
    original = original[len(prefix):]
    if not rows or any(len(row) != 1 for row in rows) or re.search(r"\n\n|[\x60\[\]#|]|<!--", original):
        return None
    source = "\n".join(row[0].text for row in rows)
    formatted = "\n".join(_render(row[0], fonts) for row in rows)
    stacked = _stacked_paragraph(rows, original, formatted)
    if stacked:
        return prefix + stacked
    # The converter replaces unmapped codes and may join hyphenated
    # words. Accept a join only if the entire resulting paragraph agrees.
    source = _BAD_CODE.sub("�", source)
    if _flat(source) != _flat(original):
        source = re.sub(r"[-\u00ad]\n", "", source)
        formatted = re.sub(r"[-\u00ad]\n", "", formatted)
    if _flat(source) != _flat(original):
        return None
    formatted = formatted.replace("\n", " ")
    if _scripts(original) - _scripts(formatted):
        return None
    return prefix + formatted


@dataclass
class LocalLayout:
    """Keep located text out of subsequent page-wide pattern substitutions."""
    text: str
    remaining: list
    repairs: int = 0
    regions: dict = field(default_factory=dict)
    glyphs: list = field(default_factory=list)
    reread_cells: int = 0

    def restore(self, text, *, raw=False):
        for token, (formatted, source) in self.regions.items():
            text = text.replace(token, source if raw else formatted)
        return text


def localize(page, chunk, markdown, edits=(), glyphs=(), fonts=None, *, scan_language=None):
    """Reconstruct only regions verified against the underlying text layer."""
    result = LocalLayout(markdown, list(edits), glyphs=list(glyphs))
    fonts = fonts or set()
    source = chunk.get("text") or ""
    lines = None
    # Formula recovery can shift the converter's offsets. In that case use
    # only unique, unchanged slices. Reverse order preserves earlier offsets.
    for box in reversed(chunk.get("page_boxes", ())):
        kind, bbox = box.get("class"), box.get("bbox")
        if kind not in ("table", "text", "section-header", "title", "caption", "list-item") or not bbox or not box.get("pos"):
            continue
        start, end = box["pos"]
        original = source[start:end].strip()
        if not original:
            continue
        local = [e for e in result.remaining + result.glyphs if _contains(bbox, e.point)]
        if not local and kind != "table" and (kind != "text" or len(re.findall(r"\d+", original)) < 3):
            continue
        pos = source.find(original, start, end)
        if markdown != source:
            if markdown.count(original) != 1:
                continue
            pos = markdown.index(original)
        if result.text[pos:pos+len(original)] != original:
            continue
        if lines is None:
            lines = list(_decoded_lines(page, fonts))
        inside = [l for l in lines if _contains(bbox, ((l.left + l.right) / 2, l.y))]
        rows = _join_scripts(inside)
        corrected = _stacked_markup(rows, original)
        previous = source[:start].rstrip().split("\n")[-1].lstrip("#* ")
        value = rotated.recover(page, inside, original, fonts) if kind == "table" else None
        if value is None and kind in ("table", "text"):
            value = _table(rows, original, kind == "table", bool(_CAPTION.match(previous)), fonts)
        table_region = kind == "table" or value is not None
        if value is not None:
            if value != original:
                value = "\n\n" + value + "\n\n"
        elif local and kind not in ("table", "list-item"):
            value = _paragraph(rows, original, fonts)
        reference = "\n".join(l.text for l in inside)
        if value is None and (local or kind == "table"):
            value = positioned.transfer(rows, corrected, fonts) or corrected
            value = positioned.compose_accents(rows, value)
            if kind == "table":
                value = _local_cells(rows, original, value, fonts)
            if value == original:
                value = None
            # A caption can share its Markdown slice with a nearby paragraph.
            # Only the anchored spans were rewritten. Verify the whole slice.
            reference = original
        if kind == "table" and scan_language:
            from . import scan_cells

            grid = _parsed_grid(value or original)
            if grid:
                reread = scan_cells.repair(page, bbox, grid, language=scan_language)
                if reread != grid:
                    result.reread_cells += sum(a != b for r, s in zip(grid, reread) for a, b in zip(r, s))
                    value = "\n\n" + _markdown_grid(reread) + "\n\n"
        if value is None:
            continue
        if value != original and table_region:
            result.repairs += 1
        token = "ZOTEROLAYOUT" + uuid4().hex.upper()
        result.regions[token] = (value, reference)
        result.text = result.text[:pos] + token + result.text[pos+len(original):]
        result.remaining = [e for e in result.remaining if not _contains(bbox, e.point)]
        result.glyphs = [e for e in result.glyphs if not _contains(bbox, e.point)]
    return result
