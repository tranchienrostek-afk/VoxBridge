import json

from fastapi.testclient import TestClient

from app import dubbing, main


client = TestClient(main.app)


def _write_manifest(output_dir, sync_id, segments):
    from app import live_sync

    sync_dir = output_dir / "live_sync" / sync_id
    sync_dir.mkdir(parents=True)
    (sync_dir / "audio.mp3").write_bytes(b"audio")
    manifest = {
        "sync_id": sync_id,
        "lecture_id": "1",
        "audio_filename": "audio.mp3",
        "segments": segments,
        "segments_total": len(segments),
        "segments_ready": sum(1 for s in segments if s.get("ready")),
    }
    (sync_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")


def test_prioritize_reports_ready_when_target_segment_already_done(monkeypatch, tmp_path):
    output_dir = tmp_path / "output"
    monkeypatch.setattr(main, "OUTPUT_DIR", str(output_dir))
    _write_manifest(output_dir, "yt_1_abc", [
        {"start": 0.0, "end": 10.0, "text": "a", "ready": True},
        {"start": 10.0, "end": 20.0, "text": "b", "ready": True},
    ])

    response = client.post("/api/live-sync/yt_1_abc/prioritize", json={"time_seconds": 5.0})
    assert response.status_code == 200
    body = response.json()
    assert body["segment_ready"] is True
    assert body["target_indices"] == [0, 1]  # segment 1 falls within the 90s lookahead


def test_prioritize_bumps_scheduler_when_target_not_ready(monkeypatch, tmp_path):
    output_dir = tmp_path / "output"
    monkeypatch.setattr(main, "OUTPUT_DIR", str(output_dir))
    _write_manifest(output_dir, "yt_2_abc", [
        {"start": 0.0, "end": 10.0, "text": "a", "ready": True},
        {"start": 200.0, "end": 210.0, "text": "b", "ready": False},
    ])

    sched = dubbing.TTSScheduler([1])  # segment 0 already done, only 1 is pending
    dubbing.register_scheduler("yt_2_abc", sched)
    try:
        response = client.post("/api/live-sync/yt_2_abc/prioritize", json={"time_seconds": 200.0})
        assert response.status_code == 200
        body = response.json()
        assert body["segment_ready"] is False
        assert 1 in body["bumped_indices"]
        assert sched._pending[0] == 1
    finally:
        dubbing.unregister_scheduler("yt_2_abc")


def test_prioritize_no_scheduler_running_still_returns_readiness(monkeypatch, tmp_path):
    output_dir = tmp_path / "output"
    monkeypatch.setattr(main, "OUTPUT_DIR", str(output_dir))
    _write_manifest(output_dir, "yt_3_abc", [
        {"start": 0.0, "end": 10.0, "text": "a", "ready": False},
    ])

    # No scheduler registered for yt_3_abc (job already finished or crashed) — must not error.
    response = client.post("/api/live-sync/yt_3_abc/prioritize", json={"time_seconds": 5.0})
    assert response.status_code == 200
    body = response.json()
    assert body["segment_ready"] is False
    assert body["bumped_indices"] == []


def test_prioritize_404_for_unknown_sync_id(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "OUTPUT_DIR", str(tmp_path / "output"))
    response = client.post("/api/live-sync/does-not-exist/prioritize", json={"time_seconds": 5.0})
    assert response.status_code == 404


def test_prioritize_400_for_missing_time_seconds(monkeypatch, tmp_path):
    output_dir = tmp_path / "output"
    monkeypatch.setattr(main, "OUTPUT_DIR", str(output_dir))
    _write_manifest(output_dir, "yt_4_abc", [{"start": 0.0, "end": 10.0, "text": "a", "ready": True}])

    response = client.post("/api/live-sync/yt_4_abc/prioritize", json={})
    assert response.status_code == 400
