import json
import os
import time

import pytest
from fastapi.testclient import TestClient

from app.cookie_registry import (
    PLATFORM_AUTH_COOKIES,
    PLATFORM_FOR_SOURCE,
    evaluate_cookie_file,
    get_latest,
    record_latest,
)
from app import main

FUTURE = int(time.time()) + 365 * 86400
PAST = int(time.time()) - 3600


def _write_netscape(path, name, expires):
    path.write_text(
        "# Netscape HTTP Cookie File\n"
        f".linkedin.com\tTRUE\t/\tTRUE\t{expires}\t{name}\ttoken-value\n",
        encoding="utf-8",
    )


# ── Registry persistence ──

def test_record_and_get_latest_roundtrip(tmp_path):
    cookie_file = tmp_path / "cookies_abc.txt"
    _write_netscape(cookie_file, "li_at", FUTURE)

    record_latest(str(tmp_path), "linkedin", str(cookie_file), user_agent="UA1")
    entry = get_latest(str(tmp_path), "linkedin")
    assert entry is not None
    assert entry["path"] == str(cookie_file)
    assert entry["user_agent"] == "UA1"
    assert entry["created_at"] > 0

    # Ghi de platform khac khong dung cham entry linkedin
    record_latest(str(tmp_path), "udemy", str(tmp_path / "cookies_u.txt"))
    assert get_latest(str(tmp_path), "linkedin")["path"] == str(cookie_file)


def test_get_latest_missing_platform_returns_none(tmp_path):
    assert get_latest(str(tmp_path), "linkedin") is None


def test_registry_survives_corrupt_json(tmp_path):
    (tmp_path / "latest_cookies.json").write_text("{not json", encoding="utf-8")
    assert get_latest(str(tmp_path), "udemy") is None
    # record van hoat dong sau khi file hong
    record_latest(str(tmp_path), "udemy", str(tmp_path / "c.txt"))
    assert get_latest(str(tmp_path), "udemy") is not None


# ── Validation ──

def test_evaluate_missing_file_unusable(tmp_path):
    result = evaluate_cookie_file("linkedin", str(tmp_path / "nope.txt"))
    assert result["usable"] is False
    assert result["reason"] == "missing_file"


def test_evaluate_missing_auth_cookie_unusable(tmp_path):
    cookie_file = tmp_path / "cookies.txt"
    _write_netscape(cookie_file, "some_other_cookie", FUTURE)
    result = evaluate_cookie_file("linkedin", str(cookie_file))
    assert result["usable"] is False
    assert result["reason"] == "missing_auth_cookie"


def test_evaluate_expired_auth_cookie_unusable(tmp_path):
    cookie_file = tmp_path / "cookies.txt"
    _write_netscape(cookie_file, "li_at", PAST)
    result = evaluate_cookie_file("linkedin", str(cookie_file))
    assert result["usable"] is False
    assert result["reason"] == "expired"


def test_evaluate_valid_cookie_usable(tmp_path):
    cookie_file = tmp_path / "cookies.txt"
    _write_netscape(cookie_file, "li_at", FUTURE)
    result = evaluate_cookie_file("linkedin", str(cookie_file))
    assert result["usable"] is True
    assert result["expires_at"] == FUTURE


def test_evaluate_session_cookie_no_expiry_usable(tmp_path):
    # expires=0 (session cookie) khong the tham dinh offline -> coi la dung duoc
    cookie_file = tmp_path / "cookies.txt"
    _write_netscape(cookie_file, "li_at", 0)
    result = evaluate_cookie_file("linkedin", str(cookie_file))
    assert result["usable"] is True
    assert result["expires_at"] is None


def test_platform_maps():
    assert PLATFORM_FOR_SOURCE["linkedin_learning"] == "linkedin"
    assert PLATFORM_AUTH_COOKIES["udemy"] == "access_token"
    assert PLATFORM_AUTH_COOKIES["linkedin"] == "li_at"


# ── API + create_job integration ──

@pytest.fixture
def isolated_dirs(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "DOWNLOADS_DIR", str(tmp_path / "downloads"))
    monkeypatch.setattr(main, "OUTPUT_DIR", str(tmp_path / "output"))
    monkeypatch.setattr(main, "COOKIES_DIR", str(tmp_path / "cookies"))
    for sub in ("downloads", "output", "cookies"):
        os.makedirs(str(tmp_path / sub), exist_ok=True)
    main.cookie_refs.clear()

    async def noop_run_job(_job):
        return None

    monkeypatch.setattr(main, "run_job", noop_run_job)
    yield tmp_path
    main.cookie_refs.clear()


LESSON_URL = (
    "https://www.linkedin.com/learning/claude-code-101-from-prompt-to-product/"
    "anyone-can-build-with-the-claude-code-cli?u=556470434"
)


def test_latest_cookie_status_endpoint(isolated_dirs):
    tmp_path = isolated_dirs
    client = TestClient(main.app)

    # Chua co gi -> khong dung duoc
    resp = client.get("/api/cookies/latest/linkedin")
    assert resp.status_code == 200
    assert resp.json()["usable"] is False

    # Ghi nhan cookies hop le -> dung duoc
    cookie_file = tmp_path / "cookies" / "cookies_li.txt"
    _write_netscape(cookie_file, "li_at", FUTURE)
    record_latest(str(tmp_path / "cookies"), "linkedin", str(cookie_file), user_agent="UA")
    resp2 = client.get("/api/cookies/latest/linkedin")
    body = resp2.json()
    assert body["usable"] is True
    assert body["expires_at"] == FUTURE
    # khong lo gia tri cookie
    assert "token-value" not in json.dumps(body)


def test_latest_cookie_status_rejects_unknown_platform(isolated_dirs):
    client = TestClient(main.app)
    resp = client.get("/api/cookies/latest/evilplatform")
    assert resp.status_code == 400


def test_create_job_reuses_latest_valid_cookies(isolated_dirs):
    tmp_path = isolated_dirs
    cookie_file = tmp_path / "cookies" / "cookies_li_export.txt"
    _write_netscape(cookie_file, "li_at", FUTURE)
    record_latest(str(tmp_path / "cookies"), "linkedin", str(cookie_file), user_agent="UA")

    client = TestClient(main.app)
    resp = client.post("/api/jobs", data={"url": LESSON_URL, "auto_translate": "on"})
    assert resp.status_code == 200
    job = main.jobs.get(resp.json().get("id") or resp.json().get("job_id"))
    assert job is not None
    assert job.cookies_file == str(cookie_file)


def test_create_job_rejects_expired_latest_cookies(isolated_dirs):
    tmp_path = isolated_dirs
    cookie_file = tmp_path / "cookies" / "cookies_li_old.txt"
    _write_netscape(cookie_file, "li_at", PAST)
    record_latest(str(tmp_path / "cookies"), "linkedin", str(cookie_file))

    client = TestClient(main.app)
    resp = client.post("/api/jobs", data={"url": LESSON_URL, "auto_translate": "on"})
    assert resp.status_code == 400
    assert "cookies.txt" in resp.json()["detail"]


def test_create_job_prefers_newest_usable_candidate(isolated_dirs):
    tmp_path = isolated_dirs
    # Shared cu hon nhung expired; registry moi hon va hop le -> chon registry
    shared_file = tmp_path / "cookies" / "cookies_linkedin_shared.txt"
    _write_netscape(shared_file, "li_at", PAST)

    fresh_file = tmp_path / "cookies" / "cookies_li_fresh.txt"
    _write_netscape(fresh_file, "li_at", FUTURE)
    record_latest(str(tmp_path / "cookies"), "linkedin", str(fresh_file))

    client = TestClient(main.app)
    resp = client.post("/api/jobs", data={"url": LESSON_URL, "auto_translate": "on"})
    assert resp.status_code == 200
    job = main.jobs.get(resp.json().get("id") or resp.json().get("job_id"))
    assert job.cookies_file == str(fresh_file)


def test_linkedin_export_endpoint_records_latest(isolated_dirs, monkeypatch):
    tmp_path = isolated_dirs
    cookie_path = tmp_path / "cookies" / "cookies_liref9.txt"
    _write_netscape(cookie_path, "li_at", FUTURE)

    class Result:
        cookie_ref = "liref9"
        filepath = str(cookie_path)
        user_agent = "UA-li"

        def to_public_dict(self):
            return {"cookie_ref": "liref9", "cookie_count": 1, "has_access_token": True}

    monkeypatch.setattr(main, "export_linkedin_cookies", lambda output_dir: Result())
    client = TestClient(main.app)
    resp = client.post("/api/cookies/linkedin/export")
    assert resp.status_code == 200

    entry = get_latest(str(tmp_path / "cookies"), "linkedin")
    assert entry is not None
    assert entry["path"] == str(cookie_path)
    assert entry["user_agent"] == "UA-li"


def test_cookie_sync_records_latest(isolated_dirs):
    tmp_path = isolated_dirs
    client = TestClient(main.app)
    resp = client.post(
        "/api/cookies/sync",
        json={
            "url": "https://www.linkedin.com/learning/some-course",
            "cookies": [
                {
                    "domain": ".linkedin.com",
                    "path": "/",
                    "secure": True,
                    "expirationDate": FUTURE,
                    "name": "li_at",
                    "value": "tok",
                }
            ],
        },
    )
    assert resp.status_code == 200
    entry = get_latest(str(tmp_path / "cookies"), "linkedin")
    assert entry is not None
