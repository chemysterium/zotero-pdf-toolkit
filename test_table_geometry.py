"""Synthetic regression tests for reading tables from their PDF geometry."""

import unittest
from unittest.mock import patch

import pymupdf

from zotero_pdf_toolkit.miner import layout, rotated, scan_cells, sciformat
from zotero_pdf_toolkit.miner.plain_text import PageLine, page_rows


def span(text, x=10, y=18, size=10, original=None):
    return {"text": text, "original": text if original is None else original,
            "size": size, "origin": (x, y), "flags": 0, "font": "Example"}


def line(x, y, *parts, height=10, width=20):
    raw = "".join(s["original"] for s in parts)
    return PageLine(x, y, x + width, y + height, raw, 0, detail={"spans": list(parts)})


class TableGeometryTests(unittest.TestCase):
    def test_short_dash_shares_the_number_baseline(self):
        amount = line(10, 10, span("17"))
        dash = line(60, 16, span("–", x=60, original="e"), height=2)
        next_row = line(60, 28, span("–", x=60, y=30), height=2)
        self.assertEqual(list(page_rows([amount, dash, next_row])), [[amount, dash], [next_row]])
        dash.detail["spans"][0]["text"] = "e"
        self.assertEqual(len(list(page_rows([amount, dash]))), 2)

    def test_one_shared_title_split_between_cells(self):
        header = line(30, 10, span("Temperature"), width=75)
        lower = [line(10, 30, span("Name")), line(45, 30, span("Low")), line(80, 30, span("High"))]
        md = "||Tempe|rature|\n|---|---|---|\n|Name|Low|High|"
        fixed = layout._local_cells([[header], lower], md, md, set())
        self.assertEqual(layout._parsed_grid(fixed), [["", "Temperature", ""], ["Name", "Low", "High"]])
        self.assertEqual(layout._local_cells([[header, header], lower], md, md, set()), md)
        self.assertEqual(layout._local_cells([lower, [header]], md, md, set()), md)

    def test_preserve_adjacent_charges_and_unrelated_footnote(self):
        a = line(10, 10, span("Ca"), span("2", y=14, size=7), span("+", y=14, size=7, original=" 1"))
        b = line(50, 10, span("12"), span(" a", y=18))
        raw = "|Ca<sup>2 1</sup>|12 <sup>a</sup>|\n|---|---|"
        fixed = layout._local_cells([[a, b]], raw, raw, set())
        self.assertEqual(layout._parsed_grid(sciformat.convert_scripts(fixed))[0], ["Ca²⁺", "12 <sup>a</sup>"])
        self.assertFalse(layout._keeps_scripts("X<sup>1</sup>", "X1"))

    def test_interpunct_is_not_a_decimal_point(self):
        unit = line(10, 10, span("[N "), span(". ", y=16), span("m]"))
        quantity = line(10, 10, span("[1"), span("."), span("2]"))
        self.assertEqual(layout._render(unit, set()), "[N · m]")
        self.assertEqual(layout._render(quantity, set()), "[1.2]")

    def test_sideways_table_both_directions(self):
        raw = "|Item|A|B|\n|---|---|---|\n|Width|10|30|\n|Depth|20|40|"
        expected = [["Item", "Width", "Depth"], ["A", "10", "20"], ["B", "30", "40"]]
        for angle in (90, 270):
            with self.subTest(angle=angle), pymupdf.open() as pdf:
                page = pdf.new_page(width=400, height=400)
                for i, row in enumerate(expected):
                    for j, value in enumerate(row):
                        xy = (60+40*i, 320-95*j) if angle == 90 else (320-40*i, 60+95*j)
                        page.insert_text(xy, value, fontsize=11, rotate=angle)
                lines = list(layout._decoded_lines(page, set()))
                table = rotated.recover(page, lines, raw, set())
                self.assertEqual(layout._parsed_grid(table), expected)
                self.assertIsNone(rotated.recover(page, lines, raw.replace("10", "100"), set()))
                lines[0].detail["dir"] = (1, 0)
                self.assertIsNone(rotated.recover(page, lines, raw, set()))

    def test_ocr_check_requires_explicit_language_and_keeps_source_for_coverage(self):
        raw = "|Sample|Count|Rate|\n|---|---|---|\n|Blue|b8|19|"
        box = {"bbox": (0, 0, 250, 150), "class": "table", "pos": (0, len(raw))}
        chunk = {"text": raw, "page_boxes": [box]}
        with pymupdf.open() as pdf, patch.object(scan_cells, "repair") as repair:
            page = pdf.new_page()
            repair.return_value = layout._parsed_grid(raw.replace("b8", "68"))
            result = layout.localize(page, chunk, raw)
            repair.assert_not_called()
            self.assertEqual(result.reread_cells, 0)
            result = layout.localize(page, chunk, raw, scan_language="deu")
            self.assertEqual(repair.call_args.kwargs["language"], "deu")
            self.assertEqual(result.reread_cells, 1)
            self.assertEqual(result.restore(result.text, raw=True), raw)
            self.assertIn("|68|", result.restore(result.text))
