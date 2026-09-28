import os
import pytest
from unittest.mock import MagicMock, patch
from app.sources import resolve_profile
from app import cache as vcache
from app.downloader import download_lecture
from fastapi.testclient import TestClient
from app import main

def test_url_classification_tier1():
    # Twitter / X
    assert resolve_profile("https://x.com/username/status/123456789").name == "twitter"
    assert resolve_profile("https://twitter.com/username/status/123456789").name == "twitter"
    assert resolve_profile("https://www.x.com/username/status/123456789").name == "twitter"
    
    # Instagram
    assert resolve_profile("https://www.instagram.com/reels/DaJISxxqHVR/").name == "instagram"
    assert resolve_profile("https://instagram.com/p/DaJISxxqHVR").name == "instagram"
    assert resolve_profile("https://www.instagram.com/tv/DaJISxxqHVR/").name == "instagram"

    # LinkedIn
    assert resolve_profile("https://www.linkedin.com/posts/activity-7274767163876388865").name == "linkedin"
    assert resolve_profile("https://linkedin.com/feed/update/urn:li:ugcPost:7274767163876388865/").name == "linkedin"


def test_id_extraction_tier1():
    # Twitter / X
    assert resolve_profile("https://x.com/username/status/123456789").extract_id("https://x.com/username/status/123456789") == "123456789"
    
    # Instagram
    assert resolve_profile("https://www.instagram.com/reels/DaJISxxqHVR/").extract_id("https://www.instagram.com/reels/DaJISxxqHVR/") == "DaJISxxqHVR"
    assert resolve_profile("https://instagram.com/p/DaJISxxqHVR").extract_id("https://instagram.com/p/DaJISxxqHVR") == "DaJISxxqHVR"

    # LinkedIn
    assert resolve_profile("https://www.linkedin.com/posts/activity-7274767163876388865").extract_id("https://www.linkedin.com/posts/activity-7274767163876388865") == "7274767163876388865"
    assert resolve_profile("https://linkedin.com/feed/update/urn:li:ugcPost:7274767163876388865/").extract_id("https://linkedin.com/feed/update/urn:li:ugcPost:7274767163876388865/") == "7274767163876388865"


def test_cache_video_id_prefixes():
    assert vcache._video_id("https://x.com/username/status/123456789") == "tw_123456789"
    assert vcache._video_id("https://www.instagram.com/reels/DaJISxxqHVR/") == "ig_DaJISxxqHVR"
    assert vcache._video_id("https://www.linkedin.com/posts/activity-7274767163876388865") == "li_7274767163876388865"


@pytest.mark.asyncio
async def test_download_lecture_cookies_rule(tmp_path):
    # Instagram requires cookies
    res_ig = await download_lecture(
        url="https://www.instagram.com/reels/DaJISxxqHVR/",
        output_dir=str(tmp_path),
        ffmpeg_path="ffmpeg",
        source="instagram"
    )
    assert res_ig is None  # Fails because no cookies provided

    # Twitter/X does not require cookies
    mock_proc = MagicMock()
    mock_proc.stdout = [b"[download] 100% of 2.00MiB"]
    mock_proc.returncode = 0
    video_file = tmp_path / "Dummy [123456789].mp4"
    video_file.write_bytes(b"dummy")

    with patch("subprocess.Popen", return_value=mock_proc):
        res_tw = await download_lecture(
            url="https://x.com/username/status/123456789",
            output_dir=str(tmp_path),
            ffmpeg_path="ffmpeg",
            source="twitter"
        )
    assert res_tw is not None


def test_create_job_cookies_validation(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "DOWNLOADS_DIR", str(tmp_path / "downloads"))
    monkeypatch.setattr(main, "OUTPUT_DIR", str(tmp_path / "output"))
    # Isolate from any real cookies_instagram_shared.txt left on disk by
    # actual extension-sync usage — otherwise this test's outcome depends on
    # whatever happens to be in the real cookies/ dir on the dev machine.
    monkeypatch.setattr(main, "COOKIES_DIR", str(tmp_path / "cookies"))
    os.makedirs(str(tmp_path / "downloads"), exist_ok=True)
    os.makedirs(str(tmp_path / "output"), exist_ok=True)
    main.cookie_refs.clear()

    client = TestClient(main.app)

    # Instagram job creation fails fast with 400 without cookies
    resp_ig = client.post(
        "/api/jobs",
        data={"url": "https://www.instagram.com/reels/DaJISxxqHVR/", "auto_translate": "on"}
    )
    assert resp_ig.status_code == 400
    assert "cookies.txt" in resp_ig.json()["detail"]

    # Instagram job creation succeeds if a valid cookie ref is provided
    cookie_file = tmp_path / "cookies_ig.txt"
    cookie_file.write_text("# Netscape HTTP Cookie File\n", encoding="utf-8")
    main.cookie_refs.clear()
    main.cookie_refs["ref-ig"] = {"path": str(cookie_file), "user_agent": "UA"}
    
    async def noop_run_job(_job):
        return None
    monkeypatch.setattr(main, "run_job", noop_run_job)

    resp_ig_ok = client.post(
        "/api/jobs",
        data={
            "url": "https://www.instagram.com/reels/DaJISxxqHVR/",
            "cookie_ref": "ref-ig",
            "auto_translate": "on"
        }
    )
    assert resp_ig_ok.status_code == 200
    body = resp_ig_ok.json()
    job = main.jobs.get(body.get("id") or body.get("job_id"))
    assert job is not None
    assert job.source == "instagram"


def test_generic_source_job_creation_with_env(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "DOWNLOADS_DIR", str(tmp_path / "downloads"))
    monkeypatch.setattr(main, "OUTPUT_DIR", str(tmp_path / "output"))

    client = TestClient(main.app)

    # Allowed by default (GENERIC_SOURCE=1)
    monkeypatch.setenv("GENERIC_SOURCE", "1")
    resp1 = client.post(
        "/api/jobs",
        data={"url": "https://vimeo.com/12345", "auto_translate": "on"}
    )
    assert resp1.status_code == 200

    # Disabled (GENERIC_SOURCE=0)
    monkeypatch.setenv("GENERIC_SOURCE", "0")
    resp2 = client.post(
        "/api/jobs",
        data={"url": "https://vimeo.com/12345", "auto_translate": "on"}
    )
    assert resp2.status_code == 400


@pytest.mark.asyncio
async def test_unsupported_url_error_translation(tmp_path):
    mock_proc = MagicMock()
    mock_proc.stdout = [b"ERROR: Unsupported URL: https://vimeo.com/12345"]
    mock_proc.returncode = 1

    progress_events = []
    async def progress_cb(stage, percent, message, meta=None):
        progress_events.append((stage, message))

    with patch("subprocess.Popen", return_value=mock_proc):
        res = await download_lecture(
            url="https://vimeo.com/12345",
            output_dir=str(tmp_path),
            ffmpeg_path="ffmpeg",
            source="generic",
            progress_callback=progress_cb
        )

    assert res is None
    error_events = [msg for stage, msg in progress_events if stage == "error"]
    assert len(error_events) > 0
    assert "Trang nay chua duoc yt-dlp ho tro" in error_events[0]


def test_explain_ytdlp_failure_maps_facebook_parse_error_to_cookie_hint():
    """Facebook tra "Cannot parse data" khi chua dang nhap — phai doi thanh
    huong dan upload cookies, khong de nguoi dung doc thong bao ky thuat."""
    from app.downloader import explain_ytdlp_failure

    hint = explain_ytdlp_failure(
        "ERROR: [facebook] 415727804299027: Cannot parse data; please report this issue",
        "https://www.facebook.com/reel/415727804299027",
    )

    assert hint is not None
    assert "cookies.txt" in hint
    assert "dang nhap" in hint


def test_explain_ytdlp_failure_leaves_unknown_errors_alone():
    """Loi la phai giu nguyen thong bao goc de con debug duoc."""
    from app.downloader import explain_ytdlp_failure

    assert explain_ytdlp_failure("ERROR: HTTP Error 500", "https://youtube.com/watch?v=x") is None
    # "Cannot parse data" tren nen tang khac khong phai van de dang nhap Facebook
    assert explain_ytdlp_failure("ERROR: Cannot parse data", "https://youtube.com/watch?v=x") is None


@pytest.mark.asyncio
async def test_facebook_parse_error_surfaces_cookie_hint(tmp_path):
    mock_proc = MagicMock()
    mock_proc.stdout = [b"ERROR: [facebook] 415727804299027: Cannot parse data; please report this issue"]
    mock_proc.returncode = 1

    progress_events = []

    async def progress_cb(stage, percent, message, meta=None):
        progress_events.append((stage, message))

    with patch("subprocess.Popen", return_value=mock_proc):
        res = await download_lecture(
            url="https://www.facebook.com/reel/415727804299027",
            output_dir=str(tmp_path),
            ffmpeg_path="ffmpeg",
            source="facebook",
            progress_callback=progress_cb,
        )

    assert res is None
    error_events = [msg for stage, msg in progress_events if stage == "error"]
    assert len(error_events) > 0
    assert "cookies.txt" in error_events[0]

