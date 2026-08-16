"""
Udemy Video Downloader Engine.
Refactored from udemy_downloader.py for use as an importable module.
"""
import asyncio
import http.cookiejar
import json
import os
import re
from typing import Callable, Optional
from urllib.parse import urlencode, urlparse
from urllib.request import HTTPCookieProcessor, Request, build_opener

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

# Facebook Watch/Reels: DASH exposes separate video+audio; cap at 720p like
# YouTube so the dubbing merge (-c:v copy into mp4) stays valid. Prefer H.264
# (avc) over VP9 — VP9-in-mp4 confuses some Windows players after -c:v copy.
FACEBOOK_FORMAT = (
    "bestvideo[height<=720][vcodec^=avc]+bestaudio/"
    "bestvideo[height<=720]+bestaudio/best[height<=720]/best"
)

YOUTUBE_AUDIO_FORMAT = "bestaudio[abr<=70]/worstaudio[abr>=48]/bestaudio/18/best"
UDEMY_AUDIO_FORMAT = "worstaudio/hls-audio*/worst"
FACEBOOK_AUDIO_FORMAT = "bestaudio/worstaudio/worst"


def is_youtube_url(url: str) -> bool:
    """True for youtube.com / youtu.be / music / m. variants."""
    from app.sources import resolve_profile
    return resolve_profile(url).name == "youtube"


def is_facebook_url(url: str) -> bool:
    """True for facebook.com Watch/Reels/video links and fb.watch short links."""
    from app.sources import resolve_profile
    return resolve_profile(url).name == "facebook"


def extract_facebook_video_id(url: str) -> Optional[str]:
    """Extract the numeric video id from a Facebook Watch/Reel/video URL."""
    from app.sources import resolve_profile
    profile = resolve_profile(url)
    if profile.name == "facebook":
        return profile.extract_id(url)
    return None


def rewrite_url(url: str) -> str:
    """
    Rewrites corporate Udemy URLs (e.g. /course/name/learn/lecture/id)
    to a format that forces yt-dlp to download only the single lecture.
    """
    from app.sources import resolve_profile
    return resolve_profile(url).rewrite_url(url)


def extract_lecture_id(url: str) -> Optional[str]:
    """Extract lecture ID from Udemy URL."""
    match = re.search(r"/lecture/(\d+)", url)
    return match.group(1) if match else None


def _extract_course_id_from_html(webpage: str) -> Optional[str]:
    for pattern in (
        r'data-course-id=["\'](\d+)',
        r'&quot;courseId&quot;\s*:\s*(\d+)',
        r'"courseId"\s*:\s*(\d+)',
        r'"course_id"\s*:\s*(\d+)',
    ):
        match = re.search(pattern, webpage)
        if match:
            return match.group(1)
    return None


def extract_course_id_from_html(webpage: str) -> Optional[str]:
    """Public alias of `_extract_course_id_from_html` for other modules."""
    return _extract_course_id_from_html(webpage)


def _caption_language(caption: dict) -> str:
    locale = caption.get("locale")
    if isinstance(locale, dict):
        value = locale.get("locale") or locale.get("id") or locale.get("english_title")
        if value:
            return str(value)
    for key in ("locale_id", "language", "srclang", "label"):
        if caption.get(key):
            return str(caption[key])
    return ""


def _extract_udemy_caption(lecture: dict) -> Optional[dict]:
    """Choose the best caption entry from Udemy lecture JSON."""
    asset = lecture.get("asset") if isinstance(lecture, dict) else None
    captions = asset.get("captions") if isinstance(asset, dict) else None
    if not isinstance(captions, list):
        return None

    candidates = [cc for cc in captions if isinstance(cc, dict) and cc.get("url")]
    if not candidates:
        return None

    def score(caption: dict) -> tuple[int, int]:
        lang = _caption_language(caption).replace("_", "-").lower()
        is_english = lang.startswith("en")
        is_auto = str(caption.get("source", "")).lower() == "auto"
        return (0 if is_english else 1, 1 if is_auto else 0)

    return sorted(candidates, key=score)[0]


def _resolve_caption_output_lang(caption: dict) -> str:
    """Language tag for the saved subtitle filename.

    `_extract_udemy_caption` already prefers an English track when one
    exists; this just labels the file honestly with whatever track actually
    got picked (any language is acceptable - manual translation handles it),
    instead of hardcoding "en" on the filename regardless of real content.
    """
    lang = _caption_language(caption).replace("_", "-")
    return lang or "unknown"


def _safe_filename_stem(value: str) -> str:
    stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", value or "").strip(" ._")
    return stem[:120] or "subtitle"


def _find_local_sidecar_subtitle(path: str) -> Optional[str]:
    """A `.srt`/`.vtt` file next to a local video, same basename (any language)."""
    stem = os.path.splitext(path)[0]
    for ext in (".vi.srt", ".vi.vtt", ".en.srt", ".en.vtt", ".srt", ".vtt"):
        candidate = stem + ext
        if os.path.isfile(candidate):
            return candidate
    return None


async def _use_local_video_file(
    path: str,
    output_dir: str,
    progress_callback: Optional[Callable] = None,
) -> Optional[str]:
    """Copy a local video file into the job's working dir - no yt-dlp involved."""
    if not os.path.isfile(path):
        await emit_progress(progress_callback, "error", 5, f"Khong tim thay file cuc bo: {path}")
        return None

    await emit_progress(progress_callback, "downloading", 10, f"Dang dung file cuc bo: {os.path.basename(path)}")

    ext = os.path.splitext(path)[1] or ".mp4"
    stem = _safe_filename_stem(os.path.splitext(os.path.basename(path))[0])[:80]
    dest = os.path.join(output_dir, f"{stem}{ext}")

    import shutil
    loop = asyncio.get_running_loop()
    await loop.run_in_executor(None, lambda: shutil.copy2(path, dest))

    await emit_progress(progress_callback, "downloading", 40, f"Da san sang file cuc bo: {os.path.basename(dest)}")
    return dest


async def _extract_local_audio_wav(
    path: str,
    output_dir: str,
    ffmpeg_path: str,
    progress_callback: Optional[Callable] = None,
    active_subprocesses: Optional[list] = None,
) -> Optional[str]:
    """ffmpeg-extract 16kHz mono WAV straight from a local video - no yt-dlp involved."""
    if not os.path.isfile(path):
        await emit_progress(progress_callback, "error", 5, f"Khong tim thay file cuc bo: {path}")
        return None

    await emit_progress(progress_callback, "downloading", 10, f"Dang trich xuat audio tu file cuc bo: {os.path.basename(path)}")

    stem = _safe_filename_stem(os.path.splitext(os.path.basename(path))[0])[:80]
    wav_path = os.path.join(output_dir, f"{stem}.audio.wav")
    cmd = [
        ffmpeg_path,
        "-i", path,
        "-vn",
        "-acodec", "pcm_s16le",
        "-ar", "16000",
        "-ac", "1",
        "-y",
        wav_path,
    ]

    from app.dub_helpers import run_subprocess_tracked
    import subprocess as _sp

    loop = asyncio.get_running_loop()
    res = await loop.run_in_executor(
        None,
        lambda: run_subprocess_tracked(
            cmd, active_subprocesses=active_subprocesses,
            stdout=_sp.DEVNULL, stderr=_sp.DEVNULL,
        ),
    )
    if res.returncode != 0:
        await emit_progress(progress_callback, "error", 10, "Trich xuat audio tu file cuc bo that bai (ffmpeg)")
        return None

    await emit_progress(progress_callback, "downloading", 40, f"Da trich xuat xong audio: {os.path.basename(wav_path)}")
    return wav_path


def _open_with_cookies(url: str, cookies_file: Optional[str], user_agent: Optional[str], referer: Optional[str] = None):
    handlers = []
    if cookies_file:
        jar = http.cookiejar.MozillaCookieJar(cookies_file)
        jar.load(ignore_discard=True, ignore_expires=True)
        handlers.append(HTTPCookieProcessor(jar))
    opener = build_opener(*handlers)
    headers = {
        "User-Agent": user_agent
        or "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126 Safari/537.36",
        "Accept": "application/json, text/plain, */*",
    }
    if referer:
        headers["Referer"] = referer
    request = Request(url, headers=headers)
    with opener.open(request, timeout=30) as response:
        return response.read()


def open_with_cookies(
    url: str,
    cookies_file: Optional[str],
    user_agent: Optional[str],
    referer: Optional[str] = None,
) -> bytes:
    """Public alias of `_open_with_cookies` for other modules."""
    return _open_with_cookies(url, cookies_file, user_agent, referer)


def _download_udemy_caption_from_api_sync(
    url: str,
    output_dir: str,
    cookies_file: Optional[str] = None,
    user_agent: Optional[str] = None,
) -> Optional[str]:
    lecture_id = extract_lecture_id(url)
    if not lecture_id:
        return None

    clean_url = rewrite_url(url)
    parsed = urlparse(clean_url)
    if not parsed.scheme or not parsed.netloc:
        return None
    origin = f"{parsed.scheme}://{parsed.netloc}"

    webpage = _open_with_cookies(clean_url, cookies_file, user_agent).decode("utf-8", errors="replace")
    course_id = _extract_course_id_from_html(webpage)
    if not course_id:
        return None

    query = urlencode({
        "fields[lecture]": "title,description,view_html,asset",
        "fields[asset]": "asset_type,stream_url,thumbnail_url,download_urls,stream_urls,captions,data,course_is_drmed",
    })
    api_url = (
        f"{origin}/api-2.0/users/me/subscribed-courses/"
        f"{course_id}/lectures/{lecture_id}/?{query}"
    )
    lecture = json.loads(
        _open_with_cookies(api_url, cookies_file, user_agent, referer=clean_url).decode("utf-8")
    )
    caption = _extract_udemy_caption(lecture)
    if not caption:
        return None

    caption_bytes = _open_with_cookies(caption["url"], cookies_file, user_agent, referer=clean_url)
    if not caption_bytes:
        return None

    lang = _resolve_caption_output_lang(caption)
    ext = os.path.splitext(urlparse(caption["url"]).path)[1].lower()
    if ext not in {".vtt", ".srt"}:
        ext = ".vtt"
    title = _safe_filename_stem(str(lecture.get("title") or "subtitle"))
    target = os.path.join(output_dir, f"{title} [{lecture_id}].{lang}{ext}")
    with open(target, "wb") as handle:
        handle.write(caption_bytes)
    return target


async def _download_udemy_caption_from_api(
    url: str,
    output_dir: str,
    cookies_file: Optional[str] = None,
    user_agent: Optional[str] = None,
) -> Optional[str]:
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(
        None,
        lambda: _download_udemy_caption_from_api_sync(
            url=url,
            output_dir=output_dir,
            cookies_file=cookies_file,
            user_agent=user_agent,
        ),
    )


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


async def _linkedin_identity_args(
    profile,
    url: str,
    cookies_file: Optional[str],
    user_agent: Optional[str],
) -> list:
    """Header ``x-li-identity`` cho bai LinkedIn Learning enterprise.

    Thieu header nay, yt-dlp chi tai duoc bai preview; bai gated fail voi
    "No video formats found" (xem app/linkedin_identity.py). Tra ve [] neu
    khong ap dung / khong lay duoc — pipeline chay tiep nhu cu.
    """
    if profile.name != "linkedin_learning" or not cookies_file:
        return []
    from app.linkedin_identity import fetch_enterprise_identity

    identity = await asyncio.to_thread(
        fetch_enterprise_identity, profile.rewrite_url(url), cookies_file, user_agent
    )
    if identity:
        return ["--add-headers", f"x-li-identity: {identity}"]
    return []


async def download_lecture(
    url: str,
    output_dir: str,
    ffmpeg_path: str = "ffmpeg",
    cookies_file: Optional[str] = None,
    browser_name: Optional[str] = None,
    user_agent: Optional[str] = None,
    source: str = "udemy",
    progress_callback: Optional[Callable] = None,
    active_subprocesses: Optional[list] = None,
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
        active_subprocesses: optional list (typically job.active_subprocesses)
            the yt-dlp Popen handle registers itself into, so a caller can
            kill it if the job is cancelled mid-download.

    Returns:
        Path to downloaded .mp4 file, or None on failure.
    """
    os.makedirs(output_dir, exist_ok=True)
    from app.sources import resolve_profile
    profile = resolve_profile(url, source)
    clean_url = profile.rewrite_url(url)

    if profile.name == "local":
        return await _use_local_video_file(url, output_dir, progress_callback)


    await emit_progress(
        progress_callback,
        "downloading",
        5,
        f"Bat dau tai video tu: {sanitize_url_for_display(url)}",
    )

    ffmpeg_dir = os.path.dirname(ffmpeg_path) if os.path.isfile(ffmpeg_path) else ffmpeg_path
    cmd = ["yt-dlp", "-f", profile.video_format]
    if profile.merge_mp4:
        cmd.extend(["--merge-output-format", "mp4"])
    if profile.extra_args:
        cmd.extend(profile.extra_args)
    cmd.extend([
        "--no-playlist",
        "--concurrent-fragments",
        "8",
        "--ffmpeg-location",
        ffmpeg_dir,
        "-o",
        os.path.join(output_dir, "%(title).80s [%(id)s].%(ext)s"),
    ])
    # No --write-subs/--sub-langs here: subtitles are fetched separately by
    # download_subtitles_only() earlier in the pipeline, and nothing reads
    # subtitle files written into this function's output_dir. Requesting
    # "all" languages here was pure waste (dozens of unused .vtt writes per
    # video) and a real production bug: YouTube rate-limits (HTTP 429) after
    # enough per-language subtitle requests, and yt-dlp treats that as a
    # fatal error for the WHOLE command — killing the video download too,
    # even though the video track itself had nothing to do with it.

    if user_agent:
        cmd.extend(["--user-agent", user_agent])

    if browser_name:
        cmd.extend(["--cookies-from-browser", browser_name])
        await emit_progress(progress_callback, "downloading", 6, f"Tu dong lay cookies tu {browser_name}...")
    elif cookies_file:
        cmd.extend(["--cookies", cookies_file])
    elif profile.cookies_required:
        # Udemy requires an authenticated session; YouTube does not.
        # Facebook: public videos work without cookies — private/age-gated
        # ones fail with a clear yt-dlp error suggesting cookies.
        await emit_progress(progress_callback, "error", 5, "Can chon browser hoac upload cookies.txt")
        return None

    cmd.extend(await _linkedin_identity_args(profile, url, cookies_file, user_agent))
    cmd.append(clean_url)

    # Use subprocess.Popen in a thread to avoid Windows SelectorEventLoop
    # limitation (asyncio.create_subprocess_exec raises NotImplementedError).
    import subprocess as _sp
    import threading
    import queue as _queue

    line_queue: _queue.Queue = _queue.Queue()

    def _run_ytdlp():
        proc = _sp.Popen(cmd, stdout=_sp.PIPE, stderr=_sp.STDOUT)
        if active_subprocesses is not None:
            active_subprocesses.append(proc)
        try:
            for raw_line in proc.stdout:
                line_queue.put(raw_line)
            proc.wait()
        finally:
            if active_subprocesses is not None and proc in active_subprocesses:
                active_subprocesses.remove(proc)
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
            err_msg = sanitize_progress_message(last_error_line)
            if "unsupported url" in err_msg.lower():
                message = "Tai video that bai - Trang nay chua duoc yt-dlp ho tro."
            else:
                message = f"Tai video that bai - {err_msg}"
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


# Default subtitle language filter for download_subtitles_only(). The pipeline
# transcribes/translates FROM English, so only English source captions are
# needed. "en.*" matches en, en-orig, en-US, en-GB, etc. via yt-dlp's regex
# language matching. Requesting "all" (every language yt-dlp lists, 100+) was
# the same bug already fixed for download_lecture(): YouTube 429-rate-limits
# partway through the language list, and yt-dlp aborts the WHOLE subtitle
# fetch on that error — so a video with perfectly fine English auto-captions
# would come back as "no subtitles found" simply because the request asked
# for 100+ languages it didn't need. Override with SUBTITLE_LANGS env if a
# source video's language isn't English.
_DEFAULT_SUBTITLE_LANGS = "en.*"
_YOUTUBE_FALLBACK_SUBTITLE_LANGS = "zh.*"


async def download_subtitles_only(
    url: str,
    output_dir: str,
    ffmpeg_path: str = "ffmpeg",
    cookies_file: Optional[str] = None,
    browser_name: Optional[str] = None,
    user_agent: Optional[str] = None,
    source: str = "udemy",
    sub_langs: Optional[str] = None,
    active_subprocesses: Optional[list] = None,
) -> Optional[str]:
    """
    Quickly download only subtitles and metadata for a lecture or YouTube video.
    Returns the path to the subtitle file if found, otherwise None.
    """
    os.makedirs(output_dir, exist_ok=True)
    from app.sources import resolve_profile
    profile = resolve_profile(url, source)
    clean_url = profile.rewrite_url(url)

    if profile.name == "local":
        sidecar = _find_local_sidecar_subtitle(url)
        if not sidecar:
            return None
        stem = _safe_filename_stem(os.path.splitext(os.path.basename(url))[0])[:80]
        dest = os.path.join(output_dir, f"{stem}{os.path.splitext(sidecar)[1]}")
        import shutil
        await asyncio.get_running_loop().run_in_executor(None, lambda: shutil.copy2(sidecar, dest))
        return dest

    env_sub_langs = os.environ.get("SUBTITLE_LANGS", "").strip()
    effective_sub_langs = sub_langs or env_sub_langs or _DEFAULT_SUBTITLE_LANGS
    subtitle_lang_attempts = [effective_sub_langs]
    if (
        profile.name == "youtube"
        and not sub_langs
        and not env_sub_langs
        and effective_sub_langs == _DEFAULT_SUBTITLE_LANGS
    ):
        subtitle_lang_attempts.append(_YOUTUBE_FALLBACK_SUBTITLE_LANGS)

    ffmpeg_dir = os.path.dirname(ffmpeg_path) if os.path.isfile(ffmpeg_path) else ffmpeg_path

    import subprocess
    from app.dub_helpers import run_subprocess_tracked

    loop = asyncio.get_running_loop()
    video_id = profile.extract_id(url)

    from app.dub_helpers import find_subtitle_file
    for lang_filter in subtitle_lang_attempts:
        cmd = [
            "yt-dlp",
            "--no-playlist",
            "--skip-download",
            "--write-subs",
            "--write-auto-subs",
            "--sub-langs", lang_filter,
            "--ffmpeg-location", ffmpeg_dir,
            "-o", os.path.join(output_dir, "%(title).80s [%(id)s].%(ext)s"),
        ]
        if profile.extra_args:
            cmd.extend(profile.extra_args)
        if user_agent:
            cmd.extend(["--user-agent", user_agent])
        if browser_name:
            cmd.extend(["--cookies-from-browser", browser_name])
        elif cookies_file:
            cmd.extend(["--cookies", cookies_file])

        cmd.extend(await _linkedin_identity_args(profile, url, cookies_file, user_agent))
        cmd.append(clean_url)

        await loop.run_in_executor(
            None,
            lambda: run_subprocess_tracked(
                cmd, active_subprocesses=active_subprocesses,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            ),
        )

        subtitle_file = find_subtitle_file(output_dir, video_id=video_id)
        if subtitle_file:
            return subtitle_file

    if profile.name == "udemy":
        try:
            return await _download_udemy_caption_from_api(
                url=url,
                output_dir=output_dir,
                cookies_file=cookies_file,
                user_agent=user_agent,
            )
        except Exception as err:
            print(f"[WARN] Udemy caption API fallback failed: {err}", flush=True)

    return None


async def download_audio_only(
    url: str,
    output_dir: str,
    ffmpeg_path: str = "ffmpeg",
    cookies_file: Optional[str] = None,
    browser_name: Optional[str] = None,
    user_agent: Optional[str] = None,
    source: str = "udemy",
    progress_callback: Optional[Callable] = None,
    active_subprocesses: Optional[list] = None,
) -> Optional[str]:
    """
    Download only the audio of a Udemy lecture or YouTube video and convert it to WAV (16kHz mono).

    Args:
        active_subprocesses: optional list (typically job.active_subprocesses)
            the yt-dlp Popen handle registers itself into, so a caller can
            kill it if the job is cancelled mid-download.

    Returns:
        Path to downloaded .wav file, or None on failure.
    """
    os.makedirs(output_dir, exist_ok=True)
    from app.sources import resolve_profile
    profile = resolve_profile(url, source)
    clean_url = profile.rewrite_url(url)

    if profile.name == "local":
        return await _extract_local_audio_wav(url, output_dir, ffmpeg_path, progress_callback, active_subprocesses)

    await emit_progress(
        progress_callback,
        "downloading",
        5,
        f"Bat dau tai audio tu: {sanitize_url_for_display(url)}",
    )

    ffmpeg_dir = os.path.dirname(ffmpeg_path) if os.path.isfile(ffmpeg_path) else ffmpeg_path
    cmd = ["yt-dlp", "-f", profile.audio_format]
    if profile.extra_args:
        cmd.extend(profile.extra_args)
    cmd.extend([
        "--no-playlist",
        "--concurrent-fragments",
        "8",
        "--ffmpeg-location",
        ffmpeg_dir,
        "-o",
        os.path.join(output_dir, "%(title).80s [%(id)s].audio.%(ext)s"),
    ])

    if user_agent:
        cmd.extend(["--user-agent", user_agent])

    if browser_name:
        cmd.extend(["--cookies-from-browser", browser_name])
        await emit_progress(progress_callback, "downloading", 6, f"Tu dong lay cookies tu {browser_name}...")
    elif cookies_file:
        cmd.extend(["--cookies", cookies_file])
    elif profile.cookies_required:
        await emit_progress(progress_callback, "error", 5, "Can chon browser hoac upload cookies.txt")
        return None

    cmd.extend(await _linkedin_identity_args(profile, url, cookies_file, user_agent))
    cmd.append(clean_url)

    import subprocess as _sp
    import threading
    import queue as _queue

    line_queue: _queue.Queue = _queue.Queue()

    def _run_ytdlp():
        proc = _sp.Popen(cmd, stdout=_sp.PIPE, stderr=_sp.STDOUT)
        if active_subprocesses is not None:
            active_subprocesses.append(proc)
        try:
            for raw_line in proc.stdout:
                line_queue.put(raw_line)
            proc.wait()
        finally:
            if active_subprocesses is not None and proc in active_subprocesses:
                active_subprocesses.remove(proc)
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

    # Find the downloaded file ending with .audio.<ext> (not .wav)
    audio_files = []
    for filename in os.listdir(output_dir):
        if ".audio." in filename and not filename.endswith(".wav"):
            audio_files.append(os.path.join(output_dir, filename))

    if not audio_files:
        await emit_progress(progress_callback, "error", last_pct, "Khong tim thay file audio sau khi tai")
        return None

    audio_files.sort(key=os.path.getmtime, reverse=True)
    downloaded_audio = audio_files[0]

    # Convert to WAV 16kHz mono using ffmpeg
    wav_path = os.path.splitext(downloaded_audio)[0] + ".wav"
    cmd_convert = [
        ffmpeg_path,
        "-i", downloaded_audio,
        "-vn",
        "-acodec", "pcm_s16le",
        "-ar", "16000",
        "-ac", "1",
        "-y",
        wav_path
    ]
    try:
        from app.dub_helpers import run_subprocess_tracked

        res_conv = await loop.run_in_executor(
            None,
            lambda: run_subprocess_tracked(
                cmd_convert,
                active_subprocesses=active_subprocesses,
                stdout=_sp.DEVNULL,
                stderr=_sp.DEVNULL,
            )
        )
        if res_conv.returncode != 0:
            raise Exception("ffmpeg conversion failed")

        if os.path.exists(downloaded_audio):
            os.remove(downloaded_audio)
    except Exception as e:
        await emit_progress(progress_callback, "error", last_pct, f"Convert audio sang wav that bai: {e}")
        return None

    await emit_progress(progress_callback, "downloading", 40, f"Da tai va convert xong audio: {os.path.basename(wav_path)}")
    return wav_path
