"""Tests for Facebook Watch/Reels as the third source (alongside youtube/udemy)."""

import os
from unittest.mock import MagicMock, patch

import pytest

from app.downloader import (
    FACEBOOK_AUDIO_FORMAT,
    FACEBOOK_FORMAT,
    extract_facebook_video_id,
    is_facebook_url,
)
from app import cache as vcache


# ---- is_facebook_url ----

def test_is_facebook_url_watch():
    assert is_facebook_url("https://www.facebook.com/watch/?v=1328888735316372")


def test_is_facebook_url_reel():
    assert is_facebook_url("https://www.facebook.com/reel/123456789")


def test_is_facebook_url_fb_watch_short():
    assert is_facebook_url("https://fb.watch/abcDEF123/")


def test_is_facebook_url_m_facebook():
    assert is_facebook_url("https://m.facebook.com/watch/?v=99887766")


def test_is_facebook_url_rejects_others():
    assert not is_facebook_url("https://www.youtube.com/watch?v=abc123")
    assert not is_facebook_url("https://fpt.udemy.com/course/x/learn/lecture/123")
    assert not is_facebook_url("https://notfacebook.com/watch/?v=1")
    assert not is_facebook_url("not a url")


# ---- extract_facebook_video_id ----

def test_extract_facebook_video_id_from_watch_query():
    url = "https://www.facebook.com/watch/?ref=search&v=1328888735316372&external_log_id=xyz"
    assert extract_facebook_video_id(url) == "1328888735316372"


def test_extract_facebook_video_id_from_reel_path():
    assert extract_facebook_video_id("https://www.facebook.com/reel/123456789") == "123456789"


def test_extract_facebook_video_id_from_videos_path():
    assert extract_facebook_video_id("https://www.facebook.com/somepage/videos/987654321/") == "987654321"


def test_extract_facebook_video_id_none_for_fb_watch_slug():
    assert extract_facebook_video_id("https://fb.watch/abcDEF123/") is None


# ---- cache._video_id: fb_ prefix, never mislabeled yt_ ----

def test_cache_video_id_facebook_watch_gets_fb_prefix():
    vid = vcache._video_id("https://www.facebook.com/watch/?v=1328888735316372")
    assert vid == "fb_1328888735316372"


def test_cache_video_id_facebook_reel_gets_fb_prefix():
    vid = vcache._video_id("https://www.facebook.com/reel/123456789")
    assert vid == "fb_123456789"


def test_cache_video_id_fb_watch_slug_hashes_with_fb_prefix():
    vid = vcache._video_id("https://fb.watch/abcDEF123/")
    assert vid.startswith("fb_")


def test_cache_video_id_youtube_still_yt():
    assert vcache._video_id("https://www.youtube.com/watch?v=dQw4w9WgXcQ") == "yt_dQw4w9WgXcQ"


def test_cache_video_id_udemy_still_ud():
    assert vcache._video_id("https://fpt.udemy.com/course/x/learn/lecture/55907505") == "ud_55907505"


# ---- download_lecture: facebook branch ----

@pytest.mark.asyncio
async def test_download_lecture_facebook_no_cookies_required(tmp_path):
    """Public Facebook video: no cookies must NOT abort the download (unlike Udemy)."""
    from app.downloader import download_lecture

    mock_proc = MagicMock()
    mock_proc.stdout = [b"[download] 100% of 5.00MiB"]
    mock_proc.returncode = 0

    video_file = tmp_path / "AI Agents [1328888735316372].mp4"
    video_file.write_bytes(b"dummy")

    captured = {}

    def fake_popen(args, **kwargs):
        captured["args"] = args
        return mock_proc

    with patch("subprocess.Popen", side_effect=fake_popen):
        res = await download_lecture(
            url="https://www.facebook.com/watch/?v=1328888735316372",
            output_dir=str(tmp_path),
            ffmpeg_path="ffmpeg",
            source="facebook",
        )

    assert res is not None
    args = captured["args"]
    assert FACEBOOK_FORMAT in args
    # No Udemy URL rewrite; original facebook URL passed through.
    assert "https://www.facebook.com/watch/?v=1328888735316372" in args
    # No YouTube-specific android extractor args.
    assert "youtube:player-client=android" not in args
    # DASH needs mp4 remux for the -c:v copy merge.
    assert "--merge-output-format" in args


@pytest.mark.asyncio
async def test_download_lecture_udemy_still_requires_cookies(tmp_path):
    """Regression: the relaxed cookie gate must not leak to Udemy."""
    from app.downloader import download_lecture

    res = await download_lecture(
        url="https://fpt.udemy.com/course/x/learn/lecture/123",
        output_dir=str(tmp_path),
        ffmpeg_path="ffmpeg",
        source="udemy",
    )

    assert res is None


# ---- download_audio_only: facebook branch ----

@pytest.mark.asyncio
async def test_download_audio_only_facebook(tmp_path):
    from app.downloader import download_audio_only

    mock_proc = MagicMock()
    mock_proc.stdout = [b"[download] 100% of 1.00MiB"]
    mock_proc.returncode = 0

    downloaded = tmp_path / "AI Agents [1328888735316372].audio.m4a"
    downloaded.write_bytes(b"dummy audio")

    mock_conv = MagicMock()
    mock_conv.returncode = 0

    captured = {}

    def fake_popen(args, **kwargs):
        captured["args"] = args
        return mock_proc

    def fake_run(args, **kwargs):
        with open(args[-1], "wb") as f:
            f.write(b"dummy wav")
        return mock_conv

    with patch("subprocess.Popen", side_effect=fake_popen), \
         patch("app.dub_helpers.run_subprocess_tracked", side_effect=fake_run):
        res = await download_audio_only(
            url="https://www.facebook.com/watch/?v=1328888735316372",
            output_dir=str(tmp_path),
            ffmpeg_path="ffmpeg",
            source="facebook",
        )

    assert res is not None and res.endswith(".wav")
    args = captured["args"]
    assert FACEBOOK_AUDIO_FORMAT in args
    assert "youtube:player-client=android" not in args


# ---- download_subtitles_only: facebook uses fb video id, skips Udemy API ----

@pytest.mark.asyncio
async def test_download_subtitles_only_facebook_skips_udemy_api(tmp_path, monkeypatch):
    from app import downloader

    async def fail_udemy_api(**kwargs):
        raise AssertionError("Udemy caption API must not be called for facebook URLs")

    monkeypatch.setattr(downloader, "_download_udemy_caption_from_api", fail_udemy_api)

    def fake_run(args, **kwargs):
        return MagicMock(returncode=0)

    with patch("subprocess.run", side_effect=fake_run):
        res = await downloader.download_subtitles_only(
            url="https://www.facebook.com/watch/?v=1328888735316372",
            output_dir=str(tmp_path),
            source="facebook",
        )

    # No subtitle downloaded, no crash, and — critically — no Udemy API call.
    assert res is None


@pytest.mark.asyncio
async def test_download_subtitles_only_facebook_finds_sub_by_video_id(tmp_path):
    from app import downloader

    sub = tmp_path / "AI Agents [1328888735316372].zh.vtt"
    sub.write_text("WEBVTT\n\n00:00:01.000 --> 00:00:02.000\nhi\n\n", encoding="utf-8")

    def fake_run(args, **kwargs):
        return MagicMock(returncode=0)

    with patch("subprocess.run", side_effect=fake_run):
        res = await downloader.download_subtitles_only(
            url="https://www.facebook.com/watch/?v=1328888735316372",
            output_dir=str(tmp_path),
            source="facebook",
        )

    assert res == str(sub)


# ---- create_job accepts facebook URL without cookies ----

def test_create_job_accepts_facebook_url_without_cookies(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    from app import main

    monkeypatch.setattr(main, "DOWNLOADS_DIR", str(tmp_path / "downloads"))
    monkeypatch.setattr(main, "OUTPUT_DIR", str(tmp_path / "output"))
    os.makedirs(str(tmp_path / "downloads"), exist_ok=True)
    os.makedirs(str(tmp_path / "output"), exist_ok=True)

    started = []

    class FakeTask:
        def cancel(self):
            pass

    def fake_create_task(coro):
        started.append(coro)
        coro.close()  # don't actually run the job
        return FakeTask()

    monkeypatch.setattr(main.asyncio, "create_task", fake_create_task)

    client = TestClient(main.app)
    resp = client.post(
        "/api/jobs",
        data={
            "url": "https://www.facebook.com/watch/?v=1328888735316372",
            "auto_translate": "on",
        },
    )

    assert resp.status_code == 200, resp.text
    body = resp.json()
    job = main.jobs.get(body.get("id") or body.get("job_id"))
    assert job is not None
    assert job.source == "facebook"


def test_create_job_still_rejects_unknown_domain(monkeypatch):
    from fastapi.testclient import TestClient
    from app import main

    monkeypatch.setenv("GENERIC_SOURCE", "0")
    client = TestClient(main.app)
    resp = client.post(
        "/api/jobs",
        data={"url": "https://vimeo.com/12345", "auto_translate": "on"},
    )

    assert resp.status_code == 400
