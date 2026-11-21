"""Preset cho nút "Lồng tiếng 1 chạm" của extension (POST /api/quick-dub).

Người dùng không quen công cụ chỉ bấm icon extension trên trang đang xem.
Server tự chọn cấu hình thay họ, bám đúng mặc định của dashboard, trừ MỘT
điểm bắt buộc: dịch luôn tự động. Mặc định dashboard là dịch tay (job dừng
ở awaiting_translation chờ dán bản dịch) — với người chỉ bấm một lần, job
đó sẽ treo vĩnh viễn.
"""
import os
from typing import Dict, Iterable, Optional

from app import ai_client

# Người dùng đang đứng ngay trên trang có video, nên mọi nguồn web đều phát
# trực tiếp (Live Sync): extension tự nạp bảng phát lên trang và gọi server qua
# background (không vướng CORS). Chỉ file trên máy mới xuất _vi.mp4.
VIDEO_ONLY_SOURCES = frozenset({"local"})

# Giọng theo giới tính người dùng chọn trong popup. Có thể đổi bằng env mà
# không phải sửa extension.
DEFAULT_VOICE_BY_GENDER = {"female": "Ngọc Linh", "male": "Gia Bảo"}
_GENDER_LABEL = {"female": "nữ", "male": "nam"}

# Nguồn cần phiên đăng nhập — chỉ những nguồn này mới nhận cookies từ
# extension, tránh ghi cookies của trang bất kỳ xuống đĩa.
COOKIE_SOURCES = frozenset({"udemy", "instagram", "linkedin_learning"})

TERMINAL_STATUSES = frozenset({"done", "error"})


def ai_is_available() -> bool:
    return ai_client.is_available()


def choose_output_mode(source: str) -> str:
    return "video" if source in VIDEO_ONLY_SOURCES else "live_sync"


def pick_voice(gender: Optional[str], voices: Iterable[dict]) -> Optional[str]:
    """Tên giọng preset cho giới tính đã chọn; None = để server dùng mặc định.

    Ưu tiên giọng cấu hình (env QUICK_DUB_VOICE_FEMALE/MALE hoặc mặc định ở
    trên) nếu nó thật sự tồn tại, không thì giọng preset đầu tiên cùng giới.
    """
    if gender not in DEFAULT_VOICE_BY_GENDER:
        return None
    presets = [v for v in voices if not v.get("is_custom")]
    names = {v.get("name") for v in presets}
    preferred = os.getenv(f"QUICK_DUB_VOICE_{gender.upper()}") or DEFAULT_VOICE_BY_GENDER[gender]
    if preferred in names:
        return preferred
    label = _GENDER_LABEL[gender]
    for voice in presets:
        if str(voice.get("gender", "")).strip().lower() == label:
            return voice.get("name")
    return None


def build_quick_dub_form(source: str, ai_available: bool, voice: Optional[str] = None) -> Dict[str, str]:
    """Các trường form gửi vào create_job; trường không có = mặc định server."""
    form = {
        "output_mode": choose_output_mode(source),
        "tts_engine": "vieneu",
        "use_cache": "on",
    }
    if voice:
        form["voice"] = voice
    if ai_available:
        form["ai_auto"] = "on"
    else:
        form["auto_translate"] = "on"
    return form


def find_running_job(jobs: dict, download_url: str):
    """Job chưa xong cho đúng URL này — bấm lại không tạo job trùng."""
    for job in jobs.values():
        if job.download_url == download_url and job.status not in TERMINAL_STATUSES:
            return job
    return None


def latest_job_for_url(jobs: dict, download_url: str):
    """Job đang chạy cho URL này, không có thì job gần nhất (để popup báo xong/lỗi)."""
    running = find_running_job(jobs, download_url)
    if running:
        return running
    for job in reversed(list(jobs.values())):
        if job.download_url == download_url:
            return job
    return None


def latest_done_snapshot_for_url(output_dir: str, download_url: str) -> Optional[dict]:
    """Job ĐÃ XONG mới nhất cho URL này trong lịch sử đã lưu đĩa.

    Bộ nhớ ``jobs`` mất sạch mỗi lần server khởi động lại; không có bước này
    popup sẽ coi một video đã lồng tiếng xong là "chưa có gì" (và không hiện
    được nút Đăng lên YouTube).
    """
    from app import jobs_store

    if not download_url:
        return None
    matches = [
        entry for entry in jobs_store.load_jobs_index(output_dir).values()
        if isinstance(entry, dict)
        and entry.get("status") == "done"
        and download_url in (entry.get("source_url"), entry.get("url"))
    ]
    for entry in sorted(matches, key=lambda e: str(e.get("updated_at") or e.get("created_at") or ""), reverse=True):
        snapshot = jobs_store.load_job_snapshot(output_dir, str(entry.get("id")))
        if snapshot:
            return snapshot
    return None
