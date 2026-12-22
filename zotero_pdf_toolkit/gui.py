"""Tkinter desktop interface for Windows and Linux."""

import os
import signal
import subprocess
import sys
import tkinter as tk
from pathlib import Path
from queue import Empty, Queue
from threading import Thread
from tkinter import filedialog, messagebox, ttk

from . import gui_style as theme
from .hardware import cpu_usage
from .progress import read_progress
from .settings import (
    DEFAULT_URLS, delete_model_credential, load_gui_settings, model_api_key, model_name,
    normalize_server_url, ocr_model_name, ocr_server_url, read_model_credential,
    save_gui_settings, save_model_credential, save_zotero_credentials,
    server_url, setting, zotero_credentials,
)

SOURCES = {
    "Local files": "--files",
    "Folder": "--directory",
    "Zotero item": "--zotero-item",
    "Zotero collection": "--zotero-collection",
    "Entire Zotero library": "--zotero-all",
}
ACTIONS = {"Full text (Markdown)": "markdown", "Summary": "summary", "Full text and summary": "both",
           "Searchable PDF (add text layer only)": "searchable"}
PDF_TARGETS = {"Save a searchable copy": "copy", "Update original and keep a backup": "in-place"}
SUMMARY_TARGETS = {
    "Markdown file": "markdown",
    "HTML note in Zotero": "zotero",
    "Markdown file and Zotero note": "both",
}
OCR_MODES = {"Automatic": "auto", "All pages": "force", "Off": "off"}
COVER_MODES = {"Skip clear publisher sheets": "auto", "Report and keep all pages": "report",
               "Detection off": "off"}
ZOTERO_LIBRARIES = {"Personal": "user", "Group": "group"}
SUMMARY_STYLES = {"Research paper": "paper", "General document": "general"}
PREFERENCE_OPTIONS = {
    "source": SOURCES, "action": ACTIONS, "summary_target": SUMMARY_TARGETS,
    "ocr_mode": OCR_MODES, "provider": DEFAULT_URLS, "style": SUMMARY_STYLES,
    "scripts": ("unicode", "html"), "ocr_provider": DEFAULT_URLS, "pdf_target": PDF_TARGETS,
    "cover_mode": COVER_MODES,
}
# Migrate labels saved by the Czech interface. New preferences use stable IDs.
LEGACY_CHOICES = {
    "source": ("Soubory PDF, DOCX nebo Markdown", "Adresář", "Položka Zotera", "Kolekce Zotera", "Celá knihovna Zotera"),
    "action": ("Plný text do Markdownu", "Shrnutí", "Plný text a shrnutí"),
    "summary_target": ("Markdownový soubor", "HTML poznámka v Zotero", "Markdownový soubor i poznámka v Zotero"),
    "ocr_mode": ("Automaticky", "Všechny strany", "Vypnuto"),
    "style": ("Odborný článek", "Obecný dokument"),
}
PREFERENCE_FIELDS = (*PREFERENCE_OPTIONS, "source_text", "output", "recursive", "force",
                     "ocr_lang", "url", "model", "language", "web", "storage", "linked", "equations", "separators",
                     "errors_only", "ocr_review", "ocr_url", "ocr_model", "check_metadata",
                     "verify_covers", "exclude_references", "review_only")


class ToolkitWindow:
    def __init__(self, root: tk.Tk):
        self.root = root
        root.title("Zotero PDF Toolkit")
        self.ui = ui = theme.Appearance(root)
        px = ui.px
        width = min(px(980), root.winfo_screenwidth() - 24)
        height = min(px(760), root.winfo_screenheight() - 86)
        root.geometry(f"{width}x{height}")
        root.minsize(min(px(740), width), min(px(600), height))
        root.protocol("WM_DELETE_WINDOW", self.close)

        self.source = tk.StringVar(value=next(iter(SOURCES)))
        self.source_text = tk.StringVar()
        self.files: tuple[str, ...] = ()
        self.action = tk.StringVar(value=next(iter(ACTIONS)))
        self.summary_target = tk.StringVar(value=next(iter(SUMMARY_TARGETS)))
        self.pdf_target = tk.StringVar(value=next(iter(PDF_TARGETS)))
        self.output = tk.StringVar()
        self.recursive = tk.BooleanVar()
        self.force = tk.BooleanVar()
        self.ocr_mode = tk.StringVar(value=next(iter(OCR_MODES)))
        self.missing_only = tk.StringVar(value="Pages without text only")
        self.ocr_lang = tk.StringVar(value=setting("ocr", "ocr_lang", "eng"))
        self.ocr_review = tk.BooleanVar()
        # Always start with a read-only preview that makes no model requests.
        self.validate_ocr = tk.BooleanVar(value=False)
        ocr_provider = setting("ocr", "ocr_provider", "unsloth")
        self.ocr_provider = tk.StringVar(value=ocr_provider if ocr_provider in DEFAULT_URLS else "unsloth")
        self.ocr_url = tk.StringVar()
        self.ocr_model = tk.StringVar()
        self.ocr_token = tk.StringVar()
        self.ocr_token_status = tk.StringVar()
        provider = setting("models", "model_provider", "ollama")
        self.provider = tk.StringVar(value=provider if provider in DEFAULT_URLS else "ollama")
        self.url = tk.StringVar()
        self.model = tk.StringVar()
        self.token = tk.StringVar()
        self.token_status = tk.StringVar()
        self.language = tk.StringVar(value="auto")
        self.style = tk.StringVar(value="Research paper")
        self.web = tk.BooleanVar()
        self.zotero_library = tk.StringVar(value="Personal")
        self.zotero_id = tk.StringVar()
        self.zotero_api_key = tk.StringVar()
        self.zotero_status = tk.StringVar()
        self.storage = tk.StringVar(value=setting("zotero", "zotero_storage_dir"))
        self.linked = tk.StringVar(value=setting("zotero", "zotero_linked_attachment_base_dir"))
        self.scripts = tk.StringVar(value="unicode")
        self.equations = tk.BooleanVar(value=True)
        self.separators = tk.BooleanVar(value=True)
        self.cover_mode = tk.StringVar(value=next(iter(COVER_MODES)))
        self.verify_covers = tk.BooleanVar()
        self.check_metadata = tk.BooleanVar(value=True)
        self.exclude_references = tk.BooleanVar()
        self.status = tk.StringVar(value="Ready")
        self.progress_text = tk.StringVar(value="Batch progress: —")
        self.cpu_text = tk.StringVar(value="Local CPU: —")
        self.errors_only = tk.BooleanVar()
        self.review_only = tk.BooleanVar()
        self.log_item = ""
        self.log_error_details = False
        self.job_has_errors = False
        self.events = Queue()
        self.busy = False
        self.process = None
        self.windows_job = None
        self.stop_requested = False
        self.measure_active = False

        layout = ttk.Frame(root, style="Base.TFrame", padding=(px(20), 0, px(20), px(18)))
        layout.pack(fill="both", expand=True)
        layout.columnconfigure(0, weight=1)
        layout.rowconfigure(3, weight=1, minsize=px(138))
        self.header = ttk.Frame(layout, style="Base.TFrame", padding=(0, px(14)))
        self.header.grid(row=0, column=0, sticky="ew")
        ttk.Label(self.header, image=ui.logo, style="Title.TLabel").pack(side="left")
        ttk.Label(self.header, text="Zotero PDF Toolkit", style="Title.TLabel").pack(side="left", padx=px(11))
        self.status_label = ttk.Label(self.header, textvariable=self.status, style="Ready.TLabel")
        self.status_label.pack(side="right")
        self.status.trace_add("write", self.status_changed)
        ttk.Label(self.header, textvariable=self.cpu_text, style="CPU.TLabel").pack(side="right", padx=(5, px(20)))
        ttk.Label(self.header, image=ui.icon("cpu", 18, theme.MUTED), style="CPU.TLabel").pack(side="right")

        self.panel = ttk.Frame(layout, style="Card.TFrame", padding=(px(10), px(9)))
        self.panel.grid(row=1, column=0, sticky="nsew")
        self.notebook = notebook = ttk.Notebook(self.panel)
        notebook.pack(fill="both", expand=True)
        self.processing_tab = theme.FormPage(notebook, "Processing", ui)
        self.cleanup_tab = theme.FormPage(notebook, "Article cleanup", ui)
        self.review_tab = theme.FormPage(notebook, "OCR review", ui)
        self.model_tab = theme.FormPage(notebook, "Summary model", ui)
        self.zotero_tab = theme.FormPage(notebook, "Zotero", ui)
        self.formatting_tab = theme.FormPage(notebook, "Formatting", ui)
        job = self.processing_tab.body
        cleanup, review = self.cleanup_tab.body, self.review_tab.body
        model, zotero, formatting = self.model_tab.body, self.zotero_tab.body, self.formatting_tab.body
        notebook.enable_traversal()
        for event in ("<FocusIn>", *theme.FormPage.WHEEL_EVENTS):
            root.bind(event, theme.FormPage.handle_event, add=True)

        for row in (2, 7):
            ttk.Frame(job, style="Rule.TFrame", height=1).grid(
                row=row, column=0, columnspan=3, sticky="ew", pady=px(9),
            )
        self.choice(job, 0, "Source", self.source, SOURCES, self.source_changed, icon="folder")
        self.recursive_button = ttk.Checkbutton(job, text="Include subfolders", variable=self.recursive)
        self.recursive_button.grid(row=0, column=2, sticky="w")
        ttk.Label(job, text="Selection").grid(row=1, column=0, sticky="w", padx=(px(27), 0))
        self.source_entry = ttk.Entry(job, textvariable=self.source_text)
        self.source_entry.grid(row=1, column=1, sticky="ew", padx=8, pady=4)
        self.source_button = ttk.Button(job, text="Browse…", command=self.choose_source)
        self.source_button.grid(row=1, column=2, sticky="ew", pady=4)

        self.choice(job, 3, "Output", self.action, ACTIONS, self.summary_changed, icon="file")
        self.force_button = ttk.Checkbutton(job, text="Overwrite Markdown files", variable=self.force)
        self.force_button.grid(row=3, column=2, sticky="w")
        self.summary_target_box = self.choice(
            job, 4, "Save summary as", self.summary_target, SUMMARY_TARGETS, self.summary_changed,
        )
        self.pdf_target_box = self.choice(
            job, 4, "PDF destination", self.pdf_target, PDF_TARGETS, self.summary_changed,
        )
        self.pdf_hint = ttk.Label(job, style="Hint.TLabel")
        self.pdf_hint.grid(row=4, column=2, sticky="w")
        self.note_hint = ttk.Label(job, text="AI Summary note\non the Zotero item", style="Hint.TLabel")
        self.note_hint.grid(row=4, column=2, sticky="w")
        self.output_controls = self.entry(job, 5, "Output folder", self.output, directory=True)
        self.source_hint = theme.EntryHint(self.source_entry, self.source_text, px(10), self.source_button.invoke)
        self.output_hint = theme.EntryHint(self.output_controls[1], self.output, px(10))
        self.ocr_mode_box = self.choice(job, 8, "PDF OCR", self.ocr_mode, OCR_MODES, icon="scan")
        self.review_switch = ttk.Checkbutton(job, text="Review OCR with a model", variable=self.ocr_review)
        self.review_switch.grid(row=8, column=2, sticky="w")
        self.language_controls = self.entry(job, 9, "Tesseract language", self.ocr_lang)
        for label in (self.summary_target_box.caption, self.pdf_target_box.caption,
                      self.output_controls[0], self.language_controls[0]):
            label.grid_configure(padx=(px(27), 0))
        self.lang_hint = ttk.Label(job, text="e.g. eng or ces+eng", style="Hint.TLabel")
        self.lang_hint.grid(row=9, column=2, sticky="w", padx=3)
        self.force_ocr_hint = ttk.Label(
            job, text="All pages can lose ±, units and indices. Automatic keeps usable PDF text.",
            style="Warning.TLabel", wraplength=px(460),
        )

        self.review_option = ttk.Checkbutton(
            review, text="Check Tesseract words against the page image", variable=self.ocr_review,
        )
        self.review_option.grid(row=0, column=1, columnspan=2, sticky="w", padx=8, pady=4)
        self.choice(review, 1, "OCR provider", self.ocr_provider, DEFAULT_URLS, self.ocr_provider_changed, icon="scan")
        self.entry(review, 2, "Server URL", self.ocr_url)
        ttk.Label(review, text="OCR model").grid(row=3, column=0, sticky="w")
        self.ocr_model_box = ttk.Combobox(review, textvariable=self.ocr_model)
        self.ocr_model_box.grid(row=3, column=1, sticky="ew", padx=8, pady=4)
        ttk.Button(review, text="List models", command=self.list_ocr_models).grid(row=3, column=2, sticky="ew")
        ttk.Label(review, text="API token").grid(row=4, column=0, sticky="w")
        ttk.Entry(review, textvariable=self.ocr_token, show="*").grid(row=4, column=1, sticky="ew", padx=8, pady=4)
        ttk.Button(review, text="Save token", command=lambda: self.save_token(ocr=True)).grid(
            row=4, column=2, sticky="ew",
        )
        ttk.Label(review, style="Hint.TLabel", textvariable=self.ocr_token_status).grid(
            row=5, column=1, sticky="w", padx=8, pady=4)
        ttk.Button(review, text="Test OCR", command=self.test_ocr_model).grid(row=5, column=2, sticky="ew")
        ttk.Label(review, style="Hint.TLabel", text="Tokens are shared with the Summary model tab and stored unencrypted.").grid(
            row=6, column=1, columnspan=2, sticky="w", padx=8, pady=4,
        )
        ttk.Label(review, style="Hint.TLabel", text="OCR review sends page images to this server. Optional cover checks use it too.\n"
                               "Test OCR sends a synthetic image with a random number.").grid(
            row=7, column=1, columnspan=2, sticky="w", padx=8, pady=4,
        )

        self.choice(model, 0, "Summary provider", self.provider, DEFAULT_URLS, self.provider_changed, icon="cpu")
        self.entry(model, 1, "Server URL", self.url)
        ttk.Label(model, text="Model").grid(row=2, column=0, sticky="w")
        self.model_box = ttk.Combobox(model, textvariable=self.model)
        self.model_box.grid(row=2, column=1, sticky="ew", padx=8, pady=4)
        ttk.Button(model, text="List models", command=self.list_models).grid(row=2, column=2, sticky="ew", pady=4)
        self.entry(model, 3, "Summary language", self.language)
        ttk.Label(model, text="e.g. auto, en or cs", style="Hint.TLabel").grid(row=3, column=2, sticky="w")
        self.choice(model, 4, "Summary style", self.style, SUMMARY_STYLES)
        ttk.Label(model, text="API token").grid(row=5, column=0, sticky="w")
        self.token_entry = ttk.Entry(model, textvariable=self.token, show="*")
        self.token_entry.grid(row=5, column=1, sticky="ew", padx=8, pady=4)
        ttk.Button(model, text="Save token", command=self.save_token).grid(
            row=5, column=2, sticky="ew", pady=4,
        )
        ttk.Label(model, style="Hint.TLabel", textvariable=self.token_status).grid(
            row=6, column=1, sticky="w", padx=8, pady=4,
        )
        self.delete_token_button = ttk.Button(model, text="Remove token", command=self.delete_token)
        self.delete_token_button.grid(row=6, column=2, sticky="ew", pady=4)
        ttk.Label(model, style="Hint.TLabel", text="Tokens are stored in a local file without encryption.").grid(
            row=7, column=1, columnspan=2, sticky="w", padx=8, pady=4,
        )

        self.web_switch = ttk.Checkbutton(zotero, text="Use the Zotero Web API", variable=self.web)
        self.web_switch.grid(row=0, column=1, sticky="w", padx=8, pady=4)
        self.web_required = tk.BooleanVar(value=True)
        self.choice(zotero, 1, "Library type", self.zotero_library, ZOTERO_LIBRARIES, icon="folder")
        self.entry(zotero, 2, "Library ID", self.zotero_id)
        ttk.Label(zotero, style="Hint.TLabel", text="Optional for personal libraries").grid(row=2, column=2, sticky="w")
        ttk.Label(zotero, text="Zotero API key").grid(row=3, column=0, sticky="w")
        self.zotero_key_entry = ttk.Entry(zotero, textvariable=self.zotero_api_key, show="*")
        self.zotero_key_entry.grid(row=3, column=1, sticky="ew", padx=8, pady=4)
        ttk.Button(zotero, text="Save credentials", command=self.save_zotero_access).grid(
            row=3, column=2, sticky="ew", pady=4,
        )
        ttk.Label(zotero, style="Hint.TLabel", textvariable=self.zotero_status).grid(
            row=4, column=1, sticky="w", padx=8, pady=4)
        self.entry(zotero, 5, "Zotero storage", self.storage, directory=True)
        self.entry(zotero, 6, "Linked attachments", self.linked, directory=True)

        self.cover_box = self.choice(cleanup, 0, "Opening PDF pages", self.cover_mode, COVER_MODES, icon="file")
        ttk.Label(cleanup, style="Hint.TLabel", text="Check up to three leading sheets. Uncertain pages stay in the text.\n"
                  "These settings do not change the PDF.", wraplength=px(450)).grid(
            row=1, column=1, sticky="w", padx=8, pady=(0, 8))
        self.cover_switch = ttk.Checkbutton(cleanup, text="Check uncertain covers with the OCR model",
                                             variable=self.verify_covers)
        self.cover_switch.grid(row=2, column=1, sticky="w", padx=8, pady=4)
        ttk.Label(cleanup, style="Hint.TLabel", text="Sends those page images to the OCR review server during Run only.",
                  wraplength=px(450)).grid(row=3, column=1, sticky="w", padx=8, pady=(0, 8))
        ttk.Label(cleanup, text="Article content", style="Heading.TLabel").grid(row=4, column=0, sticky="w")
        self.metadata_switch = ttk.Checkbutton(cleanup, text="Compare PDF with Zotero title, authors and DOI",
                                               variable=self.check_metadata)
        self.metadata_switch.grid(row=4, column=1, sticky="w", padx=8, pady=4)
        self.references_switch = ttk.Checkbutton(cleanup, text="Exclude references from AI summaries only",
                                                 variable=self.exclude_references)
        self.references_switch.grid(row=5, column=1, sticky="w", padx=8, pady=4)
        self.page_switch = ttk.Checkbutton(cleanup, text="Mark original PDF page numbers in Markdown",
                                           variable=self.separators)
        self.page_switch.grid(row=6, column=1, sticky="w", padx=8, pady=4)

        self.choice(formatting, 0, "Superscripts and subscripts", self.scripts, ("unicode", "html"), icon="file")
        ttk.Checkbutton(formatting, text="Include approximate equation transcriptions", variable=self.equations).grid(
            row=1, column=1, columnspan=2, sticky="w", padx=8, pady=4,
        )
        ttk.Frame(formatting, style="Rule.TFrame", height=1).grid(
            row=2, column=0, columnspan=3, sticky="ew", pady=px(16))
        ttk.Label(formatting, text="Markdown preview", style="Heading.TLabel").grid(row=3, column=0, sticky="nw")
        self.script_sample = ttk.Label(formatting, font=ui.fixed, foreground=theme.TEAL, background=theme.HOVER,
                                       padding=px(14), justify="left")
        self.script_sample.grid(row=3, column=1, sticky="ew", padx=8)
        self.scripts.trace_add("write", self.preview_format)
        self.preview_format()
        for page in notebook.winfo_children():
            page.bind_pickers()

        controls = ttk.Frame(layout, style="Base.TFrame", padding=(0, px(13)))
        controls.grid(row=2, column=0, sticky="ew")
        controls.columnconfigure(1, weight=1)
        self.config_button = ttk.Button(controls, text="Show settings", command=self.show_configuration,
                                        style="Quiet.TButton", image=ui.icon("settings"), compound="left")
        self.validation_switch = ttk.Checkbutton(
            controls, text="Validate OCR during dry run", style="Base.TCheckbutton", variable=self.validate_ocr,
        )
        self.preview_button = ttk.Button(controls, text="Dry run", command=lambda: self.run(dry_run=True),
                                         image=ui.icon("preview", 17, theme.TEAL), compound="left",
                                         style="Action.TButton")
        self.stop_button = ttk.Button(controls, text="Stop", command=self.stop_job, state="disabled",
                                      image=ui.icon("stop", 14, theme.DISABLED), compound="left", style="Stop.TButton")
        self.run_button = ttk.Button(controls, text="Run", command=self.run, style="Run.TButton",
                                     image=ui.icon("run", 16, theme.PAPER), compound="left")
        self.config_button.grid(row=0, column=0, sticky="w")
        self.validation_switch.grid(row=0, column=1, sticky="e", padx=px(10))
        self.preview_button.grid(row=0, column=2, sticky="e", padx=(0, px(10)))
        self.stop_button.grid(row=0, column=3, sticky="e", padx=(0, px(10)))
        self.run_button.grid(row=0, column=4, sticky="ew", ipadx=px(14))
        controls.bind("<Configure>", self.fit_controls)

        log_frame = ttk.Frame(layout, style="Card.TFrame", padding=(px(17), px(11), px(17), px(10)))
        log_frame.grid(row=3, column=0, sticky="nsew")
        log_frame.columnconfigure(1, weight=1)
        log_frame.rowconfigure(2, weight=1)
        ttk.Label(log_frame, text="Activity", image=ui.icon("activity", 18, theme.TEAL),
                  style="Heading.TLabel", compound="left").grid(row=0, column=0, sticky="w")
        self.progress_label = ttk.Label(log_frame, textvariable=self.progress_text,
                                        style="Hint.TLabel", width=1)
        self.progress_label.grid(row=0, column=1, sticky="ew", padx=px(16))
        ttk.Checkbutton(log_frame, text="Needs review", variable=self.review_only,
                        command=lambda: self.apply_log_filter("review")).grid(row=0, column=2)
        ttk.Checkbutton(log_frame, text="Errors only", variable=self.errors_only,
                        command=lambda: self.apply_log_filter("errors")).grid(row=0, column=3, padx=(px(12), 0))
        self.progress_bar = ttk.Progressbar(log_frame, maximum=1)
        self.progress_bar.grid(row=1, column=0, columnspan=4, sticky="ew", pady=(px(9), px(5)))
        body = ttk.Frame(log_frame)
        body.grid(row=2, column=0, columnspan=4, sticky="nsew")
        self.log_box = tk.Text(body, height=1, width=1, wrap="word", state="disabled", padx=2, pady=4,
                               background=theme.PAPER, foreground=theme.TEXT, selectbackground=theme.TEAL,
                               selectforeground=theme.PAPER, font=ui.fixed, borderwidth=0, highlightthickness=0,
                               spacing1=1, spacing3=2)
        self.log_scroll = ttk.Scrollbar(body, orient="vertical", command=self.log_box.yview)
        self.log_box.configure(yscrollcommand=self.scroll_log)
        self.log_box.pack(side="left", fill="both", expand=True)
        self.log_box.tag_configure("review", foreground=theme.AMBER, background="#fff6e3")
        self.log_box.tag_configure("error", foreground=theme.RED, background="#fff0f1")
        for tag in ("error-context", "review-context"):
            self.log_box.tag_configure(tag, foreground=theme.INK, font=ui.strong)
        self.empty_log = ttk.Frame(body)
        ttk.Label(self.empty_log, text="No activity yet", style="Heading.TLabel").pack()
        ttk.Label(self.empty_log, text="Choose Dry run to preview files and outputs.",
                  style="Hint.TLabel").pack(pady=(3, 0))
        self.empty_log.place(relx=.5, rely=.5, anchor="center")
        layout.bind("<Configure>", self.fit_panel)
        self.panel.bind("<Configure>", self.fit_panel)
        self.restore_preferences()
        self.apply_log_filter()
        self.refresh_zotero_access()
        self.url.trace_add("write", self.refresh_token_status)
        self.ocr_url.trace_add("write", self.refresh_token_status)
        self.ocr_mode.trace_add("write", self.ocr_mode_changed)
        self.cover_mode.trace_add("write", self.ocr_mode_changed)
        self.ocr_mode_changed()
        self.poll_timer = root.after(100, self.poll)
        cpu_usage()
        self.measure_timer = root.after(400, self.measure_utilization)

    def scroll_log(self, first, last):
        if float(first) <= 0 and float(last) >= 1:
            self.log_scroll.pack_forget()
        else:
            self.log_scroll.pack(side="right", fill="y", before=self.log_box)
        self.log_scroll.set(first, last)

    def fit_controls(self, event):
        compact = event.width < self.ui.px(790)
        for button in (self.config_button, self.preview_button, self.run_button):
            button.configure(compound="text" if compact else "left")
        self.run_button.grid_configure(ipadx=self.ui.px(4 if compact else 14))

    def fit_panel(self, _event=None):
        """On short screens let the settings scroll first, leaving room for the log."""
        layout = self.panel.master
        small = layout.winfo_reqheight() > layout.winfo_height()
        layout.rowconfigure(1, weight=int(small))

    def status_changed(self, *_):
        status = self.status.get().lower()
        if "error" in status or "cannot" in status:
            style = "Error"
        elif "stop" in status:
            style = "Stopped"
        else:
            style = "Busy" if self.busy else "Ready"
        self.status_label.configure(style=style + ".TLabel")

    def preview_format(self, *_):
        from .miner.sciformat import convert_scripts

        sample = "H<sub>2</sub>O\n1.5 Ω cm<sup>2</sup>\n10<sup>−3</sup> mol/L"
        self.script_sample.configure(text=convert_scripts(sample, self.scripts.get()))

    def choice(self, parent, row, label, variable, values, callback=None, *, icon=None):
        box = ttk.Combobox(parent, textvariable=variable, values=list(values), state="readonly")
        if icon:
            box.caption = ttk.Label(parent, text=label, image=self.ui.icon(icon, 19, theme.TEAL),
                                    compound="left", style="Heading.TLabel")
        else:
            box.caption = ttk.Label(parent, text=label)
        box.caption.grid(row=row, column=0, sticky="w", pady=4)
        box.grid(row=row, column=1, sticky="ew", padx=8, pady=4)
        if callback:
            box.bind("<<ComboboxSelected>>", callback)
        return box

    def entry(self, parent, row, label, variable, directory=False):
        caption = ttk.Label(parent, text=label)
        caption.grid(row=row, column=0, sticky="w", pady=4)
        field = ttk.Entry(parent, textvariable=variable)
        field.grid(row=row, column=1, sticky="ew", padx=8, pady=4)
        if directory:
            browse = ttk.Button(parent, text="Browse…", command=lambda: self.choose_directory(variable))
            browse.grid(row=row, column=2, sticky="ew", pady=4)
            return caption, field, browse
        return caption, field

    def choose_directory(self, variable):
        chosen = filedialog.askdirectory(parent=self.root)
        if chosen:
            variable.set(os.path.normpath(chosen))

    def source_changed(self, _event=None, *, reset=True):
        source = SOURCES[self.source.get()]
        if reset:
            self.source_text.set("")
            self.files = ()
        self.source_entry.configure(state=(
            "readonly" if source == "--files" else "disabled" if source == "--zotero-all" else "normal"
        ))
        self.source_button.configure(
            text="List collections…" if source == "--zotero-collection" else "Browse…",
            state="disabled" if source in ("--zotero-item", "--zotero-all") else "normal",
        )
        self.recursive_button.configure(state="normal" if source in ("--directory", "--zotero-collection") else "disabled")
        self.summary_changed()

    def summary_changed(self, _event=None):
        zotero = SOURCES[self.source.get()].startswith("--zotero")
        summary = ACTIONS[self.action.get()] in ("summary", "both")
        pdf = self.searchable()
        if not zotero:
            self.summary_target.set(next(iter(SUMMARY_TARGETS)))
        self.summary_target_box.configure(state="readonly" if zotero and summary else "disabled")
        for box, visible in ((self.summary_target_box, summary), (self.pdf_target_box, pdf)):
            for widget in (box, box.caption):
                if visible:
                    widget.grid()
                else:
                    widget.grid_remove()
        if pdf:
            self.pdf_hint.configure(text="Backup: *.pdf.bak" if self.in_place() else "New file: *.ocr.pdf")
            self.pdf_hint.grid()
        else:
            self.pdf_hint.grid_remove()
        if self.writes_notes():
            self.note_hint.grid()
        else:
            self.note_hint.grid_remove()
        self.web_switch.configure(
            variable=self.web_required if self.writes_notes() else self.web,
            state="disabled" if self.writes_notes() else "normal",
            text="Web API required for notes" if self.writes_notes() else "Use the Zotero Web API",
        )
        state = "normal" if self.writes_files() else "disabled"
        for control in self.output_controls:
            control.configure(state=state)
        self.source_hint.show({
            "--files": "Select PDF files" if pdf else "Select PDF, DOCX or Markdown files",
            "--directory": "Select a folder",
            "--zotero-item": "Enter an item key or title",
            "--zotero-collection": "Enter a collection name or key",
        }.get(SOURCES[self.source.get()], ""))
        self.output_hint.show("Default output folder" if zotero else "Next to the source files")
        self.force_button.configure(state="disabled" if pdf else state)
        if pdf:
            self.force_button.grid_remove()
        else:
            self.force_button.grid()
        self.notebook.tab(self.model_tab, state="normal" if summary else "disabled")
        self.notebook.tab(self.formatting_tab, state="disabled" if pdf else "normal")
        self.notebook.tab(self.zotero_tab, state="normal" if zotero else "disabled")
        self.ocr_mode_changed()

    def searchable(self):
        return ACTIONS[self.action.get()] == "searchable"

    def in_place(self):
        return self.searchable() and PDF_TARGETS[self.pdf_target.get()] == "in-place"

    def writes_notes(self):
        return (
            SOURCES[self.source.get()].startswith("--zotero")
            and ACTIONS[self.action.get()] in ("summary", "both")
            and SUMMARY_TARGETS[self.summary_target.get()] != "markdown"
        )

    def writes_files(self):
        return not self.in_place() and not (
            self.writes_notes()
            and ACTIONS[self.action.get()] == "summary"
            and SUMMARY_TARGETS[self.summary_target.get()] == "zotero"
        )

    def provider_changed(self, _event=None):
        provider = self.provider.get()
        try:
            url = server_url(provider)
        except (OSError, ValueError):
            url = setting(provider, f"{provider}_url", DEFAULT_URLS[provider])
        self.url.set(url)
        self.model.set(model_name(provider))
        self.model_box.configure(values=())
        self.token.set("")
        self.refresh_token_status()

    def has_pdf_input(self):
        return (SOURCES[self.source.get()] != "--files" or not self.files
                or any(Path(path).suffix.lower() == ".pdf" for path in self.files))

    def effective_ocr(self):
        if self.searchable():
            return "auto"
        return OCR_MODES[self.ocr_mode.get()] if self.has_pdf_input() else "off"

    def ocr_mode_changed(self, *_):
        self.ocr_mode_box.configure(
            textvariable=self.missing_only if self.searchable() else self.ocr_mode,
            state="readonly" if self.has_pdf_input() and not self.searchable() else "disabled",
        )
        state = "disabled" if self.effective_ocr() == "off" else "normal"
        if self.effective_ocr() == "force":
            self.force_ocr_hint.grid(row=10, column=1, columnspan=2, sticky="w", padx=8, pady=(4, 0))
        else:
            self.force_ocr_hint.grid_remove()
        for control in (self.review_switch, self.review_option, *self.language_controls, self.lang_hint):
            control.configure(state=state)
        self.validation_switch.configure(state="normal" if not self.busy and self.can_validate_ocr() else "disabled")
        self.notebook.tab(self.review_tab, state=state)
        pdf = self.has_pdf_input() and not self.searchable()
        summary = ACTIONS[self.action.get()] in ("summary", "both")
        from_zotero = SOURCES[self.source.get()].startswith("--zotero")
        self.notebook.tab(self.cleanup_tab, state="normal" if pdf or summary else "disabled")
        self.cover_box.configure(state="readonly" if pdf else "disabled")
        self.cover_switch.configure(state="normal" if self.can_verify_covers() else "disabled")
        self.metadata_switch.configure(state="normal" if pdf and from_zotero else "disabled")
        self.references_switch.configure(state="normal" if summary else "disabled")
        self.page_switch.configure(state="normal" if pdf and ACTIONS[self.action.get()] != "summary" else "disabled")

    def can_verify_covers(self):
        return (not self.searchable() and self.effective_ocr() != "off"
                and COVER_MODES[self.cover_mode.get()] != "off")

    def can_validate_ocr(self):
        return self.has_pdf_input() and self.effective_ocr() != "off"

    def reviews_ocr(self):
        return self.effective_ocr() != "off" and self.ocr_review.get()

    def ocr_provider_changed(self, _event=None):
        provider = self.ocr_provider.get()
        try:
            url = ocr_server_url(provider)
        except (OSError, ValueError):
            url = DEFAULT_URLS[provider]
        self.ocr_url.set(url)
        self.ocr_model.set(ocr_model_name(provider))
        self.ocr_model_box.configure(values=())
        self.ocr_token.set("")
        self.refresh_token_status()

    def restore_preferences(self):
        try:
            saved = load_gui_settings()
        except (OSError, ValueError):
            saved = {}
            self.append("Could not load previous settings.\n")
        for name in ("provider", "ocr_provider"):
            if isinstance(saved.get(name), str) and saved[name] in DEFAULT_URLS:
                getattr(self, name).set(saved[name])
        self.provider_changed()
        self.ocr_provider_changed()
        for name in PREFERENCE_FIELDS:
            variable = getattr(self, name)
            value = saved.get(name)
            if type(value) is not type(variable.get()):
                continue
            if name in PREFERENCE_OPTIONS:
                options = PREFERENCE_OPTIONS[name]
                if name in LEGACY_CHOICES and value in LEGACY_CHOICES[name]:
                    value = list(options)[LEGACY_CHOICES[name].index(value)]
                elif name in LEGACY_CHOICES or name in ("pdf_target", "cover_mode"):
                    value = next((label for label, key in options.items() if key == value), value)
                if value not in options:
                    continue
            variable.set(value)
        if self.source.get() == next(iter(SOURCES)):
            files = saved.get("files", [])
            if isinstance(files, list):
                self.files = tuple(path for path in files if isinstance(path, str) and path)
            self.source_text.set(", ".join(Path(path).name for path in self.files))
        self.source_changed(reset=False)
        self.refresh_token_status()

    def remember_preferences(self):
        values = {name: getattr(self, name).get() for name in PREFERENCE_FIELDS}
        for name in (*LEGACY_CHOICES, "pdf_target", "cover_mode"):
            values[name] = PREFERENCE_OPTIONS[name][values[name]]
        values["files"] = list(self.files)
        for name in ("url", "ocr_url"):
            try:
                normalize_server_url(values[name])
            except ValueError:
                values.pop(name)
        try:
            save_gui_settings(values)
        except OSError:
            return False
        return True

    def refresh_token_status(self, *_):
        self.token_status.set(self.token_info(self.provider.get(), self.url.get(), self.delete_token_button))
        self.ocr_token_status.set(self.token_info(self.ocr_provider.get(), self.ocr_url.get()))

    @staticmethod
    def token_info(provider, url, delete_button=None):
        try:
            credential = read_model_credential(provider)
        except (OSError, ValueError):
            return "Could not read the saved token."
        if delete_button:
            delete_button.configure(state="normal" if credential else "disabled")
        key = f"{provider}_api_key"
        if os.environ.get(key.upper()):
            return "Using the token from the environment."
        if credential:
            try:
                active = normalize_server_url(credential[0]) == normalize_server_url(url)
            except ValueError:
                active = False
            return "Token saved for this URL." if active else "Token saved for a different URL."
        return "Using the token from config.ini." if setting(provider, key) else "No token configured."

    def save_token(self, *, ocr=False):
        provider, url, token = ((self.ocr_provider, self.ocr_url, self.ocr_token) if ocr
                                else (self.provider, self.url, self.token))
        try:
            save_model_credential(provider.get(), url.get(), token.get())
        except ValueError as exc:
            messagebox.showerror("Could not save token", str(exc), parent=self.root)
            return
        except OSError:
            messagebox.showerror("Could not save token", "Check the permissions on the application folder.", parent=self.root)
            return
        token.set("")
        self.refresh_token_status()

    def delete_token(self):
        provider = self.provider.get()
        if not messagebox.askyesno("Remove token", f"Remove the saved token for {provider}?", parent=self.root):
            return
        try:
            delete_model_credential(provider)
        except OSError:
            messagebox.showerror("Could not remove token", "Check the permissions on the application folder.", parent=self.root)
            return
        self.token.set("")
        self.refresh_token_status()

    def refresh_zotero_access(self):
        try:
            library_type, library_id, api_key = zotero_credentials()
        except (OSError, ValueError):
            self.zotero_status.set("Cannot read credentials. Enter and save them again.")
            return
        self.zotero_library.set("Group" if library_type == "group" else "Personal")
        self.zotero_id.set(library_id if library_id != "0" else "")
        self.zotero_api_key.set("")
        if os.environ.get("ZOTERO_API_KEY"):
            self.zotero_status.set("Using the API key from the environment.")
        elif api_key:
            self.zotero_status.set("API key configured.")
        else:
            self.zotero_status.set("No API key configured.")

    def save_zotero_access(self):
        try:
            save_zotero_credentials(
                ZOTERO_LIBRARIES[self.zotero_library.get()], self.zotero_id.get(), self.zotero_api_key.get(),
            )
        except ValueError as exc:
            messagebox.showerror("Could not save Zotero credentials", str(exc), parent=self.root)
            return
        except OSError:
            messagebox.showerror(
                "Could not save Zotero credentials", "Check the permissions on the application folder.", parent=self.root,
            )
            return
        self.refresh_zotero_access()

    def choose_source(self):
        source = SOURCES[self.source.get()]
        if source == "--files":
            filters = [("PDF documents", "*.pdf")] if self.searchable() else [
                ("Documents", "*.pdf *.docx *.md"), ("All files", "*"),
            ]
            files = filedialog.askopenfilenames(parent=self.root, filetypes=filters)
            if files:
                self.files = tuple(os.path.normpath(file) for file in files)
                names = ", ".join(Path(file).name for file in files)
                self.source_text.set(names)
                self.ocr_mode_changed()
        elif source == "--directory":
            self.choose_directory(self.source_text)
        else:
            use_web = self.web.get() or self.writes_notes()
            self.start(["--list-collections", *(["--zotero-web"] if use_web else [])], "collections")

    def model_args(self, *, ocr=False):
        provider, url = (self.ocr_provider, self.ocr_url) if ocr else (self.provider, self.url)
        args = ["--provider", provider.get()]
        if url.get().strip():
            args += ["--server-url", url.get().strip()]
        return args

    def list_models(self):
        self.start(["--list-models", *self.model_args()], "models")

    def list_ocr_models(self):
        self.start(["--list-models", *self.model_args(ocr=True)], "ocr-models")

    def review_args(self):
        args = ["--ocr-provider", self.ocr_provider.get()]
        if self.ocr_url.get().strip():
            args += ["--ocr-server-url", self.ocr_url.get().strip()]
        if self.ocr_model.get().strip():
            args += ["--ocr-model", self.ocr_model.get().strip()]
        return args

    def test_ocr_model(self):
        self.start(["--test-ocr-model", "--timeout", "90", *self.review_args()], "ocr-test")

    def show_configuration(self):
        source = SOURCES[self.source.get()]
        from_zotero = source.startswith("--zotero")
        summary = ACTIONS[self.action.get()] in ("summary", "both")
        recursive = source in ("--directory", "--zotero-collection") and self.recursive.get()
        lines = ["", "Settings for the next run", f"Source: {self.source.get()}"]
        if source == "--files":
            lines.extend(f"  {path}" for path in self.files)
            if not self.files:
                lines.append("  No file selected.")
        elif source != "--zotero-all":
            lines.append(f"  {self.source_text.get().strip() or 'No selection.'}")
        lines.append(f"Output: {self.action.get()}")
        if self.searchable():
            lines.append(f"PDF destination: {self.pdf_target.get()}")
            lines.append("Backups: *.pdf.bak" if self.in_place() else "New copies: *.ocr.pdf")
        if self.writes_files():
            folder = self.output.get().strip()
            if not folder:
                default = "searchable" if self.searchable() else setting("output", "output_dir", "markdown")
                folder = default if from_zotero else "Next to the source files"
                if source == "--zotero-collection":
                    folder += " / collection subfolder"
            lines += [
                f"Output folder: {folder}",
                f"Overwrite existing files: {'yes' if self.force.get() and not self.searchable() else 'no'}",
            ]
        elif self.writes_notes():
            lines.append("Save the summary as an AI Summary note on the Zotero item.")
        lines.append(f"Include subfolders: {'yes' if recursive else 'no'}")
        mode = self.missing_only.get() if self.searchable() else self.ocr_mode.get()
        lines.append("OCR: off" if self.effective_ocr() == "off" else f"OCR: {mode} ({self.ocr_lang.get().strip()})")
        if self.effective_ocr() == "force":
            lines.append("Warning: " + self.force_ocr_hint.cget("text"))
        if self.validate_ocr.get() and self.can_validate_ocr():
            lines.append("Dry run: validate OCR on one synthetic scan"
                         + (" and send it to the OCR review model." if self.reviews_ocr() else "."))
        else:
            lines.append("Dry run: preview only, without OCR or model requests.")
        if not self.searchable():
            lines += [
                f"Subscripts and superscripts: {self.scripts.get()}",
                f"Approximate equations: {'yes' if self.equations.get() else 'no'}",
            ]
            if self.has_pdf_input():
                lines.append(f"Opening PDF pages: {self.cover_mode.get()}")
                lines.append("Check uncertain covers with model: " +
                             ("yes" if self.verify_covers.get() and self.can_verify_covers() else "no"))
                if from_zotero:
                    lines.append(f"Check Zotero metadata: {'yes' if self.check_metadata.get() else 'no'}")
                if ACTIONS[self.action.get()] != "summary":
                    lines.append(f"Original page markers: {'yes' if self.separators.get() else 'no'}")
        if self.reviews_ocr() or (self.verify_covers.get() and self.can_verify_covers()):
            provider = self.ocr_provider.get()
            name = self.ocr_model.get().strip() or ocr_model_name(provider) or "single available model"
            role = "OCR review after Tesseract" if self.reviews_ocr() else "Cover checks only"
            lines.append(f"{role}: {provider}, {name}")
            try:
                url = self.ocr_url.get().strip() or ocr_server_url(provider)
                lines.append(f"OCR server URL: {normalize_server_url(url)}")
                lines.append(f"OCR API token: {'configured' if model_api_key(provider, url) else 'not configured'}")
            except (OSError, ValueError):
                lines.append("Invalid OCR server URL or credentials.")
        else:
            lines.append("OCR review: off")
        if from_zotero:
            web = self.web.get() or self.writes_notes()
            lines.append(f"Zotero API: {'web' if web else 'local'}")
            try:
                library_type, library_id, api_key = zotero_credentials()
                lines.append(f"Library: {library_type}, ID {library_id or 'automatic'}")
                if web:
                    lines.append(f"Zotero API key: {'configured' if api_key else 'missing'}")
            except (OSError, ValueError):
                lines.append("Cannot read Zotero credentials.")
            storage = self.storage.get().strip() or str(Path.home() / "Zotero" / "storage")
            lines += [f"Zotero storage: {storage}", f"Linked attachments: {self.linked.get().strip() or 'not configured'}"]
        if summary:
            provider = self.provider.get()
            lines += [
                f"Save summary as: {self.summary_target.get()}",
                f"Summary provider: {provider}",
                f"Model: {self.model.get().strip() or model_name(provider) or 'automatic if only one model is available'}",
                f"Summary language: {self.language.get().strip() or 'auto'}",
                f"Summary style: {self.style.get()}",
                f"Exclude references from AI input: {'yes' if self.exclude_references.get() else 'no'}",
            ]
            try:
                url = self.url.get().strip() or server_url(provider)
                lines.append(f"Server URL: {normalize_server_url(url)}")
                lines.append(f"Model API token: {'configured' if model_api_key(provider, url) else 'not configured'}")
            except (OSError, ValueError):
                lines.append("Invalid model server URL or credentials.")
        self.append("\n".join(lines) + "\n")
        if self.errors_only.get() or self.review_only.get():
            messagebox.showinfo(lines[1], "\n".join(lines[2:]), parent=self.root)

    def choose_collection(self, lines):
        if SOURCES[self.source.get()] != "--zotero-collection" or not lines:
            return
        window = tk.Toplevel(self.root)
        window.title("Zotero collection")
        px = self.ui.px
        window.geometry(f"{px(510)}x{px(395)}")
        window.minsize(px(320), px(220))
        window.configure(background=theme.CANVAS)
        window.transient(self.root)
        window.grab_set()
        ttk.Label(window, text="Select a Zotero collection", style="Title.TLabel").pack(
            anchor="w", padx=px(16), pady=px(12))
        choices = ttk.Frame(window, style="Card.TFrame", padding=px(10))
        choices.pack(fill="both", expand=True, padx=px(16))
        items = tk.Listbox(choices, height=1, font=self.ui.regular, background=theme.PAPER, foreground=theme.INK,
                           selectbackground=theme.TEAL, selectforeground=theme.PAPER, activestyle="none",
                           borderwidth=0, highlightthickness=0, exportselection=False)
        scroll = ttk.Scrollbar(choices, command=items.yview)
        items.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        items.pack(fill="both", expand=True)
        entries = [line.split("\t", 1) for line in lines if "\t" in line]
        for key, name in entries:
            items.insert("end", f"{name} ({key})")

        def select(_event=None):
            if items.curselection():
                self.source_text.set(entries[items.curselection()[0]][0])
                window.destroy()

        items.bind("<Double-1>", select)
        items.bind("<Return>", select)
        window.bind("<Escape>", lambda _: window.destroy())
        actions = ttk.Frame(window, style="Base.TFrame")
        actions.pack(fill="x", padx=px(16), pady=px(12))
        ttk.Button(actions, text="Select collection", style="Run.TButton", command=select).pack(side="right")
        ttk.Button(actions, text="Cancel", style="Quiet.TButton", command=window.destroy).pack(
            side="right", padx=px(8))
        items.focus_set()

    def run(self, dry_run=False):
        source = SOURCES[self.source.get()]
        query = self.source_text.get().strip()
        args = [source]
        if source == "--files" and self.files:
            args.extend(self.files)
        elif source in ("--directory", "--zotero-item", "--zotero-collection") and query:
            args.append(query)
        elif source != "--zotero-all":
            messagebox.showwarning("No source selected", "Select a file, folder, Zotero name or key.", parent=self.root)
            return

        action = ACTIONS[self.action.get()]
        if self.searchable() and not self.has_pdf_input():
            messagebox.showwarning("PDF required", "Select at least one PDF file.", parent=self.root)
            return
        args += ["--action", action, "--ocr", self.effective_ocr(), "--ocr-lang", self.ocr_lang.get().strip()]
        if self.in_place():
            if not dry_run and not messagebox.askyesno(
                "Update original PDFs?",
                "Add invisible text directly to the selected PDFs? Each original will be backed up "
                "as a .pdf.bak file next to the PDF. This includes local Zotero attachments.",
                parent=self.root, default="no",
            ):
                return
            args.append("--in-place")
        if not self.searchable():
            args += ["--scripts", self.scripts.get(), "--equations", "text" if self.equations.get() else "warn"]
            if self.has_pdf_input():
                args += ["--cover-pages", COVER_MODES[self.cover_mode.get()]]
            if self.separators.get() and self.has_pdf_input() and action != "summary":
                args.append("--page-separators")
            if source.startswith("--zotero") and not self.check_metadata.get():
                args.append("--no-metadata-check")
            if self.verify_covers.get() and self.can_verify_covers():
                args.append("--verify-covers")
        if self.reviews_ocr():
            args.append("--ocr-review")
        if self.reviews_ocr() or "--verify-covers" in args:
            args += self.review_args()
        if self.recursive.get() and source in ("--directory", "--zotero-collection"):
            args.append("--recursive")
        if self.writes_files() and not self.searchable() and self.force.get():
            if not dry_run and not messagebox.askyesno(
                "Overwrite files", "Overwrite existing Markdown output files?", parent=self.root,
            ):
                return
            args.append("--force")
        if self.writes_files() and self.output.get().strip():
            args += ["--output-dir", self.output.get().strip()]
        if source.startswith("--zotero"):
            if self.web.get():
                args.append("--zotero-web")
            for flag, value in (("--storage-dir", self.storage.get()), ("--linked-dir", self.linked.get())):
                if value.strip():
                    args += [flag, value.strip()]
        if action in ("summary", "both"):
            if self.exclude_references.get():
                args.append("--exclude-references")
            if self.writes_notes():
                args += ["--summary-target", SUMMARY_TARGETS[self.summary_target.get()]]
            args += self.model_args()
            args += ["--language", self.language.get().strip() or "auto",
                     "--style", SUMMARY_STYLES[self.style.get()]]
            if self.model.get().strip():
                args += ["--model", self.model.get().strip()]
        if dry_run:
            args.append("--dry-run")
            if self.validate_ocr.get() and self.can_validate_ocr():
                args.append("--validate-ocr")
        self.start(args, "preview" if dry_run else "run")

    def apply_log_filter(self, changed=None):
        if changed == "errors":
            self.review_only.set(False)
        elif changed == "review":
            self.errors_only.set(False)
        filtered = self.errors_only.get() or self.review_only.get()
        self.log_box.tag_configure("ordinary", elide=filtered)
        self.log_box.tag_configure("error-context", elide=not filtered)
        self.log_box.tag_configure("review-context", elide=not self.review_only.get())
        self.log_box.tag_configure("review", elide=self.errors_only.get())

    def append(self, text, *, error=False, review=False, context=""):
        if text:
            self.empty_log.place_forget()
        self.log_box.configure(state="normal")
        if error and context:
            self.log_box.insert("end", context + "\n", ("error-context",))
        if review and context:
            self.log_box.insert("end", context + "\n", ("review-context",))
        tag = "error" if error else "review" if review else "ordinary"
        self.log_box.insert("end", text, (tag,))
        self.log_box.see("end")
        self.log_box.configure(state="disabled")

    def append_job_line(self, line):
        stripped = line.lstrip()
        if stripped.startswith(("Review required:", "Warning:")):
            self.append(line, review=True, context=self.log_item)
            return
        if stripped.startswith("OCR review error"):
            self.append(line, error=True, context=self.log_item)
            return
        starts_error = stripped.startswith(("Error:", "Traceback (most recent call last):"))
        starts_error = starts_error or stripped.startswith("python -m zotero_pdf_toolkit: error:")
        if starts_error:
            self.job_has_errors = True
            self.log_error_details = True
        self.append(line, error=self.log_error_details, context=self.log_item if starts_error else "")

    def start(self, args, kind):
        if self.busy:
            return
        self.log_item = ""
        self.log_error_details = False
        self.job_has_errors = False
        self.append("\n" if self.log_box.index("end-1c") != "1.0" else "")
        if kind == "run" and not self.remember_preferences():
            self.append("Could not save window settings.\n", error=True)
        options = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {"start_new_session": True}
        command = [sys.executable, "-u", "-m", "zotero_pdf_toolkit", *args]
        env = os.environ | {"PYTHONIOENCODING": "utf-8"}
        cancellable = kind in ("preview", "run", "ocr-test")
        managed_job = os.name == "nt" and cancellable
        if kind in ("preview", "run"):
            command.append("--gui-progress")
        if managed_job:
            from .windows_job import CREATE_SUSPENDED, WindowsJob

            options["creationflags"] |= CREATE_SUSPENDED
        try:
            self.process = subprocess.Popen(
                command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                encoding="utf-8", errors="replace", env=env, **options,
            )
            if managed_job:
                self.windows_job = WindowsJob(self.process.pid)
        except OSError as exc:
            if self.process is not None:
                with self.process:
                    self.process.terminate()
                self.process = None
            if self.windows_job is not None:
                self.windows_job.close()
                self.windows_job = None
            self.status.set("Cannot start job")
            self.append(f"Error: {exc}\n", error=True)
            return
        self.busy = True
        self.stop_requested = False
        if kind in ("run", "preview"):
            self.measure_active = True
            self.progress_bar.configure(mode="indeterminate", maximum=100, value=0)
            self.progress_bar.start(70)
            self.progress_text.set("Validating OCR on a synthetic scan…" if "--validate-ocr" in args
                                   else "Batch progress: loading items…")
        for button in (self.run_button, self.preview_button, self.config_button, self.validation_switch):
            button.configure(state="disabled")
        stop_text = {"run": "Stop processing", "ocr-test": "Stop test"}
        self.stop_button.configure(text=stop_text.get(kind, "Stop dry run"),
                                   image=self.ui.icon("stop", 14, theme.RED if cancellable else theme.DISABLED),
                                   state="normal" if cancellable else "disabled")
        status = {"run": "Processing…", "preview": "Preparing dry run…",
                  "ocr-test": "Checking the sample image…"}
        self.status.set(status.get(kind, "Loading list…"))
        Thread(target=self.worker, args=(self.process, args, kind), daemon=True).start()

    def stop_job(self):
        if self.stop_button.instate(["disabled"]) or self.process is None or self.process.poll() is not None:
            return
        # OCRmyPDF and Tesseract can outlive the toolkit process unless the
        # entire job is stopped. Markdown is published by atomic rename/link.
        try:
            if self.windows_job is not None:
                self.windows_job.terminate()
            elif os.name == "nt":
                self.process.terminate()
            else:
                os.killpg(self.process.pid, signal.SIGKILL)
        except OSError:
            if self.process.poll() is None:
                self.append("Could not stop the job.\n", error=True)
            return
        self.stop_requested = True
        self.stop_button.configure(state="disabled")
        self.status.set("Stopping…")

    def worker(self, process, args, kind):
        lines = []
        try:
            with process:
                for line in process.stdout:
                    if kind in ("run", "preview"):
                        progress = read_progress(line)
                        self.events.put(("progress", progress) if progress is not None else ("log", line))
                    elif line.strip():
                        lines.append(line.rstrip("\n"))
                code = process.wait()
        except OSError as exc:
            code, lines = 1, [str(exc)]
        self.events.put(("done", (kind, args, code, lines)))

    def update_progress(self, done, total, label):
        if str(self.progress_bar["mode"]) == "indeterminate":
            self.progress_bar.stop()
        self.progress_bar.configure(mode="determinate", maximum=max(1, total), value=done)
        if label:
            current = " ".join(label.split())
            if len(current) > 65:
                current = current[:62] + "…"
            self.progress_text.set(f"Item {done + 1} of {total} – {current}")
        else:
            self.progress_text.set(f"Batch progress: {done} / {total} items")

    def measure_utilization(self):
        if self.measure_active:
            usage = cpu_usage()
            self.cpu_text.set(f"Local CPU: {usage:.0f} %" if usage is not None else "Local CPU: unavailable")
        self.measure_timer = self.root.after(2000, self.measure_utilization)

    def poll(self):
        for _ in range(100):
            try:
                event, payload = self.events.get_nowait()
            except Empty:
                break
            if event == "log":
                self.append_job_line(payload)
                continue
            if event == "progress":
                self.log_item = " ".join(payload[2].split())
                self.log_error_details = False
                self.update_progress(*payload)
                continue
            kind, args, code, lines = payload
            self.busy = False
            self.process = None
            self.measure_active = False
            if kind in ("run", "preview") and str(self.progress_bar["mode"]) == "indeterminate":
                self.progress_bar.stop()
                self.progress_bar.configure(mode="determinate", maximum=1, value=0)
                self.progress_text.set("Batch progress: item count unavailable")
            if self.windows_job is not None:
                self.windows_job.close()
                self.windows_job = None
            for button in (self.run_button, self.preview_button, self.config_button):
                button.configure(state="normal")
            self.ocr_mode_changed()
            self.stop_button.configure(text="Stop", state="disabled", image=self.ui.icon("stop", 14, theme.DISABLED))
            if self.stop_requested and code:
                if kind == "ocr-test":
                    self.status.set("OCR test stopped")
                elif kind == "preview":
                    self.status.set("Dry run stopped")
                    self.append("Dry run stopped. The plan may be incomplete.\n")
                else:
                    self.status.set("Processing stopped")
                    self.append("Processing stopped. Completed files and notes have been kept.\n")
                continue
            if kind == "preview":
                success = "Dry run complete · OCR validated" if "--validate-ocr" in args else "Dry run complete"
                self.status.set(success if code == 0 else "Dry run found errors")
            else:
                self.status.set("Complete" if code == 0 else "Completed with errors")
            if code:
                if lines:
                    self.append("".join(line + "\n" for line in lines), error=True)
                elif not self.job_has_errors:
                    self.append(f"Error: Process exited with code {code}.\n", error=True)
            elif kind == "ocr-test":
                self.status.set("OCR test passed")
                self.append("\n".join(lines) + "\n")
            elif kind in ("models", "ocr-models"):
                ocr = kind == "ocr-models"
                if args[1:] != self.model_args(ocr=ocr):
                    continue
                box, name = (self.ocr_model_box, self.ocr_model) if ocr else (self.model_box, self.model)
                box.configure(values=lines)
                if name.get() not in lines:
                    name.set(lines[0] if len(lines) == 1 else "")
                self.status.set(f"Available models: {len(lines)}")
            elif kind == "collections":
                self.status.set(f"Collections: {len(lines)}")
                self.choose_collection(lines)
        self.poll_timer = self.root.after(100, self.poll)

    def close(self):
        if self.busy:
            messagebox.showinfo("Job in progress", "Wait for the job to finish or stop it first.", parent=self.root)
        else:
            if not self.remember_preferences():
                messagebox.showwarning("Could not save settings", "Check the permissions on the application folder.", parent=self.root)
            self.root.after_cancel(self.poll_timer)
            self.root.after_cancel(self.measure_timer)
            self.root.destroy()


def launch() -> int:
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        print(f"Could not start the GUI: {exc}", file=sys.stderr)
        return 1
    ToolkitWindow(root)
    root.mainloop()
    return 0
