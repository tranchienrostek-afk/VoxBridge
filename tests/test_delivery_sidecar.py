"""Delivery sidecar: read-only manifest/audio serving from disk artifacts.

The sidecar exists because the main server shares its process with TTS and
its event loop stalls for seconds-to-a-minute per request under synthesis
load — these tests pin the sidecar's contract: it serves exactly what the
main server's live-sync endpoints serve, purely from files on disk, and its
resolve honors the cross-process active-stream marks.
"""
import importlib
import json

from fastapi.testclient import TestClient

from app import live_sync


def _make_artifact(output_dir, sync_id, *, ready=1, total=1, lecture_id="abc123XYZ"):
    sync_dir = output_dir / "live_sync" / sync_id
    sync_dir.mkdir(parents=True, exist_ok=True)
    (sync_dir / "audio.mp3").write_bytes(b"audio-bytes")
    manifest = {
        "sync_id": sync_id,
        "lecture_id": lecture_id,
        "settings_hash": sync_id.rsplit("_", 1)[-1],
        "audio_filename": "audio.mp3",
        "source_url": f"https://www.youtube.com/watch?v={lecture_id}",
        "segments": [],
        "segments_ready": ready,
        "segments_total": total,
    }
    live_sync.save_manifest(str(output_dir), manifest)
    return manifest


def _sidecar_client(monkeypatch, tmp_path):
    output_dir = tmp_path / "output"
    monkeypatch.setenv("OUTPUT_DIR", str(output_dir))
    from app import delivery_sidecar
    importlib.reload(delivery_sidecar)
    return TestClient(delivery_sidecar.app), output_dir


def test_sidecar_serves_manifest_and_audio_from_disk(monkeypatch, tmp_path):
    client, output_dir = _sidecar_client(monkeypatch, tmp_path)
    _make_artifact(output_dir, "yt_abc123XYZ_full")

    health = client.get("/healthz")
    assert health.status_code == 200 and health.json()["ok"] is True

    manifest = client.get("/api/live-sync/yt_abc123XYZ_full/manifest")
    assert manifest.status_code == 200
    body = manifest.json()
    assert body["sync_id"] == "yt_abc123XYZ_full"
    assert body["audio_url"] == "/api/live-sync/yt_abc123XYZ_full/audio"
    assert "audio_path" not in body  # filesystem paths never leak

    audio = client.get("/api/live-sync/yt_abc123XYZ_full/audio")
    assert audio.status_code == 200
    assert audio.content == b"audio-bytes"
    assert "no-store" in audio.headers.get("cache-control", "")


def test_sidecar_resolve_prefers_active_stream_via_marks_file(monkeypatch, tmp_path):
    """The sidecar can't see the main process's in-memory scheduler registry —
    it must honor the active_streams.json marks instead, so a job streaming
    RIGHT NOW outranks an older complete build."""
    client, output_dir = _sidecar_client(monkeypatch, tmp_path)
    _make_artifact(output_dir, "yt_abc123XYZ_full", ready=10, total=10)
    _make_artifact(output_dir, "yt_abc123XYZ_live", ready=1, total=10)
    live_sync.mark_stream_active(str(output_dir), "yt_abc123XYZ_live")

    resolved = client.get(
        "/api/live-sync/resolve",
        params={"url": "https://www.youtube.com/watch?v=abc123XYZ"},
    )
    assert resolved.status_code == 200
    assert resolved.json()["sync_id"] == "yt_abc123XYZ_live"

    # Once the mark is cleared (job finished/cancelled), the complete build
    # outranks the leftover incomplete one again.
    live_sync.mark_stream_inactive(str(output_dir), "yt_abc123XYZ_live")
    resolved = client.get(
        "/api/live-sync/resolve",
        params={"url": "https://www.youtube.com/watch?v=abc123XYZ"},
    )
    assert resolved.json()["sync_id"] == "yt_abc123XYZ_full"


def test_active_stream_marks_expire(monkeypatch, tmp_path):
    output_dir = tmp_path / "output"
    live_sync.mark_stream_active(str(output_dir), "yt_x_1")
    assert live_sync.load_active_stream_ids(str(output_dir)) == {"yt_x_1"}
    # A mark left behind by a crashed server must go stale.
    path = live_sync._active_streams_path(str(output_dir))
    data = json.loads(path.read_text(encoding="utf-8"))
    data["yt_x_1"] -= 10_000
    path.write_text(json.dumps(data), encoding="utf-8")
    assert live_sync.load_active_stream_ids(str(output_dir)) == set()


def test_sidecar_resolve_404_for_unknown_video(monkeypatch, tmp_path):
    client, _ = _sidecar_client(monkeypatch, tmp_path)
    resolved = client.get(
        "/api/live-sync/resolve",
        params={"url": "https://www.youtube.com/watch?v=doesNotExist1"},
    )
    assert resolved.status_code == 404
