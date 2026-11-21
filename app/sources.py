from __future__ import annotations
from dataclasses import dataclass, field
import hashlib
import os
import re
from typing import Callable, Optional
from urllib.parse import urlparse, parse_qs, unquote

@dataclass(frozen=True)
class SourceProfile:
    name: str
    prefix: str
    video_format: str
    audio_format: str
    cookies_required: bool
    merge_mp4: bool
    extra_args: tuple[str, ...] = ()
    domain_matcher: Optional[Callable[[str], bool]] = None
    id_extractor: Optional[Callable[[str], Optional[str]]] = None
    url_rewriter: Optional[Callable[[str], str]] = None

    def is_match(self, url: str) -> bool:
        if self.domain_matcher:
            return self.domain_matcher(url)
        return False

    def extract_id(self, url: str) -> Optional[str]:
        if self.id_extractor:
            return self.id_extractor(url)
        return None

    def rewrite_url(self, url: str) -> str:
        if self.url_rewriter:
            return self.url_rewriter(url)
        return url


# --- Format constants ---
YOUTUBE_FORMAT = (
    "bestvideo[height<=720][ext=mp4]+bestaudio[ext=m4a]/"
    "best[height<=720][ext=mp4]/best[ext=mp4]/best"
)
YOUTUBE_AUDIO_FORMAT = "bestaudio[abr<=70]/worstaudio[abr>=48]/bestaudio/18/best"

UDEMY_FORMAT = "hls-2564/720p/best"
UDEMY_AUDIO_FORMAT = "worstaudio/hls-audio*/worst"

FACEBOOK_FORMAT = (
    "bestvideo[height<=720][vcodec^=avc]+bestaudio/"
    "bestvideo[height<=720]+bestaudio/best[height<=720]/best"
)
FACEBOOK_AUDIO_FORMAT = "bestaudio/worstaudio/worst"

DEFAULT_WEB_FORMAT = FACEBOOK_FORMAT
DEFAULT_AUDIO_FORMAT = FACEBOOK_AUDIO_FORMAT


# --- Helper matchers & extractors ---
def is_youtube_url(url: str) -> bool:
    try:
        host = (urlparse(url).hostname or "").lower()
    except ValueError:
        return False
    return host in {"youtube.com", "youtu.be", "music.youtube.com"} or host.endswith(
        (".youtube.com",)
    )

def extract_youtube_id(url: str) -> Optional[str]:
    match = (
        re.search(r"[?&]v=([A-Za-z0-9_-]{6,})", url)
        or re.search(r"youtu\.be/([A-Za-z0-9_-]{6,})", url)
        # Shorts use /shorts/<id> instead of ?v=<id> — same video, different
        # player chrome. Missing this pattern doesn't break download (yt-dlp
        # resolves the real id on its own), but it silently broke every
        # caller that keys off OUR extract_id: live_sync's lecture_id /
        # settings_hash / manifest matching, so a Shorts URL could never
        # resolve to (or reuse) an existing dub.
        or re.search(r"/shorts/([A-Za-z0-9_-]{6,})", url)
        # /embed/<id> (trang nhung) va /live/<id> cung la video do.
        or re.search(r"/(?:embed|live)/([A-Za-z0-9_-]{6,})", url)
    )
    return match.group(1) if match else None


def is_udemy_url(url: str) -> bool:
    try:
        host = (urlparse(url).hostname or "").lower()
    except ValueError:
        host = ""
    return host.endswith(".udemy.com") or host == "udemy.com"

def extract_udemy_id(url: str) -> Optional[str]:
    match = re.search(r"/lecture/(\d+)", url)
    return match.group(1) if match else None

def rewrite_udemy_url(url: str) -> str:
    pattern = r"(https?://[^/]+)/course/([^/]+)/learn/lecture/(\d+)"
    match = re.search(pattern, url)
    if match:
        base_url, course_name, lecture_id = match.groups()
        return f"{base_url}/{course_name}/learn/v4/t/lecture/{lecture_id}"
    return url


def is_facebook_url(url: str) -> bool:
    try:
        host = (urlparse(url).hostname or "").lower()
    except ValueError:
        return False
    return (
        host in {"facebook.com", "fb.watch", "fb.com"}
        or host.endswith((".facebook.com", ".fb.com"))
    )

def extract_facebook_video_id(url: str) -> Optional[str]:
    try:
        parsed = urlparse(url)
    except ValueError:
        return None
    v_list = parse_qs(parsed.query).get("v")
    if v_list and v_list[0].isdigit():
        return v_list[0]
    m = re.search(r"/(?:reel|videos)/(\d+)", parsed.path or "")
    if m:
        return m.group(1)
    return None


def is_twitter_url(url: str) -> bool:
    try:
        host = (urlparse(url).hostname or "").lower()
    except ValueError:
        return False
    return host in {"x.com", "twitter.com"} or host.endswith((".x.com", ".twitter.com"))

def extract_twitter_id(url: str) -> Optional[str]:
    try:
        path = urlparse(url).path
    except ValueError:
        return None
    match = re.search(r"/status/(\d+)", path)
    return match.group(1) if match else None


def is_instagram_url(url: str) -> bool:
    try:
        host = (urlparse(url).hostname or "").lower()
    except ValueError:
        return False
    return host in {"instagram.com"} or host.endswith(".instagram.com")

def extract_instagram_id(url: str) -> Optional[str]:
    try:
        path = urlparse(url).path
    except ValueError:
        return None
    match = re.search(r"/(?:reels?|p|tv)/([A-Za-z0-9_-]+)", path)
    return match.group(1) if match else None


def is_linkedin_url(url: str) -> bool:
    try:
        host = (urlparse(url).hostname or "").lower()
    except ValueError:
        return False
    return host in {"linkedin.com"} or host.endswith(".linkedin.com")

def extract_linkedin_id(url: str) -> Optional[str]:
    try:
        path = urlparse(url).path
    except ValueError:
        return None
    match = re.search(r"(?:ugcPost|activity)[-:](\d+)", path)
    if match:
        return match.group(1)
    try:
        query = urlparse(url).query
        v_list = parse_qs(query)
        for val in v_list.values():
            if val and any(x in val[0] for x in ("ugcPost-", "activity-", "ugcPost:", "activity:")):
                m = re.search(r"(?:ugcPost|activity)[-:](\d+)", val[0])
                if m:
                    return m.group(1)
    except Exception:
        pass
    return None


def _unwrap_linkedin_learning_share(url: str) -> str:
    """Link share doanh nghiep `/learning-login/share?...&redirect=<encoded>`
    -> URL khoa hoc thuc su nam trong tham so redirect (parse_qs da URL-decode)."""
    try:
        parsed = urlparse(url)
    except ValueError:
        return url
    if "/learning-login/" not in (parsed.path or ""):
        return url
    redirect_list = parse_qs(parsed.query).get("redirect")
    if redirect_list and redirect_list[0].lower().startswith(("http://", "https://")):
        # Chi chap nhan redirect ve chinh linkedin.com — chan URL share gia mao
        # tro yt-dlp sang domain khac (open-redirect).
        try:
            target_host = (urlparse(redirect_list[0]).hostname or "").lower()
        except ValueError:
            return url
        if target_host == "linkedin.com" or target_host.endswith(".linkedin.com"):
            return redirect_list[0]
    return url

# LinkedIn Learning phuc vu cung mot bai duoi 2 dang URL: slug tran va slug
# kem ma-so bai giang (>=6 chu so, vd "...-and-shell-33802895"). Bo duoi so nay
# de 2 dang tro ve cung id/URL — nguong 6 chu so tranh nham slug that nhu
# "part-2" hay "step-3".
_LINKEDIN_LECTURE_NUM_SUFFIX = re.compile(r"-\d{6,}$")

def _strip_linkedin_lecture_suffix(slug: str) -> str:
    return _LINKEDIN_LECTURE_NUM_SUFFIX.sub("", slug or "")

def is_linkedin_learning_url(url: str) -> bool:
    try:
        parsed = urlparse(url)
    except ValueError:
        return False
    host = (parsed.hostname or "").lower()
    if host != "linkedin.com" and not host.endswith(".linkedin.com"):
        return False
    path = parsed.path or ""
    return path.startswith("/learning/") or path.startswith("/learning-login/")

def extract_linkedin_learning_id(url: str) -> Optional[str]:
    target = _unwrap_linkedin_learning_share(url)
    try:
        path = urlparse(target).path or ""
    except ValueError:
        return None
    match = re.search(r"/learning/([^/?#]+)(?:/([^/?#]+))?", path)
    if not match:
        return None
    course, lesson = match.group(1), match.group(2)
    if lesson:
        return f"{course}_{_strip_linkedin_lecture_suffix(lesson)}"
    return course

def rewrite_linkedin_learning_url(url: str) -> str:
    return _unwrap_linkedin_learning_share(url)


def is_coursera_url(url: str) -> bool:
    try:
        host = (urlparse(url).hostname or "").lower()
    except ValueError:
        return False
    return host == "coursera.org" or host.endswith(".coursera.org")


# `/learn/<course-slug>/lecture/<itemId>/<lesson-slug>` — itemId (vd "qWIsr") la
# khoa that su ma API Coursera dung; lesson-slug o duoi chi de doc cho de.
_COURSERA_LECTURE_RE = re.compile(r"/learn/([^/?#]+)/lecture/([^/?#]+)")


def parse_coursera_lecture(url: str) -> Optional[tuple[str, str]]:
    """(course_slug, item_id) cho URL bai giang; None neu khong phai bai giang."""
    try:
        path = urlparse(url).path or ""
    except ValueError:
        return None
    match = _COURSERA_LECTURE_RE.search(path)
    return (match.group(1), match.group(2)) if match else None


# `/learn/<course-slug>/supplement/<itemId>/<slug>` — bai DOC (CML), khong co
# video: app/coursera_reading.py lay chu de doc thanh mp3 tieng Viet.
_COURSERA_SUPPLEMENT_RE = re.compile(r"/learn/([^/?#]+)/supplement/([^/?#]+)")


def parse_coursera_supplement(url: str) -> Optional[tuple[str, str]]:
    """(course_slug, item_id) cho URL bai doc; None neu khong phai bai doc."""
    if not is_coursera_url(url):
        return None
    match = _COURSERA_SUPPLEMENT_RE.search(urlparse(url).path or "")
    return (match.group(1), match.group(2)) if match else None


# `/learn/<course-slug>/ungradedWidget/<itemId>/<slug>` — widget tuong tac
# (Storyline 360) khong co video lan chu trong HTML: app/coursera_widget.py
# doi iframe qua onDemandWidgetSessions.v1 roi dung app/storyline.py.
_COURSERA_WIDGET_RE = re.compile(r"/learn/([^/?#]+)/ungradedWidget/([^/?#]+)", re.I)


def parse_coursera_ungraded_widget(url: str) -> Optional[tuple[str, str]]:
    """(course_slug, item_id) cho URL widget tuong tac; None neu khong phai."""
    if not is_coursera_url(url):
        return None
    match = _COURSERA_WIDGET_RE.search(urlparse(url).path or "")
    return (match.group(1), match.group(2)) if match else None


def extract_coursera_id(url: str) -> Optional[str]:
    parsed = parse_coursera_lecture(url)
    if parsed:
        return f"{parsed[0]}_{parsed[1]}"
    # URL cap khoa hoc (khong tro toi bai cu the) van cho ra id on dinh de
    # cache/live-sync co khoa lam viec, giong cach linkedin_learning lam.
    try:
        path = urlparse(url).path or ""
    except ValueError:
        return None
    match = re.search(r"/learn/([^/?#]+)", path)
    return match.group(1) if match else None


def _is_deeplearning_ai_url(url: str) -> bool:
    from app.deeplearning_ai import is_deeplearning_ai_url

    return is_deeplearning_ai_url(url)


def _extract_deeplearning_ai_id(url: str) -> Optional[str]:
    from app.deeplearning_ai import extract_deeplearning_ai_id

    return extract_deeplearning_ai_id(url)


def is_generic_url(url: str) -> bool:
    return url.lower().startswith(("http://", "https://"))


def is_local_path_url(url: str) -> bool:
    """True when `url` is actually a path to a video file already on disk."""
    return not url.lower().startswith(("http://", "https://")) and os.path.isfile(url)


# --- Registry profiles list ---
REGISTRY: tuple[SourceProfile, ...] = (
    SourceProfile(
        name="youtube",
        prefix="yt",
        video_format=YOUTUBE_FORMAT,
        audio_format=YOUTUBE_AUDIO_FORMAT,
        cookies_required=False,
        merge_mp4=True,
        extra_args=("--extractor-args", "youtube:player-client=android"),
        domain_matcher=is_youtube_url,
        id_extractor=extract_youtube_id,
    ),
    SourceProfile(
        name="udemy",
        prefix="ud",
        video_format=UDEMY_FORMAT,
        audio_format=UDEMY_AUDIO_FORMAT,
        cookies_required=True,
        merge_mp4=False,
        domain_matcher=is_udemy_url,
        id_extractor=extract_udemy_id,
        url_rewriter=rewrite_udemy_url,
    ),
    SourceProfile(
        name="facebook",
        prefix="fb",
        video_format=FACEBOOK_FORMAT,
        audio_format=FACEBOOK_AUDIO_FORMAT,
        cookies_required=False,
        merge_mp4=True,
        domain_matcher=is_facebook_url,
        id_extractor=extract_facebook_video_id,
    ),
    SourceProfile(
        name="twitter",
        prefix="tw",
        video_format=DEFAULT_WEB_FORMAT,
        audio_format=DEFAULT_AUDIO_FORMAT,
        cookies_required=False,
        merge_mp4=True,
        domain_matcher=is_twitter_url,
        id_extractor=extract_twitter_id,
    ),
    SourceProfile(
        name="instagram",
        prefix="ig",
        video_format=DEFAULT_WEB_FORMAT,
        audio_format=DEFAULT_AUDIO_FORMAT,
        cookies_required=True,
        merge_mp4=True,
        domain_matcher=is_instagram_url,
        id_extractor=extract_instagram_id,
    ),
    # Phai dung TRUOC "linkedin": ca hai cung match host linkedin.com,
    # nhung /learning/ can cookies dang nhap (giong Udemy Business).
    SourceProfile(
        name="linkedin_learning",
        prefix="lil",
        video_format=DEFAULT_WEB_FORMAT,
        audio_format=DEFAULT_AUDIO_FORMAT,
        cookies_required=True,
        merge_mp4=True,
        # URL khoa hoc (khong co slug bai hoc) la playlist voi yt-dlp;
        # gioi han 1 muc de khong keo ca khoa hoc ve nhu su co Udemy cu.
        extra_args=("--playlist-items", "1"),
        domain_matcher=is_linkedin_learning_url,
        id_extractor=extract_linkedin_learning_id,
        url_rewriter=rewrite_linkedin_learning_url,
    ),
    SourceProfile(
        name="linkedin",
        prefix="li",
        video_format=DEFAULT_WEB_FORMAT,
        audio_format=DEFAULT_AUDIO_FORMAT,
        cookies_required=False,
        merge_mp4=True,
        domain_matcher=is_linkedin_url,
        id_extractor=extract_linkedin_id,
    ),
    # Coursera khong nhung video vao HTML, nen yt-dlp generic vo dung o day.
    # `app/coursera.py` giai URL bai giang thanh MP4/MP3 truc tiep truoc, roi
    # moi dua cho yt-dlp — vi the format chi can "best" (chi co dung mot lua
    # chon). cookies_required=False: khoa cho hoc thu tra du du lieu cho khach
    # an danh; khoa tra phi van dung duoc cookies.txt neu nguoi dung cung cap.
    SourceProfile(
        name="coursera",
        prefix="cs",
        # "b" chu khong phai "best": ta da tu chon san dung MOT URL truc tiep,
        # nen yt-dlp chi co mot format de chon. "best" lam yt-dlp in canh bao
        # "selects the best pre-merged format" o moi lan tai, gay nhieu log.
        video_format="b",
        audio_format="b",
        cookies_required=False,
        merge_mp4=False,
        domain_matcher=is_coursera_url,
        id_extractor=extract_coursera_id,
    ),
    # DeepLearning.AI: HTML an danh da nhung HLS + MP4 360p + phu de VTT chinh
    # thuc (__NEXT_DATA__), app/deeplearning_ai.py giai truoc roi giao URL truc
    # tiep cho yt-dlp nhu Coursera. Video: HLS master, chon <=720p.
    SourceProfile(
        name="deeplearning_ai",
        prefix="dl",
        video_format="b[height<=720]/b",
        audio_format="b",
        cookies_required=False,
        merge_mp4=False,
        domain_matcher=_is_deeplearning_ai_url,
        id_extractor=_extract_deeplearning_ai_id,
    ),
    SourceProfile(
        name="local",
        prefix="lf",
        video_format="",
        audio_format="",
        cookies_required=False,
        merge_mp4=False,
        domain_matcher=is_local_path_url,
    ),
    # Generic fallback must be the last item
    SourceProfile(
        name="generic",
        prefix="h",
        video_format=DEFAULT_WEB_FORMAT,
        audio_format=DEFAULT_AUDIO_FORMAT,
        cookies_required=False,
        merge_mp4=True,
        domain_matcher=is_generic_url,
    ),
)

def resolve_profile(url: str, source: Optional[str] = None) -> SourceProfile:
    if source:
        source_clean = source.strip().lower()
        for p in REGISTRY:
            if p.name == source_clean:
                return p
    for p in REGISTRY:
        if p.is_match(url):
            return p
    # Fallback to generic if it's a URL, or the last item
    return REGISTRY[-1]
