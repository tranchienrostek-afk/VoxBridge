"""Video trình bày từ đoạn đã chọn (app/highlight_video.py, app/routes_highlight.py)."""
import json
import os
import shutil
import subprocess

import pytest
from fastapi.testclient import TestClient

from app import highlight_video as hv
from app import live_sync, main


def _segs(n, dur=10.0, gap=0.5, period_every=1):
    out, t = [], 0.0
    for i in range(n):
        end_mark = "." if (i + 1) % period_every == 0 else ","
        out.append({"start": t, "end": t + dur, "text": f"en {i}", "translation": f"Câu số {i}{end_mark}"})
        t += dur + gap
    return out


def test_sections_cut_at_sentence_end_near_target():
    sections = hv.build_sections(_segs(20))  # 20 câu x 10.5s
    assert len(sections) >= 3
    for sec in sections[:-1]:
        assert hv.SECTION_TARGET_S <= sec["end"] - sec["start"] <= hv.SECTION_MAX_S
    assert sections[0]["cue_start"] == 0 and sections[-1]["cue_end"] == 19
    # Liên tục: không bỏ sót câu nào.
    for a, b in zip(sections, sections[1:]):
        assert b["cue_start"] == a["cue_end"] + 1
    assert "Câu số 0" in sections[0]["preview"]


def test_sections_never_exceed_max_without_sentence_end():
    sections = hv.build_sections(_segs(30, period_every=1000))  # không có dấu chấm
    assert all(s["end"] - s["start"] <= hv.SECTION_MAX_S + 10.5 for s in sections)


def test_long_pause_splits_and_short_tail_merges():
    segs = _segs(3) + [{"start": 60.0, "end": 62.0, "text": "x", "translation": "Hết."}]
    sections = hv.build_sections(segs)
    assert len(sections) == 1 and sections[0]["cue_end"] == 3  # đuôi 2s nhập vào đoạn trước
    segs2 = _segs(3) + [{"start": 60.0, "end": 80.0, "text": "x", "translation": "Phần mới."}]
    assert len(hv.build_sections(segs2)) == 2


def test_section_for_time_and_ranges_merge_adjacent():
    sections = [{"index": 0, "start": 0, "end": 40}, {"index": 1, "start": 40.5, "end": 90},
                {"index": 2, "start": 91, "end": 140}, {"index": 3, "start": 150, "end": 200}]
    assert hv.section_for_time(sections, 45) == 1
    assert hv.section_for_time(sections, 145) == 2  # khe giữa -> đoạn trước
    assert hv.section_for_time(sections, -1) is None
    assert hv.selected_ranges(sections, [0, 1, 3]) == [(0, 90), (150, 200)]
    assert hv.selected_ranges(sections, [9, -1]) == []
    assert hv.total_duration([(0, 90), (150, 200)]) == pytest.approx(140 + hv.JOIN_GAP_S)


def test_remap_segments_shifts_to_new_timeline():
    segs = _segs(6)  # 0-10, 10.5-20.5, 21-31, 31.5-41.5, 42-52, 52.5-62.5
    cues = hv.remap_segments(segs, [(0, 20.5), (42, 62.5)])
    assert [c["translation"] for c in cues] == ["Câu số 0.", "Câu số 1.", "Câu số 4.", "Câu số 5."]
    assert cues[2]["start"] == pytest.approx(20.5 + hv.JOIN_GAP_S)
    assert cues[-1]["end"] == pytest.approx(hv.total_duration([(0, 20.5), (42, 62.5)]))


def test_audio_cut_command_has_one_trim_per_range_and_gaps():
    cmd = hv.build_audio_cut_command("ffmpeg", "in.mp3", [(1, 5), (10, 12), (20, 30)], "out.mp3")
    graph = cmd[cmd.index("-filter_complex") + 1]
    assert graph.count("atrim=start=") == 3 and graph.count("anullsrc") == 2
    assert "concat=n=5:v=0:a=1[out]" in graph


def test_selection_key_is_stable_and_style_sensitive():
    a = hv.selection_key("yt_x", [(0, 10)], "slides")
    assert a == hv.selection_key("yt_x", [(0.001, 10)], "slides")
    assert a != hv.selection_key("yt_x", [(0, 10)], "claude")


def _ffmpeg():
    path = hv.resolve_ffmpeg()
    return path if (os.path.isfile(path) or shutil.which(path)) else None


@pytest.mark.skipif(_ffmpeg() is None, reason="cần ffmpeg")
def test_cut_and_mux_real_audio_lengths(tmp_path):
    ffmpeg = _ffmpeg()
    src = tmp_path / "voice.mp3"
    subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
                    "sine=frequency=300:duration=12", "-ar", "24000", "-ac", "1", str(src)], check=True)
    ranges = [(1.0, 4.0), (8.0, 10.0)]
    out = tmp_path / "cut.mp3"
    hv.run(hv.build_audio_cut_command(ffmpeg, str(src), ranges, str(out)))
    video = tmp_path / "v.mp4"
    subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
                    "color=c=blue:s=320x180:d=6", "-r", "25", "-pix_fmt", "yuv420p", str(video)], check=True)
    final = tmp_path / "final.mp4"
    duration = hv.total_duration(ranges)
    hv.run(hv.build_mux_command(ffmpeg, str(video), str(out), str(final), duration))
    from app.sketchnote_video import probe_duration

    assert abs(probe_duration(ffmpeg, str(out)) - duration) < 0.15
    assert abs(probe_duration(ffmpeg, str(final)) - duration) < 0.15


# ─── API ────────────────────────────────────────────────────────────────────

def _fake_sync(monkeypatch, tmp_path, complete=True):
    monkeypatch.setattr(main, "OUTPUT_DIR", str(tmp_path))
    sync_id = "yt_demo_0123456789abcdef"
    art = live_sync.artifact_dir(str(tmp_path), sync_id)
    art.mkdir(parents=True, exist_ok=True)
    (art / "audio_000001.mp3").write_bytes(b"ID3")
    segs = _segs(12)
    live_sync.save_manifest(str(tmp_path), {
        "sync_id": sync_id, "audio_filename": "audio_000001.mp3", "duration_seconds": 130,
        "segments_total": 12, "segments_ready": 12 if complete else 3, "segments": segs})
    return sync_id


def test_sections_endpoint_and_validation(monkeypatch, tmp_path):
    client = TestClient(main.app)
    sync_id = _fake_sync(monkeypatch, tmp_path)
    body = client.get(f"/api/live-sync/{sync_id}/sections").json()
    assert body["sections"] and body["sections"][0]["start"] == 0
    assert client.get("/api/live-sync/bad id!/sections").status_code in (400, 404)
    assert client.post(f"/api/live-sync/{sync_id}/highlight", json={"sections": []}).status_code == 422
    assert client.post(f"/api/live-sync/{sync_id}/highlight",
                       json={"sections": [0], "style": "rm -rf"}).status_code == 422


def test_unfinished_dub_is_refused(monkeypatch, tmp_path):
    client = TestClient(main.app)
    sync_id = _fake_sync(monkeypatch, tmp_path, complete=False)
    assert client.get(f"/api/live-sync/{sync_id}/sections").status_code == 409


def test_claude_style_writes_brief_and_prompt(monkeypatch, tmp_path):
    from app import routes_highlight as rh

    sync_id = _fake_sync(monkeypatch, tmp_path)
    monkeypatch.setattr(rh.hv, "run", lambda cmd: open(cmd[-1], "wb").write(b"mp3"))
    with TestClient(main.app) as client:
        started = client.post(f"/api/live-sync/{sync_id}/highlight", json={"sections": [0, 2], "style": "claude"}).json()
        key = started["key"]
        status = client.get(f"/api/live-sync/{sync_id}/highlight/{key}").json()
        for _ in range(50):
            if status["status"] != "running":
                break
            import time
            time.sleep(0.05)
            status = client.get(f"/api/live-sync/{sync_id}/highlight/{key}").json()
    assert status["status"] == "awaiting_claude", status
    brief = json.loads(open(status["brief_path"], encoding="utf-8").read())
    assert brief["video"].endswith(hv.final_name(sync_id, key)) and len(brief["ranges"]) == 2
    cues = json.loads(open(brief["cues"], encoding="utf-8").read())["cues"]
    assert cues and cues[0]["start_ms"] == 0
    assert "highlight-presentation-video" in status["prompt"] and "DỮ LIỆU" in status["prompt"]


def test_selection_key_changes_when_lecture_is_redubbed():
    a = hv.selection_key("yt_x", [(0, 10)], "slides", "audio_000001.mp3:100")
    assert a != hv.selection_key("yt_x", [(0, 10)], "slides", "audio_000002.mp3:200")


def test_huge_section_number_is_rejected_not_500(monkeypatch, tmp_path):
    client = TestClient(main.app)
    sync_id = _fake_sync(monkeypatch, tmp_path)
    r = client.post(f"/api/live-sync/{sync_id}/highlight", content='{"sections": [1e999]}',
                    headers={"Content-Type": "application/json"})
    assert r.status_code == 422


def test_intermediates_are_removed_even_after_failure(tmp_path):
    from app import routes_highlight as rh

    folder = tmp_path / "w"
    (folder / "frames").mkdir(parents=True)
    (folder / "frames" / "a.png").write_bytes(b"x")
    (folder / "slides.mp4").write_bytes(b"x")
    (folder / "voice.mp3").write_bytes(b"keep")
    final = str(tmp_path / "final.mp4")
    open(final + ".tmp.mp4", "wb").write(b"x")
    rh._cleanup_intermediates(str(folder), final)
    assert not (folder / "frames").exists() and not (folder / "slides.mp4").exists()
    assert not os.path.exists(final + ".tmp.mp4") and (folder / "voice.mp3").exists()
