"""Build audiobook exports from the stored narration cues."""

from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import tempfile
import textwrap
import wave
from pathlib import Path

import numpy as np
import soundfile as sf
from PIL import Image, ImageDraw, ImageFont, ImageOps

from app.sketchnote_video import SketchVideoError, find_font, resolve_ffmpeg


COVER_SIZE = (1280, 720)
COVER_BACKGROUND = (19, 28, 39)
MAX_COVER_PIXELS = 24_000_000
SAMPLE_RATE = 24_000
SAMPLE_WIDTH = 2
EDGE_PADDING_FRAMES = SAMPLE_RATE * 50 // 1000
QUIET_LEVEL = 32  # Approximately -60 dBFS in signed 16-bit PCM.
PROJECT_ROOT = Path(__file__).resolve().parents[1]


class MissingMediaToolError(RuntimeError):
    """An export executable is unavailable in the project or PATH."""


def normalize_cover(data: bytes, out_path: Path) -> None:
    """Decode a supported upload, preserve its aspect ratio and save a PNG."""
    try:
        with Image.open(io.BytesIO(data)) as source:
            if source.format not in {"PNG", "JPEG"}:
                raise ValueError("Ảnh bìa phải ở định dạng PNG hoặc JPEG.")
            if source.width * source.height > MAX_COVER_PIXELS:
                raise ValueError("Ảnh bìa vượt quá giới hạn 24 megapixel.")
            source.verify()
        with Image.open(io.BytesIO(data)) as source:
            oriented = ImageOps.exif_transpose(source).convert("RGBA")
            scale = min(COVER_SIZE[0] / oriented.width, COVER_SIZE[1] / oriented.height)
            new_size = (max(1, round(oriented.width * scale)), max(1, round(oriented.height * scale)))
            oriented = oriented.resize(new_size, Image.Resampling.LANCZOS)
            cover = Image.new("RGB", COVER_SIZE, COVER_BACKGROUND)
            x = (cover.width - oriented.width) // 2
            y = (cover.height - oriented.height) // 2
            cover.paste(oriented, (x, y), oriented)
    except (OSError, SyntaxError, Image.DecompressionBombError) as exc:
        raise ValueError("Không đọc được ảnh bìa PNG hoặc JPEG.") from exc
    cover.save(out_path, format="PNG")


def _default_cover(title: str, path: Path) -> None:
    cover = Image.new("RGB", COVER_SIZE, COVER_BACKGROUND)
    draw = ImageDraw.Draw(cover)
    font_path = find_font(True)
    title = " ".join(title.split()) or "Sách nói"
    for font_size in range(70, 14, -4):
        font = ImageFont.truetype(font_path, font_size)
        lines = textwrap.wrap(title, width=round(38 * 70 / font_size))
        title_text = "\n".join(lines)
        left, top, right, bottom = draw.multiline_textbbox((0, 0), title_text, font=font, spacing=17)
        if right - left <= 1040 and bottom - top <= 470:
            break
    x = (cover.width - (right - left)) // 2 - left
    y = (cover.height - (bottom - top)) // 2 - top
    draw.multiline_text((x, y), title_text, fill="#f1e7d5", font=font, spacing=17, align="center")
    cover.save(path, format="PNG")


def validate_audio(path: Path) -> bool:
    """Accept a decodable nonempty WAV with at least some finite, audible samples."""
    try:
        with path.open("rb") as source:
            header = source.read(12)
            if header[:4] not in {b"RIFF", b"RIFX"} or header[8:12] != b"WAVE":
                return False
            byteorder = "little" if header[:4] == b"RIFF" else "big"
            # libsndfile can silently shorten a cue to the available bytes after a partial write.
            if int.from_bytes(header[4:8], byteorder) + 8 > os.fstat(source.fileno()).st_size:
                return False
            source.seek(0)
            with sf.SoundFile(source) as audio:
                positive_signal = False
                frames_read = 0
                for block in audio.blocks(blocksize=65536, dtype="float32"):
                    if not np.isfinite(block).all():
                        return False
                    positive_signal |= bool(np.any(np.abs(block) >= 1 / 32768))
                    frames_read += len(block)
                return positive_signal and frames_read == audio.frames
    except (OSError, RuntimeError, ValueError):
        return False


def _resolve_binary(name: str) -> str:
    if name == "ffmpeg":
        try:
            return resolve_ffmpeg()
        except SketchVideoError as exc:
            raise MissingMediaToolError("Không tìm thấy FFmpeg trong thư mục dự án hoặc PATH.") from exc
    for local_name in (f"{name}.exe", name):
        candidate = PROJECT_ROOT / local_name
        if candidate.is_file():
            return str(candidate)
    found = shutil.which(name)
    if not found:
        raise MissingMediaToolError("Không tìm thấy FFprobe trong thư mục dự án hoặc PATH.")
    return found


def _run(executable: str, args: list[str]) -> bytes:
    result = subprocess.run([executable, *args], stdin=subprocess.DEVNULL, capture_output=True)
    if result.returncode:
        detail = result.stderr.decode("utf-8", errors="replace").strip()
        name = "FFprobe" if Path(executable).stem.lower() == "ffprobe" else "FFmpeg"
        raise RuntimeError(f"{name} không xử lý được âm thanh hoặc video. {detail[-800:]}")
    return result.stdout


def _probe(ffprobe: str, path: Path) -> dict:
    output = _run(ffprobe, ["-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)])
    return json.loads(output)


def _normalize_cue(ffmpeg: str, path: Path) -> bytes:
    raw = _run(ffmpeg, [
        "-v", "error", "-xerror", "-i", str(path), "-map", "0:a:0", "-ac", "1",
        "-ar", str(SAMPLE_RATE), "-c:a", "pcm_s16le", "-f", "s16le", "pipe:1",
    ])
    samples = np.frombuffer(raw, dtype="<i2")
    voiced = np.flatnonzero((samples >= QUIET_LEVEL) | (samples <= -QUIET_LEVEL))
    if not voiced.size:
        if not np.any(samples):
            raise RuntimeError(f"Đoạn đọc {path.stem} bị im lặng hoặc rỗng.")
        return raw
    first = max(0, int(voiced[0]) - EDGE_PADDING_FRAMES)
    last = int(voiced[-1]) + EDGE_PADDING_FRAMES + 1
    return raw[first * SAMPLE_WIDTH:last * SAMPLE_WIDTH]


def _timestamp(milliseconds: int) -> str:
    seconds, millis = divmod(milliseconds, 1000)
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02}:{minutes:02}:{seconds:02}.{millis:03}"


def _caption_blocks(text: str, start_frame: int, end_frame: int) -> list[str]:
    lines = textwrap.wrap(" ".join(text.split()), width=42, break_on_hyphens=False)
    blocks = ["\n".join(lines[index:index + 2]) for index in range(0, len(lines), 2)]
    total = sum(len(block) for block in blocks)
    start_ms = round(start_frame * 1000 / SAMPLE_RATE)
    end_ms = round(end_frame * 1000 / SAMPLE_RATE)
    position = 0
    entries = []
    for block in blocks:
        position += len(block)
        stop_ms = round((start_frame + (end_frame - start_frame) * position / total) * 1000 / SAMPLE_RATE)
        if stop_ms > start_ms:
            payload = block.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            entries.append(f"{_timestamp(start_ms)} --> {_timestamp(min(end_ms, stop_ms))}\n{payload}\n\n")
        start_ms = stop_ms
    return entries


def _join_narration(ffmpeg: str, job_dir: Path, cues: list[dict], staging: Path) -> int:
    frames = 0
    with wave.open(str(staging / "narration.wav"), "wb") as audio, (
        staging / "captions.vtt"
    ).open("w", encoding="utf-8", newline="\n") as captions:
        audio.setparams((1, SAMPLE_WIDTH, SAMPLE_RATE, 0, "NONE", "not compressed"))
        captions.write("WEBVTT\n\n")
        for index, cue in enumerate(cues):
            pcm = _normalize_cue(ffmpeg, job_dir / "cues" / f"{index:05d}.wav")
            audio.writeframesraw(pcm)
            end = frames + len(pcm) // SAMPLE_WIDTH
            captions.writelines(_caption_blocks(cue["text"], frames, end))
            pause_frames = round(cue["pause_after_ms"] * SAMPLE_RATE / 1000)
            audio.writeframesraw(b"\0" * (pause_frames * SAMPLE_WIDTH))
            frames = end + pause_frames
    return frames


def render_media(job_dir: Path, cues: list[dict], title: str, cover_path: Path | None) -> None:
    """Render and validate the three exports. Call from the job worker thread."""
    if not cues:
        raise ValueError("Không có đoạn đọc để dựng video.")
    ffmpeg = _resolve_binary("ffmpeg")
    ffprobe = _resolve_binary("ffprobe")
    with tempfile.TemporaryDirectory(prefix=".render-", dir=job_dir) as work:
        staging = Path(work)
        frames = _join_narration(ffmpeg, job_dir, cues, staging)
        if cover_path is None:
            cover_path = staging / "cover.png"
            _default_cover(title, cover_path)
        narration = str(staging / "narration.wav")
        mp3 = staging / "audio.mp3"
        mp4 = staging / "video.mp4"
        duration = frames / SAMPLE_RATE
        _run(ffmpeg, ["-v", "error", "-i", narration, "-c:a", "libmp3lame", "-q:a", "3", str(mp3)])
        _run(ffmpeg, [
            "-v", "error", "-loop", "1", "-framerate", "25", "-i", str(cover_path), "-i", narration,
            "-t", f"{duration:.9f}", "-c:v", "libx264", "-preset", "veryfast", "-tune", "stillimage",
            "-pix_fmt", "yuv420p", "-c:a", "aac", "-movflags", "+faststart", str(mp4),
        ])
        for path, expected_types in ((mp3, {"audio"}), (mp4, {"video", "audio"})):
            metadata = _probe(ffprobe, path)
            streams = {stream["codec_type"] for stream in metadata.get("streams", [])}
            media_duration = float(metadata.get("format", {}).get("duration", 0))
            if streams != expected_types or media_duration <= 0 or abs(media_duration - duration) > 0.25:
                raise RuntimeError(f"Tệp {path.name} thiếu track hoặc không khớp thời lượng lời đọc.")
        for path in (mp3, mp4, staging / "captions.vtt"):
            path.replace(job_dir / path.name)
