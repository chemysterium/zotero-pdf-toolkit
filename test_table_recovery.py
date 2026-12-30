"""Synthetic cases for table captions, row groups and hanging indents."""

import unittest

from zotero_pdf_toolkit.miner import layout
from zotero_pdf_toolkit.miner.plain_text import PageLine


def row(y, *cells):
    return [PageLine(x, y, x + width, y + 10, text, 0) for x, width, text in cells]


def repair(rows, markdown):
    return layout._table(rows, markdown, True, False, set())


class TableRecoveryTests(unittest.TestCase):
    def test_group_reaches_edge_of_next_column_without_overlapping(self):
        rows = [
            row(10, (10, 28, "Index"), (60, 32, "Time")),
            row(22, (10, 32, "Group A")),
            row(34, (17, 7, "1"), (60, 12, "18")),
            row(46, (10, 49, "Group Beta")),
            row(58, (17, 7, "2"), (60, 12, "24")),
        ]
        raw = "|Index|Time|\n|---|---|\n|Group A||\n|1<br>Group Bet|18<br>a|\n|2|24|"
        result = layout._parsed_grid(repair(rows, raw))
        self.assertEqual(result[2:], [["1", "18"], ["Group Beta", ""], ["2", "24"]])
        rows[3][0].right = 63
        self.assertIsNone(repair(rows, raw))

    def test_wrapped_last_label_stays_in_its_cell_but_note_is_separate(self):
        rows = [
            row(10, (10, 28, "Group"), (145, 32, "Mass")),
            row(22, (10, 32, "Sample"), (145, 12, "18")),
            row(34, (10, 40, "Control"), (145, 12, "24")),
            row(46, (20, 98, "after two days of rest")),
        ]
        raw = ("|Group|Mass|\n|---|---|\n|Sample|18|\n|Control|24|\n"
               "|after two days of rest||")
        self.assertEqual(layout._parsed_grid(repair(rows, raw))[-1],
                         ["Control<br>after two days of rest", "24"])
        rows[-1] = row(66, (20, 98, "after two days of rest"))
        self.assertTrue(repair(rows, raw).endswith("\n\nafter two days of rest"))

    def test_caption_and_two_line_heading_in_collapsed_table(self):
        rows = [
            row(10, (10, 110, "Table 2. Analysis of")),
            row(22, (10, 105, "selected samples")),
            row(44, (110, 30, "Mass")),
            row(56, (10, 25, "Metal"), (118, 14, "(g)")),
            row(74, (10, 12, "Zn"), (120, 10, "16")),
            row(86, (10, 12, "Fe"), (120, 10, "32")),
        ]
        raw = "|Table 2. Analysis of<br>selected samples|\n|---|\n|Mass<br>Metal<br>(g)|\n|Zn<br>16<br>Fe<br>32|"
        caption, grid = repair(rows, raw).split("\n\n")
        self.assertEqual(caption, "Table 2. Analysis of selected samples")
        self.assertEqual(layout._parsed_grid(grid),
                         [["Metal", "Mass<br>(g)"], ["Zn", "16"], ["Fe", "32"]])

    def test_one_column_figure_caption_preserves_text_and_scripts(self):
        rows = [row(20, (20, 80, "Fig. 2. Model")), row(32, (20, 80, "of H2O"))]
        raw = "|Fig. 2. Model|\n|---|\n|of H<sub>2</sub>O|"
        self.assertEqual(repair(rows, raw), "Fig. 2. Model of H<sub>2</sub>O")
        self.assertIsNone(repair(rows, raw.replace("Fig. 2.", "Table 2.")))
        self.assertIsNone(repair(rows, raw.replace("Model", "Structure")))

    def test_article_info_and_abstract_return_to_reading_order(self):
        body = "The experimental samples were evaluated in five repeated runs. " * 4
        rows = [row(10, (10, 64, "Article info"), (150, 43, "Abstract")),
                row(23, (10, 58, "Keywords"), (150, 315, body.strip())),
                row(36, (10, 25, "Metal"))]
        raw = f"|Article info|Abstract|\n|---|---|\n|Keywords<br>Metal|{body.strip()}|"
        self.assertEqual(repair(rows, raw), f"Article info Keywords Metal\n\nAbstract {body.strip()}")

    def test_decoded_minus_only_when_all_gaps_agree(self):
        cells = row(10, (25, 30, "s\x011"), (70, 30, "m\x012"))
        for cell in cells:
            cell.detail = {"spans": [{"text": cell.text.replace("\x01", "−")}]}
        self.assertEqual(layout._decoded_layout([cells], "s�1 m�2"), "s−1 m−2")
        self.assertEqual(layout._decoded_layout([cells], "s�1"), "s�1")
        cells[0].detail["spans"][0]["text"] = "s+1"
        self.assertEqual(layout._decoded_layout([cells], "s�1 m�2"), "s�1 m�2")


if __name__ == "__main__":
    unittest.main()
