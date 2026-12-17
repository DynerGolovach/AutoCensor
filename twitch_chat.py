"""Чат с отсчётом от начала скачанного видео. Время ASS — от начала партии склеек."""
import bisect
import json
import re
import urllib.request
import os
import zlib
from functools import lru_cache
from pathlib import Path

from PIL import ImageFont

from highlights import check, _save_json


def fetch(video_id, start, end, cancel, report):
    variables = {"videoID":str(video_id),"contentOffsetSeconds":int(start)}
    messages = []
    seen = set()
    while True:
        check(cancel)
        body = {"operationName":"VideoCommentsByOffsetOrCursor","variables":variables,
                "extensions":{"persistedQuery":{"version":1,"sha256Hash":
                "b70a3591ff0f4e0313d126c6a1502d79a1c02baebb288227c582044aa76adf6a"}}}
        request = urllib.request.Request("https://gql.twitch.tv/gql",data=json.dumps(body).encode(),
            headers={"Client-ID":"kimne78kx3ncx6brgo4mv6wki5h1ko","Content-Type":"application/json"})
        for attempt in range(3):
            try:
                with urllib.request.urlopen(request,timeout=15) as stream:
                    data = json.load(stream)
                break
            except OSError:
                if attempt==2:
                    raise
                cancel.wait(2**attempt)
                check(cancel)
        check(cancel)
        page = ((data.get("data") or {}).get("video") or {}).get("comments")
        if not page or data.get("errors"):
            raise ValueError("Twitch не отдал чат. Проверь доступность повтора чата.")
        edges = page["edges"]
        for edge in edges:
            node = edge["node"]
            t = node["contentOffsetSeconds"]
            if t < start or t >= end or node["id"] in seen:
                continue
            seen.add(node["id"])
            user = (node.get("commenter") or {}).get("displayName") or "Twitch"
            text = "".join(f.get("text","") for f in node["message"]["fragments"]).strip()
            if text:
                messages.append([round(t-start,3),user,text])
        if not edges:
            break
        last = edges[-1]["node"]["contentOffsetSeconds"]
        report(min(1,max(0,(last-start)/(end-start))),f"Чат Twitch · {len(messages)} сообщений")
        if last>=end or not page["pageInfo"]["hasNextPage"]:
            break
        # Повторно запрашиваем пограничную секунду: в ней бывает несколько сообщений.
        if int(last)<=variables["contentOffsetSeconds"]:
            raise ValueError("Twitch не отдаёт продолжение чата. Импортируй JSON из TwitchDownloader.")
        variables["contentOffsetSeconds"] = int(last)
        cancel.wait(.15)
    if not messages:
        raise ValueError("В выбранном интервале нет сообщений.")
    return sorted(messages,key=lambda row:row[0])


def save(path,info,start,end,cancel,report):
    rows = fetch(info["id"],start,end,cancel,report)
    _save_json(path,dict(video=info["id"],streamer=info.get("streamer",""),start=start,messages=rows))
    return rows


def load(path):
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if "messages" in data:
        rows = data["messages"]
    else:
        # TwitchDownloader JSON: время от начала VOD.
        offset = float((data.get("video") or {}).get("start",0))
        rows = [[c["content_offset_seconds"]-offset,(c.get("commenter") or {}).get("display_name","Twitch"),
                 c["message"]["body"]] for c in data["comments"]]
    if not rows:
        raise ValueError("Чат пуст")
    return sorted([[float(t),str(u),str(s)] for t,u,s in rows],key=lambda r:r[0]),data.get("streamer","")


def _time(t):
    cs = round(t*100)
    return f"{cs//360000}:{cs//6000%60:02}:{cs//100%60:02}.{cs%100:02}"


def _clean(text):
    return " ".join(re.sub(r"[{}\\]","",text).split())


COLORS = ("73E8FF","FF9AC6","99F5A2","FFCB70","BDA7FF","65F1CA","FF9684","FFE87A")


def nick_color(user):
    return COLORS[zlib.crc32(user.casefold().encode()) % len(COLORS)]


@lru_cache(maxsize=64)
def fonts(size):
    folder = Path(os.environ.get("WINDIR","C:/Windows"))/"Fonts"
    def get(bold):
        for name in (folder/("arialbd.ttf" if bold else "arial.ttf"),
                     "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"):
            try:
                return ImageFont.truetype(str(name),round(size*.93))
            except OSError:
                continue
        return ImageFont.load_default(size=size)
    return get(True),get(False)


def geometry(size,count):
    pad = round(size*.37)
    step = round(size*1.43)
    return pad,step,2*pad+step*count


@lru_cache(maxsize=2048)
def wrap(user,text,width,size):
    """Строка хранит цветной фрагмент ника и белую часть сообщения."""
    bold,regular = fonts(size)
    limit = width-2*geometry(size,1)[0]-4
    result = []
    nick = _clean(user)+":"
    line = ""
    def split_at(word,font):
        lo,hi = 1,len(word)
        while lo<hi:
            mid = (lo+hi+1)//2
            if font.getlength(word[:mid])<=limit:
                lo = mid
            else:
                hi = mid-1
        return lo
    while len(nick)>1 and bold.getlength(nick)>limit:
        n = split_at(nick,bold)
        result.append((nick[:n],""))
        nick = nick[n:]
    for word in _clean(text).split():
        candidate = line+(" " if line or nick else "")+word
        if bold.getlength(nick)+regular.getlength(candidate)<=limit:
            line = candidate
            continue
        if nick or line:
            result.append((nick,line))
            nick = line = ""
        while len(word)>1 and regular.getlength(word)>limit:
            n = split_at(word,regular)
            result.append(("",word[:n]))
            word = word[n:]
        line = word
    if nick or line:
        result.append((nick,line))
    return tuple(result)


def visible_lines(rows,width,size,count,at=None):
    result = []
    for t,user,text in reversed(rows):
        message = [(nick_color(user),nick,body) for nick,body in wrap(user,text,width,size)]
        if len(result)+len(message)>count:
            if not result:
                # Для очень длинного сообщения показываем продолжение по страницам.
                pages = (len(message)+count-1)//count
                page = 0 if at is None else min(pages-1,int((at-t)/min(3,12/pages)))
                result = message[page*count:(page+1)*count]
            break
        result = message+result
    return result


def overlay(graph,chat,group,vertical,folder):
    if not chat:
        return graph
    rows,layouts = chat
    enabled,x,y,width,size,count = layouts[int(vertical)]
    if not enabled or not rows:
        return graph
    w,h = (1080,1920) if vertical else (1920,1080)
    x,y,width = round(x*w),round(y*h),round(width*w)
    pad,step,height = geometry(size,count)
    y = min(y,h-height)
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {w}
PlayResY: {h}
WrapStyle: 2
ScaledBorderAndShadow: yes
[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Chat,Arial,{size},&H00FFFFFF,&H00FFFFFF,&H40000000,&H90000000,0,0,0,0,100,100,0,0,1,1.4,1,7,0,0,0,1
[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    events = []
    elapsed = 0.
    for a,b in group:
        lo = bisect.bisect_left(rows,[a-12])
        hi = bisect.bisect_left(rows,[b])
        nearby = rows[lo:hi]
        points = {a,b}
        for t,user,text in nearby:
            pages = max(1,(len(wrap(user,text,width,size))+count-1)//count)
            for s in (t,t+12,*(t+i*min(3,12/pages) for i in range(1,pages))):
                if a<s<b:
                    points.add(s)
        points = sorted(points)
        for left,right in zip(points,points[1:]):
            index = bisect.bisect_right(nearby,[left,chr(0x10ffff)])
            visible = [r for r in nearby[max(0,index-count):index] if r[0]+12>left]
            lines = visible_lines(visible,width,size,count,left+1e-6)
            if not lines:
                continue
            timing = f"{_time(elapsed+left-a)},{_time(elapsed+right-a)},Chat,,0,0,0,,"
            top = y+(count-len(lines))*step
            box_h = len(lines)*step+2*pad
            box = rf"{{\an7\pos({x},{top})\bord0\shad0\c&H110D0B&\alpha&H66&\p1}}m 0 0 l {width} 0 {width} {box_h} 0 {box_h}"
            events.append("Dialogue: 0,"+timing+box)
            for i,(rgb,nick,text) in enumerate(lines):
                bgr = rgb[4:]+rgb[2:4]+rgb[:2]
                baseline = top+pad+i*step+(step-size)//2
                style = rf"{{\an7\pos({x+pad},{baseline})\b1\c&H{bgr}&}}"
                line = style+nick+r"{\b0\c&HFFFFFF&}"+text
                events.append("Dialogue: 1,"+timing+line)
        elapsed += b-a
    if not events:
        return graph
    file = Path(folder)/"chat.ass"
    file.write_text(header+"\n".join(events)+"\n",encoding="utf-8-sig")
    path = file.resolve().as_posix().replace(":","\\:").replace("'","'\\\\\\''")
    return graph.removesuffix("[out]")+f",ass=filename='{path}'[out]"
