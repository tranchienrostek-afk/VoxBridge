import pytest
from fastapi.testclient import TestClient

from app.cookies import (
    find_linkedin_target,
    export_linkedin_cookies,
    netscape_file_has_linkedin_session,
    is_linkedin_cookie_domain,
)
from app import main


def test_is_linkedin_cookie_domain():
    assert is_linkedin_cookie_domain(".linkedin.com") is True
    assert is_linkedin_cookie_domain("www.linkedin.com") is True
    assert is_linkedin_cookie_domain("linkedin.com") is True
    assert is_linkedin_cookie_domain("evil-linkedin.com") is False
    assert is_linkedin_cookie_domain("") is False


def test_find_linkedin_target():
    targets = [
        {"type": "page", "url": "https://example.com"},
        {
            "type": "page",
            "url": "https://www.linkedin.com/learning/claude-code-101",
            "webSocketDebuggerUrl": "ws://li",
        },
    ]
    assert find_linkedin_target(targets)["webSocketDebuggerUrl"] == "ws://li"
    assert find_linkedin_target([{"type": "page", "url": "https://example.com"}]) is None


def test_netscape_file_has_linkedin_session(tmp_path):
    path = tmp_path / "cookies.txt"
    path.write_text(
        ".linkedin.com\tTRUE\t/\tTRUE\t2000000000\tli_at\tsecret-token\n",
        encoding="utf-8",
    )
    assert netscape_file_has_linkedin_session(path) is True

    path_missing = tmp_path / "cookies_missing.txt"
    path_missing.write_text(
        ".linkedin.com\tTRUE\t/\tTRUE\t2000000000\tother\tval\n", encoding="utf-8"
    )
    assert netscape_file_has_linkedin_session(path_missing) is False


def test_export_linkedin_cookies_falls_back_when_cdp_refused(tmp_path):
    class Cookie:
        domain = ".linkedin.com"
        path = "/"
        secure = True
        expires = 2000000000
        name = "li_at"
        value = "secret"

    def refused_opener(*_args, **_kwargs):
        raise ConnectionRefusedError("refused")

    result = export_linkedin_cookies(
        tmp_path,
        opener=refused_opener,
        browser_extractor=lambda _browser_name: [Cookie()],
        browser_names=("edge",),
        ref_factory=lambda: "lifallback123",
    )

    assert result.cookie_ref == "lifallback123"
    assert result.cookie_count == 1
    assert result.has_access_token is True  # co li_at = da dang nhap
    assert (tmp_path / "cookies_lifallback123.txt").exists()


def test_linkedin_cookie_status_endpoint(monkeypatch):
    class Status:
        def to_public_dict(self):
            return {"cdp_available": True, "udemy_tab_found": True, "message": "ok"}

    monkeypatch.setattr(main, "check_linkedin_cdp_status", lambda: Status())
    client = TestClient(main.app)
    resp = client.get("/api/cookies/linkedin/status")
    assert resp.status_code == 200
    assert resp.json()["cdp_available"] is True


def test_linkedin_cookie_export_endpoint(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "COOKIES_DIR", str(tmp_path))
    main.cookie_refs.clear()

    class Result:
        cookie_ref = "liref123"
        filepath = str(tmp_path / "cookies_liref123.txt")
        user_agent = "UA"

        def to_public_dict(self):
            return {
                "cookie_ref": "liref123",
                "cookie_count": 3,
                "domains": [".linkedin.com"],
                "has_access_token": True,
                "message": "ok",
            }

    monkeypatch.setattr(main, "export_linkedin_cookies", lambda output_dir: Result())
    client = TestClient(main.app)
    resp = client.post("/api/cookies/linkedin/export")
    assert resp.status_code == 200
    body = resp.json()
    assert body["cookie_ref"] == "liref123"
    assert "value" not in body
    assert "liref123" in main.cookie_refs
    main.cookie_refs.clear()


def test_linkedin_cookie_launch_browser_endpoint(monkeypatch):
    class Result:
        def to_public_dict(self):
            return {"cdp_available": True, "udemy_tab_found": False, "message": "opened"}

    monkeypatch.setattr(main, "launch_linkedin_debug_browser", lambda: Result())
    client = TestClient(main.app)
    resp = client.post("/api/cookies/linkedin/launch-browser")
    assert resp.status_code == 200
    assert resp.json()["message"] == "opened"
