"""Tables with their own margin caption and a figure directly underneath."""
import unittest

from test_table_recovery import row
from zotero_pdf_toolkit.miner import layout, side_caption


class SideCaptionTests(unittest.TestCase):
    def setUp(self):
        self.rows = [
            row(10, (10, 65, "Table 2. Units")),
            row(15, (100, 45, "Sample"), (170, 35, "Mass")),
            row(21, (10, 65, "in grams")),
            row(32, (100, 30, "Salt A"), (170, 25, "1.25")),
            row(44, (100, 30, "Salt B"), (170, 25, "2.50")),
            row(66, (10, 70, "Fig. 3. Effect")),
            row(78, (10, 55, "of time")),
        ]
        self.md = ("|Table 2. Units|Sample|Mass|\n|---|---|---|\n"
                   "|in grams|Salt A|1.25|\n||Salt B|2.50|\n|Fig. 3. Effect<br>of time|||")

    def test_margin_captions_are_separate_paragraphs(self):
        before, table, after = side_caption.recover(self.rows, self.md, set()).split("\n\n")
        self.assertEqual(before, "Table 2. Units in grams")
        self.assertEqual(layout._parsed_grid(table), [["Sample", "Mass"], ["Salt A", "1.25"], ["Salt B", "2.50"]])
        self.assertEqual(after, "Fig. 3. Effect of time")

    def test_reject_conflicting_values_or_extra_caption_words(self):
        for md in (self.md.replace("1.25", "1.52"), self.md.replace("grams", "grams only"),
                   self.md.replace("2.50", "<sup>2</sup>.50")):
            self.assertIsNone(side_caption.recover(self.rows, md, set()))

    def test_require_separate_margin_and_figure_below_data(self):
        self.rows[0][0].right = 101
        self.assertIsNone(side_caption.recover(self.rows, self.md, set()))
        self.rows[0][0].right = 75
        self.rows[-2][0].top = 46
        self.assertIsNone(side_caption.recover(self.rows, self.md, set()))
