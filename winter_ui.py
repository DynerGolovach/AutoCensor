"""Лёгкие эффекты для Tk: один такт на окно, без фоновых потоков."""

import math
import random
import tkinter as tk
from tkinter import ttk

from PIL import Image, ImageDraw, ImageTk


def palette(start, end, steps=20):
    a, b = bytes.fromhex(start[1:]), bytes.fromhex(end[1:])
    return ["#" + bytes(round(x + (y - x) * i / steps)
                        for x, y in zip(a, b)).hex() for i in range(steps + 1)]


class Snow(tk.Canvas):
    """Частицы создаются один раз и переиспользуются при изменении размера."""

    def __init__(self, parent, *, banner=False):
        super().__init__(parent, width=1, height=42 if banner else 1,
                         bg="#090909" if banner else "#101010",
                         highlightthickness=0, bd=0)
        self.banner = banner
        self.accent = "#ffda28"
        self.snow_enabled = True
        self.width = self.height = 1
        self.pointer = None
        self.offset = 0
        self.dirty = True
        self.art_size = None
        self.resize_job = None
        self.flakes = []
        self.shades = palette("#514e46", "#fffbe8")
        self.gold = palette("#665122", "#ffdf74")
        rng = random.Random(142)
        for i in range(24 if banner else 84):
            depth = rng.random()
            shade = int(2 + 13 * depth)
            colors = self.gold if i % 5 == 0 else self.shades
            dot = self.create_oval(0, 0, 0, 0, fill=colors[shade], outline="", tags="snow")
            self.flakes.append((dot, rng.random(), rng.random(), depth, shade, colors))
        self.last_shades = {}
        self.sparks = [self.create_text(-20, -20, text="✦", fill="#ffefae",
                                        font=("Segoe UI Symbol", 9), tags="snow")
                       for _ in range(2 if banner else 5)]
        self.bind("<Configure>", self._resize)
        self.bind("<Motion>", lambda e: self._point((e.x, e.y)))
        self.bind("<Leave>", lambda _: self._point(None))

    def _point(self, point):
        self.pointer = point

    def set_theme(self, accent, snow):
        self.snow_enabled = snow
        self.itemconfigure("snow", state="normal" if snow else "hidden")
        if accent != self.accent:
            self.accent = accent
            self.gold[:] = palette(palette("#101010", accent)[7], palette(accent, "#ffffff")[6])
            self.last_shades.clear()
            self.art_size = None
            self.dirty = True

    def _resize(self, event):
        self.width, self.height = event.width, event.height
        if self.banner:
            return
        if self.resize_job:
            self.after_cancel(self.resize_job)
        self.resize_job = self.after(95,self._finish_resize)

    def _finish_resize(self):
        self.resize_job = None
        self.dirty = True

    def _landscape(self):
        w, h = self.width, self.height
        self.offset = 0
        self.art_size = (w, h)
        scale = 2 if w*h < 900000 else 1
        w, h = w*scale, h*scale
        self.sky = Image.new("RGB", (w, h), "#101010")
        pen = ImageDraw.Draw(self.sky)
        rng = random.Random(32)
        tones = palette("#101010", self.accent)
        cx, cy = .76*w, .39*h
        r = min(.18*h, .092*w)
        for i, color in enumerate(palette("#101010", tones[7], 70)):
            radius = r * (2.15 - .016*i)
            pen.ellipse((cx-radius, cy-radius, cx+radius, cy+radius), fill=color)
        pen.ellipse((cx-r, cy-r, cx+r, cy+r), fill=self.gold[17])
        for i in range(1, 7):
            y = cy + r*i/7
            dx = math.sqrt(r*r - (y-cy)**2)
            pen.line((cx-dx, y, cx+dx, y), fill=tones[13], width=max(1, round(i*.55*scale)))

        # Кэшируем слои, чтобы не рисовать лес и градиент на каждом кадре.
        self.sky = self.sky.resize(self.art_size, Image.Resampling.LANCZOS)
        self.ridges = []
        for layer, (profile, fill, rim) in enumerate((
            ((.65,.72,.74,.71,.67,.59,.65,.49,.32,.50,.40,.25,.49),
             palette("#242424", self.accent)[3], tones[17]),
            ((.60,.70,.79,.78,.74,.81,.73,.60,.69,.58,.47,.54,.39),
             palette("#1b1b1b", self.accent)[1], tones[10]),
            ((.69,.75,.86,.88,.86,.90,.82,.79,.76,.71,.66,.58,.53),
             "#0b0b0c", "#34312a"),
        )):
            ridge = Image.new("RGBA", (w + 48*scale, h))
            pen = ImageDraw.Draw(ridge)
            points = []
            for i, (a, b) in enumerate(zip(profile, profile[1:])):
                for j in range(10):
                    x = ridge.width*(i+j/10)/12
                    y = h*(a + (b-a)*j/10 + rng.uniform(-.015,.015))
                    points.extend((x, y))
            points.extend((ridge.width, h*profile[-1]))
            pen.polygon(points + [ridge.width, h, 0, h], fill=fill)
            pen.line(points, fill=rim, width=scale)
            if layer == 2:
                for x, y in zip(points[::2], points[1::2]):
                    size = rng.uniform(.025, .14) * h * (.35 + abs(x/w-.42)*1.6)
                    d = size*.21
                    pen.polygon((x-d,y+4, x-.38*d,y-.36*size, x-.73*d,y-.30*size,
                                 x,y-size, x+.73*d,y-.30*size, x+.38*d,y-.36*size,
                                 x+d,y+4), fill=fill)
            self.ridges.append(ridge.resize((self.width+48, self.height), Image.Resampling.LANCZOS))
        self.delete("art")
        # Tk перемещает готовые слои, не копируя всё изображение через Python.
        self.layers = []
        for image in [self.sky,*self.ridges]:
            photo = ImageTk.PhotoImage(image,master=self)
            item = self.create_image(0,0,anchor="nw",image=photo,tags="art")
            self.layers.append((item,photo))
        del self.sky,self.ridges
        self._compose()
        self.tag_raise("snow")

    def _compose(self):
        for i,(item,_) in enumerate(self.layers[1:],1):
            self.coords(item,-24-round(self.offset*i*4),0)

    def paint(self, t, enabled):
        if self.width <= 1 or self.height <= 1:
            return
        w, h = self.width, self.height
        if self.dirty:
            if not self.banner and self.resize_job is None and self.art_size != (w, h):
                self._landscape()
            self.dirty = False
        if not enabled:
            return
        px, py = self.pointer or (-1000, -1000)
        if not self.banner and self.art_size and not self.resize_job:
            target = 2*px/w-1 if self.pointer else 0
            delta = (target - self.offset)*.18
            if abs(delta) > .002:
                old = round(self.offset*12)
                self.offset += delta
                if round(self.offset*12) != old:
                    self._compose()
        if not self.snow_enabled:
            return
        for dot, u, v, depth, shade, colors in self.flakes:
            x = (u*w + 11*math.sin(1.3*t + dot) + 3*t) % w
            y = (v*h + t*(10 + 27*depth)) % (h+6) - 3
            dx, dy = x-px, y-py
            glow = max(0, 1 - (dx*dx + dy*dy)/12500)
            x += dx*glow*.35
            y += dy*glow*.35
            r = .65 + 1.15*depth + glow
            self.coords(dot, x-r, y-r, x+r, y+r)
            level = min(20, shade + round(14*glow))
            if self.last_shades.get(dot) != level:
                self.itemconfigure(dot, fill=colors[level])
                self.last_shades[dot] = level
        for i, spark in enumerate(self.sparks):
            x = (w*(i+.45)/len(self.sparks) + 10*math.sin(t+i)) % w
            y = (t*16 + h*(.28+i*.63)) % (h+16) - 8
            self.coords(spark, x, y)
            self.itemconfigure(spark, fill=self.gold[round(10+10*math.sin(2*t+i))])


class Lights:
    """Подсветка панелей и кнопок. Движения мыши только обновляют цель."""

    def __init__(self, root):
        self.style = ttk.Style(root)
        self.root = root
        self.active = None
        self.x = 0
        self.moving = False
        self.cards = {}
        self.buttons = {}
        self.border = palette("#343434", "#a88632")
        self.shine = palette("#343434", "#ffe473")
        root.bind("<Motion>", self._motion, add="+")
        root.bind("<Leave>", self._leave, add="+")

    def _leave(self, event):
        if event.widget is self.root:
            self.active = None

    def _motion(self, event):
        self.moving = True
        widget = event.widget
        while widget and widget not in self.cards:
            widget = getattr(widget, "master", None)
        self.active = widget
        if widget:
            self.x = event.x_root - widget.winfo_rootx()

    def card(self, frame):
        strip = tk.Canvas(frame, height=2, bg="#343434", highlightthickness=0)
        strip.place(x=0, y=0, relwidth=1)
        lines = [strip.create_line(0,0,0,0, width=2) for _ in range(25)]
        self.cards[frame] = [strip, lines, 0, 0]
        return frame

    def button(self, btn):
        base = btn.cget("style") or "TButton"
        name = f"Glow{len(self.buttons)}.{base}"
        normal = self.style.lookup(base, "background")
        hover = self.style.lookup(base, "background", ("active",))
        shades = palette(normal, hover)
        btn.configure(style=name, cursor="hand2")
        self.buttons[btn] = [name, shades, 0]
        return btn

    def set_theme(self, accent):
        self.paint(False)
        self.border = palette("#343434", palette("#343434", accent)[12])
        self.shine = palette("#343434", accent)
        for state in self.buttons.values():
            name = state[0]
            base = name.split(".", 1)[1]
            normal = self.style.lookup(base, "background")
            hover = self.style.lookup(base, "background", ("active",))
            state[1] = palette(normal, hover)
            self.style.map(name, background=[])
            self.style.configure(name, bordercolor=self.style.lookup(base, "bordercolor"))

    def paint(self, enabled):
        for frame, state in self.cards.items():
            strip, lines, level, x = state
            active = enabled and frame is self.active
            if not active and not level:
                continue
            level = min(20, level+4) if active else max(0, level-3) if enabled else 0
            new_x = round(.68*x + .32*self.x) if active and state[2] else self.x
            if level == state[2] and new_x == x:
                continue
            state[2:] = [level, new_x]
            frame.configure(highlightbackground=self.border[level])
            for i, line in enumerate(lines):
                offset = i-12
                pos = new_x + offset*9
                strip.coords(line, pos, 1, pos+9, 1)
                strip.itemconfigure(line, fill=self.shine[round(level*(1-abs(offset)/12)**2)])
        for btn, state in self.buttons.items():
            name, shades, level = state
            hover = enabled and btn.instate(("active", "!disabled"))
            new = min(20, level+4) if hover else max(0, level-3) if enabled else 0
            if new != level:
                state[2] = new
                bg = shades[new]
                self.style.map(name, background=[("disabled", "#191919"),
                                                  ("pressed", shades[0]), ("!disabled", bg)])
                self.style.configure(name, bordercolor=self.shine[new] if new else shades[0])
