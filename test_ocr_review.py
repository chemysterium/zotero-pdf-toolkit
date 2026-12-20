"""Tests for independent model OCR and the Tesseract layout contract."""

import base64
import io
import json
import os
import shutil
import tempfile
import threading
import unittest
from contextlib import ExitStack, redirect_stderr, redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from ocrmypdf import BoundingBox, OcrClass, OcrElement

from test_toolkit import make_pdf
from zotero_pdf_toolkit.__main__ import main, parser
from zotero_pdf_toolkit.models import IncompleteModelResponse, ModelServer, ModelServerError
from zotero_pdf_toolkit.ocr import Review, ocr_environment
from zotero_pdf_toolkit.ocr_review import reconcile
from zotero_pdf_toolkit.pipeline import Batch


def words(text):
    return [OcrElement(OcrClass.WORD, text=token, confidence=0.65,
                       bbox=BoundingBox(i * 50, 20, i * 50 + 45, 40))
            for i, token in enumerate(text.split())]


class ReviewTests(unittest.TestCase):
    def test_only_uncertain_words_change_inside_their_original_boxes(self):
        source = words("Rychlost rekce, závisí na koncentraci činidla 37.5 mg a vzorku KX-S72.")
        boxes = [word.bbox for word in source]
        source[4].confidence = 0.97
        count = reconcile(source, "# Rychlost **reakce** závisí na koncentrači činidla 87.5 mg a vzorku KX-572.")
        self.assertEqual(count, 1)
        self.assertEqual(" ".join(w.text for w in source),
                         "Rychlost reakce, závisí na koncentraci činidla 37.5 mg a vzorku KX-S72.")
        self.assertEqual([word.bbox for word in source], boxes)

    def test_no_invented_words_or_wholesale_rewrites(self):
        original = "The optical measurement was repeated after filtration."
        source = words(original)
        self.assertEqual(reconcile(source, "The optical measurement was never repeated after filtration."), 0)
        self.assertEqual(reconcile(source, "The optical measurement was repeated after evaporation."), 0)
        with self.assertRaises(ValueError):
            reconcile(source, "Here is an entirely different invented text")
        self.assertEqual(" ".join(w.text for w in source), original)

    def test_vision_protocols_and_truncated_transcript(self):
        for provider in ("ollama", "lmstudio", "unsloth"):
            with self.subTest(provider=provider), ModelServer(provider, "http://localhost") as server:
                message = {"content": "Recognized text"}
                reply = ({"message": message, "done_reason": "stop"} if provider == "ollama" else
                         {"choices": [{"message": message, "finish_reason": "stop"}]})
                with patch.object(server, "request", return_value=reply) as request:
                    self.assertEqual(server.transcribe(b"test-image", "DeepSeek-OCR-2"), "Recognized text")
                    method, path, payload = request.call_args.args
                    self.assertEqual(method, "POST")
                    self.assertEqual(len(payload["messages"]), 1)
                    user = payload["messages"][0]
                    self.assertEqual(user["role"], "user")
                    if provider == "ollama":
                        self.assertEqual(path, "/api/chat")
                        image = user["images"][0]
                        self.assertEqual(payload["options"]["temperature"], 0)
                        reply["done_reason"] = "length"
                    else:
                        self.assertEqual(path, "/v1/chat/completions")
                        url = user["content"][0]["image_url"]["url"]
                        self.assertTrue(url.startswith("data:image/png;base64,"))
                        image = url.split(",")[1]
                        self.assertEqual(user["content"][1]["text"], "Free OCR.")
                        self.assertEqual(payload["temperature"], 0)
                        reply["choices"][0]["finish_reason"] = "length"
                    self.assertEqual(base64.b64decode(image), b"test-image")
                    with self.assertRaises(IncompleteModelResponse):
                        server.transcribe(b"test-image", "DeepSeek-OCR-2")

    def test_diagnostic_requires_reading_the_image(self):
        review = Review("lmstudio", "http://localhost", "vision", 10)
        with (patch("zotero_pdf_toolkit.ocr.secrets.randbelow", return_value=12345),
              patch.object(ModelServer, "models", return_value=["vision"]),
              patch.object(ModelServer, "transcribe", side_effect=["OK", "Sample code: 112345"]) as read):
            with self.assertRaises(ModelServerError):
                review.test_image()
            self.assertEqual(review.test_image(), "vision")
            self.assertTrue(read.call_args.args[0].startswith(b"\x89PNG"))

    def test_unreachable_server_falls_back_once_and_digital_pdf_does_not_connect(self):
        args = parser().parse_args(["--files", "test.pdf", "--ocr-review", "--ocr-provider", "unsloth",
                                    "--ocr-server-url", "http://localhost:8888", "--ocr-model", "vision"])
        with (tempfile.TemporaryDirectory() as folder, ExitStack() as stack, redirect_stderr(io.StringIO()) as log,
              patch.object(Review, "connect", side_effect=ModelServerError("offline")) as connect):
            batch = Batch(args, stack)
            path = Path(folder) / "digital.pdf"
            make_pdf(path)
            self.assertIn("Digital page", batch.extract(path)[0])
            connect.assert_not_called()
            self.assertIsNone(batch.review)
            self.assertIsNone(batch.review)
            connect.assert_called_once()
            self.assertIn("OCR review error: offline", log.getvalue())

    @unittest.skipUnless(shutil.which("tesseract", path=ocr_environment().get("PATH")), "Requires Tesseract")
    def test_real_plugin_requires_a_correct_reading_only_during_validation(self):
        calls = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def answer(self, data):
                body = json.dumps(data).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                self.answer({"data": [{"id": "test-vision"}]})

            def do_POST(self):
                payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                calls.append((self.headers.get("Authorization"), payload))
                self.answer({"choices": [{"message": {"content": self.server.reading},
                                          "finish_reason": self.server.finish_reason}]})

        with (tempfile.TemporaryDirectory() as folder, ThreadingHTTPServer(("127.0.0.1", 0), Handler) as http,
              patch.dict(os.environ, {"UNSLOTH_API_KEY": "testing-only"})):
            path = Path(folder) / "mixed.pdf"
            make_pdf(path, scan=True)
            original = path.read_bytes()
            url = f"http://127.0.0.1:{http.server_port}"
            args = ["--files", str(path), "--ocr-review", "--ocr-provider", "unsloth",
                    "--ocr-server-url", url, "--ocr-model", "test-vision", "--ocr-lang", "eng"]
            thread = threading.Thread(target=http.serve_forever)
            thread.start()
            try:
                http.finish_reason = "stop"
                for expected, http.reading in [(0, "Sample code: 112345"), (1, "Sample code: 112346")]:
                    preview = io.StringIO()
                    with (patch("zotero_pdf_toolkit.ocr.secrets.randbelow", return_value=12345),
                          redirect_stderr(preview), redirect_stdout(preview)):
                        status = main([*args, "--dry-run", "--validate-ocr"])
                    self.assertEqual(status, expected, preview.getvalue())
                    message = "OCR review failed" if expected else "OCR validation passed"
                    self.assertIn(message, preview.getvalue())
                    self.assertNotIn("Traceback", preview.getvalue())
                    self.assertNotIn("testing-only", preview.getvalue())
                    self.assertEqual(list(path.parent.iterdir()), [path])
                self.assertEqual(len(calls), 2)
                calls.clear()
                http.reading, http.finish_reason = "wrong", "length"
                report = io.StringIO()
                with redirect_stderr(report):
                    code = main(args)
            finally:
                http.shutdown()
                thread.join()
            self.assertEqual(code, 0, report.getvalue())
            self.assertEqual(len(calls), 1, report.getvalue())
            self.assertEqual(calls[0][0], "Bearer testing-only")
            self.assertEqual(calls[0][1]["model"], "test-vision")
            self.assertIn("OCR review error, page 2", report.getvalue())
            self.assertNotIn("testing-only", report.getvalue())
            self.assertEqual(path.read_bytes(), original)
            text = path.with_suffix(".pdf.md").read_text(encoding="utf-8")
            self.assertIn("Digital page with original text.", text)
            self.assertIn("catalyst sample", text)
            self.assertNotIn("wrong", text)
