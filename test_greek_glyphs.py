"""Synthetic scientific notation and Adobe Symbol PDF regressions."""

import unittest

import pymupdf

from test_scientific_format import font_hints, format_page
from zotero_pdf_toolkit.miner import pdf_hints as hints


class GreekGlyphTests(unittest.TestCase):
    def test_symbol_font_header_cells_with_winansi_extraction(self):
        # Base 14 Symbol with WinAnsi draws Greek, but MuPDF reports Latin text.
        with pymupdf.open() as pdf:
            page = pdf.new_page()
            for column, code in enumerate(("a", "b", "D", "W", "m")):
                page.insert_text((40 + 60 * column, 60), code, fontname="symb")
            info = hints.collect_hints(pdf)
            self.assertEqual(format_page("|a|b|D|W|m|", info), "|α|β|Δ|Ω|μ|")
            self.assertEqual(len(info.edits[0]), 5)
            for column, edit in enumerate(info.edits[0]):
                self.assertAlmostEqual(edit.point[0], 40 + 60 * column, delta=7)
                self.assertAlmostEqual(edit.point[1], 60, delta=7)

    def test_symbol_and_subscript_on_the_same_formula(self):
        for mode in (0, 3):
            with self.subTest(render_mode=mode), pymupdf.open() as pdf:
                page = pdf.new_page()
                x = 25
                for text, font, shift in (("g", "symb", 0), ("-Fe", "helv", 0), ("2", "helv", 3),
                                          ("O", "helv", 0), ("3", "helv", 3)):
                    size = 9 if shift else 14
                    page.insert_text((x, 70 + shift), text, fontname=font, fontsize=size, render_mode=mode)
                    x += pymupdf.get_text_length(text, fontname=font, fontsize=size)
                info = hints.collect_hints(pdf)
                self.assertEqual(format_page(page.get_text(), info), "γ-Fe₂O₃")
                line = page.get_text("dict")["blocks"][0]["lines"][0]
                self.assertEqual(hints.format_line(line, info.raw_symbol_fonts), "γ-Fe<sub>2</sub>O<sub>3</sub>")

    def test_distinguish_lookalikes_by_position_not_global_order(self):
        with pymupdf.open() as pdf:
            page = pdf.new_page()
            for row, font in enumerate(("helv", "symb")):
                page.insert_text((50, 50 + 30*row), "a", fontname=font)
            info = hints.collect_hints(pdf)
            lines = [line for block in page.get_text("dict")["blocks"] for line in block["lines"]]
            self.assertEqual([hints.format_line(line, info.raw_symbol_fonts) for line in lines], ["a", "α"])
            for markdown in ("|a|a|", "|a|α|", "|α|a|"):
                self.assertEqual(format_page(markdown, info), markdown)

    def test_subsets_private_codes_and_other_symbol_fonts(self):
        info = font_hints([("\uf061", "ABCDEF+SymbolMT")], [("\uf071", "Symbol")],
                          [("\uf077", "Symbol-Bold")], [("m", "SymbolsDD")], [("b", "Helvetica")])
        self.assertEqual(format_page("|\uf061|\uf071|\uf077|m|b|", info), "|α|θ|ω|m|b|")
        self.assertTrue(all(edit.point is None for edit in info.edits[0]))

    def test_mapped_and_raw_symbol_fonts_sharing_a_name(self):
        info = font_hints([("a", "Symbol")], [("µ", "Symbol")], [("×", "Symbol")],
                          [("\uf0b5", "Symbol")], [("∆", "Symbol")])
        self.assertEqual(format_page("|a|µ|×|\uf0b5|∆|", info), "|α|μ|×|∝|Δ|")

    def test_greek_index_and_artificial_space_before_a_lowered_digit(self):
        for letter, index, font, gap, suffix, expected in (
            ("T", "a", "symb", 0, "", "T<sub>α</sub>"),
            ("H", "2", "helv", 1.3, "O", "H<sub>2</sub>O"),
        ):
            with self.subTest(expected=expected), pymupdf.open() as pdf:
                page = pdf.new_page()
                page.insert_text((50, 50), letter, fontsize=12)
                x = 50 + pymupdf.get_text_length(letter, fontsize=12) + gap
                page.insert_text((x, 52), index, fontsize=8, fontname=font)
                if suffix:
                    x += pymupdf.get_text_length(index, fontsize=8, fontname=font)
                    page.insert_text((x, 50), suffix, fontsize=12)
                info = hints.collect_hints(pdf)
                line = page.get_text("rawdict")["blocks"][0]["lines"][0]
                self.assertEqual(hints.format_line(line, info.raw_symbol_fonts), expected)
                self.assertEqual(format_page(page.get_text(), info, scripts="html"), expected)

    def test_do_not_move_indices_to_other_words_or_table_cells(self):
        for base, digit, raised in (("α", "1", "₁"), ("H", "2", "₂")):
            after = "O" if base == "H" else ""
            edit = hints.Edit(base, digit, after, f"<sub>{digit}</sub>")
            flat = base + digit + after
            for other in (flat, base + raised + after, base + edit.replacement + after):
                s = f"|{flat}|{other}|"
                self.assertEqual(hints.apply_edits(s, [edit]), (s, 0))
            for s in ("β" + flat, flat + "β"):
                self.assertEqual(hints.apply_edits(s, [edit]), (s, 0))

    def test_preserve_units_and_variables_with_multiple_possible_matches(self):
        info = font_hints([("5 ", "Helvetica"), ("m", "Symbol"), ("m", "Helvetica")],
                          [("p", "Symbol"), (" = 10", "Helvetica")])
        for s in ("|5 mm|5 mm|", "|5 mm|5 μm|", "|p = 10|p = 10|", "|π = 10|p = 10|"):
            self.assertEqual(format_page(s, info), s)


if __name__ == "__main__":
    unittest.main()
