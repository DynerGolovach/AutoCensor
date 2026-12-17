#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Ядро приложения «Авто-цензор видео: тишина внутри слова».

Здесь нет tkinter: модуль можно использовать и тестировать отдельно от GUI.
"""

from __future__ import annotations

import os
import errno
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import urllib.error
import urllib.request
import wave
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable, Optional

try:
    import numpy as np
except ImportError:  # pragma: no cover - проверяется в GUI/CLI
    np = None


# ---------------------------------------------------------------------------
# Пути и константы
# ---------------------------------------------------------------------------

def _app_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


APP_DIR = _app_dir()
BAD_WORDS_PATH = APP_DIR / "bad_words.txt"

VIDEO_EXTENSIONS = {".mp4", ".mkv", ".mov", ".ts"}
SAMPLE_RATE = 48_000
FADE_MS = 12.0
SHORT_WORD_SEC = 0.25

FFMPEG_URLS = (
    "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip",
    "https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/"
    "ffmpeg-master-latest-win64-gpl.zip",
)

CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# Встроенный словарь для первого запуска.
DEFAULT_BAD_WORDS = """
хуй
хуя
хую
хуе
хуи
хуйн
хуев
хуел
хует
хуют
пизд
бля
бляд
блят
еб
еба
ебал
ебан
ебат
ебаш
ебет
еби
ебис
ебло
ебл
ебуч
ебу
ебыв
ебыр
ебун
долбоеб
мозгоеб
хуеб
заеб
наеб
уеб
отъеб
отьеб
разъеб
разьеб
въеб
вьеб
выеб
доеб
объеб
обьеб
перееб
подъеб
подьеб
приеб
проеб
поеб
съеб
сьеб
недоеб
залуп
манда
мандавош
мандавох
манде
манду
манды
мандой
муда
мудо
муде
муди
мудл
сука
суки
суке
суку
сукой
сучий
сучк
сучон
сучар
гандон
гондон
пидор
пидар
пидр
хер
херн
херов
херня
похер
нахер
жоп
говн
гавн
дерьм
срать
срал
сран
среш
срет
срач
срак
засра
насра
обосра
просра
бзд
дроч
шлюх
пердак
""".strip().split()

# Короткие неоднозначные корни ищем только целым словом, чтобы не глушить
# «бляха», «рубля», «херсонес», «херувим», «мандарин» и «мандалу».
_EXACT_ROOTS = {"бля", "хер", "манда", "манде", "манду", "манды", "мандой",
                "сука", "суки", "суке", "суку", "сукой", "хуйня"}
_STRICT_ROOTS = frozenset("""
хуй хуя хую хуе хуи хуйн хуев хуел хует хуют пизд бля бляд блят
еб еба ебал ебан ебат ебаш ебет еби ебис ебло ебл ебуч ебу ебыв ебыр ебун
долбоеб мозгоеб хуеб заеб наеб уеб отъеб отьеб разъеб разьеб въеб вьеб
выеб доеб объеб обьеб перееб подъеб подьеб приеб проеб поеб съеб сьеб недоеб
""".split())
_EXTENDED_ONLY = set(DEFAULT_BAD_WORDS) - _STRICT_ROOTS

# Приставки, после которых «еб» считается матерным корнем.
_EB_PREFIXES = (
    "за", "на", "у", "вы", "до", "про", "пере", "при", "по",
    "отъ", "оть", "разъ", "разь", "въ", "вь", "съ", "сь",
    "подъ", "подь", "объ", "обь", "недо", "изъ", "из", "взъ",
    "вз", "низ", "воз", "рос", "рас", "раз", "от", "под", "об",
    "долбо", "мозго", "невы", "непро", "невъ", "невь", "нев",
)
_OTHER_PREFIXES = ("на", "по", "о", "за", "до", "от", "про", "вы", "в", "при",
                   "рас", "раз", "ис", "из", "не", "ни", "одно", "пере", "под",
                   "об", "оп", "у", "вз", "с", "ох", "зло")

_NON_WORD_RE = re.compile(r"[\W_]+", re.UNICODE)
SPEECH_HINTS = "блядь, блять, пизда, пиздец, пиздеть, ебать, нахуй"
_PIZD_PREFIXES = (*_OTHER_PREFIXES, "без", "бес", "въ", "взъ", "изо", "наи",
                  "недо", "невы", "обо", "отъ", "подъ", "пона", "разъ", "съ")
_PIZD_SOUND = re.compile(r"п+и+з+д+|пезд|писд|песд|пиз(?=ец$)")
_BLYA_SOUND = re.compile(r"б+л+(?:я+[дт]+ь*|е+[дт]+ь+)")


def speech_words(words):
    """Whisper иногда разбивает одно слово на две соседние метки."""
    items = list(words or ())
    i = 0
    while i < len(items):
        word = items[i]
        start,end,text = word.start,word.end,(word.word or "").strip()
        i += 1
        if i < len(items) and text.isalpha() and -.03 <= items[i].start-end <= .08:
            left = normalize_text(text)
            right = normalize_text(items[i].word)
            if ((left in ("пиз","пез","пис") and re.fullmatch(
                    r"д(а|ы|у|е|ой|ец|ить|еть|атый|ато|юк|еж|ецкий|или|ела|ел|ят)",right))
                or (left=="пи" and right in ("зда","здец","здеть","здит"))
                or (left in ("бля","бле") and right in ("ть","дь"))):
                text += items[i].word.strip()
                end = items[i].end
                i += 1
        yield start,end,text


class CancelledError(RuntimeError):
    """Обработка остановлена пользователем."""


class ProcessingError(RuntimeError):
    """Понятная пользователю ошибка обработки."""


@dataclass(frozen=True)
class WordHit:
    start: float
    end: float
    text: str
    root: str


@dataclass(frozen=True)
class MuteRegion:
    start: float
    end: float
    whole_word: bool


@dataclass(frozen=True)
class RuntimeChoice:
    device: str
    compute_type: str
    label: str
    note: str = ""


# ---------------------------------------------------------------------------
# Словарь
# ---------------------------------------------------------------------------

def ensure_bad_words_file(path: Path = BAD_WORDS_PATH) -> Path:
    """Создаёт словарь при первом запуске, не перезаписывая правки пользователя."""
    path = Path(path)
    if not path.exists():
        path.write_text("\n".join(DEFAULT_BAD_WORDS) + "\n", encoding="utf-8")
    return path


def load_bad_words(path: Path = BAD_WORDS_PATH, *, strict: bool = False) -> list[str]:
    """Читает корни, игнорируя пустые строки и комментарии с «#»."""
    path = ensure_bad_words_file(path)
    try:
        text = path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError:
        text = path.read_text(encoding="cp1251", errors="replace")

    roots: list[str] = []
    seen: set[str] = set()
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        root = normalize_text(line)
        if strict and root in _EXTENDED_ONLY:
            continue
        if root and root not in seen:
            roots.append(root)
            seen.add(root)
    return roots


def normalize_text(text: str) -> str:
    """Нижний регистр, ё→е, удаление пунктуации и пробелов."""
    return _NON_WORD_RE.sub("", (text or "").casefold().replace("ё", "е"))


def match_root(normalized_word: str, roots: Iterable[str]) -> Optional[str]:
    """Сравниваем от начала слова или после целой допустимой приставки."""
    # Не подменяем обычные «блин», «бляха», «езда», «звезда» по сходству.
    variant = _PIZD_SOUND.search(normalized_word)
    original = normalized_word
    if variant and (not variant.start() or normalized_word[:variant.start()] in _PIZD_PREFIXES):
        normalized_word = "пизд"+normalized_word[variant.end():]
    elif _BLYA_SOUND.fullmatch(normalized_word):
        normalized_word = "блядь" if "д" in normalized_word else "блять"
    elif re.fullmatch(r"б+л+я+",normalized_word):
        normalized_word = "бля"
    best = ""
    for root in roots:
        if len(root) <= len(best):
            continue
        if normalized_word == root or original == root:
            return root
        if root in _EXACT_ROOTS:
            continue
        index = normalized_word.find(root)
        if index < 0:
            continue
        prefix = normalized_word[:index]
        if root.startswith("еб"):
            if prefix and prefix not in _EB_PREFIXES:
                continue
        elif root.startswith(("ху", "пизд")):
            if prefix and prefix not in _OTHER_PREFIXES:
                continue
        elif prefix:
            continue
        best = root
    return best or None


def format_timecode(seconds: float) -> str:
    seconds = max(0.0, float(seconds or 0.0))
    total = int(seconds)
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


# ---------------------------------------------------------------------------
# Запуск дочерних процессов и FFmpeg
# ---------------------------------------------------------------------------

def _popen_kwargs() -> dict:
    if os.name == "nt":
        return {"creationflags": CREATE_NO_WINDOW}
    return {}


def _run_capture(command: list[str], timeout: float = 15.0) -> subprocess.CompletedProcess:
    return subprocess.run(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        **_popen_kwargs(),
    )


def find_tool(name: str) -> Optional[str]:
    """Ищет ffmpeg/ffprobe в папке проекта, затем в PATH."""
    suffix = ".exe" if os.name == "nt" else ""
    for candidate in (
        APP_DIR / f"{name}{suffix}",
        APP_DIR / "bin" / f"{name}{suffix}",
    ):
        if candidate.is_file():
            return str(candidate)
    return shutil.which(name)


def _download_file(
    url: str,
    destination: Path,
    progress_cb: Optional[Callable[[float], None]],
    cancel_event: threading.Event,
) -> None:
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "Mozilla/5.0 AutoCensor/1.0"},
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        total = int(response.headers.get("Content-Length") or 0)
        downloaded = 0
        with open(destination, "wb") as handle:
            while True:
                if cancel_event.is_set():
                    raise CancelledError("Загрузка FFmpeg отменена.")
                chunk = response.read(256 * 1024)
                if not chunk:
                    break
                handle.write(chunk)
                downloaded += len(chunk)
                if progress_cb and total:
                    progress_cb(min(1.0, downloaded / total))


def _extract_ffmpeg_from_zip(archive: Path) -> set[str]:
    extracted: set[str] = set()
    with tempfile.TemporaryDirectory(prefix="ffmpeg_extract_") as staging_name:
        staging = Path(staging_name)
        with zipfile.ZipFile(archive) as bundle:
            for member in bundle.infolist():
                filename = Path(member.filename.replace("\\", "/")).name.lower()
                if filename not in {"ffmpeg.exe", "ffprobe.exe"}:
                    continue
                target = staging / filename
                with bundle.open(member) as source, open(target, "wb") as destination:
                    shutil.copyfileobj(source, destination, length=1024 * 1024)
                extracted.add(filename)
        if "ffmpeg.exe" not in extracted:
            raise ProcessingError("В архиве FFmpeg не найден ffmpeg.exe.")
        for filename in extracted:
            shutil.copy2(staging / filename, APP_DIR / filename)
    return extracted


def ensure_ffmpeg(
    progress_cb: Optional[Callable[[float], None]] = None,
    log_cb: Optional[Callable[[str], None]] = None,
    cancel_event: Optional[threading.Event] = None,
) -> str:
    """Возвращает путь к ffmpeg, при необходимости скачивает портативную сборку."""
    log = log_cb or (lambda _msg: None)
    cancel = cancel_event or threading.Event()

    existing = find_tool("ffmpeg")
    if existing:
        return existing

    if os.name != "nt":
        raise ProcessingError(
            "FFmpeg не найден. Установите его пакетным менеджером системы."
        )

    log("FFmpeg не найден. Скачиваю портативную сборку в папку программы…")
    errors: list[str] = []
    for url in FFMPEG_URLS:
        if cancel.is_set():
            raise CancelledError("Загрузка FFmpeg отменена.")
        descriptor, temporary_name = tempfile.mkstemp(prefix="ffmpeg_", suffix=".zip")
        os.close(descriptor)
        temporary = Path(temporary_name)
        try:
            log(f"Источник: {url}")
            _download_file(url, temporary, progress_cb, cancel)
            if cancel.is_set():
                raise CancelledError("Загрузка FFmpeg отменена.")
            log("Распаковываю ffmpeg.exe и ffprobe.exe…")
            _extract_ffmpeg_from_zip(temporary)
            found = find_tool("ffmpeg")
            if found:
                try:
                    check = _run_capture([found, "-version"], timeout=20)
                    if check.returncode != 0:
                        raise ProcessingError(check.stderr.strip()[-800:])
                except Exception as exc:
                    errors.append(f"Проверка ffmpeg: {exc}")
                    continue
                log(f"FFmpeg готов: {found}")
                return found
        except CancelledError:
            raise
        except Exception as exc:
            errors.append(f"{url}: {exc}")
            log(f"Не удалось использовать источник: {exc}")
        finally:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass

    detail = "\n".join(errors[-3:])
    raise ProcessingError(
        "Не удалось скачать FFmpeg автоматически.\n"
        "Скачайте ffmpeg.exe вручную и положите его рядом с программой.\n\n"
        + detail
    )


def run_ffmpeg(
    ffmpeg: str,
    arguments: list[str],
    cancel_event: threading.Event,
) -> None:
    command = [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", *arguments]
    process = subprocess.Popen(
        command,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        **_popen_kwargs(),
    )
    while True:
        if cancel_event.is_set():
            try:
                process.kill()
            except OSError:
                pass
            try:
                process.communicate(timeout=3)
            except Exception:
                pass
            raise CancelledError("Обработка отменена.")
        try:
            _, stderr = process.communicate(timeout=0.25)
            break
        except subprocess.TimeoutExpired:
            continue

    if process.returncode != 0:
        message = (stderr or "").strip()
        if len(message) > 3000:
            message = message[-3000:]
        raise ProcessingError(f"FFmpeg завершился с ошибкой:\n{message}")


def extract_audio(
    ffmpeg: str,
    source: Path,
    destination: Path,
    cancel_event: threading.Event,
) -> None:
    try:
        run_ffmpeg(
            ffmpeg,
            [
                "-y",
                "-i", str(source),
                "-map", "0:a:0",
                "-vn",
                "-ac", "2",
                "-ar", str(SAMPLE_RATE),
                "-c:a", "pcm_s16le",
                "-af", "aresample=async=1",
                str(destination),
            ],
            cancel_event,
        )
    except ProcessingError as exc:
        text = str(exc).lower()
        if "does not contain any stream" in text or "matches no streams" in text:
            raise ProcessingError(
                "В выбранном видео нет аудиодорожки — глушить нечего."
            ) from exc
        raise


def mux_video(
    ffmpeg: str,
    source: Path,
    muted_wav: Path,
    destination: Path,
    cancel_event: threading.Event,
) -> None:
    try:
        run_ffmpeg(
            ffmpeg,
            [
                "-y",
                "-i", str(source),
                "-i", str(muted_wav),
                "-map", "0:v:0",
                "-map", "1:a:0",
                "-c:v", "copy",
                "-c:a", "aac",
                "-b:a", "192k",
                "-ar", str(SAMPLE_RATE),
                "-movflags", "+faststart",
                "-map_metadata", "0",
                "-map_chapters", "0",
                str(destination),
            ],
            cancel_event,
        )
    except ProcessingError as exc:
        text = str(exc).lower()
        if "could not find tag for codec" in text or "not currently supported in container" in text:
            raise ProcessingError(
                "Видеокодек исходника не поддерживается контейнером MP4.\n"
                "Перекодируйте исходник в H.264/HEVC или сохраните результат в MKV."
            ) from exc
        raise


def output_path_for(source: Path) -> Path:
    return Path(source).with_name(f"{Path(source).stem}_muted.mp4")


def reserve_output(source: Path) -> Path:
    """Резервируем свободное имя, не трогая предыдущие результаты."""
    base = output_path_for(source)
    candidate = base
    number = 1
    while True:
        try:
            candidate.touch(exist_ok=False)
            return candidate
        except FileExistsError:
            number += 1
            candidate = base.with_name(f"{base.stem} ({number}).mp4")


def relocate_video(result: Path, target: Path, cancel: threading.Event,
                   progress: Callable[[float], None]) -> None:
    """На другом диске публикуем файл только после полного копирования."""
    try:
        result.replace(target)
        return
    except OSError as exc:
        if exc.errno != errno.EXDEV and getattr(exc, "winerror", None) != 17:
            raise
    size = result.stat().st_size
    with tempfile.TemporaryDirectory(dir=target.parent, prefix=".autocensor-") as folder:
        temp = Path(folder) / "output.mp4"
        with result.open("rb") as src, temp.open("wb") as dst:
            while chunk := src.read(4 * 1024 * 1024):
                if cancel.is_set():
                    raise CancelledError("Сохранение отменено.")
                dst.write(chunk)
                progress(dst.tell() / size)
        if cancel.is_set():
            raise CancelledError("Сохранение отменено.")
        temp.replace(target)
    result.unlink()


# ---------------------------------------------------------------------------
# Аудио и точечное глушение
# ---------------------------------------------------------------------------

def wav_duration(path: Path) -> float:
    with wave.open(str(path), "rb") as handle:
        frame_rate = handle.getframerate()
        frames = handle.getnframes()
    if frame_rate <= 0:
        raise ProcessingError("Некорректная частота дискретизации аудио.")
    return frames / float(frame_rate)


def _pause_boundary(audio: wave.Wave_read, edge: float, length: float,
                    *, at_start: bool) -> float | None:
    """Поиск устойчивой паузы рядом с меткой Whisper в 16-битном PCM."""
    rate = audio.getframerate()
    channels = audio.getnchannels()
    inside = min(0.20, length / 3)
    before, after = (0.22, inside) if at_start else (inside, 0.22)
    origin = round((edge - before) * rate)
    pos = max(0, origin)
    if pos >= audio.getnframes():
        return None
    audio.setpos(pos)
    step = max(1, round(rate * 0.005))
    samples = np.frombuffer(audio.readframes(round((edge + after) * rate) - pos), "<i2")
    width = step * channels
    count = len(samples) // width
    if count < 6:
        return None
    frames = samples[:count * width].reshape(count, width).astype(np.float32)
    rms = np.sqrt(np.mean(frames ** 2, axis=1))
    # Минимум 30 мс тишины, примерно на 46 дБ ниже локального пика.
    quiet = rms < max(2.0, rms.max() * 0.005)
    runs = np.flatnonzero(np.diff(np.r_[False, quiet, False])).reshape(-1, 2)
    candidates = []
    for first, last in runs:
        if last - first < 6:
            continue
        start = (pos + first * step) / rate
        end = (pos + last * step) / rate
        if start <= edge <= end:
            return edge
        shift = start - edge if start > edge else end - edge
        # Не укорачиваем конец слова. Сдвиг начала внутрь ограничиваем,
        # чтобы не принять короткую смычку согласных за границу слов.
        inward = shift > 0 if at_start else shift < 0
        if inward and (not at_start or shift > 0.14):
            continue
        cost = abs(shift) + (0.045 if inward else 0) - min(0.09, end - start)
        candidates.append((cost, (start + end) / 2))
    return min(candidates)[1] if candidates else None


def refine_boundaries(source: Path, hits: list[WordHit]) -> list[WordHit]:
    """Уточняет метки только при наличии пауз с обеих сторон слова."""
    if not hits:
        return []
    result = []
    with wave.open(str(source), "rb") as audio:
        for hit in hits:
            length = hit.end - hit.start
            start = _pause_boundary(audio, hit.start, length, at_start=True)
            end = _pause_boundary(audio, hit.end, length, at_start=False)
            if start is None or end is None or start >= end:
                result.append(hit)
            else:
                result.append(WordHit(start, end, hit.text, hit.root))
    return result


def build_mute_regions(
    hits: Iterable[WordHit],
    duration: float,
    open_start_percent: float,
    open_end_percent: float,
) -> list[MuteRegion]:
    """Оставляет открытые края и возвращает слитые интервалы тишины."""
    regions: list[MuteRegion] = []
    for hit in hits:
        start = max(0.0, min(duration, float(hit.start)))
        end = max(0.0, min(duration, float(hit.end)))
        if end <= start:
            continue

        word_duration = end - start
        whole_word = word_duration < SHORT_WORD_SEC or (
            open_start_percent == 0 and open_end_percent == 0
        )
        if not whole_word:
            start += word_duration * open_start_percent / 100.0
            end -= word_duration * open_end_percent / 100.0

        if end - start < 0.001:
            continue
        regions.append(MuteRegion(start, end, whole_word))

    regions.sort(key=lambda item: item.start)
    merged: list[MuteRegion] = []
    for region in regions:
        if merged and region.start <= merged[-1].end:
            previous = merged[-1]
            merged[-1] = MuteRegion(
                previous.start,
                max(previous.end, region.end),
                previous.whole_word and region.whole_word,
            )
        else:
            merged.append(region)
    return merged


def apply_regions_wav(
    source: Path,
    destination: Path,
    regions: list[MuteRegion],
    cancel_event: Optional[threading.Event] = None,
    progress_cb: Optional[Callable[[float], None]] = None,
) -> None:
    """Потоково применяет микро-фейды и тишину, не загружая весь файл в RAM."""
    if np is None:
        raise ProcessingError("Не установлен numpy. Выполните: pip install -r requirements.txt")

    cancel = cancel_event or threading.Event()
    with wave.open(str(source), "rb") as reader:
        channels = reader.getnchannels()
        sample_width = reader.getsampwidth()
        frame_rate = reader.getframerate()
        total_frames = reader.getnframes()
        if sample_width != 2:
            raise ProcessingError("Ожидался 16-битный PCM WAV.")
        if frame_rate <= 0 or total_frames <= 0:
            raise ProcessingError("Аудиодорожка пуста.")

        sample_regions = [
            (
                max(0, min(total_frames, int(round(item.start * frame_rate)))),
                max(0, min(total_frames, int(round(item.end * frame_rate)))),
                item.whole_word,
            )
            for item in regions
        ]
        fade_samples = max(1, int(round(FADE_MS / 1000.0 * frame_rate)))
        block_frames = max(frame_rate, int(frame_rate * 8))

        with wave.open(str(destination), "wb") as writer:
            writer.setnchannels(channels)
            writer.setsampwidth(2)
            writer.setframerate(frame_rate)

            processed = 0
            while processed < total_frames:
                if cancel.is_set():
                    raise CancelledError("Наложение тишины отменено.")
                data = reader.readframes(min(block_frames, total_frames - processed))
                if not data:
                    break
                frame_count = len(data) // (2 * channels)
                if frame_count <= 0:
                    break
                block_start = processed
                block_end = block_start + frame_count

                samples = np.frombuffer(data, dtype="<i2").reshape(-1, channels)
                audio = samples.astype(np.float32)
                gain = np.ones(frame_count, dtype=np.float32)

                for region_start, region_end, whole_word in sample_regions:
                    if region_end <= block_start or region_start >= block_end:
                        continue
                    local_start = max(region_start, block_start)
                    local_end = min(region_end, block_end)
                    a = local_start - block_start
                    b = local_end - block_start
                    length = region_end - region_start
                    fade = min(fade_samples, length // 2)

                    if whole_word or length < 4 or fade < 1:
                        gain[a:b] = 0.0
                        continue

                    global_index = np.arange(local_start, local_end, dtype=np.int64)
                    region_gain = np.zeros(global_index.shape, dtype=np.float32)
                    down_end = region_start + fade
                    up_start = region_end - fade

                    down_mask = global_index < down_end
                    if down_mask.any():
                        region_gain[down_mask] = (
                            down_end - global_index[down_mask]
                        ) / float(fade)

                    up_mask = global_index >= up_start
                    if up_mask.any():
                        region_gain[up_mask] = np.maximum(
                            region_gain[up_mask],
                            (global_index[up_mask] - up_start + 1) / float(fade),
                        )

                    gain[a:b] = np.minimum(gain[a:b], region_gain)

                audio *= gain[:, None]
                pcm = audio.astype("<i2")
                writer.writeframes(pcm.tobytes())
                processed = block_end
                if progress_cb:
                    progress_cb(min(1.0, processed / float(total_frames)))


# ---------------------------------------------------------------------------
# CUDA и faster-whisper
# ---------------------------------------------------------------------------

def _query_nvidia_smi() -> Optional[tuple[str, int]]:
    executable = shutil.which("nvidia-smi")
    if not executable and os.name == "nt":
        candidate = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "nvidia-smi.exe"
        if candidate.is_file():
            executable = str(candidate)
    if not executable:
        return None

    try:
        result = _run_capture(
            [
                executable,
                "--query-gpu=name,memory.total",
                "--format=csv,noheader,nounits",
            ],
            timeout=15,
        )
    except Exception:
        return None
    if result.returncode != 0:
        return None

    best: Optional[tuple[str, int]] = None
    for line in result.stdout.splitlines():
        line = line.strip()
        if not line or "," not in line:
            continue
        name, memory = line.rsplit(",", 1)
        try:
            megabytes = int(float(memory.strip()))
        except ValueError:
            continue
        if best is None or megabytes > best[1]:
            best = (name.strip(), megabytes)
    return best


_dll_handles = {}
_dll_lock = threading.Lock()


def _configure_cuda_paths() -> None:
    if os.name != "nt":
        return
    candidates = [APP_DIR]
    if getattr(sys, "frozen", False):
        candidates.append(Path(sys._MEIPASS))
    else:
        from importlib.util import find_spec
        spec = find_spec("nvidia")
        if spec:
            for base in spec.submodule_search_locations or ():
                candidates.extend(Path(base) / name / "bin"
                                  for name in ("cublas", "cudnn", "cuda_nvrtc"))
    with _dll_lock:
        for directory in candidates:
            if directory in _dll_handles or not directory.is_dir():
                continue
            try:
                # Windows удаляет каталог при освобождении объекта.
                _dll_handles[directory] = os.add_dll_directory(str(directory))
            except OSError:
                continue
        if _dll_handles:
            paths = [str(path) for path in _dll_handles]
            paths.extend(os.environ.get("PATH", "").split(os.pathsep))
            os.environ["PATH"] = os.pathsep.join(dict.fromkeys(paths))


def _cuda_search_dirs() -> list[Path]:
    directories: list[Path] = []
    try:
        import ctranslate2
        directories.append(Path(ctranslate2.__file__).resolve().parent)
    except Exception:
        pass
    directories.append(APP_DIR)
    for entry in os.environ.get("PATH", "").split(os.pathsep):
        if entry:
            directories.append(Path(entry))
    cuda_path = os.environ.get("CUDA_PATH")
    if cuda_path:
        directories.append(Path(cuda_path) / "bin")
    toolkit = Path(r"C:\Program Files\NVIDIA GPU Computing Toolkit\CUDA")
    if toolkit.is_dir():
        try:
            directories.extend(path / "bin" for path in toolkit.iterdir() if path.is_dir())
        except OSError:
            pass
    return directories


def _cudnn_present() -> bool:
    if os.name != "nt":
        try:
            import ctypes.util
            return bool(ctypes.util.find_library("cudnn"))
        except Exception:
            return False
    for directory in _cuda_search_dirs():
        try:
            if (directory / "cudnn64_9.dll").is_file():
                return True
        except OSError:
            continue
    return False


def _cuda_runtime_present() -> bool:
    """Проверяет, что рядом есть cublas — без него CTranslate2 упадёт на первом encode."""
    if os.name != "nt":
        try:
            import ctypes.util
            return bool(ctypes.util.find_library("cublas"))
        except Exception:
            return False
    for directory in _cuda_search_dirs():
        try:
            if (directory / "cublas64_12.dll").is_file():
                return True
        except OSError:
            continue
    return False


def _choose_cuda_type(types: Iterable[str]) -> str:
    available = {str(item).lower() for item in types}
    for candidate in ("float16", "int8_float16", "int8_float32", "float32", "int8"):
        if candidate in available:
            return candidate
    return "float32"


def probe_cuda() -> RuntimeChoice:
    """Проверяет NVIDIA CUDA, 4 ГБ VRAM и наличие cuDNN."""
    _configure_cuda_paths()
    try:
        import ctranslate2
    except Exception as exc:
        return RuntimeChoice("cpu", "int8", "CPU · int8", f"ctranslate2 недоступен: {exc}")

    gpu = _query_nvidia_smi()
    if not gpu:
        return RuntimeChoice("cpu", "int8", "CPU · int8", "nvidia-smi не найден")
    name, vram_mb = gpu
    if vram_mb < 4096:
        return RuntimeChoice(
            "cpu", "int8", "CPU · int8",
            f"{name}: {vram_mb} МБ VRAM, нужно не меньше 4096 МБ",
        )
    if not _cuda_runtime_present():
        return RuntimeChoice(
            "cpu", "int8", "CPU · int8",
            "не найдены CUDA-библиотеки (cublas64_12.dll)",
        )
    try:
        device_count = ctranslate2.get_cuda_device_count()
    except Exception as exc:
        return RuntimeChoice("cpu", "int8", "CPU · int8", f"CUDA недоступна: {exc}")
    if device_count < 1:
        return RuntimeChoice("cpu", "int8", "CPU · int8", "CUDA-устройства не найдены")
    try:
        compute_types = ctranslate2.get_supported_compute_types("cuda")
    except Exception as exc:
        return RuntimeChoice("cpu", "int8", "CPU · int8", f"CUDA/cuDNN недоступны: {exc}")
    if not compute_types:
        return RuntimeChoice("cpu", "int8", "CPU · int8", "CTranslate2 не поддерживает CUDA")
    if not _cudnn_present():
        return RuntimeChoice("cpu", "int8", "CPU · int8", "не найдены библиотеки cuDNN")

    compute_type = _choose_cuda_type(compute_types)
    return RuntimeChoice(
        "cuda", compute_type,
        f"CUDA · {name} ({vram_mb} МБ) · {compute_type}",
    )


def resolve_runtime(device_choice: str, log_cb: Optional[Callable[[str], None]] = None) -> RuntimeChoice:
    log = log_cb or (lambda _msg: None)
    choice = (device_choice or "auto").lower()

    if choice == "cpu":
        return RuntimeChoice("cpu", "int8", "CPU · int8")

    detected = probe_cuda()
    if detected.device == "cuda":
        return detected

    if choice == "cuda":
        log(f"CUDA недоступна ({detected.note}). Безопасно переключаюсь на CPU/int8.")
    else:
        log(f"Режим auto: {detected.note}. Использую CPU/int8.")
    return RuntimeChoice("cpu", "int8", "CPU · int8", detected.note)


def _load_model(
    model_size: str,
    runtime: RuntimeChoice,
    log_cb: Callable[[str], None],
):
    from faster_whisper import WhisperModel

    bundled = APP_DIR / "models" / model_size
    files = ("model.bin", "config.json", "tokenizer.json", "vocabulary.txt")
    model_path = str(bundled) if all((bundled / f).is_file() for f in files) else model_size
    kwargs = {
        "device": runtime.device,
        "compute_type": runtime.compute_type,
        "num_workers": 1,
    }
    if runtime.device == "cpu":
        kwargs["cpu_threads"] = max(1, min(8, (os.cpu_count() or 4)))

    try:
        log_cb(f"Загружаю модель {model_size} ({runtime.label})…")
        return WhisperModel(model_path, **kwargs), runtime
    except Exception as exc:
        if runtime.device != "cuda":
            raise
        log_cb(f"Не удалось запустить модель на CUDA ({exc}). Переключаюсь на CPU/int8.")
        cpu_runtime = RuntimeChoice("cpu", "int8", "CPU · int8", "CUDA отключена после ошибки")
        kwargs.update({"device": "cpu", "compute_type": "int8"})
        kwargs["cpu_threads"] = max(1, min(8, (os.cpu_count() or 4)))
        return WhisperModel(model_path, **kwargs), cpu_runtime


def _transcribe_once(
    model,
    source: Path,
    roots: list[str],
    duration: float,
    on_progress: Callable[[float], None],
    on_log: Callable[[str], None],
    cancel_event: threading.Event,
) -> tuple[list[WordHit], int]:
    segments, info = model.transcribe(
        str(source),
        language="ru",
        hotwords=SPEECH_HINTS,
        word_timestamps=True,
        beam_size=5,
        vad_filter=True,
        vad_parameters={"min_silence_duration_ms": 300, "speech_pad_ms": 100},
        condition_on_previous_text=False,
        temperature=0.0,
    )

    probability = getattr(info, "language_probability", None)
    if probability:
        on_log(f"Язык: ru ({probability * 100:.1f}%). Ищу корни в словах…")
    else:
        on_log("Язык: ru. Ищу корни в словах…")

    hits: list[WordHit] = []
    seen: set[tuple[int, int, str]] = set()
    segment_count = 0
    total = max(duration, 0.001)

    for segment in segments:
        if cancel_event.is_set():
            raise CancelledError("Распознавание отменено.")
        segment_count += 1
        end_time = float(getattr(segment, "end", 0.0) or 0.0)
        on_progress(min(1.0, end_time / total))

        for start,end,raw in speech_words(getattr(segment, "words", None)):
            if cancel_event.is_set():
                raise CancelledError("Распознавание отменено.")
            normalized = normalize_text(raw)
            root = match_root(normalized, roots)
            if not root:
                continue
            try:
                start = max(0.0, float(start))
                end = max(0.0, float(end))
            except (TypeError, ValueError):
                continue
            if end <= start:
                continue
            key = (int(round(start * 1000)), int(round(end * 1000)), normalized)
            if key in seen:
                continue
            seen.add(key)
            hits.append(WordHit(start, end, raw, root))

    return hits, segment_count


def transcribe_media(
    source: Path,
    roots: list[str],
    model_size: str,
    device_choice: str,
    duration: float,
    on_progress: Callable[[float], None],
    on_hit: Callable[[WordHit], None],
    on_log: Callable[[str], None],
    cancel_event: threading.Event,
) -> tuple[list[WordHit], RuntimeChoice, int]:
    """Распознаёт речь в извлечённом PCM WAV и уточняет метки по паузам.

    При сбое CUDA уже во время распознавания работа перезапускается на CPU/int8.
    """
    if np is None:
        raise ProcessingError("Не установлен numpy. Выполните: pip install -r requirements.txt")

    runtime = resolve_runtime(device_choice, on_log)
    model, runtime = _load_model(model_size, runtime, on_log)
    on_log(f"Модель готова · {runtime.label}")

    if cancel_event.is_set():
        raise CancelledError("Распознавание отменено.")

    try:
        hits, segment_count = _transcribe_once(
            model, source, roots, duration, on_progress, on_log, cancel_event
        )
    except CancelledError:
        raise
    except Exception as exc:
        if runtime.device != "cuda":
            raise
        on_log(
            f"Сбой CUDA во время распознавания ({exc}). "
            "Безопасно перезапускаю на CPU/int8…"
        )
        runtime = RuntimeChoice("cpu", "int8", "CPU · int8", "CUDA отключена после ошибки")
        model, runtime = _load_model(model_size, runtime, on_log)
        on_progress(0.0)
        hits, segment_count = _transcribe_once(
            model, source, roots, duration, on_progress, on_log, cancel_event
        )

    on_progress(1.0)
    if cancel_event.is_set():
        raise CancelledError("Распознавание отменено.")
    refined = refine_boundaries(source, hits)
    changed = sum(a != b for a, b in zip(hits, refined))
    if changed:
        on_log(f"Уточнены границы по паузам: {changed} из {len(hits)}.")
    hits = refined
    for hit in hits:
        on_hit(hit)
    return hits, runtime, segment_count


# ---------------------------------------------------------------------------
# Полный пайплайн (без UI)
# ---------------------------------------------------------------------------

def process_video(
    source: Path,
    model_size: str,
    device_choice: str,
    open_start_percent: float,
    open_end_percent: float,
    on_progress: Callable[[float, str], None],
    on_hit: Callable[[WordHit], None],
    on_log: Callable[[str], None],
    cancel_event: threading.Event,
    strict: bool = True,
    unique_output: bool = False,
) -> tuple[Path, list[WordHit], list[MuteRegion], RuntimeChoice]:
    source = Path(source)
    if not source.is_file():
        raise ProcessingError("Исходный видеофайл не найден.")
    if source.suffix.lower() not in VIDEO_EXTENSIONS:
        raise ProcessingError("Поддерживаются форматы: .mp4, .mkv, .mov, .ts")
    if not (0 <= open_start_percent <= 45 and 0 <= open_end_percent <= 45):
        raise ProcessingError("Открытые края должны быть в диапазоне 0–45%.")
    if open_start_percent + open_end_percent >= 100:
        raise ProcessingError("Сумма открытых краёв должна быть меньше 100%.")

    destination = output_path_for(source)
    on_log(f"Исходник: {source}")

    ffmpeg = ensure_ffmpeg(
        progress_cb=lambda value: on_progress(
            1.0 + value * 6.0, f"Скачивание FFmpeg: {value * 100:.0f}%"
        ),
        log_cb=on_log,
        cancel_event=cancel_event,
    )

    with tempfile.TemporaryDirectory(prefix="auto_censor_") as temporary:
        temporary_dir = Path(temporary)
        extracted = temporary_dir / "source.wav"
        muted = temporary_dir / "muted.wav"

        on_progress(8.0, "Извлекаю аудиодорожку…")
        extract_audio(ffmpeg, source, extracted, cancel_event)
        duration = wav_duration(extracted)
        on_log(f"Длительность аудио: {format_timecode(duration)}")

        on_progress(14.0, f"Загружаю модель {model_size}…")
        roots = load_bad_words(strict=strict)
        hits, runtime, segment_count = transcribe_media(
            source=extracted,
            roots=roots,
            model_size=model_size,
            device_choice=device_choice,
            duration=duration,
            on_progress=lambda value: on_progress(
                14.0 + value * 54.0, "Распознаю речь и ищу мат…"
            ),
            on_hit=on_hit,
            on_log=on_log,
            cancel_event=cancel_event,
        )
        on_log(f"Сегментов распознано: {segment_count}. Найдено слов: {len(hits)}.")
        if not hits:
            on_log("Совпадений не найдено. Аудио будет перекодировано без глушения.")

        regions = build_mute_regions(
            hits, duration, open_start_percent, open_end_percent
        )
        if hits:
            on_progress(70.0, "Глушу найденные слова…")
        else:
            on_progress(70.0, "Готовлю аудиодорожку…")
        apply_regions_wav(
            extracted,
            muted,
            regions,
            cancel_event=cancel_event,
            progress_cb=lambda value: on_progress(
                70.0 + value * 14.0, "Накладываю тишину с микро-фейдами…"
            ),
        )

        on_progress(86.0, "Собираю видео без перекодирования (-c:v copy)…")
        if unique_output:
            destination = reserve_output(source)
        try:
            mux_video(ffmpeg, source, muted, destination, cancel_event)
            if not destination.is_file() or destination.stat().st_size == 0:
                raise ProcessingError("FFmpeg не создал итоговый файл.")
        except Exception:
            try:
                destination.unlink(missing_ok=True)
            except OSError:
                pass
            raise

        on_progress(100.0, "Готово")

    return destination, hits, regions, runtime


# ---------------------------------------------------------------------------
# Диагностика для CLI
# ---------------------------------------------------------------------------

def self_check() -> list[str]:
    lines: list[str] = []
    path = ensure_bad_words_file()
    roots = load_bad_words()
    lines.append(f"[OK] Словарь: {path} ({len(roots)} корней)")

    if np is None:
        lines.append("[ERR] numpy не установлен")
    else:
        lines.append(f"[OK] numpy {np.__version__}")

    try:
        import faster_whisper
        import ctranslate2
        lines.append(
            f"[OK] faster-whisper {getattr(faster_whisper, '__version__', '?')}, "
            f"ctranslate2 {getattr(ctranslate2, '__version__', '?')}"
        )
    except Exception as exc:
        lines.append(f"[ERR] faster-whisper: {exc}")

    try:
        import av
        av_version = str(getattr(av, "__version__", "?"))
        try:
            av_major = int(av_version.split(".")[0])
        except ValueError:
            av_major = 0
        if av_major >= 19:
            lines.append(
                f"[WARN] PyAV {av_version} несовместим с faster-whisper 1.2.1. "
                "Выполните: pip install av==18.1.1"
            )
        else:
            lines.append(f"[OK] PyAV {av_version}")
    except Exception as exc:
        lines.append(f"[ERR] PyAV: {exc}")

    try:
        import tkinter
        lines.append(f"[OK] tkinter {tkinter.TkVersion}")
    except Exception as exc:
        lines.append(f"[ERR] tkinter: {exc}")

    ffmpeg = find_tool("ffmpeg")
    if ffmpeg:
        lines.append(f"[OK] FFmpeg: {ffmpeg}")
    else:
        lines.append("[INFO] FFmpeg не найден, будет скачан при первом запуске")

    runtime = probe_cuda()
    lines.append(f"[INFO] CUDA-проверка: {runtime.label} ({runtime.note or 'доступна'})")
    return lines
