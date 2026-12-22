"""Use real image-backed, invisible text without a dependency on an OCR executable."""
import unittest

import pymupdf

from zotero_pdf_toolkit.miner.uncertainty import restore_uncertainty


class UncertaintyTests(unittest.TestCase):
    def scan(self, *rows, rule=False):
        """Each row contains the printed value and the text recognized by OCR."""
        doc = pymupdf.open()
        self.addCleanup(doc.close)
        page = doc.new_page(width=320, height=180)
        with pymupdf.open() as printed:
            original = printed.new_page(width=320, height=180)
            for n, (visible, ocr) in enumerate(rows):
                position = (20, 40 + 32 * n)
                original.insert_text(position, visible, fontsize=14)
                page.insert_text(position, ocr, fontsize=14, render_mode=3)
            if rule:
                original.draw_line((10, 41), (180, 41), width=0.8)
            page.insert_image(page.rect, pixmap=original.get_pixmap(dpi=300))
        return page

    def test_correct_only_verified_signs_preserving_table_and_addition(self):
        page = self.scan(("25 ± 2 µm", "25 + 2 µm"), ("2 + 3", "2 + 3"))
        raw = "| Measurement | Result |\n|---|---|\n| A | 25+2 µm |\n| B | 2 + 3 |"
        self.assertEqual(restore_uncertainty(page, raw), (raw.replace("25+2", "25±2"), 1, False))
        self.assertIn("25 + 2", page.get_text())

    def test_same_numeric_pair_with_different_signs_is_ambiguous(self):
        page = self.scan(("25 ± 2", "25 + 2"), ("25 + 2", "25 + 2"))
        raw = "25 + 2\n25 + 2"
        self.assertEqual(restore_uncertainty(page, raw), (raw, 0, True))
        self.assertEqual(restore_uncertainty(page, "25 + 2"), ("25 + 2", 0, True))

    def test_repeated_consistent_decimals_are_safe_even_if_spacing_changes(self):
        page = self.scan(("2,5±0,2", "2,5+0,2"), ("2,5 ± 0,2", "2,5 + 0,2"))
        self.assertEqual(restore_uncertainty(page, "2,5 + 0,2\n2,5+0,2"),
                         ("2,5 ± 0,2\n2,5±0,2", 2, False))

    def test_missing_ink_or_mismatched_values_require_review(self):
        page = self.scan(("", "25 + 2"), ("12 ± 3", "12 + 3"))
        for raw in ("25 + 2", "2 + 3", "12 + 30"):
            self.assertEqual(restore_uncertainty(page, raw), (raw, 0, True))

    def test_table_rule_does_not_turn_a_plus_into_uncertainty(self):
        page = self.scan(("25 + 2", "25 + 2"), rule=True)
        self.assertEqual(restore_uncertainty(page, "25 + 2"), ("25 + 2", 0, True))

    def test_two_bars_without_a_stem_or_rotated_ink_are_not_enough(self):
        page = self.scan(("25 = 2", "25 + 2"), ("12 ± 3", "12 + 3"))
        self.assertEqual(restore_uncertainty(page, "25 + 2"), ("25 + 2", 0, True))
        page.set_rotation(90)
        self.assertEqual(restore_uncertainty(page, "12 + 3"), ("12 + 3", 0, True))

    def test_digits_and_existing_signs_are_never_rewritten(self):
        page = self.scan(("25±2", "2542"), ("2542", "2542"))
        raw = "2542, 2542, 25 ± 2, 1e+3"
        self.assertEqual(restore_uncertainty(page, raw), (raw, 0, False))

    def test_merged_digits_need_both_digital_and_visual_evidence(self):
        page = self.scan(("25±2", "2542"))
        self.assertEqual(restore_uncertainty(page, "2542"), ("2542", 0, False))
        self.assertEqual(restore_uncertainty(page, "2542", "25 ± 2"), ("25±2", 1, False))
        self.assertEqual(restore_uncertainty(page, "2542", "25 ± 2 or 2542")[0], "2542")
        page = self.scan(("2542", "2542"))
        self.assertEqual(restore_uncertainty(page, "2542", "25 ± 2")[0], "2542")
