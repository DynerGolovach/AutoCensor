"""Загрузка Twitch VOD и экспорт монтажного листа через FFmpeg."""
from __future__ import annotations

import http.client
import re
import ssl
import subprocess
import tempfile
from pathlib import Path
from urllib.parse import urljoin, urlsplit

from urllib3.util.ssl_match_hostname import match_hostname

import censor_core as core
import twitch_chat
from highlights import check, duration, montage_ranges


def vod_info(link):
    import yt_dlp
    from yt_dlp.extractor.twitch import TwitchVodIE

    match = re.fullmatch(r"(?:(?:https?://)?(?:(?:www|m)\.)?twitch\.tv/videos/)?(\d+)/?(?:\?.*)?", link.strip())
    if not match:
        raise ValueError("Нужна ссылка вида https://www.twitch.tv/videos/123456 или ID записи.")
    url = "https://www.twitch.tv/videos/" + match.group(1)
    options = dict(quiet=True, no_warnings=True, cachedir=False, socket_timeout=15,
                   retries=1, extractor_retries=1, noplaylist=True)
    with yt_dlp.YoutubeDL(options, auto_init=False) as ydl:
        ydl.add_info_extractor(TwitchVodIE())
        info = ydl.extract_info(url, download=False)
    qualities = {}
    for f in reversed(info.get("formats", [])):
        if f.get("height") and f.get("vcodec") != "none" and f["url"].startswith("https://"):
            fps = round(f.get("fps") or 0)
            label = f"{f['height']}p" + (str(fps) if fps else "")
            qualities.setdefault(label, f["url"])
    if not qualities or not info.get("duration"):
        raise ValueError("У записи нет доступных видеопотоков или неизвестна длина.")
    return dict(id=match.group(1), title=info.get("title",""), duration=float(info["duration"]),
                streamer=info.get("uploader",""), qualities=qualities)


def encoder(cancel, log):
    default = core.ensure_ffmpeg(cancel_event=cancel, log_cb=log)
    for exe in (core.find_tool("ffmpeg-nvenc"), default):
        if not exe:
            continue
        try:
            core.run_ffmpeg(exe, ["-f","lavfi","-i","color=size=640x360","-frames:v","2",
                                  "-c:v","h264_nvenc","-f","null","-"], cancel)
            log("Кодирование: NVIDIA NVENC")
            return exe, ["-c:v","h264_nvenc","-preset","p4","-rc","vbr","-cq","20","-b:v","0"]
        except core.ProcessingError:
            continue
    log("NVENC недоступен. Кодирование на процессоре.")
    return default, ["-c:v","libx264","-preset","veryfast","-crf","20","-threads","4"]


def available(folder, stem):
    path = folder / (stem+".mp4")
    i = 1
    while path.exists():
        i += 1
        path = folder / f"{stem} ({i}).mp4"
    return path


class _VideoConnection(http.client.HTTPConnection):
    """TLS с полным DNS-именем; сертификат проверяем по имени без конечной точки."""
    def connect(self):
        super().connect()
        context = ssl.create_default_context()
        context.check_hostname = False
        try:
            self.sock = context.wrap_socket(self.sock, server_hostname=self.host+".")
            match_hostname(self.sock.getpeercert(), self.host)
        except Exception:
            self.close()
            raise


def _segments(playlist, start, end):
    header = None
    clock = 0.
    length = None
    for line in playlist.splitlines():
        if line.startswith("#EXT-X-MAP:"):
            header = re.search(r'URI="([^"]+)"',line)[1]
        elif line.startswith("#EXTINF:"):
            length = float(line.split(":")[1].split(",")[0])
        elif line and not line.startswith("#") and length is not None:
            if clock >= end:
                break
            if clock+length > start:
                if header:
                    yield clock, clock, header
                    header = None
                yield clock, clock+length, line
            clock += length
            length = None


def _download_parts(url, exe, codec, start, end, partial, cancel, progress):
    host = urlsplit(url).hostname
    conn = _VideoConnection(host,443,timeout=15)

    def fetch(name):
        address = urlsplit(urljoin(url,name))
        if address.hostname != host or address.scheme != "https":
            raise core.ProcessingError("Twitch сменил сервер. Обнови информацию о записи.")
        path = address.path + ("?"+address.query if address.query else "")
        for attempt in range(3):
            check(cancel)
            try:
                conn.request("GET",path,headers={"Host":host})
                with conn.getresponse() as response:
                    if response.status != 200:
                        raise OSError(f"HTTP {response.status}")
                    data = bytearray()
                    while chunk := response.read(256*1024):
                        check(cancel)
                        data.extend(chunk)
                    if not data or response.length:
                        raise OSError("Неполный фрагмент")
                    return data
            except (OSError,http.client.HTTPException) as exc:
                conn.close()
                if attempt == 2:
                    raise core.ProcessingError(f"Ошибка связи с видеосервером Twitch: {exc}") from None
                cancel.wait(.5+attempt)

    try:
        progress(0,"Получаю фрагменты Twitch")
        parts = list(_segments(fetch(url).decode(),start,end))
        if not parts:
            raise core.ProcessingError("В выбранном интервале нет видео Twitch.")
        args = [exe,"-nostdin","-hide_banner","-loglevel","error","-y","-i","pipe:0",
                "-ss",str(start-parts[0][0]),"-t",str(end-start),"-map","0:v:0","-map","0:a:0",
                *codec,str(partial)]
        with tempfile.TemporaryFile() as errors, subprocess.Popen(
                args,stdin=subprocess.PIPE,stdout=subprocess.DEVNULL,stderr=errors,
                **core._popen_kwargs()) as proc:
            try:
                for a,b,name in parts:
                    data = fetch(name)
                    try:
                        proc.stdin.write(data)
                    except BrokenPipeError:
                        break
                    progress(min(.99,max(0,(b-start)/(end-start))),"Загрузка Twitch")
                try:
                    proc.stdin.close()
                except BrokenPipeError:
                    pass
                while proc.poll() is None:
                    check(cancel)
                    cancel.wait(.2)
            finally:
                if proc.poll() is None:
                    proc.kill()
            if proc.returncode:
                errors.seek(0)
                raise core.ProcessingError("Ошибка сборки видео Twitch: "+errors.read(600).decode(errors="replace"))
    finally:
        conn.close()


def download(info, quality, start, end, folder, cancel, progress, log):
    if not 0 <= start < end <= info["duration"]+.01:
        raise ValueError("Проверь начало и конец фрагмента.")
    full = start == 0 and end == info["duration"]
    exe, codec = (core.ensure_ffmpeg(cancel_event=cancel), ["-c", "copy"]) if full else encoder(cancel,log)
    name = f"Twitch_{info['id']}_{quality}_{int(start)}-{int(end)}"
    output = available(folder,name)
    with tempfile.TemporaryDirectory(dir=folder) as temp:
        partial = Path(temp)/"stream.mp4"
        url = info["qualities"][quality]
        if not full:
            codec += ["-c:a","aac","-b:a","192k"]
        if urlsplit(url).hostname.endswith(".cloudfront.net"):
            log("Загрузка Twitch по фрагментам")
            _download_parts(url,exe,codec,start,end,partial,cancel,progress)
        else:
            _direct_download(url,exe,codec,start,end,partial,cancel,progress)
        check(cancel)
        if abs(duration(partial)-(end-start)) > 4:
            raise core.ProcessingError("Длина загрузки не совпала с выбранным интервалом.")
        partial.rename(output)
        progress(1,"Запись Twitch скачана")
    return output


def _direct_download(url,exe,codec,start,end,partial,cancel,progress):
    with tempfile.TemporaryFile() as errors:
        args = [exe, "-hide_banner","-nostdin","-loglevel","error","-progress","pipe:1",
                "-rw_timeout","20000000"]
        if start:
            args.extend(["-ss",str(start)])
        args.extend(["-i",url,"-t",str(end-start),"-map","0:v:0","-map","0:a:0"])
        # Не записываем в журнал подписанные адреса HLS.
        with subprocess.Popen([*args,*codec,str(partial)], stdout=subprocess.PIPE,
                              stderr=errors, text=True, **core._popen_kwargs()) as proc:
            try:
                while True:
                    check(cancel)
                    try:
                        stdout, _ = proc.communicate(timeout=.6)
                        break
                    except subprocess.TimeoutExpired as exc:
                        stamps = re.findall(rb"out_time_us=(\d+)", exc.output or b"")
                        if stamps:
                            progress(min(.99, int(stamps[-1])/1e6/(end-start)), "Загрузка Twitch")
            finally:
                if proc.poll() is None:
                    proc.kill()
            if proc.returncode:
                errors.seek(0)
                detail = re.sub(r"https?://\S+", "Twitch", errors.read(600).decode(errors="replace"))
                raise core.ProcessingError("FFmpeg не смог загрузить поток Twitch: "+detail)


def _batches(ranges):
    """Ограничиваем длину графа и не декодируем большие пропуски между сценами."""
    group = []
    for a,b in ranges:
        if group and (len(group)>=8 or a-group[-1][1]>6 or b-group[0][0]>90):
            yield group
            group = []
        group.append((a,b))
    if group:
        yield group


def _graph(group, muted, vertical, preview, webcam=None):
    offset = group[0][0]
    filters, inputs = [], []
    for i, (start,end) in enumerate(group):
        trim = f"start={start-offset:.4f}:end={end-offset:.4f}"
        filters.append(f"[0:v:0]trim={trim},setpts=PTS-STARTPTS[v{i}]")
        chain = f"[0:a:0]atrim={trim},asetpts=PTS-STARTPTS,aresample=48000"
        clips = [(max(0,a-start),min(b,end)-start) for a,b in muted if a<end and b>start]
        if clips:
            expression = "+".join(f"between(t,{max(0,a-.005):.4f},{b:.4f})" for a,b in clips)
            chain += f",asetnsamples=n=240:p=0,volume=0:enable='{expression}'"
        chain += f",afade=t=in:d=0.005,afade=t=out:st={max(0,end-start-.005):.4f}:d=0.005"
        filters.append(chain+f"[a{i}]")
        inputs.append(f"[v{i}][a{i}]")
    video = "source_fps" if preview else "picture"
    filters.append("".join(inputs)+f"concat=n={len(group)}:v=1:a=1[{video}][sound]")
    if preview:
        # Снижаем частоту до размытия, наложения чата и масштабирования.
        filters.append("[source_fps]fps=30[picture]")
    if vertical:
        w,h = (360,640) if preview else (1080,1920)
        if webcam:
            x,y,cw,ch = webcam
            filters.append("[picture]split=3[bg][fg][cam]")
            filters.append(f"[cam]crop=iw*{cw}:ih*{ch}:iw*{x}:ih*{y},"
                           f"scale={w}:{h//3}:force_original_aspect_ratio=decrease:"
                           "force_divisible_by=2,setsar=1[face]")
        else:
            filters.append("[picture]split[bg][fg]")
        filters.extend([
            f"[bg]scale=180:320:force_original_aspect_ratio=increase,crop=180:320,"
            f"boxblur=10:2,eq=brightness=-0.16,scale={w}:{h},setsar=1[back]",
            f"[fg]scale={w}:{h}:force_original_aspect_ratio=decrease:force_divisible_by=2,setsar=1[front]",
        ])
        if webcam:
            filters.extend(["[back][front]overlay=(W-w)/2:(H-h)*0.62:shortest=1[game]",
                            "[game][face]overlay=(W-w)/2:H*0.04:shortest=1,format=yuv420p[out]"])
        else:
            filters.append("[back][front]overlay=(W-w)/2:(H-h)/2:shortest=1,format=yuv420p[out]")
    else:
        scale = "scale=640:-2" if preview else "scale=trunc(iw/2)*2:trunc(ih/2)*2"
        filters.append(f"[picture]{scale},format=yuv420p[out]")
    return ";".join(filters)


def muted_words(words):
    roots = core.load_bad_words(strict=True)
    return [(a,b) for a,b,text in words if core.match_root(core.normalize_text(text),roots)]


def export(source, folder, analysis, protected, horizontal, shorts, pause, censor,
           cancel, progress, log, preview=False, webcam=None, chat=None):
    check(cancel)
    jobs = []
    if horizontal:
        spans = montage_ranges(horizontal,analysis.words,protected,pause)
        if spans:
            jobs.append(("YouTube",False,spans))
    for i,clip in enumerate((c for c in shorts if c.selected),1):
        spans = montage_ranges([clip],analysis.words,protected,pause)
        jobs.append((f"Shorts_{i:02}",True,spans))
    if not jobs:
        raise ValueError("Отметь хотя бы один момент.")
    muted = muted_words(analysis.words) if censor else []
    exe, codec = encoder(cancel, log)
    total = sum(b-a for _,_,spans in jobs for a,b in spans)
    done = 0
    outputs = []
    for name,vertical,spans in jobs:
        with tempfile.TemporaryDirectory(dir=folder) as temp:
            parts = []
            for index,group in enumerate(_batches(spans)):
                check(cancel)
                progress(done/total,f"Сборка {name} · фрагмент {index+1}")
                part = Path(temp)/f"part{index}.mkv"
                graph = twitch_chat.overlay(_graph(group,muted,vertical,preview,webcam),chat,group,vertical,temp)
                args = ["-y","-ss",str(group[0][0]),"-threads","3","-i",str(source),
                        "-filter_complex_threads","3","-filter_complex",graph,
                        "-map","[out]","-map","[sound]","-c:a","pcm_s16le","-ac","2",
                        "-fps_mode","vfr",*codec,str(part)]
                core.run_ffmpeg(exe,args,cancel)
                done += sum(b-a for a,b in group)
                parts.append(f"file '{part.name}'\n")
            playlist = Path(temp)/"parts.txt"
            playlist.write_text("".join(parts), encoding="utf-8")
            staged = Path(temp)/"ready.mp4"
            core.run_ffmpeg(exe,["-f","concat","-safe","1","-i",str(playlist),"-c:v","copy",
                             "-c:a","aac","-b:a","192k","-movflags","+faststart",str(staged)],cancel)
            check(cancel)
            target = available(folder, f"{source.stem[:90]}_{name}")
            staged.rename(target)
            log(f"Готово: {target.name}")
            outputs.append(target)
    return outputs
