"""
Local browser cookie export helpers for FPT Udemy.

Raw cookie values are written only to the server-side cookies.txt file. Public
return values intentionally contain metadata only.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
import urllib.request
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable, Optional
from urllib.parse import urlparse

import websocket

from app.progress import sanitize_url_for_display


CDP_URL = "http://127.0.0.1:9222/json"
UDEMY_COOKIE_URLS = ["https://fpt.udemy.com", "https://udemy.com"]
BROWSER_PROFILE_CANDIDATES = ("edge", "chrome", "brave", "firefox")
DEBUG_PORT = 9222
UDEMY_HELPER_URL = "https://fpt.udemy.com/"

# The cookie that actually authenticates Udemy requests. If a captured session
# lacks it, yt-dlp will get HTTP 403 — so we surface that to the user instead of
# silently writing an unusable cookies.txt.
AUTH_COOKIE_NAME = "access_token"

# Anchor the dedicated helper profile to the project dir (not the cwd) so the
# one-time Udemy login in the helper window persists across runs.
BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_HELPER_PROFILE = BASE_DIR / ".udemy-browser-profile"


def cookies_have_access_token(cookies: Iterable[dict]) -> bool:
    """True if the cookie list contains Udemy's ``access_token`` (i.e. logged in)."""
    return any(str(cookie.get("name", "")) == AUTH_COOKIE_NAME for cookie in cookies)


def netscape_file_has_access_token(path: str | os.PathLike) -> bool:
    """True if a Netscape cookies.txt file contains an ``access_token`` entry.

    Used as a cheap pre-flight so a logged-out session fails with a clear message
    instead of a confusing HTTP 403 after a long download attempt.
    """
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as handle:
            for line in handle:
                if line.startswith("#") or not line.strip():
                    continue
                # Netscape columns: domain flag path secure expires name value
                parts = line.rstrip("\n").split("\t")
                if len(parts) >= 6 and parts[5] == AUTH_COOKIE_NAME:
                    return True
    except OSError:
        return False
    return False


def netscape_file_has_instagram_session(path: str | os.PathLike) -> bool:
    """True if a Netscape cookies.txt file contains an Instagram ``sessionid`` entry."""
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as handle:
            for line in handle:
                if line.startswith("#") or not line.strip():
                    continue
                parts = line.rstrip("\n").split("\t")
                if len(parts) >= 6 and parts[5] == "sessionid":
                    return True
    except OSError:
        return False
    return False


# Domain cookie bat buoc cho tung nguon. Nguon khong co trong bang nay
# (youtube, generic, local) khong rang buoc domain.
COOKIE_DOMAIN_FOR_SOURCE = {
    "udemy": "udemy.com",
    "instagram": "instagram.com",
    "linkedin_learning": "linkedin.com",
    "facebook": "facebook.com",
    # Coursera khong bat buoc cookies (cookies_required=False), nhung NEU
    # co cookie_ref kem theo thi phai la cookie coursera.org — neu khong
    # se return True cho moi domain (nhanh `if not required`) va mot
    # cookie_ref Udemy cu con sot lai tren dashboard se bi dinh nham vao
    # job Coursera.
    "coursera": "coursera.org",
    "deeplearning_ai": "deeplearning.ai",
}


def netscape_file_domains(path: str | os.PathLike) -> set[str]:
    """Tap domain xuat hien trong mot file cookies.txt Netscape.

    Dong `#HttpOnly_<domain>` van la cookie that (chi la co tien to), nen phai
    boc tien to truoc khi bo qua dong comment — neu khong se doc sot dung
    nhung cookie phien quan trong nhat.
    """
    domains: set[str] = set()
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as handle:
            for raw in handle:
                line = raw.rstrip("\n")
                if line.startswith("#HttpOnly_"):
                    line = line[len("#HttpOnly_"):]
                elif line.startswith("#") or not line.strip():
                    continue
                parts = line.split("\t")
                if parts and parts[0].strip():
                    domains.add(parts[0].strip().lstrip(".").lower())
    except OSError:
        return set()
    return domains


def cookie_file_matches_source(path: str | os.PathLike, source: str) -> bool:
    """True neu file cookies chua it nhat mot cookie thuoc domain cua nguon.

    Chan tinh huong cookies cua nen tang nay bi dung nham cho nen tang khac:
    dashboard chi giu MOT `cookie_ref` dung chung, nen ref cu (vi du Udemy)
    van duoc gui kem khi nguoi dung doi sang link Facebook — job chay voi
    cookies vo dung va that bai bang mot loi khong lien quan.
    """
    required = COOKIE_DOMAIN_FOR_SOURCE.get(source)
    if not required:
        return True
    return any(
        domain == required or domain.endswith(f".{required}")
        for domain in netscape_file_domains(path)
    )


class CookieExportError(RuntimeError):
    """Raised when a local browser session cannot provide Udemy cookies."""


@dataclass
class CookieStatus:
    cdp_available: bool
    udemy_tab_found: bool
    message: str
    target_title: Optional[str] = None
    target_url: Optional[str] = None

    def to_public_dict(self) -> dict:
        return {
            "cdp_available": self.cdp_available,
            "udemy_tab_found": self.udemy_tab_found,
            "message": self.message,
            "target_title": self.target_title,
            "target_url": sanitize_url_for_display(self.target_url) if self.target_url else None,
        }


@dataclass
class BrowserLaunchResult:
    cdp_available: bool
    udemy_tab_found: bool
    message: str
    target_url: Optional[str] = None

    def to_public_dict(self) -> dict:
        return {
            "cdp_available": self.cdp_available,
            "udemy_tab_found": self.udemy_tab_found,
            "message": self.message,
            "target_url": sanitize_url_for_display(self.target_url) if self.target_url else None,
        }


@dataclass
class CookieExportResult:
    cookie_ref: str
    filepath: str
    cookie_count: int
    domains: list[str]
    user_agent: Optional[str]
    expires_at: Optional[int]
    session_cookie_count: int
    has_access_token: bool = False

    def to_public_dict(self) -> dict:
        is_ig = any("instagram.com" in d for d in self.domains)
        is_li = any("linkedin.com" in d for d in self.domains)
        if is_ig:
            platform_name, token_name = "Instagram", "sessionid"
        elif is_li:
            platform_name, token_name = "LinkedIn", "li_at"
        else:
            platform_name, token_name = "fpt.udemy.com", "access_token"
        if self.has_access_token:
            message = (
                f"Da tao cookies.txt cho phien nay (co {token_name} - da dang nhap). "
                "Noi dung cookie khong hien thi tren dashboard."
            )
        else:
            message = (
                f"Da tao cookies.txt nhung THIEU {token_name} - co ve cua so Edge helper chua dang nhap "
                f"{platform_name}. Hay dang nhap trong CHINH cua so helper do roi bam Tao cookies.txt lai."
            )
        return {
            "cookie_ref": self.cookie_ref,
            "cookie_count": self.cookie_count,
            "domains": self.domains,
            "expires_at": self.expires_at,
            "session_cookie_count": self.session_cookie_count,
            "user_agent_present": bool(self.user_agent),
            "has_access_token": self.has_access_token,
            "message": message,
        }


def is_udemy_url(url: str) -> bool:
    try:
        host = urlparse(url).hostname or ""
    except ValueError:
        return False
    return host == "udemy.com" or host.endswith(".udemy.com")


def is_udemy_cookie_domain(domain: str) -> bool:
    clean = (domain or "").lstrip(".").lower()
    return clean == "udemy.com" or clean.endswith(".udemy.com")


def browser_executable_candidates() -> list[str]:
    program_files = [os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles")]
    local_app_data = os.environ.get("LOCALAPPDATA")
    paths = [
        shutil.which("msedge"),
        *(
            str(Path(root) / "Microsoft" / "Edge" / "Application" / "msedge.exe")
            for root in program_files
            if root
        ),
        str(Path(local_app_data) / "Microsoft" / "Edge" / "Application" / "msedge.exe")
        if local_app_data
        else None,
        shutil.which("chrome"),
        *(
            str(Path(root) / "Google" / "Chrome" / "Application" / "chrome.exe")
            for root in program_files
            if root
        ),
        str(Path(local_app_data) / "Google" / "Chrome" / "Application" / "chrome.exe")
        if local_app_data
        else None,
    ]
    return [path for path in paths if path and Path(path).exists()]


def _status_from_targets(targets: Iterable[dict]) -> BrowserLaunchResult:
    target = find_udemy_target(targets)
    if target:
        return BrowserLaunchResult(
            cdp_available=True,
            udemy_tab_found=True,
            message="Da thay tab FPT Udemy trong browser helper.",
            target_url=target.get("url"),
        )
    return BrowserLaunchResult(
        cdp_available=True,
        udemy_tab_found=False,
        message="Browser helper da mo. Hay mo hoac dang nhap https://fpt.udemy.com/ trong cua so do.",
    )


def _wait_for_debug_browser(
    opener: Callable = urllib.request.urlopen,
    wait_seconds: float = 5.0,
) -> Optional[BrowserLaunchResult]:
    deadline = time.monotonic() + wait_seconds
    while time.monotonic() < deadline:
        try:
            return _status_from_targets(fetch_cdp_targets(opener=opener, timeout=1.0))
        except Exception:
            time.sleep(0.4)
    return None


def launch_udemy_debug_browser(
    opener: Callable = urllib.request.urlopen,
    popen: Callable = subprocess.Popen,
    profile_dir: Optional[str | os.PathLike] = None,
) -> BrowserLaunchResult:
    existing = _wait_for_debug_browser(opener=opener, wait_seconds=0.5)
    if existing:
        return existing

    candidates = browser_executable_candidates()
    if not candidates:
        raise CookieExportError("Khong tim thay Edge hoac Chrome tren may nay.")

    browser_path = candidates[0]
    common_args = [
        browser_path,
        f"--remote-debugging-port={DEBUG_PORT}",
        "--remote-allow-origins=*",
        "--no-first-run",
        "--new-window",
    ]

    launch_kwargs = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": True,
    }
    if os.name == "nt":
        launch_kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP

    # First try the user's normal browser profile so an existing FPT Udemy login can be reused.
    popen([*common_args, UDEMY_HELPER_URL], **launch_kwargs)
    status = _wait_for_debug_browser(opener=opener, wait_seconds=4.0)
    if status:
        return status

    # If Edge/Chrome was already running, the debug flag can be ignored. A dedicated helper
    # profile guarantees a debuggable window; the user may need to log in once there.
    helper_profile = Path(profile_dir) if profile_dir else DEFAULT_HELPER_PROFILE
    helper_profile.mkdir(parents=True, exist_ok=True)
    popen([*common_args, f"--user-data-dir={helper_profile}", UDEMY_HELPER_URL], **launch_kwargs)
    status = _wait_for_debug_browser(opener=opener, wait_seconds=7.0)
    if status:
        status.message = (
            "Da mo Edge helper cho FPT Udemy. Neu cua so nay chua dang nhap, hay dang nhap tai do "
            "roi bam Tao cookies.txt lai."
        )
        return status

    raise CookieExportError(
        "Da thu mo Edge/Chrome helper nhung 127.0.0.1:9222 van chua san sang. "
        "Hay dong het Edge/Chrome roi bam Mo Edge helper lai."
    )


def fetch_cdp_targets(
    opener: Callable = urllib.request.urlopen,
    timeout: float = 2.0,
) -> list[dict]:
    with opener(CDP_URL, timeout=timeout) as response:
        data = response.read().decode("utf-8")
    targets = json.loads(data)
    return targets if isinstance(targets, list) else []


def find_udemy_target(targets: Iterable[dict]) -> Optional[dict]:
    for target in targets:
        if target.get("type") != "page":
            continue
        if not target.get("webSocketDebuggerUrl"):
            continue
        if is_udemy_url(target.get("url", "")):
            return target
    return None


def check_cdp_status(
    opener: Callable = urllib.request.urlopen,
    timeout: float = 2.0,
) -> CookieStatus:
    try:
        targets = fetch_cdp_targets(opener=opener, timeout=timeout)
    except Exception:
        return CookieStatus(
            cdp_available=False,
            udemy_tab_found=False,
            message=(
                "Khong thay trinh duyet debug local tai 127.0.0.1:9222. "
                "Bam Mo Edge helper tren dashboard de mo fpt.udemy.com voi che do tao cookies.txt."
            ),
        )

    target = find_udemy_target(targets)
    if not target:
        return CookieStatus(
            cdp_available=True,
            udemy_tab_found=False,
            message="Da ket noi browser debug, nhung chua thay tab fpt.udemy.com hoac udemy.com.",
        )

    return CookieStatus(
        cdp_available=True,
        udemy_tab_found=True,
        message="Da thay tab Udemy dang dang nhap tren trinh duyet local.",
        target_title=target.get("title"),
        target_url=target.get("url"),
    )


def build_cookie_metadata(cookies: Iterable[dict]) -> dict:
    cookie_list = list(cookies)
    positive_expiries = [
        int(cookie.get("expires", 0))
        for cookie in cookie_list
        if cookie.get("expires") and int(cookie.get("expires", 0)) > 0
    ]
    return {
        "cookie_count": len(cookie_list),
        "domains": sorted({str(cookie.get("domain", "")) for cookie in cookie_list if cookie.get("domain")}),
        "expires_at": min(positive_expiries) if positive_expiries else None,
        "session_cookie_count": sum(1 for cookie in cookie_list if not cookie.get("expires")),
        "has_access_token": cookies_have_access_token(cookie_list),
    }


def cookiejar_to_udemy_cookie_dicts(cookie_jar: Iterable) -> list[dict]:
    cookies = []
    for cookie in cookie_jar:
        domain = str(getattr(cookie, "domain", ""))
        if not is_udemy_cookie_domain(domain):
            continue
        cookies.append(
            {
                "domain": domain,
                "path": getattr(cookie, "path", "/") or "/",
                "secure": bool(getattr(cookie, "secure", False)),
                "expires": getattr(cookie, "expires", 0) or 0,
                "name": getattr(cookie, "name", ""),
                "value": getattr(cookie, "value", ""),
            }
        )
    return cookies


def write_netscape_cookies(cookies: Iterable[dict], filepath: str | os.PathLike) -> int:
    path = Path(filepath)
    path.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write("# Netscape HTTP Cookie File\n")
        handle.write("# Generated by Udemy Video Dubber local dashboard\n\n")
        for cookie in cookies:
            domain = str(cookie.get("domain", ""))
            name = str(cookie.get("name", ""))
            if not domain or not name:
                continue
            include_subdomains = "TRUE" if domain.startswith(".") else "FALSE"
            path_value = str(cookie.get("path") or "/")
            secure = "TRUE" if cookie.get("secure", False) else "FALSE"
            expires = cookie.get("expires", 0)
            try:
                expires_int = int(expires) if expires and int(expires) > 0 else 0
            except (TypeError, ValueError):
                expires_int = 0
            value = str(cookie.get("value", ""))
            handle.write(
                f"{domain}\t{include_subdomains}\t{path_value}\t{secure}\t"
                f"{expires_int}\t{name}\t{value}\n"
            )
            count += 1
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return count


def _recv_json(ws, expected_id: Optional[int] = None) -> dict:
    while True:
        payload = json.loads(ws.recv())
        if expected_id is None or payload.get("id") == expected_id:
            return payload


def export_browser_profile_cookies(
    output_dir: str | os.PathLike,
    extractor: Optional[Callable] = None,
    browser_names: Iterable[str] = BROWSER_PROFILE_CANDIDATES,
    ref_factory: Callable[[], str] = lambda: uuid.uuid4().hex[:12],
) -> CookieExportResult:
    if extractor is None:
        from yt_dlp.cookies import extract_cookies_from_browser

        extractor = extract_cookies_from_browser

    errors = []
    for browser_name in browser_names:
        try:
            cookie_jar = extractor(browser_name)
            cookies = cookiejar_to_udemy_cookie_dicts(cookie_jar)
        except Exception as e:
            errors.append(f"{browser_name}: {e}")
            continue

        if not cookies:
            errors.append(f"{browser_name}: khong co cookie Udemy")
            continue

        cookie_ref = ref_factory()
        filepath = Path(output_dir) / f"cookies_{cookie_ref}.txt"
        cookie_count = write_netscape_cookies(cookies, filepath)
        metadata = build_cookie_metadata(cookies)
        return CookieExportResult(
            cookie_ref=cookie_ref,
            filepath=str(filepath),
            cookie_count=cookie_count,
            domains=metadata["domains"],
            user_agent=None,
            expires_at=metadata["expires_at"],
            session_cookie_count=metadata["session_cookie_count"],
            has_access_token=metadata["has_access_token"],
        )

    detail = "; ".join(errors[-4:]) if errors else "khong tim thay browser profile"
    raise CookieExportError(
        "Khong lay duoc cookie Udemy tu profile Edge/Chrome/Brave/Firefox. "
        f"Chi tiet: {detail}"
    )


def export_udemy_cookies(
    output_dir: str | os.PathLike,
    opener: Callable = urllib.request.urlopen,
    ws_factory: Callable = websocket.create_connection,
    browser_extractor: Optional[Callable] = None,
    browser_names: Iterable[str] = BROWSER_PROFILE_CANDIDATES,
    ref_factory: Callable[[], str] = lambda: uuid.uuid4().hex[:12],
    timeout: float = 5.0,
) -> CookieExportResult:
    try:
        targets = fetch_cdp_targets(opener=opener, timeout=timeout)
    except Exception:
        return export_browser_profile_cookies(
            output_dir,
            extractor=browser_extractor,
            browser_names=browser_names,
            ref_factory=ref_factory,
        )

    target = find_udemy_target(targets)
    if not target:
        return export_browser_profile_cookies(
            output_dir,
            extractor=browser_extractor,
            browser_names=browser_names,
            ref_factory=ref_factory,
        )

    ws_url = target.get("webSocketDebuggerUrl")
    ws = ws_factory(ws_url, suppress_origin=True, timeout=timeout)
    try:
        ws.send(
            json.dumps(
                {
                    "id": 1,
                    "method": "Runtime.evaluate",
                    "params": {"expression": "navigator.userAgent", "returnByValue": True},
                }
            )
        )
        user_agent = _recv_json(ws, expected_id=1).get("result", {}).get("result", {}).get("value")

        ws.send(json.dumps({"id": 2, "method": "Network.enable"}))
        _recv_json(ws, expected_id=2)

        ws.send(
            json.dumps(
                {
                    "id": 3,
                    "method": "Network.getCookies",
                    "params": {"urls": UDEMY_COOKIE_URLS},
                }
            )
        )
        cookies = _recv_json(ws, expected_id=3).get("result", {}).get("cookies", [])
    finally:
        try:
            ws.close()
        except Exception:
            pass

    if not cookies:
        return export_browser_profile_cookies(
            output_dir,
            extractor=browser_extractor,
            browser_names=browser_names,
            ref_factory=ref_factory,
        )

    cookie_ref = ref_factory()
    filepath = Path(output_dir) / f"cookies_{cookie_ref}.txt"
    cookie_count = write_netscape_cookies(cookies, filepath)
    metadata = build_cookie_metadata(cookies)
    return CookieExportResult(
        cookie_ref=cookie_ref,
        filepath=str(filepath),
        cookie_count=cookie_count,
        domains=metadata["domains"],
        user_agent=user_agent,
        expires_at=metadata["expires_at"],
        session_cookie_count=metadata["session_cookie_count"],
        has_access_token=metadata["has_access_token"],
    )


# ─── Instagram Cookies Export Helpers ───

INSTAGRAM_COOKIE_URLS = ["https://instagram.com", "https://www.instagram.com"]
INSTAGRAM_HELPER_URL = "https://www.instagram.com/"
DEFAULT_INSTAGRAM_HELPER_PROFILE = DEFAULT_HELPER_PROFILE.parent / ".instagram-browser-profile"
INSTAGRAM_AUTH_COOKIE_NAME = "sessionid"


def is_instagram_url(url: str) -> bool:
    try:
        host = urlparse(url).hostname or ""
    except ValueError:
        return False
    return host == "instagram.com" or host.endswith(".instagram.com")


def is_instagram_cookie_domain(domain: str) -> bool:
    clean = (domain or "").lstrip(".").lower()
    return clean == "instagram.com" or clean.endswith(".instagram.com")


def find_instagram_target(targets: Iterable[dict]) -> Optional[dict]:
    for target in targets:
        if target.get("type") != "page":
            continue
        if not target.get("webSocketDebuggerUrl"):
            continue
        if is_instagram_url(target.get("url", "")):
            return target
    return None


def cookiejar_to_instagram_cookie_dicts(cookie_jar: Iterable) -> list[dict]:
    cookies = []
    for cookie in cookie_jar:
        domain = str(getattr(cookie, "domain", ""))
        if not is_instagram_cookie_domain(domain):
            continue
        cookies.append(
            {
                "domain": domain,
                "path": getattr(cookie, "path", "/") or "/",
                "secure": bool(getattr(cookie, "secure", False)),
                "expires": getattr(cookie, "expires", 0) or 0,
                "name": getattr(cookie, "name", ""),
                "value": getattr(cookie, "value", ""),
            }
        )
    return cookies


def check_instagram_cdp_status(
    opener: Callable = urllib.request.urlopen,
    timeout: float = 2.0,
) -> CookieStatus:
    try:
        targets = fetch_cdp_targets(opener=opener, timeout=timeout)
    except Exception:
        return CookieStatus(
            cdp_available=False,
            udemy_tab_found=False,
            message=(
                "Không thấy trình duyệt debug local tại 127.0.0.1:9222. "
                "Bấm Mở Edge helper để mở instagram.com với chế độ tạo cookies.txt."
            ),
        )

    target = find_instagram_target(targets)
    if not target:
        return CookieStatus(
            cdp_available=True,
            udemy_tab_found=False,
            message="Đã kết nối browser debug, nhưng chưa thấy tab instagram.com.",
        )

    return CookieStatus(
        cdp_available=True,
        udemy_tab_found=True,
        message="Đã thấy tab Instagram trên trình duyệt local.",
        target_title=target.get("title"),
        target_url=target.get("url"),
    )


def _wait_for_instagram_debug_browser(
    opener: Callable = urllib.request.urlopen,
    wait_seconds: float = 5.0,
) -> Optional[BrowserLaunchResult]:
    deadline = time.monotonic() + wait_seconds
    while time.monotonic() < deadline:
        try:
            targets = fetch_cdp_targets(opener=opener, timeout=1.0)
            target = find_instagram_target(targets)
            if target:
                return BrowserLaunchResult(
                    cdp_available=True,
                    udemy_tab_found=True,
                    message="Đã thấy tab Instagram trong browser helper.",
                    target_url=target.get("url"),
                )
        except Exception:
            time.sleep(0.4)
    return None


def launch_instagram_debug_browser(
    opener: Callable = urllib.request.urlopen,
    popen: Callable = subprocess.Popen,
    profile_dir: Optional[str | os.PathLike] = None,
) -> BrowserLaunchResult:
    existing = _wait_for_instagram_debug_browser(opener=opener, wait_seconds=0.5)
    if existing:
        return existing

    candidates = browser_executable_candidates()
    if not candidates:
        raise CookieExportError("Không tìm thấy Edge hoặc Chrome trên máy này.")

    browser_path = candidates[0]
    common_args = [
        browser_path,
        f"--remote-debugging-port={DEBUG_PORT}",
        "--remote-allow-origins=*",
        "--no-first-run",
        "--new-window",
    ]

    launch_kwargs = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": True,
    }
    if os.name == "nt":
        launch_kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP

    popen([*common_args, INSTAGRAM_HELPER_URL], **launch_kwargs)
    status = _wait_for_instagram_debug_browser(opener=opener, wait_seconds=4.0)
    if status:
        return status

    helper_profile = Path(profile_dir) if profile_dir else DEFAULT_INSTAGRAM_HELPER_PROFILE
    helper_profile.mkdir(parents=True, exist_ok=True)
    popen([*common_args, f"--user-data-dir={helper_profile}", INSTAGRAM_HELPER_URL], **launch_kwargs)
    status = _wait_for_instagram_debug_browser(opener=opener, wait_seconds=7.0)
    if status:
        status.message = (
            "Đã mở Edge helper cho Instagram. Nếu chưa đăng nhập, hãy đăng nhập tại đó "
            "rồi bấm Tạo cookies.txt lại."
        )
        return status

    raise CookieExportError(
        "Đã thử mở Edge/Chrome helper nhưng 127.0.0.1:9222 vẫn chưa sẵn sàng. "
        "Hãy đóng hết Edge/Chrome rồi bấm Mở Edge helper lại."
    )


def export_browser_profile_instagram_cookies(
    output_dir: str | os.PathLike,
    extractor: Optional[Callable] = None,
    browser_names: Iterable[str] = BROWSER_PROFILE_CANDIDATES,
    ref_factory: Callable[[], str] = lambda: uuid.uuid4().hex[:12],
) -> CookieExportResult:
    if extractor is None:
        from yt_dlp.cookies import extract_cookies_from_browser
        extractor = extract_cookies_from_browser

    errors = []
    for browser_name in browser_names:
        try:
            cookie_jar = extractor(browser_name)
            cookies = cookiejar_to_instagram_cookie_dicts(cookie_jar)
        except Exception as e:
            errors.append(f"{browser_name}: {e}")
            continue

        if not cookies:
            errors.append(f"{browser_name}: không có cookie Instagram")
            continue

        cookie_ref = ref_factory()
        filepath = Path(output_dir) / f"cookies_{cookie_ref}.txt"
        cookie_count = write_netscape_cookies(cookies, filepath)
        metadata = build_cookie_metadata(cookies)
        
        has_session = any(c.get("name") == INSTAGRAM_AUTH_COOKIE_NAME for c in cookies)
        
        return CookieExportResult(
            cookie_ref=cookie_ref,
            filepath=str(filepath),
            cookie_count=cookie_count,
            domains=metadata["domains"],
            user_agent=None,
            expires_at=metadata["expires_at"],
            session_cookie_count=metadata["session_cookie_count"],
            has_access_token=has_session,
        )

    detail = "; ".join(errors[-4:]) if errors else "không tìm thấy browser profile"
    raise CookieExportError(
        "Không lấy được cookie Instagram từ profile Edge/Chrome/Brave/Firefox. "
        f"Chi tiết: {detail}"
    )


# ─── LinkedIn (Learning) Cookies Export Helpers ───

LINKEDIN_COOKIE_URLS = ["https://linkedin.com", "https://www.linkedin.com"]
LINKEDIN_HELPER_URL = "https://www.linkedin.com/learning/"
DEFAULT_LINKEDIN_HELPER_PROFILE = DEFAULT_HELPER_PROFILE.parent / ".linkedin-browser-profile"
# Cookie phien dang nhap cua LinkedIn; thieu no yt-dlp se bi chan dang nhap.
LINKEDIN_AUTH_COOKIE_NAME = "li_at"


def is_linkedin_cookie_url(url: str) -> bool:
    try:
        host = urlparse(url).hostname or ""
    except ValueError:
        return False
    return host == "linkedin.com" or host.endswith(".linkedin.com")


def is_linkedin_cookie_domain(domain: str) -> bool:
    clean = (domain or "").lstrip(".").lower()
    return clean == "linkedin.com" or clean.endswith(".linkedin.com")


def netscape_file_has_linkedin_session(path: str | os.PathLike) -> bool:
    """True if a Netscape cookies.txt file contains a LinkedIn ``li_at`` entry."""
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as handle:
            for line in handle:
                if line.startswith("#") or not line.strip():
                    continue
                parts = line.rstrip("\n").split("\t")
                if len(parts) >= 6 and parts[5] == LINKEDIN_AUTH_COOKIE_NAME:
                    return True
    except OSError:
        return False
    return False


def find_linkedin_target(targets: Iterable[dict]) -> Optional[dict]:
    for target in targets:
        if target.get("type") != "page":
            continue
        if not target.get("webSocketDebuggerUrl"):
            continue
        if is_linkedin_cookie_url(target.get("url", "")):
            return target
    return None


def cookiejar_to_linkedin_cookie_dicts(cookie_jar: Iterable) -> list[dict]:
    cookies = []
    for cookie in cookie_jar:
        domain = str(getattr(cookie, "domain", ""))
        if not is_linkedin_cookie_domain(domain):
            continue
        cookies.append(
            {
                "domain": domain,
                "path": getattr(cookie, "path", "/") or "/",
                "secure": bool(getattr(cookie, "secure", False)),
                "expires": getattr(cookie, "expires", 0) or 0,
                "name": getattr(cookie, "name", ""),
                "value": getattr(cookie, "value", ""),
            }
        )
    return cookies


def check_linkedin_cdp_status(
    opener: Callable = urllib.request.urlopen,
    timeout: float = 2.0,
) -> CookieStatus:
    try:
        targets = fetch_cdp_targets(opener=opener, timeout=timeout)
    except Exception:
        return CookieStatus(
            cdp_available=False,
            udemy_tab_found=False,
            message=(
                "Không thấy trình duyệt debug local tại 127.0.0.1:9222. "
                "Bấm Mở Edge helper để mở linkedin.com/learning với chế độ tạo cookies.txt."
            ),
        )

    target = find_linkedin_target(targets)
    if not target:
        return CookieStatus(
            cdp_available=True,
            udemy_tab_found=False,
            message="Đã kết nối browser debug, nhưng chưa thấy tab linkedin.com.",
        )

    return CookieStatus(
        cdp_available=True,
        udemy_tab_found=True,
        message="Đã thấy tab LinkedIn trên trình duyệt local.",
        target_title=target.get("title"),
        target_url=target.get("url"),
    )


def _wait_for_linkedin_debug_browser(
    opener: Callable = urllib.request.urlopen,
    wait_seconds: float = 5.0,
) -> Optional[BrowserLaunchResult]:
    deadline = time.monotonic() + wait_seconds
    while time.monotonic() < deadline:
        try:
            targets = fetch_cdp_targets(opener=opener, timeout=1.0)
            target = find_linkedin_target(targets)
            if target:
                return BrowserLaunchResult(
                    cdp_available=True,
                    udemy_tab_found=True,
                    message="Đã thấy tab LinkedIn trong browser helper.",
                    target_url=target.get("url"),
                )
        except Exception:
            time.sleep(0.4)
    return None


def launch_linkedin_debug_browser(
    opener: Callable = urllib.request.urlopen,
    popen: Callable = subprocess.Popen,
    profile_dir: Optional[str | os.PathLike] = None,
) -> BrowserLaunchResult:
    existing = _wait_for_linkedin_debug_browser(opener=opener, wait_seconds=0.5)
    if existing:
        return existing

    candidates = browser_executable_candidates()
    if not candidates:
        raise CookieExportError("Không tìm thấy Edge hoặc Chrome trên máy này.")

    browser_path = candidates[0]
    common_args = [
        browser_path,
        f"--remote-debugging-port={DEBUG_PORT}",
        "--remote-allow-origins=*",
        "--no-first-run",
        "--new-window",
    ]

    launch_kwargs = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": True,
    }
    if os.name == "nt":
        launch_kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP

    popen([*common_args, LINKEDIN_HELPER_URL], **launch_kwargs)
    status = _wait_for_linkedin_debug_browser(opener=opener, wait_seconds=4.0)
    if status:
        return status

    helper_profile = Path(profile_dir) if profile_dir else DEFAULT_LINKEDIN_HELPER_PROFILE
    helper_profile.mkdir(parents=True, exist_ok=True)
    popen([*common_args, f"--user-data-dir={helper_profile}", LINKEDIN_HELPER_URL], **launch_kwargs)
    status = _wait_for_linkedin_debug_browser(opener=opener, wait_seconds=7.0)
    if status:
        status.message = (
            "Đã mở Edge helper cho LinkedIn. Nếu chưa đăng nhập, hãy đăng nhập tại đó "
            "rồi bấm Tạo cookies.txt lại."
        )
        return status

    raise CookieExportError(
        "Đã thử mở Edge/Chrome helper nhưng 127.0.0.1:9222 vẫn chưa sẵn sàng. "
        "Hãy đóng hết Edge/Chrome rồi bấm Mở Edge helper lại."
    )


def export_browser_profile_linkedin_cookies(
    output_dir: str | os.PathLike,
    extractor: Optional[Callable] = None,
    browser_names: Iterable[str] = BROWSER_PROFILE_CANDIDATES,
    ref_factory: Callable[[], str] = lambda: uuid.uuid4().hex[:12],
) -> CookieExportResult:
    if extractor is None:
        from yt_dlp.cookies import extract_cookies_from_browser
        extractor = extract_cookies_from_browser

    errors = []
    for browser_name in browser_names:
        try:
            cookie_jar = extractor(browser_name)
            cookies = cookiejar_to_linkedin_cookie_dicts(cookie_jar)
        except Exception as e:
            errors.append(f"{browser_name}: {e}")
            continue

        if not cookies:
            errors.append(f"{browser_name}: không có cookie LinkedIn")
            continue

        cookie_ref = ref_factory()
        filepath = Path(output_dir) / f"cookies_{cookie_ref}.txt"
        cookie_count = write_netscape_cookies(cookies, filepath)
        metadata = build_cookie_metadata(cookies)

        has_session = any(c.get("name") == LINKEDIN_AUTH_COOKIE_NAME for c in cookies)

        return CookieExportResult(
            cookie_ref=cookie_ref,
            filepath=str(filepath),
            cookie_count=cookie_count,
            domains=metadata["domains"],
            user_agent=None,
            expires_at=metadata["expires_at"],
            session_cookie_count=metadata["session_cookie_count"],
            has_access_token=has_session,
        )

    detail = "; ".join(errors[-4:]) if errors else "không tìm thấy browser profile"
    raise CookieExportError(
        "Không lấy được cookie LinkedIn từ profile Edge/Chrome/Brave/Firefox. "
        f"Chi tiết: {detail}"
    )


def export_linkedin_cookies(
    output_dir: str | os.PathLike,
    opener: Callable = urllib.request.urlopen,
    ws_factory: Callable = websocket.create_connection,
    browser_extractor: Optional[Callable] = None,
    browser_names: Iterable[str] = BROWSER_PROFILE_CANDIDATES,
    ref_factory: Callable[[], str] = lambda: uuid.uuid4().hex[:12],
    timeout: float = 5.0,
) -> CookieExportResult:
    try:
        targets = fetch_cdp_targets(opener=opener, timeout=timeout)
    except Exception:
        return export_browser_profile_linkedin_cookies(
            output_dir,
            extractor=browser_extractor,
            browser_names=browser_names,
            ref_factory=ref_factory,
        )

    target = find_linkedin_target(targets)
    if not target:
        return export_browser_profile_linkedin_cookies(
            output_dir,
            extractor=browser_extractor,
            browser_names=browser_names,
            ref_factory=ref_factory,
        )

    ws_url = target.get("webSocketDebuggerUrl")
    ws = ws_factory(ws_url, suppress_origin=True, timeout=timeout)
    try:
        ws.send(
            json.dumps(
                {
                    "id": 1,
                    "method": "Runtime.evaluate",
                    "params": {"expression": "navigator.userAgent", "returnByValue": True},
                }
            )
        )
        user_agent = _recv_json(ws, expected_id=1).get("result", {}).get("result", {}).get("value")

        ws.send(json.dumps({"id": 2, "method": "Network.enable"}))
        _recv_json(ws, expected_id=2)

        ws.send(
            json.dumps(
                {
                    "id": 3,
                    "method": "Network.getCookies",
                    "params": {"urls": LINKEDIN_COOKIE_URLS},
                }
            )
        )
        cookies = _recv_json(ws, expected_id=3).get("result", {}).get("cookies", [])
    finally:
        try:
            ws.close()
        except Exception:
            pass

    if not cookies:
        return export_browser_profile_linkedin_cookies(
            output_dir,
            extractor=browser_extractor,
            browser_names=browser_names,
            ref_factory=ref_factory,
        )

    cookie_ref = ref_factory()
    filepath = Path(output_dir) / f"cookies_{cookie_ref}.txt"
    cookie_count = write_netscape_cookies(cookies, filepath)
    metadata = build_cookie_metadata(cookies)

    has_session = any(c.get("name") == LINKEDIN_AUTH_COOKIE_NAME for c in cookies)

    return CookieExportResult(
        cookie_ref=cookie_ref,
        filepath=str(filepath),
        cookie_count=cookie_count,
        domains=metadata["domains"],
        user_agent=user_agent,
        expires_at=metadata["expires_at"],
        session_cookie_count=metadata["session_cookie_count"],
        has_access_token=has_session,
    )


def export_instagram_cookies(
    output_dir: str | os.PathLike,
    opener: Callable = urllib.request.urlopen,
    ws_factory: Callable = websocket.create_connection,
    browser_extractor: Optional[Callable] = None,
    browser_names: Iterable[str] = BROWSER_PROFILE_CANDIDATES,
    ref_factory: Callable[[], str] = lambda: uuid.uuid4().hex[:12],
    timeout: float = 5.0,
) -> CookieExportResult:
    try:
        targets = fetch_cdp_targets(opener=opener, timeout=timeout)
    except Exception:
        return export_browser_profile_instagram_cookies(
            output_dir,
            extractor=browser_extractor,
            browser_names=browser_names,
            ref_factory=ref_factory,
        )

    target = find_instagram_target(targets)
    if not target:
        return export_browser_profile_instagram_cookies(
            output_dir,
            extractor=browser_extractor,
            browser_names=browser_names,
            ref_factory=ref_factory,
        )

    ws_url = target.get("webSocketDebuggerUrl")
    ws = ws_factory(ws_url, suppress_origin=True, timeout=timeout)
    try:
        ws.send(
            json.dumps(
                {
                    "id": 1,
                    "method": "Runtime.evaluate",
                    "params": {"expression": "navigator.userAgent", "returnByValue": True},
                }
            )
        )
        user_agent = _recv_json(ws, expected_id=1).get("result", {}).get("result", {}).get("value")

        ws.send(json.dumps({"id": 2, "method": "Network.enable"}))
        _recv_json(ws, expected_id=2)

        ws.send(
            json.dumps(
                {
                    "id": 3,
                    "method": "Network.getCookies",
                    "params": {"urls": INSTAGRAM_COOKIE_URLS},
                }
            )
        )
        cookies = _recv_json(ws, expected_id=3).get("result", {}).get("cookies", [])
    finally:
        try:
            ws.close()
        except Exception:
            pass

    if not cookies:
        return export_browser_profile_instagram_cookies(
            output_dir,
            extractor=browser_extractor,
            browser_names=browser_names,
            ref_factory=ref_factory,
        )

    cookie_ref = ref_factory()
    filepath = Path(output_dir) / f"cookies_{cookie_ref}.txt"
    cookie_count = write_netscape_cookies(cookies, filepath)
    metadata = build_cookie_metadata(cookies)
    
    has_session = any(c.get("name") == INSTAGRAM_AUTH_COOKIE_NAME for c in cookies)
    
    return CookieExportResult(
        cookie_ref=cookie_ref,
        filepath=str(filepath),
        cookie_count=cookie_count,
        domains=metadata["domains"],
        user_agent=user_agent,
        expires_at=metadata["expires_at"],
        session_cookie_count=metadata["session_cookie_count"],
        has_access_token=has_session,
    )
