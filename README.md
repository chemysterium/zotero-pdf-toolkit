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

## Article cleanup

These settings affect extracted text and summaries. They leave the source PDF and the **Searchable PDF** workflow unchanged.

| Opening PDF pages | Effect |
| --- | --- |
| **Skip clear publisher sheets** (default) | Omit up to three consecutive publisher sheets at the beginning of a PDF from Markdown and AI input. |
| **Report and keep all pages** | Show likely publisher sheets and keep them in the text. Useful when checking a new collection. |
| **Detection off** | Skip the publisher check. |

The toolkit looks for several clues, including download notices, citation instructions, licensing text and repeated titles or DOIs. It also looks for an article opening on the next page. A download stamp alone is insufficient. Ambiguous pages stay in the document. The checks look for corrections, retractions, supplementary material and scientific content to avoid losing these pages. Unusual layouts and OCR errors can still lead to mistakes.

**Dry run** uses the current PDF text layer. The preview is provisional for scans. **Run** checks the text again after OCR. **Check uncertain covers with the OCR model** is off by default. When enabled, it sends only the uncertain candidate pages for this check to the configured OCR review server during processing, even if ordinary OCR review is off. A second reading must provide additional evidence. A failed check keeps the uncertain page.

**Compare PDF with Zotero title, authors and DOI** is enabled by default for Zotero inputs. For an attachment, the toolkit uses the parent item when available. It compares identifiers and title words against the opening text and reports author names found. These checks are advisory. A possible mismatch does not change metadata or block an export or a Zotero note. Inspect **Needs review** in a dry run before processing a new library.

**Exclude references from AI summaries only** is optional for PDF, DOCX and Markdown inputs. The toolkit looks for a bibliography heading followed by citations and preserves recognized later sections such as appendices. The full Markdown export always keeps the references.

**Mark original PDF page numbers in Markdown** adds markers such as `<!-- page 3 -->`. The YAML header keeps `pages` as the original count. It also records `original_pages`, `exported_pages`, `excluded_pages`, `ocr_pages` (retained pages read from an OCR layer), `article_start_page` when identified, and `zotero_metadata_check` when applicable. Numbers refer to the PDF file, starting at 1, regardless of printed page labels.

After conversion the activity log reports page counts, table regions, rendered Markdown tables, unrecognized characters, approximate and omitted equations and possible reading-order problems. **Needs review** shows warnings and errors with document names. Alternating column blocks are a cue for manual inspection. These counts describe the extraction and cannot establish scientific accuracy.

The YAML header also distinguishes the following results.

- `existing_ocr_pages` lists exported pages that already had an invisible text layer. `ocr_processed_pages` lists all pages sent to OCR in this run, including any covers subsequently excluded. The two lists can overlap when recognition is forced.
- `table_regions` counts regions labelled as tables by the layout engine. `markdown_tables` counts tables parsed from the finished Markdown. `tables_repaired` includes tables recovered from aligned text, so the final count can exceed the region count.
- `text_fallback_pages` and `text_fallback_reasons` identify pages where the layout conversion failed a content check. `symbol_review_pages` flags possible losses or ambiguous signs. `symbols_repaired` counts restored signs and notation fragments.

## Add a text layer to scanned PDFs

Choose **Searchable PDF (add text layer only)**. This mode uses only PDF files. It skips pages that already have text, including an existing invisible OCR layer or a short page number. Mixed documents keep their digital pages. No Markdown, summary or Zotero note is produced.

1. Choose **Save a searchable copy** to keep the original and write a separate `*.ocr.pdf` file. Local copies default to the source folder. Zotero copies default to `searchable/`. An existing copy is skipped.
2. Alternatively, choose **Update original and keep a backup**. The app asks for confirmation before processing. It creates a sibling `*.pdf.bak` backup before replacing each verified PDF. For Zotero this updates the local attachment file directly. The toolkit does not edit the Zotero database or upload a replacement attachment. An existing backup blocks replacement.
3. Set **Tesseract language** to the language of the scan, for example `eng`, `ces` or `ces+eng`. **Review OCR with a model** is optional.
4. Use **Dry run** to check the exact pages, destination and possible backup for each file. Select **Validate OCR during dry run** to test your settings on a temporary sample first.

The toolkit renders a temporary image for recognition. Tesseract supplies word positions. OCRmyPDF renders an invisible text layer, which the toolkit adds to a copy of the input PDF using an incremental update. It verifies the encoded image streams, page geometry, image placement, rendered appearance and invisible text before publishing the result. A failed check leaves the source untouched. Signed, encrypted and non-incrementally writable PDFs are rejected. Pages with no recognized words stay unchanged.

## Markdown and summaries

For these outputs, **Automatic** OCR detects missing or badly damaged text. **All pages** forces recognition on a temporary working copy. **Off** uses only the existing text. The original PDF is never replaced by these three outputs. The **Formatting** tab controls scientific notation, approximate equation transcriptions and page separators. Equations and tables in scans may need manual review.

For scientific papers, start with **Automatic** and enable original page numbers. This preserves usable digital fonts and baselines. **All pages** can lose units, indices and mathematical signs even when recognition produces no unknown characters. To retry an earlier conversion, use the original PDF and a separate output folder.

The toolkit checks each page against its visible or invisible text layer. When column positions are clear, it can recover missing cell boundaries, leave blank cells in place and keep wrapped labels or units with their headings. It also recognizes some borderless numeric tables and keeps group labels on separate rows. Markdown has no native column spans. A shared heading may appear above the first column it covers. Vertical bars in a cell such as `|ΔE|` are escaped in Markdown. Check shared headings, merged cells and irregular layouts against the PDF.

The converter uses PDF fonts and baselines to distinguish Greek letters, subscripts and superscripts within individual cells and lines. For example, a flat identifier `H2O` and a typeset formula `H₂O` can occur on the same page. It preserves combined indices such as `SO₄²⁻` and uses HTML tags when Unicode lacks the requested form. The symbol check covers Greek letters, including distinct forms such as φ and ϕ. It cannot infer an original Greek character from a similar Latin letter in a scan without supporting evidence.

The converter also checks for shared titles split between columns and captions printed beside tables. It can turn a sideways table into upright Markdown when the text has one orientation and the row labels align with the data. A diagram inside a cell may be marked **Diagram (see PDF)**. Consult the PDF for the original drawing and its bonds.

With **Automatic** OCR, the toolkit can recheck suspect cells on pages with an existing invisible text layer. For example, a letter followed by a digit in a numeric column can be an OCR error. Tesseract reads the cell locally at two resolutions, using the selected language. A correction requires a matching, high-confidence integer at both resolutions and agreement with any existing digits. The log identifies affected pages. This affects the extracted text only. **Off** disables these extra readings.

For older publisher fonts, the converter uses the font encoding and the position of each character together. This helps distinguish a literal caret from a misencoded ± and separates an ion's charge from a digit printed directly below it. Where the Markdown already contains styling or links, the converter matches the surrounding text before applying individual corrections.

If the layout engine treats an equation as a picture, the equation transcription option can retain a labelled excerpt of its text layer. Check fractions, radicals and other two-dimensional notation against the PDF. On scanned pages, the converter can keep a column misclassified as picture text alongside a table when that restores the missing content.

For an OCR reading such as `25 + 2`, the toolkit checks the printed sign before restoring ±. A digit inside a merged number can only be changed when both the original digital text and the printed sign confirm the measurement. Matching digital notation can restore flattened scripts after forced OCR. An image-only scan has no such reference. Check critical measurements even when no warning appears. These corrections apply to extracted text only.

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
python -m zotero_pdf_toolkit --directory papers --cover-pages report --dry-run
python -m zotero_pdf_toolkit --files paper.pdf --action both --cover-pages auto --page-separators --exclude-references
python -m zotero_pdf_toolkit --files paper.pdf --verify-covers --ocr-provider unsloth
python -m zotero_pdf_toolkit --zotero-item ABCD1234 --cover-pages off --no-metadata-check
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

[chemysterium](https://github.com/chemysterium) and [OpenAI Codex](https://github.com/codex), an AI coding agent, co-authored Zotero PDF Toolkit.

[NOTICE](NOTICE) describes the contributions from Zotero PDF Miner, sum-ocr-mark and Zotero Ollama Summarizer. The toolkit is distributed under the [Apache License 2.0](LICENSE).
