"""Chia file transcript của một lô dịch thành từng đợt vừa một tin nhắn
ChatGPT — extension (`extension/udemy-live-sync/chatgpt-bridge.js`) gửi lần
lượt từng đợt vào chatgpt.com, gom câu trả lời rồi gọi import của lô.

Vì sao chia đợt: một lô 60 video có thể hơn 2000 câu; ChatGPT cắt câu trả lời
dài giữa chừng. Mỗi đợt là một prompt TỰ ĐỦ (có lại hướng dẫn định dạng) để
hội thoại dài bị ChatGPT cắt ngữ cảnh đầu vẫn trả đúng định dạng.

Pure: không I/O, không FastAPI.
"""
from __future__ import annotations

import re

DEFAULT_MAX_LINES = 100
DEFAULT_MAX_CHARS = 8000

_NUMBERED_RE = re.compile(r"^\[(\d+)\]\s*(.*)$")
_MARKER_PREFIX = "<<<"

CHUNK_INSTRUCTIONS = (
    "Dịch các dòng [n] dưới đây sang tiếng Việt tự nhiên, văn nói, dùng cho giọng đọc TTS "
    "lồng tiếng video bài giảng.\n"
    "Quy tắc bắt buộc:\n"
    "- Trả lời bằng MỘT khối code duy nhất (```text ... ```), không thêm lời giải thích.\n"
    "- Mỗi dòng đúng dạng \"[n] bản dịch\", giữ nguyên số n, đủ {count} dòng từ [{first}] đến [{last}].\n"
    "- Không gộp hai dòng, không tách một dòng thành hai, không bỏ dòng nào.\n"
    "- Dòng bắt đầu bằng \"<<<\" chỉ là mốc ngăn cách video, KHÔNG cần trả lại.\n"
    "- Thuật ngữ chuyên ngành giữ nhất quán giữa các đợt."
)


def build_chunks(
    export_lines: list[str],
    max_lines: int = DEFAULT_MAX_LINES,
    max_chars: int = DEFAULT_MAX_CHARS,
) -> list[dict]:
    """Cắt danh sách dòng xuất ("<<< mốc >>>" + "[n] câu") thành các đợt.

    Chỉ cắt GIỮA các dòng; dòng mốc đi cùng câu đầu tiên ngay sau nó (một đợt
    không bao giờ kết thúc bằng dòng mốc trơ trọi). Mỗi đợt:
    ``{index, first, last, count, numbers, source: {n: câu gốc}, prompt}``.
    """
    max_lines = max(1, int(max_lines))
    max_chars = max(200, int(max_chars))
    chunks: list[dict] = []
    body: list[str] = []
    source: dict[int, str] = {}
    pending_markers: list[str] = []
    chars = 0

    def flush() -> None:
        nonlocal body, source, chars
        if source:
            chunks.append(_make_chunk(len(chunks), body, source))
        body, source, chars = [], {}, 0

    for raw in export_lines:
        line = str(raw).strip()
        if not line:
            continue
        if line.startswith(_MARKER_PREFIX):
            pending_markers.append(line)
            continue
        match = _NUMBERED_RE.match(line)
        if not match:
            continue
        if source and (len(source) >= max_lines or chars + len(line) > max_chars):
            flush()
        body.extend(pending_markers)
        pending_markers = []
        body.append(line)
        source[int(match.group(1))] = match.group(2).strip()
        chars += len(line) + 1
    flush()
    return chunks


def _make_chunk(index: int, body: list[str], source: dict[int, str]) -> dict:
    numbers = sorted(source)
    first, last = numbers[0], numbers[-1]
    header = CHUNK_INSTRUCTIONS.format(count=len(numbers), first=first, last=last)
    return {
        "index": index,
        "first": first,
        "last": last,
        "count": len(numbers),
        "numbers": numbers,
        "source": {str(n): source[n] for n in numbers},
        "prompt": header + "\n\n" + "\n".join(body),
    }
