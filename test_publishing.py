import io
import base64
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from highlights import Clip
import twitch_chat
import video_titles
import thumbnails
from PIL import Image


class PublishingTests(unittest.TestCase):
    @patch("thumbnails.urllib.request.urlopen")
    def test_thumbnail_keeps_key_out_of_prompt_and_saves_png(self,send):
        image = io.BytesIO()
        Image.new("RGB",(96,54),"gold").save(image,"PNG")
        part = {"inlineData":{"mimeType":"image/png","data":base64.b64encode(image.getvalue()).decode()}}
        send.return_value = io.BytesIO(json.dumps({"candidates":[{"content":{"parts":[part]}}]}).encode())
        with tempfile.TemporaryDirectory() as folder:
            path = thumbnails.generate("Финал матча","test-secret",Path(folder))
            with Image.open(path) as result:
                self.assertEqual((result.size,result.format),((1280,720),"PNG"))
        request = send.call_args.args[0]
        self.assertNotIn("test-secret",request.full_url+request.data.decode())
        self.assertIn("Финал матча",json.loads(request.data)["contents"][0]["parts"][0]["text"])

    def test_wrap_and_pages_keep_text(self):
        body = "Фраза с пробелами и оченьдлиннымсловомбезпробелов " * 3
        rows = [[0,"Зритель",body]]
        size,width,count = 34,300,3
        bold,normal = twitch_chat.fonts(size)
        pad = twitch_chat.geometry(size,count)[0]
        lines = twitch_chat.wrap("Зритель",body,width,size)
        self.assertGreater(len(lines),count)
        for nick,text in lines:
            self.assertLessEqual(bold.getlength(nick)+normal.getlength(text),width-2*pad)
        pages = (len(lines)+count-1)//count
        seen = []
        for i in range(pages):
            part = twitch_chat.visible_lines(rows,width,size,count,i*min(3,12/pages)+.01)
            seen.extend(nick+text for color,nick,text in part)
        self.assertEqual("".join(seen).replace(" ",""),"Зритель:"+body.replace(" ",""))

    @patch("twitch_chat.urllib.request.urlopen")
    def test_chat_boundary_and_offset(self,send):
        def page(entries,more):
            edges = [{"node":{"id":i,"contentOffsetSeconds":t,"commenter":{"displayName":"User"},
                             "message":{"fragments":[{"text":i}]}}} for i,t in entries]
            return io.BytesIO(json.dumps({"data":{"video":{"comments":{
                "edges":edges,"pageInfo":{"hasNextPage":more}}}}}).encode())
        send.side_effect = [page([("before",99),("first",100),("edge",106)],True),
                            page([("edge",106),("other",106),("end",110)],False)]
        rows = twitch_chat.fetch("123",100,110,threading.Event(),lambda *_:None)
        self.assertEqual(rows,[[0,"User","first"],[6,"User","edge"],[6,"User","other"]])

    def test_overlay_tracks_cuts_and_escapes_style_codes(self):
        rows = [[1,"nick","Привет"],[5,"skip","Убрано"],[31,"name",r"{\pos(0,0)}Пример"]]
        chat = rows,[[True,.1,.2,.4,32,4],[False,0,0,.8,45,5]]
        with tempfile.TemporaryDirectory() as folder:
            graph = twitch_chat.overlay("test[out]",chat,[(0,3),(30,33)],False,folder)
            ass = (Path(folder)/"chat.ass").read_text(encoding="utf-8-sig")
            self.assertIn("ass=filename=",graph)
            self.assertIn("0:00:04.00,0:00:06.00",ass)
            self.assertNotIn("Убрано",ass)
            self.assertNotIn(r"\pos(0,0)",ass)
            self.assertEqual(twitch_chat.overlay("test[out]",chat,[(0,3)],True,folder),"test[out]")

    def test_titles_use_selected_clip(self):
        words = [(1,2,"Где мой байбек?!"),(16,18,"Идём на Рошана!")]
        lines = video_titles.context(words,[Clip(0,5,50,""),Clip(15,20,90,"",False)])
        for short in (False,True):
            titles = video_titles.local(lines,"lenagol0vach","Спектра","",short)
            self.assertEqual(len(set(titles)),10)
            self.assertTrue(all(len(s)<=100 and "РОШАН" not in s for s in titles))
            self.assertTrue(any("БАЙБЕК" in s and "Головач" in s for s in titles))
