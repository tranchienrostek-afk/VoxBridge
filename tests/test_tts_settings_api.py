"""Tests for GET/POST /api/tts-settings — the UI toggle for VieNeu worker count."""

from fastapi.testclient import TestClient

from app import main


client = TestClient(main.app)


def test_get_tts_settings_returns_expected_fields(monkeypatch):
    # Shared-sessions off so effective_workers falls through to the plain
    # physical-engine count (_vieneu_worker_count) — the shared-session
    # virtual-worker reporting path is covered separately below.
    monkeypatch.setenv("VIENEU_SHARED_SESSIONS", "0")
    monkeypatch.setattr("app.dub_helpers.max_safe_vieneu_workers", lambda: 2)
    monkeypatch.setattr("app.dub_helpers.load_tts_worker_setting", lambda: None)
    monkeypatch.setattr("app.dub_helpers._vieneu_worker_count", lambda: 1)
    monkeypatch.setattr("app.dub_helpers.is_vieneu_pool_built", lambda: False)
    monkeypatch.delenv("VIENEU_WORKERS", raising=False)

    resp = client.get("/api/tts-settings")

    assert resp.status_code == 200
    data = resp.json()
    assert data["saved_workers"] is None
    assert data["effective_workers"] == 1
    assert data["max_safe_workers"] == 2
    assert data["options"] == [1, 2]
    assert data["pool_built"] is False
    assert data["env_override_active"] is False


def test_get_tts_settings_reports_virtual_workers_when_shared_sessions_active(monkeypatch):
    # Default config (shared-sessions on, thread pool) — effective_workers
    # must reflect the virtual-worker count, not the old physical-engine
    # count, or the UI shows a stale number (the bug this test guards).
    monkeypatch.setenv("VIENEU_SHARED_SESSIONS", "1")
    monkeypatch.delenv("VIENEU_POOL", raising=False)
    monkeypatch.setattr("app.dub_helpers.max_safe_vieneu_workers", lambda: 6)
    monkeypatch.setattr("app.dub_helpers.load_tts_worker_setting", lambda: None)
    monkeypatch.setattr("app.dub_helpers._vieneu_virtual_worker_count", lambda: 6)
    monkeypatch.setattr("app.dub_helpers.is_vieneu_pool_built", lambda: False)
    monkeypatch.delenv("VIENEU_WORKERS", raising=False)

    resp = client.get("/api/tts-settings")

    assert resp.status_code == 200
    assert resp.json()["effective_workers"] == 6


def test_get_tts_settings_flags_env_override(monkeypatch):
    monkeypatch.setenv("VIENEU_SHARED_SESSIONS", "0")
    monkeypatch.setattr("app.dub_helpers.max_safe_vieneu_workers", lambda: 2)
    monkeypatch.setattr("app.dub_helpers.load_tts_worker_setting", lambda: None)
    monkeypatch.setattr("app.dub_helpers._vieneu_worker_count", lambda: 3)
    monkeypatch.setattr("app.dub_helpers.is_vieneu_pool_built", lambda: True)
    monkeypatch.setenv("VIENEU_WORKERS", "3")

    resp = client.get("/api/tts-settings")

    assert resp.json()["env_override_active"] is True


def test_post_tts_settings_saves_valid_value(monkeypatch):
    saved = []
    monkeypatch.setattr("app.dub_helpers.max_safe_vieneu_workers", lambda: 2)
    monkeypatch.setattr("app.dub_helpers.save_tts_worker_setting", lambda n: saved.append(n))
    monkeypatch.setattr("app.dub_helpers.is_vieneu_pool_built", lambda: False)

    resp = client.post("/api/tts-settings", data={"workers": "2"})

    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is True
    assert data["saved_workers"] == 2
    assert data["applies_immediately"] is True
    assert saved == [2]


def test_post_tts_settings_reports_restart_needed_when_pool_already_built(monkeypatch):
    monkeypatch.setattr("app.dub_helpers.max_safe_vieneu_workers", lambda: 2)
    monkeypatch.setattr("app.dub_helpers.save_tts_worker_setting", lambda n: None)
    monkeypatch.setattr("app.dub_helpers.is_vieneu_pool_built", lambda: True)

    resp = client.post("/api/tts-settings", data={"workers": 1})

    assert resp.json()["applies_immediately"] is False


def test_post_tts_settings_rejects_value_above_ram_ceiling(monkeypatch):
    monkeypatch.setattr("app.dub_helpers.max_safe_vieneu_workers", lambda: 1)

    resp = client.post("/api/tts-settings", data={"workers": "3"})

    assert resp.status_code == 400
    assert "1" in resp.json()["detail"]


def test_post_tts_settings_rejects_zero_or_negative(monkeypatch):
    monkeypatch.setattr("app.dub_helpers.max_safe_vieneu_workers", lambda: 2)

    resp = client.post("/api/tts-settings", data={"workers": "0"})

    assert resp.status_code == 400


def test_get_tts_settings_returns_onnx_threads(monkeypatch):
    monkeypatch.setenv("VIENEU_SHARED_SESSIONS", "1")
    monkeypatch.setattr("app.dub_helpers.max_safe_vieneu_workers", lambda: 6)
    monkeypatch.setattr("app.dub_helpers.load_tts_worker_setting", lambda: None)
    monkeypatch.setattr("app.dub_helpers.load_tts_onnx_threads_setting", lambda: 2)
    monkeypatch.setattr("app.dub_helpers.vieneu_effective_workers", lambda: 6)
    monkeypatch.setattr("app.dub_helpers._vieneu_engine_threads", lambda: 2)
    monkeypatch.setattr("app.dub_helpers.is_vieneu_pool_built", lambda: False)
    monkeypatch.delenv("VIENEU_WORKERS", raising=False)
    monkeypatch.delenv("VIENEU_ONNX_THREADS", raising=False)

    resp = client.get("/api/tts-settings")
    assert resp.status_code == 200
    data = resp.json()
    assert data["saved_onnx_threads"] == 2
    assert data["effective_onnx_threads"] == 2
    assert data["env_onnx_threads_override_active"] is False
    assert data["onnx_threads_options"] == [1, 2, 3, 4]


def test_post_tts_settings_saves_onnx_threads(monkeypatch):
    saved_threads = []
    monkeypatch.setattr("app.dub_helpers.save_tts_onnx_threads_setting", lambda n: saved_threads.append(n))
    monkeypatch.setattr("app.dub_helpers.is_vieneu_pool_built", lambda: False)

    resp = client.post("/api/tts-settings", data={"onnx_threads": "3"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is True
    assert data["saved_onnx_threads"] == 3
    assert saved_threads == [3]


def test_post_tts_settings_rejects_invalid_onnx_threads(monkeypatch):
    resp = client.post("/api/tts-settings", data={"onnx_threads": "0"})
    assert resp.status_code == 400

    resp = client.post("/api/tts-settings", data={"onnx_threads": "17"})
    assert resp.status_code == 400

