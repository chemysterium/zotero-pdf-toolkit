"""Local, synthetic regression cases for scientific PDF text and Markdown."""

import unittest
from unittest.mock import Mock

import pymupdf

from zotero_pdf_toolkit.miner import pdf_hints, sciformat


def format_page(text, hints, scripts="unicode"):
    text, _ = pdf_hints.apply_edits(text, hints.glyph_edits[0], in_tags=True)
    text, _ = pdf_hints.apply_edits(text, hints.edits[0])
    return sciformat.postprocess(text, scripts=scripts).strip()


def font_hints(*lines):
    """Supply raw spans for publisher fonts without bundling any font files."""
    page = Mock()
    page.get_fonts.return_value = []
    page.get_images.return_value = []
    page.get_text.return_value = {"blocks": [{"lines": [
        {"spans": [
            {"chars": [{"c": ch} for ch in text], "font": font, "size": 12, "origin": (0, 60)}
            for text, font in line
        ]} for line in lines
    ]}]}
    return pdf_hints.collect_hints([page], [0])


class ScientificFormatTests(unittest.TestCase):
    def test_positions_survive_visible_and_invisible_pdf_text(self):
        # Distinguish real baseline shifts from a flat OCR transcription.
        rows = [
            [("C", 0), ("12", 2), ("H", 0), ("22", 2), ("O", 0), ("11", 2)],
            [("O", 0), ("2-", -4)],
            [("10", 0), ("3", -4)],
            [("10", 0), ("-", -4), ("3", -4)],
            [("H", 0), ("2", 2), ("O", 0), (" and cm", 0), ("2", -4)],
            [("25 ± 2 µm, 25 °C and 2 + 3", 0)],
        ]
        for mode in (0, 3):
            with self.subTest(render_mode=mode), pymupdf.open() as pdf:
                page = pdf.new_page()
                for index, row in enumerate(rows):
                    x = 60
                    for text, dy in row:
                        size = 8 if dy else 12
                        font = "symb" if text == "-" else "helv"
                        page.insert_text((x, 80 + 30 * index + dy), text, render_mode=mode,
                                         fontname=font, fontsize=size)
                        x += pymupdf.get_text_length(text, fontname=font, fontsize=size)
                raw = page.get_text()
                hints = pdf_hints.collect_hints(pdf)
                self.assertEqual(format_page(raw, hints).splitlines(), [
                    "C₁₂H₂₂O₁₁", "O²⁻", "10³", "10⁻³", "H₂O and cm²", "25 ± 2 μm, 25 °C and 2 + 3"
                ])
                html = format_page(raw, hints, scripts="html")
                self.assertIn("C<sub>12</sub>H<sub>22</sub>O<sub>11</sub>", html)
                self.assertIn("10<sup>-3</sup>", html)

    def test_preserve_unicode_in_plain_text_and_table_cells(self):
        values = ["25 ± 2 µm", "1.5 Ω cm²", "H₂O", "10⁻³", "25 °C", "2 + 3"]
        for text in ("\n".join(values), "| Result |\n|---|\n" + "\n".join(f"| {v} |" for v in values)):
            with self.subTest(text=text):
                result = sciformat.postprocess(text).strip()
                self.assertEqual(result, text.replace("µ", "μ").replace("Ω", "Ω"))

    def test_symbol_font_private_codes_in_individual_cells(self):
        hints = font_hints([("\uf0b1", "Symbol")], [("\uf057", "SymbolMT")], [("\uf06d", "Symbol")])
        self.assertEqual(format_page("| \uf0b1 | \uf057 | \uf06d | 2 + 3 |", hints), "| ± | Ω | μ | 2 + 3 |")

    def test_only_font_evidence_can_change_a_plus(self):
        measured = [("25 ", "Helvetica"), ("+", "AdvPi1"), (" 2 µm", "Helvetica")]
        hints = font_hints(measured, [("2 + 3", "Helvetica")])
        self.assertEqual(format_page("25 + 2 µm and 2 + 3", hints), "25 ± 2 μm and 2 + 3")
        # Both pluses look identical once layout processing drops the fonts.
        hints = font_hints([("25 + 2", "Helvetica")], measured)
        self.assertEqual(format_page("25 + 2 and 25 + 2 µm", hints), "25 + 2 and 25 + 2 μm")
        self.assertEqual(format_page("25 + 2 and 25 ± 2 µm", hints), "25 + 2 and 25 ± 2 μm")

    def test_never_infer_exponents_from_flat_numbers_or_ranges(self):
        text = "1.5 × 10-15 min, 2 × 10−3 and 25 + 2 µm, 103, H2O"
        for mode in ("unicode", "html"):
            self.assertEqual(sciformat.postprocess(text, scripts=mode).strip(), text.replace("µ", "μ"))

    def test_ambiguous_exponent_does_not_change_a_range_or_subtraction(self):
        exponent = pdf_hints.Edit("10", "-3", "", "<sup>-3</sup>")
        for text in ("10<sup>-3</sup> and 10-3", "10⁻³ and 10-3", "10 - 3"):
            with self.subTest(text=text):
                self.assertEqual(pdf_hints.apply_edits(text, [exponent]), (text, 0))

    def test_bare_numeric_script_requires_an_intact_number(self):
        exponent = pdf_hints.Edit("10", "3", "", "<sup>3</sup>")
        for text in ("10 3", "103.45", "5,103", "10³ and 103", "103 and 103"):
            with self.subTest(text=text):
                self.assertEqual(pdf_hints.apply_edits(text, [exponent]), (text, 0))


if __name__ == "__main__":
    unittest.main()
