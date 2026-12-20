#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "$0")"
toolkit_python=.venv-linux/bin/python
if [[ ! -x "$toolkit_python" ]]; then
    python3 -c 'import sys, tkinter; assert sys.version_info >= (3, 11)'
    python3 -m venv .venv-linux
fi
if ! "$toolkit_python" -c 'import tkinter, pymupdf4llm, pyzotero, fontTools, docx, requests, ocrmypdf, pypdfium2, markdown_it, psutil' 2>/dev/null; then
    "$toolkit_python" -m pip install -r requirements.txt
fi
exec "$toolkit_python" -m zotero_pdf_toolkit "$@"
