"""Exercise PDF-only output with the real Tesseract and OCRmyPDF renderer."""

import io
import shutil
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

import pymupdf

from test_toolkit import make_pdf
from zotero_pdf_toolkit import searchable
from zotero_pdf_toolkit.__main__ import main
from zotero_pdf_toolkit.ocr import ocr_environment
from zotero_pdf_toolkit.models import ModelServer, ModelServerError


requires_tesseract = unittest.skipUnless(
    shutil.which("tesseract", path=ocr_environment().get("PATH")), "Requires Tesseract"
)


class SearchableTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.pdf = self.folder / "mixed.pdf"
        make_pdf(self.pdf, scan=True)
        self.original = self.pdf.read_bytes()

    def run_pdf(self, *extra, code=0):
        log = io.StringIO()
        with redirect_stdout(log), redirect_stderr(log):
            status = main(["--files", str(self.pdf), "--action", "searchable", "--ocr-lang", "eng", *extra])
        self.assertEqual(status, code, log.getvalue())
        return log.getvalue()

    def test_preview_is_read_only_and_conflicting_options_are_rejected(self):
        with (patch("zotero_pdf_toolkit.ocr.Review.connect") as connect,
              patch("zotero_pdf_toolkit.ocr.check_languages") as check,
              patch.object(searchable, "publish") as publish):
            log = self.run_pdf("--dry-run", "--ocr-review", "--in-place")
            self.assertIn("pages 2 of 2", log)
            self.assertIn("mixed.pdf.bak", log)
            connect.assert_not_called()
            check.assert_not_called()
            publish.assert_not_called()
        for flags in (["--ocr", "force"], ["--ocr", "off"], ["--force"], ["--in-place", "-o", "tmp"],
                      ["--validate-ocr"], ["--action", "markdown", "--dry-run", "--ocr", "off", "--validate-ocr"]):
            with self.assertRaises(SystemExit):
                self.run_pdf(*flags)
        self.assertEqual(self.pdf.read_bytes(), self.original)
        self.assertEqual(list(self.folder.iterdir()), [self.pdf])

    def test_validation_reports_missing_language_before_review_and_keeps_plan(self):
        with (patch("zotero_pdf_toolkit.ocr.tesseract_command", return_value=("tesseract", {})),
              patch("zotero_pdf_toolkit.ocr.subprocess.run", return_value=Mock(returncode=0, stdout="eng\n")),
              patch("zotero_pdf_toolkit.ocr.Review.connect") as connect,
              patch.object(searchable, "publish") as publish):
            report = self.run_pdf("--dry-run", "--validate-ocr", "--ocr-lang", "eng+ces", "--ocr-review", code=1)
        connect.assert_not_called()
        publish.assert_not_called()
        self.assertIn("Error: OCR validation failed. Missing Tesseract language packs: ces.", report)
        self.assertIn("pages 2 of 2", report)
        self.assertIn("to process 1, skipped 0, errors 0. OCR validation failed.", report)
        self.assertEqual(list(self.folder.iterdir()), [self.pdf])

    @requires_tesseract
    def test_validation_uses_one_synthetic_scan_per_batch_and_checks_review(self):
        other = self.folder / "other.pdf"
        other.write_bytes(self.original)
        with (patch("zotero_pdf_toolkit.ocr.secrets.randbelow", return_value=12345),
              patch.object(ModelServer, "models", return_value=["vision"]),
              patch.object(ModelServer, "transcribe", return_value="Sample code: 112345") as read,
              patch.object(ModelServer, "chat") as chat,
              patch.object(searchable, "_verify", wraps=searchable._verify) as verify):
            output = io.StringIO()
            with redirect_stdout(output), redirect_stderr(output):
                result = main(["--files", str(self.pdf), str(other), "--action", "searchable", "--in-place",
                               "--dry-run", "--validate-ocr", "--ocr-lang", "eng", "--ocr-review",
                               "--ocr-provider", "lmstudio", "--ocr-server-url", "http://localhost:1234",
                               "--ocr-model", "vision"])
        self.assertEqual(result, 0, output.getvalue())
        self.assertIn("OCR validation passed", output.getvalue())
        self.assertIn("Total 2, to process 2", output.getvalue())
        chat.assert_not_called()
        read.assert_called_once()
        verify.assert_called_once()
        sample, target, changed = verify.call_args.args
        self.assertEqual(changed, [0])
        self.assertNotEqual(sample.parent, self.folder)
        self.assertFalse(sample.exists() or target.exists())
        self.assertEqual(set(self.folder.iterdir()), {self.pdf, other})
        self.assertTrue(self.pdf.read_bytes() == other.read_bytes() == self.original)

    @requires_tesseract
    def test_validation_checks_local_ocr_even_if_review_server_is_offline(self):
        with (patch("zotero_pdf_toolkit.ocr.secrets.randbelow", return_value=12345),
              patch("zotero_pdf_toolkit.ocr.Review.connect", side_effect=ModelServerError("offline"))):
            report = self.run_pdf("--dry-run", "--validate-ocr", "--ocr-review", code=1)
        self.assertIn("Local OCR passed. OCR review failed. offline", report)
        self.assertIn("pages 2 of 2", report)
        self.assertEqual(list(self.folder.iterdir()), [self.pdf])

    @requires_tesseract
    def test_validation_rejects_wrong_model_code_without_tesseract_fallback(self):
        with (patch("zotero_pdf_toolkit.ocr.secrets.randbelow", return_value=12345),
              patch.object(ModelServer, "models", return_value=["vision"]),
              patch.object(ModelServer, "transcribe", return_value="Sample code: 112346")):
            report = self.run_pdf("--dry-run", "--validate-ocr", "--ocr-review", "--ocr-model", "vision",
                                  "--ocr-server-url", "http://localhost:1234", code=1)
        self.assertIn("Error: OCR validation failed. OCR review failed.", report)
        self.assertNotIn("OCR validation passed", report)
        self.assertIn("pages 2 of 2", report)
        self.assertEqual(self.pdf.read_bytes(), self.original)
        self.assertEqual(list(self.folder.iterdir()), [self.pdf])

    @requires_tesseract
    def test_summary_validation_runs_ocrmypdf_without_model_or_document_output(self):
        with (patch("zotero_pdf_toolkit.ocr.secrets.randbelow", return_value=12345),
              patch.object(ModelServer, "request") as request,
              patch("zotero_pdf_toolkit.pipeline.Batch.process") as process,
              patch.object(searchable, "publish") as publish):
            report = self.run_pdf("--action", "summary", "--dry-run", "--validate-ocr")
        request.assert_not_called()
        process.assert_not_called()
        publish.assert_not_called()
        self.assertIn("OCR validation passed", report)
        self.assertIn("Create Markdown summary", report)
        self.assertEqual(self.pdf.read_bytes(), self.original)
        self.assertEqual(list(self.folder.iterdir()), [self.pdf])

    def test_existing_hidden_text_and_short_digital_text_are_both_protected(self):
        with pymupdf.open(self.pdf) as pdf:
            page = pdf[1]
            page.insert_text((10, 20), "1", render_mode=3)
            pdf.saveIncr()
        self.assertIn("No pages need", self.run_pdf("--dry-run", "--in-place"))

    def test_zotero_preview_plans_local_pdf_only(self):
        client = Mock()
        client.item.return_value = {"key": "ATT00001", "data": {
            "itemType": "attachment", "contentType": "application/pdf",
            "linkMode": "linked_file", "path": str(self.pdf),
        }}
        with (patch("zotero_pdf_toolkit.pipeline.zotero.build_client",
                    return_value=(client, "user", "0")) as build,
              redirect_stdout(io.StringIO()) as preview):
            self.assertEqual(main(["--zotero-item", "ATT00001", "--action", "searchable",
                                   "--in-place", "--dry-run"]), 0)
        build.assert_called_once_with(False, write_notes=False)
        client.create_items.assert_not_called()
        self.assertIn("Update original:", preview.getvalue())
        self.assertEqual(self.pdf.read_bytes(), self.original)

    @requires_tesseract
    def test_searchable_copy_preserves_images_and_digital_text(self):
        out = self.folder / "mixed.ocr.pdf"
        with patch("zotero_pdf_toolkit.pipeline.summarize.summarize") as summarize:
            self.run_pdf()
            summarize.assert_not_called()
        self.assertEqual(self.pdf.read_bytes(), self.original)
        self.assertTrue(out.read_bytes().startswith(self.original))
        self.assertEqual(set(self.folder.iterdir()), {self.pdf, out})
        with pymupdf.open(self.pdf) as before, pymupdf.open(out) as after:
            self.assertEqual(before[0].get_text(), after[0].get_text())
            self.assertEqual(before[0].get_contents(), after[0].get_contents())
            self.assertIn("catalyst sample", after[1].get_text())
            self.assertTrue(all(span["type"] == 3 for span in after[1].get_texttrace()))
            image = before[1].get_images()[0][0]
            self.assertEqual(before.xref_stream_raw(image), after.xref_stream_raw(image))
            self.assertEqual(before[1].get_pixmap().samples, after[1].get_pixmap().samples)
        self.assertEqual(searchable.plan(out), (2, []))
        self.assertIn("Skipped", self.run_pdf())

    @requires_tesseract
    def test_in_place_is_verified_before_replacement_and_is_idempotent(self):
        with patch.object(searchable, "_appearance", side_effect=[b"old", b"new"]):
            self.assertIn("Image verification failed", self.run_pdf("--in-place", code=1))
        self.assertEqual(self.pdf.read_bytes(), self.original)
        self.assertEqual(list(self.folder.iterdir()), [self.pdf])
        self.run_pdf("--in-place")
        self.assertEqual(self.pdf.with_suffix(".pdf.bak").read_bytes(), self.original)
        saved = self.pdf.read_bytes()
        self.assertTrue(saved.startswith(self.original))
        self.assertIn("No pages need", self.run_pdf("--in-place"))
        self.assertEqual(self.pdf.read_bytes(), saved)

    @requires_tesseract
    def test_optional_review_only_receives_the_scan_and_never_uses_summary_model(self):
        with (patch.object(ModelServer, "models", return_value=["vision"]),
              patch.object(ModelServer, "transcribe", return_value="unrelated response") as read,
              patch.object(ModelServer, "chat") as chat):
            report = self.run_pdf("--ocr-review", "--ocr-model", "vision",
                                  "--ocr-provider", "lmstudio", "--ocr-server-url", "http://localhost:1234")
        chat.assert_not_called()
        read.assert_called_once()
        self.assertIn("OCR review error, page 2", report)
        self.assertEqual(searchable.plan(self.folder / "mixed.ocr.pdf"), (2, []))

    @requires_tesseract
    def test_rotated_cropped_scans_keep_word_positions_and_encoded_jpeg(self):
        path = self.folder / "rotated.pdf"
        with pymupdf.open() as pdf, pymupdf.open() as visual:
            page = visual.new_page(width=400, height=220)
            page.insert_text((38, 83), "Testing text layer position.", fontsize=25)
            page.insert_text((38, 130), "Sample code KX-572.", fontsize=23)
            jpeg = page.get_pixmap(dpi=165).tobytes("jpeg")
            for rotation in (0, 90, 180, 270):
                w, h = (220, 400) if rotation % 180 else (400, 220)
                page = pdf.new_page(width=w + 60, height=h + 60)
                box = pymupdf.Rect(20, 20, w + 20, h + 20)
                page.insert_image(box, stream=jpeg, rotate=rotation)
                page.set_cropbox(box)
                page.set_rotation(rotation)
            pdf.save(path)
        out = self.folder / "rotated.ocr.pdf"
        with redirect_stderr(io.StringIO()):
            searchable.publish(path, out, [1, 2, 3, 4], "eng", None, in_place=False)
        with pymupdf.open(out) as pdf:
            for page in pdf:
                word = page.get_text("words")[0]
                rect = pymupdf.Rect(word[:4]) * page.rotation_matrix
                self.assertEqual(word[4], "Testing")
                self.assertAlmostEqual(rect.x0, 38, delta=3)
                self.assertTrue(rect.y0 < 80 < rect.y1)
                self.assertEqual(pdf.xref_stream_raw(page.get_images()[0][0]), jpeg)
