"""DOCX extraction adapted from sum-ocr-mark."""

from pathlib import Path


def extract_docx(path: Path) -> str:
    """Word text as Markdown, walking the body so tables stay in place.

    python-docx rather than PyMuPDF: PyMuPDF can open .docx but flattens
    tables into loose lines and drops list markers, both of which matter for
    how well the model reads the document.
    """
    from docx import Document
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    doc = Document(str(path))
    out: list[str] = []
    previous = ""  # kind of the last block: "list", "table" or "text"

    def add(lines: list[str], kind: str) -> None:
        """Append a block, keeping successive list or table rows together."""
        nonlocal previous
        if out and not (kind == previous and kind in ("list", "table")):
            out.append("")
        out.extend(lines)
        previous = kind

    for child in doc.element.body.iterchildren():
        tag = child.tag.split("}")[-1]

        if tag == "p":
            paragraph = Paragraph(child, doc)
            text = paragraph.text.strip()
            if not text:
                continue
            style = (paragraph.style.name or "").lower()
            if style.startswith("heading"):
                level = style.replace("heading", "").strip()
                depth = int(level) if level.isdigit() else 1
                add(["#" * min(depth, 6) + " " + text], "text")
            elif "list bullet" in style:
                add(["- " + text], "list")
            elif "list number" in style:
                add(["1. " + text], "list")
            else:
                add([text], "text")

        elif tag == "tbl":
            table = Table(child, doc)
            rows: list[str] = []
            for i, row in enumerate(table.rows):
                cells = [c.text.strip().replace("|", r"\|") for c in row.cells]
                rows.append("| " + " | ".join(cells) + " |")
                if i == 0:
                    rows.append("| " + " | ".join("---" for _ in cells) + " |")
            add(rows, "table")

    return "\n".join(out)
