"""Whole-course LinkedIn Learning manual-translation batch: export a single
combined "[n] text" transcript spanning EVERY lecture in a course (continuous
numbering, a marker line between each lecture) so it can be pasted into an
external AI (Claude/ChatGPT) for translation in one shot; import the pasted
combined Vietnamese translation back and dub every lecture unattended.

Two-step workflow:
  1. POST .../translate-batch/export  — discovers curriculum, downloads +
     segments every lecture's subtitle (same steps `run_live_sync_job` itself
     runs before translation: split_long_segments → merge_short_segments →
     pack_segments), builds the combined export text, persists per-lecture
     global index ranges so import can slice the paste back apart.
  2. POST .../translate-batch/{course_id}/import — parses the pasted text
     ONCE (global numbering), validates per-lecture coverage, re-numbers each
     lecture's slice locally, persists it, and starts the background
     orchestrator (`app/linkedin_translate_batch.py`) that applies each
     lecture's saved translation the instant its job pauses for one —
     see that module's docstring for why no changes to `run_live_sync_job`
     were needed.

Deliberately a separate state namespace/module set from Udemy's whole-course
batch (`app/course_batches.py`/`app/course_batch.py`/`app/routes_courses.py`)
— see `app/linkedin_translate_batches.py`'s docstring for why.
"""
from __future__ import annotations

import asyncio
from typing import Optional

from fastapi import APIRouter, HTTPException, Request

from app import linkedin_translate_batches as batches
from app.linkedin_curriculum import (
    LinkedInCurriculumFetchError,
    course_url_from_lesson_url,
    fetch_linkedin_course_curriculum,
)
from app.routes_linkedin_course import _resolve_cookies, _safe_filename
from app.sources import is_linkedin_learning_url

router = APIRouter()

_MARKER_TPL = "<<< BÀI {order}/{total}: {title} — dòng {start}-{end} ({count} dòng) >>>"
_EXPORT_PREAMBLE = (
    "Dịch toàn bộ các dòng [n] sau đây sang tiếng Việt tự nhiên, dùng CHO HỆ THỐNG TTS.\n"
    "Giữ NGUYÊN định dạng \"[n] bản dịch\" — một số một dòng, không gộp hai dòng, không tách "
    "một dòng thành hai.\n"
    "Các dòng bắt đầu bằng \"<<<\" là mốc phân tách giữa các bài giảng trong khóa học — GIỮ "
    "NGUYÊN Y NHƯ CŨ, không dịch, không xóa, không đổi số thứ tự bên trong đó.\n"
    "Đây là toàn bộ {total_segments} câu của {total_lectures} bài giảng liên tiếp trong một "
    "khóa học — dịch xuyên suốt nhưng đừng để ngữ cảnh của bài giảng này lẫn sang bài giảng khác."
)

# Nếu 1 bài thiếu quá tỉ lệ này -> chặn, không bắt đầu chạy cả khóa học. Cùng
# ngưỡng số với cảnh báo (không chặn) trong app/dub_helpers.py::apply_manual_translation
# — ở đây MỘT LẦN bấm cam kết 15-20+ phút TTS không giám sát nên nâng thành chốt chặn cứng.
_MISSING_LECTURE_HARD_CAP_RATIO = 0.2


def _live_sync_urls(sync_id: Optional[str]) -> dict:
    if not sync_id:
        return {}
    return {
        "audio_url": f"/api/live-sync/{sync_id}/audio",
        "manifest_url": f"/api/live-sync/{sync_id}/manifest",
    }


async def _segment_one_lecture(
    url: str,
    cookies_file: Optional[str],
    user_agent: Optional[str],
    ffmpeg_exe: str,
    source: str = "linkedin_learning",
) -> list[dict]:
    """Tải phụ đề 1 bài rồi phân đoạn ĐÚNG các bước run_live_sync_job thực
    hiện trước khi dịch — để số [n] lúc export khớp số segment thực tế lúc
    import chạy thật. Trả [] nếu bài này không có phụ đề (bị bỏ qua, không
    làm hỏng cả lần export)."""
    import tempfile

    from app.dub_helpers import (
        is_live_sync_packing_enabled,
        merge_short_segments,
        pack_segments,
        parse_subtitle_file,
        split_long_segments,
    )
    from app.downloader import download_subtitles_only

    with tempfile.TemporaryDirectory(prefix="li_translate_export_") as tmp_dir:
        sub_file = await download_subtitles_only(
            url=url, output_dir=tmp_dir, ffmpeg_path=ffmpeg_exe,
            cookies_file=cookies_file, user_agent=user_agent, source=source,
        )
        if not sub_file:
            return []
        segments = parse_subtitle_file(sub_file)
        if not segments:
            return []
        segments = split_long_segments(segments, max_ms=12_000)
        segments = merge_short_segments(segments)
        if is_live_sync_packing_enabled():
            segments = pack_segments(segments, always_attach_packed_from=True)
        return segments



def batch_settings(tts_engine_in, voice_in, content_mode_in, create_quiz_in) -> dict:
    """Chuẩn hóa thiết lập giọng/chế độ của một lô — giá trị lạ rơi về mặc định."""
    from app.dub_helpers import list_preset_voices

    engine = tts_engine_in if tts_engine_in in ("vieneu", "edge_tts") else "vieneu"
    valid_voices = {v["name"] for v in list_preset_voices()}
    chosen_voice = voice_in if (voice_in and voice_in in valid_voices) else None
    valid_modes = {"default", "education", "coding", "documentary", "drama"}
    chosen_mode = content_mode_in if (content_mode_in and content_mode_in in valid_modes) else "default"
    return {
        "target_language": "vi",
        "tts_engine": engine,
        "voice": chosen_voice or "",
        "content_mode": chosen_mode,
        "translation_mode": "manual_batch",
        "quiz_enabled": create_quiz_in != "off",
    }


def new_lecture_entry(item: dict, start: int, count: int) -> dict:
    return {
        "lecture_id": item["lecture_id"],
        "title": item["title"],
        "order": item["order"],
        "chapter": item.get("chapter"),
        "url": item["url"],
        "source": item.get("source") or "linkedin_learning",
        "global_start_index": start,
        "global_end_index": start + count - 1,
        "segment_count": count,
        "status": "pending",
        "sync_id": None,
        "error": None,
        "current_stage": None,
        "current_message": None,
        "updated_at": None,
        "translation_text": None,
    }


async def build_batch_lectures(items: list[dict], segmenter) -> tuple[list[dict], list[str], int]:
    """Phân đoạn từng bài theo thứ tự, đánh số [n] LIÊN TỤC xuyên các bài và
    chèn dòng mốc "<<< BÀI i/N ... >>>" trước mỗi bài có phụ đề.

    Dùng chung cho "dịch cả khóa LinkedIn" và "dịch theo danh sách link"
    — cùng định dạng file nên cùng một endpoint import cắt lại được.
    Trả (lectures, body_lines, total_segments)."""
    lectures: list[dict] = []
    body_parts: list[str] = []
    global_index = 0
    total = len(items)
    for item in items:
        segments = await segmenter(item)
        start = global_index + 1
        count = len(segments)
        lectures.append(new_lecture_entry(item, start, count))
        if count > 0:
            body_parts.append(_MARKER_TPL.format(
                order=item["order"], total=total, title=item["title"],
                start=start, end=global_index + count, count=count,
            ))
            body_parts.extend(f"[{start + i}] {seg['text'].strip()}" for i, seg in enumerate(segments))
        global_index += count
    return lectures, body_parts, global_index


@router.post("/api/linkedin-learning/translate-batch/export")
async def export_translate_batch(request: Request):
    from app.main import FFMPEG_EXE

    form = await request.form()
    raw_url = str(form.get("url") or "").strip()
    cookie_ref = form.get("cookie_ref") or None
    cookies = form.get("cookies") or None
    tts_engine_in = form.get("tts_engine")
    voice_in = form.get("voice")
    content_mode_in = form.get("content_mode")
    create_quiz_in = form.get("create_quiz")

    if not raw_url or not is_linkedin_learning_url(raw_url):
        raise HTTPException(status_code=400, detail="Cần một URL LinkedIn Learning hợp lệ.")

    cookies_file, user_agent = await _resolve_cookies(cookie_ref, cookies)

    try:
        curriculum = await fetch_linkedin_course_curriculum(raw_url, cookies_file, user_agent)
    except LinkedInCurriculumFetchError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    if not curriculum.items:
        raise HTTPException(status_code=404, detail="Không tìm thấy bài giảng nào trong khóa học này.")

    items = [
        {"lecture_id": item.lecture_id, "title": item.title, "order": item.order,
         "chapter": item.chapter, "url": item.url, "source": "linkedin_learning"}
        for item in curriculum.items
    ]

    async def _segmenter(item: dict) -> list[dict]:
        return await _segment_one_lecture(item["url"], cookies_file, user_agent, FFMPEG_EXE)

    lectures, body_parts, global_index = await build_batch_lectures(items, _segmenter)
    total = len(items)

    if global_index == 0:
        raise HTTPException(
            status_code=404,
            detail="Không lấy được phụ đề cho bất kỳ bài giảng nào trong khóa học này.",
        )

    preamble = _EXPORT_PREAMBLE.format(total_segments=global_index, total_lectures=total)
    export_text = preamble + "\n\n" + "\n".join(body_parts) + "\n"

    settings = batch_settings(tts_engine_in, voice_in, content_mode_in, create_quiz_in)
    state = batches.new_translate_batch_state(
        course_id=curriculum.course_id,
        course_url=raw_url,
        course_title=curriculum.course_title,
        cookie_ref=cookie_ref,
        settings=settings,
        lectures=lectures,
        total_segments=global_index,
    )
    state["export_lines"] = body_parts  # để chia đợt gửi ChatGPT (chatgpt-chunks)

    from app.main import OUTPUT_DIR
    batches.save_translate_batch(OUTPUT_DIR, state)

    return {
        "course_id": curriculum.course_id,
        "course_title": curriculum.course_title,
        "total_lectures": total,
        "total_segments": global_index,
        "export_text": export_text,
        "export_filename": f"{_safe_filename(curriculum.course_title or curriculum.course_id, 60)}_transcript.txt",
    }


@router.get("/api/linkedin-learning/translate-batch")
async def list_translate_batches():
    from app.main import OUTPUT_DIR

    idx = batches.load_translate_batches_index(OUTPUT_DIR)
    return {"courses": list(idx.values())}


@router.get("/api/linkedin-learning/translate-batch/lookup")
async def lookup_translate_batch(url: str):
    """Opportunistic lookup so the frontend can find an already-exported
    batch for a URL without forcing the user through export again — e.g.
    after a page reload, or when the user pastes a different lecture URL
    from a course whose transcript was already exported earlier. Matches on
    the COURSE url (lesson slug stripped), not the exact lesson URL, since
    export itself accepts any lesson URL belonging to the course. Pure
    string normalization (`course_url_from_lesson_url`) — no network call,
    no cookies needed, so this is safe to call on every keystroke.

    MUST be registered before GET .../translate-batch/{course_id} below —
    otherwise "lookup" would be swallowed as a course_id path param and this
    route would never be reached.
    """
    from app.main import OUTPUT_DIR

    try:
        normalized = course_url_from_lesson_url(url)
    except LinkedInCurriculumFetchError:
        raise HTTPException(status_code=404, detail="Không nhận diện được khóa học từ URL này.")

    idx = batches.load_translate_batches_index(OUTPUT_DIR)
    for summary in idx.values():
        try:
            if course_url_from_lesson_url(summary.get("course_url") or "") == normalized:
                return summary
        except LinkedInCurriculumFetchError:
            continue
    raise HTTPException(status_code=404, detail="Chưa từng xuất transcript cho khóa học này.")


@router.get("/api/linkedin-learning/translate-batch/{course_id}")
async def get_translate_batch_detail(course_id: str):
    from app.main import OUTPUT_DIR

    state = batches.load_translate_batch(OUTPUT_DIR, course_id)
    if state is None:
        raise HTTPException(status_code=404, detail="Course not found")

    lectures = [
        {**lecture, **_live_sync_urls(lecture.get("sync_id"))}
        for lecture in state["lectures"]
    ]
    return {**state, "lectures": lectures}


@router.post("/api/linkedin-learning/translate-batch/{course_id}/import")
async def import_translate_batch(course_id: str, request: Request):
    from app.dub_helpers import parse_numbered_lines
    from app.linkedin_translate_batch import run_lecture_translate_batch, running_translate_batches, track_translate_batch_task
    from app.main import BASE_DIR, OUTPUT_DIR, cookie_refs

    state = batches.load_translate_batch(OUTPUT_DIR, course_id)
    if state is None:
        raise HTTPException(status_code=404, detail="Course not found")

    body = await request.json()
    translation_text = str(body.get("translation") or "")
    if not translation_text.strip():
        raise HTTPException(status_code=400, detail="Translation text is empty")

    parsed = parse_numbered_lines(translation_text)
    if not parsed:
        raise HTTPException(status_code=400, detail="Không tìm thấy dòng nào có dạng [n] text")

    report = []
    per_lecture_local_text: dict[str, str] = {}
    for lecture in state["lectures"]:
        start = lecture["global_start_index"]
        end = lecture["global_end_index"]
        expected = lecture["segment_count"]
        local_lines = []
        provided_count = 0
        for global_n in range(start, end + 1):
            local_n = global_n - start + 1
            text = parsed.get(global_n, "")
            if text:
                provided_count += 1
            local_lines.append(f"[{local_n}] {text}")
        missing = expected - provided_count
        report.append({
            "lecture_id": lecture["lecture_id"], "title": lecture["title"],
            "expected": expected, "provided": provided_count, "missing": missing,
        })
        per_lecture_local_text[lecture["lecture_id"]] = "\n".join(local_lines)

    failing = [
        r for r in report
        if r["expected"] > 0 and r["missing"] > r["expected"] * _MISSING_LECTURE_HARD_CAP_RATIO
    ]
    if failing:
        raise HTTPException(status_code=422, detail={
            "message": (
                "Bản dịch dán vào thiếu quá nhiều dòng ở một hoặc nhiều bài giảng — "
                "kiểm tra lại trước khi bắt đầu xử lý cả khóa học."
            ),
            "lectures": report,
        })

    for lecture_id, local_text in per_lecture_local_text.items():
        batches.set_lecture_translation(OUTPUT_DIR, course_id, lecture_id, local_text)

    state = batches.load_translate_batch(OUTPUT_DIR, course_id)
    state["translation_status"] = "imported"
    batches.save_translate_batch(OUTPUT_DIR, state)

    from app.linkedin_translate_batch import translate_batch_tasks
    existing_task = translate_batch_tasks.get(course_id)
    if course_id in running_translate_batches or (existing_task and not existing_task.done()):
        return {"status": "already_running", "course_id": course_id, "lectures": report}

    task = asyncio.create_task(run_lecture_translate_batch(OUTPUT_DIR, BASE_DIR, course_id, cookie_refs))
    track_translate_batch_task(course_id, task)

    return {"status": "started", "course_id": course_id, "total_lectures": len(report), "lectures": report}


@router.post("/api/linkedin-learning/translate-batch/{course_id}/resume")
async def resume_translate_batch(course_id: str):
    from app.linkedin_translate_batch import run_lecture_translate_batch, running_translate_batches, track_translate_batch_task, translate_batch_tasks
    from app.main import BASE_DIR, OUTPUT_DIR, cookie_refs

    state = batches.load_translate_batch(OUTPUT_DIR, course_id)
    if state is None:
        raise HTTPException(status_code=404, detail="Course not found")
    existing_task = translate_batch_tasks.get(course_id)
    if course_id in running_translate_batches or (existing_task and not existing_task.done()):
        raise HTTPException(status_code=409, detail="Translate batch is already running")

    task = asyncio.create_task(run_lecture_translate_batch(OUTPUT_DIR, BASE_DIR, course_id, cookie_refs))
    track_translate_batch_task(course_id, task)
    return batches.load_translate_batches_index(OUTPUT_DIR).get(course_id)


@router.post("/api/linkedin-learning/translate-batch/{course_id}/cancel")
async def cancel_translate_batch(course_id: str):
    """Mirrors POST /api/courses/{course_id}/batch/cancel's response contract."""
    from app.linkedin_translate_batch import translate_batch_tasks

    task = translate_batch_tasks.get(course_id)
    if task and not task.done():
        task.cancel()
        return {"status": "cancelling", "message": "Đang hủy tiến trình dịch cả khóa học..."}
    return {"status": "inactive", "message": "Không có tiến trình nào đang chạy cho khóa học này."}
