"""Synthetic checks for aligned notation and partial layout recovery."""
import unittest
from unittest.mock import patch

from test_markdown_quality import convert
from zotero_pdf_toolkit.miner import equations, layout, pdf_hints, positioned, sciformat
from zotero_pdf_toolkit.miner.plain_text import PageLine


def span(text, x=10, y=40, size=10, original=None):
    return {"text": text, "original": text if original is None else original,
            "size": size, "origin": (x, y), "font": "Example", "flags": 0}


def line(*parts, left=10, right=80, y=40):
    return PageLine(left, y-8, right, y+2, "".join(s["original"] for s in parts),
                    0, detail={"spans": list(parts)})


class PositionedNotationTests(unittest.TestCase):
    def test_keep_links_and_flat_identifiers_while_decoding(self):
        rows = [[line(span("H2O and H"), span("2", y=42, size=7), span("O 25 "),
                      span("±", original="^"), span(" 2"))]]
        md = "[H2O](#H2O) and **H**2O 25 ^ 2"
        result = positioned.transfer(rows, md, set())
        self.assertEqual(result, "[H2O](#H2O) and **H**<sub>2</sub>O 25 ± 2")
        self.assertIsNone(positioned.transfer(rows, md.replace("25", "38").replace("and", "or"), set()))

    def test_only_change_the_right_cell(self):
        rows = [[line(span("Code")), line(span("Measured"))],
                [line(span("a^b")), line(span("a"), span("±", original="^"), span("b"))]]
        original = "|Code|Measured|\n|---|---|\n|a^b|a^b|"
        self.assertEqual(positioned.transfer(rows, original, set()), original[:-3] + "±b|")
        broken = [[line(span("αβ", original="ab"))]]
        self.assertIsNone(positioned.transfer(broken, "|a|b|", set()))

    def test_do_not_nest_or_reverse_existing_tags(self):
        rows = [[line(span("X"), span("2", y=37, size=7))]]
        for text in ("X<sup>2</sup>", "X<sub>2</sub>", "X²", "X" + chr(96) + "2" + chr(96)):
            with self.subTest(text=text):
                self.assertIsNone(positioned.transfer(rows, text, set()))

    def test_decimal_and_list_indices_are_smaller_than_the_base(self):
        for value in ("1,2", "0.5"):
            parts = [span("λ"), span(value, y=42, size=7)]
            self.assertEqual(pdf_hints.format_line({"spans": parts}, set()), f"λ<sub>{value}</sub>")
            parts[1]["origin"] = (10, 40)
            self.assertEqual(pdf_hints.format_line({"spans": parts}, set()), "λ" + value)

    def test_stacked_charge_with_displaced_minus_and_closing_tag(self):
        upper = line(span("SO"), span("2", x=24, y=36, size=7),
                     span("−", x=28, y=36, size=7, original="\x02"), right=33)
        lower = line(span("4", x=24, y=43, size=7), span(" in solution", x=34), left=24)
        rows = layout._join_scripts([upper, lower])
        self.assertEqual(list(map(len, rows)), [1])
        original = "SO<sup>2</sup> 4<sup>� in solution</sup>"
        for result in (layout._stacked_markup(rows, original), layout._paragraph(rows, original, set())):
            self.assertEqual(sciformat.convert_scripts(result), "SO₄²⁻ in solution")
        # A conflicting digit or a separate column must not be rewritten.
        other = original.replace(" 4", " 5")
        self.assertEqual(layout._stacked_markup(rows, other), other)
        self.assertIsNone(layout._paragraph(rows, other, set()))
        lower.detail["spans"][0]["origin"] = (55, 43)
        self.assertIsNone(layout._stacked(upper, lower))

    def test_shared_heading_keeps_its_words_together(self):
        def cell(label, x, y, width=14):
            return line(span(label, x, y), left=x, right=x+width, y=y)
        rows = [[cell("Shared heading", 95, 10, 64)],
                [cell("Name", 20, 17), cell("Time", 60, 17)],
                [cell(s, 20+40*i, 28) for i, s in enumerate(("ID", "s", "Min", "Max"))]]
        for k in (0, 1):
            rows.append([cell(str(k+i), 20+40*i, 48+20*k) for i in range(4)])
        grid = layout._grid(rows, set(), [["Name", "Time", "Shared", "heading"]])
        self.assertEqual(grid[0], ["Name<br>ID", "Time<br>s", "Shared heading<br>Min", "Max"])
        self.assertEqual(grid[-1], ["1", "2", "3", "4"])

    def test_composed_accent_needs_evidence_in_the_same_region(self):
        rows = [[line(span("Ca"), span("", original="\x01"), span("fé", original="fe"))]]
        self.assertEqual(positioned.compose_accents(rows, "Cafe,<sup>�</sup>"), "Café,")
        self.assertEqual(positioned.compose_accents(rows, "Caf� **e**"), "Café")
        self.assertEqual(positioned.compose_accents(rows, "Safe,<sup>�</sup>"), "Safe,<sup>�</sup>")
        self.assertEqual(positioned.compose_accents([], "Cafe�"), "Cafe�")

    def test_accent_moved_after_link_only_changes_the_label(self):
        rows = [[line(span("Un caf"), span("", original="\x01"), span("é noir,", original="e noir,"))]]
        for label in ("Un cafe noir,", "Un café noir,"):
            md = f"[{label}](https://example.org/cafe)<sup>�</sup>"
            self.assertEqual(positioned.compose_accents(rows, md), "[Un café noir,](https://example.org/cafe)")
        for md in ("[Un cafe blanc](#a)<sup>�</sup>", "[noir,](#a)<sup>�</sup>",
                   "[Un cafe noir,](#a)<sup>2</sup>", "![Un cafe noir,](#a)<sup>�</sup>"):
            self.assertEqual(positioned.compose_accents(rows, md), md)
        repeated = "[Un cafe noir,](#a)<sup>�</sup>"
        self.assertEqual(positioned.compose_accents(rows + rows, repeated), repeated)

    def test_bold_final_accent_followed_by_an_independent_word(self):
        rows = [[line(span("Caf"), span("", original="\x01"), span("é noir", original="e noir"))]]
        self.assertEqual(positioned.compose_accents(rows, "Caf� **e** noir"), "Café noir")
        for text in ("Caf� **e** teria", "Caf� **e**|noir", "Caf� **e**ria"):
            result = positioned.compose_accents(rows, text)
            self.assertEqual(result, "Café|noir" if "|" in text else text)

    def test_opening_caron_and_bold_letter_rejoin_only_with_pdf_evidence(self):
        gap = span(" ", original="ˇ ")
        gap["chars"] = [{"c": ""}, {"c": " ", "synthetic": True}]
        rows = [[line(span("Š", original="S"), gap, span("ed"), span("", original="\x02"),
                      span("á vrstva", original="a vrstva"))]]
        raw = "Š<sup>ˇ</sup> ed� **a** vrstva"
        self.assertEqual(positioned.compose_accents(rows, raw), "Šedá vrstva")
        wrong = raw.replace("ˇ", "´")
        self.assertEqual(positioned.compose_accents(rows, wrong), wrong)
        gap["chars"][1]["synthetic"] = False
        self.assertEqual(positioned.compose_accents(rows, raw), raw)

    def test_ambiguous_accent_spelling_remains_unresolved(self):
        rows = [[line(span("m"), span("", original="\x01"), span("á má mà"))]]
        self.assertEqual(positioned.compose_accents(rows, "m� **a**"), "m� **a**")

    def test_hidden_formula_is_recovered_once_or_omitted_on_request(self):
        text = "<!-- Start of picture text -->a = ^2<!-- End of picture text -->"
        box = {"class": "formula", "pos": (0, len(text)), "bbox": (1, 2, 50, 20)}
        chunk = {"text": text, "page_boxes": [box]}
        with patch.object(equations, "formula_text", return_value="α = ±2"):
            recovered = equations.recover_formulas(None, chunk, set(), "text")
            omitted = equations.recover_formulas(None, chunk, set(), "warn")
        self.assertEqual(recovered.boxes, [box["bbox"]])
        self.assertEqual(recovered.for_comparison(recovered.text), "a = ^2")
        self.assertIn("α = ±2", recovered.excerpts[recovered.text])
        self.assertEqual((omitted.omitted, omitted.recovered, omitted.text.strip()), (1, 0, ""))

    def test_scan_with_table_and_column_in_a_picture(self):
        caption = "An additional column with observations at 73 and 84 degrees."
        raw = "Sample\nMass\nA\n20\nB\n50\n" + caption
        md = ("|Sample|Mass|\n|---|---|\n|A|20|\n|B|50|\n\n"
              "<!-- Start of picture text -->" + caption + "<!-- End of picture text -->")
        result, _ = convert(raw, md)
        self.assertEqual(result.tables, 1)
        self.assertEqual(result.markdown.count(caption), 1)
        self.assertNotIn("picture text", result.markdown)
        self.assertFalse(result.text_fallback_pages)

    def test_figure_symbol_filter(self):
        picture = "<!-- Start of picture text -->{}<!-- End of picture text -->"
        self.assertIn("Δ", sciformat.postprocess(picture.format("Δ")))
        self.assertNotIn("irrelevant", sciformat.postprocess(picture.format("irrelevant")))
