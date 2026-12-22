"""Page selection and scientific data regression tests. No article files required."""

import shutil
import sys
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import MagicMock, patch

import pymupdf
from markdown_it import MarkdownIt

from zotero_pdf_toolkit import ocr
from zotero_pdf_toolkit.__main__ import parser
from zotero_pdf_toolkit.miner import extract, quality
from zotero_pdf_toolkit.pipeline import Batch


TEXT = "Test identi-\nfier and ion ex-\nchange\n25 ± 2 µm\nH₂O    1.5 Ω cm²"
TABLE = ("Test identifier and ion exchange\n\n| Quantity | Result |\n|---|---|\n"
         "| Thickness | 25 ± 2 µm |\n| H₂O | 1.5 Ω cm² |")


def convert(raw, markdown, mode=3):
    page = MagicMock()
    page.rect.width = 500
    page.get_texttrace.return_value = [{"chars": [1], "type": mode}]
    blocks = [(0, 0, 0, 0, line, i, 0) for i, line in enumerate(raw.splitlines())]
    page.get_text.side_effect = lambda *a, **k: blocks if a else raw
    doc = MagicMock(needs_pass=False, page_count=1, metadata={})
    doc.__enter__.return_value = doc
    doc.__getitem__.return_value = page
    chunk = {"text": markdown, "page_boxes": [{"class": "table"}]}
    reader, layout = MagicMock(), MagicMock()
    reader.open.return_value = doc
    layout.to_markdown.return_value = [chunk]
    with (patch.dict(sys.modules, {"pymupdf": reader, "pymupdf4llm": layout}),
          patch.object(extract.pdf_hints, "collect_hints", return_value=extract.pdf_hints.PdfHints()),
          patch.object(extract.equations, "recover_formulas",
                       wraps=extract.equations.recover_formulas) as recovery):
        result = extract.pdf_to_markdown(Path("sample.pdf"))
    return result, recovery.called


class MarkdownQualityTests(unittest.TestCase):
    def test_complete_table_on_both_text_layers(self):
        for mode in (0, 3):
            with self.subTest(mode=mode):
                result, recovered = convert(TEXT, TABLE, mode)
                self.assertIn("|---|---|", result.markdown)
                self.assertIn("Test identifier and ion exchange", result.markdown)
                self.assertIn("25 ± 2 μm", result.markdown)
                self.assertIn("H₂O | 1.5 Ω cm²", result.markdown)
                self.assertTrue(recovered)
                self.assertEqual(result.ocr_layer_pages, [1] if mode == 3 else [])
                self.assertEqual(result.text_fallback_pages, [])
                self.assertEqual(result.tables, 1)

    def test_missing_truncated_or_corrupted_layout(self):
        for candidate in ("", TABLE[:46], TABLE.replace("±", "+"), TABLE.replace("₂", "2"),
                          TABLE.replace("1.5", "15"), TABLE.replace("cm²", "cm2")):
            with self.subTest(candidate=candidate):
                result, _ = convert(TEXT, candidate)
                self.assertIn("25 ± 2 μm", result.markdown)
                self.assertIn("1.5 Ω cm²", result.markdown)
                self.assertEqual(result.text_fallback_pages, [1])
                self.assertTrue(result.fallback_reasons[1])
                self.assertEqual((result.table_regions, result.tables), (1, 0))

    def test_invisible_text_mislabelled_as_an_image_is_not_lost(self):
        raw = "Thickness measured at 25 ± 2 µm"
        result, _ = convert(raw, "<!-- Start of picture text -->" + raw + "<!-- End of picture text -->")
        self.assertIn("Thickness measured at 25 ± 2 μm", result.markdown)
        self.assertEqual(result.fallback_reasons, {1: "empty layout"})

    def test_misplaced_headers_units_and_readings(self):
        raw = "Sample\nMass\nLength\nA\n20 g\n30 m\nB\n50 g\n60 m"
        md = "|Sample|Mass|Length|\n|---|---|---|\n|A|20 g|30 m|\n|B|50 g|60 m|"
        self.assertEqual(convert(raw, md)[0].tables, 1)
        for before, after in (("20 g|30 m", "30 g|20 m"), ("20 g|30 m", "20 m|30 g"),
                              ("Mass|Length", "Length|Mass"), ("Mass", ""), ("60 m", "60")):
            with self.subTest(before=before, after=after):
                result, _ = convert(raw, md.replace(before, after))
                self.assertEqual(result.tables, 0)
                self.assertEqual(result.text_fallback_pages, [1])

    def test_only_rendered_tables_count(self):
        result, _ = convert("Text only.", "Text only.")
        self.assertEqual(result.text_fallback_pages, [])
        self.assertEqual((result.table_regions, result.tables), (1, 0))
        result, _ = convert(TEXT, TABLE + "\n\n|X|Y|\n|---|---|\n|2 + 3|5|")
        self.assertEqual((result.table_regions, result.tables), (1, 2))
        self.assertIn("2 + 3", result.markdown)

    def test_grid_geometry_repairs_flattened_or_swapped_cells(self):
        with pymupdf.open() as pdf:
            page = pdf.new_page(width=420, height=235)
            rows = (("Sample", "Length", "Mass"), ("Ag", "23", "45"), ("Zn", "11", "27"))
            for i, row in enumerate(rows):
                for j, value in enumerate(row):
                    page.insert_text((32+118*j, 90+28*i), value, render_mode=3)
            for kind, raw in (
                ("table", "|Sample|Mass|Length|\n|---|---|---|\n|Ag|23|45|\n|Zn|27|11|"),
                ("table", "|Sample<br>Length<br>Mass<br>Ag<br>23<br>45<br>Zn<br>11<br>27|\n|---|"),
                ("text", "Sample Length Mass Ag 23 45 Zn 11 27"),
            ):
                box = {"class": kind, "pos": (0, len(raw)), "bbox": (28, 80, 310, 152)}
                chunk = {"text": raw, "page_boxes": [box]}
                text, count = quality.repair_tables(page, chunk, raw)
                self.assertEqual(count, 1)
                self.assertEqual(text.strip(), "|Sample|Length|Mass|\n|---|---|---|\n|Ag|23|45|\n|Zn|11|27|")
            # Do not silently drop a caption outside the proposed cells.
            raw = "Table 1. Sample Length Mass Ag 23 45 Zn 11 27"
            box["pos"] = (0, len(raw))
            self.assertEqual(quality.repair_tables(page, dict(chunk, text=raw), raw), (raw, 0))

    def test_forced_ocr_can_restore_only_matching_notation(self):
        source = "H₂O 1.5 Ω cm² 10⁻³ 25 ± 2 µm 2 + 3"
        text = "H2O 1.5 Ω cm2 10-3 25 ± 2 um 2 + 3"
        self.assertEqual(quality.restore_notation(source, text), (source, 4))
        for reference, raw in (("10³ 103", "103 103"), ("10³", "103.45"), ("H₂O", "H20"),
                               ("25 ± 2", "25 + 2"), ("μm um", "um um"), ("10⁻³", "10-4")):
            self.assertEqual(quality.restore_notation(reference, raw), (raw, 0))

    def test_force_still_runs_ocr_and_reports_missing_symbols(self):
        def fake_ocr(source, target, pages, language, review):
            with pymupdf.open() as pdf:
                page = pdf.new_page()
                page.insert_text((40, 100), "New OCR reading with 25 2 um and other text.", render_mode=3)
                pdf.save(target)

        with tempfile.TemporaryDirectory() as temp, ExitStack() as stack:
            source = Path(temp) / "force.pdf"
            with pymupdf.open() as pdf:
                page = pdf.new_page()
                page.insert_text((40, 100), "Digital reading with 25 ± 2 µm and other text.")
                pdf.save(source)
            args = parser().parse_args(["--files", str(source), "--ocr", "force"])
            with patch.object(ocr, "repair_pdf", side_effect=fake_ocr) as run:
                text, result = Batch(args, stack).extract(source)
            run.assert_called_once()
            self.assertIn("New OCR reading", text)
            self.assertEqual(result.ocr_processed_pages, [1])
            self.assertEqual(result.existing_ocr_pages, [])
            self.assertEqual(result.symbol_warnings, [1])

    @unittest.skipUnless(shutil.which("tesseract", path=ocr.ocr_environment().get("PATH")), "Requires Tesseract")
    def test_mixed_pdf(self):
        with tempfile.TemporaryDirectory() as temp, ExitStack() as stack:
            source = Path(temp) / "mixed.pdf"
            with pymupdf.open() as pdf:
                page = pdf.new_page(width=420, height=235)
                page.insert_text((32, 54), "Digital page with original text. 2 + 3", fontsize=15)
                sample, png = ocr.sample_image()
                page = pdf.new_page(width=400, height=180)
                page.insert_image(page.rect, stream=png)
                page = pdf.new_page(width=420, height=235)
                page.insert_text((32, 54), "Existing text layer with a table of measurements", render_mode=3)
                for i, row in enumerate((("Sample", "Length", "Mass"), ("Ag", "23", "45"), ("Zn", "11", "27"))):
                    for j, value in enumerate(row):
                        page.insert_text((32+118*j, 90+28*i), value, render_mode=3)
                pdf.save(source)
            original = source.read_bytes()
            args = parser().parse_args(["--files", str(source), "--page-separators", "--ocr-lang", "eng"])
            text, result = Batch(args, stack).extract(source)
            self.assertEqual(source.read_bytes(), original)
            self.assertIn("2 + 3", text)
            self.assertIn(sample, text)
            for n in (1, 2, 3):
                self.assertIn(f"<!-- page {n} -->", text)
            info = result.page_info()
            self.assertEqual(info["ocr_pages"], [2, 3])
            self.assertEqual(info["existing_ocr_pages"], [3])
            self.assertEqual(info["ocr_processed_pages"], [2])
            self.assertEqual(result.textless_pages, [])
            tokens = MarkdownIt("commonmark").enable("table").parse(text)
            self.assertEqual(result.tables, sum(t.type == "table_open" for t in tokens))
            self.assertIn("|Ag|23|45|", text.replace(" ", ""))
            self.assertIn("|Zn|11|27|", text.replace(" ", ""))


if __name__ == "__main__":
    unittest.main()
