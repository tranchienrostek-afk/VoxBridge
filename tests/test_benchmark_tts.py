"""Unit tests for validation/benchmark_tts.py (Latency Phase 4 groundwork).

These exercise the sweep/guard/winner-selection logic in --dry mode only —
no real ONNX/VieNeu models are loaded.
"""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from validation import benchmark_tts as bt


def test_build_matrix_excludes_3_workers_below_24gb(monkeypatch):
    monkeypatch.setattr(bt, "_total_memory_gb", lambda: 16.0)
    matrix = bt._build_matrix()

    # Independent-session (shared=0) combos are the RAM-capped physical-engine
    # sweep; shared-session (shared=1) combos are a separate virtual-worker
    # sweep that always runs {2,4,6,8} regardless of RAM (checked below).
    non_shared_workers = {c["workers"] for c in matrix if not c.get("shared")}
    assert non_shared_workers == {1, 2}


def test_build_matrix_includes_3_workers_at_24gb_or_more(monkeypatch):
    monkeypatch.setattr(bt, "_total_memory_gb", lambda: 32.0)
    matrix = bt._build_matrix()

    non_shared_workers = {c["workers"] for c in matrix if not c.get("shared")}
    assert non_shared_workers == {1, 2, 3}


def test_build_matrix_shared_combos_sweep_virtual_workers_regardless_of_ram(monkeypatch):
    monkeypatch.setattr(bt, "_total_memory_gb", lambda: 16.0)
    matrix = bt._build_matrix()

    shared_combos = [c for c in matrix if c.get("shared")]
    assert {c["workers"] for c in shared_combos} == {2, 4, 6, 8}
    # Shared sessions only make sense in the thread pool (a process pool has
    # a separate address space per worker, so there's nothing to share).
    assert {c["pool"] for c in shared_combos} == {"thread"}


def test_build_matrix_covers_both_pool_kinds_and_all_thread_counts():
    matrix = bt._build_matrix()
    pools = {c["pool"] for c in matrix}
    threads = {c["onnx_threads"] for c in matrix}

    assert pools == {"thread", "process"}
    assert threads == {1, 2, 4}


def test_run_sweep_dry_never_checks_real_ram(monkeypatch, tmp_path):
    def boom():
        raise AssertionError("dry mode must not touch real RAM headroom")
    monkeypatch.setattr(bt, "_memory_headroom_gb", boom)

    results = bt.run_sweep(dry=True, tmp_dir=str(tmp_path))

    assert len(results) == len(bt._build_matrix())
    assert all(r["ok"] for r in results)


def test_run_sweep_real_stops_when_ram_headroom_low(monkeypatch, tmp_path):
    monkeypatch.setattr(bt, "_memory_headroom_gb", lambda: 1.0)
    calls = []
    monkeypatch.setattr(bt, "_run_combo_real", lambda combo, d: calls.append(combo) or {**combo, "ok": True, "lines_per_sec": 1.0})

    results = bt.run_sweep(dry=False, tmp_dir=str(tmp_path))

    assert results == []
    assert calls == []  # guard must stop BEFORE running any combo


def test_run_sweep_real_runs_combos_while_headroom_ok(monkeypatch, tmp_path):
    monkeypatch.setattr(bt, "_memory_headroom_gb", lambda: 10.0)
    monkeypatch.setattr(bt, "_total_memory_gb", lambda: 16.0)  # keeps matrix small (no 3-worker combos)
    calls = []

    def fake_run_combo_real(combo, d):
        calls.append(combo)
        return {**combo, "ok": True, "lines_per_sec": 2.0}

    monkeypatch.setattr(bt, "_run_combo_real", fake_run_combo_real)

    results = bt.run_sweep(dry=False, tmp_dir=str(tmp_path))

    assert len(calls) == len(bt._build_matrix())
    assert all(r["ok"] for r in results)


def test_pick_winner_selects_highest_lines_per_sec():
    results = [
        {"pool": "thread", "workers": 1, "onnx_threads": 1, "lines_per_sec": 2.0, "ok": True},
        {"pool": "thread", "workers": 2, "onnx_threads": 1, "lines_per_sec": 4.0, "ok": True},
        {"pool": "process", "workers": 1, "onnx_threads": 1, "ok": False, "error": "boom"},
    ]
    winner = bt.pick_winner(results)

    assert winner["workers"] == 2
    assert winner["lines_per_sec"] == 4.0


def test_pick_winner_none_when_all_failed():
    results = [{"pool": "thread", "workers": 1, "onnx_threads": 1, "ok": False, "error": "boom"}]
    assert bt.pick_winner(results) is None


def test_write_perf_profile_contains_expected_fields(tmp_path, monkeypatch):
    fake_path = str(tmp_path / "perf_profile.json")
    monkeypatch.setattr(bt.os.path, "dirname", lambda p: str(tmp_path))
    monkeypatch.setattr(bt.os.path, "abspath", lambda p: str(tmp_path / "benchmark_tts.py"))

    winner = {"pool": "thread", "workers": 2, "onnx_threads": 1, "lines_per_sec": 4.4}
    all_results = [winner]

    path = bt.write_perf_profile(winner, all_results)

    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    assert data["pool"] == "thread"
    assert data["workers"] == 2
    assert data["onnx_threads"] == 1
    assert data["lines_per_sec"] == 4.4
    assert data["all_results"] == all_results
