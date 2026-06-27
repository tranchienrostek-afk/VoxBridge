"""
Udemy Video Downloader Engine.
Refactored from udemy_downloader.py for use as an importable module.
"""
import asyncio
import os
import re
from typing import Callable, Optional
from urllib.parse import urlparse

from app.progress import (
    format_download_progress_message,
    parse_ytdlp_progress_line,
    sanitize_progress_message,
    sanitize_url_for_display,
)

# YouTube format preference: keep it mp4/h264 + m4a so the dubbing step's
# `-c:v copy` into mp4 stays valid. Cap at 720p to keep downloads light.
YOUTUBE_FORMAT = (
    "bestvideo[height<=720][ext=mp4]+bestaudio[ext=m4a]/"
    "best[height<=720][ext=mp4]/best[ext=mp4]/best"
)
UDEMY_FORMAT = "hls-2564/720p/best"


def is_youtube_url(url: str) -> bool:
    """True for youtube.com / youtu.be / music / m. variants."""
    try:
        host = (urlparse(url).hostname or "").lower()
    except ValueError:
        return False
    return host in {"youtube.com", "youtu.be", "music.youtube.com"} or host.endswith(
        (".youtube.com",)
    ) or host == "youtu.be"


def rewrite_url(url: str) -> str:
    """
    Rewrites corporate Udemy URLs (e.g. /course/name/learn/lecture/id)
    to a format that forces yt-dlp to download only the single lecture.
    """
    pattern = r"(https?://[^/]+)/course/([^/]+)/learn/lecture/(\d+)"
    match = re.search(pattern, url)
    if match:
        base_url, course_name, lecture_id = match.groups()
        return f"{base_url}/{course_name}/learn/v4/t/lecture/{lecture_id}"
    return url


def extract_lecture_id(url: str) -> Optional[str]:
    """Extract lecture ID from Udemy URL."""
    match = re.search(r"/lecture/(\d+)", url)
    return match.group(1) if match else None


async def emit_progress(
    progress_callback: Optional[Callable],
    stage: str,
    percent: int,
    message: str,
    meta: Optional[dict] = None,
):
    if not progress_callback:
        return
    if meta:
        try:
            await progress_callback(stage, percent, message, meta)
            return
        except TypeError:
            pass
    await progress_callback(stage, percent, message)


async def download_lecture(
    url: str,
    output_dir: str,
    ffmpeg_path: str = "ffmpeg",
    cookies_file: Optional[str] = None,
    browser_name: Optional[str] = None,
    user_agent: Optional[str] = None,
    source: str = "udemy",
    progress_callback: Optional[Callable] = None,
) -> Optional[str]:
    """
    Download a single Udemy lecture video.

    Args:
        url: Udemy lecture URL.
        output_dir: Directory to save the video.
        ffmpeg_path: Path to ffmpeg binary.
        cookies_file: Path to Netscape cookies.txt file.
        browser_name: Browser to extract cookies from with yt-dlp.
        user_agent: Browser user-agent captured with the cookies.
        source: "udemy" (default) or "youtube". YouTube needs no cookies/rewrite.
        progress_callback: async callable(stage, percent, message, meta=None).

    Returns:
        Path to downloaded .mp4 file, or None on failure.
    """
    os.makedirs(output_dir, exist_ok=True)
    is_youtube = source == "youtube" or is_youtube_url(url)
    clean_url = url if is_youtube else rewrite_url(url)

    await emit_progress(
        progress_callback,
        "downloading",
        5,
        f"Bat dau tai video tu: {sanitize_url_for_display(url)}",
    )

    ffmpeg_dir = os.path.dirname(ffmpeg_path) if os.path.isfile(ffmpeg_path) else ffmpeg_path
    cmd = ["yt-dlp", "-f", YOUTUBE_FORMAT if is_youtube else UDEMY_FORMAT]
    if is_youtube:
        # Remux/merge to mp4 so the dubbing step (-c:v copy into mp4) works.
        # Use android client to bypass PO Token/bot detection.
        cmd.extend([
            "--merge-output-format", "mp4",
            "--extractor-args", "youtube:player-client=android"
        ])
    cmd.extend([
        "--no-playlist",
        "--concurrent-fragments",
        "8",
        "--ffmpeg-location",
        ffmpeg_dir,
        "-o",
        os.path.join(output_dir, "%(title)s [%(id)s].%(ext)s"),
        "--write-subs",
        "--write-auto-subs",
        "--sub-langs", "en,en-orig,en-US,en-*",
    ])

    if user_agent:
        cmd.extend(["--user-agent", user_agent])

    if browser_name:
        cmd.extend(["--cookies-from-browser", browser_name])
        await emit_progress(progress_callback, "downloading", 6, f"Tu dong lay cookies tu {browser_name}...")
    elif cookies_file:
        cmd.extend(["--cookies", cookies_file])
    elif not is_youtube:
        # Udemy requires an authenticated session; YouTube does not.
        await emit_progress(progress_callback, "error", 5, "Can chon browser hoac upload cookies.txt")
        return None

    cmd.append(clean_url)

    # Use subprocess.Popen in a thread to avoid Windows SelectorEventLoop
    # limitation (asyncio.create_subprocess_exec raises NotImplementedError).
    import subprocess as _sp
    import threading
    import queue as _queue

    line_queue: _queue.Queue = _queue.Queue()

    def _run_ytdlp():
        proc = _sp.Popen(cmd, stdout=_sp.PIPE, stderr=_sp.STDOUT)
        for raw_line in proc.stdout:
            line_queue.put(raw_line)
        proc.wait()
        line_queue.put(None)  # sentinel
        line_queue.put(proc.returncode)

    thread = threading.Thread(target=_run_ytdlp, daemon=True)
    thread.start()

    last_pct = 0
    drm_detected = False
    last_error_line: Optional[str] = None
    loop = asyncio.get_running_loop()

    while True:
        raw_line = await loop.run_in_executor(None, line_queue.get)
        if raw_line is None:
            break
        text = raw_line.decode("utf-8", errors="ignore").strip()
        if not text:
            continue

        lowered = text.lower()
        if "drm" in lowered and "protect" in lowered:
            drm_detected = True
        if text.startswith("ERROR:"):
            last_error_line = text

        parsed = parse_ytdlp_progress_line(text)
        if "download_percent" in parsed:
            pct = float(parsed["download_percent"])
            mapped_pct = int(5 + (pct * 0.35))
            if mapped_pct > last_pct:
                last_pct = mapped_pct
                await emit_progress(
                    progress_callback,
                    "downloading",
                    mapped_pct,
                    format_download_progress_message(parsed, text),
                    parsed,
                )
        else:
            await emit_progress(progress_callback, "downloading", last_pct, sanitize_progress_message(text))

    # Get the returncode (next item after sentinel).
    returncode = await loop.run_in_executor(None, line_queue.get)
    thread.join(timeout=5)

    if returncode != 0:
        if drm_detected:
            message = (
                "Bai giang nay co DRM (ma hoa ban quyen cua Udemy) nen khong the tai ve va long tieng. "
                "Hay chon bai giang/khoa hoc khong bi DRM."
            )
        elif last_error_line:
            message = f"Tai video that bai - {sanitize_progress_message(last_error_line)}"
        else:
            message = "yt-dlp tai video that bai"
        await emit_progress(progress_callback, "error", last_pct, message)
        return None

    mp4_files = []
    for filename in os.listdir(output_dir):
        if filename.endswith(".mp4") and not filename.endswith("_vi.mp4"):
            mp4_files.append(os.path.join(output_dir, filename))

    if not mp4_files:
        await emit_progress(progress_callback, "error", last_pct, "Khong tim thay file MP4 sau khi tai")
        return None

    mp4_files.sort(key=os.path.getmtime, reverse=True)
    result = mp4_files[0]

    await emit_progress(progress_callback, "downloading", 40, f"Da tai xong: {os.path.basename(result)}")
    return result


async def download_subtitles_only(
    url: str,
    output_dir: str,
    ffmpeg_path: str = "ffmpeg",
    cookies_file: Optional[str] = None,
    browser_name: Optional[str] = None,
    user_agent: Optional[str] = None,
    source: str = "udemy",
) -> Optional[str]:
    """
    Quickly download only subtitles and metadata for a lecture or YouTube video.
    Returns the path to the subtitle file if found, otherwise None.
    """
    os.makedirs(output_dir, exist_ok=True)
    is_youtube = source == "youtube" or is_youtube_url(url)
    clean_url = url if is_youtube else rewrite_url(url)

    ffmpeg_dir = os.path.dirname(ffmpeg_path) if os.path.isfile(ffmpeg_path) else ffmpeg_path
    cmd = [
        "yt-dlp",
        "--skip-download",
        "--write-subs",
        "--write-auto-subs",
        "--sub-langs", "en,en-orig,en-US,en-*",
        "--ffmpeg-location", ffmpeg_dir,
        "-o", os.path.join(output_dir, "%(title)s [%(id)s].%(ext)s"),
    ]
    if is_youtube:
        cmd.extend(["--extractor-args", "youtube:player-client=android"])
    if user_agent:
        cmd.extend(["--user-agent", user_agent])
    if browser_name:
        cmd.extend(["--cookies-from-browser", browser_name])
    elif cookies_file:
        cmd.extend(["--cookies", cookies_file])

    cmd.append(clean_url)

    import subprocess as _sp
    import asyncio

    loop = asyncio.get_running_loop()
    def _run():
        proc = _sp.run(cmd, stdout=_sp.DEVNULL, stderr=_sp.DEVNULL)
        return proc.returncode

    await loop.run_in_executor(None, _run)

    video_id = None
    if is_youtube:
        from urllib.parse import urlparse, parse_qs
        try:
            parsed = urlparse(url)
            v_list = parse_qs(parsed.query).get("v")
            if v_list:
                video_id = v_list[0]
        except Exception:
            pass
    else:
        video_id = extract_lecture_id(url)

    from app.dub_helpers import find_subtitle_file
    return find_subtitle_file(output_dir, video_id=video_id)

