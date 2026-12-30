"""Read a table printed sideways on an otherwise upright page."""
from __future__ import annotations

from dataclasses import replace
from statistics import median

from .plain_text import page_rows


def _turn(line, direction):
    """Project positions onto reading direction and baseline normal."""
    def point(p):
        return direction * p[1], -direction * p[0]

    def box(b):
        a, t = point(b[:2])
        r, f = point(b[2:])
        return min(a, r), min(t, f), max(a, r), max(t, f)

    def rotate(item):
        result = dict(item, origin=point(item["origin"]))
        if "bbox" in item:
            result["bbox"] = box(item["bbox"])
        return result

    detail = dict(line.detail, dir=(1, 0), spans=[])
    for span in line.detail["spans"]:
        new = rotate(span)
        new["chars"] = [rotate(c) for c in span.get("chars", ())]
        detail["spans"].append(new)
    left, top, right, bottom = box((line.left, line.top, line.right, line.bottom))
    return replace(line, left=left, top=top, right=right, bottom=bottom, detail=detail)


def _columns(lines, height):
    """Require a full-height gutter and a label above each data column."""
    columns = []
    right = None
    for line in sorted(lines, key=lambda l: l.left):
        if right is None or line.left > right + height:
            columns.append([])
        columns[-1].append(line)
        right = max(right, line.right) if right is not None else line.right
    if len(columns) < 2:
        return []
    top = min(l.y for l in lines)
    groups = []
    for column in columns:
        if not groups or min(l.y for l in column) < top + .6 * height:
            groups.append(column)
        elif (len(groups) >= 2 and max(l.right-l.left for l in column) < 4 * height
              and min(l.left for l in column) - max(l.right for l in groups[-1]) < 2 * height):
            # A small legend beside a graphic may have its own gutter.
            groups[-1].extend(column)
        else:
            return []
    return groups


def recover(page, lines, original, fonts):
    """Recover a uniformly rotated grid with an unambiguous row label column."""
    from . import layout

    if len(lines) < 6 or not all(l.detail for l in lines):
        return None
    directions = {l.detail.get("dir", (1, 0))[1] for l in lines}
    if len(directions) != 1 or abs(next(iter(directions))) != 1:
        return None
    parsed = layout._parsed_grid(original)
    if not parsed:
        return None
    direction = directions.pop()
    lines = [_turn(l, direction) for l in lines]
    height = median(l.height for l in lines)
    if height <= 0:
        return None
    columns = _columns(lines, height)
    if len(columns) < 2:
        return None
    anchors = sorted(columns[0], key=lambda l: l.y)
    top = min(l.y for l in lines)
    if anchors[0].y - top < .6 * height:
        anchors = anchors[1:]
    if (len(anchors) < 2 or any(b.y - a.y < .8 * height for a, b in zip(anchors, anchors[1:]))
            or not all(any(abs(c.y - a.y) < .55 * height for c in columns[-1]) for a in anchors)):
        return None

    # A transposed Markdown table need not have the same cell boundaries,
    # but must contain the same glyphs. Never discard an unrelated note.
    def key(s):
        return layout._flat(layout._BAD_CODE.sub("�", s)).replace("|", "")

    if sorted("".join(key(c) for row in parsed for c in row)) != sorted("".join(key(l.text) for l in lines)):
        return None

    grid = [[""] * len(columns) for _ in range(len(anchors)+1)]
    for j, column in enumerate(columns):
        # A collection of single letters scattered among vector strokes
        # is a drawing. Concatenating atom labels invents a chemical formula.
        fragments = [l for l in column if len(l.text.strip()) <= 3 and not l.text[:1].isdigit()]
        diagram = False
        if (j and len(fragments) >= 8 and len(fragments) > len(column) / 2
                and len({round(l.left / height) for l in fragments}) >= 3):
            lo, hi = min(l.left for l in column), max(l.right for l in column)
            bottom = max(l.bottom for l in lines)
            diagram = sum(lo <= direction * (r.y0+r.y1)/2 <= hi and
                          top <= -direction * (r.x0+r.x1)/2 <= bottom and
                          max(r.height, r.width) <= 5 * height
                          for r in (d["rect"] for d in page.get_drawings())) >= 6
        cells = [[] for _ in grid]
        for c in column:
            index = sum(c.y >= a.y - .55 * height for a in anchors)
            cells[index].append(c)
        for i, cell in enumerate(cells):
            pieces = []
            if i and diagram and any(l in fragments for l in cell):
                pieces.append("Diagram (see PDF)")
                cell = [l for l in cell if l not in fragments]
            for row in page_rows(cell):
                pieces.append(" ".join(layout._render(l, fonts) for l in row))
            grid[i][j] = "<br>".join(pieces)
    return layout._markdown_grid(grid)
