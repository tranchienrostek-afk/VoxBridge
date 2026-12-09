"""Bai tuong tac Articulate Storyline 360 -> cac dong tieng Anh [n] de dich.

Gap lan dau 2026-10-22 voi lab IBM Skills Network (cf-courses-data...appdomain.cloud
/.../Choose_Architecture/index.html): index.html gan nhu rong, chu chi hien khi
trinh phat Storyline chay JS — bo trich chu thuong (`web_article`) chi lay duoc
tieu de + cau bao loi "Internet connection lost". Chu that nam trong:

- `html5/data/js/data.js`  -> danh sach scene/slide (bo scene he thong
  `isMessageScene`: hop thoai "Select one", "Scroll to Bottom"...);
- `html5/data/js/<slideId>.js` -> moi slide mot file, cac lop (`slideLayers`,
  lop 0 = nen, lop sau = hien khi bam: mo ta, Correct!/Try again...).

Moi file la `window.globalProvideData('<kind>', '<JSON trong chuoi JS nhay don>')`.
Chu cua mot khung: `textLib[].vartext.blocks[].spans[].text` (moi block = mot doan).
Span font Wingdings/Symbol la icon trang tri (vd "P" = dau tick), bo qua.
Bai do khong co mp3/mp4 nao; neu bai khac co (`story_content/*.mp3`) thi liet ke.
"""
from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Callable, Optional
from urllib.parse import urljoin

from app.coursera_reading import ReadingLine, ReadingMedia

_MARKER_RE = re.compile(r"Created using Storyline|html5/lib/scripts/bootstrapper", re.I)
_PROVIDE_RE = re.compile(r"globalProvideData\(\s*'[^']*'\s*,\s*'(.*)'\s*\)\s*;?\s*$", re.S)
_ICON_FONT_RE = re.compile(r"Wingdings|Webdings|Symbol", re.I)
_MEDIA_RE = re.compile(r"story_content/[\w./-]+\.(mp3|m4a|wav|mp4|webm)", re.I)
_WS_RE = re.compile(r"\s+")
_UNTITLED = "Untitled Slide"
_FETCH_WORKERS = 6
_SIMPLE_ESCAPES = {"n": "\n", "r": "\r", "t": "\t", "b": "\b", "f": "\f", "v": "\v", "0": "\0"}


class StorylineError(Exception):
    pass


@dataclass(frozen=True)
class StorylineSlide:
    number: int
    title: str
    layers: tuple  # tuple[tuple[str, ...], ...] — lop 0 la nen


def is_storyline_html(html: str) -> bool:
    return bool(_MARKER_RE.search(html or ""))


def data_base_url(page_url: str) -> str:
    return urljoin(page_url, "html5/data/js/")


def _js_unescape(body: str) -> str:
    """Giai chuoi JS nhay don (\\' \\\\ \\n \\uXXXX \\xXX...) -> van ban JSON."""
    out: list[str] = []
    i, n = 0, len(body)
    while i < n:
        ch = body[i]
        if ch != "\\" or i + 1 >= n:
            out.append(ch)
            i += 1
            continue
        nxt = body[i + 1]
        if nxt == "u" and i + 6 <= n:
            out.append(chr(int(body[i + 2:i + 6], 16)))
            i += 6
        elif nxt == "x" and i + 4 <= n:
            out.append(chr(int(body[i + 2:i + 4], 16)))
            i += 4
        else:
            out.append(_SIMPLE_ESCAPES.get(nxt, nxt))
            i += 2
    return "".join(out)


def parse_provide_data(js_text: str) -> dict:
    match = _PROVIDE_RE.search((js_text or "").lstrip("﻿"))
    if not match:
        raise StorylineError("File dữ liệu Storyline không đúng dạng globalProvideData.")
    try:
        return json.loads(_js_unescape(match.group(1)))
    except (ValueError, json.JSONDecodeError) as exc:
        raise StorylineError(f"Không đọc được dữ liệu Storyline: {exc}") from exc


def content_slide_ids(data: dict) -> list[str]:
    """Id file slide theo thu tu bai, bo scene he thong (hop thoai cua trinh phat)."""
    ids: list[str] = []
    for scene in data.get("scenes") or []:
        if scene.get("isMessageScene"):
            continue
        for slide in scene.get("slides") or []:
            slide_id = str(slide.get("id") or "").split(".")[-1]
            if slide_id:
                ids.append(slide_id)
    return ids


def _block_text(block: dict) -> str:
    spans = block.get("spans") or []
    text = "".join(
        str(span.get("text") or "")
        for span in spans
        if not _ICON_FONT_RE.search(str((span.get("style") or {}).get("fontFamily") or ""))
    )
    return _WS_RE.sub(" ", text).strip()


def _collect(objects: list, out: list[str]) -> None:
    for obj in objects or []:
        for text_data in obj.get("textLib") or []:
            for block in (text_data.get("vartext") or {}).get("blocks") or []:
                text = _block_text(block)
                if text:
                    out.append(text)
        _collect(obj.get("objects") or [], out)


def slide_layers(slide: dict) -> tuple:
    """Cac doan chu theo tung lop; mot doan da gap o lop truoc thi khong lap lai."""
    seen: set[str] = set()
    layers = []
    for layer in slide.get("slideLayers") or []:
        found: list[str] = []
        _collect(layer.get("objects") or [], found)
        unique = []
        for text in found:
            if text not in seen:
                seen.add(text)
                unique.append(text)
        layers.append(tuple(unique))
    return tuple(layers)


def slide_heading(number: int, title: str) -> str:
    title = _WS_RE.sub(" ", title or "").strip()
    if not title or title == _UNTITLED:
        return f"Slide {number}"
    return f"Slide {number}: {title}"


def build_lines(slides: list[StorylineSlide]) -> tuple:
    lines: list[ReadingLine] = []
    for slide in slides:
        body = [text for layer in slide.layers for text in layer]
        if not body:
            continue
        lines.append(ReadingLine(text=slide_heading(slide.number, slide.title), kind="heading"))
        lines.extend(ReadingLine(text=text, kind="para") for text in body)
    return tuple(lines)


def build_markdown(title: str, slides: list[StorylineSlide]) -> str:
    """Ban de doc theo slide; so [n] trung voi file .txt xuat ra (ke ca dong tieu de slide)."""
    parts = [f"# {title}", ""]
    n = 0
    for slide in slides:
        if not any(slide.layers):
            continue
        n += 1
        parts += [f"## [{n}] {slide_heading(slide.number, slide.title)}", ""]
        for index, layer in enumerate(slide.layers):
            if not layer:
                continue
            if index:
                parts += [f"_(Lớp {index} — hiện khi bấm/chọn)_", ""]
            for text in layer:
                n += 1
                parts.append(f"[{n}] {text}")
            parts.append("")
    return "\n".join(parts).rstrip() + "\n"


def find_media(js_texts: list[str], base_url: str) -> tuple:
    page_root = urljoin(base_url, "../../../")
    found: dict[str, ReadingMedia] = {}
    for text in js_texts:
        for match in _MEDIA_RE.finditer(text or ""):
            path = match.group(0)
            ext = match.group(1).lower()
            kind = "video" if ext in ("mp4", "webm") else "audio"
            found.setdefault(path, ReadingMedia(name=path.rsplit("/", 1)[-1], extension=ext,
                                                type_name=kind, url=urljoin(page_root, path)))
    return tuple(found.values())


def fetch_slides(page_url: str, fetch_text: Callable[[str], Optional[str]]) -> tuple[list[StorylineSlide], tuple]:
    """`fetch_text(url)` -> noi dung, hoac None neu file khong ton tai (slide bi bo qua)."""
    base = data_base_url(page_url)
    data_js = fetch_text(base + "data.js")
    if not data_js:
        raise StorylineError("Không tải được html5/data/js/data.js của bài Storyline.")
    ids = content_slide_ids(parse_provide_data(data_js))
    with ThreadPoolExecutor(max_workers=_FETCH_WORKERS) as pool:
        texts = list(pool.map(lambda slide_id: fetch_text(f"{base}{slide_id}.js"), ids))
    slides: list[StorylineSlide] = []
    for text in texts:
        if not text:
            continue
        slide = parse_provide_data(text)
        slides.append(StorylineSlide(number=len(slides) + 1, title=str(slide.get("title") or ""),
                                     layers=slide_layers(slide)))
    return slides, find_media(texts, base)
