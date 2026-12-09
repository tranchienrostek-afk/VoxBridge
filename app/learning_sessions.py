"""IBM Learning Sessions (podcast AI cua Skills Network) -> loi thoai [n] + link mp3.

Gap 2026-10-22: `learning-sessions.skills.network/view?shareId=<id>` la SPA rong
(`<div id="root">`), chu va audio lay tu API cong khai, KHONG can dang nhap:

    GET https://podcasts.skills.network/api/learning-sessions/sessions/share/<shareId>

(API_ORIGIN trong /env-config.js; duong dan `/api/learning-sessions` trong bundle.)
JSON tra ve:
- `title`, `personas[]` (id -> name: nguoi dan + chuyen gia);
- `phases[].segments[].script.translations.<lang>.text` = tung luot noi;
- `assets.translations.<lang>.mp3Url` = ca podcast da ghep (link S3 ky san,
  het han sau ~7h — chi dung ngay, khong luu lai).
Do co san ~21 ngon ngu nhung KHONG co tieng Viet (bai thu: 4:43, 23 luot noi).
"""
from __future__ import annotations

import json
import re
from typing import Callable, Optional
from urllib.parse import parse_qs, urlparse

from app.coursera_reading import ReadingLine, ReadingMedia

API_BASE = "https://podcasts.skills.network/api/learning-sessions/sessions/share/"
_HOST = "learning-sessions.skills.network"
_SHARE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{4,64}$")
_WS_RE = re.compile(r"\s+")
_FILENAME_BAD_RE = re.compile(r'[\\/:*?"<>|%]+')


class LearningSessionError(Exception):
    pass


def parse_share_id(url: str) -> Optional[str]:
    parsed = urlparse((url or "").strip())
    if (parsed.hostname or "").lower() != _HOST:
        return None
    share_id = (parse_qs(parsed.query).get("shareId") or [""])[0].strip()
    return share_id if _SHARE_ID_RE.match(share_id) else None


def _clean(text: str) -> str:
    return _WS_RE.sub(" ", text or "").strip()


def session_lines(data: dict, lang: str = "en") -> tuple:
    names = {p.get("id"): _clean(p.get("name") or "") for p in data.get("personas") or []}
    phases = data.get("phases") or []
    lines: list[ReadingLine] = []
    for phase in phases:
        if len(phases) > 1 and _clean(phase.get("title") or ""):
            lines.append(ReadingLine(text=_clean(phase["title"]), kind="heading"))
        for segment in phase.get("segments") or []:
            script = segment.get("script") or {}
            text = _clean(((script.get("translations") or {}).get(lang) or {}).get("text") or "")
            if not text:
                continue
            speaker = names.get(script.get("persona"))
            lines.append(ReadingLine(text=f"{speaker}: {text}" if speaker else text, kind="para"))
    return tuple(lines)


def session_media(data: dict, lang: str = "en") -> tuple:
    asset = ((data.get("assets") or {}).get("translations") or {}).get(lang) or {}
    url = asset.get("mp3Url")
    if not url:
        return ()
    stem = _FILENAME_BAD_RE.sub("", _clean(data.get("title") or "")) or "podcast"
    return (ReadingMedia(name=f"{stem[:80]}_{lang}.mp3", extension="mp3", type_name="audio", url=url),)


def fetch_session(share_id: str, fetch_text: Callable[[str], str]) -> dict:
    try:
        data = json.loads(fetch_text(API_BASE + share_id))
    except json.JSONDecodeError as exc:
        raise LearningSessionError(f"API Learning Sessions trả về dữ liệu lạ: {exc}") from exc
    if not isinstance(data, dict) or not data.get("phases"):
        raise LearningSessionError("Không tìm thấy buổi học này (shareId sai hoặc đã tắt chia sẻ).")
    return data
