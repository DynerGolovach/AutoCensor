"""Переносимые настройки внешнего вида и окно предпросмотра."""

import base64
import io
import json
import re
import tempfile
import tkinter as tk
from dataclasses import dataclass, replace
from pathlib import Path
from tkinter import colorchooser, filedialog, messagebox, ttk

from PIL import Image, ImageOps, ImageTk

from intro_ui import portrait
from winter_ui import palette


COLORS = ("#ffda28", "#ff9348", "#ff737c", "#ff85c5", "#b99aff", "#68afff",
          "#4de1dc", "#75e69e")


def readable(color):
    # Тёмные оттенки осветляем для контраста на чёрном фоне.
    for shade in palette(color, "#ffffff"):
        r, g, b = bytes.fromhex(shade[1:])
        if .299*r + .587*g + .114*b >= 144:
            return shade


def import_photo(file):
    with Image.open(file) as image:
        image.draft("RGB", (1400, 1400))
        image.thumbnail((1400, 1400), Image.Resampling.LANCZOS)
        rgba = ImageOps.exif_transpose(image).convert("RGBA")
        background = Image.new("RGB", rgba.size, "#101010")
        background.paste(rgba, mask=rgba.getchannel("A"))
        buffer = io.BytesIO()
        background.save(buffer, format="JPEG", quality=94)
        return buffer.getvalue()


@dataclass(frozen=True)
class Appearance:
    accent: str = COLORS[0]
    effects: bool = True
    snow: bool = True
    intro: bool = True
    sound: bool = True
    photo: bytes = b""

    @classmethod
    def load(cls, path: Path):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                return cls()
            accent = data.get("accent")
            flags = {key: data[key] for key in ("effects", "snow", "intro", "sound")
                     if isinstance(data.get(key), bool)}
            if isinstance(accent, str) and re.fullmatch(r"#[a-fA-F0-9]{6}", accent):
                flags["accent"] = readable(accent)
            settings = cls(**flags)
        except (OSError, ValueError):
            return cls()
        if data.get("photo"):
            try:
                photo = base64.b64decode(data["photo"], validate=True)
                with Image.open(io.BytesIO(photo), formats=["JPEG"]) as image:
                    if max(image.size) <= 1400:
                        image.load()
                        return replace(settings, photo=photo)
            except (OSError, ValueError, TypeError, Image.DecompressionBombError):
                pass
        return settings

    def save(self, path: Path):
        data = dict(vars(self), photo=base64.b64encode(self.photo).decode("ascii"))
        with tempfile.TemporaryDirectory(dir=path.parent, prefix=".appearance-") as temp:
            pending = Path(temp) / path.name
            pending.write_text(json.dumps(data), encoding="utf-8")
            pending.replace(path)


class AppearanceDialog(tk.Toplevel):
    def __init__(self, parent, settings, apply):
        super().__init__(parent)
        self.withdraw()
        self.transient(parent)
        self.title("Оформление AutoCensor")
        self.resizable(False, False)
        self.apply = apply
        self.photo = settings.photo
        self.accent = settings.accent
        self.configure(bg="#161616", padx=22, pady=18)
        self.bind("<Escape>", lambda _: self.destroy())
        self.columnconfigure(0, weight=1)
        self.columnconfigure(1, weight=1)

        def heading(text, row):
            tk.Label(self, text=text, bg="#161616", fg="#faf9f4",
                     font=("Segoe UI Semibold", 12)).grid(
                         row=row, column=0, columnspan=2, sticky="w", pady=(0, 9))

        heading("Фото заставки и боковой панели", 0)
        self.preview = tk.Canvas(self, width=470, height=162, bg="#0b0b0b",
                                 highlightthickness=0)
        self.preview.grid(row=1, column=0, columnspan=2, sticky="ew")
        self.preview.bind("<Button-1>", lambda _: self.choose_photo())
        self.preview.configure(cursor="hand2")
        ttk.Button(self, text="Загрузить фото…", command=self.choose_photo).grid(
            row=2, column=0, sticky="ew", padx=(0, 5), pady=(9, 18))
        ttk.Button(self, text="Вернуть мопса", command=lambda: self.set_photo(b"")).grid(
            row=2, column=1, sticky="ew", padx=(5, 0), pady=(9, 18))
        heading("Цвет интерфейса", 3)
        row = tk.Frame(self, bg="#161616")
        row.grid(row=4, column=0, columnspan=2, sticky="ew", pady=(0, 14))
        self.swatches = {}
        for color in COLORS:
            btn = tk.Button(row, width=3, relief="flat", bg=color, activebackground=color,
                            cursor="hand2", font=("Segoe UI Symbol", 11), bd=0,
                            command=lambda c=color: self.set_color(c))
            btn.pack(side="left", padx=(0, 8))
            self.swatches[color] = btn
        self.custom = ttk.Button(row, text="Свой цвет…", command=self.choose_color)
        self.custom.pack(side="right")
        self.options = {}
        for i, (name, title) in enumerate((("effects", "Анимации"), ("snow", "Снег"),
                                           ("intro", "Заставка"), ("sound", "Звук заставки"))):
            flag = tk.BooleanVar(self, value=getattr(settings, name))
            self.options[name] = flag
            tk.Checkbutton(self, text=title, variable=flag, anchor="w", bg="#161616",
                           fg="#f5f5f5", activebackground="#161616", activeforeground="white",
                           selectcolor="#292929", font=("Segoe UI", 10), cursor="hand2").grid(
                               row=5+i//2, column=i%2, sticky="ew")
        ttk.Button(self, text="Отмена", command=self.destroy).grid(
            row=7, column=0, sticky="ew", padx=(0, 5), pady=(18, 0))
        self.save_btn = tk.Button(self, text="Сохранить", command=self.commit, relief="flat",
                                  font=("Segoe UI Semibold", 10), cursor="hand2", pady=6)
        self.save_btn.grid(row=7, column=1, sticky="ew", padx=(5, 0), pady=(18, 0))
        self.set_photo(self.photo)
        self.update_idletasks()
        x = parent.winfo_rootx() + (parent.winfo_width()-self.winfo_reqwidth())//2
        y = parent.winfo_rooty() + (parent.winfo_height()-self.winfo_reqheight())//2
        self.geometry(f"+{max(0,x)}+{max(0,y)}")
        self.deiconify()
        self.grab_set()
        self.focus_set()

    def choose_photo(self):
        path = filedialog.askopenfilename(parent=self, title="Выберите фотографию",
            filetypes=[("Изображения", "*.jpg *.jpeg *.png *.webp *.bmp"), ("Все файлы", "*.*")])
        if path:
            try:
                self.set_photo(import_photo(path))
            except (OSError, ValueError, Image.DecompressionBombError):
                messagebox.showerror("Фото", "Не удалось открыть фото. Выберите другое изображение.",
                                     parent=self)

    def set_photo(self, photo):
        img = portrait((200, 162), "#0b0b0b", wide=True, photo=photo)
        self.thumb = ImageTk.PhotoImage(img, master=self)
        self.photo = photo
        self.set_color(self.accent)

    def choose_color(self):
        _, color = colorchooser.askcolor(self.accent, parent=self, title="Цвет интерфейса")
        if color:
            self.set_color(readable(color))

    def set_color(self, color):
        self.accent = color
        for shade, btn in self.swatches.items():
            btn.configure(text="✓" if shade == color else "")
        self.custom.configure(text="Свой цвет…" if color in COLORS else color.upper())
        self.save_btn.configure(bg=color, activebackground=color)
        c = self.preview
        c.delete("all")
        c.create_image(469, 0, image=self.thumb, anchor="ne")
        logo = c.create_text(24, 70, anchor="w", text="Auto", fill="white",
                             font=("Segoe UI Black", -28))
        c.create_text(c.bbox(logo)[2]-2, 70, anchor="w", text="Censor", fill=color,
                      font=("Segoe UI Black", -28))
        c.create_line(26, 108, 215, 108, width=3, fill="#393939")
        c.create_line(26, 108, 151, 108, width=3, fill=color)

    def commit(self):
        settings = Appearance(accent=self.accent, photo=self.photo,
                              **{k: v.get() for k, v in self.options.items()})
        if self.apply(settings):
            self.destroy()
