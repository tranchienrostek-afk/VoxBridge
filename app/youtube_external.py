"""Upload qua công cụ YouTube có sẵn trên máy (vd. ``_math/tools/yt_upload_one.py``).

Dùng khi máy đã có một công cụ upload đăng nhập sẵn vào kênh: app chỉ gọi nó
như tiến trình con, KHÔNG đọc hay sao chép token của công cụ đó.

Mặc định dùng công cụ của skill ``youtube-upload`` (dự án ``_math``); ghi đè bằng .env:
  YOUTUBE_UPLOAD_PYTHON  python của công cụ (có googleapiclient)
  YOUTUBE_UPLOAD_TOOL    script upload: ``<video> --title --desc-file --privacy --category``,
                         in ``Upload: N%`` và ``https://youtu.be/<id>``
  YOUTUBE_UPLOAD_CHECK   (tuỳ chọn) script kiểm tra token, in ``OK <kênh>`` hoặc ``TOKEN_DEAD``
                         — bắt buộc nên có: tool upload sẽ bật trình duyệt và treo nếu token chết.
"""
from __future__ import annotations

import os
import re
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import Callable, Optional

from app.youtube_publish import YouTubePublishError

_CHECK_CACHE_SECONDS = 300
_CHECK_TIMEOUT_SECONDS = 60
_UPLOAD_TIMEOUT_SECONDS = 6 * 3600

_PROGRESS_RE = re.compile(r"Upload:\s*(\d{1,3})%")
_VIDEO_ID_RE = re.compile(r"youtu\.be/([A-Za-z0-9_-]{6,})")

_check_cache: dict = {}


# Mặc định = công cụ của skill ``youtube-upload`` trên máy này; env ghi đè được.
_DEFAULT_PATHS = {
    "YOUTUBE_UPLOAD_PYTHON": r"D:\desktop_folder\_math\.venv\Scripts\python.exe",
    "YOUTUBE_UPLOAD_TOOL": r"D:\desktop_folder\_math\tools\yt_upload_one.py",
    "YOUTUBE_UPLOAD_CHECK": str(Path.home() / ".claude" / "skills" / "youtube-upload" / "scripts" / "yt_check.py"),
}


def _env_path(name: str) -> Optional[str]:
    value = os.environ.get(name, "").strip().strip('"') or _DEFAULT_PATHS.get(name, "")
    return value if value and os.path.isfile(value) else None


def is_configured() -> bool:
    return bool(_env_path("YOUTUBE_UPLOAD_PYTHON") and _env_path("YOUTUBE_UPLOAD_TOOL"))


def _child_env() -> dict:
    return {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}


def parse_check_output(output: str) -> dict:
    for line in output.splitlines():
        line = line.strip()
        if line.startswith("OK "):
            return {"connected": True, "channel": line[3:].strip()}
        if line.startswith("TOKEN_DEAD"):
            return {"connected": False, "reason": "token_dead"}
    return {"connected": False, "reason": "unknown"}


def check_connection(force: bool = False) -> dict:
    """Token của công cụ còn dùng được không (cache 5 phút, tốn 1 đơn vị quota)."""
    script = _env_path("YOUTUBE_UPLOAD_CHECK")
    if script is None:
        # Không có script kiểm tra → coi như kết nối được; lỗi sẽ lộ ra lúc upload.
        return {"connected": True, "channel": None, "unchecked": True}
    if not force and _check_cache.get("at", 0) + _CHECK_CACHE_SECONDS > time.time():
        return _check_cache["result"]
    try:
        proc = subprocess.run(
            [_env_path("YOUTUBE_UPLOAD_PYTHON"), script],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=_CHECK_TIMEOUT_SECONDS, env=_child_env(),
        )
        result = parse_check_output((proc.stdout or "") + "\n" + (proc.stderr or ""))
    except (OSError, subprocess.TimeoutExpired) as exc:
        result = {"connected": False, "reason": f"check_failed: {exc}"}
    _check_cache.update(at=time.time(), result=result)
    return result


# ─── Đăng nhập lại (nút "🔑 Đăng nhập lại YouTube") ────────────────────────
# Chạy đúng lệnh đăng nhập của công cụ (skill youtube-upload §1): trình duyệt
# bật, chủ kênh chọn Gmail + Allow, công cụ tự ghi token của nó. App KHÔNG tự
# làm OAuth và không đọc token — chỉ bấm hộ lệnh, rồi kiểm tra lại kết nối.
_LOGIN_TIMEOUT_SECONDS = 300
_LOGIN_CODE = "from pipeline.youtube import get_service; get_service()"
_login_lock = threading.Lock()


def _new_login_state() -> dict:
    return {"proc": None, "started": 0.0, "state": "idle", "message": "", "channel": None}


_login: dict = _new_login_state()


def build_login_command() -> list[str]:
    return [_env_path("YOUTUBE_UPLOAD_PYTHON") or "python", "-c", _LOGIN_CODE]


def _login_view() -> dict:
    return {"state": _login["state"], "message": _login["message"], "channel": _login["channel"]}


def _finish_login(proc: subprocess.Popen, timed_out: bool) -> None:
    output = proc.stdout.read() if proc.stdout else ""
    _login["proc"] = None
    if timed_out:
        _login.update(state="error", channel=None,
                      message="Quá 5 phút chưa bấm Allow — đã huỷ. Bấm lại nút để thử lại.")
        return
    check = check_connection(force=True)
    if check.get("connected"):
        channel = check.get("channel")
        _login.update(state="done", channel=channel,
                      message=f"Đã kết nối kênh: {channel}" if channel else "Đã đăng nhập YouTube.")
        return
    tail = " | ".join(line.strip() for line in output.splitlines() if line.strip())[-300:]
    _login.update(state="error", channel=None,
                  message="Đăng nhập chưa thành công" + (f": {tail}" if tail else " — thử lại."))


def start_login() -> dict:
    """Bật lệnh đăng nhập của công cụ (không chặn). Đang chạy thì không bật lần 2."""
    if not is_configured():
        raise YouTubePublishError("Chưa cấu hình công cụ upload YouTube (YOUTUBE_UPLOAD_PYTHON/TOOL).")
    with _login_lock:
        proc = _login["proc"]
        if proc is not None and proc.poll() is None:
            return _login_view()
        tool = Path(_env_path("YOUTUBE_UPLOAD_TOOL"))
        _login["proc"] = subprocess.Popen(
            build_login_command(), cwd=str(tool.parent.parent), stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace", env=_child_env(),
        )
        _login.update(started=time.time(), state="running", channel=None,
                      message="Trình duyệt đã mở — chọn Gmail của kênh rồi bấm Allow.")
        return _login_view()


def login_status() -> dict:
    """Trạng thái lượt đăng nhập; chặn tối đa 1 lần kiểm tra token — gọi qua thread."""
    with _login_lock:
        proc = _login["proc"]
        if proc is None:
            return _login_view()
        if proc.poll() is None:
            if time.time() - _login["started"] <= _LOGIN_TIMEOUT_SECONDS:
                return _login_view()
            proc.kill()
            proc.wait()
            _finish_login(proc, timed_out=True)
        else:
            _finish_login(proc, timed_out=False)
        return _login_view()


def build_upload_command(video_path: str, title: str, desc_file: str, privacy: str, category: str) -> list[str]:
    return [
        _env_path("YOUTUBE_UPLOAD_PYTHON") or "python",
        _env_path("YOUTUBE_UPLOAD_TOOL") or "",
        video_path,
        "--title", title,
        "--desc-file", desc_file,
        "--privacy", privacy,
        "--category", category,
    ]


def upload_with_tool(
    video_path: str, metadata: dict, progress: Optional[Callable[[int, int], None]] = None,
) -> str:
    """Chạy công cụ upload, trả về video id. Chặn — gọi qua ``asyncio.to_thread``."""
    if not is_configured():
        raise YouTubePublishError("Chưa cấu hình công cụ upload YouTube (YOUTUBE_UPLOAD_PYTHON/TOOL).")
    check = check_connection(force=True)
    if not check.get("connected"):
        raise YouTubePublishError(
            "Phiên đăng nhập YouTube của công cụ upload đã hết hạn — chủ kênh cần đăng nhập lại 1 lần."
        )

    snippet, status = metadata["snippet"], metadata["status"]
    tool = Path(_env_path("YOUTUBE_UPLOAD_TOOL"))
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8") as fh:
        fh.write(snippet["description"])
        desc_file = fh.name
    try:
        cmd = build_upload_command(
            video_path, snippet["title"], desc_file, status["privacyStatus"], snippet["categoryId"],
        )
        proc = subprocess.Popen(
            cmd, cwd=str(tool.parent.parent), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace", env=_child_env(),
        )
        video_id, tail = None, []
        started = time.time()
        for line in proc.stdout:
            tail = (tail + [line.rstrip()])[-15:]
            match = _PROGRESS_RE.search(line)
            if match and progress:
                progress(int(match.group(1)), 100)
            found = _VIDEO_ID_RE.search(line)
            if found:
                video_id = found.group(1)
            if time.time() - started > _UPLOAD_TIMEOUT_SECONDS:
                proc.kill()
                raise YouTubePublishError("Upload YouTube quá lâu, đã huỷ.")
        proc.wait()
        if video_id:
            return video_id
        raise YouTubePublishError("Công cụ upload thất bại: " + " | ".join(t for t in tail if t)[-600:])
    finally:
        os.remove(desc_file)
