"""Doc ban dich tieng Viet cua mot bai doc thanh MOT file mp3.

Khong co video nen khong co moc thoi gian de khop: cac doan duoc doc lan luot,
nghi ngan giua cac lan doc trong cung doan, nghi dai hon giua cac doan va sau
tieu de. TTS dung chung pool VieNeu voi pipeline chinh (`synthesize_tts`),
cung mot giong cho ca bai.
"""
from __future__ import annotations

import asyncio
import os
import shutil
from dataclasses import dataclass
from typing import Callable, Optional

from pydub import AudioSegment

from app.coursera_reading import split_for_tts

PAUSE_WITHIN_LINE_MS = 180
PAUSE_BETWEEN_LINES_MS = 500
PAUSE_AFTER_HEADING_MS = 800
# Moi lan doc VieNeu that bai duoc thu lai mot lan cung giong truoc khi cho
# phep edge_tts (doi giong giua bai nghe rat ro).
_VIENEU_ATTEMPTS = 2


@dataclass(frozen=True)
class ReadingCue:
    text: str
    line_index: int
    pause_after_ms: int


def plan_cues(lines_vi: list[str], kinds: list[str]) -> list[ReadingCue]:
    """Cac doan dich -> cac lan goi TTS kem khoang nghi sau moi lan. Thuan."""
    cues: list[ReadingCue] = []
    for index, text in enumerate(lines_vi):
        chunks = split_for_tts(text)
        if not chunks:
            continue
        kind = kinds[index] if index < len(kinds) else "para"
        end_pause = PAUSE_AFTER_HEADING_MS if kind == "heading" else PAUSE_BETWEEN_LINES_MS
        for pos, chunk in enumerate(chunks):
            last = pos == len(chunks) - 1
            cues.append(ReadingCue(text=chunk, line_index=index,
                                   pause_after_ms=end_pause if last else PAUSE_WITHIN_LINE_MS))
    if cues:
        cues[-1] = ReadingCue(text=cues[-1].text, line_index=cues[-1].line_index, pause_after_ms=0)
    return cues


def _concurrency() -> int:
    from app.dub_helpers import _vieneu_worker_count

    # Gap doi so worker: trong luc mot cau dang doc, cau khac da xep hang san.
    return max(2, _vieneu_worker_count() * 2)


async def _synth_one(synth, text: str, outfile: str, voice: Optional[str]) -> bool:
    for attempt in range(_VIENEU_ATTEMPTS + 1):
        allow_fallback = attempt == _VIENEU_ATTEMPTS
        if await synth(text, outfile, engine="vieneu", voice_name=voice or None,
                       allow_edge_fallback=allow_fallback):
            return os.path.exists(outfile) and os.path.getsize(outfile) > 0
    return False


def assemble_track(entries: list[tuple[str, int]], out_path: str) -> float:
    """Ghep cac file da cat lang (doc ngay: app/reading_live.py) theo thu tu kem
    khoang nghi sau moi file -> mp3; tra ve so giay."""
    track = AudioSegment.silent(duration=300)
    for path, pause_ms in entries:
        track += AudioSegment.from_file(path)
        track += AudioSegment.silent(duration=pause_ms)
    track += AudioSegment.silent(duration=500)
    tmp = out_path + ".part.mp3"
    track.export(tmp, format="mp3", bitrate="128k")
    os.replace(tmp, out_path)
    return len(track) / 1000.0


async def render_reading_mp3(
    cues: list[ReadingCue],
    out_path: str,
    work_dir: str,
    voice: Optional[str],
    synth: Optional[Callable] = None,
    on_progress: Optional[Callable[[int, int], None]] = None,
) -> dict:
    """Doc moi cue song song (co tran), ghep dung thu tu kem khoang nghi, xuat mp3.

    Cue loi bi bo qua va bao lai; loi het moi cue thi nem RuntimeError."""
    from app.dub_helpers import synthesize_tts, trim_silence

    if not cues:
        raise RuntimeError("Không có câu nào để đọc.")
    synth = synth or synthesize_tts
    os.makedirs(work_dir, exist_ok=True)
    gate = asyncio.Semaphore(_concurrency())
    done = 0
    total = len(cues)

    async def one(index: int, cue: ReadingCue) -> Optional[str]:
        nonlocal done
        outfile = os.path.join(work_dir, f"cue_{index:04d}.wav")
        async with gate:
            ok = await _synth_one(synth, cue.text, outfile, voice)
        done += 1
        if on_progress:
            on_progress(done, total)
        return outfile if ok else None

    try:
        files = await asyncio.gather(*(one(i, cue) for i, cue in enumerate(cues)))
        failed = [i for i, path in enumerate(files) if path is None]
        if len(failed) == total:
            raise RuntimeError("TTS lỗi ở mọi câu — không tạo được file mp3.")

        def _assemble() -> float:
            track = AudioSegment.silent(duration=300)
            for cue, path in zip(cues, files):
                if path is None:
                    continue
                track += trim_silence(AudioSegment.from_file(path))
                track += AudioSegment.silent(duration=cue.pause_after_ms)
            track += AudioSegment.silent(duration=500)
            tmp = out_path + ".part.mp3"
            track.export(tmp, format="mp3", bitrate="128k")
            os.replace(tmp, out_path)
            return len(track) / 1000.0

        duration_s = await asyncio.get_running_loop().run_in_executor(None, _assemble)
        return {"failed": failed, "duration_s": round(duration_s, 1), "total": total}
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)
