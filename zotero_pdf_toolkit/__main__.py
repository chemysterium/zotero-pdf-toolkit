"""Launch the desktop window or run the same workflow from a terminal."""

import argparse
import sys
from pathlib import Path

from .settings import DEFAULT_URLS, model_api_key, server_url, setting


def parser() -> argparse.ArgumentParser:
    tool = argparse.ArgumentParser(prog="python -m zotero_pdf_toolkit")
    source = tool.add_mutually_exclusive_group(required=True)
    source.add_argument("--files", type=Path, nargs="+", help="Input PDF, DOCX or Markdown files.")
    source.add_argument("--directory", type=Path, help="Folder containing input files.")
    source.add_argument("--zotero-item", metavar="KEY_OR_NAME")
    source.add_argument("--zotero-collection", metavar="KEY_OR_NAME")
    source.add_argument("--zotero-all", action="store_true")
    source.add_argument("--list-models", action="store_true")
    source.add_argument("--test-ocr-model", action="store_true", help="Check the OCR model with a sample image.")
    source.add_argument("--list-collections", action="store_true")

    output = tool.add_argument_group("Batch and output")
    output.add_argument("--recursive", action="store_true", help="Include subfolders or subcollections.")
    output.add_argument("--action", choices=("markdown", "summary", "both", "searchable"), default="markdown",
                        help="Use searchable to add invisible text to PDF pages without text.")
    output.add_argument("--in-place", action="store_true",
                        help="With searchable, update each original PDF and keep a .pdf.bak backup.")
    output.add_argument(
        "--summary-target", choices=("markdown", "zotero", "both"), default="markdown",
        help="Summary destination. Notes require a Zotero source and a Web API key with write access.",
    )
    output.add_argument("--output-dir", "-o", type=Path)
    output.add_argument("--force", action="store_true", help="Overwrite existing Markdown output files.")
    output.add_argument("--dry-run", action="store_true", help="Preview the batch without changing your documents.")
    output.add_argument("--validate-ocr", action="store_true",
                        help="During a dry run, test OCR and any enabled review model on one synthetic scan.")
    output.add_argument("--gui-progress", action="store_true", help=argparse.SUPPRESS)
    output.add_argument("--no-front-matter", action="store_true")
    output.add_argument("--page-separators", action="store_true")
    output.add_argument("--keep-figure-text", action="store_true")
    output.add_argument("--guess-glyphs", action="store_true")
    output.add_argument("--scripts", choices=("unicode", "html"), default="unicode")
    output.add_argument("--equations", choices=("warn", "text"), default="text")

    cleanup = tool.add_argument_group("Article cleanup")
    cleanup.add_argument("--cover-pages", choices=("auto", "report", "off"), default="auto",
                         help="Skip clear publisher sheets, report and keep them, or leave detection off.")
    cleanup.add_argument("--verify-covers", action="store_true",
                         help="Send uncertain opening pages to the OCR model during processing only.")
    cleanup.add_argument("--no-metadata-check", action="store_true",
                         help="Skip the local comparison with Zotero title, authors and DOI.")
    cleanup.add_argument("--exclude-references", action="store_true",
                         help="Omit recognized bibliographies from AI input only.")

    zotero = tool.add_argument_group("Zotero")
    zotero.add_argument("--zotero-web", action="store_true", help="Use the Zotero Web API for metadata.")
    zotero.add_argument("--storage-dir", type=Path, help="Zotero storage folder.")
    zotero.add_argument("--linked-dir", type=Path, help="Base folder for linked attachments.")

    ocr = tool.add_argument_group("OCR")
    ocr.add_argument("--ocr", choices=("auto", "force", "off"), default="auto")
    ocr.add_argument("--ocr-lang", default=setting("ocr", "ocr_lang", "eng"), help="For example, eng+ces.")
    ocr.add_argument("--ocr-review", action="store_true", help="Check Tesseract words with a vision model.")
    ocr.add_argument("--ocr-provider", choices=DEFAULT_URLS, default=setting("ocr", "ocr_provider", "unsloth"))
    ocr.add_argument("--ocr-server-url", help="URL of the OCR review server.")
    ocr.add_argument("--ocr-model", help="Vision model for OCR review, independent of the summary model.")

    model = tool.add_argument_group("Summary model")
    model.add_argument("--provider", choices=DEFAULT_URLS, default=setting("models", "model_provider", "ollama"))
    model.add_argument("--server-url")
    model.add_argument("--model")
    model.add_argument("--language", default="auto", help="Summary language, e.g. en or auto.")
    model.add_argument("--style", choices=("general", "paper"), default="paper")
    model.add_argument("--timeout", type=int, default=900)
    model.add_argument("--chunk-chars", type=int)
    model.add_argument("--max-tokens", type=int, default=1024)
    return tool


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if not argv or argv == ["--gui"]:
        from .gui import launch
        return launch()

    for stream in (sys.stderr, sys.stdout):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    tool = parser()
    args = tool.parse_args(argv)
    if args.in_place and (args.action != "searchable" or args.output_dir is not None):
        tool.error("--in-place requires --action searchable and no output directory.")
    if args.action == "searchable" and (args.ocr != "auto" or args.force):
        tool.error("Searchable PDFs require automatic OCR and do not support --force.")
    if args.provider not in DEFAULT_URLS or args.ocr_provider not in DEFAULT_URLS:
        tool.error("Invalid model_provider or ocr_provider setting.")
    if args.timeout < 1 or args.max_tokens < 1 or (args.chunk_chars is not None and args.chunk_chars < 1000):
        tool.error("Timeout and max-tokens must be positive. Use at least 1000 for chunk-chars.")
    if args.dry_run and (args.list_models or args.list_collections or args.test_ocr_model):
        tool.error("Use --dry-run with a document source.")
    if args.validate_ocr and (not args.dry_run or args.ocr == "off"):
        tool.error("--validate-ocr requires --dry-run with OCR enabled.")
    if args.verify_covers and (args.cover_pages == "off" or args.action == "searchable" or args.ocr == "off"):
        tool.error("--verify-covers requires cover detection, OCR and a Markdown or summary output.")
    if args.exclude_references and args.action not in ("summary", "both"):
        tool.error("--exclude-references requires a summary output.")
    if args.summary_target != "markdown" and not (
        args.action in ("summary", "both")
        and (args.zotero_item or args.zotero_collection or args.zotero_all)
    ):
        tool.error("Zotero notes require a summary of a Zotero item, collection or library.")
    try:
        if args.test_ocr_model:
            from .ocr import Review

            model = Review.from_args(args).test_image()
            print(f"OCR test passed. {model} read the sample image.")
            return 0
        if args.list_models:
            from .models import ModelServer

            url = args.server_url or server_url(args.provider)
            with ModelServer(
                args.provider,
                url,
                api_key=model_api_key(args.provider, url),
                timeout=args.timeout,
            ) as server:
                for model in server.models():
                    print(model)
            return 0
        if args.list_collections:
            from .zotero_source import PAGE_SIZE, build_client

            client, _, _ = build_client(args.zotero_web)
            collections = client.everything(client.collections(limit=PAGE_SIZE))
            for collection in sorted(collections, key=lambda value: value["data"]["name"].casefold()):
                name = " ".join(collection["data"]["name"].split())
                print(f"{collection['key']}\t{name}")
            return 0
        from .ocr import LANGUAGES
        from .pipeline import run
        from .progress import emit_progress

        if args.ocr != "off" and not LANGUAGES.fullmatch(args.ocr_lang):
            tool.error("Enter a Tesseract language code, e.g. eng or eng+ces.")
        return run(args, progress=emit_progress if args.gui_progress else None)
    except KeyboardInterrupt:
        print("Interrupted.", file=sys.stderr)
        return 130
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
