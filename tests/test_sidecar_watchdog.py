"""Delivery sidecar: dung lai sidecar con song, ghi stderr ra file, watchdog bat lai khi chet.

Hoi quy that (2026-10-17): sau vai lan tat cung server, cong 8898 khong con ai
nghe; stderr cua sidecar di vao DEVNULL nen khong biet vi sao, va extension roi
ve cong chinh dang bi TTS lam tre ~7s.
"""
import asyncio

from app import main


def test_sidecar_alive_false_when_nothing_listens(monkeypatch):
    monkeypatch.setattr(main, "LIVE_SYNC_SIDECAR_PORT", 1)  # cong khong ai nghe
    assert main._sidecar_alive(timeout=0.2) is False


def test_spawn_adopts_running_sidecar(monkeypatch):
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.setattr(main, "_sidecar_alive", lambda timeout=1.0: True)
    spawned = []
    monkeypatch.setattr(main.subprocess, "Popen", lambda *a, **k: spawned.append(a))
    main._spawn_delivery_sidecar()
    assert spawned == []


def test_spawn_logs_stderr_to_file(monkeypatch, tmp_path):
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(main, "_sidecar_alive", lambda timeout=1.0: False)
    seen = {}

    class FakeProc:
        def poll(self):
            return None

    def fake_popen(cmd, **kwargs):
        seen.update(kwargs)
        return FakeProc()

    monkeypatch.setattr(main.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(main, "_sidecar_process", None)
    main._spawn_delivery_sidecar()
    assert seen["stderr"] is not main.subprocess.DEVNULL
    assert (tmp_path / "logs" / "delivery_sidecar.log").exists()


def test_watchdog_respawns_dead_sidecar_with_cap(monkeypatch):
    monkeypatch.setattr(main, "SIDECAR_WATCHDOG_S", 0)
    monkeypatch.setattr(main, "SIDECAR_MAX_RESPAWNS", 3)
    monkeypatch.setattr(main, "_sidecar_alive", lambda timeout=1.0: False)
    calls = []
    monkeypatch.setattr(main, "_spawn_delivery_sidecar", lambda: calls.append(1))
    asyncio.run(main._sidecar_watchdog())
    assert len(calls) == 3


def test_watchdog_leaves_healthy_sidecar_alone(monkeypatch):
    monkeypatch.setattr(main, "SIDECAR_WATCHDOG_S", 0)
    monkeypatch.setattr(main, "SIDECAR_MAX_RESPAWNS", 1)
    checks = []

    def alive(timeout=1.0):
        checks.append(1)
        return len(checks) < 4  # song 3 lan kiem roi chet

    calls = []
    monkeypatch.setattr(main, "_sidecar_alive", alive)
    monkeypatch.setattr(main, "_spawn_delivery_sidecar", lambda: calls.append(1))
    asyncio.run(main._sidecar_watchdog())
    assert len(checks) == 4 and len(calls) == 1
