"""Append invisible OCR text to a byte-for-byte copy of the input PDF."""

import hashlib
import os
import shutil
import subprocess
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory

import pymupdf

from .miner.extract import ExtractionError
from .models import log
from .ocr import Review, tesseract_command


def plan(source: Path) -> tuple[int, list[int]]:
    """Even a short or invisible existing text layer is left alone."""
    with pymupdf.open(source) as pdf:
        if not pdf.is_pdf or pdf.needs_pass or pdf.metadata.get("encryption"):
            raise ExtractionError("A readable, unencrypted PDF is required.")
        if pdf.get_sigflags() > 0 or pdf.xref_get_key(pdf.pdf_catalog(), "Perms")[0] != "null":
            raise ExtractionError("Refusing to modify a PDF with signatures or certification.")
        if not pdf.can_save_incrementally():
            raise ExtractionError("This PDF cannot be updated without rewriting the original content.")
        pages = []
        for number, page in enumerate(pdf, 1):
            if any(span["chars"] for span in page.get_texttrace()):
                continue
            if any(kind in ("fill-image", "fill-path", "stroke-path") for kind, _ in page.get_bboxlog()):
                pages.append(number)
        return len(pdf), pages


def _recognize(page, image: Path, language: str, review: Review | None):
    from ocrmypdf.hocrtransform import HocrParser

    # This raster is input to Tesseract only. It never goes back into the PDF.
    dpi = max(1, min(300, int(6000 * 72 / max(page.rect.width, page.rect.height))))
    page.get_pixmap(dpi=dpi, colorspace=pymupdf.csGRAY, annots=False).save(image)
    exe, env = tesseract_command()
    result = subprocess.run(
        [exe, str(image), str(image.with_suffix("")), "-l", language, "--dpi", str(dpi), "hocr"],
        env=env, capture_output=True, encoding="utf-8", errors="replace", timeout=300,
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
    )
    if result.returncode:
        raise ExtractionError(f"Tesseract failed on page {page.number + 1}. {result.stderr[-800:]}")
    tree = HocrParser(image.with_suffix(".hocr")).parse()
    if review and tree.words:
        from .ocr_review import review_page

        review_page(tree, image, page.number + 1, review)
    return tree, dpi


def _append_layer(pdf, pages: list[int], folder: Path, language: str, review: Review | None):
    import ocrmypdf
    from ocrmypdf.font import MultiFontManager
    from ocrmypdf.fpdf_renderer import Fpdf2MultiPageRenderer

    text_pages = []
    for number in pages:
        log(f"  OCR ({language}), page {number} of {len(pdf)}")
        tree, dpi = _recognize(pdf[number - 1], folder / "page.png", language, review)
        if tree.words:
            text_pages.append((number - 1, tree, dpi))
        else:
            log(f"  No words detected on page {number}. Leaving the page unchanged.")
    if not text_pages:
        return []
    layer = folder / "text.pdf"
    fonts = MultiFontManager(Path(ocrmypdf.__file__).parent / "data")
    Fpdf2MultiPageRenderer(text_pages, fonts, invisible_text=True).render(layer)
    with pymupdf.open(layer) as text:
        if len(text) != len(text_pages):
            raise ExtractionError("Unexpected number of pages in the text layer.")
        for index, (target, _, _) in enumerate(text_pages):
            page = pdf[target]
            rotation = page.rotation
            # The recognition raster is upright. Insert it in unrotated PDF
            # coordinates so that the original CropBox and Rotate still apply.
            if rotation:
                page.set_rotation(0)
            page.show_pdf_page(page.rect, text, index, rotate=rotation,
                               keep_proportion=False, overlay=False)
            if rotation:
                page.set_rotation(rotation)
    return [target for target, _, _ in text_pages]


def _appearance(page):
    scale = min(1.5, 1800 / max(page.rect.width, page.rect.height))
    return page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False).digest


def _images(page):
    # "number" is the text block index, which changes when text is prepended.
    return [{k: v for k, v in info.items() if k != "number"}
            for info in page.get_image_info(hashes=True)]


def _verify(source: Path, result: Path, changed: list[int]) -> None:
    with pymupdf.open(source) as original, pymupdf.open(result) as output:
        if len(original) != len(output):
            raise ExtractionError("Page count changed during OCR.")
        for index in changed:
            before, after = original[index], output[index]
            spans = [span for span in after.get_texttrace() if span["chars"]]
            if not spans or any(span["type"] != 3 for span in spans) or not after.get_text().strip():
                raise ExtractionError(f"Could not verify invisible text on page {index + 1}.")
            # Preserve the original drawing instructions, including inline
            # images, and the original encoded image and soft mask streams.
            streams = set(before.get_contents())
            for image in before.get_images(full=True):
                streams.update(xref for xref in image[:2] if xref)
            if (before.mediabox != after.mediabox or before.cropbox != after.cropbox
                    or before.rotation != after.rotation
                    or _images(before) != _images(after)
                    or any(original.xref_stream_raw(x) != output.xref_stream_raw(x) for x in streams)
                    or _appearance(before) != _appearance(after)):
                raise ExtractionError(f"Image verification failed on page {index + 1}. Output discarded.")


def _digest(path: Path) -> bytes:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").digest()


def _publish_new(temporary: Path, target: Path) -> None:
    if os.name == "nt":
        temporary.rename(target)  # Windows refuses to replace an existing target.
    else:
        os.link(temporary, target)


def _backup(source: Path, target: Path, fingerprint: bytes) -> None:
    with NamedTemporaryFile(dir=source.parent, suffix=".part", delete=False) as handle:
        temporary = Path(handle.name)
    try:
        shutil.copyfile(source, temporary)
        if _digest(temporary) != fingerprint or _digest(source) != fingerprint:
            raise ExtractionError("The PDF changed during backup. Original left in place.")
        _publish_new(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)


def publish(source: Path, target: Path, pages: list[int], language: str,
            review: Review | None, *, in_place: bool) -> bool:
    if source.is_symlink() and in_place:
        raise ExtractionError("Cannot update a symbolic link in place.")
    backup = source.with_suffix(source.suffix + ".bak")
    if in_place and backup.exists():
        raise FileExistsError(f"Backup already exists: {backup}")
    target.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=target.parent, suffix=".part", delete=False) as handle:
        temporary = Path(handle.name)
    try:
        shutil.copyfile(source, temporary)
        fingerprint = _digest(temporary)
        if plan(temporary)[1] != pages:
            raise ExtractionError("The PDF page selection changed. Run the batch again.")
        with TemporaryDirectory(prefix="toolkit-text-") as scratch, pymupdf.open(temporary) as pdf:
            changed = _append_layer(pdf, pages, Path(scratch), language, review)
            if not changed:
                return False
            pdf.saveIncr()
        _verify(source, temporary, changed)
        if _digest(source) != fingerprint:
            raise ExtractionError("The PDF changed during OCR. Output discarded.")
        if in_place:
            # Keep the original until the entire new file has passed verification.
            _backup(source, backup, fingerprint)
            log(f"  Backup: {backup}")
            shutil.copymode(source, temporary)
            temporary.replace(source)
        else:
            _publish_new(temporary, target)
        log(f"  Added invisible text to {len(changed)} page(s): {target}")
        return True
    finally:
        temporary.unlink(missing_ok=True)
