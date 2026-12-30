"""Shared input selection, document extraction and safe batch export."""

from __future__ import annotations

import os
import re
from contextlib import ExitStack, nullcontext
from dataclasses import dataclass, field, replace
from functools import cached_property
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory

import pymupdf

from . import article, documents, ocr, render, searchable, summarize
from . import zotero_source as zotero
from .miner import extract
from .miner.metadata import front_matter, safe_stem
from .models import ModelServer, ModelServerError, log, select_model
from .settings import model_api_key, model_name, server_url, setting

FORMATS = {".pdf", ".docx", ".md"}
GENERATED_SUFFIXES = (".pdf.md", ".docx.md", ".extracted.md", ".summary.md", ".ocr.pdf")
OUTPUT_LABELS = {"markdown": "full text in Markdown", "summary": "Markdown summary"}


@dataclass(frozen=True)
class Document:
    path: Path
    directory: Path
    stem: str
    item: dict = field(default_factory=dict)
    library_type: str = "user"
    library_id: str = ""
    summary_stem: str = ""

    @property
    def note_parent(self) -> str:
        if zotero.is_pdf(self.item):
            return self.item.get("parentItem", "")
        return self.item.get("key", "")

    def outputs(self, action: str, summary_target: str) -> dict[str, Path]:
        names = {}
        if action in ("markdown", "both"):
            names["markdown"] = self.directory / f"{self.stem}.md"
        if action in ("summary", "both") and summary_target != "zotero":
            stem = self.summary_stem or self.stem
            names["summary"] = self.directory / f"{stem}.summary.md"
        return names


def local_documents(args):
    output = args.output_dir.resolve() if args.output_dir else None
    if args.directory:
        root = args.directory.resolve()
        if not root.is_dir():
            raise ValueError(f"Folder not found ({root}).")
        paths = root.rglob("*") if args.recursive else root.iterdir()
        paths = sorted(
            path for path in paths
            if path.suffix.lower() in FORMATS and path.is_file()
            and (args.action != "searchable" or path.suffix.lower() == ".pdf")
            and not path.name.lower().endswith(GENERATED_SUFFIXES)
            and not (output and output != root and output.is_relative_to(root)
                     and path.is_relative_to(output))
        )
    else:
        paths = list(dict.fromkeys(path.absolute() for path in args.files))
        root = None
        if output:
            try:
                root = Path(os.path.commonpath([path.parent for path in paths]))
            except ValueError:
                # A Windows selection may include files from several drives.
                pass

    for path in paths:
        if not path.is_file() or path.suffix.lower() not in FORMATS:
            yield path.name, ValueError(f"Expected an existing PDF, DOCX or Markdown file ({path}).")
            continue
        if not output:
            directory = path.parent
        elif root is None:
            directory = output / safe_stem(path.anchor, "") / path.relative_to(path.anchor).parent
        else:
            directory = output / path.parent.relative_to(root)
        markdown_stem = path.name if path.suffix.lower() != ".md" else path.stem + ".extracted"
        yield path.name, Document(path, directory, markdown_stem, summary_stem=path.name)


def zotero_documents(args, client, library_type: str, library_id: str):
    default = "searchable" if args.action == "searchable" else setting("output", "output_dir", "markdown")
    output = args.output_dir or Path(default)
    if args.zotero_item:
        items = [zotero.resolve_item(client, args.zotero_item)]
    elif args.zotero_collection:
        collection = zotero.resolve_collection(client, args.zotero_collection)
        items = zotero.collection_items(client, collection["key"], args.recursive)
        if not args.output_dir:
            name = safe_stem(collection["name"], collection["key"])
            output /= name
    else:
        items = [zotero.data(item) for item in client.everything(client.top(limit=zotero.PAGE_SIZE))]

    items = [
        item for item in items
        if item.get("itemType") not in ("note", "annotation")
        and (item.get("itemType") != "attachment" or zotero.is_pdf(item))
    ]
    if args.zotero_item and not items:
        raise zotero.ZoteroError("Select a bibliographic item or PDF attachment.")
    attached = (
        zotero.pdf_attachments(client, items[0]["key"] if args.zotero_item else "")
        if any(not zotero.is_pdf(item) for item in items) else {}
    )
    storage = Path(setting("zotero", "zotero_storage_dir", str(Path.home() / "Zotero" / "storage")))
    linked = setting("zotero", "zotero_linked_attachment_base_dir")
    storage = (args.storage_dir or storage).expanduser()
    linked_base = args.linked_dir or (Path(linked).expanduser() if linked else None)
    for item in items:
        key = item["key"]
        title = item.get("title") or item.get("filename") or key
        candidates = [item] if zotero.is_pdf(item) else attached.get(key, [])
        label = f"{title} ({key})"
        if not candidates:
            yield label, zotero.ZoteroError("The item has no PDF attachment.") if args.zotero_item else None
            continue
        # Prefer the first PDF Zotero returns that is actually available locally.
        errors = []
        for candidate in candidates:
            try:
                pdf = zotero.local_pdf_path(candidate, storage, linked_base)
                yield label, Document(pdf, output, safe_stem(title, key), item, library_type, library_id)
                break
            except zotero.ZoteroError as exc:
                errors.append(str(exc))
        else:
            yield label, zotero.ZoteroError(" ".join(errors))


def write_markdown(path: Path, text: str, force: bool) -> bool:
    """Publish completed UTF-8 output atomically, including concurrent runs."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="\n", dir=path.parent, suffix=".part", delete=False,
        ) as handle:
            temporary = Path(handle.name)
            handle.write(text.rstrip() + "\n")
        if force:
            temporary.replace(path)
        elif os.name == "nt":
            temporary.rename(path)  # On Windows rename fails if the destination exists.
        else:
            os.link(temporary, path)  # Atomic no-replace on Linux.
        return True
    except FileExistsError:
        if force:
            raise
        return False
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


class Batch:
    def __init__(self, args, stack: ExitStack, client=None):
        self.args = args
        self.stack = stack
        self.client = client

    @cached_property
    def model(self) -> tuple[ModelServer, str, int]:
        provider = self.args.provider
        url = self.args.server_url or server_url(provider)
        server = self.stack.enter_context(ModelServer(
            provider,
            url,
            api_key=model_api_key(provider, url),
            timeout=self.args.timeout,
        ))
        model = select_model(server, self.args.model or model_name(provider))
        budget = self.args.chunk_chars or server.summary_budget(model, self.args.max_tokens)
        log(f"Model: {model} ({server.url})")
        log(f"  Maximum input per chunk: {budget} characters.")
        return server, model, budget

    def ocr_plan(self, path: Path) -> tuple[int, list[int]]:
        if self.args.ocr == "off" or path.suffix.lower() != ".pdf":
            return 0, []
        return ocr.inspect_pdf(path, self.args.ocr == "force")

    @cached_property
    def review(self) -> ocr.Review | None:
        if not self.args.ocr_review:
            return None
        try:
            config = ocr.Review.from_args(self.args).resolved()
            log(f"  OCR review: {config.model} ({config.url})")
            return config
        except (OSError, ValueError, ModelServerError) as exc:
            log(f"  OCR review error: {exc} Continuing this batch with Tesseract only.")
            return None

    @cached_property
    def cover_model(self):
        return self.review if self.args.ocr_review else ocr.Review.from_args(self.args).resolved()

    def read_cover(self, page):
        config = self.cover_model
        if config is None:
            raise ModelServerError("The OCR review server is unavailable.")
        scale = min(2, 1800 / max(page.rect.width, page.rect.height))
        png = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), annots=False).tobytes("png")
        log(f"  Checking possible cover on page {page.number + 1} with {config.model}.")
        with config.connect() as server:
            return server.transcribe(png, config.model)

    def metadata_item(self, document, emit):
        if self.args.no_metadata_check or not document.item:
            return None
        if not zotero.is_pdf(document.item):
            return document.item
        if not document.note_parent:
            emit("  Zotero metadata: standalone attachment, no parent to compare.")
            return None
        try:
            return zotero.data(self.client.item(document.note_parent))
        except Exception as exc:
            emit(f"  Review required: cannot check the parent item's metadata. {exc}")
            return None

    def summary_input(self, text, emit):
        if not self.args.exclude_references:
            return text
        filtered, removed = article.without_references(text)
        if removed:
            emit("  References: exclude from AI input only. Full text retained.")
        else:
            emit("  References: no clear bibliography found. Keep the complete text.")
        return filtered

    def preview(self, document, summary, emit):
        """Inspect the existing text layer only. Do not run OCR or a model."""
        path = document.path
        if path.suffix.lower() != ".pdf":
            if summary and self.args.exclude_references:
                self.summary_input(self.extract(path)[0], emit)
            return
        with pymupdf.open(path) as pdf:
            if not pdf.is_pdf or pdf.needs_pass:
                raise extract.ExtractionError(f"Cannot read {path.name}. It may be password-protected.")
            texts, needed = [], []
            for number, page in enumerate(pdf, 1):
                text = ocr.page_text(page)
                texts.append(text)
                if ocr.needs_ocr(page, text):
                    needed.append(number)
        count = len(texts)
        pages = list(range(1, count + 1)) if self.args.ocr == "force" else needed
        if self.args.ocr == "off":
            emit("  OCR is off.")
        elif pages:
            emit(f"  OCR ({self.args.ocr_lang}): pages {', '.join(map(str, pages))} of {count}.")
            if self.args.ocr_review:
                review = ocr.Review.from_args(self.args)
                emit(f"  OCR review after Tesseract: {review.provider}, "
                     f"{review.model or 'single available model'} ({review.url}).")
        else:
            emit("  OCR is unnecessary.")
        analysis = article.analyze(texts, self.args.cover_pages, self.metadata_item(document, emit))
        analysis.report(emit)
        if self.args.verify_covers:
            emit("  Optional visual cover checks run during processing only.")
        if needed:
            if self.args.ocr == "off":
                emit("  Review required: missing or damaged text with OCR disabled on pages "
                     + ", ".join(map(str, needed)) + ".")
            else:
                emit("  Provisional analysis. Scanned or damaged pages will be checked after OCR.")
        kept = [text for n, text in enumerate(texts, 1) if n not in analysis.excluded]
        if summary and self.args.exclude_references:
            self.summary_input("\n\n".join(kept), emit)
        unknown = sum(text.count("\ufffd") for text in kept)
        emit(f"  Quality preview: {count} original pages, {len(kept)} planned for export, "
             f"{len(needed)} with missing or damaged text, {unknown} unrecognized characters.")

    def searchable_pdf(self, document: Document, inputs: set[Path], destinations: set[Path], report) -> bool:
        source = document.path
        if source.suffix.lower() != ".pdf":
            report("  Skipped. This output requires a PDF.")
            return False
        in_place = self.args.in_place
        stem = document.stem if document.item else source.stem
        target = source if in_place else document.directory / f"{stem}.ocr.pdf"
        resolved = target.resolve()
        if resolved in destinations:
            report("  Skipped. This PDF is already in the batch.")
            return False
        if not in_place and (resolved in inputs or target.exists() or target.is_symlink()):
            report(f"  Skipped. Target already exists: {target}")
            return False
        count, pages = searchable.plan(source)
        if not pages:
            report("  Skipped. No pages need a text layer.")
            return False
        backup = source.with_suffix(source.suffix + ".bak")
        if in_place and (source.is_symlink() or backup.exists() or backup.is_symlink()):
            raise ValueError(f"Cannot update a symlink or overwrite an existing backup: {backup}")
        destinations.add(resolved)
        if self.args.dry_run:
            report(f"  Add invisible text ({self.args.ocr_lang}) to pages {', '.join(map(str, pages))} of {count}.")
            report(f"  Update original: {source}\n  Backup: {backup}" if in_place else f"  Create copy: {target}")
            if self.args.ocr_review:
                review = ocr.Review.from_args(self.args)
                report(f"  OCR review: {review.provider}, {review.model or 'single available model'} ({review.url}).")
            return True
        saved = searchable.publish(source, target, pages, self.args.ocr_lang, self.review, in_place=in_place)
        if not saved:
            report("  Skipped. Tesseract found no words.")
        return saved

    def extract(self, path: Path, item=None) -> tuple[str, extract.Result | None]:
        if path.suffix.lower() == ".docx":
            return documents.extract_docx(path), None
        if path.suffix.lower() == ".md":
            return path.read_text(encoding="utf-8-sig"), None
        args = self.args
        count, pages = self.ocr_plan(path)
        scratch_dir = TemporaryDirectory(prefix="zotero-pdf-") if pages else nullcontext()
        with scratch_dir as scratch:
            converted = path
            sources = {}
            if pages:
                with pymupdf.open(path) as original:
                    for number in pages:
                        page = original[number - 1]
                        text = ocr.page_text(page).strip()
                        reliable = args.ocr == "force" and not ocr.needs_ocr(page, text)
                        sources[number] = extract.original_layer(page, text, reliable)
                converted = Path(scratch) / "ocr.pdf"
                ocr.repair_pdf(path, converted, pages, args.ocr_lang, self.review)
                if ocr.page_count(converted) != count:
                    raise extract.ExtractionError("OCR changed the page count.")
            with pymupdf.open(converted) as pdf:
                opening = [ocr.page_text(pdf[n]) for n in range(min(article.LOOKAHEAD, len(pdf)))]
                reread = (lambda n: self.read_cover(pdf[n])) if args.verify_covers else None
                analysis = article.analyze(opening, args.cover_pages, item, reread)
            analysis.report(log)
            result = extract.pdf_to_markdown(
                converted, scripts=args.scripts, equation_mode=args.equations,
                page_separators=args.page_separators, guess_glyphs=args.guess_glyphs,
                keep_figure_text=args.keep_figure_text, article=analysis, ocr_sources=sources,
                scan_language=args.ocr_lang if args.ocr != "off" else None,
            )
        if result.existing_ocr_pages:
            log(f"  Pre-existing invisible text on PDF page(s) {', '.join(map(str, result.existing_ocr_pages))}.")
        for number, count in result.reread_cells.items():
            log(f"  Tesseract corrected {count} numeric table cell(s) on PDF page {number}. "
                "Check these measurements against the scan.")
        if result.textless_pages:
            log(f"  Warning: no text on pages {', '.join(map(str, result.textless_pages))}.")
        for reason in dict.fromkeys(result.fallback_reasons.values()):
            numbers = [str(n) for n, why in result.fallback_reasons.items() if why == reason]
            log(f"  Warning: plain text on PDF page(s) {', '.join(numbers)} ({reason}).")
        if result.symbol_warnings:
            log("  Review required: check scientific symbols, units and scripts on PDF page(s) "
                + ", ".join(map(str, result.symbol_warnings)) + ".")
        if result.tables < result.table_regions:
            log("  Review required: fewer Markdown tables than detected table regions.")
        if result.unresolved_glyphs:
            log(f"  Warning: unrecognized characters ({result.unresolved_glyphs}).")
        if result.omitted_formulas:
            log(f"  Warning: {result.omitted_formulas} omitted equation regions on PDF page(s) "
                f"{', '.join(map(str, result.omitted_formula_pages))}.")
        if result.column_warnings:
            log("  Review required: check the reading order of alternating columns on PDF page(s) "
                + ", ".join(map(str, result.column_warnings)) + ".")
        if result.recovered_formulas:
            log(f"  Approximate equation transcriptions ({result.recovered_formulas}).")
        log(f"  Extraction quality: original pages {result.pages}, excluded {len(analysis.excluded)}, "
            f"exported {result.pages - len(analysis.excluded)}, OCR pages {len(result.ocr_layer_pages)}, "
            f"OCR this run {len(result.ocr_processed_pages)}, plain text {len(result.text_fallback_pages)}, "
            f"table regions {result.table_regions}, Markdown tables {result.tables}, "
            f"repaired tables {result.table_repairs}, restored notation {result.symbol_repairs}, "
            f"unrecognized characters {result.unresolved_glyphs}, "
            f"approximate equations {result.recovered_formulas}, omitted equations {result.omitted_formulas}, "
            f"possible column order issues {len(result.column_warnings)}.")
        return result.markdown, result

    def process(self, document: Document, outputs: dict[str, Path], note_client=None) -> None:
        item = self.metadata_item(document, log)
        text, result = self.extract(document.path, item) if item else self.extract(document.path)
        if not text.strip():
            raise ValueError("The document contains no text.")
        metadata = ""
        if result and not self.args.no_front_matter:
            source_item = item or document.item or {"title": result.metadata.get("title") or document.path.stem}
            metadata = front_matter(
                source_item, document.path, result.pages, document.library_type, document.library_id,
                page_info=result.page_info(),
            )
        if "markdown" in outputs:
            self.save(outputs["markdown"], metadata + text)
        if "summary" in outputs or note_client is not None:
            text = self.summary_input(text, log)
            server, model, budget = self.model
            summary = summarize.summarize(
                server, text, self.args.style, model,
                summarize.resolve_language(self.args.language), budget,
                self.args.max_tokens, from_ocr=bool(result and result.ocr_layer_pages),
            )
            if "summary" in outputs:
                self.save(outputs["summary"], metadata + render.to_markdown(summary))
            if note_client is not None:
                parent = document.note_parent
                item = item or document.item
                if zotero.is_pdf(item):
                    item = zotero.data(note_client.item(parent))
                title = item.get("title") or parent
                key = zotero.save_summary_note(note_client, parent, title, render.to_note_html(summary))
                log(f"  Saved HTML note {key} on Zotero item {parent}.")

    def save(self, path: Path, text: str) -> None:
        if write_markdown(path, text, self.args.force):
            log(f"  Saved: {path}")
        else:
            log(f"  Skipped. File already exists: {path}")


def validate_ocr(args) -> None:
    """Exercise the selected OCR path once, with no batch files or destinations."""
    language = args.ocr_lang
    print(f"Validating OCR ({language}) on a temporary synthetic scan…", flush=True)
    ocr.check_languages(language)
    code, png = ocr.sample_image()
    review = None
    review_error = None
    if args.ocr_review:
        try:
            config = ocr.Review.from_args(args).resolved()
            review = replace(config, validation_code=code)
            print(f"  Testing OCR review with {review.model}.", flush=True)
        except (OSError, ValueError, ModelServerError) as exc:
            # Still test local OCR when the review server is unavailable.
            review_error = exc
    with TemporaryDirectory(prefix="toolkit-ocr-test-") as directory:
        source = Path(directory) / "sample.pdf"
        result = Path(directory) / "sample.ocr.pdf"
        with pymupdf.open() as pdf:
            page = pdf.new_page(width=400, height=180)
            page.insert_image(page.rect, stream=png)
            pdf.save(source)
        if args.action == "searchable":
            if not searchable.publish(source, result, [1], language, review, in_place=False):
                raise extract.ExtractionError("Tesseract found no words on the sample.")
            print("  Verified invisible text and unchanged page images.")
        else:
            ocr.repair_pdf(source, result, [1], language, review)
        with pymupdf.open(result) as pdf:
            if len(pdf) != 1 or code not in re.findall(r"\d+", pdf[0].get_text()):
                raise extract.ExtractionError("The OCR text layer is missing the sample code.")
    if review_error is not None:
        raise ModelServerError(f"Local OCR passed. OCR review failed. {review_error}")
    print("OCR validation passed. The sample code was recovered.", flush=True)


def run(args, progress=None) -> int:
    save_notes = args.summary_target != "markdown"
    report = print if args.dry_run else log
    validation_failed = False
    if args.dry_run:
        report("Dry run. Zotero metadata may be read.")
        if args.validate_ocr:
            try:
                validate_ocr(args)
            except Exception as exc:
                validation_failed = True
                report(f"Error: OCR validation failed. {exc}")
    client = None
    if args.files or args.directory:
        records = list(local_documents(args))
    else:
        client, library_type, library_id = zotero.build_client(args.zotero_web, write_notes=save_notes)
        records = list(zotero_documents(args, client, library_type, library_id))
    total = len(records)
    if progress is not None:
        progress(0, total)
    if not records and not args.dry_run:
        report("No documents found.")
        return 0
    inputs = {record.path.resolve() for _, record in records if isinstance(record, Document)}
    existing_notes = set()
    if save_notes:
        parents = {record.note_parent for _, record in records if isinstance(record, Document)} - {""}
        if parents:
            scope = next(iter(parents)) if args.zotero_item else ""
            existing_notes = zotero.summary_note_parents(client, scope)
    destinations = set()
    planned_notes = set()
    processed = skipped = failed = 0
    with ExitStack() as stack:
        batch = Batch(args, stack, client)
        for index, (label, record) in enumerate(records, 1):
            if progress is not None:
                progress(index - 1, total, label)
            report(label)
            try:
                if record is None:
                    report("  Skipped. This item has no PDF attachment.")
                    skipped += 1
                    continue
                if isinstance(record, Exception):
                    raise record
                if args.action == "searchable":
                    if batch.searchable_pdf(record, inputs, destinations, report):
                        processed += 1
                    else:
                        skipped += 1
                    continue
                outputs = record.outputs(args.action, args.summary_target)
                resolved_paths = {path.resolve() for path in outputs.values()}
                for resolved in resolved_paths:
                    if resolved in inputs:
                        raise ValueError(f"Output would overwrite an input file ({resolved}).")
                    if resolved in destinations:
                        raise ValueError(f"Multiple documents have the same output path ({resolved}).")
                if len(resolved_paths) != len(outputs):
                    raise ValueError("The full text and summary have the same output path.")
                destinations.update(resolved_paths)
                present = {kind for kind, path in outputs.items() if path.exists()}
                pending = {kind: path for kind, path in outputs.items() if args.force or kind not in present}
                parent = record.note_parent
                write_note = save_notes and parent and parent not in existing_notes and parent not in planned_notes
                if save_notes and not parent:
                    message = "The PDF attachment has no parent item for the note."
                    if args.zotero_item and not outputs:
                        raise zotero.ZoteroError(message)
                    report(f"  {message}")
                elif save_notes and not write_note:
                    reason = "already planned" if parent in planned_notes else "already exists"
                    report(f"  AI Summary note {reason}.")
                if not pending and not write_note:
                    if args.dry_run:
                        for kind, path in outputs.items():
                            report(f"  Will skip existing file: {path}")
                    report("  Skipped." if save_notes else "  Skipped. Outputs already exist.")
                    skipped += 1
                    continue
                if args.dry_run:
                    batch.preview(record, "summary" in pending or write_note, report)
                    for kind, path in outputs.items():
                        if kind not in pending:
                            report(f"  Will skip existing file: {path}")
                        else:
                            verb = "Overwrite" if kind in present else "Create"
                            report(f"  {verb} {OUTPUT_LABELS[kind]}: {path}")
                    if write_note:
                        report(f"  Create an HTML note on Zotero item {parent}.")
                        planned_notes.add(parent)
                else:
                    batch.process(record, pending, client if write_note else None)
                    if write_note:
                        existing_notes.add(parent)
                processed += 1
            except Exception as exc:
                report(f"  Error: {exc}")
                failed += 1
            finally:
                if progress is not None:
                    progress(index, total)
    if args.dry_run:
        status = " OCR validation failed." if validation_failed else ""
        report(f"Plan. Total {len(records)}, to process {processed}, skipped {skipped}, errors {failed}.{status}")
    else:
        report(f"Done. Processed {processed}, skipped {skipped}, errors {failed}.")
    return int(bool(failed or validation_failed))
