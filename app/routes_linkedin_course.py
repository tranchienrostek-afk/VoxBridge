"""Bulk-download the ORIGINAL (English) captions/subtitles for every video
lecture in a LinkedIn Learning course, bundled as one .zip — pure archival,
no AI translation involved. Lets a learner grab every lesson's subtitle text
up front instead of pausing to copy it by hand while watching.

Curriculum discovery: see `app/linkedin_curriculum.py` (yt-dlp flat-playlist
listing — LinkedIn Learning has no public curriculum API). Per-lecture
subtitle fetch reuses `app/downloader.py::download_subtitles_only` unchanged
— the exact same call the live-sync pipeline already makes for one lecture,
just looped sequentially (yt-dlp process per lecture; no parallelism, to
match this codebase's "one lecture at a time" precedent in course_batch.py).
"""
from __future__ import annotations

import io
import os
import re
import shutil
import tempfile
import uuid
import zipfile
from typing import Optional

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import StreamingResponse

from app.linkedin_curriculum import LinkedInCurriculumFetchError, fetch_linkedin_course_curriculum
from app.sources import is_linkedin_learning_url

router = APIRouter()

_SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9 _.\-]+")


def _safe_filename(text: str, limit: int = 80) -> str:
    cleaned = _SAFE_NAME_RE.sub("", text or "").strip()
    return (cleaned or "untitled")[:limit]


def find_latest_usable_linkedin_cookies() -> tuple[Optional[str], Optional[str]]:
    """Latest usable LinkedIn cookies on disk, independent of any specific
    cookie_ref — the same "auto-reuse latest cookies" fallback the dashboard's
    cookie-status check offers, and what `_resolve_cookies` below falls back
    to when the caller didn't pick an explicit cookie_ref. Pure lookup, no
    HTTPException — callers outside an HTTP request (the whole-course
    translate-batch orchestrator in particular, which re-resolves cookies for
    every synthetic per-lecture job at RUN time, not just at export time)
    need a plain (None, None) on "nothing usable", not a raised exception.
    Returns (None, None) if nothing usable is found."""
    from app.cookie_registry import find_usable_cookies
    from app.main import COOKIES_DIR, cookie_refs

    shared_info = cookie_refs.get("linkedin_shared")
    extra_candidates = []
    if shared_info and shared_info.get("path"):
        extra_candidates.append({
            "path": shared_info["path"],
            "user_agent": shared_info.get("user_agent"),
            "created_at": shared_info.get("created_at") or 0,
        })
    usable = find_usable_cookies(COOKIES_DIR, "linkedin", extra_candidates=extra_candidates)
    if not usable:
        return None, None
    return usable["path"], usable.get("user_agent")


async def _resolve_cookies(
    cookie_ref: Optional[str],
    cookies: Optional[UploadFile],
) -> tuple[str, Optional[str]]:
    """Explicit upload > explicit cookie_ref > latest usable LinkedIn cookies
    (same precedence `create_or_resume_course` already uses for Udemy).
    Raises HTTPException(400) if nothing usable is found."""
    from app.main import COOKIES_DIR, MAX_COOKIE_UPLOAD_BYTES

    if cookies and cookies.filename:
        content = await cookies.read(MAX_COOKIE_UPLOAD_BYTES + 1)
        if len(content) > MAX_COOKIE_UPLOAD_BYTES:
            raise HTTPException(status_code=400, detail="cookies.txt upload is too large.")
        cookies_file = os.path.join(COOKIES_DIR, f"cookies_li_zip_{uuid.uuid4().hex[:12]}.txt")
        with open(cookies_file, "wb") as handle:
            handle.write(content)
        try:
            os.chmod(cookies_file, 0o600)
        except OSError:
            pass
        return cookies_file, None

    if cookie_ref:
        from app.main import cookie_refs
        info = cookie_refs.get(cookie_ref)
        if not info or not os.path.exists(info["path"]):
            raise HTTPException(status_code=400, detail="Cookie ref không hợp lệ hoặc đã hết hạn.")
        return info["path"], info.get("user_agent")

    cookies_file, user_agent = find_latest_usable_linkedin_cookies()
    if not cookies_file:
        raise HTTPException(
            status_code=400,
            detail=(
                "Không có cookies LinkedIn nào còn dùng được — "
                "bấm 'Tạo cookies.txt' trên dashboard trước."
            ),
        )
    return cookies_file, user_agent


@router.post("/api/linkedin-learning/subtitles-zip")
async def download_course_subtitles_zip(
    url: str = Form(...),
    cookie_ref: Optional[str] = Form(None),
    cookies: Optional[UploadFile] = File(None),
):
    from app.downloader import download_subtitles_only
    from app.main import FFMPEG_EXE

    raw_url = (url or "").strip()
    if not raw_url or not is_linkedin_learning_url(raw_url):
        raise HTTPException(status_code=400, detail="Cần một URL LinkedIn Learning hợp lệ.")

    cookies_file, user_agent = await _resolve_cookies(cookie_ref, cookies)

    try:
        curriculum = await fetch_linkedin_course_curriculum(raw_url, cookies_file, user_agent)
    except LinkedInCurriculumFetchError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    if not curriculum.items:
        raise HTTPException(status_code=404, detail="Không tìm thấy bài giảng nào trong khóa học này.")

    work_dir = tempfile.mkdtemp(prefix="li_subs_")
    zip_buffer = io.BytesIO()
    try:
        with zipfile.ZipFile(zip_buffer, "w", zipfile.ZIP_DEFLATED) as zf:
            index_lines = [curriculum.course_title or curriculum.course_id, ""]
            for item in curriculum.items:
                lecture_dir = os.path.join(work_dir, str(item.order))
                os.makedirs(lecture_dir, exist_ok=True)
                try:
                    sub_file = await download_subtitles_only(
                        url=item.url,
                        output_dir=lecture_dir,
                        ffmpeg_path=FFMPEG_EXE,
                        cookies_file=cookies_file,
                        user_agent=user_agent,
                        source="linkedin_learning",
                    )
                except Exception as exc:
                    index_lines.append(f"{item.order:02d}. {item.title} — LOI: {exc}")
                    continue
                if not sub_file or not os.path.isfile(sub_file):
                    index_lines.append(f"{item.order:02d}. {item.title} — khong co phu de")
                    continue
                ext = os.path.splitext(sub_file)[1] or ".vtt"
                arcname = f"{item.order:02d} - {_safe_filename(item.title)}{ext}"
                zf.write(sub_file, arcname)
                index_lines.append(f"{item.order:02d}. {item.title} — OK ({arcname})")
            zf.writestr("_INDEX.txt", "\n".join(index_lines))
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)

    zip_buffer.seek(0)
    zip_filename = f"{_safe_filename(curriculum.course_title or curriculum.course_id, 60)}_subs.zip"
    return StreamingResponse(
        zip_buffer,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{zip_filename}"'},
    )
