"""Synthetic OCR layout tests, with no external documents or OCR engine."""
import unittest

from zotero_pdf_toolkit.miner.plain_text import plain_page_text


class BlocksPage:
    def __init__(self, *blocks):
        self.blocks = [(*box, text, n, 0) for n, (box, text) in enumerate(blocks)]

    def get_text(self, mode, *, sort):
        assert mode == "blocks" and sort
        return self.blocks


class PlainPageTextTests(unittest.TestCase):
    def test_adjacent_blocks_and_wrapped_lines(self):
        page = BlocksPage(
            ((10, 10, 110, 20), "Test identi- \n"),
            ((11, 23, 120, 45), "fier and ion ex-\nchange"),
        )
        self.assertEqual(plain_page_text(page), "Test identifier and ion exchange")

    def test_scientific_notation_and_real_hyphens(self):
        page = BlocksPage(
            ((10, 10, 140, 70), "high-\ntemperature X-\nray 2 −\n3 and 10-\n12, 25 ± 2 µm, H₂O, 2 + 3"),
        )
        self.assertEqual(plain_page_text(page), "high-temperature X-ray 2 − 3 and 10- 12, 25 ± 2 µm, H₂O, 2 + 3")

    def test_real_compound_also_occurs_in_full(self):
        page = BlocksPage(((10, 10, 140, 30), "Ion-exchange by ion-\nexchange"))
        self.assertEqual(plain_page_text(page), "Ion-exchange by ion-exchange")

    def test_column_order_and_column_boundary(self):
        page = BlocksPage(
            ((10, 10, 150, 20), "First left col-"),
            ((170, 10, 310, 20), "fier starts right"),
            ((10, 22, 150, 32), "umn ends identi-"),
            ((170, 22, 310, 32), "Last right line."),
        )
        result = plain_page_text(page)
        self.assertIn("First left column ends identi-", result)
        self.assertLess(result.index("ends"), result.index("fier"))
        self.assertNotIn("identifier", result)

    def test_separate_table_rows_with_known_bounds(self):
        page = BlocksPage(
            ((10, 10, 110, 20), "Test identi-"),
            ((10, 22, 110, 32), "fier next cell"),
        )
        result = plain_page_text(page, [{"class": "table", "bbox": (5, 5, 115, 35)}])
        self.assertIn("identi-", result)
        self.assertNotIn("identifier", result)

    def test_jittered_cells_after_columns_keep_row_order(self):
        page = BlocksPage(
            ((10, 10, 150, 20), "First left line."),
            ((170, 10, 310, 20), "First right line."),
            ((10, 22, 150, 32), "Last left line."),
            ((170, 22, 310, 32), "Last right line."),
            ((10, 50, 60, 60), "Sample"), ((80, 49, 100, 59), "Mass"), ((120, 50, 150, 60), "Unit"),
        )
        self.assertEqual(
            plain_page_text(page).split(),
            "First left line. Last left line. First right line. Last right line. Sample Mass Unit".split(),
        )

    def test_paragraph_distance_missing_geometry_and_page_boundaries(self):
        for box1, box2 in (
            ((10, 10, 150, 20), (10, 50, 150, 60)),
            ((0, 0, 0, 0), (0, 0, 0, 0)),
        ):
            first = (box1, "Test identi-")
            second = (box2, "fier belongs elsewhere")
            self.assertEqual(plain_page_text(BlocksPage(first, second)), "Test identi-\n\nfier belongs elsewhere")
            self.assertEqual(plain_page_text(BlocksPage(first)), "Test identi-")
            self.assertEqual(plain_page_text(BlocksPage(second)), "fier belongs elsewhere")

    def test_same_block_table_cells_in_invisible_pdf(self):
        import pymupdf

        with pymupdf.open() as pdf:
            page = pdf.new_page(width=470, height=680)
            for x, y, text in (
                (15, 70, "The unusual scientific docu-"), (15, 86, "ment has multiple parts."),
                (15, 230, "identi-"), (75, 230, "fier"), (135, 230, "unit"),
                (15, 244, "second"), (75, 244, "row"), (135, 244, "4"),
            ):
                page.insert_text((x, y), text, fontsize=12, render_mode=3)
            result = plain_page_text(page)
        self.assertIn("document has multiple parts.", result)
        self.assertNotIn("identifier", result)
        self.assertIn("identi-", result)
        self.assertLess(result.index("unit"), result.index("second"))
