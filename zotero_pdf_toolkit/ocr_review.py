"""OCRmyPDF plugin: use a second reading to edit only Tesseract word text."""

import io
import json
import os
import unicodedata
from difflib import SequenceMatcher
from pathlib import Path
from tempfile import TemporaryDirectory

from ocrmypdf import BoundingBox, OcrClass, OcrElement, hookimpl
from ocrmypdf.builtin_plugins.tesseract_ocr import TesseractOcrEngine
from ocrmypdf.hocrtransform import HocrParser
from PIL import Image

from .models import ModelServerError, log
from .ocr import REVIEW_RESULT, Review, check_reading


def _key(text: str) -> str:
    # DeepSeek sometimes wraps headings and emphasis in Markdown even in
    # plain OCR mode. Use only the word for alignment, never copy markup.
    return unicodedata.normalize("NFC", text).strip("*_`.,:;!?()[]\"'“”‘’„")


def _plausible(word: OcrElement, before: str, after: str) -> bool:
    if word.confidence is None or word.confidence > 0.90:
        return False
    if not (before.isalpha() and after.isalpha() and before in word.text):
        return False
    if min(len(before), len(after)) < 4 or max(len(before), len(after)) > 60:
        return False
    if before.isupper() or after.isupper() or before[0].isupper() != after[0].isupper():
        return False
    # Require a very close spelling, even if Tesseract was uncertain.
    common = sum(block.size for block in SequenceMatcher(None, before, after).get_matching_blocks())
    return max(len(before), len(after)) - common <= (2 if min(len(before), len(after)) >= 8 else 1)


def reconcile(words: list[OcrElement], transcript: str) -> int:
    """Keep order, count, boxes and punctuation. Never insert model-only text."""
    original = [_key(word.text) for word in words]
    reading = [_key(part) for part in transcript.split() if part.strip("#*_|")]
    if not original or not 0.70 * len(original) <= len(reading) <= 1.30 * len(original):
        raise ValueError("The word counts differ too much.")
    alignment = SequenceMatcher(None, original, reading, autojunk=False)
    if alignment.ratio() < 0.60:
        raise ValueError("The transcripts differ too much.")
    changes = 0
    for kind, a, b, x, y in alignment.get_opcodes():
        if kind != "replace" or b - a != y - x or b - a > 3:
            continue
        # Only accept a short one-to-one substitution next to matching text.
        left_anchor = a and x and original[a - 1] == reading[x - 1]
        right_anchor = b < len(words) and y < len(reading) and original[b] == reading[y]
        if not (left_anchor or right_anchor):
            continue
        for word, before, after in zip(words[a:b], original[a:b], reading[x:y]):
            if before != after and _plausible(word, before, after):
                word.text = word.text.replace(before, after, 1)
                changes += 1
    return changes


def _png(path: Path) -> bytes:
    with Image.open(path) as image:
        image.thumbnail((1800, 1800), Image.Resampling.LANCZOS)
        buffer = io.BytesIO()
        image.save(buffer, format="PNG")
        return buffer.getvalue()


class ReviewedTesseract(TesseractOcrEngine):
    @staticmethod
    def supports_generate_ocr():
        return True

    @staticmethod
    def generate_ocr(input_file: Path, options, page_number: int = 0) -> tuple[OcrElement, str]:
        # Parse the same hOCR that OCRmyPDF normally feeds to its PDF renderer.
        with TemporaryDirectory(dir=input_file.parent) as folder:
            hocr = Path(folder) / "page.hocr"
            text = Path(folder) / "page.txt"
            TesseractOcrEngine.generate_hocr(input_file, hocr, text, options)
            if hocr.stat().st_size == 0:
                with Image.open(input_file) as image:
                    empty = OcrElement(OcrClass.PAGE, bbox=BoundingBox(0, 0, *image.size))
                return empty, ""
            page = HocrParser(hocr).parse()
        config = Review(**json.loads(os.environ["TOOLKIT_OCR_REVIEW"]))
        try:
            review_page(page, input_file, page_number + 1, config, prefix="[toolkit-ocr] ")
        except ModelServerError as exc:
            log(REVIEW_RESULT + str(exc))
            raise
        if config.validation_code and page.words:
            log(REVIEW_RESULT + "ok")
        return page, page.get_text_recursive()


def review_page(page: OcrElement, image: Path, number: int, config: Review, prefix="  ") -> None:
    words = page.words
    if not words:
        log(f"{prefix}OCR review, page {number}: Tesseract found no words.")
        return
    try:
        with config.connect() as server:
            transcript = server.transcribe(_png(image), config.model)
        if config.validation_code:
            check_reading(config.validation_code, transcript)
        changes = reconcile(words, transcript)
        log(f"{prefix}OCR review, page {number}: {len(words)} words, {changes} corrected.")
    except (ModelServerError, ValueError, OSError) as exc:
        if config.validation_code:
            raise ModelServerError(f"OCR review failed. {exc}") from exc
        log(f"{prefix}OCR review error, page {number}: {exc} Keeping Tesseract text.")


@hookimpl
def get_ocr_engine(options):
    return ReviewedTesseract()
