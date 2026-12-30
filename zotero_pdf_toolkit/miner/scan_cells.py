"""Conservative cell-level rereading of existing OCR layers.

The caller supplies a detected table from an OCR page. No page content,
PDF bytes or OCR text layer is modified. Tesseract receives a small crop
through stdin and is never restricted to a digit whitelist.
"""
from __future__ import annotations

import io
import os
import re
import subprocess
from collections import defaultdict

from PIL import Image, ImageOps
import pymupdf


_NUMBER = re.compile(r"[+\-−]?[0-9]+(?:[.,][0-9]+)?")
_SUSPECT = re.compile(r"[A-Za-z][0-9]{0,6}")
_MAX_CELLS = 8


def _plain(cell):
    return cell.strip().strip("*_")


def _candidates(grid):
    """Require both numeric neighbours and a mostly numeric column."""
    for i, row in enumerate(grid):
        if not i or not any(_NUMBER.fullmatch(v) for v in row[1:]):
            continue
        for j, value in enumerate(row[1:], 1):
            if not _SUSPECT.fullmatch(value):
                continue
            peers = [r[j] for k, r in enumerate(grid) if k != i and r[j]]
            numbers = [v for v in peers if _NUMBER.fullmatch(v)]
            # A single-letter reading is weak evidence. Allow it only
            # among several other readings in the same numeric column.
            if len(numbers) >= 3 and 2 * len(numbers) >= len(peers):
                yield i, j, numbers
            elif (len(value) > 1 and len(grid) == 2 and len(numbers) == 1
                  and all(sum(bool(_NUMBER.fullmatch(v)) for v in r[1:]) >= 4 for r in grid)):
                # Some scans only have two data rows, the first of
                # which the Markdown converter has treated as a header.
                yield i, j, numbers


def _same_line(a, b):
    height = min(a[3]-a[1], b[3]-b[1])
    return abs((a[1]+a[3]) - (b[1]+b[3])) < .85 * height


def _locate(words, row, column, peers):
    """Bind the cell to a row using values, and to a column using x."""
    indices = [j for j, value in enumerate(row) if j and
               (_NUMBER.fullmatch(value) or _SUSPECT.fullmatch(value))]
    pattern = [row[j] for j in indices]
    shift = indices.index(column)
    matches = []
    for candidate in words[row[column]]:
        if not any(not _same_line(w, candidate) and
                   min(abs(w[0]-candidate[0]), abs(w[0]+w[2]-candidate[0]-candidate[2])/2) < 2
                   for v in peers for w in words[v]):
            continue
        aligned = sorted((w for v in set(pattern) for w in words[v] if _same_line(w, candidate)),
                         key=lambda w: w[0])
        if [w[4] for w in aligned] == pattern and aligned[shift] == candidate:
            matches.append(candidate)
    return matches[0] if len(matches) == 1 else None


def _read(page, rect, scale, command, language):
    crop = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), clip=rect,
                           colorspace=pymupdf.csGRAY, annots=False)
    img = Image.frombytes("L", (crop.width, crop.height), crop.samples)
    buf = io.BytesIO()
    ImageOps.expand(img, border=12, fill="white").save(buf, format="PNG")
    exe, env = command
    result = subprocess.run(
        [exe, "stdin", "stdout", "-l", language, "--psm", "7", "tsv"],
        input=buf.getvalue(), capture_output=True, timeout=5, env=env,
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
    )
    if result.returncode:
        return None
    lines = [s.split("\t") for s in result.stdout.decode("utf-8").splitlines() if s.startswith("5\t")]
    if len(lines) != 1 or len(lines[0]) != 12:
        return None
    confidence, reading = lines[0][-2:]
    if float(confidence) >= 90 and re.fullmatch(r"[0-9]{2,7}", reading):
        return reading
    return None


def repair(page, bbox, grid, language="eng"):
    """Return a new grid only for unambiguous, independently reread cells."""
    if (len(grid) < 2 or len(grid[0]) < 3 or any(len(row) != len(grid[0]) for row in grid)
            or page.rotation != 0):
        return grid
    plain = [[_plain(cell) for cell in row] for row in grid]
    candidates = list(_candidates(plain))
    if not candidates or len(candidates) > _MAX_CELLS:
        return grid

    # Import lazily. The OCR module uses the extractor for page selection.
    from ..ocr import tesseract_command
    from .extract import ExtractionError

    try:
        box = pymupdf.Rect(bbox)
        words = defaultdict(list)
        for word in page.get_text("words"):
            x, y, right, bottom, text = word[:5]
            if ((x+right)/2, (y+bottom)/2) in box:
                words[text].append(word)
        result = [row[:] for row in grid]
        command = None
        for i, j, peers in candidates:
            word = _locate(words, plain[i], j, peers)
            if not word:
                continue
            x, y, right, bottom = word[:4]
            if not (3 <= right-x <= 60 and 4 <= bottom-y <= 28):
                continue
            crop = pymupdf.Rect(x-1.6, y-1.3, right+1.6, bottom+1.3)
            # OCR boxes often include a margin of blank space. Reject
            # overlapping source words, not just overlapping padding.
            if any(w != word and pymupdf.Rect(w[:4]).intersects(pymupdf.Rect(word[:4]))
                   for group in words.values() for w in group):
                continue
            command = command or tesseract_command()
            first = _read(page, crop, 4, command, language)
            old = plain[i][j]
            if not first or (len(old) > 1 and not (len(first) == len(old) and first[1:] == old[1:])):
                continue
            if _read(page, crop, 6, command, language) == first:
                result[i][j] = grid[i][j].replace(old, first, 1)
        return result
    except (ExtractionError, OSError, subprocess.TimeoutExpired, ValueError, RuntimeError):
        # This optional check must not interrupt a conversion on systems
        # without the executable, language data or usable image geometry.
        return grid
