"""Discover a LinkedIn Learning course's lesson list.

LinkedIn Learning has no public curriculum API like Udemy's private
`/api-2.0/` (see `app/course_curriculum.py`). But yt-dlp already treats a
bare course URL (no lesson slug) as a *playlist* — that's exactly why
`app/sources.py`'s `linkedin_learning` profile caps single-lecture downloads
with `--playlist-items 1` (to stop a single-lecture job from pulling the
whole course by accident). `--flat-playlist -J` against the course URL turns
that same behavior into a fast, metadata-only curriculum listing.
"""
from __future__ import annotations

import asyncio
import json
import re
import subprocess
from dataclasses import dataclass
from typing import Optional
from urllib.parse import urlparse

from app.dub_helpers import run_subprocess_tracked

_COURSE_PATH_RE = re.compile(r"^(/learning/[^/?#]+)")


class LinkedInCurriculumFetchError(RuntimeError):
    """Raised when yt-dlp's flat-playlist listing fails or returns an
    unexpected shape. Deliberately distinct from "course has zero lessons"
    (a legitimate, non-error result) — callers must not treat this as an
    empty course."""


@dataclass(frozen=True)
class LinkedInCurriculumItem:
    lecture_id: str
    title: str
    order: int
    chapter: str
    url: str


@dataclass(frozen=True)
class LinkedInCourseCurriculum:
    course_id: str
    course_title: str
    items: list[LinkedInCurriculumItem]


def course_url_from_lesson_url(url: str) -> str:
    """Strip a lesson URL (any query string, any lesson slug) down to the
    bare course URL that yt-dlp treats as a playlist. An already-bare course
    URL passes through unchanged."""
    from app.sources import rewrite_linkedin_learning_url

    target = rewrite_linkedin_learning_url(url)  # unwrap /learning-login/ share links first
    try:
        parsed = urlparse(target)
    except ValueError:
        raise LinkedInCurriculumFetchError(f"URL LinkedIn Learning không hợp lệ: {url}")
    match = _COURSE_PATH_RE.match(parsed.path or "")
    if not match:
        raise LinkedInCurriculumFetchError(
            f"Không nhận diện được dạng URL khóa học LinkedIn Learning: {url}"
        )
    return f"{parsed.scheme}://{parsed.netloc}{match.group(1)}"


def _run_flat_playlist_sync(
    course_url: str,
    cookies_file: Optional[str],
    user_agent: Optional[str],
    identity_args: list[str],
) -> LinkedInCourseCurriculum:
    cmd = ["yt-dlp", "--flat-playlist", "-J", "--no-warnings"]
    if user_agent:
        cmd.extend(["--user-agent", user_agent])
    if cookies_file:
        cmd.extend(["--cookies", cookies_file])
    cmd.extend(identity_args)
    cmd.append(course_url)

    result = run_subprocess_tracked(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if result.returncode != 0:
        raise LinkedInCurriculumFetchError(
            "yt-dlp không liệt kê được khóa học (kiểm tra lại cookies LinkedIn): "
            f"{(result.stderr or '')[-500:]}"
        )
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise LinkedInCurriculumFetchError(f"yt-dlp trả về JSON không hợp lệ: {exc}") from exc

    entries = payload.get("entries")
    if not isinstance(entries, list):
        raise LinkedInCurriculumFetchError(
            "Phản hồi yt-dlp không có danh sách 'entries' hợp lệ — "
            "có thể URL này không phải một khóa học nhiều bài."
        )

    items: list[LinkedInCurriculumItem] = []
    for order, entry in enumerate(entries, start=1):
        if not isinstance(entry, dict):
            continue
        lecture_id = str(entry.get("id") or "")
        entry_url = str(entry.get("url") or "")
        if not lecture_id or not entry_url:
            continue
        items.append(LinkedInCurriculumItem(
            lecture_id=lecture_id,
            title=str(entry.get("title") or f"Bài {order}"),
            order=order,
            chapter=str(entry.get("chapter") or ""),
            url=entry_url,
        ))

    return LinkedInCourseCurriculum(
        course_id=str(payload.get("id") or course_url),
        course_title=str(payload.get("title") or ""),
        items=items,
    )


async def fetch_linkedin_course_curriculum(
    lesson_url: str,
    cookies_file: Optional[str] = None,
    user_agent: Optional[str] = None,
) -> LinkedInCourseCurriculum:
    """Discover every lesson URL/title of the course a LinkedIn Learning
    lesson belongs to, in curriculum order. Never returns a silently-empty
    result on failure — raises `LinkedInCurriculumFetchError` instead."""
    course_url = course_url_from_lesson_url(lesson_url)

    from app.downloader import _linkedin_identity_args
    from app.sources import resolve_profile
    profile = resolve_profile(course_url, "linkedin_learning")
    identity_args = await _linkedin_identity_args(profile, course_url, cookies_file, user_agent)

    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(
        None,
        lambda: _run_flat_playlist_sync(course_url, cookies_file, user_agent, identity_args),
    )
