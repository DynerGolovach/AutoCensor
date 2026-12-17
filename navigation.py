"""Навигация в одном окне и масштабируемые фоны кнопок ttk."""
import time
import tkinter as tk
from tkinter import ttk

from PIL import Image, ImageDraw, ImageTk


def round_buttons(root, style, name, colors):
    images = getattr(root, "button_images", None)
    if images is None:
        images = root.button_images = {}
    tiles = []
    for color in colors:
        image = Image.new("RGB",(84,84),"#101010")
        ImageDraw.Draw(image).rounded_rectangle((0,0,83,83),radius=36,fill=color)
        tiles.append(image.resize((21,21),Image.Resampling.LANCZOS))
    if name in images:
        for old,new in zip(images[name],tiles):
            old.paste(new)
        return
    normal,hover,pressed,disabled = images[name] = [
        ImageTk.PhotoImage(tile,master=root) for tile in tiles]
    element = "Rounded"+name
    style.element_create(element,"image",normal,("disabled",disabled),
                         ("pressed",pressed),("active",hover),border=10,padding=0,sticky="nsew")
    style.layout(name,[(element,{"sticky":"nsew","children":[
        ("Button.padding",{"sticky":"nsew","children":[
            ("Button.label",{"sticky":"nsew"})]})]})])


class Navigation:
    def __init__(self,app,bg):
        self.app = app
        root = app.root
        bar = tk.Frame(root,bg=bg,padx=16,pady=4)
        bar.pack(fill="x")
        self.host = tk.Frame(root,bg=bg)
        self.host.pack(fill="both",expand=True)
        self.home = tk.Frame(self.host,bg=bg,padx=22,pady=10)
        self.home.pack(fill="both",expand=True)
        self.current = self.home
        self.studio = None
        self.panel = None
        self.job = None
        def button(text,command):
            b = ttk.Button(bar,text=text,style="Nav.TButton",command=command,cursor="hand2")
            b.pack(side="left",padx=3)
            return b
        self.back_btn = button("←  Назад",self.back)
        self.home_btn = button("⌂  Домой",self.go_home)
        self.next_btn = button("Монтаж  →",app._open_studio)
        self.caption = tk.Label(bar,bg=bg,fg="#bbbbbb",font=("Segoe UI Semibold",10))
        self.caption.pack(side="right",padx=8)
        self.update_bar()
        root.bind("<Alt-Left>",lambda _:self.back())
        root.bind("<Alt-Home>",lambda _:self.go_home())
        root.bind("<Alt-Right>",lambda _:app._open_studio())
        root.bind("<Escape>",lambda _:self.back())

    def update_bar(self,title=""):
        home = self.current is self.home
        for btn,on in ((self.back_btn,not home),(self.home_btn,not home),(self.next_btn,home)):
            btn.configure(state="normal" if on else "disabled")
        self.caption.configure(text=title or ("Главная   /   Автоцензура" if home else "Студия   /   Dota 2"))

    def show(self,page,title="",reverse=False,center=False):
        if self.job:
            self.host.after_cancel(self.job)
            self.job = None
        if self.current.winfo_exists():
            self.current.pack_forget()
            self.current.place_forget()
        self.current = page
        self.update_bar(title)
        opts = dict(relx=.5,rely=.5,anchor="center") if center else dict(relwidth=1,relheight=1)
        page.place(**opts)
        page.lift()
        page.focus_set()
        start = time.monotonic()
        def slide():
            remaining = max(0,1-(time.monotonic()-start)/.18)
            page.place_configure(x=round((-38 if reverse else 38)*remaining**3))
            self.job = self.host.after(15,slide) if remaining else None
        if self.app.effects:
            slide()

    def open_panel(self,page,title,close=None,center=True):
        self.parent = self.current
        self.panel = page
        self.close_panel = close or page.destroy
        self.show(page,title,center=center)
        def restore(event):
            if event.widget is page and self.panel is page:
                self.panel = None
                self.show(self.parent,reverse=True)
        page.bind("<Destroy>",restore,add="+")

    def back(self):
        if self.panel is not None:
            self.close_panel()
        else:
            self.go_home()

    def go_home(self):
        if self.panel is not None:
            self.close_panel()
        if self.studio and self.studio.busy:
            self.studio.bell()
            return
        if self.current is not self.home:
            self.show(self.home,reverse=True)
