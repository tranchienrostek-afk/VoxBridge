"""Bai DOC Coursera (`/learn/<course>/supplement/<itemId>/<slug>`) -> chu de dich.

Bai doc khong co video: noi dung la CML (XML rieng cua Coursera) lay tu
`onDemandSupplements.v1/<courseId>~<itemId>?includes=asset`. Quet 16/16 bai
doc cua mot khoa (2026-10-16) chi thay text/heading/list/table/code/img — khong
bai nao co audio. Chu da nam san trong API nen KHONG can phien am, cung khong
co moc thoi gian nao de khop (khong co video de dong bo): ban dich duoc doc
lan luot thanh mot file mp3 (app/reading_dub.py).

Media nhung (`assetId=...`) van duoc giai qua `assets.v1` — API nay tra
typeName + fileExtension + URL. Chi mo duoc voi anh that; nhanh audio/video
chua gap bai that nao co, nen giu loc theo typeName/duoi file cho rong.
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from typing import Optional

from app.coursera import COURSERA_BASE, CourseraError, _get_json
from app.dub_helpers import parse_numbered_lines
from app.sources import parse_coursera_supplement

# Moi doan dich duoc chia thanh nhieu lan goi TTS, moi lan <= so ky tu nay
# (cung tran voi cue live sync: dai hon VieNeu de doc lap / hut chu).
TTS_MAX_CHARS = 240

_MEDIA_TYPES = {"audio", "video"}
_MEDIA_EXTENSIONS = {"mp3", "m4a", "wav", "aac", "ogg", "mp4", "webm", "mov"}

_WS_RE = re.compile(r"\s+")
_SENTENCE_RE = re.compile(r"(?<=[.!?…])\s+")
_CLAUSE_RE = re.compile(r"(?<=[,;:])\s+")
_TAG_RE = re.compile(r"<[^>]+>")

_EXPORT_PREAMBLE = (
    "Dịch các dòng [n] sau sang tiếng Việt tự nhiên để ĐỌC THÀNH TIẾNG (TTS).\n"
    "Giữ NGUYÊN định dạng \"[n] bản dịch\" — một số một dòng, không gộp, không tách dòng.\n"
    "Bài đọc: {title} ({total} dòng)."
)


@dataclass(frozen=True)
class ReadingLine:
    text: str
    kind: str  # heading | para | item | row


@dataclass(frozen=True)
class ReadingMedia:
    name: str
    extension: str
    type_name: str
    url: str


@dataclass(frozen=True)
class CourseraReading:
    course_slug: str
    item_id: str
    title: str
    lines: tuple
    media: tuple


def _clean(text: str) -> str:
    return _WS_RE.sub(" ", text or "").strip()


def _inline_text(el: ET.Element) -> str:
    return _clean("".join(el.itertext()))


def _table_rows(table: ET.Element) -> list[str]:
    """Bang -> moi hang mot cau "Cot: gia tri. Cot: gia tri." — doc len tu nhien
    hon la doc o lien nhau, va nguoi dich thay ro o nao thuoc cot nao."""
    header: list[str] = []
    rows: list[str] = []
    for tr in table.iter("tr"):
        heads = [_inline_text(c) for c in tr if c.tag == "th"]
        if heads:
            header = heads
            continue
        cells = [_inline_text(c) for c in tr if c.tag == "td"]
        if not any(cells):
            continue
        parts = []
        for i, cell in enumerate(cells):
            if not cell:
                continue
            label = header[i] if i < len(header) and header[i] else ""
            parts.append(f"{label}: {cell}" if label else cell)
        rows.append(" ".join(p if p.endswith((".", "!", "?")) else p + "." for p in parts))
    return rows


def _walk(el: ET.Element, lines: list[ReadingLine], asset_ids: list[str]) -> None:
    for child in el:
        tag = child.tag
        asset_id = child.get("assetId") or (child.get("id") if tag in ("asset", "audio", "video") else None)
        if asset_id and asset_id not in asset_ids:
            asset_ids.append(asset_id)
        if tag == "code":
            continue  # doc code thanh tieng vo nghia
        if tag in ("text", "heading"):
            text = _inline_text(child)
            if text:
                lines.append(ReadingLine(text=text, kind="heading" if tag == "heading" else "para"))
        elif tag == "li":
            text = _inline_text(child)
            if text:
                lines.append(ReadingLine(text=text, kind="item"))
        elif tag == "table":
            lines.extend(ReadingLine(text=row, kind="row") for row in _table_rows(child))
        else:
            _walk(child, lines, asset_ids)


def cml_to_lines(cml: str) -> tuple[list[ReadingLine], list[str]]:
    """CML -> (cac dong doc theo thu tu, cac assetId nhung). Thuan, khong mang."""
    try:
        root = ET.fromstring(cml or "<co-content/>")
    except ET.ParseError:
        # CML hong: van lay duoc chu, mat cau truc (khong tach duoc doan).
        text = _clean(_TAG_RE.sub(" ", cml or ""))
        return ([ReadingLine(text=text, kind="para")] if text else []), []
    lines: list[ReadingLine] = []
    asset_ids: list[str] = []
    _walk(root, lines, asset_ids)
    return lines, asset_ids


def _hard_wrap(text: str, max_chars: int) -> list[str]:
    chunks, current = [], ""
    for word in text.split(" "):
        candidate = f"{current} {word}".strip()
        if current and len(candidate) > max_chars:
            chunks.append(current)
            current = word
        else:
            current = candidate
    if current:
        chunks.append(current)
    return chunks


def _pack(pieces: list[str], max_chars: int) -> list[str]:
    chunks, current = [], ""
    for piece in pieces:
        candidate = f"{current} {piece}".strip()
        if current and len(candidate) > max_chars:
            chunks.append(current)
            current = piece
        else:
            current = candidate
    if current:
        chunks.append(current)
    return chunks


def split_for_tts(text: str, max_chars: int = TTS_MAX_CHARS) -> list[str]:
    """Chia mot doan thanh cac lan doc <= max_chars, uu tien ranh gioi cau, roi
    dau phay, cuoi cung moi cat o khoang trang."""
    text = _clean(text)
    if not text:
        return []
    if len(text) <= max_chars:
        return [text]
    pieces: list[str] = []
    for sentence in _SENTENCE_RE.split(text):
        if len(sentence) <= max_chars:
            pieces.append(sentence)
            continue
        for clause in _pack(_CLAUSE_RE.split(sentence), max_chars):
            pieces.extend([clause] if len(clause) <= max_chars else _hard_wrap(clause, max_chars))
    return _pack(pieces, max_chars)


def build_export_text(reading: CourseraReading) -> str:
    body = "\n".join(f"[{i}] {line.text}" for i, line in enumerate(reading.lines, start=1))
    preamble = _EXPORT_PREAMBLE.format(title=reading.title, total=len(reading.lines))
    return preamble + "\n\n" + body + "\n"


def parse_translation(text: str, expected: int) -> tuple[list[str], list[int]]:
    """Ban dich -> (cac doan theo thu tu, cac so [n] con thieu).

    Co dong `[n]`: khop theo so voi ban da xuat (`expected` dong). Khong co:
    moi dong khac rong la mot doan — cho ban dich lay tu nguon khac (vd phien
    am mp3 bang cong cu ngoai), khong co ban xuat nao de khop so."""
    numbered = parse_numbered_lines(text or "")
    if numbered:
        if expected <= 0:
            return [numbered[k] for k in sorted(numbered) if numbered[k]], []
        lines = [numbered.get(i, "") for i in range(1, expected + 1)]
        return lines, [i for i, line in enumerate(lines, start=1) if not line]
    plain = [_clean(line) for line in (text or "").splitlines()]
    return [line for line in plain if line and not line.startswith("<<<")], []


def _resolve_media(asset_ids: list[str], cookies_file=None, user_agent=None) -> tuple:
    if not asset_ids:
        return ()
    try:
        payload = _get_json(
            COURSERA_BASE + "/api/assets.v1?ids=" + ",".join(asset_ids)
            + "&fields=fileExtension,url,name,typeName",
            cookies_file, user_agent,
        )
    except CourseraError as exc:
        # Khong giai duoc media khong duoc lam mat phan chu (phan chinh).
        print(f"[COURSERA] reading: khong giai duoc asset nhung: {exc}", flush=True)
        return ()
    media = []
    for el in payload.get("elements") or []:
        type_name = str(el.get("typeName") or "").lower()
        ext = str(el.get("fileExtension") or "").lower()
        url = ((el.get("url") or {}) if isinstance(el.get("url"), dict) else {"url": el.get("url")}).get("url")
        if url and (type_name in _MEDIA_TYPES or ext in _MEDIA_EXTENSIONS):
            media.append(ReadingMedia(name=str(el.get("name") or el.get("id")), extension=ext,
                                      type_name=type_name, url=str(url)))
    return tuple(media)


def fetch_reading_sync(
    url: str,
    cookies_file: Optional[str] = None,
    user_agent: Optional[str] = None,
) -> CourseraReading:
    parsed = parse_coursera_supplement(url)
    if not parsed:
        raise ValueError("Không phải link bài đọc Coursera (/learn/<khóa>/supplement/<id>/...).")
    course_slug, item_id = parsed

    materials = _get_json(
        COURSERA_BASE + "/api/onDemandCourseMaterials.v2/?q=slug&slug=" + course_slug
        + "&includes=items&fields=onDemandCourseMaterialItems.v2(name,slug,contentSummary)",
        cookies_file, user_agent,
    )
    elements = materials.get("elements") or []
    if not elements or not elements[0].get("id"):
        raise CourseraError("Khong tim thay courseId cho khoa '%s'" % (course_slug,))
    course_id = elements[0]["id"]
    title = item_id
    for item in (materials.get("linked") or {}).get("onDemandCourseMaterialItems.v2") or []:
        if item.get("id") == item_id:
            title = item.get("name") or item_id
            break

    payload = _get_json(
        COURSERA_BASE + "/api/onDemandSupplements.v1/" + course_id + "~" + item_id
        + "?includes=asset&fields=openCourseAssets.v1(typeName),openCourseAssets.v1(definition)",
        cookies_file, user_agent,
    )
    lines: list[ReadingLine] = []
    asset_ids: list[str] = []
    for asset in (payload.get("linked") or {}).get("openCourseAssets.v1") or []:
        cml = ((asset or {}).get("definition") or {}).get("value") or ""
        asset_lines, ids = cml_to_lines(cml)
        lines.extend(asset_lines)
        asset_ids.extend(i for i in ids if i not in asset_ids)

    return CourseraReading(
        course_slug=course_slug,
        item_id=item_id,
        title=title,
        lines=tuple(lines),
        media=_resolve_media(asset_ids, cookies_file, user_agent),
    )
