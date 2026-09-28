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


# ── Chan cookies cua nen tang khac ──

FACEBOOK_REEL_URL = "https://www.facebook.com/reel/415727804299027"


def _write_netscape_domain(path, domain, name, expires=FUTURE):
    path.write_text(
        "# Netscape HTTP Cookie File\n"
        f"{domain}\tTRUE\t/\tTRUE\t{expires}\t{name}\ttoken-value\n",
        encoding="utf-8",
    )


def test_cookie_file_matches_source_rejects_cross_platform(tmp_path):
    from app.cookies import cookie_file_matches_source

    udemy = tmp_path / "u.txt"
    _write_netscape_domain(udemy, ".udemy.com", "access_token")

    assert cookie_file_matches_source(udemy, "udemy") is True
    assert cookie_file_matches_source(udemy, "facebook") is False


def test_cookie_file_matches_source_reads_httponly_lines(tmp_path):
    """Cookie phien quan trong nhat thuong nam o dong `#HttpOnly_` — doc sot
    dong nay se ket luan nham la file khong co cookie Facebook."""
    from app.cookies import cookie_file_matches_source

    fb = tmp_path / "f.txt"
    fb.write_text(
        "# Netscape HTTP Cookie File\n"
        f"#HttpOnly_.facebook.com\tTRUE\t/\tTRUE\t{FUTURE}\txs\ttoken-value\n",
        encoding="utf-8",
    )

    assert cookie_file_matches_source(fb, "facebook") is True


def test_cookie_file_matches_source_allows_sources_without_domain_rule(tmp_path):
    """youtube la nguon KHONG co luat domain rieng (co chu y) — bat ky file
    cookies nao cung duoc coi la "hop le" cho no, vi YouTube khong can cookies
    va khong co ca che tai dung cookies theo platform. Khac voi coursera:
    coursera CUNG khong bat buoc cookies, nhung NEU co cookie_ref kem theo thi
    van phai la cookie coursera.org — xem test rieng ben duoi."""
    from app.cookies import cookie_file_matches_source

    other = tmp_path / "a.txt"
    _write_netscape_domain(other, ".example.com", "k")

    assert cookie_file_matches_source(other, "youtube") is True


def test_cookie_file_matches_source_rejects_udemy_cookies_for_coursera(tmp_path):
    """Coursera khong bat buoc cookies, nhung file Udemy khong duoc lot sang —
    day la khiem khuyet thu dong da phat hien: truoc khi them "coursera" vao
    COOKIE_DOMAIN_FOR_SOURCE, nhanh `if not required: return True` coi moi
    file cookies la hop le cho nguon khong co luat, kể ca file Udemy."""
    from app.cookies import cookie_file_matches_source

    udemy = tmp_path / "u.txt"
    _write_netscape_domain(udemy, ".udemy.com", "access_token")
    coursera = tmp_path / "c.txt"
    _write_netscape_domain(coursera, ".coursera.org", "CAUTH")

    assert cookie_file_matches_source(udemy, "coursera") is False
    assert cookie_file_matches_source(coursera, "coursera") is True


def test_create_job_ignores_cookie_ref_from_another_platform(isolated_dirs):
    """Dashboard chi giu MOT cookie_ref dung chung — ref Udemy khong duoc phep
    theo sang job Facebook va lam job chay voi cookies vo dung."""
    tmp_path = isolated_dirs
    udemy_cookies = tmp_path / "cookies" / "cookies_udemy.txt"
    _write_netscape_domain(udemy_cookies, ".udemy.com", "access_token")
    main.cookie_refs["ref-udemy"] = {"path": str(udemy_cookies), "user_agent": "UA"}

    client = TestClient(main.app)
    resp = client.post(
        "/api/jobs",
        data={"url": FACEBOOK_REEL_URL, "auto_translate": "on", "cookie_ref": "ref-udemy"},
    )

    assert resp.status_code == 200
    job = main.jobs.get(resp.json().get("id") or resp.json().get("job_id"))
    assert job is not None
    assert job.cookies_file is None


def test_create_job_keeps_cookie_ref_of_matching_platform(isolated_dirs):
    tmp_path = isolated_dirs
    fb_cookies = tmp_path / "cookies" / "cookies_fb.txt"
    _write_netscape_domain(fb_cookies, ".facebook.com", "c_user")
    main.cookie_refs["ref-fb"] = {"path": str(fb_cookies), "user_agent": "UA"}

    client = TestClient(main.app)
    resp = client.post(
        "/api/jobs",
        data={"url": FACEBOOK_REEL_URL, "auto_translate": "on", "cookie_ref": "ref-fb"},
    )

    assert resp.status_code == 200
    job = main.jobs.get(resp.json().get("id") or resp.json().get("job_id"))
    assert job is not None
    assert job.cookies_file == str(fb_cookies)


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


COURSERA_LECTURE_URL = (
    "https://www.coursera.org/learn/develop-generative-ai-applications-get-started"
    "/lecture/qWIsr/course-introduction"
)


def test_create_job_drops_udemy_cookie_ref_for_coursera(isolated_dirs):
    """Job Coursera phai chay khong cookies du dashboard con giu mot
    cookie_ref Udemy cu — day chinh la trieu chung nguoi dung bao cao."""
    tmp_path = isolated_dirs
    udemy_cookies = tmp_path / "cookies" / "cookies_udemy.txt"
    _write_netscape_domain(udemy_cookies, ".udemy.com", "access_token")
    main.cookie_refs["ref-udemy"] = {"path": str(udemy_cookies), "user_agent": "UA"}

    client = TestClient(main.app)
    resp = client.post(
        "/api/jobs",
        data={"url": COURSERA_LECTURE_URL, "auto_translate": "on", "cookie_ref": "ref-udemy"},
    )

    assert resp.status_code == 200
    job = main.jobs.get(resp.json().get("id") or resp.json().get("job_id"))
    assert job is not None
    assert job.source == "coursera"
    assert job.cookies_file is None
    assert job.user_agent is None


def test_create_job_keeps_coursera_cookie_ref_for_coursera(isolated_dirs):
    """Duong danh cho khoa tra phi: cookies coursera.org do nguoi dung tu
    cung cap van phai di theo job."""
    tmp_path = isolated_dirs
    cs_cookies = tmp_path / "cookies" / "cookies_cs.txt"
    _write_netscape_domain(cs_cookies, ".coursera.org", "CAUTH")
    main.cookie_refs["ref-cs"] = {"path": str(cs_cookies), "user_agent": "UA"}

    client = TestClient(main.app)
    resp = client.post(
        "/api/jobs",
        data={"url": COURSERA_LECTURE_URL, "auto_translate": "on", "cookie_ref": "ref-cs"},
    )

    assert resp.status_code == 200
    job = main.jobs.get(resp.json().get("id") or resp.json().get("job_id"))
    assert job is not None
    assert job.cookies_file == str(cs_cookies)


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
