"""Chạy lại một bản lồng tiếng live-sync DỞ DANG mà không mất công đã làm.

Vì sao cần: khi TTS dừng giữa chừng (mất điện / hủy / server chết), manifest
để lại vẫn giữ **bản dịch của TOÀN BỘ cue** — thực tế gặp: 1977/1977 cue đã
dịch xong nhưng chỉ 228 kịp tổng hợp giọng. Với job chế độ dịch tay, bắt người
dùng dán lại 1977 dòng chỉ vì TTS dừng dở là vô lý; còn với job AI-auto thì đó
là tiền gọi API bị đốt lại lần hai.

Hai thứ cần khôi phục, nằm ở hai chỗ khác nhau:
  * **Bản dịch** — trong `manifest.json` của artifact (field `translation`
    mỗi segment).
  * **Cấu hình** (giọng, engine, chế độ nội dung...) — KHÔNG có trong manifest
    (nó chỉ lưu `settings_hash`), mà nằm trong **job snapshot**
    (`app/jobs_store.py`, field `settings`). Phải nối artifact → job qua URL.
"""
from __future__ import annotations

from typing import Any, Optional

# Chỉ những khóa mà POST /api/jobs thực sự nhận. Chép cả snapshot vào form sẽ
# gửi kèm rác (source, output_file...) mà endpoint lặng lẽ bỏ qua.
_REPLAYABLE_SETTINGS = (
    "tts_engine",
    "voice",
    "content_mode",
    "emphasis_strength",
    "clone_voice",
    "auto_translate",
    "ai_auto",
    "create_quiz",
    "create_presentation",
    "output_mode",
)


def stored_translation_text(output_dir: str, sync_id: str) -> tuple[Optional[str], int]:
    """Dựng lại chuỗi ``[n] bản dịch`` từ manifest cũ để nạp qua
    `apply_manual_translation` — đúng định dạng mà luồng dán tay vẫn dùng, nên
    không cần đường đi riêng nào trong pipeline.

    Trả `(None, 0)` nếu manifest không đọc được hoặc chưa cue nào có bản dịch.

    QUAN TRỌNG: số trả về PHẢI là số câu ở đúng giai đoạn "packed" (trước khi
    `realign_segments_by_punctuation` chạy) — đây là giai đoạn duy nhất người
    gọi (resume-hook trong `main.py`) có thể so tất định với `len(segments)`
    của lần chạy mới, vì lần chạy mới cũng đang ở đúng giai đoạn đó khi thực
    hiện phép so sánh. Manifest chỉ lưu bản CUỐI CÙNG (sau realign) ở
    `segments[].translation`/`segments_total` — số này gần như KHÔNG BAO GIỜ
    khớp `len(segments)` packed của một lần chạy khác, dù phụ đề gốc giống hệt
    nhau, vì realign chủ động đổi số câu (ví dụ thực tế: 1243 packed vs 1977
    sau realign, cùng một video). Vì vậy ưu tiên đọc `packed_translations` +
    `packed_segment_count` (thêm vào manifest cùng đợt vá lỗi này); chỉ rơi
    xuống `segments[].translation` cho manifest CŨ chưa có hai trường này —
    trường hợp đó resume tự động vẫn sẽ không khớp (đã biết, không phải lỗi
    mới), nhưng không được coi nhầm cặp cũ đó là dữ liệu hợp lệ để so sánh.
    """
    from app.routes_live_sync_artifacts import _read_manifest_lenient
    from app import live_sync as ls

    art_dir = ls.artifact_dir(output_dir, sync_id)
    if art_dir is None:
        return None, 0
    manifest = _read_manifest_lenient(art_dir / "manifest.json")
    if not manifest:
        return None, 0

    packed_translations = manifest.get("packed_translations")
    packed_count = manifest.get("packed_segment_count")
    if isinstance(packed_translations, list) and isinstance(packed_count, int) and packed_translations:
        lines = []
        translated = 0
        for i, text in enumerate(packed_translations, start=1):
            text = str(text or "").strip()
            if text:
                translated += 1
            lines.append(f"[{i}] {text}")
        if translated == 0:
            return None, packed_count
        return "\n".join(lines), packed_count

    # Manifest cũ (trước bản vá này) — không có snapshot packed, dùng bản
    # cuối cùng như trước. Số trả về là số câu SAU realign, không khớp được
    # với lần chạy mới đang ở giai đoạn packed; xem docstring ở trên.
    segments = manifest.get("segments") or []
    if not segments:
        return None, 0

    lines = []
    translated = 0
    for i, seg in enumerate(segments, start=1):
        text = str((seg or {}).get("translation") or "").strip()
        if text:
            translated += 1
        # Giữ nguyên cả dòng rỗng: apply_manual_translation tự bù dòng thiếu
        # bằng Google Translate, nhưng chỉ khi số thứ tự vẫn thẳng hàng.
        lines.append(f"[{i}] {text}")

    if translated == 0:
        return None, len(segments)
    return "\n".join(lines), len(segments)


def recover_job_settings(output_dir: str, source_url: str) -> Optional[dict[str, Any]]:
    """Tìm job snapshot gần nhất của `source_url` và trả về bộ cấu hình có thể
    phát lại. Trả None nếu không có snapshot nào — khi đó UI phải để người dùng
    tự chọn thay vì đoán bừa."""
    from app import jobs_store
    from app import live_sync as ls

    if not source_url:
        return None
    target = ls.normalize_lecture_url(source_url)

    # Index chỉ chứa BẢN TÓM TẮT (không có `settings`), nên dùng nó để lọc theo
    # URL trước rồi mới đọc snapshot đầy đủ của ứng viên tốt nhất — tránh mở
    # hàng trăm file chỉ để tìm một bộ cấu hình.
    best_id: Optional[str] = None
    best_at = ""
    for job_id, summary in (jobs_store.load_jobs_index(output_dir) or {}).items():
        raw = str((summary or {}).get("source_url") or (summary or {}).get("url") or "")
        if not raw or ls.normalize_lecture_url(raw) != target:
            continue
        at = str(summary.get("updated_at") or summary.get("created_at") or "")
        if best_id is None or at > best_at:
            best_id, best_at = job_id, at

    if best_id is None:
        return None
    snapshot = jobs_store.load_job_snapshot(output_dir, best_id)
    settings = (snapshot or {}).get("settings")
    if not isinstance(settings, dict):
        return None
    return {k: settings[k] for k in _REPLAYABLE_SETTINGS if k in settings}
