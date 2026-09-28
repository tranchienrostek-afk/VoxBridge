"""Liệt kê và dọn các bản lồng tiếng live-sync DỞ DANG.

Vì sao cần: một job bị mất điện / bị hủy / server chết giữa chừng để lại
manifest "zombie" — `segments_ready < segments_total` (thực tế gặp: một video
YouTube dừng ở 228/1977 cue). Extension vẫn resolve ra nó và phát được ~2/3
đầu rồi im lặng, nên người dùng tưởng bản lồng tiếng hỏng mà không có chỗ nào
trong UI cho biết nó dở dang hay sửa được.

Tab "Lịch sử" (`/api/jobs/history`) chỉ biết về JOB, không biết gì về độ hoàn
chỉnh của ARTIFACT live-sync (không có sync_id, không có số cue). Module này
bổ sung đúng phần thiếu đó.

Tái dùng nguyên các helper sẵn có trong `app/live_sync.py`
(`live_sync_root`, `artifact_dir`, `load_manifest`, `manifest_is_complete`)
— `load_manifest` đã bắt sẵn JSONDecodeError nên manifest ghi dở lúc mất điện
trả về None thay vì làm sập cả danh sách.
"""
from __future__ import annotations

import os
import shutil
from typing import Any, Optional

from fastapi import APIRouter, HTTPException

router = APIRouter()


def _read_manifest_lenient(path) -> Optional[dict[str, Any]]:
    """Đọc manifest.json, khoan dung đúng mức `live_sync.load_manifest` khoan
    dung: file bị ghi đè kiểu cũ có thể là một JSON hoàn chỉnh + rác đuôi, cứu
    được bằng `raw_decode`. Chỉ file cụt GIỮA document mới thật sự bỏ đi.
    Khác `load_manifest` ở chỗ KHÔNG đòi file audio phải tồn tại."""
    import json

    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return None
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        try:
            data, _ = json.JSONDecoder().raw_decode(text)
        except json.JSONDecodeError:
            return None
    return data if isinstance(data, dict) else None


def _file_mtime(path) -> float:
    """Thời điểm sửa file, lấy TRỰC TIẾP từ đĩa.

    Không dùng `live_sync._manifest_mtime`: nó đọc khóa `manifest_path` mà chỉ
    `load_manifest` mới bơm vào manifest (live_sync.py:275). Manifest đọc bằng
    `_read_manifest_lenient` không có khóa đó nên hàm kia trả 0.0 cho MỌI bản,
    khiến danh sách sắp xếp hoàn toàn ngẫu nhiên."""
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def _audio_size(art_dir, manifest: dict[str, Any]) -> tuple[bool, int]:
    name = manifest.get("audio_filename")
    if not name:
        return False, 0
    path = art_dir / name
    if not path.is_file():
        return False, 0
    try:
        return True, path.stat().st_size
    except OSError:
        return True, 0


def _describe(output_dir: str, sync_id: str) -> Optional[dict[str, Any]]:
    from app import live_sync as ls

    art_dir = ls.artifact_dir(output_dir, sync_id)
    if art_dir is None or not art_dir.is_dir():
        return None

    # KHÔNG dùng ls.load_manifest ở đây: nó trả None cho CẢ hai trường hợp
    # "JSON hỏng" lẫn "mất file audio" (live_sync.py:271) — hợp lý cho resolver
    # (cả hai đều không phát được) nhưng ở màn sửa lỗi ta cần phân biệt, vì
    # cách xử lý khác nhau: mất audio thì chạy lại được, JSON cụt thì chỉ xóa.
    manifest_path = art_dir / "manifest.json"
    manifest = _read_manifest_lenient(manifest_path)
    if manifest is None:
        return {
            "sync_id": sync_id,
            "health": "corrupt",
            "source_url": None,
            "segments_ready": 0,
            "segments_total": 0,
            "percent": 0,
            "duration_seconds": None,
            "audio_exists": False,
            "audio_bytes": 0,
            "created_at": None,
            "mtime": _file_mtime(manifest_path),
        }

    segments = manifest.get("segments") or []
    total = manifest.get("segments_total")
    ready = manifest.get("segments_ready")
    # Manifest đời cũ không có bộ đếm -> đếm trực tiếp từ segments.
    if total is None:
        total = len(segments)
    if ready is None:
        ready = sum(1 for s in segments if s.get("ready"))
    try:
        total_i, ready_i = int(total), int(ready)
    except (TypeError, ValueError):
        total_i, ready_i = len(segments), len(segments)

    audio_exists, audio_bytes = _audio_size(art_dir, manifest)
    complete = ls.manifest_is_complete(manifest)
    # Bản dịch thường còn NGUYÊN dù TTS mới chạy được một phần (thực tế:
    # 1977/1977 cue đã dịch, chỉ 228 kịp tổng hợp giọng). Đây là thứ đắt nhất —
    # UI phải nói rõ nó không mất, nếu không người dùng tưởng phải dán lại.
    translated = sum(1 for s in segments if str((s or {}).get("translation") or "").strip())
    # Đủ cue nhưng mất file audio thì vẫn là hỏng, không phải "xong".
    health = "complete" if (complete and audio_exists) else "incomplete"

    return {
        "sync_id": sync_id,
        "health": health,
        "source_url": manifest.get("source_url") or manifest.get("normalized_lecture_url"),
        "lecture_id": manifest.get("lecture_id"),
        "segments_ready": ready_i,
        "segments_total": total_i,
        "translated_cues": translated,
        "percent": round(ready_i * 100 / total_i) if total_i else 0,
        "duration_seconds": manifest.get("duration_seconds"),
        "audio_exists": audio_exists,
        "audio_bytes": audio_bytes,
        "created_at": manifest.get("created_at"),
        "mtime": _file_mtime(manifest_path),
    }


@router.get("/api/live-sync/artifacts")
async def list_live_sync_artifacts(only_broken: bool = True):
    """Liệt kê artifact live-sync. Mặc định CHỈ trả về loại dở dang/hỏng —
    đó là thứ duy nhất người dùng cần hành động; bản hoàn chỉnh không cần
    hiện ra làm nhiễu tab Lịch sử (hiện có hơn 400 job)."""
    from app import live_sync as ls
    from app.main import OUTPUT_DIR

    root = ls.live_sync_root(OUTPUT_DIR)
    if not root.is_dir():
        return {"artifacts": [], "total_broken": 0, "reclaimable_bytes": 0}

    items: list[dict[str, Any]] = []
    for entry in root.iterdir():
        if not entry.is_dir():
            continue
        info = _describe(OUTPUT_DIR, entry.name)
        if info is None:
            continue
        if only_broken and info["health"] == "complete":
            continue
        items.append(info)

    items.sort(key=lambda x: x.get("mtime") or 0, reverse=True)
    broken = [i for i in items if i["health"] != "complete"]
    return {
        "artifacts": items,
        "total_broken": len(broken),
        "reclaimable_bytes": sum(i.get("audio_bytes") or 0 for i in broken),
    }


@router.get("/api/live-sync/artifacts/{sync_id}/resume-plan")
async def live_sync_resume_plan(sync_id: str):
    """Mọi thứ cần để chạy lại bản dở dang này mà KHÔNG bắt người dùng nhập lại.

    Frontend gọi cái này rồi POST thẳng /api/jobs kèm `resume_from_sync_id`,
    nên toàn bộ đường tạo job cũ (cookies, hàng đợi, bảng tiến độ) dùng lại
    nguyên vẹn — không có đường đi song song nào phải bảo trì thêm.
    """
    from app.live_sync_resume import recover_job_settings, stored_translation_text
    from app.main import OUTPUT_DIR

    info = _describe(OUTPUT_DIR, sync_id)
    if info is None:
        raise HTTPException(status_code=404, detail="Không tìm thấy bản lồng tiếng này.")

    url = info.get("source_url")
    _text, old_count = stored_translation_text(OUTPUT_DIR, sync_id)
    settings = recover_job_settings(OUTPUT_DIR, url) if url else None

    return {
        "sync_id": sync_id,
        "source_url": url,
        "settings": settings,                       # None = không tìm thấy job cũ
        "settings_recovered": settings is not None,
        "translated_cues": info.get("translated_cues", 0),
        "total_cues": old_count,
        # Chỉ hứa dùng lại bản dịch khi CÓ bản dịch. Số cue của lần chạy mới có
        # khớp hay không thì tới lúc chạy mới biết (phụ đề có thể đã đổi) —
        # run_live_sync_job tự kiểm rồi mới áp dụng, lệch thì dừng chờ dán tay.
        "can_reuse_translation": bool(info.get("translated_cues")),
    }


@router.delete("/api/live-sync/artifacts/{sync_id}")
async def delete_live_sync_artifact(sync_id: str):
    """Xóa hẳn một artifact dở dang. `artifact_dir` tự chặn path traversal
    (trả None cho sync_id không hợp lệ), và ta từ chối xóa bản HOÀN CHỈNH —
    người dùng chỉ nên dọn rác, không nên lỡ tay xóa bản đang dùng được."""
    from app import live_sync as ls
    from app.main import OUTPUT_DIR

    info = _describe(OUTPUT_DIR, sync_id)
    if info is None:
        raise HTTPException(status_code=404, detail="Không tìm thấy bản lồng tiếng này.")
    if info["health"] == "complete":
        raise HTTPException(
            status_code=400,
            detail="Bản này còn dùng tốt — chỉ xóa được bản dở dang hoặc hỏng.",
        )

    art_dir = ls.artifact_dir(OUTPUT_DIR, sync_id)
    if art_dir is None or not art_dir.is_dir():
        raise HTTPException(status_code=404, detail="Không tìm thấy thư mục artifact.")

    freed = info.get("audio_bytes") or 0
    shutil.rmtree(art_dir, ignore_errors=True)

    # Gỡ luôn mọi khóa trỏ tới sync_id này khỏi index, nếu không resolve vẫn
    # còn trỏ vào thư mục đã biến mất.
    try:
        index = ls.load_index(OUTPUT_DIR)
        pruned = {k: v for k, v in index.items() if v != sync_id}
        if len(pruned) != len(index):
            ls.save_index(OUTPUT_DIR, pruned)
    except OSError:
        pass

    return {"status": "deleted", "sync_id": sync_id, "freed_bytes": freed}
