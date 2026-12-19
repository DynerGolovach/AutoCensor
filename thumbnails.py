"""Обложки Gemini: ввод и просмотр в окне, сетевой запрос в отдельном потоке."""
import base64
import ctypes
import io
import json
import os
import queue
import threading
import tkinter as tk
import urllib.error
import urllib.request
from pathlib import Path
from tkinter import ttk, filedialog, messagebox
from uuid import uuid4

from PIL import Image, ImageOps, ImageTk


URL = "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.1-flash-image:generateContent"


def generate(prompt, key, folder):
    body = {"contents":[{"parts":[{"text":"Создай обложку YouTube 16:9. "+prompt}]}],
            "generationConfig":{"responseModalities":["IMAGE"],"imageConfig":{"aspectRatio":"16:9"}}}
    request = urllib.request.Request(URL,data=json.dumps(body).encode(),
        headers={"Content-Type":"application/json","x-goog-api-key":key})
    with urllib.request.urlopen(request,timeout=150) as response:
        result = json.load(response)
    for candidate in result.get("candidates",[]):
        for part in candidate.get("content",{}).get("parts",[]):
            inline = part.get("inlineData",{})
            if part.get("thought") or not inline.get("mimeType","").startswith("image/"):
                continue
            with Image.open(io.BytesIO(base64.b64decode(inline["data"]))) as image:
                cover = ImageOps.fit(image.convert("RGB"),(1280,720),Image.Resampling.LANCZOS)
            folder.mkdir(parents=True,exist_ok=True)
            path = folder / f"AutoCensor_preview_{uuid4().hex[:10]}.png"
            cover.save(path,format="PNG")
            return path
    raise ValueError("Gemini не вернул изображение. Попробуй изменить промпт.")


class Covers:
    def __init__(self,nav,bar):
        self.nav = nav
        self.root = nav.app.root
        self.prompt = ""
        self.folder = None
        self.path = None
        self.busy = False
        self.exiting = False
        self.panel = None
        self.results = queue.Queue()
        self.status = tk.StringVar(self.root,"Введи описание будущей обложки.")
        self.notice = ttk.Button(bar,style="Nav.TButton",command=self.open_result)

    def open_result(self):
        if self.path and self.path.is_file():
            os.startfile(str(self.path))
            self.notice.pack_forget()
        elif not self.busy:
            messagebox.showinfo("Обложка",self.status.get(),parent=self.root)
            self.notice.pack_forget()

    def show(self,studio):
        panel = self.panel = tk.Frame(self.nav.host,bg="#161616",padx=20,pady=14)
        studio.label(panel,"Обложка YouTube   /   1280 × 720",True).pack(fill="x")
        self.canvas = tk.Canvas(panel,width=512,height=288,bg="#090909",highlightthickness=0)
        self.canvas.pack(pady=8)
        self.paint()
        studio.label(panel,"Промпт   ·   сюжет, эмоции, цвета и текст на картинке").pack(fill="x")
        text = tk.Text(panel,height=4,width=68,wrap="word",bg="#0c0c0c",fg="white",
                       insertbackground="white",font=("Segoe UI",10),padx=8,pady=6,undo=True)
        text.pack(fill="x",pady=5)
        text.insert("1.0",self.prompt)
        text.bind("<Control-KeyPress>",studio.paste_field)
        studio.label(panel,"Ключ Gemini   ·   в Google отправляется промпт. Расходуется квота API.").pack(fill="x")
        key = ttk.Entry(panel,textvariable=studio.key,style="Dark.TEntry",show="•")
        key.pack(fill="x",pady=4)
        key.bind("<Control-KeyPress>",studio.paste_field)
        studio.label(panel,"",textvariable=self.status,wraplength=530,height=2,justify="left").pack(fill="x")
        row = tk.Frame(panel,bg=panel["bg"])
        row.pack(fill="x")
        def start():
            self.prompt = text.get("1.0","end-1c").strip()
            token = studio.key.get().strip()
            if not self.prompt or not token:
                self.status.set("Заполни промпт и ключ Gemini.")
                return
            folder = filedialog.askdirectory(parent=panel,title="Куда сохранить обложку?",
                initialdir=str(self.folder or studio.folder.get() or Path.home()))
            if folder:
                self.folder = Path(folder)
                self.launch(token)
        self.create = ttk.Button(row,text="Создать с Gemini",style="Accent.TButton",command=start)
        self.create.pack(side="right")
        self.create.configure(state="disabled" if self.busy else "normal")
        self.open = ttk.Button(row,text="Открыть PNG",command=self.open_result,
                               state="normal" if self.path else "disabled")
        self.open.pack(side="left")
        def close():
            self.prompt = text.get("1.0","end-1c")
            self.nav.app.schedule_save()
            self.panel = None
            panel.destroy()
        self.nav.open_panel(panel,"ИИ   /   Обложка YouTube",close)
        text.focus_set()

    def paint(self):
        self.canvas.delete("all")
        if self.path and self.path.is_file():
            with Image.open(self.path) as image:
                self.image = ImageTk.PhotoImage(image.resize((512,288)),master=self.canvas)
            self.canvas.create_image(256,144,image=self.image)
        else:
            self.canvas.create_text(256,144,text="Здесь появится обложка",fill="#cccccc")

    def launch(self,key):
        if self.busy:
            return
        self.busy = True
        self.path = None
        self.create.configure(state="disabled")
        self.open.configure(state="disabled")
        self.paint()
        self.status.set("Генерация… Можно перейти в другой раздел или закрыть окно.")
        self.notice.configure(text="Обложка  ·  создаётся",state="disabled")
        self.notice.pack(side="left",padx=10)
        prompt,folder = self.prompt,self.folder
        def work():
            try:
                path = generate(prompt,key,folder)
                result = path,"Готово: "+str(path)
            except urllib.error.HTTPError as error:
                result = None,{400:"Проверь ключ и параметры запроса.",403:"Нет доступа к генерации изображений.",
                    404:"Модель изображений недоступна.",429:"Исчерпана квота на генерацию."}.get(
                        error.code,f"Ошибка Gemini: HTTP {error.code}")
            except urllib.error.URLError:
                result = None,"Не удалось подключиться к Google."
            except Exception:
                result = None,"Не удалось получить или сохранить PNG. Проверь промпт и папку."
            self.results.put(result)
        threading.Thread(target=work,daemon=True).start()
        self.root.after(150,self.poll)

    def poll(self):
        try:
            self.path,message = self.results.get_nowait()
        except queue.Empty:
            self.root.after(150,self.poll)
            return
        self.busy = False
        self.status.set(message)
        title = "Обложка готова" if self.path else "Ошибка создания обложки"
        self.notice.configure(text=title,state="normal",style="Accent.TButton")
        self.root.bell()
        if self.panel is not None:
            self.create.configure(state="normal")
            self.open.configure(state="normal" if self.path else "disabled")
            self.paint()
        if self.exiting or self.nav.app.closing or self.root.state()=="iconic":
            def notify():
                ctypes.windll.user32.MessageBoxW(None,message,"AutoCensor  /  "+title,0x10040)
            if self.exiting:
                try:
                    notify()
                finally:
                    self.root.destroy()
            else:
                threading.Thread(target=notify,daemon=True).start()
