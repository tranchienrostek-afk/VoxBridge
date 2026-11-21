"""GET /api/live-sync/artifacts duyet MOI thu muc live_sync (759 ban, 115 MB
manifest ngay 2026-11-21) va tung chiem event loop 22-30s moi lan goi. Cac test
nay khoa lai: manifest chi parse lai khi file doi, phan "song" (audio con hay
mat, mtime) van doc tu dia moi lan, va route khong chay tren event loop."""
import inspect
import json
import os
import shutil

import pytest

from app import live_sync, main
from app import routes_live_sync_artifacts as routes


SYNC_COMPLETE = "yt_full_aaaaaaaaaaaaaaaa"
SYNC_PARTIAL = "yt_half_bbbbbbbbbbbbbbbb"
SYNC_CORRUPT = "yt_bad_cccccccccccccccc"
SYNC_NO_MANIFEST = "yt_empty_dddddddddddddddd"

VALID_KEYS = [
    "sync_id", "health", "source_url", "lecture_id", "segments_ready",
    "segments_total", "translated_cues", "percent", "duration_seconds",
    "audio_exists", "audio_bytes", "created_at", "mtime",
]
CORRUPT_KEYS = [
    "sync_id", "health", "source_url", "segments_ready", "segments_total",
    "percent", "duration_seconds", "audio_exists", "audio_bytes", "created_at",
    "mtime",
]


def _write(out, sync_id, *, total, ready, corrupt=False):
    art = live_sync.artifact_dir(out, sync_id)
    art.mkdir(parents=True, exist_ok=True)
    if corrupt:
        (art / "manifest.json").write_text('{"segments": [{"end":', encoding="utf-8")
        return art
    manifest = {
        "sync_id": sync_id,
        "source_url": f"https://www.youtube.com/watch?v={sync_id}",
        "lecture_id": sync_id,
        "audio_filename": "audio_000001.mp3",
        "segments_total": total,
        "segments_ready": ready,
        "duration_seconds": 100.0,
        "created_at": "2026-11-21T10:00:00",
        "segments": [{"ready": i < ready, "translation": f"cau {i}"} for i in range(total)],
    }
    (art / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    (art / "audio_000001.mp3").write_bytes(b"x" * 2048)
    return art


@pytest.fixture
def out(monkeypatch, tmp_path):
    path = str(tmp_path / "output")
    monkeypatch.setattr(main, "OUTPUT_DIR", path)
    _write(path, SYNC_COMPLETE, total=4, ready=4)
    _write(path, SYNC_PARTIAL, total=10, ready=3)
    _write(path, SYNC_CORRUPT, total=0, ready=0, corrupt=True)
    return path


@pytest.fixture
def parses(monkeypatch):
    calls = []
    original = routes._read_manifest_lenient

    def counting(path):
        calls.append(path.parent.name)
        return original(path)

    monkeypatch.setattr(routes, "_read_manifest_lenient", counting)
    return calls


def _list():
    return routes.list_live_sync_artifacts(only_broken=False)


def _by_id(body):
    return {a["sync_id"]: a for a in body["artifacts"]}


def test_second_call_with_unchanged_files_parses_no_manifest(out, parses):
    first = _list()
    parses.clear()

    second = _list()

    assert parses == []
    assert second == first


def test_touching_one_manifest_reparses_only_that_one(out, parses):
    _list()
    parses.clear()
    manifest_path = live_sync.artifact_dir(out, SYNC_PARTIAL) / "manifest.json"
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    data["segments_ready"] = 7
    manifest_path.write_text(json.dumps(data), encoding="utf-8")
    os.utime(manifest_path, ns=(1_900_000_000_000_000_000, 1_900_000_000_000_000_000))

    body = _list()

    assert parses == [SYNC_PARTIAL]
    item = _by_id(body)[SYNC_PARTIAL]
    assert item["segments_ready"] == 7
    assert item["mtime"] == 1_900_000_000


def test_deleted_audio_flips_health_without_reparse(out, parses):
    assert _by_id(_list())[SYNC_COMPLETE]["health"] == "complete"
    parses.clear()
    (live_sync.artifact_dir(out, SYNC_COMPLETE) / "audio_000001.mp3").unlink()

    item = _by_id(_list())[SYNC_COMPLETE]

    assert parses == []
    assert item["audio_exists"] is False
    assert item["audio_bytes"] == 0
    assert item["health"] == "incomplete"


def test_removed_folder_leaves_result_and_cache(out):
    _list()
    removed = live_sync.artifact_dir(out, SYNC_PARTIAL)
    shutil.rmtree(removed)

    body = _list()

    assert SYNC_PARTIAL not in _by_id(body)
    assert str(removed) not in routes._FACTS_CACHE

    # Cung sync_id duoc tao lai voi noi dung khac: phai thay noi dung MOI.
    _write(out, SYNC_PARTIAL, total=20, ready=5)
    assert _by_id(_list())[SYNC_PARTIAL]["segments_total"] == 20


@pytest.mark.parametrize("route", [
    routes.list_live_sync_artifacts,
    routes.live_sync_resume_plan,
    routes.delete_live_sync_artifact,
])
def test_disk_bound_routes_run_off_the_event_loop(route):
    assert not inspect.iscoroutinefunction(route)


def test_response_shape_is_unchanged(out):
    live_sync.artifact_dir(out, SYNC_NO_MANIFEST).mkdir(parents=True)

    body = _list()

    assert list(body) == ["artifacts", "total_broken", "reclaimable_bytes"]
    items = _by_id(body)
    assert list(items[SYNC_COMPLETE]) == VALID_KEYS
    assert list(items[SYNC_PARTIAL]) == VALID_KEYS
    assert list(items[SYNC_CORRUPT]) == CORRUPT_KEYS
    assert list(items[SYNC_NO_MANIFEST]) == CORRUPT_KEYS
    assert items[SYNC_COMPLETE]["health"] == "complete"
    assert items[SYNC_PARTIAL]["health"] == "incomplete"
    assert items[SYNC_PARTIAL]["percent"] == 30
    assert items[SYNC_PARTIAL]["translated_cues"] == 10
    assert items[SYNC_CORRUPT]["health"] == "corrupt"
    assert items[SYNC_NO_MANIFEST]["health"] == "corrupt"
    assert items[SYNC_NO_MANIFEST]["mtime"] == 0.0
    assert body["total_broken"] == 3
    assert body["reclaimable_bytes"] == 2048


def test_only_broken_default_hides_complete(out):
    body = routes.list_live_sync_artifacts()
    assert SYNC_COMPLETE not in _by_id(body)
    assert set(_by_id(body)) == {SYNC_PARTIAL, SYNC_CORRUPT}
