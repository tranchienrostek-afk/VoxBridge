"""DeepLearning.AI (app/deeplearning_ai.py) — giai trang bai hoc thanh HLS/MP4 + phu de VTT.

Khong goi mang that: __NEXT_DATA__ mau duoi day rut gon tu trang that
learn.deeplearning.ai/courses/evaluating-ai-agents/lesson/sqkza/introduction
(2026-10-16) — dung ten query tRPC, dung cho `subtitle` la CHUOI JSON long.
"""
import asyncio
import json

import pytest

from app import deeplearning_ai as dl
from app.sources import resolve_profile

URL = "https://learn.deeplearning.ai/courses/evaluating-ai-agents/lesson/sqkza/introduction"
BASE = "https://video.deeplearning.ai/upv2/evaluating-ai-agents/sc-Arize-C1-L0"
HLS = f"{BASE}/1784084070-cdc2ab2f341e-master.m3u8?v=1"
MP4 = f"{BASE}/1784084070-cdc2ab2f341e-master-1784084619-8db0c5_360p.mp4?v=1"
VTT = f"{BASE}/subtitle/eng/1784084070-cdc2ab2f341e-eng-e08388f.vtt"


def _page(video=None, lesson_type="video"):
    queries = [
        {"queryKey": [["course", "getCourseBySlug"], {}],
         "state": {"data": {"name": "Evaluating AI Agents", "slug": "evaluating-ai-agents",
                            "lessons": {"sqkza": {"slug": "sqkza", "name": "Introduction", "type": lesson_type}}}}},
        {"queryKey": [["auth", "getProviders"], {}], "state": {"data": {"google": {}}}},
    ]
    if video is not None:
        queries.insert(1, {"queryKey": [["course", "getLessonVideo"], {}], "state": {"data": {"video": video}}})
    data = {"page": "/courses/[courseName]/lesson/[lessonId]/[lessonName]",
            "props": {"pageProps": {"trpcState": {"json": {"queries": queries}}}}}
    return f'<html><body><script id="__NEXT_DATA__" type="application/json">{json.dumps(data)}</script></body></html>'


VIDEO = {
    "videoId": 10170371,
    "mp4Url": HLS,
    "webmUrl": HLS,
    "mp4360pUrl": MP4,
    "subtitle": json.dumps({"en-us": {"URI": VTT, "NAME": "ENGLISH"}}),
    "tracks": [{"kind": "subtitles", "label": "ENGLISH", "src": VTT, "srcLang": "en-us"}],
    "srcSet": [{"src": HLS}],
}


# --- URL ------------------------------------------------------------------------

def test_lesson_url_parsing_and_id():
    assert dl.parse_lesson_url(URL) == ("evaluating-ai-agents", "sqkza")
    assert dl.extract_deeplearning_ai_id(URL) == "evaluating-ai-agents_sqkza"
    assert dl.parse_lesson_url("https://learn.deeplearning.ai/courses/evaluating-ai-agents") is None
    assert dl.parse_lesson_url("https://notdeeplearning.ai/courses/x/lesson/y") is None


def test_normalize_drops_query_and_fragment():
    assert dl.normalize_lesson_url(URL + "?utm_source=x#t=10") == URL
    assert dl.normalize_lesson_url(URL.rsplit("/", 1)[0]) == URL.rsplit("/", 1)[0]


def test_source_profile_registered_before_generic():
    profile = resolve_profile(URL)
    assert profile.name == "deeplearning_ai" and profile.prefix == "dl"
    assert profile.extract_id(URL) == "evaluating-ai-agents_sqkza"
    assert profile.cookies_required is False


def test_web_page_panel_not_offered_for_dlai():
    from app.web_article import is_web_page_url

    assert not is_web_page_url(URL)


# --- trang ----------------------------------------------------------------------

def test_parse_lesson_page_media_subtitles_and_titles():
    lesson = dl.parse_lesson_page(_page(VIDEO), "evaluating-ai-agents", "sqkza")
    assert lesson.title == "Introduction" and lesson.course_title == "Evaluating AI Agents"
    assert lesson.hls_url == HLS and lesson.mp4_360_url == MP4
    assert lesson.subtitles_vtt == {"en-us": VTT}
    assert dl.pick_subtitle_url(lesson) == ("en-us", VTT)
    assert dl.pick_subtitle_url(lesson, ["vi"]) == (None, None)


def test_subtitle_as_object_or_missing_tracks():
    video = {**VIDEO, "tracks": [], "subtitle": {"en-us": {"URI": VTT}}}
    assert dl.parse_lesson_page(_page(video), "c", "sqkza").subtitles_vtt == {"en-us": VTT}
    video = {**VIDEO, "tracks": [], "subtitle": "not json"}
    assert dl.parse_lesson_page(_page(video), "c", "sqkza").subtitles_vtt == {}


def test_non_video_lesson_and_broken_page_raise():
    with pytest.raises(dl.DeepLearningAIError, match="không có video"):
        dl.parse_lesson_page(_page(None, lesson_type="reading"), "c", "sqkza")
    with pytest.raises(dl.DeepLearningAIError, match="__NEXT_DATA__"):
        dl.parse_lesson_page("<html></html>", "c", "sqkza")


def test_resolve_wraps_http_error_with_source_name(monkeypatch):
    from app.coursera import CourseraError

    def boom(*a, **k):
        raise CourseraError("HTTP 404 khi goi Coursera API: nope")

    monkeypatch.setattr(dl, "_get_bytes", boom)
    with pytest.raises(dl.DeepLearningAIError) as info:
        dl.resolve_lesson_sync(URL)
    assert "DeepLearning.AI" in str(info.value) and "Coursera" not in str(info.value)


def test_download_subtitle_writes_vtt(tmp_path, monkeypatch):
    lesson = dl.parse_lesson_page(_page(VIDEO), "evaluating-ai-agents", "sqkza")
    body = b"WEBVTT\nX-TIMESTAMP-MAP=LOCAL:00:00:00.000,MPEGTS:127826\n\n1\n00:00:01.601 --> 00:00:06.072\nWelcome\n"
    monkeypatch.setattr(dl, "_get_bytes", lambda *a, **k: body)
    path = dl.download_subtitle_sync(lesson, str(tmp_path))
    assert path.endswith("Introduction [sqkza].en.vtt")
    from app.dub_helpers import parse_subtitle_file

    assert parse_subtitle_file(path)[0]["text"] == "Welcome"
    monkeypatch.setattr(dl, "_get_bytes", lambda *a, **k: b"<html>error</html>")
    assert dl.download_subtitle_sync(lesson, str(tmp_path)) is None


# --- downloader -------------------------------------------------------------------

def test_downloader_picks_hls_for_video_and_mp4_for_audio(monkeypatch, tmp_path):
    from app import downloader

    lesson = dl.parse_lesson_page(_page(VIDEO), "evaluating-ai-agents", "sqkza")

    async def fake_resolve(url, cookies_file=None, user_agent=None):
        return lesson

    monkeypatch.setattr(dl, "resolve_lesson", fake_resolve)
    video = asyncio.run(downloader._resolve_deeplearning_ai_media(URL, "video", str(tmp_path), None, None, None))
    audio = asyncio.run(downloader._resolve_deeplearning_ai_media(URL, "audio", str(tmp_path), None, None, None))
    assert video[0] == HLS and video[1].endswith("Introduction [sqkza].%(ext)s")
    assert audio[0] == MP4 and audio[1].endswith(".audio.%(ext)s")


def test_downloader_subtitle_branch_returns_none_on_error(monkeypatch, tmp_path):
    from app import downloader

    async def broken(url, cookies_file=None, user_agent=None):
        raise dl.DeepLearningAIError("down")

    monkeypatch.setattr(dl, "resolve_lesson", broken)
    assert asyncio.run(downloader.download_subtitles_only(URL, str(tmp_path), source="deeplearning_ai")) is None


def test_cookie_for_other_domain_is_not_reused(tmp_path):
    from app.cookies import COOKIE_DOMAIN_FOR_SOURCE

    assert COOKIE_DOMAIN_FOR_SOURCE["deeplearning_ai"] == "deeplearning.ai"


# ── Mục lục khóa (thẻ "Dịch theo danh sách video / module") ─────────────────
# Rút gọn từ getCourseBySlug thật (evaluating-ai-agents, agentic-ai, 2026-10-19).

def _course_page(listing, lessons, name="Agentic AI", slug="agentic-ai"):
    data = {"props": {"pageProps": {"trpcState": {"json": {"queries": [
        {"queryKey": [["course", "getCourseBySlug"], {}],
         "state": {"data": {"courseId": 7, "name": name, "slug": slug, "lessons": lessons, "listing": listing}}},
    ]}}}}}
    return f'<script id="__NEXT_DATA__" type="application/json">{json.dumps(data)}</script>'


def _lesson(index, name, kind="video", access="full", video_id=1, time=60):
    return {"index": index, "name": name, "type": kind, "accessControl": access,
            "videoId": video_id if kind in ("video", "video_notebook") else None, "time": time}


def test_lesson_slug_matches_dlai_encoding():
    # Đối chiếu với href thật trên trang: encodeURIComponent giữ ! ( ), mã hóa : và ,
    assert dl.lesson_slug("Lab 2: Tracing your agent") == "lab-2%3A-tracing-your-agent"
    assert dl.lesson_slug("Evaluating agentic AI (evals)") == "evaluating-agentic-ai-(evals)"
    assert dl.lesson_slug("Appendix - Resources, Tips and Help") == "appendix---resources%2C-tips-and-help"
    assert dl.lesson_slug("Welcome!") == "welcome!"


def test_course_slug_from_lesson_or_course_url():
    assert dl.parse_course_slug(URL) == "evaluating-ai-agents"
    assert dl.parse_course_slug("https://learn.deeplearning.ai/courses/agentic-ai?x=1") == "agentic-ai"
    assert dl.parse_course_slug("https://www.coursera.org/learn/agentic-ai") is None
    assert dl.parse_course_slug("https://learn.deeplearning.ai/") is None


def test_course_outline_keeps_only_open_video_lessons_in_module_order():
    lessons = {
        "a": _lesson(1, "Welcome!"),
        "b": _lesson(2, "Lab 1: Build", kind="video_notebook", time=900),
        "q": _lesson(3, "Quiz", kind="quiz"),
        "c": _lesson(4, "Reflection"),
        "n": _lesson(5, "Notebook", kind="notebook"),
        "l": _lesson(6, "Paid video", access="locked"),
        "z": _lesson(7, "Not in listing"),
    }
    listing = [
        {"moduleLabel": "Module 1", "name": "Intro", "content": [{"key": "a", "type": "lesson"}, {"key": "b"}, {"key": "q"}]},
        {"moduleLabel": "Module 2", "name": None, "content": [{"key": "c"}, {"key": "n"}, {"key": "l"}, {"key": "gone"}]},
    ]

    outline = dl.parse_course_outline(_course_page(listing, lessons))

    assert outline["course_slug"] == "agentic-ai" and outline["course_title"] == "Agentic AI"
    assert [(m["number"], m["name"]) for m in outline["modules"]] == [(1, "Intro"), (2, "Module 2"), (3, "Bài khác")]
    first = outline["modules"][0]["lessons"][0]["lectures"]
    assert [x["item_id"] for x in first] == ["a", "b"]
    assert first[1] == {"item_id": "b", "title": "Lab 1: Build", "duration_ms": 900000,
                        "url": "https://learn.deeplearning.ai/courses/agentic-ai/lesson/b/lab-1%3A-build"}
    assert [x["item_id"] for x in outline["modules"][1]["lessons"][0]["lectures"]] == ["c"]
    assert [x["item_id"] for x in outline["modules"][2]["lessons"][0]["lectures"]] == ["z"]


def test_single_unnamed_module_takes_course_title():
    page = _course_page([{"moduleLabel": "Module 1", "name": None, "content": [{"key": "a"}]}],
                        {"a": _lesson(1, "Introduction")}, name="Evaluating AI Agents", slug="evaluating-ai-agents")
    assert dl.parse_course_outline(page)["modules"][0]["name"] == "Evaluating AI Agents"


def test_course_outline_page_without_course_raises():
    with pytest.raises(dl.DeepLearningAIError):
        dl.parse_course_outline("<html></html>")
    with pytest.raises(dl.DeepLearningAIError):
        dl.parse_course_outline(_course_page([], {}))


def test_fetch_outline_uses_course_page_for_course_url(monkeypatch):
    seen = []

    def fake_get(url, *_a, **_k):
        seen.append(url)
        return _course_page([], {"a": _lesson(1, "Hi")}).encode()

    monkeypatch.setattr(dl, "_get_bytes", fake_get)
    outline = dl.fetch_course_outline_sync("https://learn.deeplearning.ai/courses/agentic-ai?utm=x")
    assert seen == ["https://learn.deeplearning.ai/courses/agentic-ai"]
    assert outline["modules"][0]["name"] == "Agentic AI"  # bài ngoài listing, khóa không có module
