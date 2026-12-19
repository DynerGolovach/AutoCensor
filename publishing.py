"""Окна настройки чата и выбора заголовков."""
import queue
import threading
import tkinter as tk
from pathlib import Path
from tkinter import ttk, filedialog, messagebox

from PIL import Image, ImageTk, ImageFilter, ImageDraw

import twitch_chat
import video_titles
import censor_core as core


def dialog(app,title):
    win = tk.Frame(app.nav.host,bg="#161616",padx=14,pady=12)
    def close():
        win.destroy()
    app.nav.open_panel(win,title,close)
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
    removed = False
    source = Path(app.source.get())
    marker = source.parent/".autocensor"/(source.name+".chat-off")
    canvas = tk.Canvas(win,width=720,height=414,bg="#080808",highlightthickness=0,cursor="fleur")
    def import_chat():
        nonlocal rows,removed
        path = filedialog.askopenfilename(parent=win,filetypes=[("Чат JSON","*.json")])
        if not path:
            return
        try:
            rows,streamer = twitch_chat.load(Path(path))
            removed = False
            if isinstance(streamer,str) and streamer:
                app.streamer = streamer
            enabled.set(True)
            redraw()
        except Exception:
            messagebox.showerror("Чат","Не удалось прочитать JSON чата.",parent=win)
    def apply():
        if pending[0]:
            win.after_cancel(pending[0])
            redraw()
        try:
            if removed and source.with_suffix(".chat.json").is_file():
                marker.parent.mkdir(exist_ok=True)
                marker.touch()
            elif rows and marker.is_file():
                marker.unlink()
        except OSError:
            messagebox.showwarning("Чат","Не удалось сохранить выбор для следующего открытия видео.",parent=win)
        app.layouts = layouts
        app.save_settings()
        app.chat = rows
        app.chat_btn.configure(text=f"Чат · {len(rows)}" if rows else "Чат Twitch")
        app.status.set("Чат удалён из монтажа" if removed else "Настройки чата применены")
        close()
    def remove_chat():
        nonlocal rows,removed
        rows = []
        removed = True
        redraw()
    for i,name in enumerate(("YouTube","Shorts")):
        tk.Radiobutton(head,text=name,variable=tab,value=i,bg=win["bg"],fg="white",
                       selectcolor="#101010",command=lambda:switch()).pack(side="left")
    tk.Checkbutton(head,text="Показывать",variable=enabled,command=lambda:redraw(),
                   bg=win["bg"],fg=app.accent,selectcolor="#101010").pack(side="left",padx=8)
    ttk.Button(head,text="Загрузить JSON",command=import_chat).pack(side="right")
    remove = ttk.Button(head,text="Удалить чат",command=remove_chat)
    remove.pack(side="right",padx=5)
    app.label(head,"",textvariable=count_text,width=14).pack(side="right")
    canvas.pack(pady=8)
    bar = tk.Frame(win,bg=win["bg"])
    bar.pack(fill="x")
    scales = []
    pending = [None]
    def schedule(_):
        if pending[0]:
            win.after_cancel(pending[0])
        pending[0] = win.after(60,redraw)
    for title,lo,hi in (("Ширина, %",15,98),("Шрифт",22,68),("Строки",1,10)):
        s = tk.Scale(bar,label=title,from_=lo,to=hi,length=172,orient="horizontal",bg=win["bg"],
                     fg="white",highlightthickness=0,troughcolor="#303030",activebackground=app.accent)
        s.pack(side="left",padx=(0,8))
        s.configure(command=schedule)
        scales.append(s)
    ttk.Button(bar,text="Применить",style="Accent.TButton",command=apply).pack(side="right")
    hint = tk.StringVar(win)
    app.label(win,"",textvariable=hint).pack(fill="x")
    def redraw():
        if pending[0]:
            win.after_cancel(pending[0])
            pending[0] = None
        i = tab.get()
        w,h = canvas.frame.width(),canvas.frame.height()
        x0,y0 = (720-w)//2,(414-h)//2
        _,x,y,*_ = layouts[i]
        width,size,n = [s.get() for s in scales]
        width /= 100
        rw,rh = (1080,1920) if i else (1920,1080)
        pad,step,height = twitch_chat.geometry(size,n)
        x,y = max(0,min(1-width,x)),max(0,min(1-height/rh,y))
        layouts[i] = [enabled.get(),x,y,width,size,n]
        canvas.delete("chat")
        a,b = x0+x*w,y0+y*h
        remove.configure(state="normal" if rows else "disabled")
        count_text.set(f"{len(rows)} сообщ." if rows else "Нет чата")
        hint.set("«Применить» уберёт чат из YouTube и Shorts. Файл JSON останется на диске." if removed else
                 "Перетащи рамку мышью. Чем больше строк, тем больше сообщений помещается.")
        if removed:
            return
        if enabled.get():
            sample = rows[:n] or [[0,"Зритель","Вот это момент!"],[1,"Dota","ХАХАХА"]][:n]
            panel_w = round(width*rw)
            lines = twitch_chat.visible_lines(sample,panel_w,size,n)
            panel = Image.new("RGBA",(panel_w,height))
            draw = ImageDraw.Draw(panel)
            top = (n-len(lines))*step
            draw.rectangle((0,top,panel_w,height),fill=(11,13,17,153))
            bold,regular = twitch_chat.fonts(size)
            for j,(color,nick,body) in enumerate(lines):
                cy = top+pad+(j+.5)*step
                draw.text((pad,cy),nick,font=bold,fill="#"+color,anchor="lm",stroke_width=1,stroke_fill="black")
                draw.text((pad+bold.getlength(nick),cy),body,font=regular,fill="white",anchor="lm",
                          stroke_width=1,stroke_fill="black")
            panel = panel.resize((round(width*w),round(height*h/rh)),Image.Resampling.LANCZOS)
            canvas.chat_image = ImageTk.PhotoImage(panel,master=win)
            canvas.create_image(a,b,image=canvas.chat_image,anchor="nw",tags="chat")
        canvas.create_rectangle(a,b,a+width*w,b+height*h/rh,outline=app.accent if enabled.get() else "gray",
                                width=1,tags="chat")
    def switch():
        if pending[0]:
            # Значения ползунков ещё относятся к предыдущей вкладке.
            previous = 1-tab.get()
            width,size,n = [s.get() for s in scales]
            layouts[previous][3:] = [width/100,size,n]
        i = tab.get()
        active,x,y,width,size,n = layouts[i]
        enabled.set(active)
        for s,value in zip(scales,(round(width*100),size,n)):
            s.configure(command="")
            s.set(value)
            s.configure(command=schedule)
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
        if anchor and not removed:
            a,b,x,y = anchor
            i = tab.get()
            _,old_x,old_y,width,size,n = layouts[i]
            w,h = canvas.frame.width(),canvas.frame.height()
            height = twitch_chat.geometry(size,n)[2]/(1920 if i else 1080)
            nx = max(0,min(1-width,x+(e.x-a)/w))
            ny = max(0,min(1-height,y+(e.y-b)/h))
            layouts[i][1:3] = [nx,ny]
            canvas.move("chat",(nx-old_x)*w,(ny-old_y)*h)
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
        variable = tk.StringVar(frame,value)
        field = ttk.Entry(frame,width=(22,22,42)[i],style="Dark.TEntry",textvariable=variable)
        field.variable = variable
        def remember_titles(*_,var=variable,name=("streamer","hero","story")[i]):
            setattr(app,name,var.get().strip())
            app.save_settings()
        variable.trace_add("write",remember_titles)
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
