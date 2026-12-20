# Zotero PDF Toolkit

Process local documents and Zotero attachments on Windows or Linux. The desktop app and command line support the same four outputs.

| Output | Result |
| --- | --- |
| Searchable PDF (add text layer only) | Searchable PDF copies or verified updates to original scans |
| Full text (Markdown) | Markdown from PDF, DOCX or Markdown files |
| Summary | A Markdown summary, an HTML note on a Zotero item, or both |
| Full text and summary | The full Markdown text plus the selected summary output |

## Getting started

Install Python 3.11 or later with Tk. For OCR, install Tesseract and the language packs for your documents. The launchers create a virtual environment and install Python dependencies on first use.

**Windows** — run [Launch.cmd](Launch.cmd). The toolkit checks the system path and standard Tesseract installation folders. See [OCRmyPDF installation on Windows](https://ocrmypdf.readthedocs.io/en/latest/installation.html#native-windows).

**Linux** — on Debian or Ubuntu, run the following in a graphical session. The example installs English and Czech language packs.

```sh
sudo apt install python3 python3-venv python3-tk tesseract-ocr tesseract-ocr-eng tesseract-ocr-ces
bash ./Launch.sh
```

On the **Processing** tab, choose files, a folder, a Zotero item or collection, or the entire Zotero library. **Include subfolders** also includes nested collections. Select an output, then use **Show settings** and **Dry run** to review the plan before selecting **Run**.

## Add a text layer to scanned PDFs

Choose **Searchable PDF (add text layer only)**. This mode uses only PDF files. It skips pages that already have text, including an existing invisible OCR layer or a short page number. Mixed documents keep their digital pages. No Markdown, summary or Zotero note is produced.

1. Choose **Save a searchable copy** to keep the original and write a separate `*.ocr.pdf` file. Local copies default to the source folder. Zotero copies default to `searchable/`. An existing copy is skipped.
2. Alternatively, choose **Update original and keep a backup**. The app asks for confirmation before processing. It creates a sibling `*.pdf.bak` backup before replacing each verified PDF. For Zotero this updates the local attachment file directly. The toolkit does not edit the Zotero database or upload a replacement attachment. An existing backup blocks replacement.
3. Set **Tesseract language** to the language of the scan, for example `eng`, `ces` or `ces+eng`. **Review OCR with a model** is optional.
4. Use **Dry run** to check the exact pages, destination and possible backup for each file. Select **Validate OCR during dry run** to test your settings on a temporary sample first.

The toolkit renders a temporary image for recognition. Tesseract supplies word positions. OCRmyPDF renders an invisible text layer, which the toolkit adds to a copy of the input PDF using an incremental update. It verifies the encoded image streams, page geometry, image placement, rendered appearance and invisible text before publishing the result. A failed check leaves the source untouched. Signed, encrypted and non-incrementally writable PDFs are rejected. Pages with no recognized words stay unchanged.

## Markdown and summaries

For these outputs, **Automatic** OCR detects missing or badly damaged text. **All pages** forces recognition on a temporary working copy. **Off** uses only the existing text. The original PDF is never replaced by these three outputs. The **Formatting** tab controls scientific notation, approximate equation transcriptions and page separators. Equations and tables in scans may need manual review.

Local output names include `study.pdf.md`, `study.docx.md`, `study.extracted.md` and `study.pdf.summary.md`. A separate output folder preserves the source folder structure. Folder scans skip generated outputs. Existing Markdown files are skipped unless **Overwrite Markdown files** is selected.

For summaries, choose the server and model on the **Summary model** tab. Select a language such as `en` or `cs`, or leave `auto` to match the document. The toolkit sizes text chunks using the loaded context reported by the model server. If unavailable, it estimates 4,096 tokens. The CLI option `--chunk-chars` overrides automatic sizing. Truncated answers can trigger shorter requests or smaller chunks.

## Zotero

Start Zotero and enable communication with local applications in its advanced settings. PDF attachments must be available on this computer even when using the Web API. **Zotero storage** overrides the default storage folder. **Linked attachments** sets the base folder for relative file links.

The toolkit selects the first locally available PDF for each item. Select a PDF attachment by key to use a specific file. Markdown exports default to `markdown/` and include bibliographic metadata, the Zotero item key and a link back to Zotero.

For a child note, choose **Summary** and **HTML note in Zotero**. The output folder is disabled for notes alone. **Full text and summary** still uses a folder to save the full text. Existing nonempty AI Summary notes are skipped.

Saving notes requires the Web API. On the **Zotero** tab, enter a [Zotero API key](https://www.zotero.org/settings/keys) with write access, select the library type and click **Save credentials**. Personal library IDs can be detected from the key. Group libraries require a numeric ID. Notes use the heading `AI Summary: <article title>` and are attached to the parent item. See [Zotero Web API writes](https://www.zotero.org/support/dev/web_api/v3/write_requests).

## Local model servers

| Provider | Default URL |
| --- | --- |
| [Ollama](https://docs.ollama.com/api/chat) | `http://127.0.0.1:11434` |
| [LM Studio](https://lmstudio.ai/docs/developer/openai-compat) | `http://127.0.0.1:1234` |
| [Unsloth](https://unsloth.ai/docs) | `http://127.0.0.1:8888` |

For a server on another computer, enter its LAN address. Use **List models** to select an available model. Only use servers you trust with the document text or page images. Basic OCR and Markdown conversion work without a model server.

On the **OCR review** tab choose a vision model. The Unsloth preset is [DeepSeek-OCR-2 GGUF](https://huggingface.co/sabafallah/DeepSeek-OCR-2-GGUF). **Test OCR** sends a synthetic image containing a random number. When review is enabled, the server receives an image of each page processed by Tesseract. The toolkit compares two independent readings and accepts close corrections to uncertain words. It preserves word positions and leaves numbers, alphanumeric codes and punctuation unchanged. If review fails, the Tesseract text is retained and a review error is logged. Check important data manually.

OCR and summary models can run on separate servers. If they share a server, it must serve both models or switch between them. With Unsloth model auto-switch, the toolkit sends a short document-free request to activate an unloaded summary model before checking its context.

## Batch controls

- **Dry run** shows planned outputs, skipped items and detected errors. By default it inspects PDF text layers and may read Zotero metadata. It skips OCR and model requests. Neither preview mode writes batch outputs, updates originals or creates Zotero notes.
- **Validate OCR during dry run** starts unchecked each time you open the app. It checks all selected Tesseract language packs and runs the selected OCR workflow once on a temporary, image-only PDF. It reads a random number back from the text layer. For **Searchable PDF**, it also verifies invisible text and unchanged images. If **Review OCR with a model** is enabled, only the synthetic image goes to the review model, which must read the same number. The summary model is never contacted. A failed check is reported separately from the document counts and the preview continues. This check tests the setup and cannot predict recognition quality on individual scans.
- **Stop dry run** and **Stop processing** keep completed files and notes. An unfinished item may need another run.
- **Errors only** filters the activity log while keeping item names. Clear the filter to see progress and OCR correction counts. The progress bar counts successful, skipped and failed items. CPU usage is measured locally.

## Command line

The launchers accept the same arguments as the Python module. With the virtual environment active, try the commands below. The `--in-place` option explicitly authorizes replacement and creates a backup. The command line does not ask for a second confirmation.

```sh
python -m zotero_pdf_toolkit --files scan.pdf --action searchable --ocr-lang eng
python -m zotero_pdf_toolkit --directory scans --recursive --action searchable --in-place --dry-run
python -m zotero_pdf_toolkit --directory scans --action searchable --ocr-lang ces+eng --dry-run --validate-ocr
python -m zotero_pdf_toolkit --files scan.pdf --action searchable --in-place --ocr-review --ocr-provider unsloth
python -m zotero_pdf_toolkit --test-ocr-model --ocr-provider unsloth
python -m zotero_pdf_toolkit --directory papers --recursive -o markdown --ocr-lang ces+eng
python -m zotero_pdf_toolkit --directory papers --recursive --action both --dry-run
python -m zotero_pdf_toolkit --zotero-collection "My collection" --recursive
python -m zotero_pdf_toolkit --zotero-item ABCD1234 --action summary --summary-target zotero
python -m zotero_pdf_toolkit --files paper.pdf report.docx notes.md --action summary --provider ollama --language en
python -m zotero_pdf_toolkit --provider lmstudio --server-url http://127.0.0.1:1234 --list-models
python -m zotero_pdf_toolkit --help
```

Run `python -m unittest -v` for the regression suite. OCR integration tests require Tesseract with English data. GUI tests require Tk and a graphical session.

## Configuration and privacy

Copy [config.example.ini](config.example.ini) to `config.ini` for local settings. Environment variables such as `ZOTERO_LIBRARY_TYPE`, `ZOTERO_LIBRARY_ID`, `ZOTERO_API_KEY`, `OLLAMA_API_KEY`, `LMSTUDIO_API_KEY` and `UNSLOTH_API_KEY` take precedence.

**Save token** stores one token per provider for the specified URL. The two model tabs share this saved credential. Saving another token for the same provider replaces the previous entry. The app stores credentials unencrypted in `.model-credentials/` and `.zotero-credentials.json`. Saved preferences in `.toolkit-gui.json` can contain file paths, server addresses and Zotero selections. Keep these files private.

Before sharing code, check `git status --short` and `git diff --cached`. [Git ignore rules](https://docs.github.com/en/get-started/git-basics/ignoring-files) apply to untracked files. Remove personal data from logs and screenshots before reporting an issue.

## Credits and license

[NOTICE](NOTICE) describes the contributions from Zotero PDF Miner, sum-ocr-mark and Zotero Ollama Summarizer. The toolkit is distributed under the [Apache License 2.0](LICENSE).
