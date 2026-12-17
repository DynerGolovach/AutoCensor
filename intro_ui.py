"""Заставка и портрет с плавным переходом в фон."""

import io
import sys
import time
import tkinter as tk
import wave
from pathlib import Path

from PIL import Image, ImageChops, ImageFilter, ImageOps, ImageTk

if sys.platform == "win32":
    import winsound

ASSETS = Path(__file__).resolve().parent
SOUND = ASSETS / "intro.wav"


def portrait(size, background, *, wide=False, photo=b""):
    """Мягкая маска: лицо остаётся резким, к краям растёт размытие."""
    w, h = size
    with Image.open(io.BytesIO(photo) if photo else ASSETS / "pug.jpg") as source:
        photo = ImageOps.fit(source.convert("RGB"), size, Image.Resampling.LANCZOS,
                             centering=(.5, .56))

    def gradient(length, left, right):
        strip = Image.new("L", (length, 1))
        values = []
        for i in range(length):
            t = min(1, i / left, (length-1-i) / right)
            values.append(round(255*t*t*(3-2*t)))
        strip.putdata(values)
        return strip

    horizontal = gradient(w, w*(.45 if wide else .26), w*.16).resize(size)
    vertical = gradient(h, h*.15, h*.26).transpose(Image.Transpose.ROTATE_90).resize(size)
    mask = ImageChops.multiply(horizontal, vertical)
    blur = photo.filter(ImageFilter.GaussianBlur(max(2, h*.032)))
    blended = Image.composite(photo, blur, mask)
    return Image.composite(blended, Image.new("RGB", size, background), mask)


class Intro:
    def __init__(self, root, *, photo=b"", accent="#ffda28", sound=True):
        self.root = root
        self.window = tk.Toplevel(root)
        window = self.window
        window.withdraw()
        window.overrideredirect(True)
        window.attributes("-alpha", 0)
        w, h = 740, 402
        window.geometry(f"{w}x{h}+{(root.winfo_screenwidth()-w)//2}+{(root.winfo_screenheight()-h)//2}")
        bg = "#0b0b0b"
        gold = accent
        self.canvas = c = tk.Canvas(window, bg=bg, highlightthickness=0)
        c.pack(fill="both", expand=True)
        self.image = portrait((480, h), bg, wide=True, photo=photo)
        self.soft = self.image.filter(ImageFilter.GaussianBlur(10))
        self.photo = ImageTk.PhotoImage(self.image, master=c)
        c.create_image(w-480, 0, image=self.photo, anchor="nw")
        for i, size in enumerate((6, 14, 21, 12, 6)):
            x = 49 + i*10
            c.create_line(x, 87-size, x, 87+size, fill=gold, width=6, capstyle="round")
        text = c.create_text(43, 167, text="Auto", anchor="w", fill="#faf9f4",
                             font=("Segoe UI Black", -49))
        c.create_text(c.bbox(text)[2]-2, 167, text="Censor", anchor="w", fill=gold,
                      font=("Segoe UI Black", -49))
        c.create_text(46, 218, text="Автоматическое глушение мата", anchor="w",
                      fill="#cac7bd", font=("Segoe UI", -16))
        c.create_text(46, 299, text="Запуск программы", anchor="w",
                      fill=gold, font=("Segoe UI Semibold", -14))
        c.create_line(47, 324, 302, 324, fill="#39352b", width=4, capstyle="round")
        self.bar = c.create_line(47, 324, 48, 324, fill=gold, width=4, capstyle="round")
        c.create_text(46, 362, text="Пропустить   ·   Esc", anchor="w",
                      fill="#b9b7b0", font=("Segoe UI", -13))
        c.configure(cursor="hand2")
        c.bind("<Button-1>", self.finish)
        window.bind("<Escape>", self.finish)
        window.bind("<space>", self.finish)
        window.protocol("WM_DELETE_WINDOW", self.finish)
        self.duration = 1.4
        self.playing = False
        self.timer = None
        window.deiconify()
        window.lift()
        window.focus_force()
        if sound and sys.platform == "win32":
            try:
                with wave.open(str(SOUND), "rb") as track:
                    duration = track.getnframes() / track.getframerate()
                winsound.PlaySound(str(SOUND), winsound.SND_FILENAME |
                                   winsound.SND_ASYNC | winsound.SND_NODEFAULT)
                self.playing = True
                self.duration = duration
            except (OSError, RuntimeError, wave.Error):
                pass
        self.started = time.monotonic()
        self.tick()

    def tick(self):
        elapsed = time.monotonic() - self.started
        if elapsed >= self.duration:
            self.finish()
            return
        alpha = min(1, elapsed/.38, (self.duration-elapsed)/.35)
        self.window.attributes("-alpha", alpha*alpha*(3-2*alpha))
        if self.duration - elapsed < .55:
            fade = 1 - (self.duration - elapsed)/.55
            self.photo.paste(Image.blend(self.image, self.soft, fade*fade))
        self.canvas.coords(self.bar, 47, 324, 48+254*elapsed/self.duration, 324)
        self.timer = self.window.after(25, self.tick)

    def finish(self, event=None):
        if self.timer:
            self.window.after_cancel(self.timer)
        if self.playing:
            winsound.PlaySound(None, 0)
        self.window.destroy()
        self.root.attributes("-alpha", 0)
        self.root.deiconify()
        self.root.lift()
        started = time.monotonic()

        def reveal():
            t = min(1, (time.monotonic()-started)/.28)
            self.root.attributes("-alpha", t*t*(3-2*t))
            if t < 1:
                self.root.after(16, reveal)

        reveal()
