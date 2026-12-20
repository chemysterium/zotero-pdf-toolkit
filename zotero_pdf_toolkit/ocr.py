"""Detect damaged PDF pages and repair a temporary copy with OCRmyPDF."""

import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import unicodedata
from collections import deque
from dataclasses import asdict, dataclass, replace
from pathlib import Path

import pymupdf

from .miner.extract import ExtractionError
from .models import ModelServer, ModelServerError, log, select_model
from .settings import model_api_key, normalize_server_url, ocr_model_name, ocr_server_url

LANGUAGES = re.compile(r"[A-Za-z0-9_]+(?:/[A-Za-z0-9_]+)?(?:\+[A-Za-z0-9_]+(?:/[A-Za-z0-9_]+)?)*")
REVIEW_RESULT = "[toolkit-ocr-validation] "


def sample_image() -> tuple[str, bytes]:
    # The random number appears only in the image sent to the server.
    code = str(100000 + secrets.randbelow(900000))
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=400, height=180)
        page.insert_text((38, 100), f"Sample code: {code}", fontname="hebo", fontsize=30)
        return code, page.get_pixmap(dpi=300).tobytes("png")


def check_reading(code: str, transcript: str) -> None:
    if code not in re.findall(r"\d+", transcript):
        raise ModelServerError("The model could not read the test code. Check that the server supports images.")


@dataclass(frozen=True)
class Review:
    provider: str
    url: str
    model: str
    timeout: int
    validation_code: str = ""

    @classmethod
    def from_args(cls, args):
        provider = args.ocr_provider
        url = normalize_server_url(args.ocr_server_url or ocr_server_url(provider))
        return cls(provider, url, args.ocr_model or ocr_model_name(provider), args.timeout)

    def connect(self) -> ModelServer:
        return ModelServer(self.provider, self.url, api_key=model_api_key(self.provider, self.url),
                           timeout=self.timeout)

    def resolved(self) -> "Review":
        with self.connect() as server:
            return replace(self, model=select_model(server, self.model))

    def test_image(self) -> str:
        code, png = sample_image()
        with self.connect() as server:
            model = select_model(server, self.model)
            answer = server.transcribe(png, model, max_tokens=128)
        check_reading(code, answer)
        return model


def inspect_pdf(path: Path, force: bool = False) -> tuple[int, list[int]]:
    pages = []
    with pymupdf.open(path) as pdf:
        if not pdf.is_pdf or pdf.needs_pass:
            raise ExtractionError(f"Cannot read {path.name}. It may be password-protected.")
        for number, page in enumerate(pdf, 1):
            if force or needs_ocr(page):
                pages.append(number)
        return len(pdf), pages


def page_count(path: Path) -> int:
    with pymupdf.open(path) as pdf:
        return len(pdf)


def page_text(page) -> str:
    return page.get_text(flags=pymupdf.TEXTFLAGS_TEXT & ~pymupdf.TEXT_USE_CID_FOR_UNKNOWN_UNICODE)


def needs_ocr(page, text=None) -> bool:
    if text is None:
        text = page_text(page)
    chars = [char for char in text if not char.isspace()]
    bad = sum(
        char == "\ufffd" or unicodedata.category(char) in {"Cc", "Co"}
        for char in chars
    )
    if bad and (bad == len(chars) or bad >= max(6, len(chars) * 0.12)):
        return True
    if len(chars) >= 30:
        return False

    # Short digital pages are normal. A page-sized scan can also have a
    # digital page number or header, so check the area covered by images.
    boxes = page.get_bboxlog()
    areas = [
        (pymupdf.Rect(box) & page.rect).get_area()
        for kind, box in boxes if kind == "fill-image"
    ]
    if chars:
        return sum(areas) >= page.rect.get_area() * 0.55
    return bool(areas) or any(kind in ("fill-path", "stroke-path") for kind, _ in boxes)


def ocr_environment() -> dict[str, str]:
    env = os.environ.copy()
    if os.name == "nt" and not shutil.which("tesseract"):
        roots = tuple(os.environ.get(key) for key in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"))
        for root in filter(None, roots):
            directory = Path(root) / "Tesseract-OCR"
            if (directory / "tesseract.exe").is_file():
                env["PATH"] = str(directory) + os.pathsep + env.get("PATH", "")
                break
    return env


def tesseract_command() -> tuple[str, dict[str, str]]:
    env = ocr_environment()
    exe = shutil.which("tesseract", path=env.get("PATH"))
    if not exe:
        raise ExtractionError("Tesseract was not found. Install it and the selected languages.")
    return exe, env


def check_languages(language: str) -> None:
    # Tesseract can return success when only part of a language set is installed.
    exe, env = tesseract_command()
    result = subprocess.run(
        [exe, "--list-langs"], env=env, capture_output=True, encoding="utf-8", errors="replace",
        timeout=30, creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
    )
    if result.returncode:
        raise ExtractionError(f"Cannot list Tesseract languages. {result.stderr[-800:]}")
    installed = {line.strip().replace("\\", "/") for line in result.stdout.splitlines()}
    missing = sorted(set(language.split("+")) - installed)
    if missing:
        raise ExtractionError(f"Missing Tesseract language packs: {', '.join(missing)}.")


def repair_pdf(source: Path, destination: Path, pages: list[int], language: str,
               review: Review | None = None) -> None:
    log(f"  OCR ({language}), pages {', '.join(map(str, pages))}")
    # Running as a module uses the same environment as the application.
    # Limit forced rasterization to these pages to preserve digital glyph data.
    command = [
        sys.executable, "-m", "ocrmypdf", "--force-ocr",
        "--pages", ",".join(map(str, pages)),
        "--language", language, "--output-type", "pdf", "--optimize", "0",
        "--invalidate-digital-signatures",
    ]
    env = ocr_environment()
    if review:
        # Serialize requests to the vision server. The plugin looks up the
        # credential for this URL itself, without passing a token on the CLI.
        command.extend(["--plugin", "zotero_pdf_toolkit.ocr_review", "--jobs", "1",
                        "--pdf-renderer", "fpdf2"])
        env["TOOLKIT_OCR_REVIEW"] = json.dumps(asdict(review))
    command.extend([str(source), str(destination)])
    env["PYTHONIOENCODING"] = "utf-8"
    options = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
    tail = deque(maxlen=30)
    review_result = ""
    with subprocess.Popen(command, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          encoding="utf-8", errors="replace", **options) as process:
        for line in process.stdout:
            if line.startswith(REVIEW_RESULT):
                review_result = line.removeprefix(REVIEW_RESULT).strip()
            elif line.startswith("[toolkit-ocr] "):
                log("  " + line.removeprefix("[toolkit-ocr] ").rstrip())
            else:
                tail.append(line)
    if review_result and review_result != "ok":
        raise ModelServerError(review_result)
    if process.returncode or not destination.is_file():
        details = "".join(tail).strip()
        raise ExtractionError(f"OCRmyPDF failed (code {process.returncode}). {details[-1800:]}")
    if review and review.validation_code and not review_result:
        raise ModelServerError("The OCRmyPDF plugin did not confirm the sample reading.")
