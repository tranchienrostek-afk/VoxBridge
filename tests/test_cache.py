"""Tests for app/cache.py — video / segments / translations checkpoint cache."""
import json
import os

import pytest

from app import cache as _c


# ── _video_id ─────────────────────────────────────────────────────────────────

def test_video_id_youtube_v_param():
    uid = _c._video_id("https://www.youtube.com/watch?v=sL5hPovH1vU")
    assert uid == "yt_sL5hPovH1vU"


def test_video_id_youtu_be():
    uid = _c._video_id("https://youtu.be/sL5hPovH1vU")
    assert uid == "yt_sL5hPovH1vU"


def test_video_id_udemy():
    uid = _c._video_id("https://fpt.udemy.com/course/x/learn/lecture/71942465")
    assert uid == "ud_71942465"


def test_video_id_unknown_url_is_stable():
    uid1 = _c._video_id("https://example.com/video/abc")
    uid2 = _c._video_id("https://example.com/video/abc")
    assert uid1 == uid2
    assert uid1.startswith("h_")


# ── Video cache ───────────────────────────────────────────────────────────────

def test_video_cache_miss_returns_none(tmp_path):
    assert _c.get_cached_video("https://youtube.com/watch?v=TESTID", str(tmp_path)) is None


def test_video_cache_roundtrip(tmp_path):
    mp4 = tmp_path / "video.mp4"
    mp4.write_bytes(b"x" * 20_000)

    url = "https://youtube.com/watch?v=TESTID1"
    _c.save_video_cache(url, str(mp4), str(tmp_path))
    result = _c.get_cached_video(url, str(tmp_path))
    assert result == str(mp4.resolve())


def test_video_cache_miss_when_file_deleted(tmp_path):
    mp4 = tmp_path / "gone.mp4"
    mp4.write_bytes(b"x" * 20_000)
    url = "https://youtube.com/watch?v=GONE99"
    _c.save_video_cache(url, str(mp4), str(tmp_path))
    mp4.unlink()
    assert _c.get_cached_video(url, str(tmp_path)) is None


def test_video_cache_miss_when_file_too_small(tmp_path):
    mp4 = tmp_path / "tiny.mp4"
    mp4.write_bytes(b"x" * 5)  # < 10_000 bytes threshold
    url = "https://youtube.com/watch?v=TINY11"
    _c.save_video_cache(url, str(mp4), str(tmp_path))
    assert _c.get_cached_video(url, str(tmp_path)) is None


# ── Segments cache ────────────────────────────────────────────────────────────

SAMPLE_SEGS = [
    {"start": 0.0, "end": 3.5, "text": "Hello world"},
    {"start": 4.0, "end": 6.0, "text": "Second line"},
]


def test_segments_cache_miss_returns_none(tmp_path):
    assert _c.get_cached_segments("https://youtube.com/watch?v=NOSEG", str(tmp_path)) is None


def test_segments_cache_roundtrip(tmp_path):
    url = "https://youtube.com/watch?v=SEGS01"
    _c.save_segments_cache(url, SAMPLE_SEGS, str(tmp_path))
    result = _c.get_cached_segments(url, str(tmp_path))
    assert result == SAMPLE_SEGS


def test_segments_cache_file_exists_on_disk(tmp_path):
    url = "https://youtu.be/SEGS02"
    _c.save_segments_cache(url, SAMPLE_SEGS, str(tmp_path))
    seg_dir = tmp_path / "_cache" / "segments"
    files = list(seg_dir.glob("yt_SEGS02.json"))
    assert files, "Segments file should be written to disk"
    loaded = json.loads(files[0].read_text(encoding="utf-8"))
    assert loaded == SAMPLE_SEGS


# ── Translations cache ────────────────────────────────────────────────────────

SAMPLE_TRANS = ["Xin chào thế giới", "Dòng thứ hai"]


def test_translations_cache_miss_returns_none(tmp_path):
    assert _c.get_cached_translations(
        "https://youtube.com/watch?v=NOTRANS", "default", str(tmp_path)
    ) is None


def test_translations_cache_roundtrip(tmp_path):
    url = "https://youtube.com/watch?v=TRANS01"
    _c.save_translations_cache(url, "coding", SAMPLE_TRANS, str(tmp_path))
    result = _c.get_cached_translations(url, "coding", str(tmp_path))
    assert result == SAMPLE_TRANS


def test_translations_cache_isolated_by_content_mode(tmp_path):
    url = "https://youtube.com/watch?v=TRANS02"
    _c.save_translations_cache(url, "default", ["def trans"], str(tmp_path))
    _c.save_translations_cache(url, "coding", ["coding trans"], str(tmp_path))

    assert _c.get_cached_translations(url, "default", str(tmp_path)) == ["def trans"]
    assert _c.get_cached_translations(url, "coding", str(tmp_path)) == ["coding trans"]


def test_translations_cache_different_urls_isolated(tmp_path):
    url_a = "https://youtube.com/watch?v=TRANSA"
    url_b = "https://youtube.com/watch?v=TRANSB"
    _c.save_translations_cache(url_a, "default", ["a"], str(tmp_path))
    _c.save_translations_cache(url_b, "default", ["b"], str(tmp_path))

    assert _c.get_cached_translations(url_a, "default", str(tmp_path)) == ["a"]
    assert _c.get_cached_translations(url_b, "default", str(tmp_path)) == ["b"]


# ── Index persistence ─────────────────────────────────────────────────────────

def test_index_file_is_valid_json(tmp_path):
    url = "https://youtube.com/watch?v=IDXTEST"
    mp4 = tmp_path / "v.mp4"
    mp4.write_bytes(b"x" * 20_000)
    _c.save_video_cache(url, str(mp4), str(tmp_path))
    _c.save_segments_cache(url, SAMPLE_SEGS, str(tmp_path))
    _c.save_translations_cache(url, "default", SAMPLE_TRANS, str(tmp_path))

    idx_path = tmp_path / "_cache" / "index.json"
    assert idx_path.exists()
    idx = json.loads(idx_path.read_text(encoding="utf-8"))
    entry = idx.get("yt_IDXTEST", {})
    assert "video" in entry
    assert "segments" in entry
    assert "trans_default" in entry
