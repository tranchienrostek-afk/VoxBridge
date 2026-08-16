"""Lay danh tinh enterprise (header ``x-li-identity``) cho LinkedIn Learning.

Tai khoan LinkedIn Learning doanh nghiep: ngoai vai bai preview, API stream
chi tra ve format khi request mang header ``x-li-identity`` =
base64("urn:li:enterpriseProfile:(urn:li:enterpriseAccount:<acc>,<profile>)").
yt-dlp khong tu gui header nay nen bai gated fail voi
"No video formats found" du cookies hop le. Helper nay tai trang bai hoc
bang cookies cua job, nhat URN tu HTML va encode base64.

That bai o bat ky buoc nao -> tra None (graceful): bai preview van tai
duoc nhu cu, bai gated se loi ro rang tu yt-dlp.
"""
from __future__ import annotations

import base64
import os
import re
import urllib.request
from typing import Optional

_URN_RE = re.compile(r"urn:li:enterpriseProfile:\(urn:li:enterpriseAccount:\d+,\d+\)")

DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)

_HTML_READ_LIMIT_BYTES = 3_000_000
_HTTP_TIMEOUT_SECONDS = 20

# Cache theo (duong dan cookies, mtime): moi job goi 3 lan (video/audio/sub),
# khong can tai lai trang moi lan; doi cookies -> mtime doi -> fetch lai.
_identity_cache: dict[tuple[str, float], Optional[str]] = {}


def clear_identity_cache() -> None:
    _identity_cache.clear()


def extract_enterprise_urn(html: str) -> Optional[str]:
    match = _URN_RE.search(html or "")
    return match.group(0) if match else None


def _cookie_header_from_netscape(path: str) -> str:
    """Ghep header Cookie tu file Netscape, giu ca dong #HttpOnly_ (li_at la
    HttpOnly; MozillaCookieJar bo qua cac dong do nen khong dung duoc)."""
    pairs = []
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as handle:
            for line in handle:
                line = line.strip()
                if line.startswith("#HttpOnly_"):
                    line = line[len("#HttpOnly_"):]
                elif line.startswith("#") or not line:
                    continue
                parts = line.split("\t")
                if len(parts) >= 7 and "linkedin.com" in parts[0].lower():
                    pairs.append(f"{parts[5]}={parts[6]}")
    except OSError:
        return ""
    return "; ".join(pairs)


def _http_get(url: str, cookies_file: str, user_agent: Optional[str]) -> str:
    cookie_header = _cookie_header_from_netscape(cookies_file)
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": user_agent or DEFAULT_USER_AGENT,
            "Cookie": cookie_header,
        },
    )
    with urllib.request.urlopen(request, timeout=_HTTP_TIMEOUT_SECONDS) as response:
        return response.read(_HTML_READ_LIMIT_BYTES).decode("utf-8", errors="ignore")


def fetch_enterprise_identity(
    url: str,
    cookies_file: str,
    user_agent: Optional[str] = None,
) -> Optional[str]:
    """base64 cua enterpriseProfile URN, hoac None neu khong lay duoc."""
    if not cookies_file or not os.path.isfile(cookies_file):
        return None
    try:
        mtime = os.path.getmtime(cookies_file)
    except OSError:
        mtime = 0.0
    cache_key = (cookies_file, mtime)
    if cache_key in _identity_cache:
        return _identity_cache[cache_key]

    try:
        html = _http_get(url, cookies_file, user_agent)
        urn = extract_enterprise_urn(html)
        identity = base64.b64encode(urn.encode("utf-8")).decode("ascii") if urn else None
    except Exception:
        identity = None

    _identity_cache[cache_key] = identity
    return identity
