"""
Registry "cookies gan nhat theo platform" — ben vung tren dia.

Muc dich: sau khi user tao cookies.txt (Edge helper / extension sync / upload),
cac job sau tu tai su dung file do thay vi bat tao lai — ke ca sau khi reload
dashboard hay restart server. Chi kiem tra OFFLINE (ton tai file + co cookie
dang nhap + chua het han theo cot expires); cookie bi thu hoi phia server
(logout) van co the fail khi tai — khi do user tao lai nhu cu.

Chi luu METADATA (duong dan, user_agent, thoi diem tao) vao latest_cookies.json;
gia tri cookie chi nam trong file cookies_*.txt (quyen 0600).
"""
from __future__ import annotations

import json
import os
import time
from typing import Optional

REGISTRY_FILENAME = "latest_cookies.json"

# Cookie xac thuc cua tung platform — thieu no la chua dang nhap.
PLATFORM_AUTH_COOKIES = {
    "udemy": "access_token",
    "instagram": "sessionid",
    "linkedin": "li_at",
}

# Nguon (SourceProfile.name) -> platform cookies dung chung.
PLATFORM_FOR_SOURCE = {
    "udemy": "udemy",
    "instagram": "instagram",
    "linkedin_learning": "linkedin",
}

# Coi nhu het han neu cookie chi con song duoi nguong nay — tranh job vua
# bat dau da rot phien giua chung.
EXPIRY_MARGIN_SECONDS = 300


def _registry_path(cookies_dir: str) -> str:
    return os.path.join(cookies_dir, REGISTRY_FILENAME)


def _load_registry(cookies_dir: str) -> dict:
    try:
        with open(_registry_path(cookies_dir), "r", encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def record_latest(
    cookies_dir: str,
    platform: str,
    path: str,
    user_agent: Optional[str] = None,
) -> None:
    """Ghi nhan file cookies moi nhat cho platform. Loi IO khong duoc phep
    lam hong luong tao cookies chinh — nuot va bo qua."""
    registry = _load_registry(cookies_dir)
    updated = {
        **registry,
        platform: {
            "path": str(path),
            "user_agent": user_agent,
            "created_at": time.time(),
        },
    }
    try:
        os.makedirs(cookies_dir, exist_ok=True)
        with open(_registry_path(cookies_dir), "w", encoding="utf-8") as handle:
            json.dump(updated, handle, ensure_ascii=False, indent=2)
    except OSError:
        pass


def get_latest(cookies_dir: str, platform: str) -> Optional[dict]:
    entry = _load_registry(cookies_dir).get(platform)
    if isinstance(entry, dict) and entry.get("path"):
        return entry
    return None


def _auth_cookie_expiry(path: str, cookie_name: str) -> tuple[bool, Optional[int]]:
    """(co cookie xac thuc?, expires cua no — None neu session cookie/0)."""
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as handle:
            for line in handle:
                if line.startswith("#") or not line.strip():
                    continue
                parts = line.rstrip("\n").split("\t")
                if len(parts) >= 7 and parts[5] == cookie_name:
                    try:
                        expires = int(parts[4])
                    except ValueError:
                        expires = 0
                    return True, expires if expires > 0 else None
    except OSError:
        return False, None
    return False, None


def evaluate_cookie_file(platform: str, path: str) -> dict:
    """Tham dinh offline: file ton tai + co cookie dang nhap + chua het han.

    Tra ve {"usable": bool, "reason": str|None, "expires_at": int|None}.
    """
    auth_name = PLATFORM_AUTH_COOKIES.get(platform)
    if not auth_name:
        return {"usable": False, "reason": "unknown_platform", "expires_at": None}
    if not path or not os.path.isfile(path):
        return {"usable": False, "reason": "missing_file", "expires_at": None}

    present, expires_at = _auth_cookie_expiry(path, auth_name)
    if not present:
        return {"usable": False, "reason": "missing_auth_cookie", "expires_at": None}
    if expires_at is not None and expires_at <= time.time() + EXPIRY_MARGIN_SECONDS:
        return {"usable": False, "reason": "expired", "expires_at": expires_at}
    return {"usable": True, "reason": None, "expires_at": expires_at}


def find_usable_cookies(
    cookies_dir: str,
    platform: str,
    extra_candidates: Optional[list[dict]] = None,
) -> Optional[dict]:
    """Chon file cookies MOI NHAT con dung duoc cho platform.

    Ung vien: entry trong registry + file shared cua extension
    (cookies_{platform}_shared.txt) + extra_candidates tu caller
    (vi du cookie_refs trong RAM). Sap theo created_at giam dan,
    tra ve ung vien dau tien qua duoc evaluate_cookie_file.
    """
    candidates: list[dict] = list(extra_candidates or [])

    entry = get_latest(cookies_dir, platform)
    if entry:
        candidates.append(entry)

    shared_path = os.path.join(cookies_dir, f"cookies_{platform}_shared.txt")
    if os.path.isfile(shared_path):
        try:
            mtime = os.path.getmtime(shared_path)
        except OSError:
            mtime = 0
        candidates.append({"path": shared_path, "user_agent": None, "created_at": mtime})

    candidates.sort(key=lambda c: c.get("created_at") or 0, reverse=True)
    for candidate in candidates:
        verdict = evaluate_cookie_file(platform, candidate.get("path", ""))
        if verdict["usable"]:
            return {**candidate, "expires_at": verdict["expires_at"]}
    return None
