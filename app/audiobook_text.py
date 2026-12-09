"""Turn a plain-text or Markdown document into ordered narration cues."""

from __future__ import annotations

import re
from dataclasses import dataclass

from markdown_it import MarkdownIt
from markdown_it.token import Token

from app.coursera_reading import TTS_MAX_CHARS
from app.reading_dub import plan_cues

MAX_TEXT_BYTES = 1024 * 1024
MAX_TEXT_CHARS = 100_000


@dataclass(frozen=True)
class _Block:
    text: str
    kind: str
    line: int


def decode_document(data: bytes) -> str:
    if len(data) > MAX_TEXT_BYTES:
        raise ValueError("Tệp văn bản vượt quá 1 MiB.")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ValueError("Tệp văn bản phải dùng mã hóa UTF-8.") from None


def _visible_text(tokens: list[Token]) -> str:
    parts = []
    for token in tokens:
        if token.type in {"text", "code_inline"}:
            parts.append(token.content)
        elif token.type in {"softbreak", "hardbreak"}:
            parts.append(" ")
        elif token.type == "image":
            parts.append(_visible_text(token.children or []))
    return "".join(parts)


def _markdown_blocks(source: str) -> list[_Block]:
    lines = source.split("\n")
    blocks: list[_Block] = []
    previous_heading_end = 0
    parser = MarkdownIt("commonmark", {"html": False})
    tokens = parser.parse(source)
    for index, token in enumerate(tokens):
        if token.type == "inline":
            text = " ".join(_visible_text(token.children or []).split())
            is_heading = tokens[index - 1].type == "heading_open"
        elif token.type in {"fence", "code_block"}:
            text = " ".join(token.content.split())
            is_heading = False
        else:
            continue

        if not text:
            continue
        start, end = token.map
        if is_heading and blocks and blocks[-1].kind == "heading" and blocks[-1].text == text:
            if not any(line.strip() for line in lines[previous_heading_end:start]):
                previous_heading_end = end
                continue
        blocks.append(_Block(text, "heading" if is_heading else "para", start + 1))
        if is_heading:
            previous_heading_end = end
    return blocks


def _plain_blocks(source: str) -> list[_Block]:
    blocks: list[_Block] = []
    lines: list[str] = []
    start = 1
    for line_number, line in enumerate(source.split("\n") + [""], start=1):
        if line.strip():
            if not lines:
                start = line_number
            lines.append(line)
        elif lines:
            blocks.append(_Block(" ".join(" ".join(lines).split()), "para", start))
            lines.clear()
    return blocks


def parse_document(text: str, markdown: bool, title: str | None = None) -> tuple[str, list[dict]]:
    source = text.removeprefix("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    if len(source) > MAX_TEXT_CHARS:
        raise ValueError("Văn bản vượt quá 100.000 ký tự.")
    if "\x00" in source:
        raise ValueError("Văn bản chứa ký tự NUL.")
    blocks = _markdown_blocks(source) if markdown else _plain_blocks(source)
    if not blocks:
        raise ValueError("Không có nội dung để đọc.")

    heading_index = None
    headings = []
    for index, block in enumerate(blocks):
        if re.search(rf"\S{{{TTS_MAX_CHARS + 1},}}", block.text):
            raise ValueError(f"Từ hoặc chuỗi liền vượt quá {TTS_MAX_CHARS} ký tự trong đoạn bắt đầu ở dòng {block.line}.")
        if block.kind == "heading":
            heading_index = index
        headings.append(heading_index)

    narration = plan_cues([block.text for block in blocks], [block.kind for block in blocks])
    if any(len(cue.text) > TTS_MAX_CHARS for cue in narration) or (
        " ".join(cue.text for cue in narration) != " ".join(block.text for block in blocks)
    ):
        raise ValueError("Không thể chia văn bản thành các đoạn đọc đầy đủ.")
    cues = [
        {
            "index": index,
            "text": cue.text,
            "pause_after_ms": cue.pause_after_ms,
            "kind": blocks[cue.line_index].kind,
            "line_index": cue.line_index,
            "heading_index": headings[cue.line_index],
        }
        for index, cue in enumerate(narration)
    ]
    inferred_title = next((block.text for block in blocks if block.kind == "heading"), "")
    return (title or "").strip() or inferred_title, cues
