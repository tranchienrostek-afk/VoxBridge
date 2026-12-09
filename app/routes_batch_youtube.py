"""API: đăng mọi video đã lồng tiếng của một lô lên YouTube, dọn file sau mỗi video.

``POST /api/translate-batch/{id}/youtube`` ``{"privacy": "private", "follow": true}``
chạy nền tuần tự (một video một lúc cho cả server). ``follow`` = chờ các bài
đang lồng tiếng xong rồi đăng tiếp, tới khi lô hết bài. Poll bằng ``GET`` cùng path.
"""
from __future__ import annotations

import asyncio
from typing import Any, Optional

from fastapi import APIRouter, Body, HTTPException

from app import batch_youtube as by
from app import linkedin_translate_batches as batches
from app import youtube_external
from app.youtube_publish import WATCH_URL, YouTubePublishError, build_video_metadata

router = APIRouter()

FOLLOW_POLL_SECONDS = 60
QUOTA_RETRY_SECONDS = 3600
MAX_QUOTA_WAITS = 24 * 14  # ~2 tuần chờ hạn mức thì mới bỏ cuộc
_status: dict[str, dict] = {}
_tasks: dict[str, asyncio.Task] = {}
_publish_lock: Optional[asyncio.Lock] = None


def _lock() -> asyncio.Lock:
    global _publish_lock
    if _publish_lock is None:
        _publish_lock = asyncio.Lock()
    return _publish_lock


def _dirs() -> tuple[str, str]:
    from app.main import DOWNLOADS_DIR, OUTPUT_DIR

    return OUTPUT_DIR, DOWNLOADS_DIR


def _set_lecture_youtube(output_dir: str, batch_id: str, lecture_id: str, url: str) -> None:
    # Đồng bộ, không await ở giữa: không chen vào lần ghi của orchestrator (cùng event loop).
    state = batches.load_translate_batch(output_dir, batch_id)
    if state is None:
        return
    for lecture in state["lectures"]:
        if lecture["lecture_id"] == lecture_id:
            lecture["youtube_url"] = url
            break
    batches.save_translate_batch(output_dir, state)


async def _publish_one(batch_id: str, state: dict, lecture: dict, privacy: str, status: dict) -> None:
    from app.routes_youtube import PublishSource, render_publish_video

    output_dir, downloads_dir = _dirs()
    sync_id, url = lecture["sync_id"], lecture.get("url") or ""

    def update(stage: str, progress: int, message: str) -> None:
        status.update(stage=stage, progress=progress, message=f"Bài {lecture.get('order')}: {message}")

    plan = PublishSource(kind="live_sync", render_name=f"livesync_{sync_id}_youtube.mp4",
                         source_url=url, sync_id=sync_id)
    render_path, _ = await render_publish_video(sync_id, plan, lecture.get("source") or "coursera", update)

    expected = (state.get("youtube_publish") or {}).get("channel")
    if expected:
        current = (await asyncio.to_thread(youtube_external.check_connection, True)).get("channel")
        if current != expected:
            raise YouTubePublishError(f"Công cụ upload đang đăng nhập kênh khác ({current}), không phải {expected}.")
    update("uploading", 60, "Đang upload lên YouTube...")
    metadata = build_video_metadata(by.publish_title(state, lecture), source_url=url,
                                    description=by.publish_description(state, lecture), privacy=privacy)
    video_id = await asyncio.to_thread(youtube_external.upload_with_tool, render_path, metadata, None)
    watch = WATCH_URL.format(video_id=video_id)

    by.record_published(output_dir, batches.lecture_match_key(url), {
        "url": watch, "video_id": video_id, "title": metadata["snippet"]["title"],
        "batch_id": batch_id, "sync_id": sync_id, "privacy": metadata["status"]["privacyStatus"],
        "published_at": by.now_iso(),
    })
    _set_lecture_youtube(output_dir, batch_id, lecture["lecture_id"], watch)
    freed = await asyncio.to_thread(by.cleanup_after_publish, output_dir, downloads_dir, sync_id, url, render_path)
    status["freed_bytes"] += freed
    status["published"].append({"order": lecture.get("order"), "title": lecture.get("title"), "url": watch})
    print(f"[YOUTUBE] {batch_id} bài {lecture.get('order')} → {watch} (dọn {freed / 1e6:.0f} MB)", flush=True)


async def run_batch_publish(batch_id: str, privacy: str, follow: bool) -> None:
    status = _status[batch_id]
    output_dir, _ = _dirs()
    failed: set[str] = set()
    consecutive = 0
    try:
        while True:
            state = batches.load_translate_batch(output_dir, batch_id)
            if state is None:
                raise YouTubePublishError("Lô không còn tồn tại.")
            todo = [lec for lec in by.lectures_to_publish(state, by.load_registry(output_dir), batches.lecture_match_key)
                    if lec["lecture_id"] not in failed]
            if not todo:
                if follow and not by.is_batch_settled(state):
                    status.update(stage="waiting", message="Đã đăng hết bài xong; chờ bài tiếp theo lồng tiếng xong...")
                    await asyncio.sleep(FOLLOW_POLL_SECONDS)
                    continue
                break
            lecture = todo[0]
            try:
                async with _lock():
                    await _publish_one(batch_id, state, lecture, privacy, status)
                consecutive = 0
            except YouTubePublishError as exc:
                if by.is_quota_error(str(exc)):
                    # Hạn mức YouTube hồi theo ngày: chờ rồi thử lại, không bỏ lô.
                    status.update(stage="quota_wait", message=f"YouTube báo hết hạn mức upload, thử lại sau "
                                  f"{QUOTA_RETRY_SECONDS // 60} phút: {str(exc)[:200]}")
                    status["quota_hits"] = status.get("quota_hits", 0) + 1
                    if status["quota_hits"] > MAX_QUOTA_WAITS:
                        status.update(status="quota", message="Hết hạn mức YouTube quá lâu, đã dừng.")
                        return
                    await asyncio.sleep(QUOTA_RETRY_SECONDS)
                    continue
                failed.add(lecture["lecture_id"])
                status["errors"].append({"order": lecture.get("order"), "error": str(exc)[:400]})
                consecutive += 1
                if consecutive >= by.MAX_CONSECUTIVE_ERRORS:
                    status.update(status="error", message=f"Dừng sau {consecutive} lỗi liên tiếp: {exc}")
                    return
        status.update(status="done", stage=None, message=f"Đã đăng {len(status['published'])} video.")
    except Exception as exc:  # không để task nền chết im lặng
        print(f"[YOUTUBE] batch {batch_id} lỗi: {exc!r}", flush=True)
        status.update(status="error", message=f"Lỗi đăng lô: {exc}")


@router.post("/api/translate-batch/{batch_id}/youtube")
async def publish_batch(batch_id: str, payload: dict[str, Any] = Body(default_factory=dict)):
    output_dir, _ = _dirs()
    if batches.load_translate_batch(output_dir, batch_id) is None:
        raise HTTPException(status_code=404, detail="Không tìm thấy lô")
    running = _tasks.get(batch_id)
    if running and not running.done():
        return _status[batch_id]
    check = await asyncio.to_thread(youtube_external.check_connection, True)
    if not youtube_external.is_configured() or not check.get("connected"):
        raise HTTPException(status_code=409, detail="Công cụ upload YouTube chưa sẵn sàng hoặc phiên đăng nhập đã hết hạn.")

    payload = payload if isinstance(payload, dict) else {}
    privacy = str(payload.get("privacy") or "private")
    follow = bool(payload.get("follow", True))
    _remember_request(output_dir, batch_id, privacy, follow, check.get("channel"))
    return _launch(batch_id, privacy, follow, check.get("channel"))


def _remember_request(output_dir: str, batch_id: str, privacy: str, follow: bool, channel: Optional[str]) -> None:
    """Lưu yêu cầu đăng vào state lô: server khởi động lại thì tự chạy tiếp."""
    state = batches.load_translate_batch(output_dir, batch_id)
    if state is None:
        return
    # Ghim kênh: lần sau công cụ upload lỡ đăng nhập kênh khác thì không đăng nhầm.
    state["youtube_publish"] = {"privacy": privacy, "follow": follow, "channel": channel,
                                "requested_at": by.now_iso()}
    batches.save_translate_batch(output_dir, state)


def _launch(batch_id: str, privacy: str, follow: bool, channel: Optional[str]) -> dict:
    _status[batch_id] = {"status": "running", "stage": "queued", "message": "Đang chuẩn bị...",
                         "privacy": privacy, "follow": follow, "channel": channel,
                         "published": [], "errors": [], "freed_bytes": 0, "progress": 0}
    _tasks[batch_id] = asyncio.create_task(run_batch_publish(batch_id, privacy, follow))
    return _status[batch_id]


def resume_requested_publishes(output_dir: str) -> list[str]:
    """Chạy lại mọi lô đã được yêu cầu đăng mà còn việc. Trả danh sách id đã chạy lại."""
    registry = by.load_registry(output_dir)
    resumed = []
    for path in sorted(batches.translate_batches_root(output_dir).glob("*.json")):
        if path.name == batches.index_path(output_dir).name:
            continue
        state = batches.load_translate_batch(output_dir, path.stem)
        if not state or not by.needs_publish_resume(state, registry, batches.lecture_match_key):
            continue
        running = _tasks.get(path.stem)
        if running and not running.done():
            continue
        request = state["youtube_publish"]
        _launch(path.stem, str(request.get("privacy") or "private"), bool(request.get("follow")), None)
        resumed.append(path.stem)
    return resumed


@router.on_event("startup")
async def _resume_publishes_on_startup() -> None:
    import sys

    if "pytest" in sys.modules:
        return
    output_dir, _ = _dirs()
    try:
        resumed = resume_requested_publishes(output_dir)
    except Exception as exc:  # không chặn server khởi động
        print(f"[YOUTUBE] không chạy lại được hàng đăng: {exc!r}", flush=True)
        return
    if resumed:
        print(f"[YOUTUBE] chạy lại hàng đăng YouTube cho {len(resumed)} lô: {', '.join(resumed)}", flush=True)


@router.get("/api/translate-batch/{batch_id}/youtube")
async def batch_publish_status(batch_id: str):
    if batch_id in _status:
        return _status[batch_id]
    output_dir, _ = _dirs()
    state = batches.load_translate_batch(output_dir, batch_id)
    if state is None:
        raise HTTPException(status_code=404, detail="Không tìm thấy lô")
    published = [{"order": lec.get("order"), "title": lec.get("title"), "url": lec["youtube_url"]}
                 for lec in state["lectures"] if lec.get("youtube_url")]
    return {"status": "idle", "published": published, "errors": [], "freed_bytes": 0}
