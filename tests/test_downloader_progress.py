import subprocess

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
