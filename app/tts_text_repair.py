"""Text normalization and LLM-based repair for Vietnamese TTS.

Two-stage approach for text that VieNeu fails to synthesize:
  1. normalize_for_tts() — rule-based, instant, no API needed.
  2. llm_repair_text()   — Claude Haiku rewrite, async, needs ANTHROPIC_API_KEY.
"""

import asyncio
import os
import re
import unicodedata
from typing import Optional

# ---------------------------------------------------------------------------
# Rule-based normalizer
# ---------------------------------------------------------------------------

_SPECIAL_CHARS = re.compile(r"[©®™→←↑↓★♪♫▶◀•·…°±×÷≤≥≠≈∞∑∏√∫∂<>]")
_MARKDOWN = re.compile(r"[*_`#~]")
_ACRONYM = re.compile(r"\b([A-Z]{2,8})\b")


def apply_acronym_glossary(text: str, glossary: dict) -> str:
    """Replace whole-word acronym matches (case-sensitive) with a
    user-customized Vietnamese phonetic reading, e.g. "AI" -> "êi ai".

    Must run BEFORE normalize_for_tts's _ACRONYM hyphenation step: once an
    acronym is replaced by its (lowercase, spaced) phonetic reading, it no
    longer matches `_ACRONYM`'s all-caps pattern, so anything NOT in
    *glossary* still falls through to the old letter-by-letter hyphenation
    unchanged.
    """
    if not glossary or not text:
        return text
    pattern = re.compile(r"\b(" + "|".join(re.escape(k) for k in glossary) + r")\b")
    return pattern.sub(lambda m: glossary[m.group(1)], text)
_EMOTION_TAG = re.compile(r"^\s*\[[a-zA-Z_]+\]\s*")
_WHITESPACE = re.compile(r"\s+")
_DIGITS = re.compile(r"\b\d+(?:[.,]\d+)*\b")

_VI_ONES = ["không", "một", "hai", "ba", "bốn", "năm", "sáu", "bảy", "tám", "chín"]
_VI_TENS = ["", "mười", "hai mươi", "ba mươi", "bốn mươi", "năm mươi",
            "sáu mươi", "bảy mươi", "tám mươi", "chín mươi"]


def _int_to_vi(n: int) -> str:
    """Convert a non-negative integer to Vietnamese words (supports up to 999999)."""
    if n < 10:
        return _VI_ONES[n]
    if n < 100:
        tens, ones = divmod(n, 10)
        if ones == 0:
            return _VI_TENS[tens]
        if ones == 1 and tens > 1:
            return f"{_VI_TENS[tens]} mốt"
        if ones == 5 and tens > 1:
            return f"{_VI_TENS[tens]} lăm"
        return f"{_VI_TENS[tens]} {_VI_ONES[ones]}"
    if n < 1000:
        hundreds, rest = divmod(n, 100)
        if rest == 0:
            return f"{_VI_ONES[hundreds]} trăm"
        rest_str = _int_to_vi(rest)
        if rest < 10:
            return f"{_VI_ONES[hundreds]} trăm lẻ {_VI_ONES[rest]}"
        return f"{_VI_ONES[hundreds]} trăm {rest_str}"
    if n < 1_000_000:
        thousands, rest = divmod(n, 1000)
        if rest == 0:
            return f"{_int_to_vi(thousands)} nghìn"
        return f"{_int_to_vi(thousands)} nghìn {_int_to_vi(rest)}"
    # Beyond 999999 — just spell out digits
    return " ".join(_VI_ONES[int(d)] for d in str(n) if d.isdigit())


def _replace_number(m: re.Match) -> str:
    raw = m.group(0).replace(",", "").replace(".", "")
    try:
        return _int_to_vi(int(raw))
    except (ValueError, OverflowError):
        return raw


def normalize_for_tts(text: str) -> str:
    """Rule-based normalization for Vietnamese TTS compatibility.

    Handles: emotion tags, Unicode, special symbols, markdown, English
    acronyms, digits. No external deps; runs in < 1 ms.
    """
    # 1. Unicode NFC
    text = unicodedata.normalize("NFC", text)
    # 2. Remove emotion tag prefix injected upstream (e.g. "[anger] ")
    text = _EMOTION_TAG.sub("", text)
    # 3. Special symbols → space
    text = _SPECIAL_CHARS.sub(" ", text)
    # 4. Markdown formatting chars
    text = _MARKDOWN.sub("", text)
    # 5. English ALL-CAPS acronyms → spelt out with hyphens (A-P-I)
    text = _ACRONYM.sub(lambda m: "-".join(m.group(1)), text)
    # 6. Digits → Vietnamese words
    text = _DIGITS.sub(_replace_number, text)
    # 7. Normalize whitespace
    text = _WHITESPACE.sub(" ", text).strip()
    return text


# ---------------------------------------------------------------------------
# LLM-based repair (Claude Haiku, async)
# ---------------------------------------------------------------------------

_SYSTEM_PROMPT = (
    "Bạn là chuyên gia ngôn ngữ tiếng Việt. Nhiệm vụ: viết lại câu cho phù hợp với "
    "phần mềm chuyển văn bản thành giọng nói (TTS). Chỉ trả về câu đã viết lại, "
    "không giải thích, không thêm dấu nháy."
)

_STYLE_PROMPTS = {
    "simplify": (
        "Viết lại câu sau bằng tiếng Việt tự nhiên, nói được, không có số kiểu chữ, "
        "không có ký hiệu đặc biệt, không có từ tiếng Anh (thay bằng tiếng Việt tương đương). "
        "Giữ nguyên ý nghĩa.\n\nCâu gốc: {text}"
    ),
    "shorten": (
        "Rút ngắn câu sau còn tối đa 10 từ tiếng Việt đơn giản, giữ ý chính, "
        "không có số hay ký hiệu đặc biệt.\n\nCâu gốc: {text}"
    ),
}


def _get_azure_client():
    """Build an AsyncAzureOpenAI client from environment variables.

    Required env vars:
      AZURE_OPENAI_API_KEY   — Azure API key
      AZURE_OPENAI_ENDPOINT  — e.g. https://<resource>.openai.azure.com/
      AZURE_OPENAI_DEPLOYMENT — deployment name, e.g. gpt-4o-mini
    Optional:
      AZURE_OPENAI_API_VERSION — defaults to 2024-02-01
    """
    from openai import AsyncAzureOpenAI  # already in requirements.txt

    api_key = os.environ.get("AZURE_OPENAI_API_KEY", "")
    endpoint = os.environ.get("AZURE_OPENAI_ENDPOINT", "")
    if not api_key or not endpoint:
        return None, None

    api_version = os.environ.get("AZURE_OPENAI_API_VERSION", "2024-02-01")
    deployment = os.environ.get("AZURE_OPENAI_DEPLOYMENT", "gpt-4o-mini")
    client = AsyncAzureOpenAI(
        api_key=api_key,
        azure_endpoint=endpoint,
        api_version=api_version,
    )
    return client, deployment


async def llm_repair_text(
    text: str,
    style: str = "simplify",
) -> str:
    """Rewrite *text* via Azure OpenAI so VieNeu can synthesize it.

    Uses AsyncAzureOpenAI (openai package, already a dependency).
    Returns *text* unchanged if Azure env vars are not set, the call times
    out, or any error occurs.  Never raises.
    """
    client, deployment = _get_azure_client()
    if client is None:
        return text  # Azure not configured — skip gracefully

    user_prompt = _STYLE_PROMPTS.get(style, _STYLE_PROMPTS["simplify"]).format(text=text)

    try:
        response = await asyncio.wait_for(
            client.chat.completions.create(
                model=deployment,
                max_tokens=150,
                temperature=0.3,
                messages=[
                    {"role": "system", "content": _SYSTEM_PROMPT},
                    {"role": "user", "content": user_prompt},
                ],
            ),
            timeout=12.0,
        )
        repaired = (response.choices[0].message.content or "").strip()
        return repaired if repaired else text
    except Exception as e:
        print(f"[WARN] llm_repair_text ({style}): {e}", flush=True)
        return text
