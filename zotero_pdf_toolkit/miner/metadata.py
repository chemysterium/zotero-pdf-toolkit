"""Bibliographic front matter from Zotero PDF Miner."""

import datetime as dt
import json
import re
from pathlib import Path


def safe_stem(title: str, key: str) -> str:
    """Filename stem: a Windows-safe, trimmed title plus the item key.

    The key is appended after trimming, so two papers with the same opening
    words never overwrite each other.
    """
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", title).strip(" .")
    cleaned = re.sub(r"\s+", " ", cleaned)[:80].rstrip(" .") or "untitled"
    return f"{cleaned} ({key})" if key else cleaned


def _authors(item: dict) -> list[str]:
    names = []
    for creator in item.get("creators", []):
        if creator.get("creatorType", "author") != "author":
            continue
        if creator.get("name"):
            names.append(creator["name"])
        else:
            names.append(", ".join(x for x in (creator.get("lastName"), creator.get("firstName")) if x))
    return names


def zotero_select_link(item: dict, library_type: str, library_id: str) -> str | None:
    """Link to an item in the configured personal or group library."""
    if not item.get("key"):
        return None
    if library_type == "group":
        if not library_id:
            return None
        library = f"groups/{library_id}"
    else:
        library = "library"
    return f"zotero://select/{library}/items/{item['key']}"


def front_matter(item: dict, pdf: Path, pages: int, library_type: str = "user", library_id: str = "",
                 *, page_info: dict | None = None) -> str:
    """YAML front matter with the item's bibliographic data.

    Values are written as JSON strings, which YAML reads as double-quoted
    scalars, so titles full of colons and quotes need no special handling.
    """
    year = re.search(r"\d{4}", item.get("date", "") or "")
    fields = {
        "title": item.get("title"),
        "authors": _authors(item),
        "year": year.group(0) if year else None,
        "publication": item.get("publicationTitle") or item.get("bookTitle")
        or item.get("proceedingsTitle"),
        # Zotero sometimes keeps a prefix: "Doi 10.1063/...", "https://doi.org/10...."
        "doi": re.sub(r"^(?:https?://(?:dx\.)?doi\.org/|doi:?\s*)", "", item.get("DOI") or "",
                      flags=re.IGNORECASE) or None,
        "url": item.get("url"),
        "item_type": item.get("itemType"),
        "zotero_key": item.get("key"),
        "zotero_link": zotero_select_link(item, library_type, library_id),
        "source_pdf": pdf.name,
        "pages": pages,
        **(page_info or {}),
        "extracted": dt.date.today().isoformat(),
    }
    lines = ["---"]
    for name, value in fields.items():
        if value is None or value == "" or (name == "authors" and not value):
            continue
        if isinstance(value, list) and name == "authors":
            lines.append(f"{name}:")
            lines += [f"  - {json.dumps(v, ensure_ascii=False)}" for v in value]
        elif isinstance(value, int):
            lines.append(f"{name}: {value}")
        else:
            lines.append(f"{name}: {json.dumps(value, ensure_ascii=False)}")
    lines.append("---")
    return "\n".join(lines) + "\n\n"
