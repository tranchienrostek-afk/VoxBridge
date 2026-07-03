"""Discover a Udemy course's video lectures (skip quizzes/articles/practice).

Uses the same authenticated-request pattern already proven in
`app/downloader.py::_download_udemy_caption_from_api_sync` (fetch a lecture
page's HTML, pull the numeric course_id out of it, then call Udemy's private
`/api-2.0/` curriculum endpoint with the same cookies.txt). The curriculum
endpoint shape below was verified live against a real course before writing
this module (page-size 1400, `next`-based pagination, `_class` discriminator,
nested `asset.asset_type` on lecture items).
"""
from __future__ import annotations

import asyncio
import json
import re
from dataclasses import dataclass
from typing import Optional
from urllib.parse import urlencode, urlparse

from app.downloader import extract_course_id_from_html, open_with_cookies, rewrite_url

_CURRICULUM_PAGE_SIZE = 1400
_LECTURE_URL_RE = re.compile(r"(https?://[^/]+)/course/([^/]+)/")


class CurriculumFetchError(RuntimeError):
    """Raised when the Udemy curriculum API response doesn't match the expected shape.

    Deliberately distinct from "course has zero video lectures" (which is a
    legitimate, non-error result) — callers must not treat this as an empty
    course.
    """


@dataclass(frozen=True)
class CurriculumItem:
    lecture_id: str
    title: str
    order: int
    is_video: bool
    asset_type: Optional[str]


@dataclass(frozen=True)
class CourseCurriculum:
    course_id: str
    items: list[CurriculumItem]


def build_lecture_url(course_url: str, lecture_id: str) -> str:
    """Reconstruct a standard Udemy lecture URL from a course URL + lecture id."""
    match = _LECTURE_URL_RE.search(course_url)
    if not match:
        raise CurriculumFetchError(
            f"Không nhận diện được dạng URL khóa học Udemy: {course_url}"
        )
    base_url, course_slug = match.groups()
    return f"{base_url}/course/{course_slug}/learn/lecture/{lecture_id}"


def _parse_curriculum_page(payload: dict) -> tuple[list[dict], Optional[str]]:
    results = payload.get("results")
    if not isinstance(results, list):
        raise CurriculumFetchError(
            "Phan hoi curriculum khong co truong 'results' hop le - "
            "co the Udemy da doi cau truc API. Raw keys: "
            f"{list(payload.keys())}"
        )
    return results, payload.get("next")


def _fetch_course_curriculum_sync(
    course_url: str,
    cookies_file: Optional[str],
    user_agent: Optional[str],
) -> CourseCurriculum:
    clean_url = rewrite_url(course_url)
    parsed = urlparse(clean_url)
    if not parsed.scheme or not parsed.netloc:
        raise CurriculumFetchError(f"URL khoa hoc khong hop le: {course_url}")
    origin = f"{parsed.scheme}://{parsed.netloc}"

    webpage = open_with_cookies(clean_url, cookies_file, user_agent).decode(
        "utf-8", errors="replace"
    )
    course_id = extract_course_id_from_html(webpage)
    if not course_id:
        raise CurriculumFetchError(
            "Khong tim thay course_id trong HTML trang bai hoc - "
            "kiem tra lai cookies.txt (co the chua dang nhap / het han)."
        )

    query = urlencode(
        {
            "page_size": _CURRICULUM_PAGE_SIZE,
            "fields[lecture]": "title,object_index,asset",
            "fields[chapter]": "title,object_index",
            "fields[quiz]": "title,object_index",
            "fields[practice]": "title,object_index",
            "fields[asset]": "asset_type",
            "caching_intent": "True",
        }
    )
    next_url: Optional[str] = (
        f"{origin}/api-2.0/courses/{course_id}/subscriber-curriculum-items/?{query}"
    )

    all_results: list[dict] = []
    while next_url:
        body = open_with_cookies(next_url, cookies_file, user_agent, referer=clean_url)
        try:
            payload = json.loads(body)
        except json.JSONDecodeError as exc:
            raise CurriculumFetchError(
                f"Phan hoi curriculum khong phai JSON hop le: {exc}"
            ) from exc
        page_results, next_url = _parse_curriculum_page(payload)
        all_results.extend(page_results)

    items: list[CurriculumItem] = []
    for order, entry in enumerate(all_results, start=1):
        if entry.get("_class") != "lecture":
            continue
        lecture_id = str(entry.get("id") or "")
        if not lecture_id:
            continue
        asset = entry.get("asset") or {}
        asset_type = asset.get("asset_type") if isinstance(asset, dict) else None
        items.append(
            CurriculumItem(
                lecture_id=lecture_id,
                title=str(entry.get("title") or ""),
                order=order,
                is_video=(asset_type == "Video"),
                asset_type=asset_type,
            )
        )
    return CourseCurriculum(course_id=course_id, items=items)


async def fetch_course_curriculum(
    course_url: str,
    cookies_file: Optional[str] = None,
    user_agent: Optional[str] = None,
) -> CourseCurriculum:
    """Return the course_id plus every lecture item in curriculum order
    (video + non-video).

    Callers wanting only video lectures should filter on `.is_video`. Raises
    `CurriculumFetchError` on any shape mismatch or missing course_id — never
    silently returns an empty item list on failure.
    """
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(
        None,
        lambda: _fetch_course_curriculum_sync(course_url, cookies_file, user_agent),
    )
