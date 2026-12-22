"""Regression coverage for the integrated workflow and model protocols."""

import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import Mock, PropertyMock, patch

import pymupdf
from docx import Document as WordDocument

from zotero_pdf_toolkit.__main__ import main
from zotero_pdf_toolkit.models import IncompleteModelResponse, ModelServer, ModelServerError
from zotero_pdf_toolkit.ocr import inspect_pdf, ocr_environment
from zotero_pdf_toolkit.progress import read_progress
from zotero_pdf_toolkit.settings import model_api_key, save_model_credential, save_zotero_credentials, server_url

TEXT = "The catalyst sample was analyzed. The reaction provided consistent results."


def make_pdf(path, *, scan=False, damaged=False):
    with pymupdf.open() as pdf:
        pdf.new_page().insert_text((50, 80), "Digital page with original text.", fontsize=16)
        with pymupdf.open() as visual:
            page = visual.new_page()
            for row in range(8):
                page.insert_text((50, 80 + row * 24), TEXT, fontsize=14)
            if scan:
                pdf.new_page().insert_image(page.rect, pixmap=page.get_pixmap(dpi=175))
            elif damaged:
                font = page.get_fonts()[0][0]
                mappings = "\n".join(f"<{i:02X}> <FFFD>" for i in range(32, 127))
                cmap = (
                    "/CIDInit /ProcSet findresource begin\n12 dict begin\nbegincmap\n"
                    "/CMapName /Damaged def\n/CMapType 2 def\n1 begincodespacerange\n"
                    "<00> <FF>\nendcodespacerange\n95 beginbfchar\n" + mappings +
                    "\nendbfchar\nendcmap\nCMapName currentdict /CMap defineresource pop\nend\nend"
                )
                xref = visual.get_new_xref()
                visual.update_object(xref, "<<>>")
                visual.update_stream(xref, cmap.encode("ascii"))
                visual.xref_set_key(font, "ToUnicode", f"{xref} 0 R")
                pdf.insert_pdf(visual)
        pdf.save(path)


class ToolkitTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def cli(self, *args):
        with redirect_stderr(io.StringIO()):
            return main([str(arg) for arg in args])

    def test_batch_keeps_subfolders_existing_output_and_input(self):
        source = self.root / "source"
        out = source / "export"
        nested = source / "podadresář"
        nested.mkdir(parents=True)
        pdf = source / "stejné.pdf"
        make_pdf(pdf)
        make_pdf(nested / pdf.name)

        docx = WordDocument()
        docx.add_heading("Výsledky", level=1)
        table = docx.add_table(rows=2, cols=2)
        table.cell(0, 0).text = "Vzorek"
        table.cell(1, 0).text = "A"
        docx.save(source / "stejné.docx")
        original = source / "stejné.md"
        original.write_text("# Původní Markdown\n", encoding="utf-8")
        args = ["--directory", source, "--recursive", "-o", out, "--no-front-matter"]
        self.assertEqual(self.cli(*args), 0)
        self.assertIn("Digital page", (out / "stejné.pdf.md").read_text(encoding="utf-8"))
        self.assertIn("| Vzorek", (out / "stejné.docx.md").read_text(encoding="utf-8"))
        self.assertTrue((out / "podadresář" / "stejné.pdf.md").is_file())
        edited = out / "stejné.extracted.md"
        edited.write_text("ruční úprava", encoding="utf-8")
        self.assertEqual(self.cli(*args), 0)
        self.assertEqual(edited.read_text(encoding="utf-8"), "ruční úprava")
        self.assertEqual(self.cli(*args, "--force"), 0)
        self.assertEqual(edited.read_text(encoding="utf-8"), original.read_text(encoding="utf-8"))
        self.assertEqual(original.read_text(encoding="utf-8"), "# Původní Markdown\n")

    def test_dry_run_counts_outputs_skips_and_errors_without_processing(self):
        source = self.root / "scan.pdf"
        make_pdf(source, scan=True)
        done = self.root / "done.md"
        done.write_text("# Source\n", encoding="utf-8")
        out = self.root / "export"
        out.mkdir()
        existing = out / "done.md.summary.md"
        existing.write_text("ruční úprava", encoding="utf-8")
        args = [
            "--files", source, done, self.root / "missing.md", "--action", "summary",
            "--dry-run", "--gui-progress", "--ocr-lang", "ces+eng", "-o", out,
            "--ocr-review", "--ocr-provider", "lmstudio", "--ocr-model", "test-vision",
            "--ocr-server-url", "http://127.0.0.1:1234",
        ]
        preview = io.StringIO()
        with (patch("zotero_pdf_toolkit.pipeline.Batch.process") as process,
              patch("zotero_pdf_toolkit.ocr.Review.connect") as connect, redirect_stdout(preview)):
            self.assertEqual(self.cli(*args), 1)
            process.assert_not_called()
            connect.assert_not_called()
        self.assertIn("Total 3, to process 1, skipped 1, errors 1", preview.getvalue())
        self.assertIn("OCR (ces+eng): pages 2 of 2.", preview.getvalue())
        self.assertIn("OCR review after Tesseract: lmstudio, test-vision", preview.getvalue())
        self.assertIn("Create Markdown summary:", preview.getvalue())
        self.assertIn("scan.pdf.summary.md", preview.getvalue())
        self.assertIn("Will skip existing file:", preview.getvalue())
        self.assertIn("missing.md", preview.getvalue())
        progress = [state for line in preview.getvalue().split("\n") if (state := read_progress(line))]
        self.assertEqual(progress, [
            (0, 3, ""), (0, 3, "scan.pdf"), (1, 3, ""), (1, 3, "done.md"),
            (2, 3, ""), (2, 3, "missing.md"), (3, 3, ""),
        ])
        self.assertEqual(list(out.iterdir()), [existing])

        overwrite = io.StringIO()
        with redirect_stdout(overwrite):
            self.assertEqual(self.cli("--files", done, "--action", "summary", "--dry-run", "--force", "-o", out), 0)
        self.assertIn("Overwrite Markdown summary:", overwrite.getvalue())
        self.assertEqual(existing.read_text(encoding="utf-8"), "ruční úprava")

    @unittest.skipUnless(
        shutil.which("tesseract", path=ocr_environment().get("PATH")), "Tesseract is not installed"
    )
    def test_real_ocr_for_scan_and_damaged_text(self):
        for label in ("scan", "damaged"):
            with self.subTest(label=label):
                pdf = self.root / f"{label}.pdf"
                make_pdf(pdf, scan=label == "scan", damaged=label == "damaged")
                original = pdf.read_bytes()
                self.assertEqual(inspect_pdf(pdf), (2, [2]))
                result = subprocess.run(
                    [sys.executable, "-m", "zotero_pdf_toolkit", "--files", str(pdf),
                     "--ocr-lang", "eng", "--page-separators"],
                    capture_output=True, encoding="utf-8", errors="replace", timeout=60,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                text = pdf.with_suffix(".pdf.md").read_text(encoding="utf-8")
                self.assertIn("Digital page with original text.", text)
                self.assertIn("catalyst sample", text)
                self.assertIn("<!-- page 2 -->", text)
                self.assertEqual(pdf.read_bytes(), original)

    def test_zotero_collection_with_linked_pdf(self):
        pdf = self.root / "linked.pdf"
        make_pdf(pdf)
        collection = {"key": "COLL0123", "data": {"name": "Kolekce"}}
        paper = {"key": "PAPR0123", "data": {"itemType": "journalArticle", "title": "Článek"}}
        attachment = {"key": "ATTC0123", "data": {
            "itemType": "attachment", "contentType": "application/pdf", "linkMode": "linked_file",
            "path": "attachments:linked.pdf", "parentItem": paper["key"],
        }}
        client = Mock()
        client.everything.side_effect = lambda records: records
        client.collections.return_value = [collection]
        client.collections_sub.return_value = []
        client.collection_items_top.return_value = [paper]
        client.items.return_value = [attachment]
        out = self.root / "output"
        with patch("zotero_pdf_toolkit.zotero_source.build_client", return_value=(client, "user", "0")):
            code = self.cli(
                "--zotero-collection", "Kolekce", "--recursive", "--linked-dir", self.root, "-o", out,
            )
        self.assertEqual(code, 0)
        md = (out / "Článek (PAPR0123).md").read_text(encoding="utf-8")
        self.assertIn("zotero://select/library/items/PAPR0123", md)
        self.assertIn("Digital page", md)

    def test_summary_note_attaches_to_article_and_skips_an_existing_note(self):
        self.enterContext(patch("zotero_pdf_toolkit.settings.ZOTERO_CREDENTIAL_PATH", self.root / "zotero.json"))
        self.enterContext(patch.dict(os.environ, {
            "ZOTERO_LIBRARY_TYPE": "", "ZOTERO_LIBRARY_ID": "", "ZOTERO_API_KEY": "",
        }))
        save_zotero_credentials("user", "", "synthetic-zotero-key")
        source = self.root / "linked.pdf"
        make_pdf(source)
        attachment = {"key": "ATTC0123", "data": {
            "itemType": "attachment", "contentType": "application/pdf", "linkMode": "linked_file",
            "path": str(source), "parentItem": "PAPR0123",
        }}
        article = {"key": "PAPR0123", "data": {"title": "Článek <A & B>"}}
        model = Mock()
        model.chat.return_value = "## Výsledky\n- **Text**\n\n<script>alert(1)</script>"
        for target in ("zotero", "both"):
            with self.subTest(target=target):
                client = Mock()
                client.item.side_effect = {"ATTC0123": attachment, "PAPR0123": article}.__getitem__
                client.everything.side_effect = lambda records: records
                client.children.return_value = [{"data": {
                    "itemType": "note", "parentItem": "PAPR0123", "note": "<h1>AI Summary: Old</h1><p> </p>",
                }}]
                client.create_items.return_value = {"successful": {"0": {"key": "NOTE0123"}}, "failed": {}}
                out = self.root / target
                args = ["--zotero-item", "ATTC0123", "--action", "summary", "--summary-target", target, "-o", out]
                identity = Mock()
                identity.json.return_value = {"userID": 123}
                with patch("zotero_pdf_toolkit.zotero_source.httpx.get", return_value=identity) as lookup, patch(
                    "zotero_pdf_toolkit.zotero_source.zotero.Zotero", return_value=client,
                ) as connect, patch(
                               "zotero_pdf_toolkit.pipeline.Batch.model", new_callable=PropertyMock,
                               return_value=(model, "test-model", 4000),
                           ):
                    preview = io.StringIO()
                    with redirect_stdout(preview):
                        self.assertEqual(self.cli(*args, "--dry-run"), 0)
                    self.assertIn("Create an HTML note on Zotero item PAPR0123.", preview.getvalue())
                    self.assertFalse(out.exists())
                    client.create_items.assert_not_called()
                    model.chat.assert_not_called()
                    lookup.assert_called_once_with(
                        "https://api.zotero.org/keys/current",
                        headers={"Zotero-API-Key": "synthetic-zotero-key", "Zotero-API-Version": "3"},
                        timeout=10,
                    )
                    connect.assert_called_once_with("123", "user", "synthetic-zotero-key")
                    self.assertEqual(self.cli(*args), 0)
                    note, = client.create_items.call_args.args[0]
                    self.assertEqual(note["parentItem"], "PAPR0123")
                    html = note["note"]
                    self.assertIn("<h1>AI Summary: Článek &lt;A &amp; B&gt;</h1>", html)
                    self.assertIn("<h2>Výsledky</h2>", html)
                    self.assertIn("<li><strong>Text</strong></li>", html)
                    self.assertNotIn("<script>", html)
                    self.assertEqual(len(list(out.glob("*.summary.md"))), int(target == "both"))
                    client.children.return_value = [{"data": {
                        "itemType": "note", "parentItem": "PAPR0123",
                        "note": "<h1>AI Summary: Original</h1><p>Existing summary.</p>",
                    }}]
                    model.chat.reset_mock()
                    self.assertEqual(self.cli(*args), 0)
                    client.create_items.assert_called_once()
                    model.chat.assert_not_called()

    def test_http_summary_for_all_providers(self):
        seen = []
        requests_seen = []
        self.enterContext(patch("zotero_pdf_toolkit.settings.MODEL_CREDENTIALS_DIR", self.root / "tokens"))
        self.enterContext(patch.dict(os.environ, {
            f"{provider}_{name}": ""
            for provider in ("OLLAMA", "LMSTUDIO", "UNSLOTH") for name in ("API_KEY", "URL")
        }))

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def answer(self, data):
                body = json.dumps(data).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                requests_seen.append(self.headers.get("Authorization"))
                if self.path == "/api/tags":
                    self.answer({"models": [{"name": "demo"}, {"name": "test-cloud"}]})
                elif self.path == "/api/ps":
                    self.answer({"models": [{"name": "demo", "context_length": 8192}]})
                elif self.path == "/api/v0/models":
                    self.answer({"data": [{"id": "demo", "loaded_context_length": 4096}]})
                else:
                    self.answer({"data": [{"id": "demo"}]})

            def do_POST(self):
                requests_seen.append(self.headers.get("Authorization"))
                payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                seen.append((self.path, payload))
                message = {"content": "## Ověřené shrnutí"}
                if self.path == "/api/chat":
                    self.answer({"message": message, "done_reason": "stop"})
                else:
                    self.answer({"choices": [{"message": message, "finish_reason": "stop"}]})

        source = self.root / "report.md"
        source.write_text("Důležitý text pro shrnutí.", encoding="utf-8")
        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            thread = threading.Thread(target=server.serve_forever)
            thread.start()
            try:
                url = f"http://127.0.0.1:{server.server_port}"
                for provider in ("ollama", "lmstudio", "unsloth"):
                    with self.subTest(provider=provider):
                        token = f"test-{provider}-key"
                        save_model_credential(provider, f"{url}/v1", token)
                        self.assertEqual(server_url(provider), f"{url}/v1")
                        self.assertNotEqual(model_api_key(provider, f"{url}/other"), token)
                        with patch.dict(os.environ, {f"{provider.upper()}_API_KEY": "test-env-key"}):
                            self.assertEqual(model_api_key(provider, url), "test-env-key")
                        listing = io.StringIO()
                        with redirect_stdout(listing):
                            self.assertEqual(self.cli("--list-models", "--provider", provider), 0)
                        self.assertEqual(listing.getvalue().strip(), "demo")
                        output = self.root / provider
                        code = self.cli(
                            "--files", source, "--action", "summary", "--provider", provider,
                            "--model", "demo", "--language", "cs", "-o", output,
                        )
                        self.assertEqual(code, 0)
                        md = (output / "report.md.summary.md").read_text(encoding="utf-8")
                        self.assertIn("Ověřené shrnutí", md)
            finally:
                server.shutdown()
                thread.join()

        self.assertEqual([path for path, _ in seen], [
            "/api/chat", "/v1/chat/completions", "/v1/chat/completions",
        ])
        self.assertEqual(requests_seen, (
            ["Bearer test-ollama-key"] * 4 + ["Bearer test-lmstudio-key"] * 4
            + ["Bearer test-unsloth-key"] * 3
        ))
        self.assertIs(seen[0][1]["think"], False)
        self.assertEqual(seen[1][1]["reasoning_effort"], "none")
        self.assertIs(seen[2][1]["enable_tools"], False)

    def test_reduction_cannot_loop_when_model_does_not_condense(self):
        from zotero_pdf_toolkit.summarize import summarize

        server = Mock()
        server.chat.return_value = "x" * 1000
        with redirect_stderr(io.StringIO()), self.assertRaises(ModelServerError):
            summarize(server, "text " * 700, "paper", "demo", chunk_chars=1000)

    def test_unsloth_chunk_budget_uses_loaded_context_and_ignores_model_maximum(self):
        with ModelServer("unsloth", "http://127.0.0.1:8888") as server, patch.object(
            server, "request", return_value={"data": [
                {"id": "loaded", "loaded": True, "context_length": 170791, "max_context_length": 1000000},
                {"id": "cold", "loaded": False, "max_context_length": 131072},
            ]},
        ) as request, redirect_stderr(io.StringIO()):
            self.assertEqual(server.models(), ["cold", "loaded"])
            self.assertEqual(server.context_chars("loaded"), 422817)
            self.assertEqual(server.context_chars("cold"), 6080)
            request.assert_called_once_with("GET", "/v1/models")

    def test_unsloth_refreshes_the_summary_budget_after_ocr(self):
        source = self.root / "paper.md"
        source.write_text("Document content. " * 900, encoding="utf-8")
        models = [
            {"id": "vision", "loaded": True, "context_length": 8192},
            {"id": "summary", "loaded": False, "max_context_length": 1000000},
        ]
        requests = []

        def respond(method, path, payload=None):
            requests.append((method, path, payload))
            if method == "GET":
                return {"data": [entry.copy() for entry in models]}
            self.assertEqual(payload["model"], "summary")
            if len(requests) == 2:
                self.assertNotIn("Document content", str(payload))
                models[1].update(loaded=True, context_length=32768)
                return {"choices": [{"message": {"content": ""}, "finish_reason": "length"}]}
            self.assertIn("Document content", str(payload))
            return {"choices": [{"message": {"content": "Summary"}, "finish_reason": "stop"}]}

        with patch.object(ModelServer, "request", side_effect=respond):
            self.assertEqual(self.cli("--files", source, "--action", "summary", "--provider", "unsloth",
                                      "--server-url", "http://localhost:8888", "--model", "summary"), 0)
        self.assertEqual([method for method, _, _ in requests], ["GET", "POST", "GET", "POST"])
        self.assertEqual(requests[1][2]["max_tokens"], 4)
        self.assertEqual(requests[3][2]["max_tokens"], 1024)

    def test_long_summary_retries_truncated_reduction_without_repeating_map(self):
        from zotero_pdf_toolkit.summarize import summarize

        model = Mock()
        map_prompts = []
        recovery_fragments = []
        final_prompts = []

        def chat(_system, prompt, _model, _max_tokens):
            if prompt.startswith("This is part"):
                map_prompts.append(prompt)
                return "Dílčí zjištění. " * 67
            if prompt.startswith("Condense"):
                fragment = prompt.split("\n\n", 1)[1].rsplit("\n\n", 1)[0]
                recovery_fragments.append(fragment)
                if len(fragment) > 4000:
                    raise IncompleteModelResponse("Truncated")
                return "Zkrácené poznámky."
            final_prompts.append(prompt)
            if "Return only the essential findings" not in prompt:
                raise IncompleteModelResponse("Truncated")
            return "Hotové shrnutí."

        model.chat.side_effect = chat
        with redirect_stderr(io.StringIO()):
            result = summarize(model, "Source " * 13000, "paper", "demo", chunk_chars=6080, max_tokens=1024)
        self.assertEqual(result, "Hotové shrnutí.")
        self.assertEqual(len(map_prompts), 17)
        self.assertTrue(any(len(fragment) > 4000 for fragment in recovery_fragments))
        self.assertTrue(any(len(fragment) <= 4000 for fragment in recovery_fragments))
        self.assertEqual(len(final_prompts), 2)

    def test_gui_compact_layout_and_format_preview(self):
        try:
            import tkinter as tk
        except ImportError:
            self.skipTest("Tk is not installed")
        try:
            root = tk.Tk()
        except tk.TclError:
            self.skipTest("No graphical session")
        from zotero_pdf_toolkit.gui import ToolkitWindow

        self.addCleanup(root.destroy)
        root.attributes("-alpha", 0.0)
        self.enterContext(patch("zotero_pdf_toolkit.settings.GUI_SETTINGS_PATH", self.root / "gui.json"))
        self.enterContext(patch("zotero_pdf_toolkit.settings.MODEL_CREDENTIALS_DIR", self.root / "tokens"))
        self.enterContext(patch("zotero_pdf_toolkit.settings.ZOTERO_CREDENTIAL_PATH", self.root / "zotero.json"))
        window = ToolkitWindow(root)
        self.addCleanup(lambda: root.after_cancel(window.poll_timer))
        self.addCleanup(lambda: root.after_cancel(window.measure_timer))
        root.geometry("%dx%d" % root.minsize())
        root.update()
        self.assertTrue(window.source_hint.winfo_ismapped())
        self.assertEqual(window.source_text.get(), "")
        self.assertEqual(window.output.get(), "")
        window.source.set("Zotero collection")
        window.source_changed()
        window.source_text.set("Sample")
        window.action.set("Full text and summary")
        window.summary_target.set("Markdown file and Zotero note")
        window.summary_changed()
        window.ocr_mode.set("All pages")
        window.stop_button.configure(state="normal", text="Stop processing")
        root.update()
        self.assertFalse(window.source_hint.winfo_ismapped())
        for control in (window.run_button, window.stop_button, window.preview_button,
                        window.config_button, window.validation_switch):
            self.assertTrue(control.winfo_ismapped())
            self.assertGreaterEqual(control.winfo_width() + 1, control.winfo_reqwidth())
        self.assertGreater(window.log_box.winfo_height(), window.ui.fixed.metrics("linespace"))
        window.ocr_mode_box.event_generate("<MouseWheel>", delta=120)
        root.update()
        self.assertEqual(window.ocr_mode.get(), "All pages")
        window.notebook.select(window.formatting_tab)
        root.update()
        self.assertIn("H₂O", window.script_sample.cget("text"))
        window.scripts.set("html")
        self.assertIn("H<sub>2</sub>O", window.script_sample.cget("text"))
        window.append_job_line("  Warning: sample\n")
        window.append_job_line("  Error: sample\n")
        self.assertTrue(window.log_box.tag_ranges("review"))
        self.assertTrue(window.log_box.tag_ranges("error"))
        self.assertFalse(window.empty_log.winfo_manager())

    def test_gui_remembers_preferences_and_stops_running_jobs(self):
        try:
            import tkinter as tk
        except ImportError:
            self.skipTest("Tk is not installed")
        try:
            root = tk.Tk()
        except tk.TclError:
            self.skipTest("No graphical session")
        from zotero_pdf_toolkit.gui import ToolkitWindow

        self.addCleanup(lambda: root.destroy() if root.winfo_exists() else None)
        settings_file = self.root / "gui.json"
        self.enterContext(patch("zotero_pdf_toolkit.settings.GUI_SETTINGS_PATH", settings_file))
        self.enterContext(patch("zotero_pdf_toolkit.settings.MODEL_CREDENTIALS_DIR", self.root / "tokens"))
        self.enterContext(patch("zotero_pdf_toolkit.settings.ZOTERO_CREDENTIAL_PATH", self.root / "zotero.json"))
        self.enterContext(patch("zotero_pdf_toolkit.gui.cpu_usage", return_value=31.5))

        def wait_until(condition):
            deadline = time.monotonic() + 8
            while not condition():
                self.assertLess(time.monotonic(), deadline, "GUI did not respond in time")
                root.update()
                time.sleep(0.02)

        window = ToolkitWindow(root)
        self.assertFalse(window.validate_ocr.get())
        self.assertEqual(window.cover_mode.get(), "Skip clear publisher sheets")
        self.assertFalse(window.verify_covers.get())
        self.assertFalse(window.exclude_references.get())
        self.assertTrue(window.metadata_switch.instate(["disabled"]))
        window.source.set("Zotero item")
        window.source_changed()
        window.source_text.set("PAPR0123")
        window.action.set("Summary")
        window.summary_target.set("HTML note in Zotero")
        window.output.set(str(self.root / "dřívější-export"))
        window.force.set(True)
        window.summary_changed()
        self.assertTrue(all(control.instate(["disabled"]) for control in window.output_controls))
        self.assertTrue(window.metadata_switch.instate(["!disabled"]))
        self.assertTrue(window.references_switch.instate(["!disabled"]))
        self.assertTrue(window.page_switch.instate(["disabled"]))
        window.cover_mode.set("Report and keep all pages")
        window.verify_covers.set(True)
        window.check_metadata.set(False)
        window.exclude_references.set(True)
        self.assertTrue(window.force_button.instate(["disabled"]))
        with patch.object(window, "start") as start:
            window.run()
            args, kind = start.call_args.args
        self.assertEqual(kind, "run")
        self.assertEqual(args[args.index("--summary-target") + 1], "zotero")
        self.assertEqual(args[args.index("--cover-pages") + 1], "report")
        self.assertIn("--verify-covers", args)
        self.assertIn("--no-metadata-check", args)
        self.assertIn("--exclude-references", args)
        self.assertNotIn("--ocr-review", args)
        self.assertNotIn("--output-dir", args)
        self.assertNotIn("--force", args)
        window.show_configuration()
        note_log = window.log_box.get("1.0", "end")
        self.assertIn("as an AI Summary note", note_log)
        self.assertNotIn("dřívější-export", note_log)
        window.ocr_mode.set("All pages")
        self.assertTrue(window.force_ocr_hint.grid_info())
        window.show_configuration()
        self.assertIn("All pages can lose ±", window.log_box.get("1.0", "end"))
        window.ocr_mode.set("Automatic")
        self.assertFalse(window.force_ocr_hint.grid_info())
        window.action.set("Full text and summary")
        window.summary_changed()
        self.assertTrue(all(control.instate(["!disabled"]) for control in window.output_controls))
        window.action.set("Searchable PDF (add text layer only)")
        window.ocr_mode.set("Off")
        window.pdf_target.set("Update original and keep a backup")
        window.summary_changed()
        self.assertFalse(window.writes_notes())
        self.assertTrue(all(control.instate(["disabled"]) for control in window.output_controls))
        self.assertEqual(window.notebook.tab(window.model_tab, "state"), "disabled")
        self.assertEqual(window.notebook.tab(window.formatting_tab, "state"), "disabled")
        self.assertEqual(window.notebook.tab(window.cleanup_tab, "state"), "disabled")
        self.assertTrue(window.ocr_mode_box.instate(["disabled"]))
        self.assertTrue(window.review_switch.instate(["!disabled"]))
        self.assertTrue(window.validation_switch.instate(["!disabled"]))
        with patch.object(window, "start") as start:
            window.run(dry_run=True)
            args, kind = start.call_args.args
            self.assertNotIn("--validate-ocr", args)
            self.assertIn("--in-place", args)
            self.assertEqual(args[args.index("--ocr") + 1], "auto")
            for flag in ("--force", "--output-dir", "--summary-target", "--model", "--scripts", "--equations",
                         "--cover-pages", "--verify-covers", "--exclude-references", "--no-metadata-check"):
                self.assertNotIn(flag, args)
            with patch("zotero_pdf_toolkit.gui.messagebox.askyesno", return_value=False):
                window.run()
            self.assertEqual(start.call_count, 1)
            window.validation_switch.invoke()
            window.preview_button.invoke()
            self.assertIn("--validate-ocr", start.call_args.args[0])
            self.assertIn("--dry-run", start.call_args.args[0])
            window.pdf_target.set("Save a searchable copy")
            window.summary_changed()
            window.run()
            self.assertNotIn("--validate-ocr", start.call_args.args[0])
            self.assertNotIn("--in-place", start.call_args.args[0])
            self.assertIn("--output-dir", start.call_args.args[0])
        window.ocr_mode.set("Automatic")
        window.action.set("Summary")
        window.source.set("Local files")
        window.source_changed()
        window.force.set(False)
        document = self.root / "článek.md"
        document.write_text("# Source\n", encoding="utf-8")
        window.files = (str(document), str(self.root / "example.pdf"))
        window.source_text.set(document.name)
        window.output.set(str(self.root / "výsledky"))
        window.action.set("Summary")
        window.provider.set("unsloth")
        window.url.set("http://127.0.0.1:8889")
        window.model.set("test-model")
        window.ocr_lang.set("ces+eng")
        window.ocr_provider.set("ollama")
        window.ocr_provider_changed()
        window.ocr_url.set("http://127.0.0.1:11435")
        window.ocr_model.set("vision-test")
        window.ocr_review.set(True)
        window.ocr_token.set("ocr-secret")
        with patch.object(window, "start") as start:
            window.run()
            args, kind = start.call_args.args
            self.assertIn("--ocr-review", args)
            self.assertEqual(args.count("--ocr-provider"), 1)
            self.assertEqual(args[args.index("--ocr-provider") + 1], "ollama")
            self.assertEqual(args[args.index("--ocr-server-url") + 1], window.ocr_url.get())
            self.assertEqual(args[args.index("--ocr-model") + 1], "vision-test")
            self.assertEqual(args[args.index("--model") + 1], "test-model")
            self.assertNotIn("ocr-secret", args)
            window.test_ocr_model()
            args, kind = start.call_args.args
            self.assertEqual(kind, "ocr-test")
            self.assertIn("--test-ocr-model", args)
            self.assertNotIn("--files", args)
            window.ocr_mode.set("Off")
            self.assertTrue(window.review_switch.instate(["disabled"]))
            self.assertTrue(window.validation_switch.instate(["disabled"]))
            window.run(dry_run=True)
            self.assertNotIn("--validate-ocr", start.call_args.args[0])
            self.assertNotIn("--ocr-review", start.call_args.args[0])
            self.assertNotIn("--verify-covers", start.call_args.args[0])
            window.ocr_mode.set("Automatic")
        window.token.set("gui-secret")
        window.zotero_api_key.set("zotero-secret")
        with patch("zotero_pdf_toolkit.gui.model_api_key", return_value="stored-secret"):
            window.config_button.invoke()
        log = window.log_box.get("1.0", "end")
        self.assertIn("Summary provider: unsloth", log)
        self.assertIn("OCR review after Tesseract: ollama, vision-test", log)
        self.assertIn("validate OCR on one synthetic scan", log)
        self.assertIn("Model API token: configured", log)
        self.assertNotIn("secret", log)

        window.files = (str(document),)
        window.ocr_mode_changed()
        self.assertTrue(window.review_switch.instate(["disabled"]))
        self.assertTrue(window.validation_switch.instate(["disabled"]))
        self.assertTrue(window.cover_box.instate(["disabled"]))
        self.assertTrue(window.cover_switch.instate(["disabled"]))
        self.assertFalse(window.reviews_ocr())
        popen = subprocess.Popen
        with patch("zotero_pdf_toolkit.gui.subprocess.Popen", side_effect=lambda command, **options: popen(
            [sys.executable, "-u", "-c", "import time; print('preview-output'); time.sleep(20)"], **options,
        )):
            window.preview_button.invoke()
        child = window.process
        self.assertIsNotNone(child)

        def reap_child():
            if child.poll() is None:
                child.terminate()
                child.wait(timeout=5)

        self.addCleanup(reap_child)
        wait_until(lambda: "preview-output" in window.log_box.get("1.0", "end"))
        wait_until(lambda: window.cpu_text.get() == "Local CPU: 32 %")
        self.assertFalse(window.stop_button.instate(["disabled"]))
        window.stop_button.invoke()
        wait_until(lambda: not window.busy)
        self.assertIsNotNone(child.poll())
        self.assertEqual(window.status.get(), "Dry run stopped")
        self.assertTrue(window.stop_button.instate(["disabled"]))
        self.assertFalse(settings_file.exists())
        window.preview_button.invoke()
        wait_until(lambda: not window.busy)
        self.assertEqual(window.status.get(), "Dry run complete")
        self.assertEqual(float(window.progress_bar["value"]), 1.0)
        self.assertEqual(window.progress_text.get(), "Batch progress: 1 / 1 items")
        self.assertFalse((self.root / "výsledky").exists())

        missing = self.root / "chybějící.md"
        window.files = (str(document), str(missing))
        window.preview_button.invoke()
        wait_until(lambda: not window.busy)
        self.assertEqual(window.status.get(), "Dry run found errors")
        window.errors_only.set(True)
        window.apply_log_filter()
        window.log_item = "paper.pdf"
        window.append_job_line("  Review required: Possible attachment mismatch.\n")
        visible = window.log_box.tk.call(str(window.log_box), "get", "-displaychars", "1.0", "end")
        self.assertNotIn("Possible attachment mismatch", visible)
        self.assertIn("chybějící.md\n  Error:", visible)
        self.assertNotIn("Create Markdown summary", visible)
        self.assertNotIn("Dry run.", visible)
        window.review_only.set(True)
        window.apply_log_filter("review")
        visible = window.log_box.tk.call(str(window.log_box), "get", "-displaychars", "1.0", "end")
        self.assertIn("paper.pdf\n  Review required:", visible)
        self.assertNotIn("Create Markdown summary", visible)
        window.review_only.set(False)
        window.errors_only.set(False)
        window.apply_log_filter()
        visible = window.log_box.tk.call(str(window.log_box), "get", "-displaychars", "1.0", "end")
        self.assertIn("Create Markdown summary", visible)
        self.assertIn("Error:", visible)
        window.files = (str(document),)
        window.close()
        self.assertNotIn("secret", settings_file.read_text(encoding="utf-8"))
        root = tk.Tk()
        restored = ToolkitWindow(root)
        self.assertEqual(restored.files, (str(document),))
        self.assertEqual(restored.source_text.get(), document.name)
        self.assertEqual(restored.output.get(), str(self.root / "výsledky"))
        self.assertEqual(restored.action.get(), "Summary")
        self.assertEqual(restored.provider.get(), "unsloth")
        self.assertEqual(restored.url.get(), "http://127.0.0.1:8889")
        self.assertEqual(restored.model.get(), "test-model")
        self.assertEqual(restored.ocr_lang.get(), "ces+eng")
        self.assertTrue(restored.ocr_review.get())
        self.assertFalse(restored.validate_ocr.get())
        self.assertTrue(restored.exclude_references.get())
        self.assertFalse(restored.check_metadata.get())
        self.assertTrue(restored.verify_covers.get())
        self.assertEqual(restored.cover_mode.get(), "Report and keep all pages")
        self.assertFalse(restored.reviews_ocr())
        self.assertEqual(restored.ocr_provider.get(), "ollama")
        self.assertEqual(restored.ocr_url.get(), "http://127.0.0.1:11435")
        self.assertEqual(restored.ocr_model.get(), "vision-test")
        self.assertEqual(restored.ocr_token.get(), "")
        self.assertEqual(restored.token.get(), "")

        unfinished = self.root / "druhý.md"
        unfinished.write_text("# Druhý zdroj\n", encoding="utf-8")
        restored.files = (str(document), str(unfinished))
        restored.action.set("Full text (Markdown)")
        script = """
import subprocess
import sys
from zotero_pdf_toolkit.__main__ import main
from zotero_pdf_toolkit.pipeline import Batch

extract = Batch.extract
def slow_second(self, path):
    if path == type(path)(sys.argv[sys.argv.index("--files") + 2]):
        with subprocess.Popen([sys.executable, "-c", "import time; time.sleep(20)"]) as child:
            print("second-document-started", flush=True)
            child.wait()
    return extract(self, path)

Batch.extract = slow_second
raise SystemExit(main(sys.argv[1:]))
"""
        with patch("zotero_pdf_toolkit.gui.subprocess.Popen", side_effect=lambda command, **options: popen(
            [sys.executable, "-u", "-c", script, *command[4:]], **options,
        )):
            restored.run_button.invoke()
        child = restored.process
        self.assertIsNotNone(child)
        wait_until(lambda: "second-document-started" in restored.log_box.get("1.0", "end"))
        output = self.root / "výsledky"
        completed = output / "článek.extracted.md"
        self.assertEqual(completed.read_text(encoding="utf-8"), "# Source\n")
        self.assertEqual(restored.stop_button.cget("text"), "Stop processing")
        restored.stop_button.invoke()
        wait_until(lambda: not restored.busy)
        self.assertEqual(restored.status.get(), "Processing stopped")
        self.assertEqual(completed.read_text(encoding="utf-8"), "# Source\n")
        self.assertFalse((output / "druhý.extracted.md").exists())

        restored.run_button.invoke()
        wait_until(lambda: not restored.busy)
        self.assertEqual(restored.status.get(), "Complete")
        self.assertIn("Skipped. Outputs already exist.", restored.log_box.get("1.0", "end"))
        self.assertEqual((output / "druhý.extracted.md").read_text(encoding="utf-8"), "# Druhý zdroj\n")

if __name__ == "__main__":
    unittest.main()
