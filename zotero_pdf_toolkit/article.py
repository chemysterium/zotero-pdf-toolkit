"""Conservative, local checks for scientific articles. Page numbers are one-based."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

from .models import ModelServerError

# Never drop more than three consecutive sheets before a positive article start.
LOOKAHEAD = 4
_DOI = re.compile(r"\b10\.\d{4,9}/[-._;()/:a-z0-9+]+", re.I)
_PROTECTED = re.compile(
    r"\b(?:retract(?:ion|ed)|errat(?:um|a)|corrigend(?:um|a)|expression of concern|"
    r"withdraw(?:al|n)|correction(?:s)?(?: to| notice)?|addendum|supplementary (?:material|information)|"
    r"supporting information|graphical abstract|highlights|table of contents)\b", re.I)
_OPENING = re.compile(
    r"(?im)^[ \t#*_\d.()–-]*(?:a\s*b\s*s\s*t\s*r\s*a\s*c\s*t|key\s*words?|introduction|"
    r"summary|background|abstrakt|souhrn|úvod|zusammenfassung|résumé|resumen)\b")
_SECTION = re.compile(
    r"(?im)^[ \t#*_\d.()–-]*(?:methods|results|discussion|conclusions?|materials and methods|"
    r"experimental(?: section)?|references|bibliography|appendix)\b")
_MARKERS = {
    "download": r"\b(?:downloaded (?:by|from|via|on|at)|this (?:article|content) was downloaded|access provided by|accessed (?:on|by|via))\b",
    "citation instructions": r"\b(?:to cite this (?:paper|article|version)|how to cite|please cite|recommended citation|cite this article as)\b",
    "license": r"\b(?:terms (?:and|&) conditions|terms of (?:use|access)|full terms|conditions of (?:access|use)|permitted uses|reuse rights)\b",
    "publisher links": r"\b(?:to link to this article|view (?:related articles|article online|crossmark data)|submit your article|journal homepage|article views|publisher details)\b",
    "repository": r"\b(?:institutional repository|repository copy|open access repository|deposit(?:ed)? in|author accepted manuscript|accepted manuscript|accepted version)\b",
    "cover sheet": r"\b(?:publisher(?:'s)? cover (?:sheet|page)|this cover (?:page|sheet)|cover sheet generated)\b",
}
_MARKERS = {name: re.compile(pattern, re.I) for name, pattern in _MARKERS.items()}


def _words(text):
    text = re.sub(r"(?<=\w)-\s*\n\s*(?=\w)", "", text)
    text = unicodedata.normalize("NFKD", text.casefold())
    return re.findall(r"[^\W_]+", "".join(c for c in text if not unicodedata.combining(c)))


def _doi_set(text):
    dois = set()
    for match in _DOI.findall(text):
        value = match.rstrip(".,;:").casefold()
        while value.endswith(")") and value.count(")") > value.count("("):
            value = value[:-1]
        dois.add(value)
    return dois


def _signals(text):
    joined = " ".join(text.split())
    return [label for label, pattern in _MARKERS.items() if pattern.search(joined)]


def _article(text, item):
    if _OPENING.search(text) and len(text.split()) >= 8:
        return True
    # Older articles sometimes have no abstract. Require two independent
    # identifiers and substantive text, with no publisher markers.
    if not item or len(text.split()) < 60 or _signals(text):
        return False
    title = set(_words(item.get("title") or ""))
    return bool(len(title) >= 3 and title <= set(_words(text[:1500]))
                and _doi_set(text[:2500]) & _doi_set(item.get("DOI") or ""))


def _protected(text):
    return bool(_PROTECTED.search(" ".join(text.split())) or _OPENING.search(text) or _SECTION.search(text)
                or len(text.split()) > 350
                or re.search(r"\b(?:fig(?:ure)?\.?|table)\s+\d+|\b(?:abstract|corresponding author)\b", text, re.I))


def _possible_article_text(text, signals):
    """Access and license notices can frame even a very short scientific letter."""
    if not set(signals) <= {"download", "license"}:
        return False
    return len(text.split()) > 60 or any(not _signals(line) for line in text.splitlines() if line.strip())


def _same_title(first, second):
    # A shared multiword line can support a publisher marker, never replace one.
    second_words = " ".join(_words(second[:1800]))
    for line in first.splitlines():
        words = _words(line)
        if len(words) >= 5 and not _signals(line) and " ".join(words) in second_words:
            return True
    return False


@dataclass
class Analysis:
    excluded: list[int] = field(default_factory=list)
    article_start: int | None = None
    status: str = ""
    messages: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def report(self, emit):
        for message in self.messages:
            emit(f"  {message}")
        for warning in self.warnings:
            emit(f"  Review required: {warning}")


def _check_metadata(result, text, item):
    # Only use the start of the actual article. A DOI in a bibliography can
    # refer to a completely unrelated paper.
    head = re.split(r"(?im)^[ \t#*_\d.()–-]*(?:references|bibliography|literatura)\s*$", text[:3500])[0]
    expected = _doi_set(item.get("DOI") or "")
    found = _doi_set(head)
    details = []
    matches = conflicts = False
    if expected and found:
        if expected & found:
            details.append("DOI matches")
            matches = True
        elif len(found) == 1:
            details.append(f"DOI differs (PDF {next(iter(found))}, Zotero {sorted(expected)[0]})")
            conflicts = True
        else:
            details.append("multiple PDF DOIs, inconclusive")
    elif expected:
        details.append("DOI not found")
    title = {w for w in _words(item.get("title") or "") if len(w) > 2}
    words = set(_words(head[:2000]))
    if len(title) >= 3 and words:
        overlap = len(title & words) / len(title)
        if overlap >= 0.8:
            matches = True
            details.append("title matches")
        elif overlap <= 0.25 and len(words) >= 12:
            conflicts = True
            details.append("little overlap with the Zotero title")
        else:
            details.append("title inconclusive")
    authors = [c.get("lastName") or c.get("name") for c in item.get("creators", [])
               if c.get("creatorType", "author") == "author"]
    names = [set(_words(name)) for name in authors if name]
    if names and words:
        count = sum(bool(name) and name <= words for name in names)
        details.append(f"{count}/{len(names)} author names found")
        if not count and len(names) >= 2 and len(words) >= 15:
            conflicts = True
    result.status = "possible_mismatch" if conflicts else "match" if matches else "unverified"
    message = "Zotero metadata: " + (", ".join(details) or "insufficient identifying text") + "."
    if conflicts:
        result.warnings.append("Possible attachment mismatch. " + message)
    else:
        result.messages.append(message)


def analyze(pages, mode="auto", item=None, reread=None):
    """Use only the opening pages, optionally corroborated by a second reading."""
    pages = pages[:LOOKAHEAD]
    result = Analysis()
    if not pages:
        return result
    candidates = []
    start = None
    for i, text in enumerate(pages):
        signals = _signals(text)
        if _article(text, item):
            start = i
            break
        if mode == "off" or not signals or i == LOOKAHEAD - 1:
            break
        if _protected(text):
            result.warnings.append(f"Page {i + 1} has publisher and content signals. Kept.")
            break
        candidates.append((i, text, signals))
    if start is not None:
        result.article_start = start + 1
    if candidates:
        strong = start == len(candidates)
        for i, text, signals in candidates:
            reasons = list(signals)
            if start is not None:
                body = pages[start]
                if _doi_set(text) & _doi_set(body):
                    reasons.append("same DOI on article page")
                if _same_title(text, body):
                    reasons.append("repeated title")
            # Title or DOI repetition alone is insufficient. A download stamp
            # alone can also appear on every page of a legitimate article.
            corroborated = len(reasons) > 1 and signals[0] in ("citation instructions", "cover sheet", "repository")
            confident = len(signals) >= 2 or corroborated
            if _possible_article_text(text, signals):
                strong = False
                reasons.append("possible article text")
            if strong and not confident and reread is not None:
                try:
                    transcript = reread(i)
                    extra = _signals(transcript)
                    if (not _protected(transcript) and len(extra) >= 2
                            and not _possible_article_text(transcript, extra)
                            and set(signals).intersection(extra)):
                        confident = True
                        reasons.append("confirmed by OCR model")
                except (ModelServerError, OSError, ValueError) as exc:
                    result.warnings.append(f"Cover check on page {i + 1} failed. {exc}")
            strong = strong and confident
            result.messages.append(f"Page {i + 1} — possible publisher sheet ({', '.join(reasons)}).")
        if strong:
            if mode == "auto":
                result.excluded = [i + 1 for i, _, _ in candidates]
            action = "Skip" if result.excluded else "Keep (report only)"
            page_label = "page" if len(candidates) == 1 else "pages"
            result.messages.append(f"{action} publisher {page_label} {', '.join(str(i + 1) for i, _, _ in candidates)}. "
                                   f"Article starts on PDF page {start + 1}.")
        else:
            result.warnings.append("Uncertain publisher pages kept. Check the beginning of the article.")
    if item:
        _check_metadata(result, pages[start or 0], item)
    return result


_REFERENCES = re.compile(
    r"(?i)^(?:references(?: and notes)?|bibliography|literature cited|works cited|reference list|"
    r"literatura|seznam literatury|použitá literatura|bibliografie|literaturverzeichnis|références|referencias)$")
_FOLLOWING = re.compile(
    r"(?i)^(?:appendi(?:x|ces)|supplement(?:al|ary)?|supporting information|acknowledg[e]?ments?|"
    r"author contributions|funding|conflicts? of interest|data availability|additional information|"
    r"figures?|tables?|abbreviations|notes|endnotes|footnotes|příloha|přílohy|poznámky|poděkování|"
    r"correction|erratum|retraction)\b")
_ENTRY = re.compile(r"^(?:[-*]\s+)?(?:\[\d+\]|\(\d+\)|\d+[.)])\s+|\b10\.\d{4,9}/", re.I)
_YEAR = re.compile(r"\b(?:18|19|20)\d{2}[a-z]?\b", re.I)


def _heading(line):
    line = line.strip().strip("#*_: .\t")
    return re.sub(r"^(?:\d+(?:\.\d+)*\.?|[IVX]+\.)\s+", "", line).strip("*_: .")


def without_references(text):
    """Return a separate summary input. Preserve appendices and the full export."""
    lines = text.splitlines(keepends=True)
    for start in range(len(lines) - 1, 0, -1):
        if not _REFERENCES.fullmatch(_heading(lines[start])):
            continue
        end = len(lines)
        evidence = False
        dated_lines = 0
        for index in range(start + 1, len(lines)):
            line = lines[index].strip()
            if not line or line.startswith("<!-- page "):
                continue
            heading = _heading(line)
            if (_FOLLOWING.match(heading) or _SECTION.match(heading) or _OPENING.match(heading)
                    or re.match(r"^#{1,6}\s+", line)):
                end = index
                break
            if _ENTRY.search(line) or (_YEAR.search(line) and re.search(r"[,;(]", line)):
                evidence = True
            if _YEAR.search(line):
                dated_lines += 1
        before = "".join(lines[:start]).rstrip()
        if (evidence or dated_lines >= 2) and len(_words(before)) >= 5:
            if end < len(lines):
                while end > start and (not lines[end - 1].strip() or lines[end - 1].startswith("<!-- page ")):
                    end -= 1
            return before + "\n\n" + "".join(lines[end:]), True
    return text, False
