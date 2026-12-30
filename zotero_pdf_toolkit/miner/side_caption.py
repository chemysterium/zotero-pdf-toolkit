"""Separate margin captions misclassified as a column of a nearby table."""
import re


_FIGURE = re.compile(r"^(?:fig\.?|figure)\s+\d+\b", re.I)


def recover(rows, original, fonts):
    """Split a left table caption and a later figure caption from a grid."""
    from . import layout

    if not rows or not rows[0] or not layout._CAPTION.match(rows[0][0].text):
        return None
    anchor = rows[0][0]
    margin, data = [], []
    for row in rows:
        if abs(row[0].left - anchor.left) < anchor.height:
            margin.append(row[0])
            row = row[1:]
        if row:
            data.append(row)
    figures = [i for i, line in enumerate(margin) if _FIGURE.match(line.text)]
    if len(figures) != 1 or len(data) < 3:
        return None
    split = figures[0]
    if (margin[split].top <= max(c.bottom for c in data[-1])
            or max(c.right for c in margin) + 2 >= min(row[0].left for row in data)):
        return None

    parsed = layout._parsed_grid(original)
    body = [row[1:] for row in parsed if any(row[1:])]
    if not body or len(body[0]) < 2 or len(data) != len(body):
        return None

    # Check every cell independently, including raw codes of legacy fonts.
    # The converter may have split the caption across several adjacent rows.
    def raw(line):
        return layout._flat(layout._BAD_CODE.sub("�", line.text))

    if "".join(map(raw, margin)) != "".join(layout._flat(row[0]) for row in parsed):
        return None
    if any(list(map(raw, row)) != list(map(layout._flat, cells)) for row, cells in zip(data, body)):
        return None
    if not layout._align(data):
        return None
    grid = [[layout._render(c, fonts) for c in row] for row in data]
    if not layout._data_grid(grid, caption=True):
        return None

    def caption(lines):
        return " ".join(layout._render(c, fonts) for c in lines)

    result = "\n\n".join((caption(margin[:split]), layout._markdown_grid(grid), caption(margin[split:])))
    if layout._scripts(layout._decoded_layout(rows, original)) - layout._scripts(result):
        return None
    return result
