"""Scientific article cleanup, diagnostics and the dry-run contract."""

import io
import shutil
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import Mock, PropertyMock, patch

import pymupdf

from zotero_pdf_toolkit import article
from zotero_pdf_toolkit.__main__ import main
from zotero_pdf_toolkit.miner.extract import _interleaved_columns
from zotero_pdf_toolkit.models import ModelServer, ModelServerError
from zotero_pdf_toolkit.ocr import ocr_environment
from zotero_pdf_toolkit.pipeline import Batch


TITLE = "Structural properties of silicate glasses"
DOI = "10.1234/Glass.2024"
PAPER = {"key": "TEST0001", "itemType": "journalArticle", "title": TITLE,
         "DOI": "https://doi.org/" + DOI, "creators": [{"lastName": "Novák"}]}
COVER = f"Downloaded by University Library\n{TITLE}\nTo cite this article, use {DOI}\nTerms and conditions"
OPENING = (f"{TITLE}\nA. Novak and B. Young\nhttps://doi.org/{DOI.lower()}.\nAbstract\n"
           "A new sample was tested at three temperatures to estimate density.")
END = ("2. Results\nThe mean density reached 2.54 grams per cubic centimetre.\nReferences\n"
       "[1] Smith A. Silicates and their properties. 2022. doi:10.1234/external\n"
       "[2] Wiley B. Sample methods for density. 2021.\nAppendix A\nAdditional measurements were recorded.")


def make_paper(path, *pages):
    with pymupdf.open() as pdf:
        for text in pages:
            page = pdf.new_page(width=560, height=700)
            for i, line in enumerate(text.splitlines()):
                heading = line in (TITLE, "Abstract", "References", "Appendix A", "2. Results")
                page.insert_text((42, 60 + 31 * i), line, fontname="hebo" if heading else "tiro",
                                 fontsize=16 if heading else 12)
        pdf.save(path)


class ArticleTests(unittest.TestCase):
    def test_only_a_confirmed_prefix_is_skipped(self):
        for mode, expected in (("auto", [1, 2]), ("off", []), ("report", [])):
            with self.subTest(mode=mode):
                info = article.analyze([COVER, "Access provided by Library\nJournal homepage", OPENING, END], mode)
                self.assertEqual(info.excluded, expected)
                if mode != "off":
                    self.assertEqual(info.article_start, 3)
        for pages in ([COVER], [COVER, ""], ["", COVER, OPENING], [OPENING, COVER, OPENING],
                      [COVER, "Unknown title page", OPENING], [COVER] * 4 + [OPENING],
                      ["Downloaded by University Library", OPENING], [COVER, END]):
            with self.subTest(pages=pages):
                self.assertEqual(article.analyze(pages).excluded, [])

    def test_protect_article_content_and_notices(self):
        for protected in ("Retraction notice", "Correction to the original paper", "Erratum",
                          "Expression of concern", "Supporting information", "Graphical abstract",
                          "Abstract\nWe investigated the structure of new samples.", "Figure 1. Spectrum",
                          "Introduction\nThis manuscript begins here.", "Supplementary material"):
            with self.subTest(protected=protected):
                model = Mock()
                info = article.analyze([COVER + "\n" + protected, OPENING], reread=model)
                self.assertFalse(info.excluded)
                model.assert_not_called()
        letter = "Downloaded by Library\n" + ("Our measurements reveal a strong dependence. " * 18) + "\nTerms of use"
        self.assertFalse(article.analyze([letter, OPENING]).excluded)

    def test_short_letter_with_access_notices_stays_in_the_article(self):
        notice = "Downloaded by University Library\nTerms of use"
        letter = notice + "\nOptical results in glasses\nWe measured a strong dependence on temperature."
        model = Mock(return_value=COVER)
        info = article.analyze([letter, OPENING], reread=model)
        self.assertEqual(info.excluded, [])
        self.assertTrue(info.warnings)
        model.assert_not_called()
        self.assertEqual(article.analyze([notice, OPENING]).excluded, [1])
        self.assertEqual(article.analyze(["Downloaded by University Library", OPENING],
                                         reread=Mock(return_value=letter)).excluded, [])

    def test_quality_flags_alternating_paragraphs_not_sequential_columns(self):
        left = {"class": "text", "bbox": (40, 100, 260, 145)}
        right = {"class": "text", "bbox": (300, 100, 520, 145)}
        self.assertFalse(_interleaved_columns([left, left, right, right], 560))
        self.assertTrue(_interleaved_columns([left, right, left, right], 560))

    def test_metadata_uses_article_not_publisher_or_references(self):
        info = article.analyze([COVER.replace(DOI, "10.1234/other"), OPENING], item=PAPER)
        self.assertEqual(info.status, "match")
        self.assertIn("1/1 author names found", " ".join(info.messages))
        self.assertFalse(info.warnings)
        conflict = article.analyze([OPENING + "\n" + END], item=PAPER | {"DOI": "10.1234/external"})
        self.assertEqual(conflict.status, "possible_mismatch")
        self.assertIn("DOI differs", " ".join(conflict.warnings))
        self.assertEqual(article.analyze([""], item=PAPER).status, "unverified")
        self.assertEqual(article.analyze([OPENING], item={"title": TITLE}).status, "match")
        self.assertEqual(article.analyze([OPENING], item={"title": "Advances in theoretical particle physics"}).status,
                         "possible_mismatch")
        no_abstract = OPENING.replace("Abstract", "") + " The thermal results are shown here." * 12
        self.assertEqual(article.analyze([COVER, no_abstract], item=PAPER).excluded, [1])
        self.assertEqual(article.analyze([COVER, no_abstract]).excluded, [])

    def test_references_require_a_heading_and_evidence_and_keep_appendices(self):
        intro = "The main text has enough words for a paper.\n"
        for section in ("## **References**", "4. Bibliography", "## Literatura", "REFERENCES AND NOTES"):
            text = intro + section + "\n[1] Grey, A. Science 2020\n\n## Appendix B\nExtra data"
            body, removed = article.without_references(text)
            self.assertTrue(removed)
            self.assertNotIn("Grey", body)
            self.assertIn("Extra data", body)
        for text in (intro + "References are discussed in 2012.", intro + "# References\nNo entries.",
                     intro + "References\nWe recorded our first observations in 2020.",
                     "References\n[1] Standalone bibliography 2020", intro + "References\n# Results\nIn 2020"):
            self.assertEqual(article.without_references(text), (text, False))
        marked = intro + "**References**\n- [1] Grey. Science\n<!-- page 9 -->\n## Appendix\nSupplement"
        self.assertIn("<!-- page 9 -->", article.without_references(marked)[0])

    def test_notes_after_bibliography_are_preserved(self):
        for heading in ("Notes", "Endnotes", "Poznámky"):
            text = f"An article with original results here.\nReferences\n[1] Grey, 2023.\n{heading}\nExtra data."
            body, removed = article.without_references(text)
            self.assertTrue(removed)
            self.assertNotIn("Grey", body)
            self.assertIn(heading + "\nExtra data.", body)

    def test_author_conflict_is_reported_in_export_metadata(self):
        from zotero_pdf_toolkit.miner.extract import Result

        item = PAPER | {"creators": [{"lastName": "Smith"}, {"lastName": "Brown"}]}
        info = article.analyze([OPENING], item=item)
        self.assertIn("0/2 author names found", " ".join(info.warnings))
        result = Result(OPENING, 1, 0, 0, {}, [], [], article=info)
        self.assertEqual(result.page_info()["zotero_metadata_check"], "possible_mismatch")

    def test_uncertain_cover_requires_independent_evidence(self):
        weak = "Downloaded by University Library"
        for reading in (weak, "completely unrelated text", COVER + "\nErratum"):
            self.assertFalse(article.analyze([weak, OPENING], reread=lambda _: reading).excluded)
        failed = article.analyze([weak, OPENING], reread=Mock(side_effect=ModelServerError("offline")))
        self.assertIn("offline", " ".join(failed.warnings))
        self.assertFalse(failed.excluded)


class PipelineTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.path = self.folder / "paper.pdf"
        make_paper(self.path, COVER, OPENING, END)

    def cli(self, *args):
        report = io.StringIO()
        with redirect_stderr(report), redirect_stdout(report):
            code = main(["--files", str(self.path), *args])
        self.assertEqual(code, 0, report.getvalue())
        return report.getvalue()

    def test_dry_run_never_sends_pages_or_runs_ocr(self):
        original = self.path.read_bytes()
        with (patch.object(ModelServer, "request") as network,
              patch("zotero_pdf_toolkit.ocr.repair_pdf") as repair,
              patch("zotero_pdf_toolkit.miner.extract.pdf_to_markdown") as convert):
            log = self.cli("--dry-run", "--verify-covers", "--action", "both", "--exclude-references")
        network.assert_not_called()
        repair.assert_not_called()
        convert.assert_not_called()
        self.assertIn("Article starts on PDF page 2", log)
        self.assertIn("References: exclude", log)
        self.assertIn("Quality preview: 3 original pages, 2 planned", log)
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(list(self.folder.iterdir()), [self.path])

    def test_full_export_summary_and_original_numbers(self):
        original = self.path.read_bytes()
        with (patch.object(Batch, "model", new_callable=PropertyMock, return_value=(Mock(), "test", 4000)),
              patch("zotero_pdf_toolkit.pipeline.summarize.summarize", return_value="Summary") as summarize):
            log = self.cli("--action", "both", "--exclude-references", "--page-separators", "--ocr", "off")
        self.assertIn("Extraction quality:", log)
        md = self.path.with_suffix(".pdf.md").read_text(encoding="utf-8")
        for value in ("original_pages: 3", "exported_pages: 2", "excluded_pages: [1]", "article_start_page: 2",
                      "ocr_pages: []", "<!-- page 2 -->", "<!-- page 3 -->", "Smith", "Appendix A"):
            self.assertIn(value, md)
        self.assertNotIn("<!-- page 1 -->", md)
        self.assertNotIn("University Library", md)
        prompt = summarize.call_args.args[1]
        self.assertNotIn("Smith", prompt)
        self.assertNotIn("University Library", prompt)
        self.assertIn("Additional measurements", prompt)
        self.assertEqual(original, self.path.read_bytes())

    def test_report_and_off_modes_preserve_content(self):
        for mode in ("report", "off"):
            log = self.cli("--cover-pages", mode, "--force", "--no-front-matter", "--page-separators")
            self.assertEqual("report only" in log, mode == "report")
            md = self.path.with_suffix(".pdf.md").read_text(encoding="utf-8")
            self.assertIn("<!-- page 1 -->", md)
            self.assertIn("To cite this article", md)
            self.assertNotIn("original_pages:", md)

    @unittest.skipUnless(shutil.which("tesseract", path=ocr_environment().get("PATH")), "Requires Tesseract")
    def test_scanned_opening_is_evaluated_after_ocr_without_changing_original(self):
        scan = self.folder / "scan.pdf"
        with pymupdf.open(self.path) as source, pymupdf.open() as pdf:
            for n in (0, 1):
                page = pdf.new_page(width=560, height=700)
                page.insert_image(page.rect, pixmap=source[n].get_pixmap(dpi=200))
            pdf.insert_pdf(source, from_page=2, to_page=2)
            pdf.save(scan)
        self.path = scan
        original = scan.read_bytes()
        self.assertIn("Provisional analysis", self.cli("--dry-run"))
        self.cli("--ocr-lang", "eng", "--page-separators")
        md = scan.with_suffix(".pdf.md").read_text(encoding="utf-8")
        self.assertIn("excluded_pages: [1]", md)
        self.assertIn("ocr_pages: [2]", md)
        self.assertIn("<!-- page 2 -->", md)
        self.assertEqual(original, scan.read_bytes())

    def test_reference_filter_is_opt_in_for_local_markdown_and_does_not_change_input(self):
        self.path = self.folder / "source.md"
        self.path.write_text(OPENING + "\n" + END, encoding="utf-8")
        original = self.path.read_bytes()
        with (patch.object(Batch, "model", new_callable=PropertyMock, return_value=(Mock(), "test", 4000)),
              patch("zotero_pdf_toolkit.pipeline.summarize.summarize", return_value="Summary") as summarize):
            self.cli("--action", "summary")
            self.assertIn("Smith", summarize.call_args.args[1])
            self.cli("--action", "summary", "--force", "--exclude-references")
            self.assertNotIn("Smith", summarize.call_args.args[1])
        self.assertEqual(original, self.path.read_bytes())

    def test_optional_vision_check_reads_only_uncertain_sheet_on_real_run(self):
        make_paper(self.path, "Downloaded by University Library", OPENING, END)
        flags = ["--verify-covers", "--ocr-provider", "lmstudio", "--ocr-model", "test",
                 "--ocr-server-url", "http://localhost:1234"]
        with (patch.object(ModelServer, "models", return_value=["test"]) as models,
              patch.object(ModelServer, "transcribe", return_value=COVER) as read):
            self.assertIn("Uncertain publisher pages kept", self.cli(*flags, "--dry-run"))
            models.assert_not_called()
            self.assertIn("confirmed by OCR model", self.cli(*flags))
            read.assert_called_once()
            self.assertTrue(read.call_args.args[0].startswith(b"\x89PNG"))
        self.assertIn("excluded_pages: [1]", self.path.with_suffix(".pdf.md").read_text(encoding="utf-8"))

    def test_zotero_attachment_checks_parent_in_dry_run(self):
        client = Mock()
        attachment = {"key": "ATT00001", "itemType": "attachment", "parentItem": PAPER["key"],
                      "contentType": "application/pdf", "linkMode": "linked_file", "path": str(self.path)}
        client.item.side_effect = lambda key: {"key": key, "data": attachment if key == attachment["key"]
                                               else PAPER | {"DOI": "10.1234/other"}}
        with patch("zotero_pdf_toolkit.pipeline.zotero.build_client", return_value=(client, "user", "0")):
            for disabled in (False, True):
                output = io.StringIO()
                with redirect_stdout(output):
                    status = main(["--zotero-item", "ATT00001", "--dry-run",
                                   *(["--no-metadata-check"] if disabled else [])])
                self.assertEqual(status, 0, output.getvalue())
                self.assertEqual("Possible attachment mismatch" in output.getvalue(), not disabled)
        client.create_items.assert_not_called()
