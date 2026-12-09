"""Dựng bản video "hoàn thiện nhất" để đăng YouTube và upload nó.

Bản đăng = video đã lồng tiếng + phụ đề tiếng Việt cỡ nhỏ đốt cứng ở đáy.
KHÔNG bao giờ dùng video bài trình bày (slide), video ghép, hay bài kiểm tra —
nguồn hình luôn là video gốc (job live sync) hoặc ``_vi.mp4`` sạch (job video),
không phải ``_subbed.mp4`` (style phụ đề người dùng chọn có thể to/có hiệu ứng).

Phần này chỉ gồm logic thuần; upload ở ``youtube_external``, điều phối ở ``routes_youtube``.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from typing import Optional

from app.dub_helpers import SIDECHAIN_FILTER, parse_subtitle_file

WATCH_URL = "https://www.youtube.com/watch?v={video_id}"

# Phụ đề "nhỏ": chiều cao chữ ~3.6% khung hình (39px ở 1080p, 26px ở 720p) —
# nhỏ hơn mặc định 48px/1080p của burn-in thường, đủ đọc trên điện thoại.
SUBTITLE_FONT_RATIO = 0.036
SUBTITLE_MARGIN_V_RATIO = 0.035
SUBTITLE_MARGIN_H_RATIO = 0.08
MIN_FONT_PX = 16

PRIVACY_VALUES = ("private", "unlisted", "public")
DEFAULT_PRIVACY = "private"
EDUCATION_CATEGORY_ID = "27"
TITLE_MAX_CHARS = 100
DESCRIPTION_MAX_BYTES = 5000

_TAG_RE = re.compile(r"<[^>]+>|\{[^}]*\}")


class YouTubePublishError(RuntimeError):
    """Lỗi dựng/upload — thông điệp hiển thị được cho người dùng."""


@dataclass(frozen=True)
class Cue:
    start: float
    end: float
    text: str


# ─── Phụ đề ────────────────────────────────────────────────────────────────

def _clean_text(text: str) -> str:
    return " ".join(_TAG_RE.sub("", text or "").split())


def cues_from_srt(srt_path: str) -> list[Cue]:
    """Đọc ``.srt`` tiếng Việt do pipeline xuất (có thẻ ``<font color>``)."""
    cues = []
    for seg in parse_subtitle_file(srt_path):
        text = _clean_text(str(seg.get("text", "")))
        start, end = float(seg.get("start", 0.0)), float(seg.get("end", 0.0))
        if text and end > start:
            cues.append(Cue(start, end, text))
    return cues


def cues_from_manifest(manifest: dict) -> list[Cue]:
    """Cue tiếng Việt từ manifest live sync (chỉ đoạn đã có bản dịch)."""
    cues = []
    for seg in manifest.get("segments") or []:
        text = _clean_text(str(seg.get("translation") or ""))
        try:
            start, end = float(seg["start"]), float(seg["end"])
        except (KeyError, TypeError, ValueError):
            continue
        if text and end > start:
            cues.append(Cue(start, end, text))
    return cues


def _ass_time(seconds: float) -> str:
    cs = max(0, int(round(seconds * 100)))
    h, cs = divmod(cs, 360_000)
    m, cs = divmod(cs, 6_000)
    s, cs = divmod(cs, 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def _escape_ass(text: str) -> str:
    return text.replace("\\", "\\\\").replace("{", "(").replace("}", ")").replace("\n", " ")


def build_small_subtitle_ass(cues: list[Cue], width: int, height: int) -> str:
    """ASS một dòng tiếng Việt, chữ trắng viền đen, căn giữa đáy, cỡ nhỏ."""
    font = max(MIN_FONT_PX, round(height * SUBTITLE_FONT_RATIO))
    margin_v = round(height * SUBTITLE_MARGIN_V_RATIO)
    margin_h = round(width * SUBTITLE_MARGIN_H_RATIO)
    outline = max(1.0, round(font * 0.07, 1))
    lines = [
        "[Script Info]",
        "Title: Udemy Video Dubber - YouTube",
        "ScriptType: v4.00+",
        "WrapStyle: 0",
        f"PlayResX: {width}",
        f"PlayResY: {height}",
        "ScaledBorderAndShadow: yes",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, "
        "BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, "
        "BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        f"Style: Default,Arial,{font},&H00FFFFFF,&H000000FF,&H00000000,&H80000000,"
        f"0,0,0,0,100,100,0,0,1,{outline},0,2,{margin_h},{margin_h},{margin_v},1",
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    for cue in cues:
        lines.append(
            f"Dialogue: 0,{_ass_time(cue.start)},{_ass_time(cue.end)},Default,,0,0,0,,"
            f"{_escape_ass(cue.text)}"
        )
    return "\n".join(lines) + "\n"


# ─── Lệnh ffmpeg ───────────────────────────────────────────────────────────
# ffmpeg chạy với cwd = thư mục chứa file .ass và gọi tên file tương đối,
# để tránh hoàn toàn chuyện escape "C:" / dấu cách trong filtergraph.

_VIDEO_ENCODE = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p"]


def build_render_command_from_dubbed(
    ffmpeg_exe: str, dubbed_video: str, ass_name: str, output_path: str,
) -> list[str]:
    """Job video: ``_vi.mp4`` đã có tiếng Việt → chỉ đốt phụ đề, giữ nguyên audio."""
    return [
        ffmpeg_exe, "-y", "-i", dubbed_video,
        "-vf", f"ass={ass_name}",
        "-map", "0:v:0", "-map", "0:a:0",
        *_VIDEO_ENCODE,
        "-c:a", "copy",
        "-movflags", "+faststart",
        output_path,
    ]


def build_render_command_from_live_sync(
    ffmpeg_exe: str, source_video: str, vi_audio: str, ass_name: str, output_path: str,
) -> list[str]:
    """Job live sync: video gốc + giọng Việt, trộn ducking giống pipeline chính."""
    graph = f"{SIDECHAIN_FILTER};[0:v]ass={ass_name}[v]"
    return [
        ffmpeg_exe, "-y", "-i", source_video, "-i", vi_audio,
        "-filter_complex", graph,
        "-map", "[v]", "-map", "[a]",
        *_VIDEO_ENCODE,
        "-c:a", "aac", "-b:a", "192k",
        "-movflags", "+faststart",
        output_path,
    ]


# ─── Metadata ──────────────────────────────────────────────────────────────

def title_from_filename(filename: str) -> str:
    """``Bài giảng X [abc123]_vi.mp4`` → ``Bài giảng X``."""
    stem = os.path.splitext(os.path.basename(filename or ""))[0]
    stem = re.sub(r"_(vi|youtube|subbed)$", "", stem)
    stem = re.sub(r"\s*\[[^\]]+\]\s*$", "", stem)
    stem = re.sub(r"^[0-9a-f]{8}_", "", stem)  # tiền tố uuid của file tải lên
    return stem.replace("_", " ").strip()


def normalize_privacy(value: Optional[str]) -> str:
    value = (value or os.environ.get("YOUTUBE_DEFAULT_PRIVACY", "") or DEFAULT_PRIVACY).strip().lower()
    return value if value in PRIVACY_VALUES else DEFAULT_PRIVACY


def build_video_metadata(
    title: str, source_url: Optional[str] = None, description: Optional[str] = None,
    privacy: Optional[str] = None,
) -> dict:
    # YouTube từ chối tiêu đề/mô tả chứa "<" hoặc ">".
    clean_title = re.sub(r"[<>]", "", title or "").strip()
    clean_title = f"[Lồng tiếng Việt] {clean_title}" if clean_title else "Video lồng tiếng Việt"
    clean_title = clean_title[:TITLE_MAX_CHARS].rstrip()

    if description is None:
        description = "Video được lồng tiếng Việt tự động, kèm phụ đề tiếng Việt."
        if source_url:
            description += f"\nNguồn gốc: {source_url}"
    clean_desc = re.sub(r"[<>]", "", description)
    clean_desc = clean_desc.encode("utf-8")[:DESCRIPTION_MAX_BYTES].decode("utf-8", "ignore")

    return {
        "snippet": {
            "title": clean_title,
            "description": clean_desc,
            "categoryId": EDUCATION_CATEGORY_ID,
            "defaultLanguage": "vi",
            "defaultAudioLanguage": "vi",
        },
        "status": {
            "privacyStatus": normalize_privacy(privacy),
            "selfDeclaredMadeForKids": False,
        },
    }


def write_render_meta(path: str, meta: dict) -> None:
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(meta, fh, ensure_ascii=False, indent=2)


def read_render_meta(path: str) -> Optional[dict]:
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else None
    except (OSError, json.JSONDecodeError):
        return None
