"""
Desktop GUI Preview for the AMC Addendum & Notice Downloader (Playwright + POM).

Provides visual controls for:
  - Stopping logic (count cap, last 30 days, current FY, custom days, from date, all)
  - Per-AMC tab/section toggles (Addendums, Notices, Corrigendums, keyword exclusions)
    saved directly to config/amc_filters.json
  - Running downloads with live log output & safe Stop button
  - One-click shortcuts to Downloads, Screenshots, 3-Sheet Excel Report, Master Tracker, and Logs

Run directly to preview before building the .exe:
    python gui_app.py
"""

import ctypes
import datetime
import json
import os
import queue
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import messagebox, ttk
from tkinter.scrolledtext import ScrolledText
from typing import Dict, List, Optional

from engine.date_utils import get_app_root, get_day_folder_name
from engine.stopping_policy import VALID_STOP_MODES

# Make UI crisp on high-DPI Windows displays
if sys.platform == "win32":
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass


# Color palette (clean modern slate + deep teal accent)
BG_APP = "#F4F6F9"
BG_CARD = "#FFFFFF"
BG_HEADER = "#0F2942"
FG_HEADER = "#FFFFFF"
FG_SUB = "#BFD1E5"
ACCENT = "#0D6E6E"
ACCENT_HOVER = "#095454"
DANGER = "#B42318"
FG_TEXT = "#1D2939"
FG_MUTED = "#667085"
BORDER = "#D0D5DD"
LOG_BG = "#101828"
LOG_FG = "#E4E7EC"

STOP_MODE_LABELS = {
    "count": "Count — Latest N PDFs per AMC (Recommended)",
    "last_30_days": "Last 30 Days",
    "current_fy": "Current Financial Year (Apr–Mar)",
    "from_date": "From Specific Date",
    "all": "All Available (No Cutoff)",
}


def open_path(path: str) -> None:
    """Opens a file or folder with the OS default application."""
    if not os.path.exists(path):
        messagebox.showinfo("Not Found Yet", f"Path does not exist yet:\n{path}")
        return
    try:
        if sys.platform == "win32":
            os.startfile(path)
        elif sys.platform == "darwin":
            subprocess.Popen(["open", path])
        else:
            subprocess.Popen(["xdg-open", path])
    except Exception as exc:
        messagebox.showerror("Error", f"Could not open:\n{path}\n\n{exc}")


class AMCAddendumGUI(tk.Tk):
    def __init__(self):
        super().__init__()
        self.app_root = get_app_root()
        self.catalog_path = os.path.join(self.app_root, "config", "amc_catalog.json")
        self.filters_path = os.path.join(self.app_root, "config", "amc_filters.json")

        self.catalog: List[dict] = []
        self.filters_data: dict = {"defaults": {}, "amcs": {}}
        self.selected_amc_id: Optional[str] = None
        self.section_vars: Dict[str, tk.BooleanVar] = {}
        self.proc: Optional[subprocess.Popen] = None
        self.log_queue: "queue.Queue[str]" = queue.Queue()
        self.is_running = False

        self._load_configs()

        self.title("AMC Addendum & Notice Downloader by Shahin")
        self.geometry("1080x760")
        self.minsize(940, 660)
        self.configure(bg=BG_APP)

        self._configure_styles()
        self._build_header()
        self._build_tabs()
        self._poll_log_queue()
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    # ------------------------------------------------------------------
    # Data Loading & Saving
    # ------------------------------------------------------------------
    def _load_configs(self) -> None:
        if os.path.exists(self.catalog_path):
            with open(self.catalog_path, "r", encoding="utf-8") as f:
                self.catalog = json.load(f)
        if os.path.exists(self.filters_path):
            with open(self.filters_path, "r", encoding="utf-8") as f:
                self.filters_data = json.load(f)
        self.filters_data.setdefault("defaults", {
            "include_addendums": True,
            "include_notices": True,
            "include_corrigendums": True,
            "exclude_title_keywords": [],
            "exclude_url_keywords": [],
        })
        self.filters_data.setdefault("amcs", {})

    def _save_filters_file(self) -> None:
        os.makedirs(os.path.dirname(self.filters_path), exist_ok=True)
        with open(self.filters_path, "w", encoding="utf-8") as f:
            json.dump(self.filters_data, f, indent=2, ensure_ascii=False)

    def _today_paths(self) -> Dict[str, str]:
        today = datetime.date.today()
        day_folder = get_day_folder_name(today)
        dl_dir = os.path.join(self.app_root, "downloads", day_folder)
        safe_day = day_folder.replace(" ", "_")
        return {
            "day_folder": day_folder,
            "downloads": dl_dir,
            "screenshots": os.path.join(dl_dir, "screenshots"),
            "report": os.path.join(dl_dir, f"Addendum_Summary_{safe_day}.xlsx"),
            "tracker": os.path.join(self.app_root, "data", "addendum_master_tracker.xlsx"),
            "logs": os.path.join(self.app_root, "logs"),
            "catalog": self.catalog_path,
            "filters": self.filters_path,
        }

    # ------------------------------------------------------------------
    # Styling
    # ------------------------------------------------------------------
    def _configure_styles(self) -> None:
        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except Exception:
            pass

        style.configure(".", font=("Segoe UI", 10), background=BG_APP, foreground=FG_TEXT)
        style.configure("Card.TFrame", background=BG_CARD, relief="flat")
        style.configure("Card.TLabel", background=BG_CARD, foreground=FG_TEXT)
        style.configure("Muted.TLabel", background=BG_CARD, foreground=FG_MUTED, font=("Segoe UI", 9))
        style.configure("SectionTitle.TLabel", background=BG_CARD, foreground=BG_HEADER, font=("Segoe UI", 11, "bold"))
        style.configure("Card.TCheckbutton", background=BG_CARD, foreground=FG_TEXT)
        style.configure("Card.TRadiobutton", background=BG_CARD, foreground=FG_TEXT)

        style.configure("TNotebook", background=BG_APP, borderwidth=0)
        style.configure("TNotebook.Tab", padding=(18, 9), font=("Segoe UI", 10, "bold"), background="#E4E7EC", foreground=FG_TEXT)
        style.map(
            "TNotebook.Tab",
            background=[("selected", BG_CARD)],
            foreground=[("selected", ACCENT)],
        )

        style.configure("Accent.TButton", background=ACCENT, foreground="#FFFFFF", padding=(16, 8), font=("Segoe UI", 10, "bold"), borderwidth=0)
        style.map("Accent.TButton", background=[("active", ACCENT_HOVER), ("disabled", "#98A2B3")])

        style.configure("Danger.TButton", background=DANGER, foreground="#FFFFFF", padding=(16, 8), font=("Segoe UI", 10, "bold"), borderwidth=0)
        style.map("Danger.TButton", background=[("active", "#912018"), ("disabled", "#D0D5DD")])

        style.configure("Secondary.TButton", background="#EAECF0", foreground=FG_TEXT, padding=(12, 7), font=("Segoe UI", 9, "bold"), borderwidth=0)
        style.map("Secondary.TButton", background=[("active", "#D0D5DD")])

    # ------------------------------------------------------------------
    # Header
    # ------------------------------------------------------------------
    def _build_header(self) -> None:
        header = tk.Frame(self, bg=BG_HEADER)
        header.pack(fill="x", side="top")

        # Pack badge first so it always reserves its right-side space on resize
        self.status_badge = tk.Label(
            header,
            text="●  Ready",
            font=("Segoe UI", 10, "bold"),
            bg="#173A5E",
            fg="#7FE3B2",
            padx=14,
            pady=6,
        )
        self.status_badge.pack(side="right", padx=(12, 22), pady=16)

        left = tk.Frame(header, bg=BG_HEADER)
        left.pack(side="left", fill="x", expand=True, padx=(22, 8), pady=14)

        self.header_title_lbl = tk.Label(
            left,
            text="AMC Addendum & Notice Downloader by Shahin",
            font=("Segoe UI", 16, "bold"),
            bg=BG_HEADER,
            fg=FG_HEADER,
            anchor="w",
            justify="left",
        )
        self.header_title_lbl.pack(fill="x", anchor="w", pady=4)

        def _update_header_wrap(event):
            avail = max(220, event.width - 20)
            self.header_title_lbl.configure(wraplength=avail)

        left.bind("<Configure>", _update_header_wrap)

    # ------------------------------------------------------------------
    # Tabs
    # ------------------------------------------------------------------
    def _build_tabs(self) -> None:
        self.notebook = ttk.Notebook(self)
        self.notebook.pack(fill="both", expand=True, padx=16, pady=(12, 14))

        self.tab_run = ttk.Frame(self.notebook)
        self.tab_filters = ttk.Frame(self.notebook)
        self.tab_outputs = ttk.Frame(self.notebook)

        self.notebook.add(self.tab_run, text="  Run & Stopping Cap  ")
        self.notebook.add(self.tab_filters, text="  AMC & Notice Tab Filters  ")
        self.notebook.add(self.tab_outputs, text="  Outputs & Quick Links  ")

        self._build_run_tab()
        self._build_filters_tab()
        self._build_outputs_tab()

    # ------------------------------------------------------------------
    # Tab 1: Run & Stopping Cap
    # ------------------------------------------------------------------
    def _build_run_tab(self) -> None:
        container = tk.Frame(self.tab_run, bg=BG_APP)
        container.pack(fill="both", expand=True, padx=4, pady=10)

        top_grid = tk.Frame(container, bg=BG_APP)
        top_grid.pack(fill="x")
        top_grid.columnconfigure(0, weight=3)
        top_grid.columnconfigure(1, weight=2)

        # Card: Stopping Logic
        card_stop = ttk.Frame(top_grid, style="Card.TFrame", padding=16)
        card_stop.grid(row=0, column=0, sticky="nsew", padx=(0, 8), pady=(0, 10))
        ttk.Label(card_stop, text="Stopping Logic & Cap", style="SectionTitle.TLabel").grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 8))

        ttk.Label(card_stop, text="Stop Mode:", style="Card.TLabel").grid(row=1, column=0, sticky="w", pady=4)
        self.stop_mode_var = tk.StringVar(value="count")
        self.stop_mode_combo = ttk.Combobox(
            card_stop,
            state="readonly",
            width=40,
            values=[STOP_MODE_LABELS.get(m, m) for m in VALID_STOP_MODES],
        )
        self.stop_mode_combo.current(VALID_STOP_MODES.index("count") if "count" in VALID_STOP_MODES else 0)
        self.stop_mode_combo.grid(row=1, column=1, sticky="ew", padx=(8, 0), pady=4)
        self.stop_mode_combo.bind("<<ComboboxSelected>>", self._on_stop_mode_change)

        ttk.Label(card_stop, text="Max PDFs per AMC:", style="Card.TLabel").grid(row=2, column=0, sticky="w", pady=4)
        self.max_per_amc_var = tk.StringVar(value="30")
        self.max_spin = ttk.Spinbox(card_stop, from_=1, to=500, textvariable=self.max_per_amc_var, width=10)
        self.max_spin.grid(row=2, column=1, sticky="w", padx=(8, 0), pady=4)

        ttk.Label(card_stop, text="Rolling Days (optional):", style="Card.TLabel").grid(row=3, column=0, sticky="w", pady=4)
        self.days_var = tk.StringVar(value="")
        self.days_entry = ttk.Entry(card_stop, textvariable=self.days_var, width=14)
        self.days_entry.grid(row=3, column=1, sticky="w", padx=(8, 0), pady=4)

        ttk.Label(card_stop, text="From Date (YYYY-MM-DD):", style="Card.TLabel").grid(row=4, column=0, sticky="w", pady=4)
        self.from_date_var = tk.StringVar(value="")
        self.from_date_entry = ttk.Entry(card_stop, textvariable=self.from_date_var, width=18)
        self.from_date_entry.grid(row=4, column=1, sticky="w", padx=(8, 0), pady=4)

        ttk.Label(card_stop, text="Stop after N existing:", style="Card.TLabel").grid(row=5, column=0, sticky="w", pady=4)
        self.stop_existing_var = tk.StringVar(value="0")
        ttk.Spinbox(card_stop, from_=0, to=100, textvariable=self.stop_existing_var, width=10).grid(row=5, column=1, sticky="w", padx=(8, 0), pady=4)

        self.strict_date_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            card_stop,
            text="Strict date mode (skip undated PDFs when date cutoff is active)",
            variable=self.strict_date_var,
            style="Card.TCheckbutton",
        ).grid(row=6, column=0, columnspan=2, sticky="w", pady=(6, 4))

        ttk.Label(
            card_stop,
            text="Tip: For multi-tab AMCs (e.g., Addendum + Notices), the cap splits\nevenly round-robin — e.g. 30 = 15 newest Addendums + 15 newest Notices.",
            style="Muted.TLabel",
            justify="left",
        ).grid(row=7, column=0, columnspan=2, sticky="w", pady=(4, 0))
        card_stop.columnconfigure(1, weight=1)

        # Card: Scope & Options
        card_opts = ttk.Frame(top_grid, style="Card.TFrame", padding=16)
        card_opts.grid(row=0, column=1, sticky="nsew", padx=(8, 0), pady=(0, 10))
        ttk.Label(card_opts, text="Scope & Browser Options", style="SectionTitle.TLabel").grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 8))

        ttk.Label(card_opts, text="AMC Filter:", style="Card.TLabel").grid(row=1, column=0, sticky="w", pady=4)
        amc_choices = ["ALL Enabled AMCs"] + [f"{a['name']}  [{a['id']}]" for a in self.catalog]
        self.amc_filter_var = tk.StringVar(value="ALL Enabled AMCs")
        self.amc_combo = ttk.Combobox(card_opts, textvariable=self.amc_filter_var, values=amc_choices, width=28)
        self.amc_combo.grid(row=1, column=1, sticky="ew", padx=(8, 0), pady=4)

        ttk.Label(card_opts, text="Limit AMCs (test):", style="Card.TLabel").grid(row=2, column=0, sticky="w", pady=4)
        self.limit_var = tk.StringVar(value="")
        ttk.Entry(card_opts, textvariable=self.limit_var, width=10).grid(row=2, column=1, sticky="w", padx=(8, 0), pady=4)

        self.screenshots_var = tk.BooleanVar(value=True)
        self.headed_var = tk.BooleanVar(value=False)
        self.dry_run_var = tk.BooleanVar(value=False)
        self.force_var = tk.BooleanVar(value=False)

        ttk.Checkbutton(card_opts, text="Capture tab/page audit screenshots", variable=self.screenshots_var, style="Card.TCheckbutton").grid(row=3, column=0, columnspan=2, sticky="w", pady=(10, 2))
        ttk.Checkbutton(card_opts, text="Show visible browser window (--headed)", variable=self.headed_var, style="Card.TCheckbutton").grid(row=4, column=0, columnspan=2, sticky="w", pady=2)
        ttk.Checkbutton(card_opts, text="Dry run (scan only, no downloads)", variable=self.dry_run_var, style="Card.TCheckbutton").grid(row=5, column=0, columnspan=2, sticky="w", pady=2)
        ttk.Checkbutton(card_opts, text="Force re-download existing PDFs", variable=self.force_var, style="Card.TCheckbutton").grid(row=6, column=0, columnspan=2, sticky="w", pady=2)

        card_opts.columnconfigure(1, weight=1)

        # Action Bar
        bar = tk.Frame(container, bg=BG_APP)
        bar.pack(fill="x", pady=(0, 8))

        self.btn_start = ttk.Button(bar, text="▶  Start Download", style="Accent.TButton", command=self._start_run)
        self.btn_start.pack(side="left", padx=(0, 8))

        self.btn_stop = ttk.Button(bar, text="■  Stop", style="Danger.TButton", command=self._stop_run, state="disabled")
        self.btn_stop.pack(side="left", padx=(0, 14))

        paths = self._today_paths()
        ttk.Button(bar, text="Open Downloads", style="Secondary.TButton", command=lambda: open_path(self._today_paths()["downloads"])).pack(side="left", padx=4)
        ttk.Button(bar, text="Open Screenshots", style="Secondary.TButton", command=lambda: open_path(self._today_paths()["screenshots"])).pack(side="left", padx=4)
        ttk.Button(bar, text="Open Excel Report", style="Secondary.TButton", command=lambda: open_path(self._today_paths()["report"])).pack(side="left", padx=4)
        ttk.Button(bar, text="Open Logs", style="Secondary.TButton", command=lambda: open_path(paths["logs"])).pack(side="left", padx=4)

        self.progress = ttk.Progressbar(container, mode="indeterminate")
        self.progress.pack(fill="x", pady=(0, 8))

        # Live Console Log
        log_card = ttk.Frame(container, style="Card.TFrame", padding=10)
        log_card.pack(fill="both", expand=True)
        ttk.Label(log_card, text="Live Execution Log (same output saved to logs/run_*.log)", style="Muted.TLabel").pack(anchor="w", pady=(0, 4))

        self.log_text = ScrolledText(
            log_card,
            bg=LOG_BG,
            fg=LOG_FG,
            insertbackground=LOG_FG,
            font=("Consolas", 9),
            relief="flat",
            wrap="word",
            height=14,
        )
        self.log_text.pack(fill="both", expand=True)
        self._append_log("Ready. Configure your Stopping Cap or AMC & Notice Tab Filters, then click 'Start Download'.\n")
        self._on_stop_mode_change()

    def _selected_stop_mode_key(self) -> str:
        label = self.stop_mode_combo.get()
        for k, v in STOP_MODE_LABELS.items():
            if v == label:
                return k
        return "count"

    def _on_stop_mode_change(self, _event=None) -> None:
        mode = self._selected_stop_mode_key()
        self.from_date_entry.configure(state="normal" if mode == "from_date" else "disabled")
        self.days_entry.configure(state="normal" if mode in ("last_30_days", "count", "from_date") else "disabled")
        if mode == "count" and not self.max_per_amc_var.get().strip():
            self.max_per_amc_var.set("30")

    # ------------------------------------------------------------------
    # Tab 2: AMC & Notice Tab Filters
    # ------------------------------------------------------------------
    def _build_filters_tab(self) -> None:
        container = tk.Frame(self.tab_filters, bg=BG_APP)
        container.pack(fill="both", expand=True, padx=4, pady=10)

        panes = tk.Frame(container, bg=BG_APP)
        panes.pack(fill="both", expand=True)
        panes.columnconfigure(0, weight=2)
        panes.columnconfigure(1, weight=3)
        panes.rowconfigure(0, weight=1)

        # Left list: multi-tab or all AMCs
        left_card = ttk.Frame(panes, style="Card.TFrame", padding=12)
        left_card.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        ttk.Label(left_card, text="Select an AMC", style="SectionTitle.TLabel").pack(anchor="w", pady=(0, 6))

        filter_bar = tk.Frame(left_card, bg=BG_CARD)
        filter_bar.pack(fill="x", pady=(0, 6))
        self.list_mode_var = tk.StringVar(value="multi")
        ttk.Radiobutton(
            filter_bar,
            text=f"Multi-Tab Only ({self._count_multi_tab_amcs()})",
            value="multi",
            variable=self.list_mode_var,
            style="Card.TRadiobutton",
            command=self._on_list_mode_change,
        ).pack(side="left", padx=(0, 14))
        ttk.Radiobutton(
            filter_bar,
            text=f"All AMCs ({len(self.catalog)})",
            value="all",
            variable=self.list_mode_var,
            style="Card.TRadiobutton",
            command=self._on_list_mode_change,
        ).pack(side="left")

        self.search_var = tk.StringVar()
        self.search_var.trace_add("write", lambda *_: self._populate_amc_list())
        search_entry = ttk.Entry(left_card, textvariable=self.search_var)
        search_entry.pack(fill="x", pady=(0, 6))
        ttk.Label(
            left_card,
            text="Multi-Tab AMCs publish Addendums & Notices in separate website tabs.",
            style="Muted.TLabel",
            wraplength=330,
            justify="left",
        ).pack(anchor="w", pady=(0, 6))

        list_wrap = tk.Frame(left_card, bg=BG_CARD)
        list_wrap.pack(fill="both", expand=True)
        sb = ttk.Scrollbar(list_wrap, orient="vertical")
        self.amc_listbox = tk.Listbox(
            list_wrap,
            yscrollcommand=sb.set,
            font=("Segoe UI", 10),
            activestyle="none",
            selectbackground=ACCENT,
            selectforeground="#FFFFFF",
            borderwidth=1,
            relief="solid",
            highlightthickness=0,
        )
        sb.config(command=self.amc_listbox.yview)
        sb.pack(side="right", fill="y")
        self.amc_listbox.pack(side="left", fill="both", expand=True)
        self.amc_listbox.bind("<<ListboxSelect>>", self._on_amc_selected)

        # Right panel: clean per-AMC tab & document-type toggles
        right_card = ttk.Frame(panes, style="Card.TFrame", padding=18)
        right_card.grid(row=0, column=1, sticky="nsew", padx=(8, 0))

        self.flt_title_lbl = ttk.Label(right_card, text="Select an AMC to configure", style="SectionTitle.TLabel")
        self.flt_title_lbl.pack(anchor="w")
        self.flt_url_lbl = ttk.Label(right_card, text="", style="Muted.TLabel", wraplength=500, justify="left")
        self.flt_url_lbl.pack(anchor="w", pady=(2, 14))

        # Website tabs / sections
        self.grp_sections = tk.LabelFrame(
            right_card,
            text=" Website Tabs / Sections (uncheck any tab you want to skip) ",
            bg=BG_CARD,
            fg=FG_TEXT,
            font=("Segoe UI", 9, "bold"),
            padx=12,
            pady=10,
        )
        self.grp_sections.pack(fill="x", pady=(0, 14))
        self.sections_inner = tk.Frame(self.grp_sections, bg=BG_CARD)
        self.sections_inner.pack(fill="x")

        # Document types
        grp_types = tk.LabelFrame(
            right_card,
            text=" Document Types to Download ",
            bg=BG_CARD,
            fg=FG_TEXT,
            font=("Segoe UI", 9, "bold"),
            padx=12,
            pady=10,
        )
        grp_types.pack(fill="x", pady=(0, 14))
        self.inc_add_var = tk.BooleanVar(value=True)
        self.inc_not_var = tk.BooleanVar(value=True)
        self.inc_cor_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(grp_types, text="Include Addendums", variable=self.inc_add_var, style="Card.TCheckbutton").pack(side="left", padx=(0, 18))
        ttk.Checkbutton(grp_types, text="Include Notices", variable=self.inc_not_var, style="Card.TCheckbutton").pack(side="left", padx=(0, 18))
        ttk.Checkbutton(grp_types, text="Include Corrigendums", variable=self.inc_cor_var, style="Card.TCheckbutton").pack(side="left")

        ttk.Label(
            right_card,
            text="Everything disclosed in an enabled Addendum or Notice tab is downloaded as-is\n(including IDCW declarations and Notice-cum-Addendums). No keyword skipping.",
            style="Muted.TLabel",
            justify="left",
        ).pack(anchor="w", pady=(0, 10))

        self.flt_note_lbl = ttk.Label(right_card, text="", style="Muted.TLabel", wraplength=500, justify="left")
        self.flt_note_lbl.pack(anchor="w", pady=(0, 14))

        btn_row = tk.Frame(right_card, bg=BG_CARD)
        btn_row.pack(fill="x")
        ttk.Button(btn_row, text="Save Settings", style="Accent.TButton", command=self._save_current_amc_rule).pack(side="left", padx=(0, 8))
        ttk.Button(btn_row, text="Reload Settings", style="Secondary.TButton", command=self._reload_filters).pack(side="left")

        self.flt_status_lbl = ttk.Label(right_card, text="", style="Muted.TLabel")
        self.flt_status_lbl.pack(anchor="w", pady=(8, 0))

        self.displayed_amcs: List[dict] = []
        self._populate_amc_list()
        if self.displayed_amcs:
            self.amc_listbox.selection_set(0)
            self._on_amc_selected()

    def _get_amc_sections(self, amc_id: str) -> List[str]:
        rule = (self.filters_data.get("amcs") or {}).get(amc_id) or {}
        secs: List[str] = []
        for s in list(rule.get("enabled_sections") or []) + list(rule.get("disabled_sections") or []):
            if s and s not in secs:
                secs.append(s)
        return secs

    def _count_multi_tab_amcs(self) -> int:
        return sum(1 for a in self.catalog if len(self._get_amc_sections(a["id"])) >= 2)

    def _on_list_mode_change(self) -> None:
        self._populate_amc_list()
        if self.displayed_amcs:
            self.amc_listbox.selection_set(0)
            self._on_amc_selected()

    def _populate_amc_list(self) -> None:
        q = self.search_var.get().strip().lower()
        multi_only = self.list_mode_var.get() == "multi"
        self.amc_listbox.delete(0, tk.END)
        self.displayed_amcs = []
        for a in self.catalog:
            secs = self._get_amc_sections(a["id"])
            if multi_only and len(secs) < 2:
                continue
            if q and q not in a["name"].lower() and q not in a["id"].lower():
                continue
            self.displayed_amcs.append(a)
            badge = f"  [{len(secs)} Tabs]" if len(secs) >= 2 else ""
            self.amc_listbox.insert(tk.END, f"{a.get('priority', '')}. {a['name']}{badge}")

    def _on_amc_selected(self, _event=None) -> None:
        sel = self.amc_listbox.curselection()
        if not sel:
            return
        amc = self.displayed_amcs[sel[0]]
        self.selected_amc_id = amc["id"]

        defaults = self.filters_data.get("defaults") or {}
        rule = (self.filters_data.get("amcs") or {}).get(amc["id"]) or {}

        self.flt_title_lbl.configure(text=f"{amc['name']}  ({amc['id']})")
        self.flt_url_lbl.configure(text=amc.get("url", ""))

        self.inc_add_var.set(bool(rule.get("include_addendums", defaults.get("include_addendums", True))))
        self.inc_not_var.set(bool(rule.get("include_notices", defaults.get("include_notices", True))))
        self.inc_cor_var.set(bool(rule.get("include_corrigendums", defaults.get("include_corrigendums", True))))

        # Render section checkboxes
        for child in self.sections_inner.winfo_children():
            child.destroy()
        self.section_vars = {}

        enabled_secs = list(rule.get("enabled_sections") or [])
        disabled_secs = list(rule.get("disabled_sections") or [])
        all_secs = self._get_amc_sections(amc["id"])

        if all_secs:
            for s in all_secs:
                var = tk.BooleanVar(value=(s in enabled_secs and s not in disabled_secs))
                self.section_vars[s] = var
                ttk.Checkbutton(self.sections_inner, text=s, variable=var, style="Card.TCheckbutton").pack(anchor="w", pady=3)
        else:
            ttk.Label(
                self.sections_inner,
                text="Single-feed AMC (all Addendums/Notices appear on one page). Use the document-type checkboxes below if needed.",
                style="Muted.TLabel",
                wraplength=460,
                justify="left",
            ).pack(anchor="w")

        self.flt_note_lbl.configure(text=f"Note: {rule.get('note')}" if rule.get("note") else "")
        self.flt_status_lbl.configure(text="")

    def _save_current_amc_rule(self) -> None:
        if not self.selected_amc_id:
            return
        existing = dict((self.filters_data.get("amcs") or {}).get(self.selected_amc_id) or {})
        existing["include_addendums"] = bool(self.inc_add_var.get())
        existing["include_notices"] = bool(self.inc_not_var.get())
        existing["include_corrigendums"] = bool(self.inc_cor_var.get())

        if self.section_vars:
            existing["enabled_sections"] = [s for s, v in self.section_vars.items() if v.get()]
            existing["disabled_sections"] = [s for s, v in self.section_vars.items() if not v.get()]

        self.filters_data.setdefault("amcs", {})[self.selected_amc_id] = existing
        self._save_filters_file()
        self.flt_status_lbl.configure(text=f"✔ Saved settings for '{self.selected_amc_id}'.")
        idx = self.amc_listbox.curselection()
        self._populate_amc_list()
        if idx and idx[0] < len(self.displayed_amcs):
            self.amc_listbox.selection_set(idx[0])

    def _reload_filters(self) -> None:
        self._load_configs()
        self._populate_amc_list()
        self._on_amc_selected()
        self.flt_status_lbl.configure(text="Reloaded saved settings.")

    # ------------------------------------------------------------------
    # Tab 3: Outputs & Quick Links
    # ------------------------------------------------------------------
    def _build_outputs_tab(self) -> None:
        outer = tk.Frame(self.tab_outputs, bg=BG_APP)
        outer.pack(fill="both", expand=True)

        # Scrollable canvas so content is never clipped on smaller screens
        canvas = tk.Canvas(outer, bg=BG_APP, highlightthickness=0, borderwidth=0)
        vsb = ttk.Scrollbar(outer, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=vsb.set)
        vsb.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)

        container = tk.Frame(canvas, bg=BG_APP)
        win_id = canvas.create_window((0, 0), window=container, anchor="nw")

        card = ttk.Frame(container, style="Card.TFrame", padding=18)
        card.pack(fill="x", padx=4, pady=(10, 12))
        ttk.Label(card, text="Where Everything Is Saved", style="SectionTitle.TLabel").pack(anchor="w", pady=(0, 10))

        paths = self._today_paths()
        rows = [
            ("Today's Downloaded PDFs", paths["downloads"]),
            ("Audit Screenshots (per AMC tab)", paths["screenshots"]),
            ("Daily 3-Sheet Excel Report", paths["report"]),
            ("Excel Master Tracker", paths["tracker"]),
            ("Execution Logs & Error JSON", paths["logs"]),
        ]

        path_labels: List[tk.Label] = []
        table = tk.Frame(card, bg=BG_CARD)
        table.pack(fill="x")
        table.columnconfigure(0, weight=0, minsize=250)
        table.columnconfigure(1, weight=1)
        table.columnconfigure(2, weight=0)

        for idx, (label, path) in enumerate(rows):
            tk.Label(
                table,
                text=label,
                anchor="w",
                bg=BG_CARD,
                fg=FG_TEXT,
                font=("Segoe UI", 10, "bold"),
            ).grid(row=idx, column=0, sticky="w", padx=(0, 10), pady=7)

            pl = tk.Label(
                table,
                text=path,
                anchor="w",
                justify="left",
                bg=BG_CARD,
                fg=FG_MUTED,
                font=("Consolas", 9),
                wraplength=480,
            )
            pl.grid(row=idx, column=1, sticky="ew", padx=(0, 12), pady=7)
            path_labels.append(pl)

            ttk.Button(
                table,
                text="Open",
                style="Secondary.TButton",
                command=lambda p=path: open_path(p),
            ).grid(row=idx, column=2, sticky="e", pady=5)

        note_card = ttk.Frame(container, style="Card.TFrame", padding=18)
        note_card.pack(fill="x", padx=4, pady=(0, 10))
        ttk.Label(note_card, text="Known External Limitations (2 of 54 AMCs)", style="SectionTitle.TLabel").pack(anchor="w", pady=(0, 8))

        limitations_lbl = tk.Label(
            note_card,
            text=(
                "• Kotak Mahindra Mutual Fund: Protected by Radware/Perfdrive hCaptcha.\n"
                "  To check manually, select Kotak in Tab 1 and enable 'Show visible browser window (--headed)'.\n\n"
                "• Mahindra Manulife Mutual Fund: Renders an empty SPA shell with encrypted API payloads.\n\n"
                "All other 52 / 54 AMCs (96.3%) are verified downloading genuine %PDF- addendums & notices."
            ),
            bg=BG_CARD,
            fg=FG_TEXT,
            font=("Segoe UI", 10),
            anchor="w",
            justify="left",
            wraplength=760,
        )
        limitations_lbl.pack(fill="x", anchor="w")

        def _on_canvas_configure(event):
            canvas.itemconfigure(win_id, width=event.width)
            wrap_path = max(200, event.width - 420)
            for lbl in path_labels:
                lbl.configure(wraplength=wrap_path)
            limitations_lbl.configure(wraplength=max(260, event.width - 60))

        def _on_container_configure(_event):
            canvas.configure(scrollregion=canvas.bbox("all"))

        def _on_mousewheel(event):
            canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")

        canvas.bind("<Configure>", _on_canvas_configure)
        container.bind("<Configure>", _on_container_configure)
        canvas.bind("<Enter>", lambda _e: canvas.bind_all("<MouseWheel>", _on_mousewheel))
        canvas.bind("<Leave>", lambda _e: canvas.unbind_all("<MouseWheel>"))

    # ------------------------------------------------------------------
    # Running main.py & Streaming Logs
    # ------------------------------------------------------------------
    def _build_command(self) -> List[str]:
        if getattr(sys, "frozen", False):
            # When packaged as an .exe, re-invoke self in headless CLI mode
            cmd = [sys.executable, "--run-cli"]
        else:
            cmd = [sys.executable, "-u", os.path.join(self.app_root, "main.py")]
        mode = self._selected_stop_mode_key()
        cmd.extend(["--stop-mode", mode])

        max_val = self.max_per_amc_var.get().strip()
        if max_val.isdigit() and int(max_val) > 0:
            cmd.extend(["--max-per-amc", max_val])

        days_val = self.days_var.get().strip()
        if days_val.isdigit() and int(days_val) > 0:
            cmd.extend(["--days", days_val])

        if mode == "from_date" and self.from_date_var.get().strip():
            cmd.extend(["--from-date", self.from_date_var.get().strip()])

        ex_val = self.stop_existing_var.get().strip()
        if ex_val.isdigit() and int(ex_val) > 0:
            cmd.extend(["--stop-after-existing", ex_val])

        if self.strict_date_var.get():
            cmd.append("--strict-date")

        amc_sel = self.amc_filter_var.get().strip()
        if amc_sel and amc_sel != "ALL Enabled AMCs":
            # Extract [amc_id] if chosen from dropdown, otherwise pass raw text
            if "[" in amc_sel and amc_sel.endswith("]"):
                amc_id = amc_sel.rsplit("[", 1)[1][:-1].strip()
                cmd.extend(["--amc", amc_id])
            else:
                cmd.extend(["--amc", amc_sel])

        limit_val = self.limit_var.get().strip()
        if limit_val.isdigit() and int(limit_val) > 0:
            cmd.extend(["--limit", limit_val])

        if not self.screenshots_var.get():
            cmd.append("--no-screenshots")
        if self.headed_var.get():
            cmd.append("--headed")
        if self.dry_run_var.get():
            cmd.append("--dry-run")
        if self.force_var.get():
            cmd.append("--force")

        return cmd

    def _start_run(self) -> None:
        if self.is_running:
            return
        cmd = self._build_command()
        self.log_text.delete("1.0", tk.END)
        self._append_log(f"$ {' '.join(cmd)}\n" + "=" * 72 + "\n")
        self.is_running = True
        self.btn_start.configure(state="disabled")
        self.btn_stop.configure(state="normal")
        self.status_badge.configure(text="●  Running...", fg="#FDE68A")
        self.progress.start(12)

        def worker():
            try:
                env = os.environ.copy()
                env["PYTHONIOENCODING"] = "utf-8"
                self.proc = subprocess.Popen(
                    cmd,
                    cwd=self.app_root,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    env=env,
                    creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
                )
                assert self.proc.stdout is not None
                for line in self.proc.stdout:
                    self.log_queue.put(line)
                rc = self.proc.wait()
                self.log_queue.put(f"\n[Process exited with code {rc}]\n")
                self.log_queue.put(f"__DONE__:{rc}")
            except Exception as exc:
                self.log_queue.put(f"\n[ERROR] Failed to launch downloader: {exc}\n")
                self.log_queue.put("__DONE__:-1")
            finally:
                self.proc = None

        threading.Thread(target=worker, daemon=True).start()

    def _stop_run(self) -> None:
        if self.proc is not None:
            try:
                self.proc.terminate()
                self._append_log("\n[!] Stopping run...\n")
            except Exception:
                pass

    def _append_log(self, text: str) -> None:
        self.log_text.insert(tk.END, text)
        self.log_text.see(tk.END)

    def _poll_log_queue(self) -> None:
        try:
            while True:
                msg = self.log_queue.get_nowait()
                if msg.startswith("__DONE__:"):
                    rc = msg.split(":", 1)[1]
                    self.is_running = False
                    self.btn_start.configure(state="normal")
                    self.btn_stop.configure(state="disabled")
                    self.progress.stop()
                    if rc == "0":
                        self.status_badge.configure(text="●  Completed", fg="#7FE3B2")
                    else:
                        self.status_badge.configure(text="●  Stopped / Error", fg="#FCA5A5")
                else:
                    self._append_log(msg)
        except queue.Empty:
            pass
        self.after(100, self._poll_log_queue)

    def _on_close(self) -> None:
        if self.is_running and self.proc is not None:
            if not messagebox.askyesno("Run in Progress", "A download run is active. Stop it and close?"):
                return
            self._stop_run()
        self.destroy()


def _run_cli_subprocess_mode(argv: List[str]) -> int:
    """Allows the packaged .exe to run the CLI downloader without opening a second GUI."""
    import argparse
    import main as cli_main

    if sys.platform == "win32":
        try:
            sys.stdout.reconfigure(encoding="utf-8")
            sys.stderr.reconfigure(encoding="utf-8")
        except Exception:
            pass

    parser = argparse.ArgumentParser()
    parser.add_argument("--amc", type=str, default=None)
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--stop-mode", type=str, default="count", choices=VALID_STOP_MODES)
    parser.add_argument("--days", type=int, default=None)
    parser.add_argument("--from-date", type=str, default=None)
    parser.add_argument("--max-per-amc", type=int, default=None)
    parser.add_argument("--strict-date", action="store_true")
    parser.add_argument("--stop-after-existing", type=int, default=0)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--headed", action="store_true")
    parser.add_argument("--no-screenshots", action="store_true")
    args = parser.parse_args(argv)

    cli_main.run_daily_download(
        amc_filter=args.amc,
        limit=args.limit,
        stop_mode=args.stop_mode,
        from_date_str=args.from_date,
        days=args.days,
        max_per_amc=args.max_per_amc,
        strict_date=args.strict_date,
        stop_after_existing=args.stop_after_existing,
        dry_run=args.dry_run,
        force=args.force,
        headless=not args.headed,
        screenshots=not args.no_screenshots,
    )
    return 0


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--run-cli":
        sys.exit(_run_cli_subprocess_mode(sys.argv[2:]))
    app = AMCAddendumGUI()
    app.mainloop()
