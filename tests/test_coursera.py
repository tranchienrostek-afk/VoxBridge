"""Test cho nguon Coursera: nhan dien URL, giai API, chon ban va phu de.

Khong test nao trong file nay cham mang that — moi loi goi HTTP deu bi thay
bang du lieu mau co hinh dang giong het phan hoi that cua Coursera (da doi
chieu voi mot lan goi that khi xay tinh nang).
"""
import os
import pytest
from unittest.mock import patch

from app import cache as vcache
from app.sources import (
    resolve_profile,
    parse_coursera_lecture,
    extract_coursera_id,
    is_coursera_url,
)
from app.coursera import (
    CourseraError,
    CourseraLecture,
    download_subtitle_sync,
    pick_mp4_url,
    pick_subtitle_url,
    resolve_lecture_sync,
    safe_filename_stem,
)

LECTURE_URL = (
    "https://www.coursera.org/learn/develop-generative-ai-applications-get-started"
    "/lecture/qWIsr/course-introduction"
)

CDN = "https://d3c33hcgiwev3.cloudfront.net"

MATERIALS_PAYLOAD = {
    "elements": [{"id": "COURSE-ID-22CHARS-XX"}],
    "linked": {
        "onDemandCourseMaterialItems.v2": [
            {"id": "other", "name": "Something Else"},
            {"id": "qWIsr", "name": "Course Introduction"},
        ]
    },
}

VIDEO_PAYLOAD = {
    "linked": {
        "onDemandVideos.v1": [
            {
                "sources": {
                    "byResolution": {
                        "1080p": {"mp4VideoUrl": CDN + "/a_1080.mp4"},
                        "720p": {"mp4VideoUrl": CDN + "/a_720.mp4"},
                        "540p": {"mp4VideoUrl": CDN + "/a_540.mp4"},
                        "360p": {"mp4VideoUrl": CDN + "/a_360.mp4"},
                        "240p": {"mp4VideoUrl": CDN + "/a_240.mp4"},
                    },
                    "audio": [{"audioFormat": "audio/mp3", "bitrate": 64000, "url": CDN + "/a.mp3"}],
                    "playlists": {"hls": CDN + "/a.m3u8", "mpeg-dash": CDN + "/a.mpd"},
                },
                # Coursera tra ve duong dan TUONG DOI cho phu de.
                "subtitlesVtt": {
                    "en": "/api/subtitleAssetProxy.v1/EN-ASSET",
                    "fr": "/api/subtitleAssetProxy.v1/FR-ASSET",
                },
            }
        ]
    }
}


def _fake_get_json(url, cookies_file=None, user_agent=None):
    if "onDemandCourseMaterials" in url:
        return MATERIALS_PAYLOAD
    if "onDemandLectureVideos" in url:
        return VIDEO_PAYLOAD
    raise AssertionError("URL API ngoai du kien: " + url)


# --- Nhan dien URL -------------------------------------------------------

def test_coursera_url_classification():
    assert resolve_profile(LECTURE_URL).name == "coursera"
    assert resolve_profile("https://coursera.org/learn/abc/lecture/xy/z").name == "coursera"
    assert is_coursera_url("https://www.coursera.org/") is True
    assert is_coursera_url("https://notcoursera.org/learn/x") is False
    # Khong duoc nuot URL cua nen tang khac
    assert resolve_profile("https://www.youtube.com/watch?v=abc123").name == "youtube"


def test_coursera_profile_needs_no_cookies():
    profile = resolve_profile(LECTURE_URL)
    assert profile.cookies_required is False
    assert profile.prefix == "cs"


def test_parse_and_extract_id():
    assert parse_coursera_lecture(LECTURE_URL) == (
        "develop-generative-ai-applications-get-started",
        "qWIsr",
    )
    assert extract_coursera_id(LECTURE_URL) == (
        "develop-generative-ai-applications-get-started_qWIsr"
    )
    # URL cap khoa hoc: van cho id on dinh, nhung khong phai bai giang
    course_url = "https://www.coursera.org/learn/develop-generative-ai-applications-get-started"
    assert parse_coursera_lecture(course_url) is None
    assert extract_coursera_id(course_url) == "develop-generative-ai-applications-get-started"
    # Trang khong lien quan
    assert extract_coursera_id("https://www.coursera.org/browse") is None


def test_cache_prefix():
    assert vcache._video_id(LECTURE_URL) == (
        "cs_develop-generative-ai-applications-get-started_qWIsr"
    )


# --- Giai bai giang ------------------------------------------------------

def test_resolve_lecture_builds_full_record():
    with patch("app.coursera._get_json", side_effect=_fake_get_json):
        lec = resolve_lecture_sync(LECTURE_URL)

    assert lec.item_id == "qWIsr"
    assert lec.course_id == "COURSE-ID-22CHARS-XX"
    assert lec.title == "Course Introduction"
    assert sorted(lec.mp4_by_resolution) == ["1080p", "240p", "360p", "540p", "720p"]
    assert lec.audio_url == CDN + "/a.mp3"
    assert lec.hls_url == CDN + "/a.m3u8"
    assert lec.dash_url == CDN + "/a.mpd"


def test_relative_subtitle_paths_become_absolute():
    """API tra duong dan tuong doi; neu quen ghep base thi buoc tai phu de se
    hong va pipeline am tham roi ve Whisper."""
    with patch("app.coursera._get_json", side_effect=_fake_get_json):
        lec = resolve_lecture_sync(LECTURE_URL)
    assert lec.subtitles_vtt["en"] == (
        "https://www.coursera.org/api/subtitleAssetProxy.v1/EN-ASSET"
    )


def test_resolve_returns_none_for_non_lecture_url():
    assert resolve_lecture_sync("https://www.coursera.org/browse") is None


def test_resolve_raises_when_item_has_no_video():
    """Bai doc / quiz khong co onDemandVideos.v1 — phai bao loi ro rang."""
    def no_video(url, cookies_file=None, user_agent=None):
        if "onDemandCourseMaterials" in url:
            return MATERIALS_PAYLOAD
        return {"linked": {}}

    with patch("app.coursera._get_json", side_effect=no_video):
        with pytest.raises(CourseraError):
            resolve_lecture_sync(LECTURE_URL)


def test_resolve_raises_when_course_id_missing():
    with patch("app.coursera._get_json", return_value={"elements": []}):
        with pytest.raises(CourseraError):
            resolve_lecture_sync(LECTURE_URL)


# --- Chon ban va phu de --------------------------------------------------

def _lecture(**kw):
    base = dict(
        course_slug="c", item_id="i", course_id="cid", title="T",
        mp4_by_resolution={}, subtitles_vtt={},
    )
    base.update(kw)
    return CourseraLecture(**base)


def test_pick_mp4_respects_height_ceiling():
    lec = _lecture(mp4_by_resolution={
        "1080p": "u1080", "720p": "u720", "360p": "u360", "240p": "u240",
    })
    assert pick_mp4_url(lec, max_height=720) == "u720"
    assert pick_mp4_url(lec, max_height=1080) == "u1080"
    assert pick_mp4_url(lec, max_height=500) == "u360"


def test_pick_mp4_falls_back_to_lowest_when_all_exceed_ceiling():
    lec = _lecture(mp4_by_resolution={"1080p": "u1080", "720p": "u720"})
    assert pick_mp4_url(lec, max_height=240) == "u720"


def test_pick_mp4_none_when_no_sources():
    assert pick_mp4_url(_lecture()) is None


def test_pick_mp4_default_ceiling_is_720(monkeypatch):
    monkeypatch.delenv("COURSERA_MAX_HEIGHT", raising=False)
    lec = _lecture(mp4_by_resolution={"1080p": "u1080", "720p": "u720"})
    assert pick_mp4_url(lec) == "u720"


def test_pick_mp4_ceiling_env_override(monkeypatch):
    monkeypatch.setenv("COURSERA_MAX_HEIGHT", "1080")
    lec = _lecture(mp4_by_resolution={"1080p": "u1080", "720p": "u720"})
    assert pick_mp4_url(lec) == "u1080"


def test_pick_subtitle_exact_and_prefix_match():
    lec = _lecture(subtitles_vtt={"en": "EN", "fr": "FR"})
    assert pick_subtitle_url(lec, ["en"]) == ("en", "EN")
    # Bien the vung phai khop ve ma goc
    assert pick_subtitle_url(lec, ["en-US"]) == ("en", "EN")
    # Uu tien theo thu tu yeu cau
    assert pick_subtitle_url(lec, ["de", "fr"]) == ("fr", "FR")
    assert pick_subtitle_url(lec, ["de"]) == (None, None)
    assert pick_subtitle_url(_lecture()) == (None, None)


def test_safe_filename_stem_blocks_yt_dlp_template_chars():
    # '%' phai bi chan vi stem duoc nhet vao template `-o` cua yt-dlp
    assert "%" not in safe_filename_stem("100% Sure: A/B?")
    assert "/" not in safe_filename_stem("100% Sure: A/B?")
    assert safe_filename_stem("") == "coursera_lecture"


# --- Tai phu de ----------------------------------------------------------

VTT_BODY = b"WEBVTT\n\n1\n00:00:00.000 --> 00:00:07.860\nHello and welcome.\n"


def test_download_subtitle_writes_vtt(tmp_path):
    lec = _lecture(title="Course Introduction", item_id="qWIsr",
                   subtitles_vtt={"en": "https://x/en.vtt"})
    with patch("app.coursera._get_bytes", return_value=VTT_BODY):
        path = download_subtitle_sync(lec, str(tmp_path))
    assert path is not None
    assert os.path.basename(path) == "Course Introduction [qWIsr].en.vtt"
    with open(path, "rb") as f:
        assert f.read() == VTT_BODY


def test_download_subtitle_rejects_body_without_cues(tmp_path):
    """Trang loi HTML tra ve 200 khong duoc nham la phu de hop le — phai tra
    None de pipeline roi ve Whisper thay vi dung file rac."""
    lec = _lecture(subtitles_vtt={"en": "https://x/en.vtt"})
    with patch("app.coursera._get_bytes", return_value=b"<html>Not found</html>"):
        assert download_subtitle_sync(lec, str(tmp_path)) is None


def test_download_subtitle_none_when_language_absent(tmp_path):
    lec = _lecture(subtitles_vtt={"fr": "https://x/fr.vtt"})
    assert download_subtitle_sync(lec, str(tmp_path), langs=["en"]) is None


def test_parsed_vtt_is_consumable_by_pipeline(tmp_path):
    """Phu de Coursera phai doc duoc bang chinh parser cua pipeline."""
    from app.dub_helpers import parse_subtitle_file

    lec = _lecture(subtitles_vtt={"en": "https://x/en.vtt"})
    with patch("app.coursera._get_bytes", return_value=VTT_BODY):
        path = download_subtitle_sync(lec, str(tmp_path))
    segs = parse_subtitle_file(path)
    assert len(segs) == 1
    assert segs[0]["start"] == 0.0
    assert round(segs[0]["end"], 2) == 7.86
    assert "Hello and welcome" in segs[0]["text"]


# --- Loi mang thoang qua (2026-10-12) ----------------------------------------
# Mot job live sync bai "Bob Metcalfe" roi vao "Khong tai duoc phu de tu dong"
# sau 10s, trong khi cung URL do goi lai ngay sau van tra phu de binh thuong.
# _get_bytes phai thu lai loi tam thoi thay vi de 1 lan hong day job sang
# Whisper/bang chon phu de.

import io
import urllib.error

from app import coursera as coursera_mod


class _FakeResp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class _FlakyOpener:
    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.calls = 0

    def open(self, req, timeout=None):
        self.calls += 1
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return _FakeResp(outcome)


def _http_error(code):
    return urllib.error.HTTPError("https://x", code, "err", {}, io.BytesIO(b"busy"))


@pytest.mark.parametrize(
    "transient",
    [
        urllib.error.URLError("connection reset"),
        TimeoutError("timed out"),
        ConnectionResetError("reset by peer"),
        _http_error(503),
        _http_error(429),
    ],
)
def test_get_bytes_retries_transient_failure(transient):
    opener = _FlakyOpener([transient, b"WEBVTT ok"])
    with patch("app.coursera._build_opener", return_value=opener), \
         patch("app.coursera._sleep") as fake_sleep:
        assert coursera_mod._get_bytes("https://x") == b"WEBVTT ok"
    assert opener.calls == 2
    assert fake_sleep.called


def test_get_bytes_does_not_retry_permanent_http_error():
    opener = _FlakyOpener([_http_error(404), b"never"])
    with patch("app.coursera._build_opener", return_value=opener), \
         patch("app.coursera._sleep"):
        with pytest.raises(CourseraError, match="404"):
            coursera_mod._get_bytes("https://x")
    assert opener.calls == 1


def test_get_bytes_gives_up_after_retry_budget_as_coursera_error():
    opener = _FlakyOpener([TimeoutError("t")] * 10)
    with patch("app.coursera._build_opener", return_value=opener), \
         patch("app.coursera._sleep"):
        with pytest.raises(CourseraError):
            coursera_mod._get_bytes("https://x")
    assert opener.calls == coursera_mod._MAX_ATTEMPTS
