"""Монтаж одной катки: автоматический экспорт или проверка монтажного листа."""
from __future__ import annotations

import os
import queue
import threading
import tkinter as tk
from preview import Player
from navigation import Shimmer
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

import censor_core as core
import highlights as hl
import montage
import twitch_chat
import publishing
from PIL import Image, ImageTk

BG, CARD, FIELD, TEXT, DIM = "#090909", "#161616", "#0d0d0d", "#faf9f4", "#b8b8b8"


def stamp(seconds):
    ms = round(seconds*1000)
    return core.format_timecode(ms//1000) + f".{ms%1000:03d}"


class Studio(tk.Frame):
    def __init__(self, app):
        self.nav = app.nav
        self.save_settings = app.schedule_save
        super().__init__(self.nav.host)
        Shimmer(self,app)
        self.configure(bg=BG, padx=16, pady=6 if self.winfo_screenheight()<=800 else 14)
        self.accent = app.settings.accent
        self.busy = False
        self.events = queue.Queue()
        self.cancel = threading.Event()
        self.controls = []
        self.model, self.device = app.model_var.get(), app.device_var.get()
        self.analysis = None
        self.groups = [[], []]
        self.tab = 0
        self.chat = []
        self.layouts = app.preferences.layout("layouts",[[True,.025,.51,.36,34,6],[False,.05,.71,.90,46,5]])
        self.streamer = self.hero = self.story = ""
        self.title_cache = {}
        self.webcam = app.preferences.layout("webcam",None)
        self.source = tk.StringVar(self, app.source_var.get())
        self.folder = tk.StringVar(self, str(Path(self.source.get()).parent) if self.source.get() else "")
        self.mode = tk.StringVar(self, "Проверить моменты")
        self.format = tk.StringVar(self, "YouTube + Shorts")
        self.minutes = tk.StringVar(self, "18")
        self.count = tk.StringVar(self, "5")
        self.length = tk.StringVar(self, "45")
        self.pause = tk.StringVar(self, "0.85")
        self.censor = tk.BooleanVar(self, True)
        self.include_chat = tk.BooleanVar(self,False)
        self.preferred_quality = app.preferences.data.get("quality","")
        self.interval = app.preferences.data.get("interval",[])
        self.input_dir = app.preferences.data.get("studio_dir","")
        variables = {name:getattr(self,name) for name in
                     ("folder","mode","format","minutes","count","length","pause","censor","include_chat")}
        app.preferences.restore(variables)
        app.saved_vars.update(variables)
        for var in variables.values():
            var.trace_add("write",app.schedule_save)
        self.key = tk.StringVar(self,app.preferences.key)
        self.status = tk.StringVar(self, "Выбери запись одной катки")
        self.detail = tk.StringVar(self)
        self.key_status = tk.StringVar(self, "Gemini: локальный режим")
        if self.key.get():
            self.key_status.set("Gemini: ключ восстановлен")
        elif app.preferences.key_error:
            self.key_status.set("Gemini: введи ключ заново")
        self.key_version = 0
        self.key_timer = None
        self.key.trace_add("write", self.key_changed)
        self.key.trace_add("write",app.schedule_save)
        self.summary = tk.StringVar(self)
        self.start = tk.StringVar(self, "00:00:00")
        self.end = tk.StringVar(self, "00:00:00")
        self._layout()
        if self.webcam:
            self.camera_btn.configure(text="✓ Веб-камера Shorts")
        if self.source.get():
            self.set_source(Path(self.source.get()))
        self.after(80,self.poll)

    def label(self, parent, text, title=False, **kw):
        return tk.Label(parent, text=text, anchor="w", bg=parent["bg"],
                        fg=self.accent if title else DIM,
                        font=("Segoe UI Semibold",11) if title else ("Segoe UI",9), **kw)

    def button(self, parent, text, action, primary=False):
        b = ttk.Button(parent,text=text,command=action,cursor="hand2",
                       style="Accent.TButton" if primary else "TButton")
        self.controls.append(b)
        return b

    def field(self, parent, variable, values=None, **kw):
        if values:
            w = ttk.Combobox(parent, textvariable=variable, style="Dark.TCombobox",
                             values=values,state="readonly",width=10)
        else:
            w = ttk.Entry(parent,textvariable=variable,style="Dark.TEntry",width=10,**kw)
        self.controls.append(w)
        return w

    def _layout(self):
        self.columnconfigure(1,weight=1)
        self.rowconfigure(1,weight=1)
        head = tk.Frame(self,bg=BG)
        head.grid(row=0,column=0,columnspan=2,sticky="ew",pady=(0,12))
        tk.Label(head,text="Монтаж  /  Dota 2",fg=TEXT,bg=BG,
                 font=("Segoe UI Semibold",18)).pack(side="left")
        self.button(head,"Названия · 10 + 10",lambda:publishing.titles(self)).pack(side="left",padx=10)
        self.chat_btn = self.button(head,"Чат Twitch",lambda:self.camera(chat=True))
        self.chat_btn.pack(side="left")
        self.button(head,"Обложка ИИ",lambda:self.nav.covers.show(self)).pack(side="left",padx=8)
        self.button(head,"Открыть папку",self.open_folder).pack(side="right")
        self.camera_btn = self.button(head,"Веб-камера Shorts",self.camera)
        self.camera_btn.pack(side="right",padx=8)
        left = tk.Frame(self,bg=CARD,padx=15,pady=12)
        left.grid(row=1,column=0,sticky="nsew",padx=(0,12))
        for i in range(2):
            left.columnconfigure(i,weight=1,minsize=154,uniform="opts")
        def wide(widget,row,pady=3):
            widget.grid(row=row,column=0,columnspan=2,sticky="ew",pady=pady)
        wide(self.label(left,"01    Источник",True),0)
        self.button(left,"Видео с ПК",self.browse).grid(row=1,column=0,sticky="ew",padx=(0,4))
        self.button(left,"Ссылка Twitch",self.twitch).grid(row=1,column=1,sticky="ew",padx=(4,0))
        self.path_box = ttk.Entry(left,textvariable=self.source,style="Dark.TEntry",state="readonly")
        wide(self.path_box,2,6)
        self.path_box.xview_moveto(1)
        self.path_box.bind("<<Paste>>", self.paste_source)
        self.path_box.bind("<Control-KeyPress>", self.paste_source)
        wide(self.label(left,"02    Результат",True),3)
        wide(self.field(left,self.format,("YouTube + Shorts","Только YouTube","Только Shorts")),4)
        for i,(title,var) in enumerate((("YouTube, мин",self.minutes),("Shorts, шт.",self.count),
                                        ("Длина Shorts, с",self.length),("Пауза, с  ·  0 выкл.",self.pause))):
            row,col = 5+2*(i//2),i%2
            pad = (0,4) if not col else (4,0)
            self.label(left,title).grid(row=row,column=col,sticky="ew",padx=pad)
            self.field(left,var).grid(row=row+1,column=col,sticky="ew",padx=pad,pady=(0,3))
        checkbox = tk.Checkbutton(left,text="Глушить мат",bg=CARD,fg=TEXT,selectcolor=FIELD,
                                  activebackground=CARD,activeforeground=self.accent,
                                  anchor="w",variable=self.censor,cursor="hand2")
        self.controls.append(checkbox)
        wide(checkbox,9)
        wide(self.label(left,"03    Отбор моментов",True),10)
        wide(self.field(left,self.mode,("Проверить моменты","Автомонтаж и экспорт")),11)
        wide(self.label(left,"Gemini · речь и признаки игры в Google"),12,1)
        key_box = self.field(left,self.key,show="•")
        wide(key_box,13)
        key_box.bind("<Control-KeyPress>",self.paste_field)
        self.button(left,"Папка…",self.choose_folder).grid(row=14,column=0,sticky="ew",padx=(0,4),pady=6)
        self.output_box = ttk.Entry(left,textvariable=self.folder,width=12,state="readonly",style="Dark.TEntry")
        self.output_box.grid(row=14,column=1,sticky="ew",padx=(4,0))
        left.rowconfigure(15,weight=1)
        wide(self.label(left,"",textvariable=self.key_status,width=1),15,0)
        self.go = self.button(left,"▶    Начать",self.begin,True)
        wide(self.go,16)
        self.stop = ttk.Button(left,text="Остановить",style="Danger.TButton",command=self.stop_job)
        wide(self.stop,16)
        self.stop.grid_remove()

        right = tk.Frame(self,bg=CARD,padx=14,pady=12)
        right.grid(row=1,column=1,sticky="nsew")
        right.columnconfigure(0,weight=1)
        right.rowconfigure(2,weight=1)
        tabs = tk.Frame(right,bg=CARD)
        tabs.grid(row=0,column=0,sticky="ew")
        self.tabs = []
        for i,title in enumerate(("YouTube  16:9","Shorts  9:16")):
            b = self.button(tabs,title,lambda i=i:self.switch(i),not i)
            b.pack(side="left",padx=(0,6))
            self.tabs.append(b)
        self.label(tabs,"",textvariable=self.summary).pack(side="right")
        self.timeline = tk.Canvas(right,height=24,bg=FIELD,highlightthickness=0,cursor="hand2")
        self.timeline.grid(row=1,column=0,sticky="ew",pady=(12,8))
        self.timeline.bind("<Configure>",lambda _:self.draw())
        self.timeline.bind("<Button-1>",self.seek)
        body = tk.Frame(right,bg=FIELD)
        body.grid(row=2,column=0,sticky="nsew")
        self.tree = ttk.Treeview(body,columns=("yes","start","end","score","reason"),
                                 show="headings",height=4,selectmode="browse")
        for name,title,width in (("yes","✓",42),("start","Начало",88),("end","Конец",88),
                                 ("score","Балл",60),("reason","Причина отбора",230)):
            self.tree.heading(name,text=title)
            self.tree.column(name,width=width,minwidth=38,stretch=name=="reason",
                             anchor="w" if name=="reason" else "center")
        scroll = ttk.Scrollbar(body,command=self.tree.yview)
        scroll.pack(side="right",fill="y")
        self.tree.pack(fill="both",expand=True)
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.tag_configure("off",foreground="#858585")
        self.tree.bind("<<TreeviewSelect>>",self.selection)
        self.tree.bind("<ButtonRelease-1>",self.click_row)
        self.tree.bind("<space>",lambda _:self.toggle())
        self.empty = tk.Label(body,bg="#101010",fg=DIM,font=("Segoe UI",11),
            text="Здесь появятся эпизоды матча\n\nОтметь нужные и проверь границы перед экспортом.")
        self.empty.place(relx=.5,rely=.55,anchor="center")
        self.quote = tk.StringVar(self)
        ttk.Entry(right,textvariable=self.quote,state="readonly",style="Dark.TEntry").grid(
            row=3,column=0,sticky="ew",pady=(8,4))
        edit = tk.Frame(right,bg=CARD)
        edit.grid(row=4,column=0,sticky="ew",pady=4)
        for label,var in (("От",self.start),("До",self.end)):
            self.label(edit,label).pack(side="left")
            self.field(edit,var).pack(side="left",padx=5,fill="x",expand=True)
        self.button(edit,"Изменить",lambda:self.edit(False)).pack(side="left",padx=3)
        self.button(edit,"+ Добавить",lambda:self.edit(True)).pack(side="left")
        actions = tk.Frame(right,bg=CARD)
        actions.grid(row=5,column=0,sticky="ew",pady=6)
        self.button(actions,"Все / снять",self.toggle_all).pack(side="left")
        self.button(actions,"▷ Просмотр",lambda:self.render(True)).pack(side="left",padx=6)
        self.button(actions,"Экспорт выбранного",lambda:self.render(False),True).pack(side="right")
        self.label(right,"",True,textvariable=self.status,width=1).grid(row=6,column=0,sticky="ew")
        self.progress = ttk.Progressbar(right,maximum=100,style="Censor.Horizontal.TProgressbar")
        self.progress.grid(row=7,column=0,sticky="ew",pady=5)
        self.label(right,"",textvariable=self.detail,width=1).grid(row=8,column=0,sticky="ew")

    def paste_field(self,event):
        if event.keycode == 86:  # Windows VK_V, включая русскую раскладку
            event.widget.event_generate("<<Paste>>")
            return "break"

    def paste_source(self,event):
        if event.type == tk.EventType.KeyPress and event.keycode != 86:
            return
        if not self.busy:
            try:
                link = self.clipboard_get().strip()
            except tk.TclError:
                return "break"
            self.twitch(link)
        return "break"

    def key_changed(self,*_):
        self.key_version += 1
        if self.key_timer:
            self.after_cancel(self.key_timer)
            self.key_timer = None
        key = self.key.get().strip()
        if not key:
            self.key_status.set("Gemini: локальный режим")
            return
        self.key_status.set("Gemini: проверяю ключ…")
        version = self.key_version
        def verify():
            try:
                result = hl.verify_gemini(key)
            except Exception:
                result = "Проверка не удалась"
            self.events.put(("key",(version,result)))
        def launch():
            self.key_timer = None
            threading.Thread(target=verify,daemon=True).start()
        self.key_timer = self.after(450,launch)

    def choose_folder(self,parent=None):
        chosen = filedialog.askdirectory(parent=parent or self,title="Куда сохранить видео?",
                                         initialdir=self.folder.get() or str(Path.home()))
        if chosen:
            self.folder.set(chosen)
            self.output_box.xview_moveto(1)
        return bool(chosen)

    def open_folder(self):
        if self.folder.get() and Path(self.folder.get()).is_dir():
            os.startfile(self.folder.get())
        elif self.choose_folder():
            os.startfile(self.folder.get())

    def browse(self):
        path = filedialog.askopenfilename(parent=self,initialdir=self.input_dir or str(Path.home()/"Videos"),
                                          filetypes=[("Видео","*.mp4 *.mkv *.ts *.mov")])
        if path:
            self.set_source(Path(path))

    def set_source(self,path):
        self.input_dir = str(path.parent)
        self.source.set(str(path))
        self.path_box.xview_moveto(1)
        if not self.folder.get():
            self.folder.set(str(path.parent))
        self.analysis = None
        self.groups = [[],[]]
        self.switch(0)
        self.status.set("Запись выбрана")
        self.chat = []
        self.streamer = self.hero = self.story = ""
        self.title_cache.clear()
        sidecar = path.with_suffix(".chat.json")
        if sidecar.is_file() and not (path.parent/".autocensor"/(path.name+".chat-off")).exists():
            try:
                self.chat,streamer = twitch_chat.load(sidecar)
                self.streamer = streamer if isinstance(streamer,str) else ""
            except Exception:
                self.detail.set("Не удалось открыть файл чата")
        saved = self.nav.app.preferences.data.get("titles")
        if isinstance(saved,list) and len(saved)==4 and saved[0]==str(path) and all(isinstance(s,str) for s in saved):
            self.streamer,self.hero,self.story = saved[1:]
        self.chat_btn.configure(text=f"Чат · {len(self.chat)}" if self.chat else "Чат Twitch")

    def camera(self,chat=False):
        source = Path(self.source.get())
        if not source.is_file():
            self.status.set("Сначала выбери видео. Чат можно скачать через «Ссылка Twitch».")
            return
        at = self.groups[self.tab][self.current()].start if self.current() is not None else None
        def capture(report,log):
            import av
            with av.open(str(source)) as video:
                video.seek(int(at*av.time_base) if at is not None else min(60*av.time_base, (video.duration or 0)//3))
                frame = next(video.decode(video=0))
                image = frame.to_image()
                image.thumbnail((854,480),Image.Resampling.LANCZOS)
                return image
        def display(image):
            self.status.set("Настройки чата")
            publishing.chat_editor(self,image)
        self.run("Подготавливаю кадр…",capture,display if chat else self._camera_picker)

    def _camera_picker(self,image):
        dlg = tk.Frame(self.nav.host,bg=CARD,padx=12,pady=12)
        self.label(dlg,"Выдели мышкой область веб-камеры",True).pack(fill="x",pady=6)
        w,h = image.size
        canvas = tk.Canvas(dlg,width=w,height=h,highlightthickness=0,cursor="crosshair")
        canvas.pack()
        canvas.frame = ImageTk.PhotoImage(image,master=canvas)
        canvas.create_image(0,0,image=canvas.frame,anchor="nw")
        rectangle = canvas.create_rectangle(0,0,0,0,width=2,outline=self.accent)
        if self.webcam:
            x,y,cw,ch = self.webcam
            canvas.coords(rectangle,x*w,y*h,(x+cw)*w,(y+ch)*h)
        def drag(event):
            x,y = origin
            canvas.coords(rectangle,x,y,max(0,min(w,event.x)),max(0,min(h,event.y)))
        def close():
            dlg.destroy()
            self.status.set("Настройки кадра Shorts")
        def accept(clear=False):
            a,b,c,d = canvas.coords(rectangle)
            if not clear and (abs(c-a)<16 or abs(d-b)<16):
                messagebox.showwarning("Веб-камера","Выдели прямоугольник крупнее.",parent=dlg)
                return
            self.webcam = None if clear else (min(a,c)/w,min(b,d)/h,abs(c-a)/w,abs(d-b)/h)
            self.save_settings()
            self.camera_btn.configure(text="✓ Веб-камера Shorts" if self.webcam else "Веб-камера Shorts")
            close()
        origin = []
        def press(event):
            origin[:] = [event.x,event.y]
            canvas.coords(rectangle,event.x,event.y,event.x,event.y)
        canvas.bind("<Button-1>",press)
        canvas.bind("<B1-Motion>",drag)
        self.nav.open_panel(dlg,"Веб-камера для Shorts",close)
        ttk.Button(dlg,text="Без веб-камеры",command=lambda:accept(True)).pack(side="left",pady=8)
        ttk.Button(dlg,text="Применить",style="Accent.TButton",command=accept).pack(side="right",pady=8)

    def twitch(self,initial=""):
        dialog = tk.Frame(self.nav.host,bg=CARD,padx=18,pady=16,width=590,height=450)
        dialog.pack_propagate(False)
        link = tk.StringVar(dialog,initial)
        quality = tk.StringVar(dialog)
        begin = tk.StringVar(dialog,"00:00:00")
        finish = tk.StringVar(dialog,"")
        note = tk.StringVar(dialog,"Вставь ссылку или ID записи Twitch")
        self.label(dialog,"Twitch  /  Запись трансляции",True).pack(fill="x")
        address = ttk.Entry(dialog,textvariable=link,style="Dark.TEntry")
        address.pack(fill="x",pady=8)
        address.bind("<Control-KeyPress>",self.paste_field)
        address.bind("<Return>",lambda _:get.invoke())
        dialog.after_idle(address.focus_set)
        info, inbox = {},queue.Queue()
        def close():
            dialog.destroy()
        self.nav.open_panel(dialog,"Twitch  /  Запись трансляции",close)
        def receive():
            if inbox.empty():
                dialog.after(100,receive)
                return
            data = inbox.get()
            get.configure(state="normal")
            address.configure(state="normal")
            if isinstance(data,Exception):
                note.set(str(data)[:155])
                return
            info.update(data)
            note.set(f"{data['streamer']}  ·  {core.format_timecode(data['duration'])}  ·  {data['title']}")
            options.configure(values=list(data["qualities"]))
            if self.preferred_quality in data["qualities"]:
                quality.set(self.preferred_quality)
            else:
                options.current(0)
            if isinstance(self.interval,list) and len(self.interval)==3 and self.interval[0]==data["id"]:
                begin.set(self.interval[1])
                finish.set(self.interval[2])
            else:
                begin.set("00:00:00")
                finish.set(stamp(data["duration"]))
            for b in buttons:
                b.configure(state="normal")
        def fetch():
            url = link.get()
            def work():
                try:
                    inbox.put(montage.vod_info(url))
                except Exception as exc:
                    inbox.put(exc)
            info.clear()
            address.configure(state="disabled")
            for b in buttons+[get]:
                b.configure(state="disabled")
            note.set("Запрашиваю доступные варианты качества…")
            threading.Thread(target=work,daemon=True).start()
            dialog.after(100,receive)
        get = ttk.Button(dialog,text="Получить информацию",command=fetch)
        get.pack(fill="x")
        self.label(dialog,"",textvariable=note,wraplength=495,height=3,justify="left").pack(fill="x")
        options = ttk.Combobox(dialog,state="readonly",style="Dark.TCombobox",textvariable=quality)
        options.pack(fill="x")
        trim = tk.Frame(dialog,bg=CARD)
        trim.pack(fill="x",pady=10)
        for text,var in (("Начало",begin),("Конец",finish)):
            self.label(trim,text).pack(side="left")
            ttk.Entry(trim,width=13,textvariable=var,style="Dark.TEntry").pack(side="left",expand=True)
        self.label(dialog,"Для полной записи оставь исходные границы.").pack(fill="x")
        def remember_quality(*_):
            if quality.get():
                self.preferred_quality = quality.get()
                self.save_settings()
        quality.trace_add("write",remember_quality)
        include_chat = self.include_chat
        tk.Checkbutton(dialog,text="Скачать и добавить чат к видео",variable=include_chat,
                       bg=CARD,fg=TEXT,selectcolor=FIELD,anchor="w").pack(fill="x",pady=4)
        def download(auto):
            try:
                a,b = hl.parse_time(begin.get()),hl.parse_time(finish.get())
                if not 0 <= a < b <= info["duration"]+.001:
                    raise ValueError("Границы выходят за пределы записи.")
            except ValueError as exc:
                note.set(str(exc))
                return
            q = quality.get()
            self.interval = [info["id"],begin.get(),finish.get()]
            self.save_settings()
            if auto is not None and not self.folder.get() and not self.choose_folder(dialog):
                return
            folder = Path(self.folder.get())
            with_chat = include_chat.get()
            close()
            if auto is None:
                target = Path(f"Twitch_{info['id']}_{int(a)}-{int(b)}_chat.json")
                target = Path(filedialog.asksaveasfilename(parent=self,initialdir=self.folder.get() or str(Path.home()),
                    initialfile=target.name,defaultextension=".json",filetypes=[("Чат Twitch","*.json")]) or ".")
                if target==Path("."):
                    return
                def saved(rows):
                    self.status.set(f"Скачано сообщений: {len(rows)}")
                    self.detail.set(target.name+" · Для размещения открой «Чат Twitch» → «Загрузить JSON»")
                    if Path(self.source.get()).is_file() and messagebox.askyesno(
                            "Чат","Привязать чат к текущему видео? Начало выбранного интервала станет нулевой секундой.",parent=self):
                        self.chat = rows
                        self.streamer = info.get("streamer") or ""
                        self.chat_btn.configure(text=f"Чат · {len(rows)}")
                self.run("Скачиваю чат",lambda report,log:twitch_chat.save(
                    target,info,a,b,self.cancel,report),saved)
                return
            def work(report,log):
                path = montage.download(info,q,a,b,folder,self.cancel,report,log)
                if with_chat:
                    try:
                        twitch_chat.save(path.with_suffix(".chat.json"),info,a,b,self.cancel,report)
                    except core.CancelledError:
                        raise
                    except Exception as exc:
                        return path,str(exc)
                return path,""
            def ready(result):
                path,error = result
                self.set_source(path)
                self.streamer = info.get("streamer") or ""
                if error:
                    messagebox.showwarning("Чат",f"Видео сохранено. Чат не скачан: {error}",parent=self)
                if auto:
                    self.begin()
            self.run("Загружаю запись Twitch",work,ready)
        buttons = []
        for label,auto in (("Скачать",False),("Только чат",None),("Скачать и начать",True)):
            btn = ttk.Button(dialog,text=label,state="disabled",command=lambda a=auto:download(a))
            btn.pack(side="left",expand=True,fill="x",padx=3)
            buttons.append(btn)
        def invalidate(*_):
            for b in buttons:
                b.configure(state="disabled")
            options.configure(values=())
            quality.set("")
            note.set("Нажми «Получить информацию» для новой ссылки.")
        link.trace_add("write",invalidate)

    def begin(self):
        path = Path(self.source.get())
        if not path.is_file():
            self.status.set("Выбери «Ссылка Twitch» или «Видео с ПК»")
            return
        if not self.folder.get() and not self.choose_folder():
            return
        folder = Path(self.folder.get())
        try:
            minutes,count,length = int(self.minutes.get()),int(self.count.get()),int(self.length.get())
            if not (1<=minutes<=120 and 1<=count<=30 and 10<=length<=180):
                raise ValueError
        except ValueError:
            messagebox.showwarning("Настройки","YouTube: 1–120 мин. Shorts: 1–30 штук, по 10–180 секунд.",parent=self)
            return
        key = self.key.get().strip()
        def work(report,log):
            data, cache = hl.analyze(path,folder,self.model,self.device,self.cancel,
                                      lambda f,s:report(f*.95,s),log)
            report(.96,"Отбор эпизодов" + (" · Gemini" if key else ""))
            clips, shorts, protected = hl.select_clips(data,minutes*60,length,cache,key,self.cancel,log)
            for i,c in enumerate(shorts):
                c.selected = i<count
            return data, clips, shorts, protected
        def ready(result):
            self.analysis,clips,shorts,self.protected = result
            self.title_cache.clear()
            self.groups = [clips,shorts]
            self.switch(1 if self.format.get()=="Только Shorts" else 0)
            self.status.set("Анализ завершён · проверь выбранные эпизоды")
            if self.mode.get()=="Автомонтаж и экспорт":
                self.render(False)
        self.run("Анализ матча",work,ready)

    def switch(self,tab):
        if self.busy:
            return
        self.tab = tab
        for i,b in enumerate(self.tabs):
            b.configure(style="Accent.TButton" if tab==i else "TButton")
        self.tree.delete(*self.tree.get_children())
        self.quote.set("")
        for i,c in enumerate(self.groups[tab]):
            self.tree.insert("","end",iid=str(i))
            self.update_row(i,c)
        if self.groups[tab]:
            self.empty.place_forget()
            self.tree.selection_set("0")
        else:
            self.empty.place(relx=.5,rely=.55,anchor="center")
        self.draw()

    def update_row(self,i,c):
        self.tree.item(str(i),values=("✓" if c.selected else "–", core.format_timecode(c.start),
                       core.format_timecode(c.end),c.score,c.reason),tags=() if c.selected else ("off",))

    def draw(self):
        self.timeline.delete("all")
        self.markers = []
        if not self.analysis:
            self.summary.set("")
            return
        self.update_summary()
        scale = self.timeline.winfo_width()/self.analysis.duration
        for c in self.groups[self.tab]:
            self.markers.append(self.timeline.create_rectangle(c.start*scale,3,c.end*scale,21,outline=FIELD,
                                           fill=self.accent if c.selected else "#424242"))

    def update_summary(self):
        selected = [c for c in self.groups[self.tab] if c.selected]
        self.summary.set(f"{len(selected)} эп.   ·   {core.format_timecode(sum(c.end-c.start for c in selected))}")

    def seek(self,event):
        if self.analysis and not self.busy:
            time = event.x*self.analysis.duration/max(1,self.timeline.winfo_width())
            for i,c in enumerate(self.groups[self.tab]):
                if c.start <= time <= c.end:
                    self.tree.selection_set(str(i))
                    self.tree.see(str(i))
                    return

    def current(self):
        ids = self.tree.selection()
        return int(ids[0]) if ids else None

    def selection(self,_):
        i = self.current()
        if i is not None:
            c = self.groups[self.tab][i]
            self.start.set(stamp(c.start))
            self.end.set(stamp(c.end))
            self.quote.set(" ".join(w for a,b,w in self.analysis.words if b>c.start and a<c.end))

    def click_row(self,event):
        if self.tree.identify_column(event.x)=="#1" and self.tree.identify_row(event.y):
            self.toggle()

    def toggle(self):
        i = self.current()
        if not self.busy and i is not None:
            c = self.groups[self.tab][i]
            c.selected = not c.selected
            self.update_row(i,c)
            self.timeline.itemconfigure(self.markers[i],fill=self.accent if c.selected else "#424242")
            self.update_summary()

    def toggle_all(self):
        clips = self.groups[self.tab]
        select = not any(c.selected for c in clips)
        for i,c in enumerate(clips):
            c.selected = select
            self.update_row(i,c)
        self.draw()

    def edit(self,add):
        if not self.analysis:
            return
        try:
            a,b = hl.parse_time(self.start.get()),hl.parse_time(self.end.get())
            if not 0 <= a < b <= self.analysis.duration+.001 or b-a < .25:
                raise ValueError("Укажи отрезок записи длиной хотя бы 0,25 секунды.")
            if self.tab and b-a>180:
                raise ValueError("Shorts — до 180 секунд.")
        except ValueError as exc:
            messagebox.showwarning("Границы",str(exc),parent=self)
            return
        clips = self.groups[self.tab]
        c = hl.Clip(a,min(b,self.analysis.duration),100,"Вручную")
        if add:
            clips.append(c)
        elif self.current() is not None:
            clips[self.current()] = c
        else:
            return
        if not self.tab:
            clips.sort(key=lambda item:item.start)
        self.switch(self.tab)
        idx = str(clips.index(c))
        self.tree.selection_set(idx)
        self.tree.see(idx)

    def render(self,preview):
        if not self.analysis:
            self.status.set("Сначала запусти анализ матча")
            return
        try:
            pause = float(self.pause.get().replace(",","."))
            if pause != 0 and not .5<=pause<=10:
                raise ValueError
        except ValueError:
            messagebox.showwarning("Пауза","Укажи от 0,5 до 10 секунд или 0 для отключения.",parent=self)
            return
        path = Path(self.source.get())
        folder = Path(self.folder.get())
        horizontal,shorts = self.groups
        if preview:
            if self.current() is None:
                return
            try:
                a,b = hl.parse_time(self.start.get()),hl.parse_time(self.end.get())
                if not 0 <= a < b <= self.analysis.duration+.001 or b-a < .25:
                    raise ValueError("Проверь границы эпизода.")
                spans = hl.montage_ranges([hl.Clip(a,b,0,"")],self.analysis.words,self.protected,pause)
                muted = montage.muted_words([w for w in self.analysis.words if w[0]<b and w[1]>a]) if self.censor.get() else []
                Player(self,path,(a,b),spans,muted,bool(self.tab),self.webcam,(self.chat,self.layouts))
            except (ValueError,OSError) as exc:
                messagebox.showwarning("Просмотр",str(exc),parent=self)
            return
        elif self.format.get()=="Только Shorts":
            horizontal = []
        elif self.format.get()=="Только YouTube":
            shorts = []
        if not any(c.selected for c in horizontal+shorts):
            self.status.set("Выбери эпизоды в отмеченном формате экспорта")
            return
        censor = self.censor.get()
        def work(report,log):
            folder.mkdir(parents=True,exist_ok=True)
            return montage.export(path,folder,self.analysis,self.protected,horizontal,shorts,
                                  pause,censor,self.cancel,report,log,webcam=self.webcam,chat=(self.chat,self.layouts))
        def ready(paths):
            self.status.set(f"Сохранено видео: {len(paths)}")
        self.run("Экспорт видео",work,ready)

    def run(self,title,work,ready):
        if self.busy:
            return
        self.busy = True
        self.cancel.clear()
        for control in self.controls:
            control.configure(state="disabled")
        self.go.grid_remove()
        self.stop.grid()
        self.progress["value"] = 0
        self.status.set(title)
        self.detail.set("")
        def worker():
            try:
                result = work(lambda f,s:self.events.put(("progress",(f,s))),
                              lambda text:self.events.put(("log",text)))
                self.events.put(("done",(ready,result)))
            except Exception as exc:
                self.events.put(("error",exc))
        threading.Thread(target=worker,daemon=True).start()

    def poll(self):
        try:
            for _ in range(50):
                kind,payload = self.events.get_nowait()
                if kind=="key":
                    version,result = payload
                    if version == self.key_version:
                        self.key_status.set("Gemini: "+result)
                elif kind=="progress":
                    f,title = payload
                    self.progress["value"] = f*100
                    if not self.cancel.is_set():
                        self.status.set(f"{f:.0%}   ·   {title}")
                elif kind=="log":
                    self.detail.set(payload)
                else:
                    self.busy = False
                    if self.nav.app.closing:
                        return
                    for w in self.controls:
                        w.configure(state="readonly" if isinstance(w,ttk.Combobox) else "normal")
                    self.stop.grid_remove()
                    self.go.grid()
                    if kind=="error":
                        self.status.set("Остановлено" if self.cancel.is_set() else "Ошибка")
                        if not self.cancel.is_set():
                            messagebox.showerror("Монтаж",str(payload),parent=self)
                    else:
                        self.progress["value"] = 100
                        ready,result = payload
                        ready(result)
        except queue.Empty:
            pass
        except Exception as exc:
            messagebox.showerror("Монтаж",str(exc),parent=self)
        finally:
            if self.winfo_exists():
                self.after(100,self.poll)

    def stop_job(self):
        self.cancel.set()
        self.status.set("Завершаю текущий шаг…")
