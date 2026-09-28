from fastapi.testclient import TestClient

from app import main


client = TestClient(main.app)


def test_cookie_status_endpoint_returns_safe_status(monkeypatch):
    class Status:
        def to_public_dict(self):
            return {
                "cdp_available": True,
                "udemy_tab_found": True,
                "message": "ok",
            }

    monkeypatch.setattr(main, "check_cdp_status", lambda: Status())

    response = client.get("/api/cookies/status")

    assert response.status_code == 200
    assert response.json()["udemy_tab_found"] is True


def test_cookie_export_endpoint_returns_ref_without_cookie_value(monkeypatch, tmp_path):
    main.cookie_refs.clear()
    monkeypatch.setattr(main, "COOKIES_DIR", str(tmp_path))

    class Result:
        cookie_ref = "ref1"
        filepath = str(tmp_path / "cookies_ref1.txt")
        user_agent = "UA"

        def to_public_dict(self):
            return {
                "cookie_ref": "ref1",
                "cookie_count": 1,
                "domains": ["fpt.udemy.com"],
            }

    monkeypatch.setattr(main, "export_udemy_cookies", lambda output_dir: Result())

    response = client.post("/api/cookies/export")

    assert response.status_code == 200
    assert response.json()["cookie_ref"] == "ref1"
    assert "secret" not in response.text
    assert main.cookie_refs["ref1"]["user_agent"] == "UA"


def test_cookie_launch_browser_endpoint_returns_safe_status(monkeypatch):
    class Result:
        def to_public_dict(self):
            return {
                "cdp_available": True,
                "udemy_tab_found": True,
                "message": "opened",
                "target_url": "https://fpt.udemy.com/course/a",
            }

    monkeypatch.setattr(main, "launch_udemy_debug_browser", lambda: Result())

    response = client.post("/api/cookies/launch-browser")

    assert response.status_code == 200
    assert response.json()["udemy_tab_found"] is True
    assert "secret" not in response.text


def test_create_job_requires_cookie_ref_or_upload(monkeypatch, tmp_path):
    # Isolate from any real cookies_udemy_shared.txt left on disk by actual
    # extension-sync usage — without this the test's outcome depends on
    # whatever happens to be in the real cookies/ dir on the dev machine.
    monkeypatch.setattr(main, "COOKIES_DIR", str(tmp_path))
    main.cookie_refs.clear()
    response = client.post(
        "/api/jobs",
        data={"url": "https://fpt.udemy.com/course/a/learn/lecture/1"},
    )

    assert response.status_code == 400
    assert "cookies" in response.json()["detail"].lower()


def test_create_job_rejects_non_udemy_url(monkeypatch):
    monkeypatch.setenv("GENERIC_SOURCE", "0")
    response = client.post(
        "/api/jobs",
        data={"url": "https://example.com/course/a/learn/lecture/1"},
    )

    assert response.status_code == 400
    assert "udemy" in response.json()["detail"].lower()


def test_create_job_uses_valid_cookie_ref(monkeypatch, tmp_path):
    async def noop_run_job(_job):
        return None

    cookie_file = tmp_path / "cookies_ref.txt"
    # Phai la cookies Udemy that: create_job bo cookies khong thuoc domain cua
    # nguon (chan ref cua nen tang khac bi keo sang nham job).
    cookie_file.write_text(
        "# Netscape HTTP Cookie File\n"
        ".udemy.com\tTRUE\t/\tTRUE\t2000000000\taccess_token\ttoken-value\n",
        encoding="utf-8",
    )
    main.cookie_refs.clear()
    main.cookie_refs["ref-ok"] = {"path": str(cookie_file), "user_agent": "UA"}
    monkeypatch.setattr(main, "run_job", noop_run_job)

    response = client.post(
        "/api/jobs",
        data={
            "url": "https://fpt.udemy.com/course/a/learn/lecture/1?token=secret#frag",
            "cookie_ref": "ref-ok",
        },
    )

    assert response.status_code == 200
    assert response.json()["url"] == "https://fpt.udemy.com/course/a/learn/lecture/1"
    assert "secret" not in response.text
    job = main.jobs[response.json()["id"]]
    assert job.download_url == "https://fpt.udemy.com/course/a/learn/lecture/1?token=secret#frag"
    assert job.cookies_file == str(cookie_file)
    assert job.user_agent == "UA"


def test_create_job_accepts_youtube_without_cookies(monkeypatch):
    async def noop_run_job(_job):
        return None

    monkeypatch.setattr(main, "run_job", noop_run_job)

    response = client.post(
        "/api/jobs",
        data={"url": "https://www.youtube.com/watch?v=xJQuF02NAK8&t=13s"},
    )

    assert response.status_code == 200
    job = main.jobs[response.json()["id"]]
    assert job.source == "youtube"
    assert job.cookies_file is None


def test_uploaded_cookie_file_is_size_limited(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "COOKIES_DIR", str(tmp_path))
    oversized = b"x" * (main.MAX_COOKIE_UPLOAD_BYTES + 1)

    response = client.post(
        "/api/jobs",
        data={"url": "https://fpt.udemy.com/course/a/learn/lecture/1"},
        files={"cookies": ("cookies.txt", oversized, "text/plain")},
    )

    assert response.status_code == 400
    # Starlette's multipart parser may reject the body before the endpoint runs,
    # producing "parsing" instead of "too large" — both mean the upload was refused.
    detail = response.json()["detail"].lower()
    assert "too large" in detail or "parsing" in detail


def test_create_job_does_not_use_first_txt_fallback(monkeypatch, tmp_path):
    cookies_dir = tmp_path / "cookies"
    cookies_dir.mkdir()
    (cookies_dir / "cookies_stale.txt").write_text("stale", encoding="utf-8")
    monkeypatch.setattr(main, "COOKIES_DIR", str(cookies_dir))

    response = client.post(
        "/api/jobs",
        data={"url": "https://fpt.udemy.com/course/a/learn/lecture/1"},
    )

    assert response.status_code == 400


def test_job_to_dict_subtitle_ass_fallback_from_metrics():
    """subtitle_ass_file phải xuất hiện trong to_dict() ngay từ metrics,
    trước khi run_job có cơ hội set subtitle_ass_filename sau dub_video return."""
    job = main.Job("test1", "https://youtube.com/watch?v=abc")
    # Simulate dubbing.py emitting ass_file vào metrics trước khi job returns.
    job.metrics["ass_file"] = "myvideo_vi.ass"
    job.metrics["styled_video_file"] = "myvideo_vi_subbed.mp4"

    d = job.to_dict()

    assert d["subtitle_ass_file"] == "myvideo_vi.ass"
    assert d["subtitle_styled_video_file"] == "myvideo_vi_subbed.mp4"


def test_job_to_dict_subtitle_explicit_attr_wins_over_metrics():
    """Nếu cả hai đều có giá trị, explicit attribute phải thắng."""
    job = main.Job("test2", "https://youtube.com/watch?v=abc")
    job.subtitle_ass_filename = "explicit.ass"
    job.metrics["ass_file"] = "from_metrics.ass"

    d = job.to_dict()

    assert d["subtitle_ass_file"] == "explicit.ass"


def test_download_file_rejects_windows_path_traversal(monkeypatch, tmp_path):
    output_dir = tmp_path / "output"
    cookies_dir = tmp_path / "cookies"
    output_dir.mkdir()
    cookies_dir.mkdir()
    secret_file = cookies_dir / "cookies_secret.txt"
    secret_file.write_text("raw-cookie-secret", encoding="utf-8")
    monkeypatch.setattr(main, "OUTPUT_DIR", str(output_dir))

    response = client.get("/api/downloads/..%5Ccookies%5Ccookies_secret.txt")

    assert response.status_code == 400
    assert "raw-cookie-secret" not in response.text


def test_instagram_cookie_status_endpoint(monkeypatch):
    class Status:
        def to_public_dict(self):
            return {
                "cdp_available": True,
                "udemy_tab_found": True, # Keep same field for dashboard compatibility
                "message": "instagram-status-ok",
            }

    monkeypatch.setattr(main, "check_instagram_cdp_status", lambda: Status())

    response = client.get("/api/cookies/instagram/status")
    assert response.status_code == 200
    assert response.json()["message"] == "instagram-status-ok"


def test_instagram_cookie_export_endpoint(monkeypatch, tmp_path):
    main.cookie_refs.clear()
    monkeypatch.setattr(main, "COOKIES_DIR", str(tmp_path))

    class Result:
        cookie_ref = "ig-ref1"
        filepath = str(tmp_path / "cookies_ig-ref1.txt")
        user_agent = "IG-UA"

        def to_public_dict(self):
            return {
                "cookie_ref": "ig-ref1",
                "cookie_count": 5,
                "domains": ["instagram.com"],
            }

    monkeypatch.setattr(main, "export_instagram_cookies", lambda output_dir: Result())

    response = client.post("/api/cookies/instagram/export")
    assert response.status_code == 200
    assert response.json()["cookie_ref"] == "ig-ref1"
    assert main.cookie_refs["ig-ref1"]["user_agent"] == "IG-UA"


def test_instagram_cookie_launch_browser(monkeypatch):
    class Result:
        def to_public_dict(self):
            return {
                "cdp_available": True,
                "udemy_tab_found": True,
                "message": "instagram-browser-opened",
            }

    monkeypatch.setattr(main, "launch_instagram_debug_browser", lambda: Result())

    response = client.post("/api/cookies/instagram/launch-browser")
    assert response.status_code == 200
    assert response.json()["message"] == "instagram-browser-opened"


def test_instagram_create_job_requires_cookie(monkeypatch, tmp_path):
    # Isolate from any real cookies_instagram_shared.txt left on disk by
    # actual extension-sync usage (same reasoning as the Udemy test above).
    monkeypatch.setattr(main, "COOKIES_DIR", str(tmp_path))
    main.cookie_refs.clear()
    response = client.post(
        "/api/jobs",
        data={"url": "https://www.instagram.com/reels/xyz/"},
    )
    assert response.status_code == 400
    assert "cookies" in response.json()["detail"].lower()


# ── /api/cookies/sync tests ──────────────────────────────────────────


def test_sync_cookies_udemy(monkeypatch, tmp_path):
    """Sync endpoint writes shared Netscape cookies for Udemy URLs."""
    main.cookie_refs.clear()
    monkeypatch.setattr(main, "COOKIES_DIR", str(tmp_path))

    payload = {
        "url": "https://fptsoft.udemy.com/course/some-course/",
        "cookies": [
            {
                "domain": ".udemy.com",
                "name": "access_token",
                "value": "tok123",
                "path": "/",
                "secure": True,
                "expirationDate": 1800000000,
            },
            {
                "domain": ".udemy.com",
                "name": "_pxhd",
                "value": "px",
                "path": "/",
                "secure": False,
                "expirationDate": 0,
            },
        ],
    }
    response = client.post("/api/cookies/sync", json=payload)
    assert response.status_code == 200
    body = response.json()
    assert body["platform"] == "udemy"
    assert body["cookie_ref"] == "udemy_shared"
    assert body["cookie_count"] == 2

    # Verify file on disk
    import os
    cookie_file = os.path.join(str(tmp_path), "cookies_udemy_shared.txt")
    assert os.path.exists(cookie_file)
    content = open(cookie_file, encoding="utf-8").read()
    assert "access_token" in content
    assert "tok123" in content
    assert "1800000000" in content

    # Verify cookie_refs dict was updated
    assert "udemy_shared" in main.cookie_refs


def test_sync_cookies_instagram(monkeypatch, tmp_path):
    """Sync endpoint correctly identifies Instagram URLs."""
    main.cookie_refs.clear()
    monkeypatch.setattr(main, "COOKIES_DIR", str(tmp_path))

    payload = {
        "url": "https://www.instagram.com/p/abc123/",
        "cookies": [
            {
                "domain": ".instagram.com",
                "name": "sessionid",
                "value": "sid",
                "path": "/",
                "secure": True,
                "expirationDate": 1800000000,
            },
        ],
    }
    response = client.post("/api/cookies/sync", json=payload)
    assert response.status_code == 200
    body = response.json()
    assert body["platform"] == "instagram"
    assert body["cookie_ref"] == "instagram_shared"
    assert body["cookie_count"] == 1


def test_sync_cookies_empty_rejects():
    """Sync endpoint rejects empty cookie list."""
    payload = {"url": "https://fptsoft.udemy.com/", "cookies": []}
    response = client.post("/api/cookies/sync", json=payload)
    assert response.status_code == 400
    assert "no cookies" in response.json()["detail"].lower()


def test_sync_cookies_fallback_in_create_job(monkeypatch, tmp_path):
    """create_job uses extension-synced shared cookies when no explicit cookie is provided."""
    main.cookie_refs.clear()
    monkeypatch.setattr(main, "COOKIES_DIR", str(tmp_path))

    # First, sync cookies for Udemy
    sync_payload = {
        "url": "https://fptsoft.udemy.com/course/test/",
        "cookies": [
            {
                "domain": ".udemy.com",
                "name": "access_token",
                "value": "tok_fallback",
                "path": "/",
                "secure": True,
                "expirationDate": 1800000000,
            },
        ],
    }
    sync_resp = client.post("/api/cookies/sync", json=sync_payload)
    assert sync_resp.status_code == 200

    # Now create a job WITHOUT providing cookie_ref or cookie upload
    response = client.post(
        "/api/jobs",
        data={"url": "https://fptsoft.udemy.com/course/python-bootcamp/learn/lecture/12345"},
    )
    # Should not fail with 400 anymore — the shared cookies will be used
    assert response.status_code == 200
    body = response.json()
    assert "id" in body


def test_sync_cookies_generic_url(monkeypatch, tmp_path):
    """Sync endpoint handles unknown platform URLs as generic."""
    main.cookie_refs.clear()
    monkeypatch.setattr(main, "COOKIES_DIR", str(tmp_path))

    payload = {
        "url": "https://example.com/page",
        "cookies": [
            {
                "domain": ".example.com",
                "name": "session",
                "value": "s123",
                "path": "/",
                "secure": False,
                "expirationDate": 0,
            },
        ],
    }
    response = client.post("/api/cookies/sync", json=payload)
    assert response.status_code == 200
    body = response.json()
    assert body["platform"] == "generic"
    assert body["cookie_ref"] == "generic_shared"
