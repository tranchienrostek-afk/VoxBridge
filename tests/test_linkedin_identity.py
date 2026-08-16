import base64
import os
import time

import pytest
from unittest.mock import MagicMock, patch

from app.linkedin_identity import (
    clear_identity_cache,
    extract_enterprise_urn,
    fetch_enterprise_identity,
)

URN = "urn:li:enterpriseProfile:(urn:li:enterpriseAccount:556470434,880452743)"
B64 = base64.b64encode(URN.encode()).decode()

LESSON_URL = (
    "https://www.linkedin.com/learning/claude-code-101-from-prompt-to-product/"
    "why-use-cli-tools-for-ai-analysis?u=556470434"
)


def _write_cookies(tmp_path, name="cookies.txt"):
    path = tmp_path / name
    future = int(time.time()) + 30 * 86400
    path.write_text(
        "# Netscape HTTP Cookie File\n"
        f".www.linkedin.com\tTRUE\t/\tTRUE\t{future}\tli_at\ttok\n"
        # dong HttpOnly_ tu browser exporter phai van duoc doc
        f"#HttpOnly_.linkedin.com\tTRUE\t/\tTRUE\t{future}\tliap\ttrue\n",
        encoding="utf-8",
    )
    return path


@pytest.fixture(autouse=True)
def _fresh_cache():
    clear_identity_cache()
    yield
    clear_identity_cache()


def test_extract_enterprise_urn_from_html():
    html = f'<html><script>{{"identity":"{URN}"}}</script></html>'
    assert extract_enterprise_urn(html) == URN


def test_extract_enterprise_urn_missing():
    assert extract_enterprise_urn("<html>khong co urn</html>") is None
    assert extract_enterprise_urn("") is None


def test_fetch_enterprise_identity_returns_base64(tmp_path):
    cookie_file = _write_cookies(tmp_path)
    with patch("app.linkedin_identity._http_get", return_value=f"x {URN} y") as mock_get:
        result = fetch_enterprise_identity(LESSON_URL, str(cookie_file))
    assert result == B64
    assert mock_get.called


def test_fetch_enterprise_identity_cached_per_cookie_file(tmp_path):
    cookie_file = _write_cookies(tmp_path)
    with patch("app.linkedin_identity._http_get", return_value=URN) as mock_get:
        first = fetch_enterprise_identity(LESSON_URL, str(cookie_file))
        second = fetch_enterprise_identity(LESSON_URL, str(cookie_file))
    assert first == second == B64
    assert mock_get.call_count == 1


def test_fetch_enterprise_identity_graceful_on_http_error(tmp_path):
    cookie_file = _write_cookies(tmp_path)
    with patch("app.linkedin_identity._http_get", side_effect=OSError("boom")):
        assert fetch_enterprise_identity(LESSON_URL, str(cookie_file)) is None


def test_fetch_enterprise_identity_missing_cookie_file():
    assert fetch_enterprise_identity(LESSON_URL, "/khong/ton/tai.txt") is None


def test_cookie_header_includes_httponly_lines(tmp_path):
    from app.linkedin_identity import _cookie_header_from_netscape

    cookie_file = _write_cookies(tmp_path)
    header = _cookie_header_from_netscape(str(cookie_file))
    assert "li_at=tok" in header
    assert "liap=true" in header


@pytest.mark.asyncio
async def test_download_lecture_adds_identity_header(tmp_path):
    from app.downloader import download_lecture

    cookie_file = _write_cookies(tmp_path)

    mock_proc = MagicMock()
    mock_proc.stdout = [b"[download] 100% of 2.00MiB"]
    mock_proc.returncode = 0

    video_id = "claude-code-101-from-prompt-to-product_why-use-cli-tools-for-ai-analysis"
    (tmp_path / f"Lesson [{video_id}].mp4").write_bytes(b"dummy")

    with patch("subprocess.Popen", return_value=mock_proc) as mock_popen, patch(
        "app.linkedin_identity.fetch_enterprise_identity", return_value=B64
    ):
        res = await download_lecture(
            url=LESSON_URL,
            output_dir=str(tmp_path),
            ffmpeg_path="ffmpeg",
            cookies_file=str(cookie_file),
            source="linkedin_learning",
        )

    assert res is not None
    popen_args = mock_popen.call_args[0][0]
    assert "--add-headers" in popen_args
    assert f"x-li-identity: {B64}" in popen_args


@pytest.mark.asyncio
async def test_download_lecture_no_header_when_identity_unavailable(tmp_path):
    from app.downloader import download_lecture

    cookie_file = _write_cookies(tmp_path)

    mock_proc = MagicMock()
    mock_proc.stdout = [b"[download] 100% of 2.00MiB"]
    mock_proc.returncode = 0

    video_id = "claude-code-101-from-prompt-to-product_why-use-cli-tools-for-ai-analysis"
    (tmp_path / f"Lesson [{video_id}].mp4").write_bytes(b"dummy")

    with patch("subprocess.Popen", return_value=mock_proc) as mock_popen, patch(
        "app.linkedin_identity.fetch_enterprise_identity", return_value=None
    ):
        res = await download_lecture(
            url=LESSON_URL,
            output_dir=str(tmp_path),
            ffmpeg_path="ffmpeg",
            cookies_file=str(cookie_file),
            source="linkedin_learning",
        )

    assert res is not None
    popen_args = mock_popen.call_args[0][0]
    assert "--add-headers" not in popen_args
