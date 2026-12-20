"""Resolve Zotero items, collections and locally stored or linked PDFs."""

import re
from html import escape, unescape
from collections import defaultdict
from pathlib import Path

import httpx
from pyzotero import zotero, zotero_errors

from .settings import zotero_credentials

KEY = re.compile(r"[A-Z0-9]{8}")
PAGE_SIZE = 100
SUMMARY_MARKER = "AI Summary:"


class ZoteroError(RuntimeError):
    pass


def build_client(web: bool, *, write_notes: bool = False):
    library_type, library_id, api_key = zotero_credentials()
    if library_type not in ("user", "group") or (
        (library_type == "group" or library_id) and not (library_id.isascii() and library_id.isdecimal())
    ):
        raise ZoteroError("Set the Zotero library type (user/group) and numeric ID.")
    if web or write_notes:
        if not api_key:
            if write_notes:
                raise ZoteroError("Save an API key with write access on the Zotero tab, or set ZOTERO_API_KEY.")
            raise ZoteroError("Save a Web API key on the Zotero tab.")
        if not library_id.lstrip("0"):
            if library_type == "group":
                raise ZoteroError("Enter a positive numeric Zotero group ID.")
            library_id = personal_library_id(api_key)
        return zotero.Zotero(library_id, library_type, api_key), library_type, library_id
    local_id = "0" if library_type == "user" else library_id
    try:
        httpx.get(
            f"http://localhost:23119/api/{library_type}s/{local_id}/items",
            params={"limit": 1}, timeout=10, trust_env=False,
        ).raise_for_status()
    except httpx.HTTPError:
        raise ZoteroError(
            "Start Zotero and allow local applications to communicate with it in Advanced settings."
        ) from None
    return zotero.Zotero(local_id, library_type, local=True), library_type, local_id


def personal_library_id(api_key: str) -> str:
    try:
        response = httpx.get(
            "https://api.zotero.org/keys/current",
            headers={"Zotero-API-Key": api_key, "Zotero-API-Version": "3"},
            timeout=10,
        )
        response.raise_for_status()
        user_id = response.json()["userID"]
    except httpx.HTTPStatusError as exc:
        status = exc.response.status_code
        if status in (401, 403, 404):
            raise ZoteroError("Zotero rejected the API key. Check it on the Zotero tab.") from None
        raise ZoteroError(f"Zotero library ID lookup returned HTTP {status}.") from None
    except httpx.RequestError:
        raise ZoteroError("Could not reach the Zotero Web API. Check your connection.") from None
    except (ValueError, KeyError, TypeError):
        raise ZoteroError("Zotero did not return a valid personal library ID.") from None
    if type(user_id) is not int or user_id < 1:
        raise ZoteroError("Zotero did not return a valid personal library ID.")
    return str(user_id)


def data(item: dict) -> dict:
    return item["data"] | {"key": item["key"]}


def unique(matches: list[dict], query: str, label: str) -> dict:
    if len(matches) == 1:
        return matches[0]
    if not matches:
        raise ZoteroError(f"No Zotero results for {query!r}.")
    choices = ", ".join(f"{m['data'].get(label, '')} ({m['key']})" for m in matches[:15])
    raise ZoteroError(f"Enter a key. Found {len(matches)} matches for {query!r}: {choices}")


def resolve_item(client, query: str) -> dict:
    if KEY.fullmatch(query):
        return data(client.item(query))
    matches = client.everything(client.items(q=query, qmode="titleCreatorYear", limit=PAGE_SIZE))
    matches = [
        item for item in matches
        if item["data"].get("itemType") not in ("attachment", "note", "annotation")
    ]
    return data(unique(matches, query, "title"))


def resolve_collection(client, query: str) -> dict:
    collections = client.everything(client.collections(limit=PAGE_SIZE))
    key = [item for item in collections if item["key"] == query]
    exact = [item for item in collections if item["data"]["name"].casefold() == query.casefold()]
    partial = [item for item in collections if query.casefold() in item["data"]["name"].casefold()]
    return data(unique(key or exact or partial, query, "name"))


def collection_items(client, collection: str, recursive: bool) -> list[dict]:
    pending = [collection]
    seen = set()
    items = {}
    while pending:
        key = pending.pop()
        if key in seen:
            continue
        seen.add(key)
        for item in client.everything(client.collection_items_top(key, limit=PAGE_SIZE)):
            items[item["key"]] = data(item)
        if recursive:
            children = client.everything(client.collections_sub(key, limit=PAGE_SIZE))
            pending.extend(child["key"] for child in reversed(children))
    return list(items.values())


def is_pdf(item: dict) -> bool:
    return item.get("itemType") == "attachment" and item.get("contentType") == "application/pdf"


def pdf_attachments(client, parent: str = "") -> dict[str, list[dict]]:
    attachments = (
        client.children(parent, limit=PAGE_SIZE) if parent
        else client.items(itemType="attachment", limit=PAGE_SIZE)
    )
    by_parent = defaultdict(list)
    for record in client.everything(attachments):
        item = data(record)
        if is_pdf(item) and item.get("parentItem"):
            by_parent[item["parentItem"]].append(item)
    return by_parent


def local_pdf_path(attachment: dict, storage: Path, linked_base: Path | None) -> Path:
    if attachment.get("linkMode") == "linked_file":
        raw = attachment.get("path", "")
        if raw.startswith("attachments:"):
            if not linked_base:
                raise ZoteroError("Set the base folder for linked Zotero attachments.")
            path = linked_base / raw.removeprefix("attachments:")
        elif raw and Path(raw).is_absolute():
            path = Path(raw)
        else:
            raise ZoteroError("The linked attachment has no valid absolute path.")
    else:
        filename = attachment.get("filename", "")
        if not filename or Path(filename).name != filename:
            raise ZoteroError("The Zotero attachment has an invalid filename.")
        path = storage / attachment["key"] / filename
    if not path.is_file():
        raise ZoteroError(f"Attachment not found ({path}).")
    return path.resolve()


def summary_note_parents(client, parent: str = "") -> set[str]:
    """Recognize nonblank summaries created by this toolkit or the Ollama summarizer."""
    query = client.children(parent, limit=PAGE_SIZE) if parent else client.items(itemType="note", limit=PAGE_SIZE)
    keys = set()
    for record in client.everything(query):
        item = record["data"]
        note = item.get("note", "")
        parent_key = item.get("parentItem")
        if item.get("itemType") != "note" or not parent_key or SUMMARY_MARKER not in note:
            continue
        body = re.sub(r"<h1\b[^>]*>\s*AI Summary:.*?</h1>", " ", note, count=1, flags=re.DOTALL)
        if unescape(re.sub(r"<[^>]+>", " ", body)).strip():
            keys.add(parent_key)
    return keys


def save_summary_note(client, parent: str, title: str, body: str) -> str:
    note = {
        "itemType": "note",
        "parentItem": parent,
        "note": f"<h1>{SUMMARY_MARKER} {escape(title)}</h1>\n{body}",
        "tags": [],
        "collections": [],
        "relations": {},
    }
    try:
        result = client.create_items([note])
    except zotero_errors.UserNotAuthorisedError:
        raise ZoteroError("Zotero denied write access. Check API key permissions for this library.") from None
    failure = result.get("failed", {}).get("0", {})
    if failure.get("code") in (401, 403):
        raise ZoteroError("Zotero denied write access. Check API key permissions for this library.")
    if failure:
        raise ZoteroError(f"Zotero rejected the note: {failure.get('message') or failure.get('code')}.")
    key = result.get("successful", {}).get("0", {}).get("key") or result.get("success", {}).get("0")
    if not key:
        raise ZoteroError("Zotero did not confirm that the note was saved.")
    return key
