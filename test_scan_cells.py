"""Synthetic tests for guarded rereading of numeric OCR table cells."""
import subprocess
import unittest
from unittest.mock import patch

import pymupdf

from zotero_pdf_toolkit.miner import scan_cells
from zotero_pdf_toolkit.miner.extract import ExtractionError


class ScanCellTests(unittest.TestCase):
    def setUp(self):
        doc = pymupdf.open()
        self.addCleanup(doc.close)
        self.page = doc.new_page(width=400, height=240)
        self.bbox = (0, 0, 390, 235)
        self.grid = [
            ["Name", "Min", "Max", "Control"],
            ["A", "1.5", "2.3", "7"],
            ["B", "15", "26", "9"],
            ["C", "9.1", "3.2", "6"],
            ["D", "_n_", "_n_", "10"],
        ]

    def put(self, grid):
        for i, row in enumerate(grid):
            for j, text in enumerate(row):
                self.page.insert_text((20 + 55*j, 30 + 22*i), text.strip("*_"),
                                      fontsize=10, render_mode=3)

    def verify(self, grid, responses):
        with patch("zotero_pdf_toolkit.ocr.tesseract_command", return_value=("tesseract", {})), \
                patch.object(scan_cells, "_read", side_effect=responses) as reader:
            result = scan_cells.repair(self.page, self.bbox, grid)
        return result, reader

    def test_adjacent_identical_candidates_need_separate_readings(self):
        self.put(self.grid)
        result, reader = self.verify(self.grid, ["43", "43", "84", "86"])
        self.assertEqual(result[-1], ["D", "_43_", "_n_", "10"])
        self.assertEqual(self.grid[-1][1], "_n_")
        self.assertEqual([call.args[2] for call in reader.call_args_list], [4, 6, 4, 6])
        self.assertLess(reader.call_args_list[0].args[1].x1, reader.call_args_list[2].args[1].x0)

    def test_two_data_rows_preserve_existing_digits(self):
        grid = [["A", "11", "21", "31", "41", "51"], ["B", "b3", "16", "27", "32", "60"]]
        self.put(grid)
        for readings in (["83", "83"], ["84"], ["183"], ["83", "85"], [None]):
            with self.subTest(readings=readings):
                result, _ = self.verify(grid, readings)
                self.assertEqual(result[1][1], "83" if readings == ["83", "83"] else "b3")

    def test_ambiguous_or_non_numeric_contexts_do_not_start_ocr(self):
        self.grid.append(self.grid[-1][:])
        self.put(self.grid)
        for grid in (self.grid, self.grid[-2:], [["Test", "x", "y"], ["Sample", "X", "5"]]):
            with self.subTest(size=len(grid)):
                result, reader = self.verify(grid, [])
                self.assertEqual(grid, result)
                reader.assert_not_called()

    def test_missing_ocr_or_timeout_is_nonfatal(self):
        self.put(self.grid)
        for error in (ExtractionError("No engine"), subprocess.TimeoutExpired("synthetic", 5)):
            with self.subTest(error=type(error).__name__), \
                    patch("zotero_pdf_toolkit.ocr.tesseract_command", side_effect=error):
                self.assertEqual(scan_cells.repair(self.page, self.bbox, self.grid), self.grid)

    def test_rereading_uses_ordinary_ocr_and_one_confident_token(self):
        clip = pymupdf.Rect(10, 10, 35, 40)
        line = b"5\t1\t1\t1\t1\t1\t2\t4\t10\t20\t95.5\t81\n"
        for output, expected in ((line, "81"), (line*2, None),
                                 (line.replace(b"95.5", b"49.1"), None),
                                 (line.replace(b"81", b"8I"), None)):
            with self.subTest(output=output), patch.object(subprocess, "run") as run:
                run.return_value.returncode = 0
                run.return_value.stdout = output
                self.assertEqual(scan_cells._read(self.page, clip, 4, ("tesseract", {}), "eng"), expected)
                args = run.call_args.args[0]
                self.assertEqual(args[1:3], ["stdin", "stdout"])
                self.assertNotIn("whitelist", " ".join(args))
                self.assertTrue(run.call_args.kwargs["input"].startswith(b"\x89PNG"))
