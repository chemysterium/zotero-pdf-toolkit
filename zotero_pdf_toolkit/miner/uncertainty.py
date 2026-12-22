"""Verify candidate OCR errors against the sign printed on the page."""
from __future__ import annotations

import re
from collections import defaultdict

import pymupdf
from PIL import Image


# The layout converter may add spaces or reorder cells. Anchor each sign by
# both complete numbers, including the fractional parts of decimal values.
_PAIR = re.compile(r"(?<!\d)(?<!\d[.,])(?=(\d+(?:[.,]\d+)?)[ \t]*(\+)[ \t]*(\d+(?:[.,]\d+)?))")
_UNCERTAINTY = re.compile(r"(?<!\w)(\d+(?:[.,]\d+)?)[ \t]*±[ \t]*(\d+(?:[.,]\d+)?)(?!\w)")
_NUMBER = re.compile(r"(?<!\w)(?<!\d[.,])\d+(?:[.,]\d+)?(?!\w)")


def _row(pixels: bytes) -> str:
    """Classify a horizontal slice of the ink as a bar, stem, gap or noise."""
    width = len(pixels)
    dark = pixels.count(255)
    if not dark:
        return " "
    if len(pixels.strip(b"\0")) != dark:  # disconnected strokes
        return "?"
    if dark >= 0.8 * width:
        return "h"
    center = pixels.index(255) + dark / 2
    if dark <= 0.34 * width and abs(center - width / 2) <= 0.1 * width:
        return "v"
    return "?"


def _printed_sign(display, bbox, scale=4) -> str | None:
    rect = pymupdf.Rect(bbox)
    if not (0 < rect.width <= 48 and 0 < rect.height <= 72):
        return None
    # Leave a margin so we can reject table rules extending past the sign.
    padding = 0.05 * rect.width
    pix = display.get_pixmap(matrix=pymupdf.Matrix(scale, scale), colorspace=pymupdf.csGRAY,
                             clip=rect + (-padding, 0, padding, 0))
    if not pix.width or not pix.height:
        return None
    ink = Image.frombytes("L", (pix.width, pix.height), pix.samples).point(lambda v: 255 if v < 128 else 0)
    box = ink.getbbox()
    if not box or min(box[0], box[1], pix.width - box[2], pix.height - box[3]) == 0:
        return None
    ink = ink.crop(box)
    width, height = ink.size
    if min(width, height) < 10 or not 0.6 <= width / height <= 1.25:
        return None
    data = ink.tobytes()
    profile = "".join(_row(data[i:i + width]) for i in range(0, len(data), width))
    # An unbroken central stem crosses the first bar. A second bar at the
    # bottom can touch the stem (serif fonts) or be separated by a small gap.
    shape = re.fullmatch(r"(v+)(h+)(v+)( *)(h*)", profile)
    if not shape:
        return None
    top, crossbar, bottom, gap, minus = map(len, shape.groups())
    if min(top, bottom) < 0.22 * height or max(crossbar, gap, minus) > 0.22 * height:
        return None
    return "±" if minus else "+"


def restore_uncertainty(page, markdown: str, reference: str = "") -> tuple[str, int, bool]:
    """Return Markdown, verified changes and whether an OCR sign needs review."""
    targets = defaultdict(list)
    for match in _PAIR.finditer(markdown):
        targets[match[1], match[3]].append(match.start(2))
    # Tesseract can also join a measurement into a single number. Only
    # investigate it when the digital source has exactly these operands
    # and does not also use that number literally. Still require image proof.
    literals = set(_NUMBER.findall(reference))
    candidates = defaultdict(set)
    for left, right in _UNCERTAINTY.findall(reference):
        merged = left + "4" + right
        if merged not in literals:
            candidates[merged].add(len(left))
    for match in _NUMBER.finditer(markdown):
        if len(candidates.get(match[0], ())) == 1:
            targets[match[0]].append(match.start() + next(iter(candidates[match[0]])))
    if not targets:
        return markdown, 0, False
    if page.rotation:
        return markdown, 0, True

    evidence = defaultdict(list)
    try:
        display = page.get_displaylist(annots=False)
        flags = pymupdf.TEXTFLAGS_RAWDICT & ~pymupdf.TEXT_PRESERVE_IMAGES
        for block in page.get_text("rawdict", flags=flags)["blocks"]:
            for line in block.get("lines", []):
                chars = [c for span in line["spans"] for c in span["chars"]]
                text = "".join(c["c"] for c in chars)
                for match in _PAIR.finditer(text):
                    key = match[1], match[3]
                    if key in targets:
                        bbox = chars[match.start(2)]["bbox"]
                        sign = _printed_sign(display, bbox) if line["dir"] == (1, 0) else None
                        evidence[key].append(sign)
                for match in _NUMBER.finditer(text):
                    if match[0] in targets:
                        position = match.start() + next(iter(candidates[match[0]]))
                        bbox = chars[position]["bbox"]
                        sign = _printed_sign(display, bbox, scale=5) if line["dir"] == (1, 0) else None
                        evidence[match[0]].append(sign)
    except (RuntimeError, ValueError, OSError):
        # A damaged image must not abort export or allow a partial match.
        return markdown, 0, True

    result = list(markdown)
    changed = 0
    review = False
    for key, positions in targets.items():
        signs = evidence[key]
        if len(signs) != len(positions) or None in signs or len(set(signs)) != 1:
            review = True
        elif signs[0] == "±":
            for position in positions:
                result[position] = "±"
                changed += 1
    return "".join(result), changed, review
