"""PDF-to-Markdown checks with positioned glyphs and parsed table cells."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pymupdf
from markdown_it import MarkdownIt

from zotero_pdf_toolkit.miner import extract, layout, pdf_hints, quality, sciformat


def parsed_rows(markdown):
    rows = []
    row = None
    for token in MarkdownIt("commonmark").enable("table").parse(markdown):
        if token.type == "tr_open":
            row = []
        if token.type == "inline" and row is not None:
            row.append(token.content)
        if token.type == "tr_close":
            rows.append(row)
            row = None
    return rows


def write_line(page, x, y, *parts, gap=0, script_size=8):
    font = pymupdf.Font("helv")
    for item in parts:
        text, dy = item if isinstance(item, tuple) else (item, 0)
        size = script_size if dy else 12
        if dy:
            x += gap
        page.insert_text((x, y + dy), text, fontname="regular", fontsize=size)
        x += font.text_length(text, fontsize=size)


def region(text, kind="table", bounds=(0, 0, 500, 300)):
    return {"text": text, "page_boxes": [{"class": kind, "bbox": bounds, "pos": (0, len(text))}]}


class PdfLayoutTests(unittest.TestCase):
    def setUp(self):
        doc = pymupdf.open()
        self.addCleanup(doc.close)
        self.doc = doc
        self.page = doc.new_page(width=540, height=400)
        self.page.insert_font(fontname="regular", fontbuffer=pymupdf.Font("helv").buffer)

    def test_pdf_to_parsed_cells_with_flat_lookalikes_and_charges(self):
        page = self.page
        write_line(page, 40, 45, "Table 1. Measurements and control identifiers.")
        rows = [
            [("Variable",), ("Formula",), ("|ΔE|",), ("Rate",)],
            [("α1",), ("H2O",), ("2 + 3",), ("103",)],
            [("α", ("1", 2)), ("H", ("2", 2), "O"), ("25 ± 2 μm",), ("10", ("−3", -4))],
            [("β", ("2", -4)), ("SO", ("4", 3), ("2−", -6)), ("",), ("1.5 Ω cm", ("2", -4))],
            [("θ",), ("Na", ("2", 2), "SO", ("4", 2)), ("0.31",), ("m", ("2", -4), " s", ("−1", -4))],
        ]
        for i, row in enumerate(rows):
            for j, parts in enumerate(row):
                write_line(page, 48+115*j, 92+35*i, *parts)
        for i in range(len(rows)+1):
            page.draw_line((40, 69+35*i), (500, 69+35*i))
        for j in range(5):
            page.draw_line((40+115*j, 69), (40+115*j, 244))
        write_line(page, 40, 300, "The same control H2O differs from H", ("2", 2), "O in the table.")
        with tempfile.TemporaryDirectory() as folder:
            pdf = Path(folder) / "measurements.pdf"
            self.doc.save(pdf)
            result = extract.pdf_to_markdown(pdf)
            html = extract.pdf_to_markdown(pdf, scripts="html").markdown
        self.assertEqual(result.tables, 1)
        self.assertEqual(result.symbol_warnings, [])
        self.assertEqual(parsed_rows(result.markdown), [
            ["Variable", "Formula", "|ΔE|", "Rate"],
            ["α1", "H2O", "2 + 3", "103"],
            ["α₁", "H₂O", "25 ± 2 μm", "10⁻³"],
            ["β²", "SO₄²⁻", "", "1.5 Ω cm²"],
            ["θ", "Na₂SO₄", "0.31", "m² s⁻¹"],
        ])
        self.assertIn("control H2O differs from H₂O", result.markdown)
        self.assertEqual(parsed_rows(html)[2][:2], ["α<sub>1</sub>", "H<sub>2</sub>O"])
        self.assertEqual(parsed_rows(html)[3][1], "SO<sub>4</sub><sup>2−</sup>")
        self.assertNotIn("ZOTEROLAYOUT", html)

    def test_synthetic_gaps_and_large_indices(self):
        for i, (gap, size) in enumerate([(1.3, 8), (2, 8), (0, 10.4)]):
            write_line(self.page, 32, 60+40*i, "Na", ("2", 2), "SO", ("4", 2), " at 10", ("−3", -4),
                       " m", ("2", -4), " s", ("−1", -4), gap=gap, script_size=size)
        lines = [line for b in self.page.get_text("rawdict")["blocks"] for line in b["lines"]]
        self.assertEqual(len(lines), 3)
        for line in lines:
            value = pdf_hints.format_line(line, set())
            self.assertEqual(sciformat.convert_scripts(value), "Na₂SO₄ at 10⁻³ m² s⁻¹")

    def test_plain_fallback_and_pre_ocr_reference_keep_positions(self):
        write_line(self.page, 32, 60, "Flat H2O and H", ("2", 2), "O with SO", ("4", 3), ("2−", -6))
        write_line(self.page, 32, 100, "λ", ("max", 2))
        reference = extract.original_layer(self.page, self.page.get_text(), reliable=True)
        with tempfile.TemporaryDirectory() as folder:
            pdf = Path(folder) / "fallback.pdf"
            self.doc.save(pdf)
            with patch("pymupdf4llm.to_markdown", return_value=[{"text": "", "page_boxes": []}]):
                result = extract.pdf_to_markdown(pdf)
        self.assertEqual(result.fallback_reasons, {1: "empty layout"})
        for text in (result.markdown, reference.reference):
            self.assertIn("Flat H2O and H₂O with SO₄²⁻", text)
            self.assertIn("λₘₐₓ", text)

    def test_repeated_layout_text_is_resolved_by_box(self):
        write_line(self.page, 32, 60, "Test α1")
        write_line(self.page, 32, 100, "Test α", ("1", 2))
        md = "Test α1\n\nTest α1"
        chunk = {"text": md, "page_boxes": [
            {"class": "text", "pos": (0, 9), "bbox": (28, 40, 200, 70)},
            {"class": "text", "pos": (9, len(md)), "bbox": (28, 82, 200, 115)},
        ]}
        hints = pdf_hints.collect_hints(self.doc)
        located = layout.localize(self.page, chunk, md, hints.edits[0])
        self.assertEqual(located.restore(located.text), "Test α1\n\nTest α<sub>1</sub>")

    def test_symbol_codes_and_latin_in_identical_cells(self):
        for i, font in enumerate(("helv", "symb")):
            for j, letter in enumerate(("a", "b", "D", "W")):
                self.page.insert_text((45+82*j, 88+40*i), letter, fontname=font)
        info = pdf_hints.collect_hints(self.doc)
        raw = "|a|b|D|W|\n|---|---|---|---|\n|a|b|D|W|"
        found = layout.localize(self.page, region(raw), raw, info.edits[0], fonts=info.raw_symbol_fonts)
        self.assertEqual(found.remaining, [])
        self.assertEqual(parsed_rows(found.restore(found.text)), [["a", "b", "D", "W"], ["α", "β", "Δ", "Ω"]])

    def test_sparse_cells_and_multiline_header(self):
        rows = [["Sample", "Thickness", "Area"], ["name", "(μm)", "(cm²)"],
                ["A", "1.5", "0.8"], ["B", "", "0.9"], ["C", "2.5", "1.1"]]
        for y, row in zip((50, 65, 98, 144, 190), rows):
            for j, value in enumerate(row):
                write_line(self.page, 40+140*j, y, value)
        raw = "|" + "<br>".join(v for row in rows for v in row if v) + "|\n|---|"
        repaired, count = quality.repair_tables(self.page, region(raw), raw)
        self.assertEqual(count, 1)
        self.assertEqual(parsed_rows(repaired), [
            ["Sample<br>name", "Thickness<br>(μm)", "Area<br>(cm²)"], *rows[2:]])

    def test_keep_first_data_row_and_values_outside_incomplete_box(self):
        rows = [["Sample", "Max", "Min"], ["Cu", "17", "2"], ["Ag", "18", "3"], ["Au", "19", "4"]]
        for i, (y, row) in enumerate(zip((70, 87, 120, 153), rows)):
            for j, value in enumerate(row):
                write_line(self.page, 348 if (i, j) == (1, 2) else 68+125*j, y, value)
        raw = "|Sample|Max|Min|\n|---|---|---|\n|Cu|17|2|\n|Ag|18|3|\n|Au|19|4|"
        for right in (341, 400):
            repaired, _ = quality.repair_tables(self.page, region(raw, bounds=(0, 0, right, 220)), raw)
            self.assertEqual(parsed_rows(repaired), rows)

    def test_compact_header_and_separation_between_powered_units(self):
        for i, row in enumerate((("Sample", "Rate"), ("name", "(SI)"), ("Cu", ""), ("Ag", "0.2"))):
            for j, value in enumerate(row):
                write_line(self.page, 40+140*j, 65+20*i, value)
        write_line(self.page, 180, 105, "m", ("2", -4), " s", ("−1", -4))
        raw = ("|Sample<br>name|Rate<br>(SI)|\n|---|---|\n"
               "|Cu|m<sup>2</sup>s<sup>−1</sup>|\n|Ag|0.2|")
        md, count = quality.repair_tables(self.page, region(raw), raw)
        self.assertEqual(count, 1)
        self.assertEqual(parsed_rows(sciformat.convert_scripts(md)),
                         [["Sample<br>name", "Rate<br>(SI)"], ["Cu", "m² s⁻¹"], ["Ag", "0.2"]])

    def test_single_damaged_value_in_a_large_grid(self):
        rows = [["Name", "α", "Mass"], ["Cu", "1.5", "2"], ["Ag", "0.1", "3"]]
        for i, row in enumerate(rows):
            for j, value in enumerate(row):
                write_line(self.page, 45+125*j, 85+38*i, value)
        raw = "|Name|α|Mass|\n|---|---|---|\n|Cu|1.5|2|\n|Ag|0.1|3|"
        for old, new in (("α", "a"), ("1.5", "15"), ("0.1", "1.5")):
            changed = raw.replace(old, new)
            fixed, count = quality.repair_tables(self.page, region(changed), changed)
            self.assertEqual(count, 1)
            self.assertEqual(parsed_rows(fixed), rows)

    def test_greek_variants_and_recovery_with_ocr_reference(self):
        for letter in "ΑΒΓΔΘΛΣΦΨαβγδεζηθικλμνξοπρσςτυφχψωϑϕ":
            self.assertEqual(quality.fallback_reason("Measurement " + letter, "Measurement a"),
                             "missing scientific symbols")
        self.assertTrue(quality.fallback_reason("φ", "ϕ"))
        self.assertFalse(quality.fallback_reason("µm Ω", "μm Ω"))
        self.assertEqual(quality.restore_notation("α₁ α₂", "α1 α2"), ("α₁ α₂", 2))
        self.assertEqual(quality.restore_notation("α₁ α1", "α1 α1"), ("α1 α1", 0))
        self.assertEqual(quality.restore_notation("α₁", "a1"), ("a1", 0))
        self.assertEqual(sciformat.convert_scripts("σ<sup>**2**</sup>"), "σ²")


if __name__ == "__main__":
    unittest.main()
