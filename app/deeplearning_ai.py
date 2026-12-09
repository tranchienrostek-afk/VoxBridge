"""DeepLearning.AI (`learn.deeplearning.ai/courses/<course>/lesson/<id>/<slug>`) -> media + phu de.

Kiem tra that (2026-10-16, bai evaluating-ai-agents/sqkza): trang la Next.js,
HTML tra ve cho khach AN DANH da nhung san `__NEXT_DATA__` voi query tRPC
`getLessonVideo`:
- `mp4Url` / `srcSet[0].src` = HLS master (1080/720/360p, tieng tron trong luong hinh),
- `mp4360pUrl` = MP4 360p truc tiep (nho, dung cho nhanh chi-lay-tieng),
- `subtitle` / `tracks` = phu de VTT chinh thuc (tieng Anh).
Ca ba tai duoc khong can dang nhap (HTTP 206). yt-dlp khong co extractor rieng,
nen giong Coursera: giai URL truc tiep o day roi moi giao cho yt-dlp
(`app/downloader.py`, nhanh `profile.name == "deeplearning_ai"`), va phu de
chinh thuc giup bo qua han buoc Whisper.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
from dataclasses import dataclass, field
from typing import Optional
from urllib.parse import quote, urlparse

from app.coursera import CourseraError, _get_bytes, safe_filename_stem

DLAI_HOST = "learn.deeplearning.ai"
_LESSON_RE = re.compile(r"^/courses/([^/?#]+)/lesson/([^/?#]+)(?:/([^/?#]+))?")
_COURSE_RE = re.compile(r"^/courses/([^/?#]+)")
# Loai bai co video giang (lab = video_notebook van co video); quiz/notebook/doc thi khong.
_VIDEO_LESSON_TYPES = {"video", "video_notebook"}
# encodeURIComponent cua JS de nguyen cac ky tu nay — trang DLAI dung dung quy tac do.
_SLUG_SAFE = "-_.!~*'()"
_NEXT_DATA_RE = re.compile(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', re.S)
_HTML_ACCEPT = "text/html,application/xhtml+xml;q=0.9,*/*;q=0.5"


class DeepLearningAIError(CourseraError):
    """Khong giai duoc bai hoc DeepLearning.AI (ke thua de dung chung _get_bytes)."""


@dataclass(frozen=True)
class DlaiLesson:
    course_slug: str
    lesson_id: str
    title: str
    course_title: str = ""
    hls_url: Optional[str] = None
    mp4_360_url: Optional[str] = None
    subtitles_vtt: dict = field(default_factory=dict)  # lang -> URL

    @property
    def safe_stem(self) -> str:
        return safe_filename_stem(self.title or self.lesson_id)

    @property
    def item_id(self) -> str:  # cung ten truong voi CourseraLecture cho template -o
        return self.lesson_id


def is_deeplearning_ai_url(url: str) -> bool:
    try:
        host = (urlparse((url or "").strip()).hostname or "").lower()
    except ValueError:
        return False
    return host == "deeplearning.ai" or host.endswith(".deeplearning.ai")


def parse_lesson_url(url: str) -> Optional[tuple[str, str]]:
    """(course_slug, lesson_id) cho URL bai hoc; None neu khong phai."""
    if not is_deeplearning_ai_url(url):
        return None
    match = _LESSON_RE.match(urlparse(url.strip()).path or "")
    return (match.group(1), match.group(2)) if match else None


def extract_deeplearning_ai_id(url: str) -> Optional[str]:
    parsed = parse_lesson_url(url)
    return f"{parsed[0]}_{parsed[1]}" if parsed else None


def normalize_lesson_url(url: str) -> str:
    """Bo query/fragment, giu slug bai neu co — cung dang voi extension."""
    parsed = urlparse(url.strip())
    match = _LESSON_RE.match(parsed.path or "")
    if not match:
        return url.strip()
    path = f"/courses/{match.group(1)}/lesson/{match.group(2)}"
    if match.group(3):
        path += f"/{match.group(3)}"
    return f"https://{DLAI_HOST}{path}"


def _queries(next_data: dict) -> list:
    try:
        return next_data["props"]["pageProps"]["trpcState"]["json"]["queries"] or []
    except (KeyError, TypeError):
        return []


def _query_data(next_data: dict, name: str) -> Optional[dict]:
    for query in _queries(next_data):
        key = query.get("queryKey") or []
        if key and isinstance(key[0], list) and name in key[0]:
            data = (query.get("state") or {}).get("data")
            return data if isinstance(data, dict) else None
    return None


def parse_lesson_page(html: str, course_slug: str, lesson_id: str) -> DlaiLesson:
    """HTML trang bai hoc -> DlaiLesson. Thuan, khong mang."""
    match = _NEXT_DATA_RE.search(html or "")
    if not match:
        raise DeepLearningAIError("Trang không có dữ liệu bài học (__NEXT_DATA__) — DeepLearning.AI đổi giao diện?")
    try:
        next_data = json.loads(match.group(1))
    except json.JSONDecodeError as exc:
        raise DeepLearningAIError(f"__NEXT_DATA__ hỏng: {exc}") from exc

    course = _query_data(next_data, "getCourseBySlug") or {}
    lesson_meta = (course.get("lessons") or {}).get(lesson_id) or {}
    title = str(lesson_meta.get("name") or lesson_id)
    video = (_query_data(next_data, "getLessonVideo") or {}).get("video") or {}
    if not video:
        kind = lesson_meta.get("type") or "?"
        raise DeepLearningAIError(f"Bài '{title}' không có video (loại bài: {kind}).")

    src_set = [s.get("src") for s in video.get("srcSet") or [] if isinstance(s, dict) and s.get("src")]
    hls_url = next((u for u in [video.get("mp4Url"), *src_set] if u and ".m3u8" in u), None)
    mp4_360 = video.get("mp4360pUrl") or None

    subtitles: dict[str, str] = {}
    for track in video.get("tracks") or []:
        if isinstance(track, dict) and track.get("src") and track.get("kind", "subtitles") in ("subtitles", "captions"):
            subtitles.setdefault(str(track.get("srcLang") or "en"), track["src"])
    raw_subtitle = video.get("subtitle") or {}
    if isinstance(raw_subtitle, str):  # trang that tra chuoi JSON long ben trong
        try:
            raw_subtitle = json.loads(raw_subtitle)
        except json.JSONDecodeError:
            raw_subtitle = {}
    for lang, info in (raw_subtitle if isinstance(raw_subtitle, dict) else {}).items():
        if isinstance(info, dict) and info.get("URI"):
            subtitles.setdefault(str(lang), info["URI"])

    return DlaiLesson(
        course_slug=course_slug,
        lesson_id=lesson_id,
        title=title,
        course_title=str(course.get("name") or ""),
        hls_url=hls_url,
        mp4_360_url=mp4_360,
        subtitles_vtt=subtitles,
    )


def resolve_lesson_sync(url: str, cookies_file=None, user_agent=None) -> Optional[DlaiLesson]:
    parsed = parse_lesson_url(url)
    if not parsed:
        return None
    try:
        html = _get_bytes(normalize_lesson_url(url), cookies_file, user_agent, accept=_HTML_ACCEPT)
    except CourseraError as exc:  # _get_bytes dung chung voi Coursera: doi thong diep cho dung nguon
        raise DeepLearningAIError(str(exc).replace("Coursera API", "DeepLearning.AI").replace("Coursera", "DeepLearning.AI")) from exc
    return parse_lesson_page(html.decode("utf-8", "replace"), *parsed)


async def resolve_lesson(url: str, cookies_file=None, user_agent=None) -> Optional[DlaiLesson]:
    return await asyncio.get_running_loop().run_in_executor(
        None, lambda: resolve_lesson_sync(url, cookies_file, user_agent)
    )


def pick_subtitle_url(lesson: DlaiLesson, langs: Optional[list] = None) -> tuple[Optional[str], Optional[str]]:
    """(lang, url): khop ma ngon ngu theo tien to ("en" khop "en-us"); mac dinh tieng Anh."""
    available = lesson.subtitles_vtt
    for want in (langs or ["en"]):
        prefix = want.split("-")[0].lower()
        for lang, sub_url in available.items():
            if lang.lower() == want.lower() or lang.lower().split("-")[0] == prefix:
                return lang, sub_url
    return None, None


def download_subtitle_sync(lesson: DlaiLesson, output_dir: str, langs: Optional[list] = None,
                           cookies_file=None, user_agent=None) -> Optional[str]:
    lang, sub_url = pick_subtitle_url(lesson, langs)
    if not sub_url:
        return None
    body = _get_bytes(sub_url, cookies_file, user_agent, accept="text/vtt, */*")
    if b"-->" not in body:
        return None  # trang loi / file rong -> pipeline roi ve Whisper
    os.makedirs(output_dir, exist_ok=True)
    short = lang.split("-")[0].lower()
    dest = os.path.join(output_dir, f"{lesson.safe_stem} [{lesson.lesson_id}].{short}.vtt")
    with open(dest, "wb") as fh:
        fh.write(body)
    return dest


async def download_subtitle(lesson: DlaiLesson, output_dir: str, langs: Optional[list] = None,
                            cookies_file=None, user_agent=None) -> Optional[str]:
    return await asyncio.get_running_loop().run_in_executor(
        None, lambda: download_subtitle_sync(lesson, output_dir, langs, cookies_file, user_agent)
    )


# --- Muc luc khoa (the "Dich theo danh sach video / module") -----------------
# Kiem tra that (2026-10-19): `getCourseBySlug` trong trang bai HOAC trang khoa
# (`/courses/<slug>`, an danh) co ca `lessons` (id -> ten, loai, thu tu) va
# `listing` (module -> danh sach id). Link bai thieu doan slug bi 404, nhung
# slug sai van 200 — van dung slug that de khop voi Lich su.


def lesson_slug(name: str) -> str:
    """Slug bai nhu trang DLAI tao: chu thuong, khoang trang -> '-', roi encodeURIComponent."""
    return quote((name or "").strip().lower().replace(" ", "-"), safe=_SLUG_SAFE) or "lesson"


def lesson_url(course_slug: str, lesson_id: str, name: str) -> str:
    return f"https://{DLAI_HOST}/courses/{course_slug}/lesson/{lesson_id}/{lesson_slug(name)}"


def parse_course_slug(url: str) -> Optional[str]:
    """Slug khoa tu link bai hoac link khoa (/courses/<slug>...)."""
    if not is_deeplearning_ai_url(url):
        return None
    match = _COURSE_RE.match(urlparse(url.strip()).path or "")
    return match.group(1) if match else None


def _load_next_data(html: str) -> dict:
    match = _NEXT_DATA_RE.search(html or "")
    if not match:
        raise DeepLearningAIError("Trang không có dữ liệu khóa học (__NEXT_DATA__) — DeepLearning.AI đổi giao diện?")
    try:
        return json.loads(match.group(1))
    except json.JSONDecodeError as exc:
        raise DeepLearningAIError(f"__NEXT_DATA__ hỏng: {exc}") from exc


def _outline_lecture(course_slug: str, lesson_id: str, meta: dict) -> Optional[dict]:
    if meta.get("type") not in _VIDEO_LESSON_TYPES or not meta.get("videoId"):
        return None
    if meta.get("accessControl") == "locked":
        return None  # khach an danh khong lay duoc media cua bai khoa
    title = str(meta.get("name") or lesson_id)
    seconds = meta.get("time")
    return {
        "item_id": lesson_id,
        "title": title,
        "url": lesson_url(course_slug, lesson_id, title),
        "duration_ms": int(seconds) * 1000 if isinstance(seconds, (int, float)) else None,
    }


def parse_course_outline(html: str) -> dict:
    """HTML trang bai/khoa -> cung dang voi `coursera.parse_course_outline`:
    {course_slug, course_id, course_title, modules:[{number, name, lessons:[{name, lectures}]}]}.

    DLAI khong co tang "lesson" giua module va bai, nen moi module co dung mot
    nhom mang ten module. Bai khong co trong `listing` (neu co) gom vao cuoi
    theo `index` de khong mat video nao. Ham thuan, khong mang."""
    course = _query_data(_load_next_data(html), "getCourseBySlug") or {}
    lessons = course.get("lessons") or {}
    course_slug = str(course.get("slug") or "")
    if not lessons or not course_slug:
        raise DeepLearningAIError("Trang không có mục lục khóa học.")
    course_title = str(course.get("name") or course_slug)

    listing = [m for m in course.get("listing") or [] if isinstance(m, dict)]
    groups: list[tuple[str, list[str]]] = []
    listed: set[str] = set()
    for number, module in enumerate(listing, start=1):
        keys = [str(entry.get("key")) for entry in module.get("content") or []
                if isinstance(entry, dict) and str(entry.get("key")) in lessons]
        listed.update(keys)
        # Khoa ngan chi co mot module khong ten ("Module 1") -> lay ten khoa cho de doc.
        fallback = course_title if len(listing) == 1 else (module.get("moduleLabel") or f"Module {number}")
        label = module.get("name") or fallback
        groups.append((str(label), keys))
    rest = sorted((k for k in lessons if k not in listed), key=lambda k: lessons[k].get("index") or 0)
    if rest:
        groups.append(("Bài khác" if groups else course_title, rest))

    modules = []
    for number, (name, keys) in enumerate(groups, start=1):
        lectures = [lec for key in keys if (lec := _outline_lecture(course_slug, key, lessons[key]))]
        lesson_groups = [{"name": name, "lectures": lectures}] if lectures else []
        modules.append({"number": number, "name": name, "lessons": lesson_groups})
    return {
        "course_slug": course_slug,
        "course_id": course.get("courseId"),
        "course_title": course_title,
        "modules": modules,
    }


def fetch_course_outline_sync(url: str, cookies_file=None, user_agent=None) -> dict:
    course_slug = parse_course_slug(url)
    if not course_slug:
        raise DeepLearningAIError("Không nhận ra khóa DeepLearning.AI từ link này (cần /courses/<khóa>/...).")
    page = normalize_lesson_url(url) if parse_lesson_url(url) else f"https://{DLAI_HOST}/courses/{course_slug}"
    try:
        html = _get_bytes(page, cookies_file, user_agent, accept=_HTML_ACCEPT)
    except CourseraError as exc:
        raise DeepLearningAIError(str(exc).replace("Coursera API", "DeepLearning.AI").replace("Coursera", "DeepLearning.AI")) from exc
    return parse_course_outline(html.decode("utf-8", "replace"))


async def fetch_course_outline(url: str, cookies_file=None, user_agent=None) -> dict:
    return await asyncio.get_running_loop().run_in_executor(
        None, lambda: fetch_course_outline_sync(url, cookies_file, user_agent)
    )
