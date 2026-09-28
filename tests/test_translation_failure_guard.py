"""Dịch hỏng hoàn toàn không được biến thành một video câm "đã xong".

Sự cố thật (2026-09-27): key AI hết hạn + Google Translate trả TooManyRequests
→ mọi bản dịch rỗng, job vẫn báo done với 0 câu được đọc, và bản dịch rỗng
bị lưu vào cache nên mọi lần chạy sau của video đó cũng câm.
"""
import json

import pytest

from app import ai_director as _ai_director
from app import cache as _vcache
from app import live_sync as _live_sync
from app.main import Job, TranslationUnavailableError, acquire_guarded_translations

SEGMENTS = [
    {"start": 0.0, "end": 2.0, "text": "Hello"},
    {"start": 2.0, "end": 4.0, "text": "World"},
]


def _job() -> Job:
    job = Job(job_id="guard_job", url="https://www.youtube.com/watch?v=guardTest01")
    job.use_cache = True
    job.progress = 50
    job.metrics = {}
    return job


@pytest.fixture
def translation_env(monkeypatch):
    saved = []

    async def passthrough_guard(segs, trans, mode, target_rate=4.8, run_judge=True):
        return list(trans)

    monkeypatch.setattr(_ai_director, "guard_and_refine_translations", passthrough_guard)
    monkeypatch.setattr(_ai_director, "find_translation_quality_issues", lambda *a, **k: [])
    monkeypatch.setattr(_vcache, "get_cached_translations", lambda *a: None)
    monkeypatch.setattr(_vcache, "save_translations_cache", lambda *a: saved.append(a))
    return saved


def _set_ai_result(monkeypatch, result):
    async def fake_ai(segs, mode, run_dir=None):
        return result

    monkeypatch.setattr(_ai_director, "translate_segments_ai", fake_ai)


@pytest.mark.asyncio
async def test_all_blank_translations_fail_the_job_with_a_clear_reason(monkeypatch, translation_env):
    _set_ai_result(monkeypatch, None)

    async def google_blocked(segs, mode):
        return ["", ""]

    monkeypatch.setattr("app.main._translate_google_fallback", google_blocked)

    with pytest.raises(TranslationUnavailableError) as excinfo:
        await acquire_guarded_translations(_job(), SEGMENTS, "default", ai_mode=True)

    assert "Không dịch được" in str(excinfo.value)
    assert translation_env == []  # không lưu cache rỗng


@pytest.mark.asyncio
async def test_partial_blanks_still_dub_but_are_not_cached(monkeypatch, translation_env):
    _set_ai_result(monkeypatch, ["Xin chào", ""])

    result = await acquire_guarded_translations(_job(), SEGMENTS, "default", ai_mode=True)

    assert result == ["Xin chào", ""]
    assert translation_env == []


@pytest.mark.asyncio
async def test_complete_translations_are_cached(monkeypatch, translation_env):
    _set_ai_result(monkeypatch, ["Xin chào", "Thế giới"])

    result = await acquire_guarded_translations(_job(), SEGMENTS, "default", ai_mode=True)

    assert result == ["Xin chào", "Thế giới"]
    assert len(translation_env) == 1


def test_all_blank_translation_cache_is_ignored(tmp_path):
    url = "https://www.youtube.com/watch?v=blankCache01"
    _vcache.save_translations_cache(url, "default", ["", "  "], str(tmp_path))

    assert _vcache.get_cached_translations(url, "default", str(tmp_path)) is None


def test_non_blank_translation_cache_is_returned(tmp_path):
    url = "https://www.youtube.com/watch?v=goodCache01"
    _vcache.save_translations_cache(url, "default", ["Xin chào", ""], str(tmp_path))

    assert _vcache.get_cached_translations(url, "default", str(tmp_path)) == ["Xin chào", ""]


def _write_manifest(output_dir, url, settings, translations):
    key = _live_sync.build_settings_key(url, settings, source="youtube")
    art = _live_sync.artifact_dir(output_dir, key.sync_id)
    art.mkdir(parents=True, exist_ok=True)
    (art / "audio.mp3").write_bytes(b"ID3")
    manifest = {
        "sync_id": key.sync_id,
        "audio_filename": "audio.mp3",
        "segments": [
            {"start": i, "end": i + 1, "text": "x", "translation": t, "ready": True}
            for i, t in enumerate(translations)
        ],
    }
    (art / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return key.sync_id


def test_silent_live_sync_manifest_is_not_a_cache_hit(tmp_path):
    url = "https://www.youtube.com/watch?v=silentMan01"
    settings = {"translation_mode": "ai_auto"}
    _write_manifest(tmp_path, url, settings, ["", ""])

    assert _live_sync.get_cached_manifest(tmp_path, url, settings, source="youtube") is None


def test_voiced_live_sync_manifest_is_a_cache_hit(tmp_path):
    url = "https://www.youtube.com/watch?v=voicedMan01"
    settings = {"translation_mode": "ai_auto"}
    sync_id = _write_manifest(tmp_path, url, settings, ["Xin chào", ""])

    cached = _live_sync.get_cached_manifest(tmp_path, url, settings, source="youtube")

    assert cached is not None and cached["sync_id"] == sync_id


def _live_job(job_id, url, status):
    job = Job(job_id=job_id, url=url, output_mode="live_sync", auto_translate=True)
    job.status = status
    return job


def test_complete_cached_manifest_is_reused(monkeypatch):
    from app import main

    job = _live_job("me", "https://www.youtube.com/watch?v=zombieA", "downloading")
    monkeypatch.setattr(main, "jobs", {"me": job})
    assert main._usable_live_sync_cache(job, {"segments_total": 5, "segments_ready": 5}) is True


def test_half_built_manifest_from_a_dead_job_is_rebuilt(monkeypatch):
    """Server khởi động lại giữa chừng → manifest dở dang. Trước đây nó được
    coi là cache hit: job báo "xong" ngay mà nửa sau video không có tiếng."""
    from app import main

    job = _live_job("me", "https://www.youtube.com/watch?v=zombieB", "downloading")
    monkeypatch.setattr(main, "jobs", {"me": job})
    assert main._usable_live_sync_cache(job, {"segments_total": 5, "segments_ready": 2}) is False


def test_half_built_manifest_of_a_running_job_is_not_rebuilt_twice(monkeypatch):
    from app import main

    url = "https://www.youtube.com/watch?v=zombieC"
    running = _live_job("other", url, "translating")
    job = _live_job("me", url, "downloading")
    monkeypatch.setattr(main, "jobs", {"other": running, "me": job})
    assert main._usable_live_sync_cache(job, {"segments_total": 5, "segments_ready": 2}) is True
