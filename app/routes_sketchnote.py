"""Endpoint sketchnote + video bài giảng cho một lô dịch (xem ``app/sketchnote.py``)."""
from __future__ import annotations

import asyncio
import os

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse

from app import linkedin_translate_batches as batches
from app import sketchnote

router = APIRouter()

_MAX_UPLOAD_BODY = 30 * 1024 * 1024
_NO_CACHE = {"Cache-Control": "no-store"}


def _load_state(batch_id: str) -> dict:
    from app.main import OUTPUT_DIR

    if not sketchnote.BATCH_ID_RE.fullmatch(batch_id or ""):
        raise HTTPException(status_code=400, detail="Mã lô không hợp lệ.")
    state = batches.load_translate_batch(OUTPUT_DIR, batch_id)
    if state is None:
        raise HTTPException(status_code=404, detail="Không tìm thấy lô dịch này.")
    return state


def _lecture(state: dict, order: int) -> dict:
    lecture = sketchnote.find_lecture(state, order)
    if lecture is None:
        raise HTTPException(status_code=404, detail=f"Lô không có bài số {order}.")
    return lecture


@router.get("/api/translate-batch/{batch_id}/sketchnotes")
async def list_sketchnotes(batch_id: str):
    """Trạng thái ảnh/video từng bài + prompt vẽ sketchnote (extension dùng làm danh sách việc)."""
    from app.main import OUTPUT_DIR

    state = _load_state(batch_id)
    ordered = sorted(state.get("lectures") or [], key=lambda x: int(x.get("order", 0)))
    lectures = await asyncio.to_thread(
        lambda: [sketchnote.lecture_status(OUTPUT_DIR, state, lec) for lec in ordered]
    )
    return {
        "batch_id": batch_id,
        "course_title": state.get("course_title"),
        "lectures": lectures,
        "has_module_video": sketchnote.module_video_path(OUTPUT_DIR, batch_id).is_file(),
    }


@router.post("/api/translate-batch/{batch_id}/sketchnotes/{order}")
async def upload_sketchnote(batch_id: str, order: int, request: Request):
    """Body JSON ``{"image": "data:image/png;base64,..."}`` (extension hoặc dashboard)."""
    from app.main import OUTPUT_DIR

    state = _load_state(batch_id)
    _lecture(state, order)
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
        # Chặn POST "text/plain" từ trang lạ (không cần preflight CORS) ghi đè ảnh.
        raise HTTPException(status_code=415, detail="Body phải là application/json.")
    try:
        declared = int(request.headers.get("content-length") or 0)
    except ValueError:
        raise HTTPException(status_code=400, detail="Content-Length không hợp lệ.")
    if declared > _MAX_UPLOAD_BODY:
        raise HTTPException(status_code=413, detail="Ảnh quá lớn (tối đa 20MB).")
    try:
        body = await request.json()
    except ValueError:
        raise HTTPException(status_code=400, detail="Body phải là JSON {\"image\": \"data:image/...\"}.")
    try:
        data = sketchnote.decode_image_payload((body or {}).get("image"))
        # Giải mã + nén PNG mất vài giây với ảnh lớn: chạy ngoài event loop để
        # live sync / SSE không bị khựng.
        path = await asyncio.to_thread(sketchnote.save_image, OUTPUT_DIR, batch_id, order, data)
    except sketchnote.SketchnoteError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return {"ok": True, "order": order, "bytes": path.stat().st_size, "version": int(path.stat().st_mtime)}


@router.get("/api/translate-batch/{batch_id}/sketchnotes/{order}/image")
async def sketchnote_image(batch_id: str, order: int):
    from app.main import OUTPUT_DIR

    _lecture(_load_state(batch_id), order)
    path = sketchnote.image_path(OUTPUT_DIR, batch_id, order)
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Bài này chưa có ảnh sketchnote.")
    return FileResponse(path, media_type="image/png", headers=_NO_CACHE)


@router.get("/api/translate-batch/{batch_id}/sketchnotes/{order}/video")
async def sketchnote_video(batch_id: str, order: int):
    from app.main import OUTPUT_DIR

    _lecture(_load_state(batch_id), order)
    path = sketchnote.lecture_paths(OUTPUT_DIR, batch_id, order)["video"]
    if not os.path.isfile(path):
        raise HTTPException(status_code=404, detail="Chưa có video bài giảng cho bài này.")
    return FileResponse(path, media_type="video/mp4", filename=f"{batch_id}_bai_{order:02d}.mp4")


@router.get("/api/translate-batch/{batch_id}/module-video")
async def module_video(batch_id: str):
    from app.main import OUTPUT_DIR

    _load_state(batch_id)
    path = sketchnote.module_video_path(OUTPUT_DIR, batch_id)
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Chưa ghép video toàn bộ.")
    return FileResponse(path, media_type="video/mp4", filename=f"{batch_id}_toan_bo.mp4")


@router.post("/api/translate-batch/{batch_id}/lecture-video-brief")
async def lecture_video_brief(batch_id: str):
    """Ghi brief.json và trả prompt để người dùng dán vào Claude Code."""
    from app.main import OUTPUT_DIR

    state = _load_state(batch_id)
    brief, skipped = await asyncio.to_thread(sketchnote.build_brief, OUTPUT_DIR, state)
    if not brief["lectures"]:
        raise HTTPException(
            status_code=409,
            detail={"message": "Chưa có bài nào đủ ảnh sketchnote + giọng lồng tiếng.", "skipped": skipped},
        )
    path = sketchnote.write_brief(OUTPUT_DIR, brief)
    return {
        "brief_path": str(path),
        "ready": [lec["order"] for lec in brief["lectures"]],
        "skipped": skipped,
        "prompt": sketchnote.claude_prompt(brief, path, skipped),
    }
