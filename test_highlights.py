import io
import json
import threading
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

import numpy as np

from highlights import Analysis, Clip, features, montage_ranges, parse_time, select_clips, verify_gemini


class GeminiTests(unittest.TestCase):
    @patch("highlights.urllib.request.urlopen")
    def test_ai_can_select_a_new_silent_moment_and_cache_it(self,send):
        response = [{"second":65,"score":99,"reason":"Удачный сейв"}]
        send.return_value = io.BytesIO(json.dumps({"candidates":[{"content":{"parts":[
            {"text":json.dumps(response)}]}}]}).encode())
        data = Analysis(120,[],[10]*120,[0]*240,[50]*240,[[0]*57 for _ in range(240)])
        data.hud[130][0] = 1
        with tempfile.TemporaryDirectory() as d:
            def choose(key):
                clips,shorts,_ = select_clips(data,10,20,Path(d),key,threading.Event(),lambda _:None)
                return any(c.selected and c.start<=65<c.end for c in clips),shorts[0]
            self.assertFalse(choose("")[0])
            picked,short = choose("test")
            self.assertTrue(picked and short.start<=65<short.end)
            self.assertTrue(choose("test")[0])
            send.assert_called_once()
            prompt = json.loads(send.call_args.args[0].data)["contents"][0]["parts"][0]["text"]
            self.assertIn('"65": ["", 100,',prompt)

    @patch("highlights.urllib.request.urlopen")
    def test_check_key_is_only_in_header(self, send):
        send.return_value = io.BytesIO(json.dumps({"candidates":[{"content":{}}]}).encode())
        key = "AQ.test-key_not-for-logs"
        result = verify_gemini(key)
        request = send.call_args.args[0]
        self.assertIn("работает", result)
        self.assertNotIn(key, request.full_url + request.data.decode() + result)
        self.assertIn(key, request.headers.values())

    @patch("highlights.urllib.request.urlopen")
    def test_quota_and_network_are_not_invalid_keys(self, send):
        send.side_effect = [
            HTTPError("",400,"",{},io.BytesIO(b"API_KEY_INVALID")),
            HTTPError("",429,"",{},io.BytesIO()),
            TimeoutError(),
        ]
        self.assertIn("Неверный",verify_gemini("test"))
        self.assertIn("лимит",verify_gemini("test"))
        self.assertIn("Нет ответа",verify_gemini("test"))


class EditingTests(unittest.TestCase):
    def test_quiet_kill_survives_pause_and_keeps_reaction(self):
        data = Analysis(120,[(66,67,"жду"),(90,91,"да")],[10]*120,
                        [0]*240,[50]*240,[[0]*57 for _ in range(240)])
        data.hud[152][0] = 1
        for row in data.hud[160:]:
            row[29] = row[42] = 255
        clips,_,protected = select_clips(data,15,20,Path("."),"",threading.Event(),print)
        cuts = montage_ranges(clips,data.words,protected,.85)
        self.assertTrue(any(a<=76 and b>=85 for a,b in cuts))

    def test_switching_portrait_and_hp_does_not_make_a_fight(self):
        data = Analysis(60,[],[10]*60,[0]*120,[48]*120,[[0]*57 for _ in range(120)])
        data.motion[58:64] = [70]*6
        data.health[60:64] = [8]*4
        for row in data.hud[60:64]:
            row[2:29] = [150]*27
        _,protected,damage,*_ = features(data)
        self.assertFalse(damage.any())
        self.assertFalse(protected.any())

    def test_visual_donation_during_farm(self):
        data = Analysis(90,[],[10]*90,[1]*180,[50]*180,[[0]*57 for _ in range(180)])
        for row in data.hud[80:90]:
            row[1] = 1
        clips,_,protected = select_clips(data,15,20,Path("."),"",threading.Event(),print)
        self.assertTrue(any(c.selected and c.start<=40 and c.end>=48 for c in clips))
        self.assertTrue(protected[40:49].all())

    def test_long_pause_cut_on_both_sides_of_fight(self):
        protected = np.zeros(40,bool)
        protected[14:22] = True
        cuts = montage_ranges([Clip(0,40,0,"")],[(0,2,"до"),(37,39,"после")],protected,.85)
        self.assertTrue(any(a<=14 and b>=22 for a,b in cuts))
        self.assertLess(sum(b-a for a,b in cuts),20)

    def test_monologue_keeps_breath_and_protects_silent_fight(self):
        words = [(0,2,"Начало"), (7,9,"Вторая"), (14,16,"Финал")]
        protected = np.zeros(16, bool)
        protected[12] = True
        cuts = montage_ranges([Clip(0,16,75,"")],words,protected,1.5)
        self.assertEqual(cuts,[(0,2.17),(6.85,16)])

    def test_player_damage_over_passive_action(self):
        data = Analysis(120, [], [12]*120, [0]*240, [50]*240)
        data.motion[160:166] = [50]*6
        data.health[162:170] = [20]*8
        scores, protected, *_ = features(data)
        self.assertTrue(protected[77:88].all())
        self.assertGreater(scores[81], scores[80])
        clips, shorts, _ = select_clips(data, 20, 30, Path("."), "", threading.Event(), print)
        self.assertTrue(any(c.selected and c.start<=81<c.end for c in clips))
        self.assertTrue(shorts[0].start<=81<shorts[0].end)
        ordered = sorted(shorts,key=lambda c:c.start)
        self.assertTrue(all(a.end<=b.start for a,b in zip(ordered,ordered[1:])))

    def test_overlapping_edits_do_not_repeat_content(self):
        clips = [Clip(15,35,0,""),Clip(1,21,0,""),Clip(40,60,0,"",False)]
        self.assertEqual(montage_ranges(clips,[],np.zeros(60,bool),0),[(1,35)])

    def test_timecode_validation(self):
        self.assertEqual(parse_time("01:21:02,250"),4862.25)
        for invalid in ("-1","1:63","2:00:60","nan"):
            with self.assertRaises(ValueError):
                parse_time(invalid)
