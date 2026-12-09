"""Doc NGAY mot bai doc / trang web chu: tu dich theo lo nho va doc tung cau,
phat dan trong luc phan con lai van dang dich + doc (giong live sync cua video).

Khac `reading_dub.render_reading_mp3` (doi ban dich day du roi moi doc het):
- Dich tu dong (AI neu co, thieu dong nao thi Google cho rieng dong do), lo dau
  chi `FIRST_BATCH` dong de cau dau tien co tieng som.
- Moi cau doc xong la mot file mp3 rieng `l<dong>_<phan>.mp3`, trinh phat tren
  dashboard phat ngay theo thu tu, cau nao chua co thi cho.
- `seek(line)` doi "con tro": lo dich va cau TTS tiep theo duoc chon tu dong do
  tro di truoc (nguoi nghe nhay toi giua bai khong phai cho ca phan dau).
- Xong het thi ghep cac file theo thu tu kem khoang nghi thanh MOT mp3 day du.
"""
from __future__ import annotations

import asyncio
import os
import re
import time
from typing import Awaitable, Callable, Optional

from app.coursera_reading import split_for_tts
from app.dub_helpers import parse_numbered_lines
from app.reading_dub import (
    PAUSE_AFTER_HEADING_MS,
    PAUSE_BETWEEN_LINES_MS,
    PAUSE_WITHIN_LINE_MS,
    ReadingCue,
    _concurrency,
    _synth_one,
)

# Lo dau nho de co tieng som; cac lo sau lon hon cho it lan goi AI.
FIRST_BATCH = 8
BATCH = 25
TRANSLATE_CONCURRENCY = 3
CUE_NAME_RE = re.compile(r"^l(\d{4})_(\d{2})\.mp3$")

_READING_SYSTEM = (
    "Bạn là dịch giả Anh→Việt. Dịch bài viết để ĐỌC THÀNH TIẾNG (TTS), tự nhiên như người Việt "
    "đọc bài cho người khác nghe.\n"
    "Quy tắc định dạng BẮT BUỘC:\n"
    "- Giữ nguyên mã [n] ở đầu mỗi dòng, một dòng vào một dòng ra, không gộp, không tách.\n"
    "- Chỉ in ra các dòng '[n] bản dịch', không thêm giải thích.\n"
    "Quy tắc chất lượng:\n"
    "- Dịch đủ ý (đây là bài đọc, KHÔNG bị giới hạn thời lượng), theo ý chứ không từng chữ.\n"
    "- Tên riêng, tên sản phẩm, thuật ngữ IT phổ biến giữ tiếng Anh khi tự nhiên.\n"
    "- Câu nào TTS dễ đọc vấp (ký hiệu, viết tắt lạ) thì viết lại cho dễ đọc."
)

TranslateFn = Callable[[list[tuple[int, str]], str], Awaitable[dict[int, str]]]


def cue_name(line: int, pos: int) -> str:
    return f"l{line:04d}_{pos:02d}.mp3"


def plan_batches(total: int, first: int = FIRST_BATCH, size: int = BATCH) -> list[tuple[int, int]]:
    """[start, end) cua tung lo dich. Thuan."""
    batches, start = [], 0
    while start < total:
        end = min(total, start + (first if start == 0 else size))
        batches.append((start, end))
        start = end
    return batches


def line_cues(text: str, line: int, kind: str) -> list[ReadingCue]:
    """Mot dong da dich -> cac lan doc TTS (cung luat nghi voi reading_dub.plan_cues)."""
    chunks = split_for_tts(text)
    end_pause = PAUSE_AFTER_HEADING_MS if kind == "heading" else PAUSE_BETWEEN_LINES_MS
    return [
        ReadingCue(text=chunk, line_index=line,
                   pause_after_ms=end_pause if pos == len(chunks) - 1 else PAUSE_WITHIN_LINE_MS)
        for pos, chunk in enumerate(chunks)
    ]


async def translate_lines_default(batch: list[tuple[int, str]], title: str) -> dict[int, str]:
    """{so dong 1-based: ban dich}. AI truoc; dong AI bo sot (hoac AI khong co)
    -> Google cho rieng dong do. Dong ca hai deu hong thi vang mat trong ket qua."""
    from app import ai_client

    result: dict[int, str] = {}
    if ai_client.is_available():
        user = (f"Bài: {title}\nDịch các dòng sau:\n\n"
                + "\n".join(f"[{n}] {text}" for n, text in batch))
        try:
            text = await ai_client.chat_text(_READING_SYSTEM, user)
        except Exception as exc:  # AI loi -> Google ben duoi
            print(f"[READING] AI dich loi ({type(exc).__name__}) — dung Google", flush=True)
            text = None
        wanted = {n for n, _ in batch}
        result = {n: vi.strip() for n, vi in parse_numbered_lines(text or "").items()
                  if n in wanted and vi.strip()}

    missing = [(n, text) for n, text in batch if n not in result]
    if missing:
        from deep_translator import GoogleTranslator

        from app.dub_helpers import translate_text_google

        translator = GoogleTranslator(source="auto", target="vi")
        loop = asyncio.get_running_loop()
        values = await asyncio.gather(*(
            loop.run_in_executor(None, translate_text_google, translator, text) for _, text in missing
        ))
        result.update({n: vi.strip() for (n, _), vi in zip(missing, values) if vi and vi.strip()})
    return result


def _to_mp3(wav_path: str, mp3_path: str) -> int:
    """wav TTS -> mp3 nho da cat lang dau/cuoi; tra ve do dai ms."""
    from pydub import AudioSegment

    from app.dub_helpers import trim_silence

    clip = trim_silence(AudioSegment.from_file(wav_path))
    tmp = mp3_path + ".part"
    clip.export(tmp, format="mp3", bitrate="96k")
    os.replace(tmp, mp3_path)
    try:
        os.remove(wav_path)
    except OSError:
        pass
    return len(clip)


class LiveReading:
    def __init__(
        self,
        lines_en: list[str],
        kinds: list[str],
        title: str,
        cue_dir: str,
        voice: Optional[str],
        translate: Optional[TranslateFn] = None,
        synth: Optional[Callable] = None,
        to_mp3: Optional[Callable[[str, str], int]] = None,
        warmup: Optional[Callable[[], None]] = None,
        workers: Optional[int] = None,
    ) -> None:
        self.lines_en = list(lines_en)
        self.kinds = list(kinds)
        self.title = title
        self.cue_dir = cue_dir
        self.voice = voice
        self.translate = translate or translate_lines_default
        self.synth = synth
        self.to_mp3 = to_mp3
        self.warmup = warmup
        self.workers = workers
        n = len(self.lines_en)
        self.vi: list[Optional[str]] = [None] * n  # None = chua dich, "" = dich hong
        self.plan: list[Optional[list[ReadingCue]]] = [None] * n
        self.ready: dict[tuple[int, int], int] = {}  # (dong, phan) -> ms
        self.failed: set[tuple[int, int]] = set()
        self.in_flight: set[tuple[int, int]] = set()
        self.pending_batches = plan_batches(n)
        self.cursor = 0
        self.translation_done = n == 0
        self.started_at = time.monotonic()
        self.first_audio_s: Optional[float] = None
        self._wake = asyncio.Event()

    # --- dieu khien --------------------------------------------------------------

    def seek(self, line: int) -> None:
        self.cursor = max(0, min(int(line), max(0, len(self.lines_en) - 1)))
        self._wake.set()

    def _notify(self) -> None:
        self._wake.set()

    async def _wait(self) -> None:
        self._wake.clear()
        try:
            await asyncio.wait_for(self._wake.wait(), timeout=1.0)
        except asyncio.TimeoutError:
            pass

    # --- dich --------------------------------------------------------------------

    def _take_batch(self) -> Optional[tuple[int, int]]:
        if not self.pending_batches:
            return None
        ahead = [b for b in self.pending_batches if b[1] > self.cursor]
        batch = (ahead or self.pending_batches)[0]
        self.pending_batches.remove(batch)
        return batch

    async def _translate_worker(self) -> None:
        while True:
            batch = self._take_batch()
            if batch is None:
                return
            start, end = batch
            items = [(i + 1, self.lines_en[i]) for i in range(start, end)]
            try:
                got = await self.translate(items, self.title)
            except Exception as exc:
                print(f"[READING] lo dich {start + 1}-{end} loi: {exc}", flush=True)
                got = {}
            for i in range(start, end):
                vi = (got.get(i + 1) or "").strip()
                kind = self.kinds[i] if i < len(self.kinds) else "para"
                self.vi[i] = vi
                self.plan[i] = line_cues(vi, i, kind) if vi else []
            self._notify()

    # --- TTS ---------------------------------------------------------------------

    def _next_cue(self) -> Optional[tuple[int, int]]:
        """Cau chua doc gan con tro nhat (tu con tro tro di truoc, roi moi quay lai dau)."""
        n = len(self.lines_en)
        for line in list(range(self.cursor, n)) + list(range(0, self.cursor)):
            for pos in range(len(self.plan[line] or [])):
                key = (line, pos)
                if key not in self.ready and key not in self.failed and key not in self.in_flight:
                    return key
        return None

    def _all_done(self) -> bool:
        if not self.translation_done:
            return False
        return all(
            (line, pos) in self.ready or (line, pos) in self.failed
            for line, cues in enumerate(self.plan) for pos in range(len(cues or []))
        )

    async def _tts_worker(self, warm: Optional[asyncio.Future], index: int = 0) -> None:
        from app.dub_helpers import synthesize_tts

        synth = self.synth or synthesize_tts
        if warm is not None:
            await asyncio.shield(warm)
        # Chi worker 0 chay cho toi khi cau dau xong: 12 cau cung luc chia CPU
        # lam cau dau co tieng sau ~18s (do that 2026-10-17); mot minh no ~vai giay.
        while index > 0 and not (self.ready or self.failed or self._all_done()):
            await self._wait()
        loop = asyncio.get_running_loop()
        while True:
            key = self._next_cue()
            if key is None:
                if self._all_done():
                    self._notify()
                    return
                await self._wait()
                continue
            self.in_flight.add(key)
            line, pos = key
            cue = self.plan[line][pos]
            wav = os.path.join(self.cue_dir, f"l{line:04d}_{pos:02d}.wav")
            mp3 = os.path.join(self.cue_dir, cue_name(line, pos))
            try:
                ok = await _synth_one(synth, cue.text, wav, self.voice)
                if ok:
                    self.ready[key] = await loop.run_in_executor(None, self.to_mp3 or _to_mp3, wav, mp3)
                    if self.first_audio_s is None:
                        self.first_audio_s = round(time.monotonic() - self.started_at, 1)
                else:
                    self.failed.add(key)
            except Exception as exc:
                print(f"[READING] cau {line + 1}.{pos + 1} doc loi: {exc}", flush=True)
                self.failed.add(key)
            finally:
                self.in_flight.discard(key)
                self._notify()

    async def run(self) -> None:
        os.makedirs(self.cue_dir, exist_ok=True)
        loop = asyncio.get_running_loop()
        warm = loop.run_in_executor(None, self.warmup) if self.warmup else None

        async def translate_all() -> None:
            await asyncio.gather(*(self._translate_worker() for _ in range(TRANSLATE_CONCURRENCY)))
            self.translation_done = True
            self._notify()

        workers = self.workers or _concurrency()
        await asyncio.gather(translate_all(), *(self._tts_worker(warm, i) for i in range(workers)))
        if not any(self.vi):
            raise RuntimeError("Không dịch được dòng nào (AI và Google đều lỗi) — thử lại sau.")
        if not self.ready:
            raise RuntimeError("TTS lỗi ở mọi câu — không đọc được.")

    # --- ket qua -----------------------------------------------------------------

    def ordered_entries(self) -> list[tuple[str, int]]:
        """(file mp3, nghi sau ms) theo dung thu tu bai, bo cau loi."""
        entries = []
        for line, cues in enumerate(self.plan):
            for pos, cue in enumerate(cues or []):
                if (line, pos) in self.ready:
                    entries.append((os.path.join(self.cue_dir, cue_name(line, pos)), cue.pause_after_ms))
        return entries

    def translation_text(self) -> str:
        return "\n".join(f"[{i}] {vi}" for i, vi in enumerate(self.vi, start=1) if vi)

    def snapshot(self, cue_url: Callable[[str], str]) -> dict:
        """Trang thai cho trinh phat: so cau moi dong (None = chua dich), cau da co."""
        cues = []
        for line, plan in enumerate(self.plan):
            for pos, cue in enumerate(plan or []):
                if (line, pos) in self.ready:
                    cues.append({"line": line, "pos": pos, "text": cue.text,
                                 "pause_ms": cue.pause_after_ms, "ms": self.ready[(line, pos)],
                                 "url": cue_url(cue_name(line, pos))})
        return {
            "plan": [None if p is None else len(p) for p in self.plan],
            "cues": cues,
            "failed": [[line, pos] for line, pos in sorted(self.failed)],
            "translated": sum(v is not None for v in self.vi),
            "total_lines": len(self.lines_en),
            "cursor": self.cursor,
            "first_audio_s": self.first_audio_s,
            "done": self._all_done(),
        }
