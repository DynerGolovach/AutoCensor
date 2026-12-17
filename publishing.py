"""Окна настройки чата и выбора заголовков."""
import queue
import threading
import tkinter as tk
from pathlib import Path
from tkinter import ttk, filedialog, messagebox

from PIL import Image, ImageTk, ImageFilter

import twitch_chat
import video_titles
import censor_core as core


def dialog(app,title):
    win = tk.Toplevel(app,bg="#161616",padx=14,pady=12)
    win.title(title)
    win.transient(app)
    win.grab_set()
    win.geometry(f"+{app.winfo_rootx()+45}+{app.winfo_rooty()+20}")
    def close():
        win.destroy()
        app.grab_set()
    win.protocol("WM_DELETE_WINDOW",close)
    return win,close


def chat_editor(app,image):
    win,close = dialog(app,"Чат Twitch  /  Размещение")
    head = tk.Frame(win,bg=win["bg"])
    head.pack(fill="x")
    layouts = [list(row) for row in app.layouts]
    tab = tk.IntVar(win,app.tab)
    count_text = tk.StringVar(win)
    enabled = tk.BooleanVar(win)
    rows = app.chat
    canvas = tk.Canvas(win,width=720,height=414,bg="#080808",highlightthickness=0,cursor="fleur")
    def import_chat():
        nonlocal rows
        path = filedialog.askopenfilename(parent=win,filetypes=[("Чат JSON","*.json")])
        if not path:
            return
        try:
            rows,streamer = twitch_chat.load(Path(path))
            if isinstance(streamer,str) and streamer:
                app.streamer = streamer
            enabled.set(True)
            redraw()
        except Exception:
            messagebox.showerror("Чат","Не удалось прочитать JSON чата.",parent=win)
    def apply():
        app.layouts = layouts
        app.chat = rows
        app.chat_btn.configure(text=f"Чат · {len(rows)}" if rows else "Чат Twitch")
        close()
    for i,name in enumerate(("YouTube","Shorts")):
        tk.Radiobutton(head,text=name,variable=tab,value=i,bg=win["bg"],fg="white",
                       selectcolor="#101010",command=lambda:switch()).pack(side="left")
    tk.Checkbutton(head,text="Показывать",variable=enabled,command=lambda:redraw(),
                   bg=win["bg"],fg=app.accent,selectcolor="#101010").pack(side="left",padx=8)
    ttk.Button(head,text="Загрузить JSON",command=import_chat).pack(side="right")
    app.label(head,"",textvariable=count_text).pack(side="right",padx=10)
    canvas.pack(pady=8)
    bar = tk.Frame(win,bg=win["bg"])
    bar.pack(fill="x")
    scales = []
    for title,lo,hi in (("Ширина, %",15,98),("Шрифт",22,68),("Строки",1,10)):
        s = tk.Scale(bar,label=title,from_=lo,to=hi,length=172,orient="horizontal",bg=win["bg"],
                     fg="white",highlightthickness=0,troughcolor="#303030",activebackground=app.accent)
        s.pack(side="left",padx=(0,8))
        s.bind("<B1-Motion>",lambda _:win.after_idle(redraw))
        s.bind("<ButtonRelease-1>",lambda _:win.after_idle(redraw))
        s.bind("<KeyRelease>",lambda _:win.after_idle(redraw))
        scales.append(s)
    ttk.Button(bar,text="Применить",style="Accent.TButton",command=apply).pack(side="right")
    app.label(win,"Перетащи рамку мышью. Чат для другого формата настраивается на соседней вкладке.").pack(fill="x")
    def redraw():
        i = tab.get()
        w,h = canvas.frame.width(),canvas.frame.height()
        x0,y0 = (720-w)//2,(414-h)//2
        _,x,y,*_ = layouts[i]
        width,size,n = [s.get() for s in scales]
        width /= 100
        step = round(size*1.25)/(1920 if i else 1080)
        x,y = max(0,min(1-width,x)),max(0,min(1-step*n,y))
        layouts[i] = [enabled.get(),x,y,width,size,n]
        canvas.delete("chat")
        a,b = x0+x*w,y0+y*h
        canvas.create_rectangle(a,b,a+width*w,b+n*step*h,outline=app.accent if enabled.get() else "gray",
                                width=2,fill="#0b0b0b",stipple="gray50",tags="chat")
        count_text.set(f"{len(rows)} сообщений" if rows else "Пример чата")
        sample = rows[:n] or [[0,"Зритель","Вот это момент!"],[1,"Dota","ХАХАХА"]][:n]
        for j,(_,user,text) in enumerate(reversed(sample)):
            font_size = max(5,round(step*h*.76))
            canvas.create_text(a+2,b+(n-j-.5)*step*h,anchor="w",fill="white",
                font=("Arial",-font_size,"bold"),text=f"{user}: {text}"[:int(width*w/font_size*1.65)],tags="chat")
    def switch():
        i = tab.get()
        active,x,y,width,size,n = layouts[i]
        enabled.set(active)
        for s,value in zip(scales,(round(width*100),size,n)):
            s.set(value)
        if i:
            bg = image.resize((230,408)).filter(ImageFilter.GaussianBlur(12))
            front = image.copy()
            front.thumbnail(bg.size)
            bg.paste(front,((230-front.width)//2,int((408-front.height)*(.62 if app.webcam else .5))))
        else:
            bg = image.copy()
            bg.thumbnail((720,408))
        canvas.delete("all")
        canvas.frame = ImageTk.PhotoImage(bg,master=win)
        canvas.create_image(360,207,image=canvas.frame)
        redraw()
    anchor = []
    def press(e):
        x,y = layouts[tab.get()][1:3]
        anchor[:] = [e.x,e.y,x,y]
    def drag(e):
        if anchor:
            a,b,x,y = anchor
            layouts[tab.get()][1:3] = [x+(e.x-a)/canvas.frame.width(),y+(e.y-b)/canvas.frame.height()]
            redraw()
    canvas.bind("<Button-1>",press)
    canvas.bind("<B1-Motion>",drag)
    switch()


def titles(app):
    if not app.analysis:
        app.status.set("Сначала запусти анализ матча")
        return
    win,close = dialog(app,"Названия для YouTube и Shorts")
    fields = []
    top = tk.Frame(win,bg=win["bg"])
    top.pack(fill="x")
    for i,(label,value) in enumerate(zip(("Стример","Герой (необязательно)","Сюжет / что произошло"),(app.streamer,app.hero,app.story))):
        frame = tk.Frame(top,bg=top["bg"])
        frame.pack(side="left",padx=4,expand=True,fill="x")
        app.label(frame,label).pack(fill="x")
        field = ttk.Entry(frame,width=(22,22,42)[i],style="Dark.TEntry")
        field.insert(0,value)
        field.pack(fill="x")
        fields.append(field)
    choices = {"YouTube · вся нарезка":app.groups[0]}
    for i,c in enumerate(app.groups[1]):
        if c.selected or (app.tab and app.current()==i):
            choices[f"Shorts {i+1} · {core.format_timecode(c.start)}"] = [c]
    picker = ttk.Combobox(win,values=list(choices),state="readonly",style="Dark.TCombobox")
    picker.pack(fill="x",pady=8)
    picker.current(next((k for k,name in enumerate(choices) if app.tab and app.current() is not None
                         and name.startswith(f"Shorts {app.current()+1} ")),0))
    box = tk.Listbox(win,bg="#0b0b0b",fg="white",font=("Segoe UI",10),selectbackground=app.accent,
                     selectforeground="black",height=10,width=102,highlightthickness=0,activestyle="none",exportselection=False)
    box.pack(fill="both",expand=True)
    edit = ttk.Entry(win,style="Dark.TEntry")
    edit.pack(fill="x",pady=8)
    note = tk.StringVar(win)
    def select(*_):
        if box.curselection():
            edit.delete(0,"end")
            edit.insert(0,box.get(box.curselection()[0]))
    def copy(*_):
        if edit.get():
            win.clipboard_clear()
            win.clipboard_append(edit.get())
            note.set("Название скопировано")
    box.bind("<<ListboxSelect>>",select)
    box.bind("<Double-1>",copy)
    def save():
        target = filedialog.asksaveasfilename(parent=win,initialdir=app.folder.get(),defaultextension=".txt",
                    initialfile="Названия.txt",filetypes=[("Текст","*.txt")])
        if target:
            try:
                groups = []
                for name in choices:
                    _,_,_,values = variants(name)
                    groups.append(name+"\n"+"\n".join(f"{i}. {s}" for i,s in enumerate(values,1)))
                Path(target).write_text("\n\n".join(groups),encoding="utf-8-sig")
                note.set("Сохранено: "+Path(target).name)
            except OSError as exc:
                messagebox.showerror("Названия",str(exc),parent=win)
    def variants(name):
        from dataclasses import replace
        app.streamer,app.hero,app.story = (w.get().strip() for w in fields)
        short = name.startswith("Shorts")
        clips = choices[name]
        if short:
            clips = [replace(clips[0],selected=True)]
        lines = video_titles.context(app.analysis.words,clips)
        params = (lines,app.streamer,app.hero,app.story,short)
        key = (name,app.streamer,app.hero,app.story,tuple(lines))
        values = app.title_cache.get(key) or video_titles.local(*params)
        return key,params,lines,values
    def show(*_):
        key,_,lines,values = variants(picker.get())
        box.delete(0,"end")
        box.insert("end",*values)
        box.selection_set(0)
        select()
        note.set(("Gemini" if key in app.title_cache else "Локально")+" · 10 вариантов"+
                 ("" if lines else " · Нет речи, добавь сюжет вручную"))
    def ai():
        token = app.key.get().strip()
        if not token:
            note.set("Введи ключ Gemini в окне монтажа")
            return
        key,params,_,fallback = variants(picker.get())
        inbox = queue.Queue()
        def work():
            try:
                items = video_titles.gemini(*params,token)
                inbox.put(list(dict.fromkeys(items+fallback))[:10] if items else None)
            except Exception:
                inbox.put(None)
        def receive():
            if inbox.empty():
                win.after(120,receive)
                return
            result = inbox.get()
            button.configure(state="normal")
            if result:
                app.title_cache[key] = result
                show()
            else:
                note.set("Gemini не ответил. Доступны локальные варианты.")
        note.set("Gemini · отправляю реплики выбранного видео…")
        button.configure(state="disabled")
        threading.Thread(target=work,daemon=True).start()
        win.after(120,receive)
    bar = tk.Frame(win,bg=win["bg"])
    bar.pack(fill="x")
    ttk.Button(bar,text="Обновить",command=show).pack(side="left")
    button = ttk.Button(bar,text="Создать с Gemini",command=ai)
    button.pack(side="left",padx=6)
    ttk.Button(bar,text="Все в TXT",command=save).pack(side="left")
    ttk.Button(bar,text="Копировать",command=copy,style="Accent.TButton").pack(side="right")
    app.label(win,"",textvariable=note).pack(fill="x",pady=5)
    picker.bind("<<ComboboxSelected>>",show)
    for field in fields:
        field.bind("<Return>",show)
    show()
