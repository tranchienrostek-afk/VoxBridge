"""API endpoints for whole-course auto-processing (batch live-sync over every
video lecture in a Udemy course). See app/course_curriculum.py, app/course_batches.py,
app/course_batch.py for the underlying discovery/state/loop implementation.

Course-batch is Udemy-only: curriculum discovery uses Udemy's private
`/api-2.0/` API, which has no YouTube equivalent (YouTube has no "course").
"""
from __future__ import annotations

import asyncio
import os
import re
import uuid
from typing import Optional

from fastapi import APIRouter, File, Form, HTTPException, UploadFile

from app import course_batches
from app.course_curriculum import CurriculumFetchError, build_lecture_url, fetch_course_curriculum

router = APIRouter()

_COURSE_SLUG_RE = re.compile(r"/course/([^/]+)/")


def _course_slug(course_url: str) -> str:
    match = _COURSE_SLUG_RE.search(course_url)
    return match.group(1) if match else "unknown"


def _live_sync_urls(sync_id: Optional[str]) -> dict:
    if not sync_id:
        return {}
    return {
        "audio_url": f"/api/live-sync/{sync_id}/audio",
        "manifest_url": f"/api/live-sync/{sync_id}/manifest",
    }


@router.post("/api/courses")
async def create_or_resume_course(
    course_url: str = Form(...),
    cookie_ref: Optional[str] = Form(None),
    cookies: Optional[UploadFile] = File(None),
    tts_engine: Optional[str] = Form(None),
    voice: Optional[str] = Form(None),
    content_mode: Optional[str] = Form(None),
    create_quiz: Optional[str] = Form(None),
):
    """Create a new course batch, or (if the course_id already exists) merge
    freshly-discovered lectures into it and relaunch processing."""
    from app.cookies import is_udemy_url
    from app.dub_helpers import list_preset_voices
    from app.main import COOKIES_DIR, MAX_COOKIE_UPLOAD_BYTES, OUTPUT_DIR, BASE_DIR, cookie_refs
    from app.course_batch import course_batch_tasks, run_course_batch, running_course_batches, track_course_batch_task

    raw_url = (course_url or "").strip()
    if not raw_url:
        raise HTTPException(status_code=400, detail="course_url is required")
    if not is_udemy_url(raw_url):
        raise HTTPException(
            status_code=400,
            detail="Xu ly toan bo khoa hoc chi ho tro Udemy (fpt.udemy.com/udemy.com).",
        )

    cookies_file = None
    user_agent = None
    if cookies and cookies.filename:
        ref_id = str(uuid.uuid4())[:12]
        cookies_file = os.path.join(COOKIES_DIR, f"cookies_course_{ref_id}.txt")
        content = await cookies.read(MAX_COOKIE_UPLOAD_BYTES + 1)
        if len(content) > MAX_COOKIE_UPLOAD_BYTES:
            raise HTTPException(status_code=400, detail="cookies.txt upload is too large.")
        with open(cookies_file, "wb") as handle:
            handle.write(content)
        try:
            os.chmod(cookies_file, 0o600)
        except OSError:
            pass
        cookie_ref = f"course_{ref_id}"
        cookie_refs[cookie_ref] = {"path": cookies_file, "user_agent": None}
    elif cookie_ref:
        cookie_info = cookie_refs.get(cookie_ref)
        if not cookie_info or not os.path.exists(cookie_info["path"]):
            raise HTTPException(
                status_code=400,
                detail="Cookie ref khong hop le hoac da het han. Hay tao lai cookies.txt.",
            )
        cookies_file = cookie_info["path"]
        user_agent = cookie_info.get("user_agent")
    else:
        raise HTTPException(
            status_code=400,
            detail="Can tao cookies.txt tren dashboard hoac upload file cookies.txt.",
        )

    engine = tts_engine if tts_engine in ("vieneu", "edge_tts") else "vieneu"
    valid_voices = {v["name"] for v in list_preset_voices()}
    chosen_voice = voice if (voice and voice in valid_voices) else None
    valid_modes = {"default", "education", "coding", "documentary", "drama"}
    chosen_mode = content_mode if (content_mode and content_mode in valid_modes) else "default"

    try:
        curriculum = await fetch_course_curriculum(raw_url, cookies_file, user_agent)
    except CurriculumFetchError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    course_id = curriculum.course_id
    course_slug = _course_slug(raw_url)
    lectures = [
        {
            "lecture_id": item.lecture_id,
            "title": item.title,
            "order": item.order,
            "url": build_lecture_url(raw_url, item.lecture_id),
            "status": "pending",
            "sync_id": None,
            "error": None,
            "current_stage": None,
            "current_message": None,
            "updated_at": None,
        }
        for item in curriculum.items
        if item.is_video
    ]

    settings = {
        "target_language": "vi",
        "tts_engine": engine,
        "voice": chosen_voice or "",
        "content_mode": chosen_mode,
        "translation_mode": "ai_auto",
        "quiz_enabled": create_quiz != "off",
    }

    existing = course_batches.load_course_batch(OUTPUT_DIR, course_id)
    if existing is not None:
        state = course_batches.merge_new_lectures(existing, lectures)
        state["cookie_ref"] = cookie_ref
        course_batches.save_course_batch(OUTPUT_DIR, state)
    else:
        state = course_batches.new_course_batch_state(
            course_id=course_id,
            course_url=raw_url,
            course_slug=course_slug,
            source_host="fpt.udemy.com",
            cookie_ref=cookie_ref,
            settings=settings,
            lectures=lectures,
        )
        course_batches.save_course_batch(OUTPUT_DIR, state)

    existing_task = course_batch_tasks.get(course_id)
    if course_id in running_course_batches or (existing_task and not existing_task.done()):
        return course_batches.load_course_batches_index(OUTPUT_DIR).get(course_id)

    task = asyncio.create_task(run_course_batch(OUTPUT_DIR, BASE_DIR, course_id, cookie_refs))
    track_course_batch_task(course_id, task)

    return course_batches.load_course_batches_index(OUTPUT_DIR).get(course_id)


@router.get("/api/courses")
async def list_courses():
    from app.main import OUTPUT_DIR

    idx = course_batches.load_course_batches_index(OUTPUT_DIR)
    return {"courses": list(idx.values())}


@router.get("/api/courses/{course_id}")
async def get_course_detail(course_id: str):
    from app.main import OUTPUT_DIR

    state = course_batches.load_course_batch(OUTPUT_DIR, course_id)
    if state is None:
        raise HTTPException(status_code=404, detail="Course not found")

    lectures = [
        {**lecture, **_live_sync_urls(lecture.get("sync_id"))}
        for lecture in state["lectures"]
    ]
    return {**state, "lectures": lectures}


@router.post("/api/courses/{course_id}/resume")
async def resume_course(course_id: str):
    from app.main import OUTPUT_DIR, BASE_DIR, cookie_refs
    from app.course_batch import course_batch_tasks, run_course_batch, running_course_batches, track_course_batch_task

    state = course_batches.load_course_batch(OUTPUT_DIR, course_id)
    if state is None:
        raise HTTPException(status_code=404, detail="Course not found")
    existing_task = course_batch_tasks.get(course_id)
    if course_id in running_course_batches or (existing_task and not existing_task.done()):
        raise HTTPException(status_code=409, detail="Course batch is already running")

    task = asyncio.create_task(run_course_batch(OUTPUT_DIR, BASE_DIR, course_id, cookie_refs))
    track_course_batch_task(course_id, task)
    return course_batches.load_course_batches_index(OUTPUT_DIR).get(course_id)


@router.post("/api/courses/{course_id}/batch/cancel")
async def cancel_course_batch(course_id: str):
    """Cancel a running course batch. Mirrors /api/jobs/{id}/cancel's
    response contract for consistency, though — unlike single jobs — there is
    no persistent registry to 404 against for a never-started course_id, so
    an unknown id simply falls into the "inactive" branch below."""
    from app.course_batch import course_batch_tasks

    task = course_batch_tasks.get(course_id)
    if task and not task.done():
        task.cancel()
        return {"status": "cancelling", "message": "Đang hủy tiến trình xử lý khóa học..."}
    return {"status": "inactive", "message": "Không có tiến trình nào đang chạy cho khóa học này."}
