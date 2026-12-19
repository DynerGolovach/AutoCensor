#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""AutoCensor: глушение мата в видео.

Запуск: python auto_censor.py
Проверка без GUI: python auto_censor.py --check
Подготовка FFmpeg: python auto_censor.py --prepare
"""

from __future__ import annotations

import argparse
import ctypes
from dataclasses import replace
import math
import os
import queue
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
import tkinter as tk

os.environ.setdefault("OPENBLAS_NUM_THREADS","1")

from winter_ui import Lights, Snow, palette
from intro_ui import Intro, portrait
from studio import Studio
from navigation import Navigation, round_buttons
from preferences import Preferences, valid
from appearance import Appearance, AppearanceDialog
from PIL import ImageTk

from censor_core import (
    APP_DIR,
    BAD_WORDS_PATH,
    VIDEO_EXTENSIONS,
    CancelledError,
    ProcessingError,
    WordHit,
    ensure_bad_words_file,
    ensure_ffmpeg,
    find_tool,
    format_timecode,
    load_bad_words,
    relocate_video,
    process_video,
    probe_cuda,
    self_check,
)

try:
    import numpy as _numpy
except ImportError:  # pragma: no cover
    _numpy = None


# ---------------------------------------------------------------------------
# Палитра и вспомогательные функции
# ---------------------------------------------------------------------------

BG = "#090909"
PANEL = "#161616"
PANEL_ALT = "#101010"
INPUT = "#0d0d0d"
BORDER = "#343434"
FG = "#faf9f4"
MUTED = "#aeada7"
SETTINGS_FILE = APP_DIR / "appearance.json"
SUCCESS = "#c6e7a1"
WARNING = "#ffbd59"
DANGER = "#ff8276"
DANGER_BG = "#301b18"

FONT_UI = ("Segoe UI", 10)
FONT_SMALL = ("Segoe UI", 9)
FONT_BOLD = ("Segoe UI Semibold", 10)
FONT_SECTION = ("Segoe UI Semibold", 11)
FONT_TITLE = ("Segoe UI Black", 20)
FONT_MONO = ("Consolas", 10)


def enable_dpi_awareness() -> None:
    if os.name != "nt":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def open_with_default(path: Path) -> None:
    path = Path(path)
    if os.name == "nt":
        os.startfile(str(path))  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path)])


def human_size(size: int) -> str:
    value = float(size)
    for unit in ("Б", "КБ", "МБ", "ГБ"):
        if value < 1024 or unit == "ГБ":
            return f"{value:.1f} {unit}" if unit != "Б" else f"{int(value)} {unit}"
        value /= 1024.0
    return f"{value:.1f} ГБ"


# ---------------------------------------------------------------------------
# Приложение
# ---------------------------------------------------------------------------

class AutoCensorApp:
    def __init__(self, root: tk.Tk, settings=None) -> None:
        self.root = root
        self.settings = settings or Appearance.load(SETTINGS_FILE)
        self.badges = []
        self.ui_queue: queue.Queue[tuple[str, tuple]] = queue.Queue()
        self.cancel_event = threading.Event()
        self.processing = False
        self.closing = False
        self.exit_dialog = None
        self.save_job = None
        self.preferences = Preferences()
        self.save_dir = self.preferences.data.get("save_dir","")
        self.last_output: Path | None = None
        self.last_source_dir: Path | None = None
        self.hit_count = 0
        self.worker: threading.Thread | None = None

        self.source_var = tk.StringVar()
        self.model_var = tk.StringVar(value="small")
        self.device_var = tk.StringVar(value="auto")
        self.open_start_var = tk.StringVar(value="0")
        self.open_end_var = tk.StringVar(value="0")
        self.filter_var = tk.StringVar(value="Только мат")
        self.saved_vars = {name:getattr(self,name) for name in
                           ("model_var","device_var","open_start_var","open_end_var","filter_var")}
        self.preferences.restore(self.saved_vars)
        directory = self.preferences.data.get("input_dir")
        if isinstance(directory,str) and directory:
            self.last_source_dir = Path(directory)
        self.status_var = tk.StringVar(value="Готов к работе")
        self.percent_var = tk.StringVar(value="0%")
        self.hits_count_var = tk.StringVar(value="0")
        self.elapsed = tk.StringVar(value="00:00")
        self.target_progress = 0.0
        self.started = time.monotonic()
        self.edges = self._read_settings()
        self.edge_target = self.edges
        self.effects = self.settings.effects
        self.scene_time = 0.0
        self.last_frame = time.monotonic()
        self.last_second = -1
        self.fast_until = 0.0
        self.wave_pointer = None
        self.last_wave_pointer = None
        self.wave_lines = []
        self.scene_title = "Выберите видео"
        self.scene_caption = "Нажмите здесь или используйте Ctrl + O"
        self.dict_var = tk.StringVar(value="Корней в словаре: —")
        self.ffmpeg_var = tk.StringVar(value="FFmpeg: проверка…")
        self.file_info_var = tk.StringVar(value="MP4   /   MKV   /   MOV   /   TS")

        ensure_bad_words_file()
        self._build_style()
        if os.name == "nt":
            # Тёмная системная рамка на поддерживаемых версиях Windows.
            try:
                self.root.update_idletasks()
                hwnd = ctypes.windll.user32.GetParent(self.root.winfo_id())
                dark = ctypes.c_int(1)
                ctypes.windll.dwmapi.DwmSetWindowAttribute(
                    hwnd, 20, ctypes.byref(dark), ctypes.sizeof(dark))
            except (OSError, AttributeError):
                pass
        self.lights = Lights(root)
        self.nav = Navigation(self,BG)
        saved = self.preferences.data
        if isinstance(saved.get("cover_prompt"),str):
            self.nav.covers.prompt = saved["cover_prompt"]
        if isinstance(saved.get("cover_dir"),str) and saved["cover_dir"]:
            self.nav.covers.folder = Path(saved["cover_dir"])
        for var in self.saved_vars.values():
            var.trace_add("write",self.schedule_save)
        self._build_ui()
        self._refresh_appearance()
        self._refresh_dictionary_info()
        self._refresh_ffmpeg_info()

        self.root.title("AutoCensor  /  Автоцензор видео")
        self.root.configure(bg=BG)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self._center_window()
        size = saved.get("window")
        if isinstance(size,list) and len(size)==2 and all(type(n) is int and n>0 for n in size):
            w,h = min(size[0],root.winfo_screenwidth()-32),min(size[1],root.winfo_screenheight()-78)
            root.geometry(f"{w}x{h}+{max(0,(root.winfo_screenwidth()-w)//2)}+{max(0,(root.winfo_screenheight()-h)//2-12)}")
        if saved.get("maximized") is True:
            root.bind("<Map>",self.restore_maximized,add="+")
        for key,action in (("<Control-o>",self.browse_btn.invoke),("<Control-Return>",self.start_btn.invoke),
                           ("<Control-Shift-S>",self._save_as)):
            self.root.bind(key,lambda _,fn=action:fn() if self.nav.current is self.nav.home else None)
        self.root.after(20, self._animate)
        self.root.after(100, self._poll_queue)

    def restore_maximized(self,event):
        if event.widget is self.root and not getattr(self,"restored",False):
            self.restored = True
            self.root.after_idle(lambda:self.root.state("zoomed"))

    def schedule_save(self,*_):
        if self.save_job:
            self.root.after_cancel(self.save_job)
        self.save_job = self.root.after(750,self.save_preferences)

    def save_preferences(self):
        if self.save_job:
            self.root.after_cancel(self.save_job)
            self.save_job = None
        studio = self.nav.studio
        covers = self.nav.covers
        values = {name:var.get() for name,var in self.saved_vars.items() if valid(name,var.get())}
        values.update(input_dir=str(self.last_source_dir or ""),save_dir=self.save_dir,cover_prompt=covers.prompt,
                      cover_dir=str(covers.folder or ""))
        if self.root.state()=="normal":
            values.update(window=[self.root.winfo_width(),self.root.winfo_height()],maximized=False)
        elif self.root.state()=="zoomed":
            values["maximized"] = True
        if studio:
            values.update(layouts=studio.layouts,webcam=studio.webcam,quality=studio.preferred_quality,
                          interval=studio.interval,studio_dir=studio.input_dir)
            if studio.source.get():
                values["titles"] = [studio.source.get(),studio.streamer,studio.hero,studio.story]
        try:
            self.preferences.save(values,studio.key.get().strip() if studio else None)
            return True
        except OSError:
            self._append_log("Не удалось сохранить настройки или защитить ключ Windows.","warn")
            return False

    # ------------------------------------------------------------------
    # Стили
    # ------------------------------------------------------------------
    def _build_style(self) -> None:
        accent = self.settings.accent
        self.tones = palette(PANEL, accent)
        hover = palette(accent, "#ffffff")[9]
        self.wave_glow = palette(self.tones[8], hover)
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass

        self.root.option_add("*TCombobox*Listbox.background", INPUT)
        self.root.option_add("*TCombobox*Listbox.foreground", FG)
        self.root.option_add("*TCombobox*Listbox.selectBackground", accent)
        self.root.option_add("*TCombobox*Listbox.selectForeground", BG)
        self.root.option_add("*TCombobox*Listbox.font", FONT_UI)

        style.configure("TFrame", background=BG)
        style.configure("Panel.TFrame", background=PANEL)
        style.configure("TLabel", background=BG, foreground=FG, font=FONT_UI)
        style.configure("Muted.TLabel", background=BG, foreground=MUTED, font=FONT_SMALL)
        style.configure("Panel.TLabel", background=PANEL, foreground=FG, font=FONT_UI)

        style.configure(
            "TButton", background="#252525", foreground=FG,
            lightcolor=BORDER, darkcolor=BORDER, relief="flat",
            bordercolor=BORDER, focusthickness=0, padding=(12, 8),
            font=FONT_BOLD,
        )
        style.map(
            "TButton",
            background=[("disabled", PANEL), ("active", self.tones[4])],
            foreground=[("disabled", "#888888"), ("active", accent)],
        )
        style.configure(
            "Accent.TButton", background=accent, foreground=BG,
            lightcolor=accent, darkcolor=accent,
            bordercolor=accent, focusthickness=0, padding=(14, 11),
            font=("Segoe UI Semibold", 10),
        )
        style.map(
            "Accent.TButton",
            background=[("pressed", self.tones[17]), ("active", hover)],
            foreground=[("!disabled", BG)],
        )
        style.configure(
            "Danger.TButton", background=DANGER_BG, foreground=DANGER,
            bordercolor="#4a2530", focusthickness=0, padding=(12, 9),
            font=FONT_BOLD,
        )
        style.map(
            "Danger.TButton",
            background=[("active", "#38202a"), ("disabled", "#1b151a")],
            foreground=[("disabled", "#6f4b53")],
        )

        style.configure(
            "Dark.TEntry", fieldbackground=INPUT, foreground=FG,
            insertcolor=FG, bordercolor=BORDER, lightcolor=BORDER,
            darkcolor=BORDER, padding=8,
        )
        style.map(
            "Dark.TEntry",
            fieldbackground=[("readonly", INPUT)],
            foreground=[("readonly", FG)],
            bordercolor=[("focus", accent), ("active", self.tones[12])],
        )
        style.configure(
            "Dark.TCombobox", fieldbackground=INPUT, background=INPUT,
            foreground=FG, arrowcolor=MUTED, bordercolor=BORDER,
            lightcolor=BORDER, darkcolor=BORDER, padding=6,
        )
        style.map(
            "Dark.TCombobox",
            fieldbackground=[("readonly", INPUT)],
            selectbackground=[("readonly", INPUT)],
            selectforeground=[("readonly", FG)],
            bordercolor=[("focus", accent), ("active", self.tones[12])],
        )
        style.configure(
            "Dark.TSpinbox", fieldbackground=INPUT, background=INPUT, foreground=FG,
            insertcolor=accent,
            arrowcolor=MUTED, bordercolor=BORDER, lightcolor=BORDER,
            darkcolor=BORDER, padding=6,
        )
        style.map("Dark.TSpinbox", bordercolor=[("focus", accent), ("active", self.tones[12])])

        style.configure(
            "Censor.Horizontal.TProgressbar",
            troughcolor=BORDER, background=accent, lightcolor=accent,
            darkcolor=accent, bordercolor=BORDER, thickness=6, arrowsize=6,
        )
        style.configure(
            "Vertical.TScrollbar", background=BORDER, troughcolor=PANEL,
            lightcolor=BORDER, darkcolor=BORDER,
            bordercolor=PANEL, arrowcolor=MUTED, width=12,
        )
        style.map("Vertical.TScrollbar", background=[("active", "#515151")])

        style.configure(
            "Treeview", background=PANEL_ALT, fieldbackground=PANEL_ALT,
            foreground=FG, borderwidth=0, rowheight=27, font=FONT_UI,
        )
        style.map(
            "Treeview",
            background=[("selected", self.tones[4])],
            foreground=[("selected", accent)],
        )
        style.configure(
            "Treeview.Heading", background="#222222", foreground=MUTED,
            lightcolor=BORDER, darkcolor=BORDER, bordercolor=BORDER,
            borderwidth=0, relief="flat", padding=(8, 7),
            font=FONT_SMALL,
        )
        style.map("Treeview.Heading", background=[("active", BORDER)])
        style.configure("Nav.TButton",padding=(12,5),font=FONT_BOLD)
        round_buttons(self.root,style,"TButton",("#292929",self.tones[4],self.tones[7],"#1b1b1b"))
        round_buttons(self.root,style,"Accent.TButton",(accent,hover,self.tones[17],PANEL))
        round_buttons(self.root,style,"Danger.TButton",(DANGER_BG,"#48202b","#572131","#1b151a"))

    # ------------------------------------------------------------------
    # Разметка
    # ------------------------------------------------------------------
    def _center_window(self) -> None:
        self.root.update_idletasks()
        screen_w = self.root.winfo_screenwidth()
        screen_h = self.root.winfo_screenheight()
        width = min(max(1160, self.root.winfo_reqwidth()), screen_w - 32)
        height = min(max(800, self.root.winfo_reqheight()), screen_h - 85)
        x = max(0, (screen_w - width) // 2)
        y = max(0, (screen_h - height) // 2 - 12)
        self.root.geometry(f"{width}x{height}+{x}+{y}")
        self.root.minsize(min(width, 1050), min(height, max(720,self.root.winfo_reqheight())))

    def _card(self, parent: tk.Misc) -> tk.Frame:
        return self.lights.card(tk.Frame(
            parent, bg=PANEL, highlightbackground=BORDER,
            highlightthickness=1, bd=0,
        ))

    def _section(self, parent: tk.Misc, text: str) -> tk.Frame:
        line = tk.Frame(parent, bg=PANEL)
        number, title = text.split(maxsplit=1)
        badge = tk.Label(line, text=number, padx=6, font=("Consolas", 10, "bold"))
        badge.pack(side="left", padx=(0, 9))
        self.badges.append(badge)
        tk.Label(line, text=title, bg=PANEL, fg=FG, font=FONT_SECTION).pack(side="left")
        return line

    def _build_ui(self) -> None:
        outer = self.nav.home
        outer.grid_columnconfigure(0, weight=0, minsize=360)
        outer.grid_columnconfigure(1, weight=1)
        outer.grid_rowconfigure(1, weight=1)

        header = tk.Frame(outer, bg=BG)
        header.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 10))
        self.icon = tk.PhotoImage(width=40, height=40)
        tk.Label(header, image=self.icon, bg=BG, bd=0).pack(side="left", padx=(0, 10))
        tk.Label(header, text="Auto", bg=BG, fg=FG, padx=0, font=FONT_TITLE).pack(side="left")
        self.brand = tk.Label(header, text="Censor", bg=BG, padx=0, font=FONT_TITLE)
        self.brand.pack(side="left")
        self.studio_btn = self.lights.button(ttk.Button(
            header, text="✂   Монтаж Dota 2", command=self._open_studio))
        self.studio_btn.pack(side="left", padx=(22, 0))
        ttk.Style(self.root).configure("Gear.TButton", font=("Segoe UI Symbol", 15),
                                       padding=(6, 2))
        self.gear = self.lights.button(ttk.Button(
            header, text="⚙", width=3, style="Gear.TButton", command=self._open_appearance))
        self.gear.pack(side="right", padx=(10, 0))
        self.lights.button(ttk.Button(header, textvariable=self.dict_var,
                                      command=self._open_dictionary)).pack(side="right")
        self.effects_btn = self.lights.button(ttk.Button(
            header, text="❄  Эффекты: вкл", command=self._toggle_effects))
        self.effects_btn.pack(side="right", padx=(0, 10))
        self.banner = Snow(header, banner=True)
        self.banner.pack(side="left", fill="x", expand=True, padx=18)

        left = self._card(outer)
        left.grid(row=1, column=0, sticky="nsew", padx=(0, 14))
        left.grid_columnconfigure(0, weight=1)
        self._build_left_panel(left)

        right = tk.Frame(outer, bg=BG)
        right.grid(row=1, column=1, sticky="nsew")
        right.grid_columnconfigure(0, weight=1)
        right.grid_rowconfigure(1, weight=3)
        right.grid_rowconfigure(2, weight=2)
        self._build_right_panel(right)

        footer = tk.Frame(outer, bg=BG)
        footer.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(10, 0))
        footer.grid_columnconfigure(0, weight=1)
        tk.Label(
            footer, textvariable=self.ffmpeg_var, bg=BG, fg=MUTED,
            font=FONT_SMALL, anchor="w",
        ).grid(row=0, column=0, sticky="w")
        tk.Label(
            footer, text="Ctrl + O   Выбрать видео       Ctrl + Enter   Начать обработку",
            bg=BG, fg=MUTED, font=FONT_SMALL, anchor="e",
        ).grid(row=0, column=1, sticky="e")

    def _build_left_panel(self, left: tk.Frame) -> None:
        pad = {"padx": 18}
        row = 0

        self._section(left, "01    Исходное видео").grid(
            row=row, column=0, sticky="ew", pady=(11, 5), **pad
        )
        left.grid_rowconfigure(row, weight=1)
        row += 1
        file_row = tk.Frame(left, bg=PANEL)
        file_row.grid(row=row, column=0, sticky="ew", **pad)
        file_row.grid_columnconfigure(0, weight=1)
        self.file_entry = ttk.Entry(
            file_row, textvariable=self.source_var, state="readonly",
            style="Dark.TEntry",
        )
        self.file_entry.grid(row=0, column=0, sticky="ew")
        self.file_hint = tk.Label(self.file_entry, text="Видео не выбрано", bg=INPUT,
                                  fg=MUTED, font=FONT_SMALL, cursor="hand2")
        self.file_hint.place(x=7, rely=.5, anchor="w")
        self.file_hint.bind("<Button-1>", lambda _: self.browse_btn.invoke())
        self.browse_btn = ttk.Button(
            file_row, text="Выбрать…", command=self._choose_file, cursor="hand2",
        )
        self.browse_btn.grid(row=0, column=1, padx=(8, 0))
        row += 1
        tk.Label(
            left, textvariable=self.file_info_var, bg=PANEL, fg=MUTED,
            font=FONT_SMALL, anchor="w", wraplength=315, justify="left",
        ).grid(row=row, column=0, sticky="ew", pady=(6, 0), **pad)
        row += 1

        tk.Frame(left, bg=BORDER, height=1).grid(
            row=row, column=0, sticky="ew", pady=(8, 0), **pad
        )
        row += 1

        self._section(left, "02    Распознавание").grid(
            row=row, column=0, sticky="ew", pady=(7, 5), **pad
        )
        left.grid_rowconfigure(row, weight=2)
        row += 1
        settings = tk.Frame(left, bg=PANEL)
        settings.grid(row=row, column=0, sticky="ew", **pad)
        settings.grid_columnconfigure(0, weight=1)
        settings.grid_columnconfigure(1, weight=1)

        tk.Label(
            settings, text="Модель", bg=PANEL, fg=MUTED, font=FONT_SMALL,
            anchor="w",
        ).grid(row=0, column=0, sticky="w")
        tk.Label(
            settings, text="Устройство", bg=PANEL, fg=MUTED, font=FONT_SMALL,
            anchor="w",
        ).grid(row=0, column=1, sticky="w", padx=(8, 0))

        self.model_combo = ttk.Combobox(
            settings, textvariable=self.model_var, values=("base", "small", "medium"),
            state="readonly", style="Dark.TCombobox", width=12,
        )
        self.model_combo.grid(row=1, column=0, sticky="ew", pady=(4, 0))
        self.device_combo = ttk.Combobox(
            settings, textvariable=self.device_var, values=("auto", "cuda", "cpu"),
            state="readonly", style="Dark.TCombobox", width=12,
        )
        self.device_combo.grid(row=1, column=1, sticky="ew", pady=(4, 0), padx=(8, 0))
        row += 1
        tk.Frame(left, bg=BORDER, height=1).grid(
            row=row, column=0, sticky="ew", pady=(8, 0), **pad
        )
        row += 1

        self._section(left, "03    Глушение слова").grid(
            row=row, column=0, sticky="ew", pady=(7, 5), **pad
        )
        left.grid_rowconfigure(row, weight=2)
        row += 1
        self.filter_combo = ttk.Combobox(
            left, textvariable=self.filter_var, values=("Только мат", "Весь словарь"),
            state="readonly", style="Dark.TCombobox", font=FONT_UI,
        )
        self.filter_combo.grid(row=row, column=0, sticky="ew", pady=(0, 8), **pad)
        row += 1
        edges = tk.Frame(left, bg=PANEL)
        edges.grid(row=row, column=0, sticky="ew", **pad)
        edges.grid_columnconfigure(0, weight=1)
        edges.grid_columnconfigure(1, weight=1)

        tk.Label(
            edges, text="Начало со звуком, %", bg=PANEL, fg=MUTED,
            font=FONT_SMALL, anchor="w",
        ).grid(row=0, column=0, sticky="w")
        tk.Label(
            edges, text="Конец со звуком, %", bg=PANEL, fg=MUTED,
            font=FONT_SMALL, anchor="w",
        ).grid(row=0, column=1, sticky="w", padx=(8, 0))
        self.open_start_spin = ttk.Spinbox(
            edges, from_=0, to=45, increment=1, textvariable=self.open_start_var,
            style="Dark.TSpinbox", justify="center", width=8,
        )
        self.open_start_spin.grid(row=1, column=0, sticky="ew", pady=(4, 0))
        self.open_end_spin = ttk.Spinbox(
            edges, from_=0, to=45, increment=1, textvariable=self.open_end_var,
            style="Dark.TSpinbox", justify="center", width=8,
        )
        self.open_end_spin.grid(row=1, column=1, sticky="ew", pady=(4, 0), padx=(8, 0))
        row += 1
        self.wave = tk.Canvas(left, height=68, width=1, bg=INPUT, highlightthickness=0)
        self.wave.grid(row=row, column=0, sticky="ew", pady=(10, 0), **pad)
        self.wave.bind("<Configure>", lambda _: self._draw_wave())
        self.wave.bind("<Motion>", self._wave_motion)
        self.wave.bind("<Leave>", self._wave_motion)
        left.grid_rowconfigure(row, weight=1)
        for var in (self.open_start_var, self.open_end_var):
            var.trace_add("write", self._update_edges)
        row += 1
        tk.Label(left, text="Слова короче 0,25 с глушатся целиком.",
                 bg=PANEL, fg=MUTED, font=FONT_SMALL, anchor="w").grid(
                     row=row, column=0, sticky="ew", pady=(6, 0), **pad)
        row += 1

        tk.Frame(left, bg=BORDER, height=1).grid(
            row=row, column=0, sticky="ew", pady=(6, 0), **pad
        )
        row += 1

        left.grid_rowconfigure(row, weight=2, minsize=12)
        row += 1
        self.start_btn = ttk.Button(
            left, text="▶    Начать обработку", style="Accent.TButton", cursor="hand2",
            command=self._start_processing,
        )
        self.start_btn.grid(row=row, column=0, sticky="ew", **pad)
        self.cancel_btn = ttk.Button(
            left, text="Остановить", style="Danger.TButton",
            command=self._cancel_processing, state="disabled",
        )
        self.cancel_btn.grid(row=row, column=0, sticky="ew", **pad)
        self.cancel_btn.grid_remove()
        row += 1

        self.folder_btn = ttk.Button(
            left, text="Открыть папку видео", command=self._open_output_folder,
            state="disabled",
        )
        self.folder_btn.grid(row=row, column=0, sticky="ew", pady=(6, 10), **pad)
        for button in (self.browse_btn, self.start_btn, self.cancel_btn, self.folder_btn):
            self.lights.button(button)

    def _update_edges(self, *_args) -> None:
        try:
            self.edge_target = self._read_settings()
        except ValueError:
            return

    def _ease_wave(self) -> None:
        self.edges = tuple(b if abs(b-a) < .1 or not self.effects else a + .46 * (b-a)
                           for a, b in zip(self.edges, self.edge_target))
        self._draw_wave()

    def _wave_motion(self, event):
        self.wave_pointer = event.x if event.type == tk.EventType.Motion else None

    def _wave_shimmer(self):
        pointer = self.wave_pointer if self.effects else None
        if pointer == self.last_wave_pointer:
            return
        self.last_wave_pointer = pointer
        for item, x in self.wave_lines:
            shade = max(0, 20 - abs(x-pointer)//3) if pointer is not None else 0
            self.wave.itemconfigure(item, fill=self.wave_glow[shade])

    def _draw_wave(self) -> None:
        wave = self.wave
        wave.delete("all")
        self.wave_lines = []
        self.last_wave_pointer = None
        width = wave.winfo_width() - 24
        if width < 10:
            return
        start, end = self.edges
        x1, x2 = 12 + width * start / 100, 12 + width * (1 - end / 100)
        wave.create_rectangle(x1, 5, x2, 43, fill=self.tones[3], outline="")
        for i in range(0, width, 5):
            x = i + 12
            height = 4 + 11 * abs(math.sin(i * .32) * math.cos(i * .047))
            muted = x1 <= x < x2
            item = wave.create_line(x, 24-height, x, 24+height, width=3,
                                    fill=self.wave_glow[0] if muted else FG)
            if muted:
                self.wave_lines.append((item, x))
        wave.create_line(x1, 24, x2, 24, fill=self.settings.accent, width=2)
        wave.create_text(12 + width/2, 55, text=f"Тишина  ·  {round(100-start-end, 1):g}%",
                         font=FONT_SMALL, fill=self.settings.accent)

    def _toggle_effects(self) -> None:
        self._apply_appearance(replace(self.settings, effects=not self.effects))

    def _open_studio(self):
        if self.processing or self.nav.current is not self.nav.home:
            return
        if self.nav.studio is None:
            self.nav.studio = Studio(self)
        studio = self.nav.studio
        studio.model,studio.device = self.model_var.get(),self.device_var.get()
        source = self.source_var.get()
        if source and source!=studio.source.get() and source!=getattr(self,"last_source",""):
            if not studio.analysis or messagebox.askyesno("Монтаж","Заменить текущий монтаж новым видео?"):
                studio.set_source(Path(source))
        self.last_source = source
        self.nav.show(studio)

    def _open_appearance(self):
        self.nav.open_panel(AppearanceDialog(self.nav.host,self.settings,self._apply_appearance),"Оформление")

    def _apply_appearance(self, settings):
        try:
            settings.save(SETTINGS_FILE)
        except OSError as exc:
            messagebox.showerror("Оформление", f"Не удалось сохранить настройки:\n{exc}")
            return False
        previous = self.settings
        self.settings = settings
        if settings.accent != previous.accent:
            self._build_style()
            studio = self.nav.studio
            if studio:
                studio.accent = settings.accent
                widgets = [studio]
                while widgets:
                    widget = widgets.pop()
                    widgets.extend(widget.winfo_children())
                    if isinstance(widget,tk.Label) and widget["fg"]==previous.accent:
                        widget.configure(fg=settings.accent)
                studio.draw()
        self._refresh_appearance(settings.photo != previous.photo)
        return True

    def _refresh_appearance(self, update_photo=True):
        accent = self.settings.accent
        self.icon.put(accent, to=(0, 0, 40, 40))
        for i, h in enumerate((5, 10, 14, 8, 4)):
            self.icon.put(BG, to=(6+i*6, 20-h, 10+i*6, 20+h))
        self.root.iconphoto(True, self.icon)
        for badge in self.badges:
            badge.configure(bg=self.tones[3], fg=accent)
        self.brand.configure(fg=accent)
        self.percent_label.configure(fg=accent)
        self.counter.configure(bg=accent)
        self.log_text.configure(selectbackground=accent)
        self.log_text.tag_configure("hit", foreground=accent)
        self.meter.itemconfigure("all", fill=accent)
        self.lights.set_theme(accent)
        self._draw_wave()
        if update_photo:
            photo = portrait((170, 150), PANEL, photo=self.settings.photo)
            self.side_photo = ImageTk.PhotoImage(photo, master=self.side_label)
            self.side_label.configure(image=self.side_photo)
        self.effects = self.settings.effects
        self.effects_btn.configure(text="❄  Эффекты: " + ("вкл" if self.effects else "выкл"))
        for canvas in (self.banner, self.scene):
            canvas.set_theme(accent, self.effects and self.settings.snow)
        if not self.effects:
            self.lights.paint(False)
            self._wave_shimmer()

    def _scene_text(self, title, caption):
        self.scene_title, self.scene_caption = title, caption
        self.scene.dirty = True

    def _paint_scene(self):
        scene = self.scene
        if not scene.winfo_ismapped():
            return
        dirty = scene.dirty
        scene.paint(self.scene_time, self.effects)
        if dirty:
            scene.delete("labels")
            w, h = scene.width, scene.height
            x = max(18, w*.065)
            compact = w < 590 or h < 190
            if not compact:
                scene.create_line(x, h*.29, x+36, h*.29, fill=self.settings.accent, width=3, tags="labels")
            scene.create_text(x, h*.405, anchor="w", text=self.scene_title, fill=FG,
                              font=("Segoe UI", 15 if compact else 20, "bold"), tags="labels")
            scene.create_text(x, h*.405+31, anchor="w", text=self.scene_caption,
                              fill="#e1d8b8", font=FONT_SMALL if compact else FONT_UI,
                              tags="labels")

    def _animate(self) -> None:
        if self.closing:
            return
        if not self.nav.home.winfo_viewable():
            self.root.after(300, self._animate)
            return
        now = time.monotonic()
        if self.effects:
            if self.lights.moving:
                self.fast_until = now + .45
                self.lights.moving = False
            self.scene_time += min(.1, now - self.last_frame)
            self.lights.paint(True)
            self.banner.paint(self.scene_time, True)
            self._wave_shimmer()
        self.last_frame = now
        if self.effects or self.scene.dirty:
            self._paint_scene()
        if self.edges != self.edge_target:
            self._ease_wave()
        remaining = self.target_progress - float(self.progress["value"])
        if abs(remaining) > .05 and self.effects:
            self.progress["value"] = self.target_progress - remaining * .74
        elif remaining:
            self.progress["value"] = self.target_progress
        if self.processing:
            seconds = int(now - self.started)
            if seconds != self.last_second:
                self.last_second = seconds
                self.elapsed.set(f"{seconds//60:02}:{seconds%60:02}")
        phase = self.scene_time * (6 if self.processing else 2)
        for i, bar in enumerate(self.bars):
            h = 2 + (10 if self.processing else 5) * abs(math.sin(phase + i*.75))
            self.meter.coords(bar, 3+i*5, 14-h, 3+i*5, 14+h)
        fast = now < self.fast_until or self.edges != self.edge_target or abs(remaining) > .05
        # Учитываем время отрисовки и дискретность таймеров Windows.
        period = .014 if fast else .045 if self.processing else .030
        delay = max(2,round(1000*(period-time.monotonic()+now))) if self.effects else 80
        self.root.after(delay, self._animate)

    def _build_right_panel(self, right: tk.Frame) -> None:
        status_card = self._card(right)
        status_card.grid(row=0, column=0, sticky="ew", pady=(0, 12))
        status_card.grid_columnconfigure(0, weight=1)

        top = tk.Frame(status_card, bg=PANEL)
        top.grid(row=0, column=0, sticky="ew", padx=17, pady=(14, 5))
        top.grid_columnconfigure(1, weight=1)
        self.meter = tk.Canvas(top, width=45, height=28, bg=PANEL, highlightthickness=0)
        self.meter.grid(row=0, column=0, padx=(0, 10))
        self.bars = [self.meter.create_line(0, 0, 0, 0, width=3)
                     for _ in range(9)]
        tk.Label(
            top, textvariable=self.status_var, bg=PANEL, fg=FG,
            font=("Segoe UI Semibold", 11), anchor="w",
        ).grid(row=0, column=1, sticky="w")
        tk.Label(top, textvariable=self.elapsed, bg=PANEL, fg=MUTED,
                 font=FONT_MONO).grid(row=0, column=2, padx=10)
        self.percent_label = tk.Label(
            top, textvariable=self.percent_var, bg=PANEL,
            font=FONT_TITLE, anchor="e",
        )
        self.percent_label.grid(row=0, column=3, sticky="e")

        self.progress = ttk.Progressbar(
            status_card, style="Censor.Horizontal.TProgressbar",
            maximum=100, value=0,
        )
        self.progress.grid(row=1, column=0, sticky="ew", padx=17, pady=(2, 15))

        hits_card = self._card(right)
        hits_card.grid(row=1, column=0, sticky="nsew", pady=(0, 12))
        hits_card.grid_columnconfigure(0, weight=1)
        hits_card.grid_rowconfigure(1, weight=1)

        hits_header = tk.Frame(hits_card, bg=PANEL)
        hits_header.grid(row=0, column=0, sticky="ew", padx=16, pady=(13, 9))
        hits_header.grid_columnconfigure(0, weight=1)
        tk.Label(
            hits_header, text="Найденные слова", bg=PANEL, fg=FG,
            font=FONT_SECTION, anchor="w",
        ).grid(row=0, column=0, sticky="w")
        self.counter = tk.Label(
            hits_header, textvariable=self.hits_count_var, fg=BG,
            font=FONT_BOLD, padx=10,
        )
        self.counter.grid(row=0, column=1, sticky="e")

        tree_frame = tk.Frame(hits_card, bg=PANEL)
        tree_frame.grid(row=1, column=0, sticky="nsew", padx=16, pady=(0, 15))
        tree_frame.grid_columnconfigure(0, weight=1)
        tree_frame.grid_rowconfigure(0, weight=1)

        self.hits_tree = ttk.Treeview(
            tree_frame, columns=("time", "word", "root"), show="headings", height=4,
            selectmode="browse",
        )
        for col, title, size in (("time", "Таймкод", 120), ("word", "Слово", 200),
                                 ("root", "Совпадение", 130)):
            self.hits_tree.heading(col, text=title, anchor="w")
            self.hits_tree.column(col, width=size, minwidth=85, anchor="w")
        self.hits_tree.tag_configure("odd", background="#1c1c1c")
        self.hits_tree.tag_configure("even", background=PANEL_ALT)
        self.hits_tree.grid(row=0, column=0, sticky="nsew")

        scroll = ttk.Scrollbar(
            tree_frame, orient="vertical", command=self.hits_tree.yview,
            style="Vertical.TScrollbar",
        )
        scroll.grid(row=0, column=1, sticky="ns", padx=(7, 0))
        self.hits_tree.configure(yscrollcommand=scroll.set)
        self.scene = Snow(tree_frame)
        self.scene.place(x=0, y=0, relwidth=1, relheight=1)
        self.scene.configure(cursor="hand2")
        self.scene.bind("<ButtonRelease-1>", lambda _: self.browse_btn.invoke())

        log_card = self._card(right)
        log_card.grid(row=2, column=0, sticky="nsew")
        log_card.grid_columnconfigure(0, weight=1)
        log_card.grid_rowconfigure(1, weight=1)
        self.side_label = tk.Label(log_card, bg=PANEL, bd=0, cursor="hand2")
        self.side_label.grid(row=0, column=2, rowspan=2, padx=(0, 7), pady=4)
        self.side_label.bind("<Button-1>", lambda _: self._open_appearance())
        tk.Label(
            log_card, text="Журнал обработки", bg=PANEL, fg=FG,
            font=FONT_SECTION, anchor="w",
        ).grid(row=0, column=0, sticky="ew", padx=16, pady=(12, 7))
        self.log_text = tk.Text(
            log_card, height=4, width=1, bg=INPUT, fg=FG, insertbackground=FG,
            selectforeground=BG,
            relief="flat", bd=0, padx=10, pady=8, wrap="word", font=FONT_MONO,
            state="disabled",
        )
        self.log_text.grid(row=1, column=0, sticky="nsew", padx=(16, 7), pady=(0, 15))
        scroll = ttk.Scrollbar(log_card, command=self.log_text.yview)
        scroll.grid(row=1, column=1, sticky="ns", padx=(0, 16), pady=(0, 15))
        self.log_text.configure(yscrollcommand=scroll.set)
        self.log_text.tag_configure("info", foreground=MUTED)
        self.log_text.tag_configure("stage", foreground=FG)
        self.log_text.tag_configure("ok", foreground=SUCCESS)
        self.log_text.tag_configure("warn", foreground=WARNING)
        self.log_text.tag_configure("err", foreground=DANGER)
        self._append_log("Выберите видео, чтобы начать обработку.", "info")

    # ------------------------------------------------------------------
    # Вспомогательные действия интерфейса
    # ------------------------------------------------------------------
    def _refresh_dictionary_info(self) -> None:
        try:
            count = len(load_bad_words())
            self.dict_var.set(f"Словарь   /   {count}")
        except Exception as exc:
            self.dict_var.set(f"Ошибка словаря: {exc}")

    def _refresh_ffmpeg_info(self) -> None:
        path = find_tool("ffmpeg")
        if path:
            self.ffmpeg_var.set("●   FFmpeg готов")
        else:
            self.ffmpeg_var.set("FFmpeg: не найден — будет скачан автоматически при старте")

    def _choose_file(self) -> None:
        initial = self.last_source_dir or (Path.home() / "Videos")
        selected = filedialog.askopenfilename(
            title="Выберите видео",
            initialdir=str(initial),
            filetypes=[
                ("Видео", "*.mp4 *.mkv *.mov *.ts"),
                ("MP4", "*.mp4"),
                ("Matroska", "*.mkv"),
                ("QuickTime", "*.mov"),
                ("MPEG-TS", "*.ts"),
                ("Все файлы", "*.*"),
            ],
        )
        if not selected:
            return
        path = Path(selected)
        self.last_output = None
        self.source_var.set(str(path))
        self.file_hint.place_forget()
        self._scene_text("Видео выбрано", "Для запуска нажмите Ctrl + Enter")
        self.scene.place(x=0, y=0, relwidth=1, relheight=1)
        self.hits_tree.delete(*self.hits_tree.get_children())
        self.hit_count = 0
        self.hits_count_var.set("0")
        self.status_var.set("Готов к работе")
        self.target_progress = 0
        self.percent_var.set("0%")
        self.elapsed.set("00:00")
        self.file_entry.xview_moveto(1)
        self.last_source_dir = path.parent
        self.schedule_save()
        try:
            self.file_info_var.set(f"{path.suffix[1:].upper()}   /   {human_size(path.stat().st_size)}")
        except OSError:
            self.file_info_var.set(path.name)
        self.folder_btn.configure(state="normal")

    def _open_dictionary(self) -> None:
        try:
            path = ensure_bad_words_file()
            open_with_default(path)
            self._append_log(
                f"Открыт словарь {path.name}. Сохраните изменения — при запуске "
                "обработки словарь читается заново.",
                "info",
            )
        except Exception as exc:
            messagebox.showerror("Словарь", f"Не удалось открыть словарь:\n{exc}")
        self.root.after(1200, self._refresh_dictionary_info)

    def _open_output_folder(self) -> None:
        target: Path | None = None
        if self.last_output and self.last_output.exists():
            target = self.last_output.parent
        elif self.source_var.get():
            target = Path(self.source_var.get()).parent
        if not target or not target.exists():
            messagebox.showinfo("Папка", "Сначала выберите видео или завершите обработку.")
            return
        try:
            open_with_default(target)
        except Exception as exc:
            messagebox.showerror("Папка", f"Не удалось открыть папку:\n{exc}")

    def _read_settings(self) -> tuple[float, float]:
        try:
            open_start = float(self.open_start_var.get().replace(",", "."))
            open_end = float(self.open_end_var.get().replace(",", "."))
        except ValueError as exc:
            raise ValueError("Открытые края должны быть числами от 0 до 45.") from exc
        if not (0 <= open_start <= 45 and 0 <= open_end <= 45):
            raise ValueError("Открытые края должны быть в диапазоне 0–45%.")
        if open_start + open_end >= 100:
            raise ValueError("Сумма открытых краёв должна быть меньше 100%.")
        return open_start, open_end

    # ------------------------------------------------------------------
    # Запуск и завершение обработки
    # ------------------------------------------------------------------
    def _start_processing(self) -> None:
        if self.processing:
            return
        if _numpy is None:
            messagebox.showerror(
                "Зависимости",
                "Не установлен numpy.\n\nВыполните:\npip install -r requirements.txt",
            )
            return

        source_text = self.source_var.get().strip()
        if not source_text:
            messagebox.showwarning("Видео", "Сначала выберите исходный видеофайл.")
            return
        source = Path(source_text)
        if not source.is_file():
            messagebox.showerror("Видео", "Выбранный файл не найден.")
            return
        if source.suffix.lower() not in VIDEO_EXTENSIONS:
            messagebox.showerror("Видео", "Поддерживаются .mp4, .mkv, .mov и .ts.")
            return

        try:
            open_start, open_end = self._read_settings()
        except ValueError as exc:
            messagebox.showerror("Настройки", str(exc))
            return

        self.processing = True
        self.cancel_event.clear()
        self.last_output = None
        self.hit_count = 0
        self.hits_tree.delete(*self.hits_tree.get_children())
        self.hits_count_var.set("0")
        self._scene_text("Обработка видео", "Здесь появятся слова и таймкоды")
        self.scene.place(x=0, y=0, relwidth=1, relheight=1)
        self.started = time.monotonic()
        self.elapsed.set("00:00")
        self.target_progress = 0
        self._clear_log()
        self.progress["value"] = 0
        self.percent_var.set("0%")
        self.status_var.set("Подготовка…")
        self._set_busy(True)

        self._append_log(f"Фильтр: {self.filter_var.get()}", "stage")
        self._append_log(f"Файл: {source}", "info")
        self._append_log(
            f"Модель: {self.model_var.get()} · устройство: {self.device_var.get()} · "
            f"края: {open_start:.0f}% / {open_end:.0f}%",
            "info",
        )

        worker = threading.Thread(
            target=self._worker,
            args=(
                source,
                self.model_var.get(),
                self.device_var.get(),
                open_start,
                open_end,
                self.filter_var.get() == "Только мат",
            ),
            daemon=True,
        )
        self.worker = worker
        worker.start()

    def _worker(
        self,
        source: Path,
        model_size: str,
        device_choice: str,
        open_start: float,
        open_end: float,
        strict: bool,
    ) -> None:
        try:
            def on_progress(value: float, text: str) -> None:
                self._post("progress", float(value), text)

            def on_hit(hit: WordHit) -> None:
                self._post(
                    "hit",
                    format_timecode(hit.start),
                    hit.text,
                    hit.root,
                    hit.start,
                    hit.end,
                )

            def on_log(text: str) -> None:
                self._post("log", text, "info")

            destination, hits, regions, runtime = process_video(
                source=source,
                model_size=model_size,
                device_choice=device_choice,
                open_start_percent=open_start,
                open_end_percent=open_end,
                on_progress=on_progress,
                on_hit=on_hit,
                on_log=on_log,
                cancel_event=self.cancel_event,
                strict=strict,
                unique_output=True,
            )
            self._post(
                "done",
                str(destination),
                len(hits),
                len(regions),
                runtime.label,
            )
        except CancelledError:
            self._post("cancelled")
        except Exception as exc:
            self._post("error", str(exc), traceback.format_exc())

    def _cancel_processing(self) -> None:
        if not self.processing:
            return
        self.cancel_event.set()
        self.cancel_btn.configure(state="disabled")
        self.status_var.set("Останавливаю…")
        self._append_log("Запрошена отмена. Завершаю текущий шаг…", "warn")

    def _set_busy(self, busy: bool) -> None:
        normal = "disabled" if busy else "normal"
        self.studio_btn.configure(state=normal)
        readonly = "disabled" if busy else "readonly"
        self.start_btn.configure(state=normal)
        if busy:
            self.start_btn.grid_remove()
            self.cancel_btn.grid()
        else:
            self.cancel_btn.grid_remove()
            self.start_btn.grid()
            self._scene_text("Нет совпадений", "Нажмите здесь, чтобы выбрать другое видео")
        self.scene.configure(cursor="arrow" if busy else "hand2")
        self.filter_combo.configure(state=readonly)
        self.cancel_btn.configure(state="normal" if busy else "disabled")
        self.browse_btn.configure(state=normal)
        self.model_combo.configure(state=readonly)
        self.device_combo.configure(state=readonly)
        self.open_start_spin.configure(state=normal)
        self.open_end_spin.configure(state=normal)
        if busy:
            self.folder_btn.configure(state="disabled")
        else:
            has_folder = bool(self.last_output) or bool(self.source_var.get())
            self.folder_btn.configure(state="normal" if has_folder else "disabled")

    # ------------------------------------------------------------------
    # Очередь событий из рабочего потока
    # ------------------------------------------------------------------
    def _post(self, kind: str, *payload) -> None:
        self.ui_queue.put((kind, payload))

    def _poll_queue(self) -> None:
        if self.closing:
            return
        try:
            deadline = time.monotonic() + .005
            while time.monotonic() < deadline:
                kind, payload = self.ui_queue.get_nowait()
                if kind == "progress":
                    value, text = payload
                    if self.cancel_event.is_set():
                        continue
                    self.target_progress = max(0.0, min(100.0, float(value)))
                    self.percent_var.set(f"{max(0.0, min(100.0, float(value))):.0f}%")
                    self.status_var.set(str(text))
                elif kind == "hit":
                    timecode, word, root, start, end = payload
                    self._add_hit_row(timecode, word, root)
                elif kind == "log":
                    text, level = payload
                    self._append_log(str(text), str(level))
                elif kind == "done":
                    self._handle_done(*payload)
                elif kind == "saved":
                    self._finish_save(*payload)
                elif kind == "error":
                    self._handle_error(*payload)
                elif kind == "cancelled":
                    self._handle_cancelled()
        except queue.Empty:
            pass
        finally:
            if not self.closing:
                self.root.after(16 if not self.ui_queue.empty() else 90, self._poll_queue)

    def _add_hit_row(self, timecode: str, word: str, root: str) -> None:
        self.hit_count += 1
        if self.hit_count == 1:
            self.scene.place_forget()
        tag = "odd" if self.hit_count % 2 else "even"
        self.hits_tree.insert(
            "", "end", values=(timecode, word, root), tags=(tag,),
        )
        self.hits_tree.yview_moveto(1.0)
        self.hits_count_var.set(str(self.hit_count))
        self._append_log(f"{timecode} → {word}   [корень: {root}]", "hit")

    def _handle_done(
        self,
        destination: str,
        hit_count: int,
        region_count: int,
        runtime_label: str,
    ) -> None:
        self.processing = False
        self._set_busy(False)
        self.last_output = Path(destination)
        self.target_progress = 100
        self.percent_var.set("100%")
        self.status_var.set("Готово · выберите место сохранения")
        self._append_log(
            f"Готово. Слов: {hit_count}, областей тишины: {region_count}, "
            f"устройство: {runtime_label}.",
            "ok",
        )
        self._save_as()

    def _save_as(self) -> None:
        if self.processing or not self.last_output:
            return
        result = self.last_output
        source = Path(self.source_var.get())
        while True:
            selected = filedialog.asksaveasfilename(
                parent=self.root, title="Сохранить обработанное видео как…",
                initialdir=self.save_dir or str(result.parent), initialfile=result.name,
                defaultextension=".mp4", filetypes=[("Видео MP4", "*.mp4")],
                confirmoverwrite=False,
            )
            if not selected or Path(selected) == result:
                self._finish_save(result, "")
                return
            target = Path(selected)
            self.save_dir = str(target.parent)
            if target.suffix.lower() != ".mp4":
                messagebox.showwarning("Формат видео", "Укажите имя файла с расширением .mp4.")
                continue
            if target.resolve() == source.resolve() or (
                source.exists() and target.exists() and target.samefile(source)
            ):
                messagebox.showwarning("Исходное видео", "Выберите другое имя, чтобы сохранить оригинал.")
                continue
            if target.exists() and not messagebox.askyesno(
                "Заменить файл?", f"Файл уже существует:\n{target}\n\nЗаменить его готовым видео?"
            ):
                continue
            break
        self.processing = True
        self.cancel_event.clear()
        self._set_busy(True)
        self.status_var.set("Сохраняю видео…")
        self.started = time.monotonic()
        self.last_second = -1

        def move():
            try:
                relocate_video(result, target, self.cancel_event, lambda fraction:
                               self._post("progress", 100*fraction, "Сохраняю видео…"))
            except (OSError, CancelledError) as exc:
                self._post("saved", result, str(exc))
            else:
                self._post("saved", target, "")

        self.worker = threading.Thread(target=move, daemon=True)
        self.worker.start()

    def _finish_save(self, path: Path, error: str) -> None:
        self.last_output = path
        self.processing = False
        self._set_busy(False)
        self.target_progress = 100
        self.percent_var.set("100%")
        self.status_var.set("Готово · видео сохранено")
        self._append_log(f"Результат: {path}", "ok")
        self._append_log("Изменить место сохранения: Ctrl + Shift + S", "info")
        if error:
            messagebox.showwarning("Не удалось переместить видео",
                                   f"{error}\n\nГотовый файл остался здесь:\n{path}")

    def _handle_error(self, message: str, details: str) -> None:
        self.processing = False
        self._set_busy(False)
        self.status_var.set("Ошибка обработки")
        self._scene_text("Обработка прервана", "Подробности в журнале")
        self._append_log(f"ОШИБКА: {message}", "err")
        if details:
            tail = "\n".join(details.strip().splitlines()[-10:])
            self._append_log(tail, "err")
        messagebox.showerror("Ошибка", message)

    def _handle_cancelled(self) -> None:
        self.processing = False
        self._set_busy(False)
        self.status_var.set("Обработка отменена")
        self._scene_text("Обработка отменена", "Для повтора нажмите Ctrl + Enter")
        self._append_log("Обработка отменена пользователем.", "warn")

    # ------------------------------------------------------------------
    # Журнал и закрытие
    # ------------------------------------------------------------------
    def _clear_log(self) -> None:
        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.configure(state="disabled")

    def _append_log(self, message: str, level: str = "info") -> None:
        if self.closing:
            return
        stamp = time.strftime("%H:%M:%S")
        self.log_text.configure(state="normal")
        self.log_text.insert("end", f"[{stamp}] {message}\n", level)
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    def _on_close(self) -> None:
        if self.closing or self.exit_dialog is not None:
            return
        dlg = self.exit_dialog = tk.Toplevel(self.root,bg=PANEL,padx=24,pady=20)
        dlg.withdraw()
        dlg.transient(self.root)
        dlg.title("AutoCensor")
        dlg.resizable(False,False)
        previous = self.root.focus_get()
        text = "Настройки сохранятся. Несохранённые изменения монтажа будут потеряны."
        if self.processing or (self.nav.studio and self.nav.studio.busy):
            text = "Текущая обработка будет остановлена. Закрыть программу?"
        if self.nav.covers.busy:
            text += "\nСоздание обложки продолжится в фоне."
        tk.Label(dlg,text="Закрыть AutoCensor?",bg=PANEL,fg=FG,font=("Segoe UI Semibold",15)).pack()
        tk.Label(dlg,text=text,bg=PANEL,fg=MUTED,font=FONT_UI,wraplength=390).pack(pady=(10,20))
        def finish(yes=False):
            dlg.grab_release()
            dlg.destroy()
            self.exit_dialog = None
            if yes:
                self._exit_confirmed()
            elif previous and previous.winfo_exists():
                previous.focus_set()
        cancel = ttk.Button(dlg,text="Остаться",command=finish,style="Accent.TButton")
        cancel.pack(side="left",expand=True,fill="x",padx=(0,6))
        ttk.Button(dlg,text="Выйти",style="Danger.TButton",command=lambda:finish(True)).pack(
            side="left",expand=True,fill="x",padx=(6,0))
        dlg.bind("<Escape>",lambda _:finish())
        dlg.protocol("WM_DELETE_WINDOW",finish)
        dlg.update_idletasks()
        x = self.root.winfo_rootx()+(self.root.winfo_width()-dlg.winfo_reqwidth())//2
        y = self.root.winfo_rooty()+(self.root.winfo_height()-dlg.winfo_reqheight())//2
        dlg.geometry(f"{x:+d}{y:+d}")
        dlg.deiconify()
        dlg.grab_set()
        cancel.focus_set()

    def _exit_confirmed(self):
        if self.nav.panel is not None:
            self.nav.back()
        if not self.save_preferences() and not messagebox.askyesno(
                "Настройки","Не удалось сохранить настройки. Выйти без сохранения?",parent=self.root):
            return
        studio = self.nav.studio
        if studio and studio.busy:
            studio.stop_job()
        if self.processing:
            self.cancel_event.set()
            self.status_var.set("Останавливаю…")
        self.closing = True
        self.root.withdraw()
        self._finish_exit()

    def _finish_exit(self):
        if ((self.nav.studio and self.nav.studio.busy) or
                (self.worker and self.worker.is_alive())):
            self.root.after(100,self._finish_exit)
            return
        if self.nav.covers.busy:
            # Окно закрывается сразу. Даём запросу закончиться и показать уведомление.
            self.nav.covers.exiting = True
            return
        self.root.destroy()


def main() -> int:
    parser = argparse.ArgumentParser(
        description="AutoCensor: глушение мата в видео."
    )
    parser.add_argument("--check", action="store_true", help="проверить окружение без запуска GUI")
    parser.add_argument("--check-preview", type=Path, help="проверить воспроизведение видео")
    parser.add_argument("--prepare", action="store_true", help="создать словарь и скачать FFmpeg")
    args = parser.parse_args()

    if args.check or args.check_preview:
        ensure_bad_words_file()
        lines = self_check()
        try:
            import yt_dlp
            from yt_dlp.extractor.twitch import TwitchVodIE
            from montage import encoder
            lines.append(f"[OK] yt-dlp {yt_dlp.version.__version__} · {TwitchVodIE.IE_NAME}")
            if find_tool("ffmpeg"):
                encoder(threading.Event(), lines.append)
            if args.check_preview:
                from preview import check_preview
                lines.extend(check_preview(args.check_preview))
        except Exception as exc:
            lines.append(f"[ERR] Монтаж: {exc}")
        if sys.stdout is None:
            (APP_DIR / "check.log").write_text("\n".join(lines), encoding="utf-8")
        for line in lines:
            print(line)
        return 1 if any(line.startswith("[ERR]") for line in lines) else 0

    if args.prepare:
        ensure_bad_words_file()
        print("[OK] Словарь готов:", BAD_WORDS_PATH)
        last = [-10]

        def progress(value: float) -> None:
            percent = int(value * 100)
            if percent >= last[0] + 10 or percent >= 100:
                last[0] = percent
                print(f"  FFmpeg: {percent}%")

        try:
            path = ensure_ffmpeg(
                progress_cb=progress,
                log_cb=lambda message: print("[FFmpeg]", message),
            )
        except Exception as exc:
            print("[ERR]", exc, file=sys.stderr)
            return 1
        print("[OK] FFmpeg готов:", path)
        return 0

    enable_dpi_awareness()
    try:
        root = tk.Tk()
        root.withdraw()
    except Exception as exc:
        print(f"Не удалось запустить GUI: {exc}", file=sys.stderr)
        return 1

    try:
        settings = Appearance.load(SETTINGS_FILE)
        if settings.intro:
            Intro(root, photo=settings.photo, accent=settings.accent, sound=settings.sound)
        app = AutoCensorApp(root, settings)
        if not settings.intro:
            root.deiconify()
        root.mainloop()
        _ = app
    except Exception:
        traceback.print_exc()
        try:
            messagebox.showerror(
                "Критическая ошибка",
                "Приложение не смогло запуститься.\n\n" + traceback.format_exc(limit=3),
            )
        except Exception:
            pass
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
