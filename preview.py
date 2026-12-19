"""Потоковый просмотр эпизода без промежуточного видео на диске."""
import queue
import subprocess
import threading
import time
import tempfile
import twitch_chat
import tkinter as tk
from tkinter import ttk

import av
from PIL import ImageTk

import censor_core as core
import montage


class _LivePipe:
    """Windows иногда сообщает, что stdout FFmpeg допускает seek. Передаём PyAV только чтение."""
    def __init__(self, pipe):
        self.read = pipe.read

    def seekable(self):
        return False


def remaining(spans, position):
    for i,(a,b) in enumerate(spans):
        if position < b-a:
            return [(a+position,b),*spans[i+1:]]
        position -= b-a
    return []


def _decode(path, group, muted, vertical, webcam, stop, packets, chat, elapsed):
    """Декодирование на опережение. Очередь ограничена, в памяти только YUV и PCM."""
    def send(item):
        while not stop.is_set():
            try:
                packets.put(item,timeout=.05)
                return True
            except queue.Full:
                pass
        return False
    try:
        with tempfile.TemporaryDirectory() as folder:
            if stop.is_set():
                return
            start = group[0][0]
            args = [core.find_tool("ffmpeg"),"-nostdin","-loglevel","error","-ss",str(start),
                    "-t",str(group[-1][1]-start),"-threads","3","-i",str(path),
                    "-filter_complex_threads","3","-filter_complex",
                    twitch_chat.overlay(montage._graph(group,muted,vertical,True,webcam),chat,group,vertical,folder),
                    "-map","[out]","-map","[sound]","-pix_fmt","yuv420p",
                    "-c:v","rawvideo","-threads:v","2","-c:a","pcm_s16le","-ar","48000",
                    "-ac","2","-f","nut","pipe:1"]
            with subprocess.Popen(args,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                                  **core._popen_kwargs()) as proc:
                try:
                    with av.open(_LivePipe(proc.stdout),format="nut",options={"analyzeduration":"100000",
                                                                 "probesize":"32768"}) as media:
                        origin = None
                        for frame in media.decode():
                            if origin is None:
                                origin = frame.time
                            if not send((elapsed+frame.time-origin,frame)):
                                return
                    if proc.wait():
                        raise ValueError("FFmpeg не смог прочитать эпизод")
                finally:
                    if proc.poll() is None:
                        proc.kill()
        send(None)
    except Exception as exc:
        send(exc)


def stream(path, spans, muted, vertical, webcam, stop, events, chat=None, paused=None):
    # Не больше двух декодеров. Следующий стартует, когда до склейки остаётся
    # не более двух секунд, и не блокирует чтение первого.
    groups = iter(montage._batches(spans))
    workers = []
    elapsed = 0.
    def prepare():
        nonlocal elapsed
        group = next(groups,None)
        if group is None:
            return False
        packets = queue.Queue(maxsize=96)
        args = path,group,muted,vertical,webcam,stop,packets,chat,elapsed
        worker = threading.Thread(target=_decode,args=args,daemon=True)
        elapsed += sum(b-a for a,b in group)
        worker.start()
        workers.append((worker,packets,elapsed))
        return True
    if not prepare():
        events.put(("end",None))
        return
    audio = None
    try:
        try:
            import sounddevice as sd
            audio = sd.RawOutputStream(samplerate=48000,channels=2,dtype="int16",latency="low")
            audio.start()
        except Exception:
            events.put(("silent",None))
            if audio:
                audio.close()
            audio = None
        clock = None
        more = True
        while not stop.is_set():
            worker,packets,end = workers[0]
            try:
                packet = packets.get(timeout=.05)
            except queue.Empty:
                if not worker.is_alive() and packets.empty() and not stop.is_set():
                    raise ValueError("Декодер остановился до конца эпизода")
                continue
            if packet is None:
                workers.pop(0)
                if workers or (more and prepare()):
                    continue
                events.put(("end",None))
                return
            if isinstance(packet,Exception):
                raise packet
            seconds,frame = packet
            if more and len(workers)==1 and end-seconds<=2:
                more = prepare()
            if paused is not None and paused.is_set():
                while paused.is_set():
                    if stop.wait(.015):
                        return
                clock = None
            if clock is None:
                clock = time.monotonic()-seconds
            if isinstance(frame,av.AudioFrame):
                if audio:
                    audio.write(bytes(frame.planes[0])[:frame.samples*4])
                continue
            delay = clock+seconds-time.monotonic()
            if delay < -.25:
                clock -= delay
            if stop.wait(max(0,delay)):
                return
            if events.qsize()<3:
                events.put(("frame",(seconds,frame.to_image())))
    except Exception as exc:
        events.put(("error",str(exc)))
    finally:
        if audio:
            if stop.is_set():
                audio.abort()
            audio.close()
        if workers:
            stop.set()
            for worker,_,_ in workers:
                worker.join(timeout=2)


def check_preview(path):
    """Проверка потокового декодирования в том числе в оконной сборке без консоли."""
    from pathlib import Path
    path = Path(path)
    duration = montage.duration(path)
    start = duration*.4
    end = min(duration,start+23)
    sidecar = path.with_suffix(".chat.json")
    rows = twitch_chat.load(sidecar)[0] if sidecar.exists() else []
    chat = (rows,[[True,.02,.4,.36,34,6],[True,.05,.71,.90,46,5]])
    lines = []
    for mode in ("Original","YouTube","Shorts"):
        stop,events = threading.Event(),queue.Queue()
        mid = (start+end)/2
        spans = [(start,end)] if mode=="Original" else [(start,mid-.1),(mid+.1,end)]
        thread = threading.Thread(target=stream,args=(path,spans,[(start,end)],mode=="Shorts",
                                  None,stop,events,None if mode=="Original" else chat),daemon=True)
        thread.start()
        try:
            frames = 0
            while frames<8:
                kind,data = events.get(timeout=30)
                if kind=="frame":
                    frames += 1
                    shape = data[1].size
                elif kind=="error" or kind=="end":
                    raise ValueError(f"{mode}: {data or 'Недостаточно кадров'}")
            lines.append(f"[OK] {mode}: {frames} frames, {shape}")
        finally:
            stop.set()
            thread.join(5)
    return lines


class Player(tk.Frame):
    def __init__(self,parent,path,original,spans,muted,vertical,webcam,chat=None):
        super().__init__(parent.nav.host,bg="#101010",padx=12,pady=12)
        self.path,self.original,self.edited = path,[original],spans
        self.muted,self.vertical,self.webcam = muted,vertical,webcam
        self.chat = chat
        self.stop = threading.Event()
        self.paused = threading.Event()
        self.raw = False
        self.playing = False
        self.dragging = False
        self.position = 0.
        self.events = queue.Queue()
        controls = tk.Frame(self,bg="#101010")
        controls.pack(side="bottom",fill="x",pady=(8,0))
        self.play = ttk.Button(controls,command=self.toggle,style="Accent.TButton")
        self.play.pack(side="left")
        for delta in (-5,5):
            ttk.Button(controls,text=f"{delta:+} с",width=6,
                       command=lambda d=delta:self.seek(self.position+d)).pack(side="left",padx=3)
        self.mode = ttk.Button(controls,command=self.switch)
        self.mode.pack(side="right")
        self.timer = tk.Label(controls,bg="#101010",fg="white")
        self.timer.pack(side="left",padx=6)
        self.slider = ttk.Scale(self,from_=0)
        self.slider.pack(side="bottom",fill="x",pady=(6,0))
        self.slider.bind("<ButtonPress-1>",self.drag)
        self.slider.bind("<B1-Motion>",self.drag)
        self.slider.bind("<ButtonRelease-1>",self.release)
        self.info = tk.Label(self,bg="#101010",fg=parent.accent,anchor="w")
        self.info.pack(fill="x",pady=(0,5))
        self.canvas = tk.Canvas(self,bg="black",highlightthickness=0)
        self.canvas.pack(fill="both",expand=True)
        self.picture = self.canvas.create_image(0,0)
        self.bind("<space>",lambda _:self.toggle())
        parent.nav.open_panel(self,"Монтаж   /   Просмотр момента",self.close,center=False)
        self.restart()
        self.tick()

    def restart(self):
        self.spans = self.original if self.raw else self.edited
        self.total = sum(b-a for a,b in self.spans)
        self.slider.configure(to=self.total)
        self.mode.configure(text="К монтажу" if self.raw else "Оригинал")
        self.seek(0)

    def switch(self):
        self.raw = not self.raw
        self.restart()

    def pause(self):
        self.stop.set()
        self.paused.clear()
        self.events = queue.Queue()
        self.playing = False
        self.play.configure(text="▶ Играть")

    def seek(self,position):
        self.pause()
        self.position = self.base = max(0,min(self.total,position))
        if self.position >= self.total:
            return
        self.info.configure(text="Оригинал" if self.raw else
                            f"Монтаж   ·   {'Shorts' if self.vertical else 'YouTube'}   ·   Заглушено слов: {len(self.muted)}")
        self.play.configure(text="Ⅱ Пауза")
        self.playing = True
        self.stop = threading.Event()
        self.paused = threading.Event()
        threading.Thread(target=stream,args=(self.path,remaining(self.spans,self.position),
                         [] if self.raw else self.muted,self.vertical and not self.raw,
                         self.webcam,self.stop,self.events,None if self.raw else self.chat,self.paused),daemon=True).start()

    def toggle(self):
        if self.playing:
            self.paused.set()
            self.playing = False
            self.play.configure(text="▶ Играть")
        elif self.paused.is_set():
            self.paused.clear()
            self.playing = True
            self.play.configure(text="Ⅱ Пауза")
        else:
            self.seek(0 if self.position>=self.total else self.position)
        return "break"

    def drag(self,event):
        if not self.dragging:
            self.pause()
            self.dragging = True
        self.position = self.total*max(0,min(1,event.x/max(1,self.slider.winfo_width())))
        self.slider.set(self.position)
        return "break"

    def release(self,event):
        self.drag(event)
        self.dragging = False
        self.seek(self.position)
        return "break"

    def tick(self):
        latest = None
        while not self.events.empty():
            kind,data = self.events.get_nowait()
            if kind=="frame":
                seconds,latest = data
                self.position = min(self.total,self.base+seconds)
            elif kind=="silent":
                self.info.configure(text=self.info["text"]+"   ·   Нет аудиоустройства")
            elif kind=="error":
                self.pause()
                self.info.configure(text="Ошибка просмотра: "+data)
            else:
                self.pause()
                self.position = self.total
        if latest is not None:
            w,h = self.canvas.winfo_width(),self.canvas.winfo_height()
            latest.thumbnail((max(1,w),max(1,h)))
            self.photo = ImageTk.PhotoImage(latest,master=self.canvas)
            self.canvas.coords(self.picture,w//2,h//2)
            self.canvas.itemconfigure(self.picture,image=self.photo)
        if self.position != getattr(self,"shown",None):
            self.shown = self.position
            self.slider.set(self.position)
        text = f"{core.format_timecode(self.position)} / {core.format_timecode(self.total)}"
        if text != getattr(self,"shown_time",None):
            self.shown_time = text
            self.timer.configure(text=text)
        self.job = self.after(7 if self.playing else 50,self.tick)

    def close(self):
        self.pause()
        self.after_cancel(self.job)
        self.destroy()
