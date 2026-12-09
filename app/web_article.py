"""Trang web CHU (bai blog, tai lieu) -> cac dong tieng Anh [n] de dich va doc mp3.

Dung khi link khong thuoc nen tang video nao va trang khong co video, phu de
hay mp3: chu cua bai chinh la "phu de". Ket qua co cung hinh dang voi bai doc
Coursera (`ReadingLine` heading/para/item/row) nen luong dich + doc mp3
(`app/routes_reading.py`, `app/reading_dub.py`) dung lai nguyen ven.

Thu that (2026-10-16) voi anthropic.com/engineering/demystifying-evals-for-ai-agents:
chu render san trong HTML (khong can JS), nam trong <article>; tieu de h1 o
NGOAI article; bang co <ul>/<br> trong o; 2 khoi <pre> la YAML (bo qua).
Media nhung (<video>/<audio>/<iframe> YouTube...) van duoc liet ke de nguoi
dung biet trang co media — khi do nen long tieng video thay vi doc chu.
"""
from __future__ import annotations

import hashlib
import ipaddress
import re
import socket
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Optional
from urllib.parse import urljoin, urlparse, urlunparse

from bs4 import BeautifulSoup, NavigableString, Tag

from app import learning_sessions, storyline
from app.coursera_reading import ReadingLine, ReadingMedia

DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/130.0 Safari/537.36"
)
_TIMEOUT = 20
_MAX_BYTES = 8 * 1024 * 1024
_MAX_ATTEMPTS = 2

# Bo han ca nhanh (va moi thu ben trong): khong phai noi dung bai.
_DROP_TAGS = (
    "script", "style", "noscript", "template", "svg", "canvas", "nav", "aside",
    "footer", "form", "button", "select", "input", "textarea", "pre", "dialog",
)
_HEADINGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
_INLINE = {
    "a", "abbr", "b", "bdi", "bdo", "cite", "code", "data", "del", "dfn", "em",
    "font", "i", "ins", "kbd", "label", "mark", "q", "s", "samp", "small",
    "span", "strong", "sub", "sup", "time", "u", "var", "wbr", "br", "img",
}
_MEDIA_EXTENSIONS = {"mp3", "m4a", "wav", "aac", "ogg", "oga", "mp4", "webm", "mov", "m3u8"}
_VIDEO_EMBED_RE = re.compile(r"(youtube\.com|youtube-nocookie\.com|youtu\.be|vimeo\.com|wistia|loom\.com)", re.I)
_TITLE_SUFFIX_RE = re.compile(r"\s+[|\\\-–—]\s+[^|\\\-–—]{1,40}$")
_WS_RE = re.compile(r"\s+")
# get_text(" ") chen khoang trang quanh moi the inline: "agents , agents" -> "agents, agents".
_SPACE_BEFORE_PUNCT_RE = re.compile(r"\s+([,.;:!?)\]%])")
_SPACE_AFTER_OPEN_RE = re.compile(r"([(\[])\s+")
_BULLET_RE = re.compile(r"^[•·▪‣◦●○■□\-–*]\s*")
# Khoi noi dung nam LONG trong khoi lon hon (article trong main) duoc uu tien
# neu giu duoc it nhat ty le chu nay — bo duoc newsletter/footer cua main.
_NESTED_ROOT_MIN_RATIO = 0.8
# Tieu de trang chi chen vao dau neu khong xuat hien trong ngan nay dong dau.
_TITLE_LOOKAHEAD = 5
_BR_MARK = ""


class WebArticleError(Exception):
    pass


class WebArticleHTTPError(WebArticleError):
    def __init__(self, message: str, status: int):
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class WebArticle:
    url: str
    item_id: str
    title: str
    lines: tuple
    media: tuple
    markdown: str = ""  # ban doc theo slide (Storyline); rong voi trang thuong


def _clean(text: str) -> str:
    text = _WS_RE.sub(" ", text or "").strip()
    text = _SPACE_BEFORE_PUNCT_RE.sub(r"\1", text)
    return _SPACE_AFTER_OPEN_RE.sub(r"\1", text)


def normalize_url(url: str) -> str:
    """Bo #fragment (cung mot trang) de cung bai -> cung reading_id."""
    parsed = urlparse((url or "").strip())
    return urlunparse(parsed._replace(fragment=""))


def article_item_id(url: str) -> str:
    return hashlib.sha1(normalize_url(url).encode("utf-8")).hexdigest()[:8]


def is_web_page_url(url: str) -> bool:
    """http(s) va KHONG thuoc nen tang video nao da biet (YouTube, Udemy, ...)."""
    from app.sources import resolve_profile

    value = (url or "").strip()
    parsed = urlparse(value)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return False
    return resolve_profile(value).name == "generic"


# --- tai trang ------------------------------------------------------------------

def _check_public_host(url: str) -> None:
    """Server chay tren may nguoi dung: khong cho link tro vao mang noi bo
    (127.0.0.1, 192.168.x, metadata cloud...) — ke ca qua redirect."""
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise WebArticleError("Chỉ hỗ trợ link http(s).")
    try:
        infos = socket.getaddrinfo(parsed.hostname, None)
    except socket.gaierror as exc:
        raise WebArticleError(f"Không phân giải được tên miền {parsed.hostname}: {exc}") from exc
    for info in infos:
        ip = ipaddress.ip_address(info[4][0].split("%")[0])
        if not ip.is_global:
            raise WebArticleError(f"Từ chối địa chỉ nội bộ {ip} ({parsed.hostname}).")


class _PublicRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _check_public_host(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _charset_from_meta(raw: bytes) -> Optional[str]:
    match = re.search(rb"<meta[^>]+charset=[\"']?([A-Za-z0-9_\-]+)", raw[:4096], re.I)
    return match.group(1).decode("ascii") if match else None


def fetch_html(url: str, user_agent: Optional[str] = None) -> tuple[str, str]:
    """(html, url cuoi sau redirect). Loi mang/HTTP -> WebArticleError."""
    _check_public_host(url)
    opener = urllib.request.build_opener(_PublicRedirectHandler())
    req = urllib.request.Request(url, headers={
        "User-Agent": user_agent or DEFAULT_USER_AGENT,
        "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.5",
        "Accept-Language": "en-US,en;q=0.8",
    })
    last: Optional[Exception] = None
    for _attempt in range(_MAX_ATTEMPTS):
        try:
            with opener.open(req, timeout=_TIMEOUT) as resp:
                ctype = resp.headers.get_content_type() or ""
                if ctype.startswith(("audio/", "video/")):
                    raise WebArticleError(
                        f"Link này là file {ctype}, không phải trang chữ — dùng nút \"Bắt đầu\" để lồng tiếng."
                    )
                raw = resp.read(_MAX_BYTES + 1)
                if len(raw) > _MAX_BYTES:
                    raise WebArticleError("Trang quá lớn (> 8 MB).")
                charset = resp.headers.get_content_charset() or _charset_from_meta(raw) or "utf-8"
                try:
                    return raw.decode(charset, "replace"), resp.geturl()
                except LookupError:
                    return raw.decode("utf-8", "replace"), resp.geturl()
        except urllib.error.HTTPError as exc:
            if exc.code < 500:
                raise WebArticleHTTPError(f"Trang trả về HTTP {exc.code}.", exc.code) from exc
            last = exc
        except (urllib.error.URLError, OSError) as exc:
            last = exc
    raise WebArticleError(f"Không tải được trang: {last}") from last


# --- trich chu (thuan, khong mang) -----------------------------------------------

def _text_len(el: Tag) -> int:
    return sum(len(p.get_text(" ", strip=True)) for p in el.find_all("p"))


def _pick_root(soup: BeautifulSoup) -> Tag:
    """Khoi noi dung chinh: <article>/<main>/role=main/articleBody nhieu chu
    trong <p> nhat; khong co thi ca <body>."""
    candidates = soup.find_all(["article", "main"])
    candidates += soup.select('[role="main"], [itemprop="articleBody"]')
    best = max(candidates, key=_text_len, default=None)
    if best is None or _text_len(best) < 200:
        return soup.body or soup
    floor = _text_len(best) * _NESTED_ROOT_MIN_RATIO
    while True:
        inner = [c for c in candidates if c is not best and best in c.parents and _text_len(c) >= floor]
        if not inner:
            return best
        best = max(inner, key=_text_len)


def _title(soup: BeautifulSoup) -> str:
    og = soup.find("meta", attrs={"property": "og:title"})
    if og and _clean(og.get("content", "")):
        return _clean(og["content"])
    h1 = soup.find("h1")
    if h1 and h1.get_text(strip=True):
        return _clean(h1.get_text(" "))
    raw = _clean(soup.title.get_text(" ")) if soup.title else ""
    return _TITLE_SUFFIX_RE.sub("", raw) or "Trang web"


def _inline_text(el) -> str:
    return _clean(el.get_text(" ")) if isinstance(el, Tag) else _clean(str(el))


def _cell_text(cell: Tag) -> str:
    """O bang co the chua <ul>/<br>: moi muc mot y, noi bang "; "."""
    items = [_BULLET_RE.sub("", _inline_text(li)) for li in cell.find_all("li")]
    if items:
        for lst in cell.find_all(["ul", "ol"]):
            lst.extract()
        head = _inline_text(cell)
        return "; ".join(x for x in [head, *items] if x)
    return "; ".join(_br_lines(cell))


def _br_lines(el: Tag) -> list[str]:
    """Chu cua mot khoi, tach tai <br> (mot <p> co the chua nhieu doan noi bang <br><br>)."""
    # Dau rieng (ky tu private-use), KHONG dung "\n": xuong dong trong ma nguon
    # HTML chi la khoang trang, khong phai ngat doan.
    for br in el.find_all("br"):
        br.replace_with(_BR_MARK)
    parts = (_BULLET_RE.sub("", _clean(part)) for part in el.get_text(" ").split(_BR_MARK))
    return [part for part in parts if part]


def _table_rows(table: Tag) -> list[str]:
    """Moi hang mot cau "Cot: gia tri. Cot: gia tri." (cung luat bai doc Coursera)."""
    header: list[str] = []
    rows: list[str] = []
    for tr in table.find_all("tr"):
        cells = tr.find_all(["th", "td"], recursive=False)
        if cells and all(c.name == "th" for c in cells):
            header = [_inline_text(c) for c in cells]
            continue
        parts = []
        for i, cell in enumerate(cells):
            text = _cell_text(cell)
            if not text:
                continue
            label = header[i] if i < len(header) and header[i] else ""
            parts.append(f"{label}: {text}" if label else text)
        if parts:
            rows.append(" ".join(p if p.endswith((".", "!", "?")) else p + "." for p in parts))
    return rows


def _list_items(lst: Tag, lines: list[ReadingLine]) -> None:
    for li in lst.find_all("li", recursive=False):
        # Chi danh sach con TRUC TIEP cua muc nay; cap sau do de quy tu lo.
        nested = [c.extract() for c in li.find_all(["ul", "ol"]) if c.find_parent("li") is li]
        text = _inline_text(li)
        if text:
            lines.append(ReadingLine(text=text, kind="item"))
        for sub in nested:
            _list_items(sub, lines)


def _walk(el: Tag, lines: list[ReadingLine]) -> None:
    buffer: list[str] = []  # chu nam truc tiep trong div (khong boc <p>)

    def flush() -> None:
        text = _clean(" ".join(buffer))
        buffer.clear()
        if text:
            lines.append(ReadingLine(text=text, kind="para"))

    for child in list(el.children):
        if isinstance(child, NavigableString):
            if child.__class__ is NavigableString:  # bo Comment/CData/Doctype
                buffer.append(str(child))
            continue
        if not isinstance(child, Tag):
            continue
        name = child.name
        if name in _INLINE:
            if name != "img":
                buffer.append(child.get_text(" "))
            continue
        flush()
        if name in _HEADINGS:
            text = _inline_text(child)
            if text:
                lines.append(ReadingLine(text=text, kind="heading"))
        elif name in ("p", "figcaption", "dt", "dd", "caption"):
            lines.extend(ReadingLine(text=text, kind="para") for text in _br_lines(child))
        elif name in ("ul", "ol"):
            _list_items(child, lines)
        elif name == "table":
            lines.extend(ReadingLine(text=row, kind="row") for row in _table_rows(child))
        else:
            _walk(child, lines)
    flush()


def _media_kind(url: str) -> Optional[tuple[str, str]]:
    path = urlparse(url).path.lower()
    ext = path.rsplit(".", 1)[-1] if "." in path.rsplit("/", 1)[-1] else ""
    if ext in _MEDIA_EXTENSIONS:
        return ("audio" if ext in {"mp3", "m4a", "wav", "aac", "ogg", "oga"} else "video"), ext
    return None


def find_media(soup: BeautifulSoup, base_url: str) -> tuple:
    """Video/audio nhung + link file media + iframe YouTube/Vimeo... (khong trung lap)."""
    found: dict[str, ReadingMedia] = {}

    def add(src: Optional[str], type_name: Optional[str] = None) -> None:
        if not src or src.startswith(("data:", "blob:", "javascript:")):
            return
        url = urljoin(base_url, src.strip())
        kind = _media_kind(url)
        if type_name is None and kind is None:
            return
        ext = kind[1] if kind else ""
        name = urlparse(url).path.rsplit("/", 1)[-1] or urlparse(url).hostname or url
        found.setdefault(url, ReadingMedia(name=name, extension=ext,
                                           type_name=type_name or kind[0], url=url))

    for tag in soup.find_all(["video", "audio"]):
        add(tag.get("src"), tag.name)
        for source in tag.find_all("source"):
            add(source.get("src"), tag.name)
    for iframe in soup.find_all("iframe"):
        src = iframe.get("src") or iframe.get("data-src") or ""
        if _VIDEO_EMBED_RE.search(src):
            add(src, "video")
    for a in soup.find_all("a", href=True):
        add(a["href"])
    return tuple(found.values())


def html_to_article(html: str, url: str) -> WebArticle:
    soup = BeautifulSoup(html or "", "html.parser")
    title = _title(soup)
    media = find_media(soup, url)  # truoc khi cat bo nav/iframe...
    root = _pick_root(soup)
    for tag in root.find_all(_DROP_TAGS):
        tag.decompose()
    for tag in root.select('[aria-hidden="true"], [role="navigation"], [hidden]'):
        tag.decompose()

    lines: list[ReadingLine] = []
    _walk(root, lines)
    deduped: list[ReadingLine] = []
    for line in lines:
        if not deduped or deduped[-1].text != line.text:
            deduped.append(line)
    # Tieu de thuong nam ngoai <article> (nhu trang Anthropic): doc no dau tien.
    # Trang khong co chu nao thi de rong (khong chi con moi tieu de) de bao loi.
    if deduped and title and title not in {line.text for line in deduped[:_TITLE_LOOKAHEAD]}:
        deduped.insert(0, ReadingLine(text=title, kind="heading"))
    return WebArticle(url=url, item_id=article_item_id(url), title=title,
                      lines=tuple(deduped), media=media)


def fetch_article_sync(url: str, user_agent: Optional[str] = None) -> WebArticle:
    url = normalize_url(url)
    share_id = learning_sessions.parse_share_id(url)
    if share_id:
        return _learning_session_article(url, share_id, user_agent)
    html, final_url = fetch_html(url, user_agent)
    if storyline.is_storyline_html(html):
        return _storyline_article(html, url, final_url, user_agent)
    article = html_to_article(html, url)
    if not article.lines:
        raise WebArticleError(
            "Không tìm thấy chữ trong trang — có thể trang cần JavaScript hoặc đăng nhập mới hiện nội dung."
        )
    return article


def _storyline_article(html: str, url: str, final_url: str, user_agent: Optional[str]) -> WebArticle:
    """Bai tuong tac Storyline: chu nam trong file JS cua tung slide (app/storyline.py)."""
    def fetch_text(file_url: str) -> Optional[str]:
        try:
            return fetch_html(file_url, user_agent)[0]
        except WebArticleHTTPError as exc:
            if exc.status in (403, 404):  # S3 tra 403 cho file khong ton tai
                return None
            raise

    try:
        slides, media = storyline.fetch_slides(final_url, fetch_text)
    except storyline.StorylineError as exc:
        raise WebArticleError(str(exc)) from exc
    title = _title(BeautifulSoup(html, "html.parser")) or "Storyline"
    lines = storyline.build_lines(slides)
    if not lines:
        raise WebArticleError("Bài Storyline này không có chữ nào trong các slide.")
    return WebArticle(url=url, item_id=article_item_id(url), title=title, lines=lines,
                      media=media, markdown=storyline.build_markdown(title, slides))


def _learning_session_article(url: str, share_id: str, user_agent: Optional[str]) -> WebArticle:
    """Podcast IBM Learning Sessions: trang la SPA rong, chu + mp3 lay tu API (app/learning_sessions.py)."""
    try:
        data = learning_sessions.fetch_session(share_id, lambda api: fetch_html(api, user_agent)[0])
    except learning_sessions.LearningSessionError as exc:
        raise WebArticleError(str(exc)) from exc
    title = " ".join(str(data.get("title") or "").split()) or "Learning Session"
    lines = learning_sessions.session_lines(data)
    if not lines:
        raise WebArticleError("Buổi học này không có lời thoại tiếng Anh.")
    return WebArticle(url=url, item_id=article_item_id(url), title=title,
                      lines=(ReadingLine(text=title, kind="heading"),) + lines,
                      media=learning_sessions.session_media(data))
