import os
import subprocess
from types import SimpleNamespace

import pytest

from app import downloader


@pytest.mark.parametrize(
    "url,expected",
    [
        ("https://www.youtube.com/watch?v=abc123", True),
        ("https://youtu.be/abc123", True),
        ("https://music.youtube.com/watch?v=abc", True),
        ("https://fpt.udemy.com/course/a/learn/lecture/1", False),
        ("https://example.com/watch?v=abc", False),
    ],
)
def test_is_youtube_url(url, expected):
    assert downloader.is_youtube_url(url) is expected


def _make_fake_popen(captured, lines, returncode=1):
    """Build a fake ``subprocess.Popen`` matching the Popen-in-thread impl.

    ``download_lecture`` iterates ``proc.stdout`` line by line, then reads
    ``proc.returncode`` after ``proc.wait()``. The real implementation switched
    from ``asyncio.create_subprocess_exec`` to ``subprocess.Popen`` running in a
    background thread to avoid the Windows SelectorEventLoop limitation; these
    tests mock that path.
    """

    class FakePopen:
        def __init__(self, cmd, *args, **kwargs):
            captured["cmd"] = cmd
            # Iterating a real pipe yields full lines until EOF (no empty trailer).
            self.stdout = iter(lines)
            self.returncode = returncode

        def wait(self):
            return None

    return FakePopen


@pytest.mark.asyncio
async def test_download_youtube_uses_youtube_format_and_no_cookies(monkeypatch, tmp_path):
    captured = {}
    monkeypatch.setattr(
        subprocess,
        "Popen",
        _make_fake_popen(captured, [b"[download] 100% of 5MiB\n"]),
    )

    await downloader.download_lecture(
        url="https://www.youtube.com/watch?v=abc123",
        output_dir=str(tmp_path),
        source="youtube",
    )

    cmd = captured["cmd"]
    assert "--cookies" not in cmd
    assert "--merge-output-format" in cmd
    assert downloader.YOUTUBE_FORMAT in cmd


@pytest.mark.asyncio
async def test_download_lecture_local_file_copies_without_yt_dlp(monkeypatch, tmp_path):
    local_video = tmp_path / "source" / "My Recording.mp4"
    local_video.parent.mkdir()
    local_video.write_bytes(b"fake video bytes")

    def fail_if_called(*args, **kwargs):
        raise AssertionError("yt-dlp should not run for a local source")

    monkeypatch.setattr(subprocess, "Popen", fail_if_called)

    dest_dir = tmp_path / "job_dir"
    result = await downloader.download_lecture(
        url=str(local_video),
        output_dir=str(dest_dir),
        source="local",
    )

    assert result is not None
    assert os.path.exists(result)
    assert result != str(local_video)  # copied, not the original path


@pytest.mark.asyncio
async def test_download_subtitles_only_local_finds_sidecar_srt(tmp_path):
    local_video = tmp_path / "source" / "My Recording.mp4"
    local_video.parent.mkdir()
    local_video.write_bytes(b"fake video bytes")
    sidecar = local_video.with_suffix(".srt")
    sidecar.write_text("1\n00:00:00,000 --> 00:00:01,000\nHello\n", encoding="utf-8")

    dest_dir = tmp_path / "job_dir"
    result = await downloader.download_subtitles_only(
        url=str(local_video),
        output_dir=str(dest_dir),
        source="local",
    )

    assert result is not None
    assert result.endswith(".srt")
    assert os.path.exists(result)


@pytest.mark.asyncio
async def test_download_subtitles_only_local_no_sidecar_returns_none(tmp_path):
    local_video = tmp_path / "source" / "My Recording.mp4"
    local_video.parent.mkdir()
    local_video.write_bytes(b"fake video bytes")

    result = await downloader.download_subtitles_only(
        url=str(local_video),
        output_dir=str(tmp_path / "job_dir"),
        source="local",
    )

    assert result is None


@pytest.mark.asyncio
async def test_download_lecture_passes_user_agent_and_eta_metadata(monkeypatch, tmp_path):
    captured = {}
    monkeypatch.setattr(
        subprocess,
        "Popen",
        _make_fake_popen(
            captured,
            [b"[download]  50.0% of ~500.00MiB at 4.00MiB/s ETA 00:10\n"],
        ),
    )

    events = []

    async def progress_callback(stage, percent, message, meta=None):
        events.append((stage, percent, message, meta))

    result = await downloader.download_lecture(
        url="https://fpt.udemy.com/course/a/learn/lecture/1",
        output_dir=str(tmp_path),
        cookies_file=str(tmp_path / "cookies.txt"),
        user_agent="UA",
        progress_callback=progress_callback,
    )

    assert result is None
    assert "--user-agent" in captured["cmd"]
    assert "UA" in captured["cmd"]
    assert any(event[3] and event[3].get("eta_seconds") == 10 for event in events)


@pytest.mark.asyncio
async def test_download_lecture_reports_drm_clearly(monkeypatch, tmp_path):
    captured = {}
    monkeypatch.setattr(
        subprocess,
        "Popen",
        _make_fake_popen(
            captured,
            [
                b"[udemy] 55907463: Downloading lecture JSON\n",
                b"ERROR: [udemy] 72884029: This video is DRM protected\n",
            ],
        ),
    )

    events = []

    async def progress_callback(stage, percent, message, meta=None):
        events.append((stage, percent, message, meta))

    result = await downloader.download_lecture(
        url="https://fpt.udemy.com/course/a/learn/lecture/55907463",
        output_dir=str(tmp_path),
        cookies_file=str(tmp_path / "cookies.txt"),
        progress_callback=progress_callback,
    )

    assert result is None
    error_events = [event for event in events if event[0] == "error"]
    assert error_events, "expected an error event"
    assert "DRM" in error_events[-1][2]


def test_extract_udemy_caption_prefers_manual_english_track():
    lecture = {
        "asset": {
            "captions": [
                {
                    "url": "https://example.com/auto.vtt",
                    "source": "auto",
                    "locale": {"locale": "en_US"},
                },
                {
                    "url": "https://example.com/manual.vtt",
                    "source": "manual",
                    "locale": {"locale": "en_US"},
                },
            ]
        }
    }

    caption = downloader._extract_udemy_caption(lecture)

    assert caption["url"] == "https://example.com/manual.vtt"


def test_extract_udemy_caption_prefers_english_via_locale_id():
    """Regression test: Udemy's real API returns locale as a `locale_id` string
    (e.g. "en_US", "pt_PT") on the caption object itself, not a `locale` dict.
    `_caption_language` used to miss this field entirely, so English detection
    silently failed and the first list entry (often a non-English auto-caption)
    was picked instead."""
    lecture = {
        "asset": {
            "captions": [
                {
                    "url": "https://example.com/pt.vtt",
                    "source": "auto",
                    "locale_id": "pt_PT",
                    "video_label": "Portuguese [Auto]",
                },
                {
                    "url": "https://example.com/en.vtt",
                    "source": "auto",
                    "locale_id": "en_US",
                    "video_label": "English [Auto]",
                },
            ]
        }
    }

    caption = downloader._extract_udemy_caption(lecture)

    assert caption["url"] == "https://example.com/en.vtt"


@pytest.mark.parametrize(
    "caption,expected_lang",
    [
        ({"locale_id": "en_US"}, "en-US"),
        ({"locale_id": "pt_PT"}, "pt-PT"),
        ({"locale_id": "vi_VN"}, "vi-VN"),
        ({}, "unknown"),
    ],
)
def test_resolve_caption_output_lang_preserves_actual_language(caption, expected_lang):
    """Any available caption language is acceptable (manual translation handles
    it) - the saved filename must reflect the real language, not be forced to
    "en" when the picked track happens to be non-English."""
    assert downloader._resolve_caption_output_lang(caption) == expected_lang


@pytest.mark.asyncio
async def test_download_subtitles_only_falls_back_to_udemy_caption_api(monkeypatch, tmp_path):
    def fake_run(*_args, **_kwargs):
        return SimpleNamespace(returncode=1)

    async def fake_api_fallback(**kwargs):
        out = tmp_path / "Getting Started [55907505].en.vtt"
        out.write_text("WEBVTT\n\n1\n00:00.000 --> 00:01.000\nHello\n", encoding="utf-8")
        return str(out)

    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.setattr(downloader, "_download_udemy_caption_from_api", fake_api_fallback)

    result = await downloader.download_subtitles_only(
        url="https://fpt.udemy.com/course/claude-code-bootcamp/learn/lecture/55907505#overview",
        output_dir=str(tmp_path),
        cookies_file=str(tmp_path / "cookies.txt"),
        source="udemy",
    )

    assert result.endswith("[55907505].en.vtt")


@pytest.mark.asyncio
async def test_download_subtitles_only_youtube_falls_back_to_chinese_subtitles(monkeypatch, tmp_path):
    calls = []

    def fake_run(cmd, **_kwargs):
        calls.append(cmd)
        lang = cmd[cmd.index("--sub-langs") + 1]
        if lang == "zh.*":
            (tmp_path / "Chinese Video [fSq8TIY5T2A].zh-CN.vtt").write_text(
                "WEBVTT\n\n00:00:00.000 --> 00:00:01.000\nChinese caption\n\n",
                encoding="utf-8",
            )
        return SimpleNamespace(returncode=0)

    monkeypatch.delenv("SUBTITLE_LANGS", raising=False)
    monkeypatch.setattr("app.dub_helpers.run_subprocess_tracked", fake_run)

    result = await downloader.download_subtitles_only(
        url="https://www.youtube.com/watch?v=fSq8TIY5T2A",
        output_dir=str(tmp_path),
        source="youtube",
    )

    assert result.endswith(".zh-CN.vtt")
    assert [cmd[cmd.index("--sub-langs") + 1] for cmd in calls] == ["en.*", "zh.*"]
