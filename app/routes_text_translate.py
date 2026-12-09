"""Dịch nhanh các đoạn chữ ngắn Anh -> Việt cho extension (vd. Coursera Coach).

Mỗi đoạn là một lần gọi AI riêng, chạy song song, để đoạn đầu về trước khi
đoạn cuối dịch xong. Google Translate chỉ là đường dự phòng vì hay bị
giới hạn tốc độ (TooManyRequests).
"""
from __future__ import annotations

import asyncio
import os
from collections import OrderedDict
from typing import Optional

from fastapi import APIRouter
from pydantic import BaseModel, Field, field_validator

from app import ai_client

router = APIRouter()

MAX_TEXTS = 20
MAX_CHARS = 4000
CONCURRENCY = 8
CACHE_MAX = 500
# Deployment riêng cho dịch nhanh; đổi bằng biến môi trường TEXT_TRANSLATE_DEPLOYMENT.
TRANSLATE_MODEL = os.environ.get("TEXT_TRANSLATE_DEPLOYMENT", "gpt-5.4-mini").strip() or None

SYSTEM_PROMPT = (
    "Bạn dịch văn bản học tập (lời trợ lý, câu hỏi hoặc đáp án trắc nghiệm) từ tiếng Anh "
    "sang tiếng Việt tự nhiên, dễ đọc. Chỉ DỊCH, không trả lời câu hỏi, không thêm ý. "
    "Giữ nguyên thuật ngữ kỹ thuật và viết tắt (DFD, ERD, API...), tên riêng, mã code "
    "và xuống dòng. Chỉ giữ định dạng markdown nếu bản gốc đã có; tuyệt đối không tự "
    "thêm **, # hay ký hiệu định dạng nào khác. Chỉ trả bản dịch, không giải thích."
)

_ADDED_MARKUP = ("**", "##", "#")


def strip_added_markup(source: str, translation: str) -> str:
    """Bỏ ký hiệu markdown mà AI tự thêm vào (bản gốc không có)."""
    for mark in _ADDED_MARKUP:
        if mark not in source:
            translation = translation.replace(mark, "")
    return translation.strip()

_cache: "OrderedDict[str, str]" = OrderedDict()
_semaphore: Optional[asyncio.Semaphore] = None


class TranslateTextRequest(BaseModel):
    texts: list[str] = Field(max_length=MAX_TEXTS)

    @field_validator("texts")
    @classmethod
    def _check_lengths(cls, texts: list[str]) -> list[str]:
        if any(len(t) > MAX_CHARS for t in texts):
            raise ValueError(f"mỗi đoạn tối đa {MAX_CHARS} ký tự")
        return texts


def _remember(text: str, translation: str) -> None:
    _cache[text] = translation
    _cache.move_to_end(text)
    while len(_cache) > CACHE_MAX:
        _cache.popitem(last=False)


def _google_translate(text: str) -> Optional[str]:
    try:
        from deep_translator import GoogleTranslator

        return GoogleTranslator(source="auto", target="vi").translate(text) or None
    except Exception:
        return None


async def translate_one(text: str) -> Optional[str]:
    """Dịch một đoạn: cache -> AI -> Google. Trả None nếu cả hai đều lỗi."""
    global _semaphore
    stripped = text.strip()
    if not stripped:
        return ""
    cached = _cache.get(stripped)
    if cached is not None:
        _cache.move_to_end(stripped)
        return cached
    if _semaphore is None:
        _semaphore = asyncio.Semaphore(CONCURRENCY)
    async with _semaphore:
        result = None
        if ai_client.is_available():
            result = await ai_client.chat_text(SYSTEM_PROMPT, stripped, model=TRANSLATE_MODEL)
            if result:
                result = strip_added_markup(stripped, result)
        if not result:
            result = await asyncio.to_thread(_google_translate, stripped)
    if result:
        result = result.strip()
        _remember(stripped, result)
    return result or None


@router.on_event("startup")
async def _warm_up_translator() -> None:
    """Lần gọi AI đầu tiên sau khi khởi động rất chậm (đo được 9-63s khi VieNeu
    đang nạp). Dịch thử một câu ở nền để lần đầu của người dùng không gánh phần đó."""
    if "PYTEST_CURRENT_TEST" in os.environ:
        return
    asyncio.create_task(translate_one("Hello"))


@router.post("/api/translate-text")
async def translate_text(req: TranslateTextRequest) -> dict:
    results = await asyncio.gather(*(translate_one(t) for t in req.texts))
    return {"translations": list(results)}
