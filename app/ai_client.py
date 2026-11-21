"""
Wrapper Azure OpenAI cho chế độ "AI tự động" (AI Director + AI Translate).

Triết lý: **fail-open tuyệt đối**. Thiếu credential, lỗi mạng, JSON hỏng,
deployment không tồn tại → trả ``None``; caller tự lùi về Google Translate +
cấu hình mặc định. Không bao giờ raise ra ngoài, không bao giờ log API key.

Đọc credential từ ``<root>/.env`` bằng ``dotenv_values`` (KHÔNG dùng
``load_dotenv`` để tránh bơm toàn bộ secret DB/SSH/GitHub vào ``os.environ``).
Biến môi trường thật (vd khi chạy Docker) được ưu tiên hơn giá trị trong .env.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import threading
from typing import Optional

try:
    from dotenv import dotenv_values
except Exception:  # python-dotenv chưa cài → vẫn fail-open
    dotenv_values = None  # type: ignore

_APP_DIR = os.path.dirname(os.path.abspath(__file__))
_ROOT_DIR = os.path.dirname(_APP_DIR)
_ENV_PATH = os.path.join(_ROOT_DIR, ".env")

_DEFAULT_API_VERSION = "2024-06-01"
_DEFAULT_DEPLOYMENT = "gpt-4o-mini"
_FALLBACK_DEPLOYMENT = "gpt-4o-mini"

_MAX_RETRIES = 3
_RETRY_DELAYS = [1.0, 2.0, 4.0]  # seconds, exponential backoff

_lock = threading.Lock()
_state: dict = {
    "loaded": False,
    "env": {},          # credential đã merge (.env + os.environ)
    "client": None,     # AsyncAzureOpenAI hoặc None
    "deployment": None,  # deployment đang dùng (đã resolve fallback nếu cần)
    "disabled": False,   # True khi đã xác định không thể dùng AI
}


def _load_env() -> dict:
    """Merge .env (qua dotenv_values) với os.environ; os.environ thắng."""
    merged: dict = {}
    if dotenv_values is not None and os.path.exists(_ENV_PATH):
        try:
            merged.update({k: v for k, v in dotenv_values(_ENV_PATH).items() if v is not None})
        except Exception:
            pass
    # Cho phép Docker/biến môi trường ghi đè các key cần thiết.
    for key in (
        "AZURE_OPENAI_ENDPOINT",
        "AZURE_OPENAI_API_KEY",
        "AZURE_OPENAI_API_VERSION",
        "AI_DEPLOYMENT",
        "AZURE_DEPLOYMENT_NAME",
        "AZURE_OPENAI_DEPLOYMENT_NAME",
    ):
        if os.environ.get(key):
            merged[key] = os.environ[key]
    return merged


def _ensure_loaded() -> None:
    if _state["loaded"]:
        return
    with _lock:
        if _state["loaded"]:
            return
        env = _load_env()
        _state["env"] = env
        endpoint = (env.get("AZURE_OPENAI_ENDPOINT") or "").strip()
        api_key = (env.get("AZURE_OPENAI_API_KEY") or "").strip()
        if not endpoint or not api_key:
            print("[AI] Thiếu AZURE_OPENAI_ENDPOINT/API_KEY trong .env — tắt chế độ AI.", flush=True)
            _state["disabled"] = True
            _state["loaded"] = True
            return
        try:
            from openai import AsyncAzureOpenAI

            _state["client"] = AsyncAzureOpenAI(
                azure_endpoint=endpoint,
                api_key=api_key,
                api_version=(env.get("AZURE_OPENAI_API_VERSION") or _DEFAULT_API_VERSION).strip(),
            )
            _state["deployment"] = (
                env.get("AI_DEPLOYMENT")
                or env.get("AZURE_DEPLOYMENT_NAME")
                or env.get("AZURE_OPENAI_DEPLOYMENT_NAME")
                or _DEFAULT_DEPLOYMENT
            ).strip()
            print(f"[AI] Sẵn sàng. Deployment chính: {_state['deployment']}", flush=True)
        except Exception as e:
            print(f"[AI] Không khởi tạo được client ({type(e).__name__}) — tắt chế độ AI.", flush=True)
            _state["disabled"] = True
        _state["loaded"] = True


def is_available() -> bool:
    """True khi có đủ endpoint + key + client khởi tạo thành công."""
    _ensure_loaded()
    return not _state["disabled"] and _state["client"] is not None


def _is_deployment_missing(err: Exception) -> bool:
    msg = f"{type(err).__name__} {err}".lower()
    return (
        "deploymentnotfound" in msg
        or "does not exist" in msg
        or ("404" in msg and "deployment" in msg)
        or "the api deployment for this resource does not exist" in msg
    )


def _is_transient(err: Exception) -> bool:
    """True nếu lỗi có thể tự khỏi sau một lúc (rate limit, timeout, kết nối)."""
    msg = f"{type(err).__name__} {err}".lower()
    return (
        "ratelimit" in msg
        or "rate_limit" in msg
        or "429" in msg
        or "connection" in msg
        or "timeout" in msg
        or "serviceunavailable" in msg
        or "overloaded" in msg
        or "503" in msg
        or "502" in msg
        or "500" in msg
    )


async def _complete(
    system: str, user: str, *, json_mode: bool, model: Optional[str] = None
) -> Optional[str]:
    """Gọi chat completion, tự fallback deployment + bỏ param không hỗ trợ.

    Trả về nội dung text của message, hoặc None nếu mọi nỗ lực thất bại.
    `model` ép dùng đúng một deployment cho riêng lần gọi này: không fallback
    ngầm sang gpt-4o-mini và không đổi deployment chính của cả server.
    """
    if not is_available():
        return None
    client = _state["client"]
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]

    # Thử lần lượt: deployment hiện tại, rồi fallback nếu thiếu deployment.
    if model:
        deployments = [model]
    else:
        deployments = [_state["deployment"]]
        if _FALLBACK_DEPLOYMENT not in deployments:
            deployments.append(_FALLBACK_DEPLOYMENT)

    for dep in deployments:
        # Lần 1 có response_format (json) nếu json_mode; lần 2 bỏ đi nếu bị từ chối.
        for strip_json in (False, True):
            kwargs: dict = {"model": dep, "messages": messages}
            if json_mode and not strip_json:
                kwargs["response_format"] = {"type": "json_object"}

            # Retry loop cho lỗi tạm thời (rate limit, timeout, kết nối).
            for attempt in range(_MAX_RETRIES + 1):
                try:
                    resp = await client.chat.completions.create(**kwargs)
                    content = resp.choices[0].message.content if resp.choices else None
                    if content:
                        if not model and _state["deployment"] != dep:
                            print(f"[AI] Chuyển sang deployment: {dep}", flush=True)
                            _state["deployment"] = dep
                        return content
                    # Trả về rỗng — không có gì để retry, thử deployment kế.
                    break
                except Exception as e:
                    if _is_deployment_missing(e):
                        print(f"[AI] Deployment '{dep}' không tồn tại; thử fallback.", flush=True)
                        break  # sang deployment kế, không retry

                    if json_mode and not strip_json:
                        # response_format bị từ chối → thử lại không có nó (không retry).
                        break

                    if _is_transient(e) and attempt < _MAX_RETRIES:
                        delay = _RETRY_DELAYS[attempt]
                        print(
                            f"[AI] Lỗi tạm thời ({type(e).__name__}), thử lại sau {delay:.0f}s "
                            f"(lần {attempt + 1}/{_MAX_RETRIES})...",
                            flush=True,
                        )
                        await asyncio.sleep(delay)
                        continue  # retry

                    # Lỗi không tạm thời hoặc hết retry → bỏ cuộc.
                    print(
                        f"[AI] Lỗi không thể khắc phục ({type(e).__name__}) sau {attempt + 1} lần.",
                        flush=True,
                    )
                    return None
            else:
                # Vòng for kết thúc không break (không xảy ra trong logic trên, nhưng an toàn).
                return None

    return None


def _extract_json(text: str) -> Optional[dict]:
    """Parse JSON; nếu lẫn văn bản thì bốc khối {...} đầu tiên."""
    try:
        return json.loads(text)
    except Exception:
        pass
    m = re.search(r"\{.*\}", text, re.DOTALL)
    if m:
        try:
            return json.loads(m.group(0))
        except Exception:
            return None
    return None


async def chat_json(system: str, user: str) -> Optional[dict]:
    """Hỏi model và trả dict JSON (hoặc None nếu lỗi/không parse được)."""
    text = await _complete(system, user, json_mode=True)
    if not text:
        return None
    return _extract_json(text)


async def chat_text(system: str, user: str, *, model: Optional[str] = None) -> Optional[str]:
    """Hỏi model và trả text thô (hoặc None nếu lỗi)."""
    return await _complete(system, user, json_mode=False, model=model)
