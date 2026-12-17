import tempfile
import errno
import threading
import unittest
import wave
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from censor_core import (
    DEFAULT_BAD_WORDS, WordHit, apply_regions_wav, build_mute_regions,
    load_bad_words, match_root, normalize_text, refine_boundaries,
    CancelledError, relocate_video, reserve_output, speech_words,
)


class SaveTests(unittest.TestCase):
    def test_existing_result_and_cancelled_cross_drive_move(self):
        with tempfile.TemporaryDirectory() as folder:
            src = Path(folder) / "Видео.mp4"
            previous = reserve_output(src)
            previous.write_bytes(b"old")
            result = reserve_output(src)
            result.write_bytes(b"new")
            self.assertEqual(previous.read_bytes(), b"old")
            cancel = threading.Event()
            replace = Path.replace

            def other_drive(path, target):
                if path == result:
                    raise OSError(errno.EXDEV, "other volume")
                return replace(path, target)

            with patch.object(Path, "replace", other_drive):
                with self.assertRaises(CancelledError):
                    relocate_video(result, previous, cancel, lambda _: cancel.set())
                self.assertEqual(previous.read_bytes(), b"old")
                self.assertEqual(result.read_bytes(), b"new")
                cancel.clear()
                relocate_video(result, previous, cancel, lambda _: None)
            self.assertEqual(previous.read_bytes(), b"new")
            self.assertFalse(result.exists())


class CensorTests(unittest.TestCase):
    def test_spoken_variants(self):
        with tempfile.TemporaryDirectory() as folder:
            roots = load_bad_words(Path(folder)/"words.txt",strict=True)
            for word in "Бля-я-ядь! блятть блеть блядский пизда пиздой пиздеть спиздил распиздяй пиздюк пиздатый пиздец пизец пездец писда".split():
                self.assertTrue(match_root(normalize_text(word),roots),word)
            for word in "звезда поезд езда блед бляха рубля поздно обледенел".split():
                self.assertIsNone(match_root(normalize_text(word),roots),word)

    def test_split_syllables_do_not_mute_next_word(self):
        words = [SimpleNamespace(start=a,end=b,word=text) for a,b,text in
                 [(1,1.2,"Пиз"),(1.21,1.4," да!"),(1.4,1.6," да"),
                  (2,2.1,"пиз"),(3,3.2,"да")]]
        self.assertEqual(list(speech_words(words)),[(1,1.4,"Пизда!"),(1.4,1.6,"да"),
                                                   (2,2.1,"пиз"),(3,3.2,"да")])

    def test_strict_filter(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "words.txt"
            strict = load_bad_words(path, strict=True)
            for word in ("плохую сухую страхую страхует тихую учёба хлебать ребёнок "
                         "тебя себя небо рубля бляха употреблять команды мандарин "
                         "херсон жопа сука говно дерьмо").split():
                with self.subTest(word=word):
                    self.assertIsNone(match_root(normalize_text(word), strict))
            for word in "Блять! блядь пиздец распиздяй охуел нахуй хуйню заебало съебался ёбаный".split():
                with self.subTest(word=word):
                    self.assertTrue(match_root(normalize_text(word), strict))
            self.assertTrue(match_root("сука", DEFAULT_BAD_WORDS))

    def test_correct_early_marks_only_between_two_pauses(self):
        samples = np.full((1000, 2), 5000, dtype="<i2")
        hit = WordHit(0.18, 0.62, "слово", "слов")
        with tempfile.TemporaryDirectory() as folder:
            src = Path(folder) / "in.wav"

            def refine():
                with wave.open(str(src), "wb") as stream:
                    stream.setparams((2, 2, 1000, 0, "NONE", ""))
                    stream.writeframes(samples.tobytes())
                return refine_boundaries(src, [hit])[0]

            self.assertEqual(refine(), hit)
            samples[700:760] = 0
            samples[220:235] = 0
            self.assertEqual(refine(), hit)
            samples[220:280] = 0
            corrected = refine()
            self.assertTrue(.22 <= corrected.start <= .28)
            self.assertTrue(.70 <= corrected.end <= .76)
            self.assertEqual(refine_boundaries(src, [corrected]), [corrected])

    def test_full_mute_across_block_boundary(self):
        # Короткое слово пересекает границу восьмисекундных блоков.
        original = np.full((9000, 2), [3152, -2378], dtype="<i2")
        hits = [WordHit(1.0, 1.6, "", ""), WordHit(7.92, 8.08, "", "")]
        regions = build_mute_regions(hits, 9.0, 0, 0)
        with tempfile.TemporaryDirectory() as folder:
            src, dst = (Path(folder) / name for name in ("in.wav", "out.wav"))
            with wave.open(str(src), "wb") as stream:
                stream.setparams((2, 2, 1000, 0, "NONE", ""))
                stream.writeframes(original.tobytes())
            apply_regions_wav(src, dst, regions)
            with wave.open(str(dst), "rb") as stream:
                processed = stream.readframes(stream.getnframes())
        original[1000:1600] = 0
        original[7920:8080] = 0
        np.testing.assert_array_equal(np.frombuffer(processed, "<i2"), original.ravel())


if __name__ == "__main__":
    unittest.main()
