"""Tests for app.perf_monitor — tốc độ TTS, ETA, chuỗi đồ thị và cảnh báo."""
import asyncio

import pytest

from app import perf_monitor as pm


def _state(started=0.0, total=10, total_audio=100.0, events=(), finished=None):
    return pm.JobTts(
        started=started,
        total_cues=total,
        total_audio_s=total_audio,
        events=[pm.CueEvent(t=t, audio_s=a) for t, a in events],
        finished=finished,
    )


def _sample(t, cpu=60.0, free_gb=6.0, total_gb=16.0):
    return pm.SystemSample(
        t=t, cpu_pct=cpu, ram_pct=100.0 * (1 - free_gb / total_gb),
        ram_free_gb=free_gb, ram_total_gb=total_gb, proc_rss_gb=2.0,
    )


# ---------------------------------------------------------------- speed / eta

def test_speed_is_video_seconds_dubbed_per_wall_second():
    # 4 câu x 10s video xong trong 20s wall -> 2.0x thời gian thực
    s = _state(events=[(5, 10), (10, 10), (15, 10), (20, 10)])
    assert pm.recent_speed_x(s, now=20.0, window_s=60) == pytest.approx(2.0)


def test_recent_speed_only_counts_the_window():
    # 30s đầu rất chậm, 30s sau nhanh: window 30s chỉ thấy phần nhanh
    s = _state(events=[(30, 5), (40, 20), (50, 20), (60, 20)])
    assert pm.recent_speed_x(s, now=60.0, window_s=30) == pytest.approx(2.0)


def test_eta_is_none_until_enough_cues_finished():
    s = _state(events=[(5, 10), (10, 10)])
    assert pm.estimate_eta_s(s, now=10.0) is None


def test_eta_uses_remaining_video_seconds_over_recent_speed():
    # 50s video xong trong 50s (1.0x), còn 50s video -> ~50s nữa
    s = _state(total=10, total_audio=100.0,
               events=[(10, 10), (20, 10), (30, 10), (40, 10), (50, 10)])
    assert pm.estimate_eta_s(s, now=50.0) == pytest.approx(50.0, rel=0.05)


def test_eta_is_zero_when_finished():
    s = _state(total=2, total_audio=20.0, events=[(5, 10), (10, 10)], finished=10.0)
    assert pm.estimate_eta_s(s, now=11.0) == 0


def test_eta_ignores_the_translation_wait_before_tts_started():
    # Regression: ETA cũ ngoại suy từ % tiến độ gồm cả lúc chờ dán bản dịch.
    s = _state(started=1000.0, total=10, total_audio=100.0,
               events=[(1010, 10), (1020, 10), (1030, 10), (1040, 10), (1050, 10)])
    assert pm.estimate_eta_s(s, now=1050.0) == pytest.approx(50.0, rel=0.05)


# ---------------------------------------------------------------- series

def test_series_buckets_speed_over_time():
    s = _state(events=[(10, 30), (25, 30), (40, 15), (55, 15)])
    series = pm.speed_series(s, now=60.0, bucket_s=30)
    assert [round(p["t"]) for p in series] == [30, 60]
    assert series[0]["speed_x"] == pytest.approx(2.0)
    assert series[1]["speed_x"] == pytest.approx(1.0)
    assert series[0]["cues_per_min"] == pytest.approx(4.0)


def test_series_skips_a_tiny_trailing_partial_bucket():
    s = _state(events=[(10, 30), (25, 30)])
    series = pm.speed_series(s, now=33.0, bucket_s=30)
    assert len(series) == 1


# ---------------------------------------------------------------- warnings

def _codes(warnings):
    return {w["code"] for w in warnings}


def test_warns_when_slower_than_realtime():
    s = _state(events=[(20, 5), (40, 5), (60, 5), (80, 5)])
    w = pm.evaluate_warnings(s, [_sample(80)], now=80.0)
    assert "slow" in _codes(w)


def test_no_slow_warning_when_faster_than_realtime():
    s = _state(events=[(10, 20), (20, 20), (30, 20), (40, 20)])
    w = pm.evaluate_warnings(s, [_sample(40)], now=40.0)
    assert "slow" not in _codes(w)


def test_warns_on_stall_with_no_cue_finished_recently():
    s = _state(events=[(10, 10), (20, 10), (30, 10)])
    w = pm.evaluate_warnings(s, [_sample(200)], now=200.0)
    stall = [x for x in w if x["code"] == "stall"]
    assert stall and stall[0]["level"] == "danger"


def test_warns_on_slowdown_versus_start_of_session():
    early = [(t, 20) for t in range(10, 130, 10)]          # 2.0x
    late = [(t, 5) for t in range(140, 260, 10)]           # 0.5x
    s = _state(total=100, total_audio=2000.0, events=early + late)
    w = pm.evaluate_warnings(s, [_sample(250)], now=250.0)
    assert "slowdown" in _codes(w)


def test_ram_warnings_have_two_levels():
    s = _state(events=[(10, 20), (20, 20), (30, 20)])
    low = pm.evaluate_warnings(s, [_sample(30, free_gb=2.5)], now=30.0)
    critical = pm.evaluate_warnings(s, [_sample(30, free_gb=1.0)], now=30.0)
    assert [x["level"] for x in low if x["code"] == "ram"] == ["warn"]
    assert [x["level"] for x in critical if x["code"] == "ram"] == ["danger"]


def test_cpu_headroom_and_saturation_hints():
    s = _state(events=[(10, 20), (20, 20), (30, 20)])
    idle = [_sample(t, cpu=30.0) for t in range(0, 61, 2)]
    busy = [_sample(t, cpu=99.0) for t in range(0, 61, 2)]
    assert "cpu_idle" in _codes(pm.evaluate_warnings(s, idle, now=60.0))
    assert "cpu_saturated" in _codes(pm.evaluate_warnings(s, busy, now=60.0))


def test_warns_when_several_jobs_share_the_tts_engine():
    s = _state(events=[(10, 20), (20, 20), (30, 20)])
    w = pm.evaluate_warnings(s, [_sample(30)], now=30.0, concurrent_tts_jobs=2)
    assert "concurrent" in _codes(w)


def test_warns_when_event_loop_lags():
    s = _state(events=[(10, 20), (20, 20), (30, 20)])
    w = pm.evaluate_warnings(s, [_sample(30)], now=30.0, loop_lag_ms=5000.0)
    assert "loop_lag" in _codes(w)


def test_finished_job_has_no_progress_warnings():
    s = _state(total=3, total_audio=15.0, events=[(20, 5), (40, 5), (60, 5)], finished=60.0)
    w = pm.evaluate_warnings(s, [_sample(500)], now=500.0)
    assert not ({"slow", "stall", "slowdown"} & _codes(w))


# ---------------------------------------------------------------- tracker

def test_tracker_records_via_context_job_id():
    tracker = pm.PerfTracker()

    async def job():
        pm.CURRENT_JOB.set("job1")
        tracker.note_tts_started([10.0, 10.0, 10.0])
        tracker.note_cue_done(10.0)
        tracker.note_cue_done(10.0)

    asyncio.run(job())
    snap = tracker.job_snapshot("job1", now=None)
    assert snap["tts"]["done"] == 2
    assert snap["tts"]["total"] == 3
    assert snap["tts"]["audio_total_s"] == pytest.approx(30.0)


def test_tracker_is_noop_without_a_job_in_context():
    tracker = pm.PerfTracker()
    tracker.note_tts_started([1.0])
    tracker.note_cue_done(1.0)
    assert tracker.active_tts_jobs() == 0


def test_tracker_counts_active_tts_jobs_and_finish():
    tracker = pm.PerfTracker()
    tracker.tts_started("a", [1.0, 1.0])
    tracker.tts_started("b", [1.0])
    assert tracker.active_tts_jobs() == 2
    tracker.tts_finished("a")
    assert tracker.active_tts_jobs() == 1


def test_tracker_snapshot_for_unknown_job_is_waiting():
    tracker = pm.PerfTracker()
    snap = tracker.job_snapshot("nope")
    assert snap["phase"] == "waiting"
    assert snap["tts"] is None


def test_tracker_evicts_old_finished_jobs():
    tracker = pm.PerfTracker(max_jobs=3)
    for i in range(6):
        tracker.tts_started(f"j{i}", [1.0])
        tracker.tts_finished(f"j{i}")
    assert len(tracker.known_jobs()) == 3


# ---------------------------------------------------------------- publishing

def test_publish_snapshots_writes_file_for_tts_job(tmp_path, monkeypatch):
    import json
    t = pm.PerfTracker()
    monkeypatch.setattr(pm, "tracker", t)
    t.tts_started("jobA", [5.0, 5.0, 5.0])
    t.cue_done("jobA", 5.0)
    assert pm.publish_snapshots(str(tmp_path)) == 1
    data = json.loads((tmp_path / "perf" / "jobA.json").read_text(encoding="utf-8"))
    assert data["phase"] == "tts"
    assert data["tts"]["done"] == 1


def test_perf_file_path_rejects_traversal():
    assert pm.perf_file_path("out", "../evil") is None
    assert pm.perf_file_path("out", "ok_id-1").endswith("ok_id-1.json")


def test_sidecar_serves_perf_snapshot(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from app import delivery_sidecar

    monkeypatch.setattr(delivery_sidecar, "OUTPUT_DIR", str(tmp_path))
    (tmp_path / "perf").mkdir()
    (tmp_path / "perf" / "job1.json").write_text('{"phase": "tts"}', encoding="utf-8")
    client = TestClient(delivery_sidecar.app)
    res = client.get("/api/perf/job1", headers={"Origin": "http://127.0.0.1:8899"})
    assert res.status_code == 200
    assert res.json() == {"phase": "tts"}
    assert res.headers.get("access-control-allow-origin") == "http://127.0.0.1:8899"
    assert client.get("/api/perf/missing").status_code == 404
