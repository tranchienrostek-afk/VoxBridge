"""Bo giai Coursera: URL bai giang -> MP4 / audio / phu de truc tiep.

Coursera la SPA: trang `/learn/<course>/lecture/<itemId>/<slug>` KHONG nhung
URL video vao HTML, nen extractor generic cua yt-dlp khong tim thay gi (va
voi khach chua ghi danh trang con tra thang HTTP 404). Video nam sau hai lan
goi API noi bo:

  1. /api/onDemandCourseMaterials.v2/?q=slug&slug=<course>  -> courseId + ten bai
  2. /api/onDemandLectureVideos.v1/<courseId>~<itemId>      -> sources + phu de

Ket qua tra ve MP4 truc tiep tren CloudFront (240p..1080p), mot nguon audio
MP3 rieng, va phu de chinh thuc nhieu ngon ngu dang WebVTT. Phu de nay quan
trong: pipeline chi chay Whisper khi `download_subtitles_only()` tra ve None,
nen lay duoc VTT tu nguon la bo han buoc phien am.

Cung khuon voi `_download_udemy_caption_from_api_sync` trong downloader.py:
goi API bang urllib o worker thread, khong dung yt-dlp cho buoc giai.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from http.cookiejar import MozillaCookieJar
from typing import Optional

from app.sources import parse_coursera_lecture

COURSERA_BASE = "https://www.coursera.org"

DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"
)

# Chieu cao toi da mac dinh - bam theo cac profile khac trong repo (720p).
DEFAULT_MAX_HEIGHT = 720

_TIMEOUT = 30

_RES_RE = re.compile(r"(\d+)\s*p", re.IGNORECASE)
# Ngoai ky tu cam cua Windows, chan luon '%': stem nay duoc nhet vao template
# `-o` cua yt-dlp, noi '%' la ky tu dieu khien va se lam hong ten file dau ra.
_UNSAFE_FILENAME_RE = re.compile(r'[<>:"/\\|?*%\x00-\x1f]')


class CourseraError(RuntimeError):
    """Khong giai duoc bai giang Coursera."""


@dataclass(frozen=True)
class CourseraLecture:
    course_slug: str
    item_id: str
    course_id: str
    title: str
    mp4_by_resolution: dict = field(default_factory=dict)
    audio_url: Optional[str] = None
    hls_url: Optional[str] = None
    dash_url: Optional[str] = None
    # lang -> URL tuyet doi (API tra ve duong dan tuong doi, da ghep base san)
    subtitles_vtt: dict = field(default_factory=dict)

    @property
    def safe_stem(self) -> str:
        return safe_filename_stem(self.title or self.item_id)


def safe_filename_stem(name: str, limit: int = 80) -> str:
    stem = _UNSAFE_FILENAME_RE.sub("_", (name or "").strip()).strip(". ")
    return stem[:limit] or "coursera_lecture"


def _max_height() -> int:
    raw = os.environ.get("COURSERA_MAX_HEIGHT", "").strip()
    if raw.isdigit() and int(raw) > 0:
        return int(raw)
    return DEFAULT_MAX_HEIGHT


def _sub_lang_priority() -> list:
    raw = os.environ.get("COURSERA_SUB_LANGS", "").strip()
    langs = [x.strip() for x in raw.split(",") if x.strip()] if raw else []
    return langs or ["en"]


def _build_opener(cookies_file: Optional[str] = None):
    """Cookie la TUY CHON: khoa hoc cho hoc thu (audit) tra du du lieu cho
    khach an danh. Khoa tra phi thuan co the van can phien dang nhap, nen van
    chap nhan cookies.txt neu caller dua vao."""
    handlers = []
    if cookies_file and os.path.exists(cookies_file):
        jar = MozillaCookieJar()
        try:
            jar.load(cookies_file, ignore_discard=True, ignore_expires=True)
            handlers.append(urllib.request.HTTPCookieProcessor(jar))
        except Exception:
            # Cookie hong khong duoc lam chet ca buoc giai - thu lai an danh.
            pass
    return urllib.request.build_opener(*handlers)


def _get_bytes(
    url: str,
    cookies_file: Optional[str] = None,
    user_agent: Optional[str] = None,
    accept: str = "application/json, text/plain, */*",
) -> bytes:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": user_agent or DEFAULT_USER_AGENT,
            "Accept": accept,
        },
    )
    opener = _build_opener(cookies_file)
    try:
        with opener.open(req, timeout=_TIMEOUT) as resp:
            return resp.read()
    except urllib.error.HTTPError as e:
        detail = ""
        try:
            detail = e.read()[:200].decode("utf-8", "replace")
        except Exception:
            pass
        raise CourseraError("HTTP %s khi goi Coursera API: %s" % (e.code, detail)) from e
    except urllib.error.URLError as e:
        raise CourseraError("Khong ket noi duoc Coursera: %s" % (e.reason,)) from e


def _get_json(url: str, cookies_file=None, user_agent=None) -> dict:
    raw = _get_bytes(url, cookies_file, user_agent)
    try:
        return json.loads(raw)
    except json.JSONDecodeError as e:
        raise CourseraError("Coursera API tra ve du lieu khong phai JSON: %s" % (e,)) from e


def _absolute(path_or_url: str) -> str:
    if not path_or_url:
        return ""
    if path_or_url.startswith(("http://", "https://")):
        return path_or_url
    return COURSERA_BASE + ("" if path_or_url.startswith("/") else "/") + path_or_url


def resolve_lecture_sync(
    url: str,
    cookies_file: Optional[str] = None,
    user_agent: Optional[str] = None,
) -> Optional[CourseraLecture]:
    """Giai URL bai giang Coursera thanh cac URL media truc tiep.

    Tra ve None khi URL khong phai dang bai giang; nem CourseraError khi API
    tu choi (vd khoa tra phi ma khong co cookie hop le)."""
    parsed = parse_coursera_lecture(url)
    if not parsed:
        return None
    course_slug, item_id = parsed

    materials = _get_json(
        COURSERA_BASE
        + "/api/onDemandCourseMaterials.v2/?q=slug&slug="
        + course_slug
        + "&includes=items"
        + "&fields=onDemandCourseMaterialItems.v2(name,slug,contentSummary)",
        cookies_file,
        user_agent,
    )
    elements = materials.get("elements") or []
    if not elements or not elements[0].get("id"):
        raise CourseraError("Khong tim thay courseId cho khoa '%s'" % (course_slug,))
    course_id = elements[0]["id"]

    title = item_id
    linked_items = (materials.get("linked") or {}).get("onDemandCourseMaterialItems.v2") or []
    for item in linked_items:
        if item.get("id") == item_id:
            title = item.get("name") or item_id
            break

    payload = _get_json(
        COURSERA_BASE
        + "/api/onDemandLectureVideos.v1/"
        + course_id
        + "~"
        + item_id
        + "?includes=video&fields=onDemandVideos.v1(sources,subtitles,subtitlesVtt)",
        cookies_file,
        user_agent,
    )
    videos = (payload.get("linked") or {}).get("onDemandVideos.v1") or []
    if not videos:
        raise CourseraError(
            "Bai '%s' khong co du lieu video (co the la bai doc hoac quiz)" % (item_id,)
        )
    video = videos[0]
    sources = video.get("sources") or {}

    mp4_by_resolution = {}
    for res_key, entry in (sources.get("byResolution") or {}).items():
        mp4 = (entry or {}).get("mp4VideoUrl")
        if mp4:
            mp4_by_resolution[str(res_key)] = mp4

    audio_url = None
    audio_entries = sources.get("audio") or []
    if isinstance(audio_entries, dict):
        audio_entries = list(audio_entries.values())
    for entry in audio_entries:
        candidate = entry.get("url") if isinstance(entry, dict) else None
        if candidate:
            audio_url = candidate
            break

    playlists = sources.get("playlists") or {}

    subtitles_vtt = {}
    for lang, path in (video.get("subtitlesVtt") or {}).items():
        if path:
            subtitles_vtt[str(lang)] = _absolute(str(path))

    return CourseraLecture(
        course_slug=course_slug,
        item_id=item_id,
        course_id=course_id,
        title=title,
        mp4_by_resolution=mp4_by_resolution,
        audio_url=audio_url,
        hls_url=playlists.get("hls"),
        dash_url=playlists.get("mpeg-dash"),
        subtitles_vtt=subtitles_vtt,
    )


async def resolve_lecture(
    url: str,
    cookies_file: Optional[str] = None,
    user_agent: Optional[str] = None,
) -> Optional[CourseraLecture]:
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(
        None, lambda: resolve_lecture_sync(url, cookies_file, user_agent)
    )


def pick_mp4_url(lecture: CourseraLecture, max_height: Optional[int] = None) -> Optional[str]:
    """Ban cao nhat con <= max_height; neu moi ban deu vuot thi lay ban thap nhat."""
    if not lecture.mp4_by_resolution:
        return None
    ceiling = max_height if max_height is not None else _max_height()

    ranked = []
    for res_key, mp4 in lecture.mp4_by_resolution.items():
        m = _RES_RE.search(res_key)
        ranked.append((int(m.group(1)) if m else 0, mp4))
    ranked.sort(key=lambda x: x[0])

    eligible = [item for item in ranked if item[0] <= ceiling]
    return (eligible[-1] if eligible else ranked[0])[1]


def pick_subtitle_url(lecture: CourseraLecture, langs: Optional[list] = None):
    """Tra ve (lang, url) theo thu tu uu tien; khop ca bien the vung (en-US)."""
    available = lecture.subtitles_vtt
    if not available:
        return None, None
    for want in (langs or _sub_lang_priority()):
        if want in available:
            return want, available[want]
        prefix = want.split("-")[0].lower()
        for lang in available:
            if lang.lower().split("-")[0] == prefix:
                return lang, available[lang]
    return None, None


def download_subtitle_sync(
    lecture: CourseraLecture,
    output_dir: str,
    langs: Optional[list] = None,
    cookies_file: Optional[str] = None,
    user_agent: Optional[str] = None,
) -> Optional[str]:
    lang, sub_url = pick_subtitle_url(lecture, langs)
    if not sub_url:
        return None
    body = _get_bytes(sub_url, cookies_file, user_agent, accept="text/vtt, */*")
    if b"-->" not in body:
        # File rong hoac trang loi: coi nhu khong co phu de de pipeline roi ve Whisper.
        return None
    os.makedirs(output_dir, exist_ok=True)
    dest = os.path.join(
        output_dir, "%s [%s].%s.vtt" % (lecture.safe_stem, lecture.item_id, lang)
    )
    with open(dest, "wb") as f:
        f.write(body)
    return dest


async def download_subtitle(
    lecture: CourseraLecture,
    output_dir: str,
    langs: Optional[list] = None,
    cookies_file: Optional[str] = None,
    user_agent: Optional[str] = None,
) -> Optional[str]:
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(
        None,
        lambda: download_subtitle_sync(lecture, output_dir, langs, cookies_file, user_agent),
    )
