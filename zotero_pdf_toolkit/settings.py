"""Shared configuration for the desktop and command-line interfaces."""

import configparser
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit

CONFIG_PATH = Path(__file__).resolve().parent.parent / "config.ini"
CONFIG = configparser.ConfigParser(interpolation=None)
CONFIG.read(CONFIG_PATH, encoding="utf-8-sig")
MODEL_CREDENTIALS_DIR = CONFIG_PATH.with_name(".model-credentials")
ZOTERO_CREDENTIAL_PATH = CONFIG_PATH.with_name(".zotero-credentials.json")
GUI_SETTINGS_PATH = CONFIG_PATH.with_name(".toolkit-gui.json")

DEFAULT_URLS = {
    "ollama": "http://127.0.0.1:11434",
    "lmstudio": "http://127.0.0.1:1234",
    "unsloth": "http://127.0.0.1:8888",
}


def setting(section: str, key: str, default: str = "") -> str:
    return os.environ.get(key.upper()) or CONFIG.get(section, key, fallback=default)


def normalize_server_url(url: str) -> str:
    url = url.strip().rstrip("/")
    try:
        parts = urlsplit(url)
        valid = (
            parts.scheme in ("http", "https") and parts.hostname and parts.port != 0
            and parts.username is None and not parts.query and not parts.fragment
            and not any(char.isspace() or ord(char) < 32 for char in url)
        )
    except ValueError:
        valid = False
    if not valid:
        raise ValueError("Enter a valid HTTP(S) URL without credentials.")
    return url.removesuffix("/v1")


def credential_path(provider: str) -> Path:
    if provider not in DEFAULT_URLS:
        raise ValueError("Unknown model provider.")
    return MODEL_CREDENTIALS_DIR / f"{provider}.json"


def _read_credential(path: Path, fields: tuple[str, ...]) -> dict[str, str] | None:
    try:
        credential = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except ValueError:
        raise ValueError(f"Invalid format in {path.name}.") from None
    if not isinstance(credential, dict) or not all(
        isinstance(credential.get(key), str) for key in fields
    ):
        raise ValueError(f"Invalid format in {path.name}.")
    return credential


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(mode=0o700, exist_ok=True)
    temporary = None
    try:
        with NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, suffix=".part", delete=False,
        ) as handle:
            temporary = Path(handle.name)
            json.dump(data, handle, ensure_ascii=False, indent=2)
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def read_model_credential(provider: str) -> tuple[str, str] | None:
    path = credential_path(provider)
    credential = _read_credential(path, ("url", "token"))
    if credential is None:
        return None
    if not credential["url"] or not credential["token"]:
        raise ValueError(f"Invalid format in {path.name}.")
    return credential["url"], credential["token"]


def save_model_credential(provider: str, url: str, token: str) -> None:
    normalize_server_url(url)
    token = token.strip()
    if not token or any(not 33 <= ord(char) <= 126 for char in token):
        raise ValueError("Enter a valid API token without spaces or line breaks.")
    _write_json(credential_path(provider), {"url": url.strip().rstrip("/"), "token": token})


def zotero_credentials() -> tuple[str, str, str]:
    fields = ("zotero_library_type", "zotero_library_id", "zotero_api_key")
    saved = _read_credential(ZOTERO_CREDENTIAL_PATH, fields)
    if saved is not None:
        return tuple(os.environ.get(key.upper()) or saved[key] for key in fields)
    return setting("zotero", fields[0], "user"), setting("zotero", fields[1]), setting("zotero", fields[2])


def save_zotero_credentials(library_type: str, library_id: str, api_key: str) -> None:
    library_id, api_key = library_id.strip(), api_key.strip()
    if library_type not in ("user", "group"):
        raise ValueError("Select a Zotero library type.")
    if (library_id or library_type == "group") and not (
        library_id.isascii() and library_id.isdecimal() and library_id.lstrip("0")
    ):
        raise ValueError("Enter a positive numeric library ID. Personal libraries can leave this blank.")
    if not api_key or any(not 33 <= ord(char) <= 126 for char in api_key):
        raise ValueError("Enter a Zotero API key without spaces or line breaks.")
    _write_json(ZOTERO_CREDENTIAL_PATH, {
        "zotero_library_type": library_type,
        "zotero_library_id": library_id,
        "zotero_api_key": api_key,
    })


def load_gui_settings() -> dict:
    try:
        values = json.loads(GUI_SETTINGS_PATH.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    if not isinstance(values, dict):
        raise ValueError("Invalid window settings format.")
    return values


def save_gui_settings(values: dict) -> None:
    _write_json(GUI_SETTINGS_PATH, values)


def delete_model_credential(provider: str) -> None:
    credential_path(provider).unlink(missing_ok=True)


def server_url(provider: str) -> str:
    key = f"{provider}_url"
    if override := os.environ.get(key.upper()):
        return override
    credential = read_model_credential(provider)
    return credential[0] if credential else setting(provider, key, DEFAULT_URLS[provider])


def model_api_key(provider: str, url: str) -> str:
    configured_key = f"{provider}_api_key"
    if override := os.environ.get(configured_key.upper()):
        return override
    credential = read_model_credential(provider)
    if credential and normalize_server_url(credential[0]) == normalize_server_url(url):
        return credential[1]
    return setting(provider, configured_key)


def model_name(provider: str) -> str:
    fallback = setting("lmstudio", "chat_model") if provider == "lmstudio" else ""
    return setting(provider, f"{provider}_model", fallback)


def ocr_model_name(provider: str) -> str:
    if provider == setting("ocr", "ocr_provider", "unsloth") and (name := setting("ocr", "ocr_model")):
        return name
    return "sabafallah/DeepSeek-OCR-2-GGUF" if provider == "unsloth" else ""


def ocr_server_url(provider: str) -> str:
    if provider == setting("ocr", "ocr_provider", "unsloth") and (url := setting("ocr", "ocr_server_url")):
        return url
    return server_url(provider)
