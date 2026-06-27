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


def test_create_job_requires_cookie_ref_or_upload():
    response = client.post(
        "/api/jobs",
        data={"url": "https://fpt.udemy.com/course/a/learn/lecture/1"},
    )

    assert response.status_code == 400
    assert "cookies" in response.json()["detail"].lower()


def test_create_job_rejects_non_udemy_url():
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
    cookie_file.write_text("# Netscape HTTP Cookie File\n", encoding="utf-8")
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
    assert "too large" in response.json()["detail"].lower()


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
