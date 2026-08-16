"""Unit tests for app.timings (Latency Phase 1: persisted stage timings)."""

import json
import os
import time

import pytest

from app import timings as tm


def test_stage_timer_mark_records_transition_and_elapsed():
    timer = tm.StageTimer()
    time.sleep(0.01)
    elapsed = timer.mark("audio_extracted")

    assert elapsed >= 0.0
    assert timer._stages == [("start", "audio_extracted", elapsed)]


def test_stage_timer_multiple_marks_accumulate_in_order():
    timer = tm.StageTimer()
    timer.mark("a")
    timer.mark("b")
    timer.mark("c")

    labels = [(f, t) for f, t, _ in timer._stages]
    assert labels == [("start", "a"), ("a", "b"), ("b", "c")]


def test_stage_timer_to_dict_has_stage_breakdown():
    timer = tm.StageTimer()
    timer.mark("audio_extracted")
    timer.mark("transcribed")
    data = timer.to_dict()

    assert "total_s" in data
    assert set(data["stages"].keys()) == {"audio_extracted", "transcribed"}
    assert len(data["transitions"]) == 2


def test_stage_timer_repeated_stage_label_sums_duration():
    """to_dict() sums durations for the destination label — relevant if a
    caller re-marks the same label (e.g. retry rounds)."""
    timer = tm.StageTimer()
    timer.mark("tts_done")
    timer.mark("tts_done")
    data = timer.to_dict()

    assert data["stages"]["tts_done"] >= 0.0
    assert len(data["transitions"]) == 2


def test_stage_timer_add_synth_ms_summary():
    timer = tm.StageTimer()
    for idx, ms in enumerate([100.0, 200.0, 150.0, 5000.0]):
        timer.add_synth_ms(idx, ms)

    data = timer.to_dict()
    synth = data["synth"]

    assert synth["count"] == 4
    assert synth["total_ms"] == pytest.approx(5450.0)
    assert synth["median_ms"] == pytest.approx(175.0)
    assert synth["per_cue"]["3"] == 5000.0


def test_stage_timer_synth_empty_when_no_cues():
    timer = tm.StageTimer()
    timer.mark("done")
    data = timer.to_dict()

    assert data["synth"] == {}


def test_stage_timer_add_synth_ms_thread_safe_under_concurrent_calls():
    import threading

    timer = tm.StageTimer()

    def _worker(start):
        for i in range(start, start + 25):
            timer.add_synth_ms(i, float(i))

    threads = [threading.Thread(target=_worker, args=(i * 25,)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    data = timer.to_dict()
    assert data["synth"]["count"] == 100


def test_stage_timer_video_duration_ratio_computed():
    timer = tm.StageTimer()
    timer.video_duration_s = 100.0
    timer.mark("done")
    data = timer.to_dict()

    assert data["video_duration_s"] == 100.0
    assert "ratio_vs_video" in data
    assert data["ratio_vs_video"] >= 0.0


def test_stage_timer_no_ratio_when_duration_unset():
    timer = tm.StageTimer()
    timer.mark("done")
    data = timer.to_dict()

    assert "video_duration_s" not in data
    assert "ratio_vs_video" not in data


def test_stage_timer_no_ratio_when_duration_zero_or_negative():
    timer = tm.StageTimer()
    timer.video_duration_s = 0.0
    timer.mark("done")
    data = timer.to_dict()

    assert "ratio_vs_video" not in data


def test_stage_timer_persist_writes_json_file(tmp_path):
    timer = tm.StageTimer()
    timer.video_duration_s = 60.0
    timer.mark("audio_extracted")
    timer.mark("tts_done")
    timer.add_synth_ms(0, 250.0)

    path = timer.persist(str(tmp_path))

    assert path == os.path.join(str(tmp_path), "timings.json")
    assert os.path.exists(path)
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    assert data["stages"]["tts_done"] >= 0.0
    assert data["synth"]["count"] == 1
    assert data["ratio_vs_video"] >= 0.0


def test_load_timings_returns_none_when_missing(tmp_path):
    assert tm.load_timings(str(tmp_path)) is None


def test_load_timings_round_trips_persisted_data(tmp_path):
    timer = tm.StageTimer()
    timer.mark("done")
    timer.persist(str(tmp_path))

    loaded = tm.load_timings(str(tmp_path))
    assert loaded is not None
    assert "stages" in loaded


def test_summarize_timings_empty_when_no_file(tmp_path):
    assert tm.summarize_timings(str(tmp_path)) == {}


def test_summarize_timings_compact_fields(tmp_path):
    timer = tm.StageTimer()
    timer.video_duration_s = 30.0
    timer.mark("audio_extracted")
    timer.mark("tts_done")
    for i in range(5):
        timer.add_synth_ms(i, 100.0 + i)
    timer.persist(str(tmp_path))

    summary = tm.summarize_timings(str(tmp_path))

    assert "total_s" in summary
    assert "ratio_vs_video" in summary
    assert "stages" in summary
    assert summary["synth_count"] == 5
    assert "synth_median_ms" in summary
    assert "synth_p95_ms" in summary


def test_percentile_helper_known_values():
    values = [10.0, 20.0, 30.0, 40.0, 50.0]
    assert tm._percentile(values, 0) == 10.0
    assert tm._percentile(values, 100) == 50.0
    assert tm._percentile(values, 50) in values


def test_percentile_helper_empty_list_returns_zero():
    assert tm._percentile([], 95) == 0.0
