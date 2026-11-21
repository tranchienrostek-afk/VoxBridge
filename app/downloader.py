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


def explain_ytdlp_failure(error_line: str, url: str) -> Optional[str]:
    """Doi mot loi yt-dlp da biet thanh huong dan tieng Viet cu the.

    Tra ve None neu khong nhan dang duoc — caller giu nguyen thong bao goc.

    Rieng Facebook: voi request chua dang nhap, Facebook tra ve trang loi hoac
    trang "kham pha video" chung chung thay vi trang video that, nen yt-dlp
    khong tim thay du lieu nao de doc. Extractor cua yt-dlp chi do login-wall
    bang marker `id="login_form"` (markup doi cu) nen khong nhan ra tinh huong
    nay, va bao "Cannot parse data" — mot thong bao ky thuat vo nghia voi
    nguoi dung.
    """
    lowered = (error_line or "").lower()
    if "unsupported url" in lowered:
        return "Trang nay chua duoc yt-dlp ho tro."
    if "cannot parse data" in lowered and is_facebook_url(url):
        return (
            "Facebook khong tra du lieu video cho phien chua dang nhap. "
            "Hay upload cookies.txt cua tai khoan Facebook da dang nhap (o muc Cookies khi tao job), "
            "hoac kiem tra lai video con ton tai va cong khai khong."
        )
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


async def _resolve_coursera_media(
    url: str,
    kind: str,
    output_dir: str,
    cookies_file: Optional[str],
    user_agent: Optional[str],
    progress_callback: Optional[Callable],
):
    """Coursera -> (URL media truc tiep, template `-o` cho yt-dlp), None neu that bai.

    Coursera la SPA nen URL video khong nam trong HTML trang bai giang; phai
    hoi API noi bo truoc roi moi giao URL CloudFront truc tiep cho yt-dlp.
    Chi tiet giao thuc o app/coursera.py.

    `kind`: "video" hoac "audio" (audio co nguon MP3 rieng, khong phai tach tu
    video, nen nhanh audio-first khong con phai tai ca luong hinh).
    """
    from app.coursera import CourseraError, pick_mp4_url, resolve_lecture

    try:
        lecture = await resolve_lecture(url, cookies_file, user_agent)
    except CourseraError as e:
        await emit_progress(progress_callback, "error", 5, f"Coursera: {e}")
        return None

    if lecture is None:
        await emit_progress(
            progress_callback,
            "error",
            5,
            "Coursera: URL phai tro toi mot bai giang dang "
            "/learn/<khoa>/lecture/<ma-bai>/...",
        )
        return None

    if kind == "audio":
        # Roi ve MP4 khi bai khong co ban audio rieng: ffmpeg o cuoi
        # download_audio_only van tach duoc tieng ra WAV.
        media_url = lecture.audio_url or pick_mp4_url(lecture)
        suffix = ".audio.%(ext)s"
    else:
        media_url = pick_mp4_url(lecture)
        suffix = ".%(ext)s"

    if not media_url:
        await emit_progress(
            progress_callback, "error", 5, "Coursera: bai nay khong co nguon media tai duoc"
        )
        return None

    outtmpl = os.path.join(output_dir, f"{lecture.safe_stem} [{lecture.item_id}]{suffix}")
    return media_url, outtmpl


async def _resolve_deeplearning_ai_media(
    url: str,
    kind: str,
    output_dir: str,
    cookies_file: Optional[str],
    user_agent: Optional[str],
    progress_callback: Optional[Callable],
):
    """DeepLearning.AI -> (URL media truc tiep, template `-o`), None neu that bai.

    Video: HLS master (yt-dlp chon <=720p theo profile). Audio: MP4 360p truc
    tiep (nho nhat, co tieng) — roi ve HLS neu bai khong co ban 360p.
    Chi tiet o app/deeplearning_ai.py.
    """
    from app.deeplearning_ai import DeepLearningAIError, resolve_lesson

    try:
        lesson = await resolve_lesson(url, cookies_file, user_agent)
    except DeepLearningAIError as e:
        await emit_progress(progress_callback, "error", 5, f"DeepLearning.AI: {e}")
        return None
    if lesson is None:
        await emit_progress(
            progress_callback, "error", 5,
            "DeepLearning.AI: URL phai tro toi mot bai hoc dang /courses/<khoa>/lesson/<ma>/...",
        )
        return None
    if kind == "audio":
        media_url, suffix = lesson.mp4_360_url or lesson.hls_url, ".audio.%(ext)s"
    else:
        media_url, suffix = lesson.hls_url or lesson.mp4_360_url, ".%(ext)s"
    if not media_url:
        await emit_progress(progress_callback, "error", 5, "DeepLearning.AI: bai nay khong co nguon video")
        return None
    return media_url, os.path.join(output_dir, f"{lesson.safe_stem} [{lesson.lesson_id}]{suffix}")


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

    # Mac dinh giu nguyen template cu; nhanh Coursera ghi de vi ten file suy ra
    # tu URL CloudFront chi la chuoi bam vo nghia.
    outtmpl = os.path.join(output_dir, "%(title).80s [%(id)s].%(ext)s")

    if profile.name == "coursera":
        resolved = await _resolve_coursera_media(
            url, "video", output_dir, cookies_file, user_agent, progress_callback
        )
        if not resolved:
            return None
        clean_url, outtmpl = resolved
    elif profile.name == "deeplearning_ai":
        resolved = await _resolve_deeplearning_ai_media(
            url, "video", output_dir, cookies_file, user_agent, progress_callback
        )
        if not resolved:
            return None
        clean_url, outtmpl = resolved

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
        outtmpl,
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
            message = f"Tai video that bai - {explain_ytdlp_failure(err_msg, url) or err_msg}"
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

# YouTube: uu tien BAN GOC tieng Anh truoc. `en-orig` la track goc (ASR) khi
# video von tieng Anh, va no tai binh thuong. Tren video goc KHONG phai tieng
# Anh, `en` la track DICH tu dong, va endpoint timedtext tra `HTTP 429` hang
# loat cho cac track dich nay (da tai hien tren video that: cung mot video,
# `en` 429 con `en-orig` tai 100%). Danh sach hep nay cung tranh `en.*` keo
# theo hang chuc track `en-<lang>` dich tu dong — moi track mot request, rat de
# cham vao 429 — trong khi `en.*` van duoc giu lam lan thu rong cho cac video
# dat English o ma vung (`en-US`, `en-GB`, ...), vi `en` khop CHINH XAC (khong
# khop tien to) nen khong bao gom chung.
_YOUTUBE_DEFAULT_SUBTITLE_LANGS = "en-orig,en"

# "Chi can co sub" (yeu cau nguoi dung): khi khong co tieng Anh, LAY BAT KY
# ngon ngu nao thay vi bo cuoc de roi vao Whisper (cham, phai tai ca video).
# `--sub-langs` dung regex fullmatch, nen ".*-orig" cuu TAT CA track goc
# `*-orig` cua moi ngon ngu — day la loai TAI DUOC 100% (da kiem chung: 21/21
# track tren mot video that, khong 429). Cac track DICH tu dong (khong co hau
# to "-orig") moi la loai bi 429 hang loat, nen tranh xin chung khi khong can.
_YOUTUBE_ANY_ORIGINAL_SUBTITLE_LANGS = ".*-orig"
# Cuoi cung moi den "bat ky track nao": bat duoc ca phu de nguoi lam (khong co
# hau to "-orig") ma khong the liet ke truoc. Ton nhieu request hon nen chi la
# phuong an cho ot; `--ignore-errors` giu lai bat cu track nao tai duoc.
_YOUTUBE_LAST_RESORT_SUBTITLE_LANGS = "all,-live_chat"

# yt-dlp thoat ngay khi gap loi tam thoi cua YouTube va KHONG ghi file phu de
# nao ca, ke ca khi no da in "Writing video subtitles to ...". Hai kieu that
# bai da tai hien duoc tren video that (2026-09-08):
#
#   1. `HTTP Error 429: Too Many Requests` tren chinh endpoint caption — chi
#      la gioi han tam thoi: cung mot video, cung tham so, that bai luc 09:55
#      roi thanh cong luc 09:58. Dang la loi dang retry, khong phai "video
#      khong co phu de".
#   2. `ERROR: Requested format is not available` — du da co `--skip-download`,
#      yt-dlp VAN chon format truoc, va khi that bai thi bo luon buoc ghi phu
#      de. Xay ra khi YouTube bat thi nghiem SABR cho phien do va client
#      `android` (xem `profile.extra_args`) khong con format nao. Cach chua la
#      `--ignore-no-formats-error`: ha ERROR xuong WARNING de yt-dlp di tiep.
#
# Ca hai truoc day deu bi bao cao ra ngoai thanh "khong tim thay phu de", vi
# stderr cua yt-dlp bi nem vao DEVNULL.
_TRANSIENT_SUBTITLE_ERROR_RE = re.compile(
    r"HTTP Error 429|Too Many Requests|rate.?limit", re.IGNORECASE
)


def _subtitle_retry_attempts() -> int:
    """So lan thu toi da cho MOI bo loc ngon ngu (1 = khong retry)."""
    try:
        return max(1, int(os.environ.get("SUBTITLE_RETRY_ATTEMPTS", "3")))
    except ValueError:
        return 3


def _subtitle_retry_base_delay() -> float:
    """Giay cho lan retry dau; cac lan sau nhan doi (backoff)."""
    try:
        return max(0.0, float(os.environ.get("SUBTITLE_RETRY_BASE_DELAY", "3")))
    except ValueError:
        return 3.0


def _stderr_text(result) -> str:
    """Doc stderr mot cach phong thu.

    Cac test hien co gia lap `run_subprocess_tracked` bang
    `SimpleNamespace(returncode=0)` (khong co thuoc tinh `stderr`) va bang
    `MagicMock` (co `.stderr` nhung tra ve MagicMock chu khong phai str), nen
    khong duoc truy cap thang `.stderr` roi dem di regex.
    """
    value = getattr(result, "stderr", None)
    return value if isinstance(value, str) else ""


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

    if profile.name == "coursera":
        # Coursera co phu de chinh thuc (nguoi that lam, khong phai may nghe),
        # lay thang tu API. Tra None khi hong de pipeline roi ve Whisper —
        # dung hop dong san co cua ham nay.
        from app.coursera import CourseraError, download_subtitle, resolve_lecture

        # sub_langs o day dung cu phap glob cua yt-dlp (vd "en.*"); bo cac muc
        # co ky tu dai dien vi picker cua Coursera so khop ma ngon ngu thuan.
        wanted = [
            part.strip()
            for part in (sub_langs or "").split(",")
            if part.strip() and "*" not in part
        ] or None
        try:
            lecture = await resolve_lecture(url, cookies_file, user_agent)
        except CourseraError as e:
            print(f"[COURSERA] Khong giai duoc bai giang -> khong co phu de: {e}", flush=True)
            return None
        if lecture is None:
            print(f"[COURSERA] URL khong phai bai giang video: {url}", flush=True)
            return None
        try:
            sub_path = await download_subtitle(
                lecture, output_dir, wanted, cookies_file, user_agent
            )
        except CourseraError as e:
            print(f"[COURSERA] Tai phu de that bai: {e}", flush=True)
            return None
        if not sub_path:
            print(
                f"[COURSERA] Khong co phu de phu hop (co: {sorted(lecture.subtitles_vtt)})",
                flush=True,
            )
        return sub_path

    if profile.name == "deeplearning_ai":
        # Phu de VTT chinh thuc nhung san trong trang; hong -> None de roi ve Whisper.
        from app.deeplearning_ai import DeepLearningAIError
        from app.deeplearning_ai import download_subtitle as dlai_download_subtitle
        from app.deeplearning_ai import resolve_lesson

        wanted = [
            part.strip()
            for part in (sub_langs or "").split(",")
            if part.strip() and "*" not in part
        ] or None
        try:
            lesson = await resolve_lesson(url, cookies_file, user_agent)
            sub_path = await dlai_download_subtitle(lesson, output_dir, wanted, cookies_file, user_agent) if lesson else None
        except DeepLearningAIError as e:
            print(f"[DLAI] Khong lay duoc phu de: {e}", flush=True)
            return None
        if not sub_path:
            print(f"[DLAI] Khong co phu de phu hop: {url}", flush=True)
        return sub_path

    env_sub_langs = os.environ.get("SUBTITLE_LANGS", "").strip()
    explicit_sub_langs = sub_langs or env_sub_langs
    if explicit_sub_langs:
        subtitle_lang_attempts = [explicit_sub_langs]
    elif profile.name == "youtube":
        # Tieng Anh goc -> BAT KY track goc ngon ngu nao -> tieng Anh rong
        # (en-US...) -> bat ky track nao. "Chi can co sub": track "-orig" tai
        # duoc 100% nen dat truoc `en.*` (von keo theo cac track dich tu dong
        # hay bi 429), va khong bo cuoc som de roi vao Whisper.
        subtitle_lang_attempts = [
            _YOUTUBE_DEFAULT_SUBTITLE_LANGS,
            _YOUTUBE_ANY_ORIGINAL_SUBTITLE_LANGS,
            _DEFAULT_SUBTITLE_LANGS,
            _YOUTUBE_LAST_RESORT_SUBTITLE_LANGS,
        ]
    else:
        subtitle_lang_attempts = [_DEFAULT_SUBTITLE_LANGS]

    ffmpeg_dir = os.path.dirname(ffmpeg_path) if os.path.isfile(ffmpeg_path) else ffmpeg_path

    import subprocess
    from app.dub_helpers import run_subprocess_tracked

    loop = asyncio.get_running_loop()
    video_id = profile.extract_id(url)

    from app.dub_helpers import find_subtitle_file

    max_attempts = _subtitle_retry_attempts()
    base_delay = _subtitle_retry_base_delay()
    last_stderr = ""

    for lang_filter in subtitle_lang_attempts:
        cmd = [
            "yt-dlp",
            "--no-playlist",
            "--skip-download",
            # Khong de viec chon format giet buoc lay phu de: du da
            # `--skip-download`, yt-dlp van chon format truoc va thoat truoc khi
            # ghi file neu that bai. Xem ghi chu o _TRANSIENT_SUBTITLE_ERROR_RE.
            "--ignore-no-formats-error",
            # Mot track phu de 429 KHONG duoc giet ca lenh: mac dinh yt-dlp coi
            # loi tai 1 track la fatal va bo luon cac track con lai — ke ca khi
            # file tieng Anh can dung da duoc ghi truoc do. `--ignore-errors` ha
            # loi xuong muc tung muc, va `find_subtitle_file` ben duoi quyet dinh
            # thanh cong dua tren file thuc co tren dia.
            "--ignore-errors",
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

        for attempt in range(1, max_attempts + 1):
            result = await loop.run_in_executor(
                None,
                lambda: run_subprocess_tracked(
                    cmd, active_subprocesses=active_subprocesses,
                    stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                    text=True, errors="replace",
                ),
            )
            stderr_text = _stderr_text(result)
            if stderr_text.strip():
                last_stderr = stderr_text

            subtitle_file = find_subtitle_file(output_dir, video_id=video_id)
            if subtitle_file:
                return subtitle_file

            # Chi retry khi yt-dlp noi ro day la gioi han tam thoi. Moi that
            # bai khac (video that su khong co phu de, thieu cookies, URL sai)
            # thi retry chi ton them thoi gian va them request vao dung cai
            # endpoint dang bi gioi han.
            if attempt < max_attempts and _TRANSIENT_SUBTITLE_ERROR_RE.search(stderr_text):
                delay = base_delay * (2 ** (attempt - 1))
                print(
                    f"[SUBS] YouTube gioi han tan suat khi lay phu de "
                    f"({lang_filter}, lan {attempt}/{max_attempts}) - thu lai sau {delay:.0f}s",
                    flush=True,
                )
                await asyncio.sleep(delay)
                continue
            break

    # Khong co phu de: in ly do THAT ra console thay vi de job chi bao chung
    # chung "khong tim thay phu de" voi logs rong.
    if last_stderr.strip():
        print(
            f"[SUBS] yt-dlp khong lay duoc phu de cho {sanitize_url_for_display(url)}:",
            flush=True,
        )
        for line in last_stderr.strip().splitlines()[-8:]:
            print(f"[SUBS]   {line}", flush=True)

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

    outtmpl = os.path.join(output_dir, "%(title).80s [%(id)s].audio.%(ext)s")

    if profile.name == "coursera":
        resolved = await _resolve_coursera_media(
            url, "audio", output_dir, cookies_file, user_agent, progress_callback
        )
        if not resolved:
            return None
        clean_url, outtmpl = resolved
    elif profile.name == "deeplearning_ai":
        resolved = await _resolve_deeplearning_ai_media(
            url, "audio", output_dir, cookies_file, user_agent, progress_callback
        )
        if not resolved:
            return None
        clean_url, outtmpl = resolved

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
        outtmpl,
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
            err_msg = sanitize_progress_message(last_error_line)
            message = f"Tai video that bai - {explain_ytdlp_failure(err_msg, url) or err_msg}"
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
