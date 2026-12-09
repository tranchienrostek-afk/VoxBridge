"""GET /api/jobs/active: cai can kiem truoc khi khoi dong lai server.

Hoi quy that (2026-10-17): mot job DeepLearning.AI dang awaiting_translation bi
mat ("Job not found") vi server bi khoi dong lai sau khi chi kiem job cua MOT URL.
"""
from fastapi.testclient import TestClient

from app import main, routes_reading


class _Job:
    def __init__(self, job_id, status):
        self.id = job_id
        self.url = f"https://learn.deeplearning.ai/courses/c/lesson/{job_id}/x"
        self.status = status
        self.output_mode = "live_sync"
        self.created_at = "2026-10-17T00:45:43"


class _Task:
    def __init__(self, done):
        self._done = done

    def done(self):
        return self._done


def test_active_jobs_include_awaiting_translation_and_live_readings(monkeypatch):
    monkeypatch.setattr(main, "jobs", {
        "a": _Job("a", "awaiting_translation"),
        "b": _Job("b", "done"),
        "c": _Job("c", "error"),
        "d": _Job("d", "dubbing"),
    })
    monkeypatch.setattr(routes_reading, "_tasks", {"rd-1": _Task(False), "rd-2": _Task(True)})
    body = TestClient(main.app).get("/api/jobs/active").json()
    assert sorted(j["id"] for j in body["jobs"]) == ["a", "d"]
    assert body["readings"] == ["rd-1"]
    assert body["idle"] is False


def test_active_jobs_idle_when_nothing_runs(monkeypatch):
    monkeypatch.setattr(main, "jobs", {"b": _Job("b", "done")})
    monkeypatch.setattr(routes_reading, "_tasks", {})
    assert TestClient(main.app).get("/api/jobs/active").json() == {"jobs": [], "readings": [], "idle": True}
