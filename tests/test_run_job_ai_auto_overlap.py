"""Regression test for Latency Phase 2a: the AI-auto+segments branch must
start TTS as soon as translations are ready, overlapping whatever remains of
the (slow) full-video download — instead of waiting for both to finish
before ever starting TTS."""

import asyncio
import os

import pytest

from app import main


@pytest.mark.asyncio
async def test_run_job_ai_auto_with_segments_overlaps_tts_with_download(monkeypatch, tmp_path):
    output_dir = tmp_path / "output"
    downloads_dir = tmp_path / "downloads"
    run_dir = tmp_path / "run"
    monkeypatch.setattr(main, "OUTPUT_DIR", str(output_dir))
    monkeypatch.setattr(main, "DOWNLOADS_DIR", str(downloads_dir))
    monkeypatch.setattr(main, "FFMPEG_EXE", "ffmpeg")
    monkeypatch.setattr(main, "create_run_dir", lambda _b: str(run_dir))
    monkeypatch.setattr(main, "cleanup_run_dir", lambda _r: None)

    call_order: list = []

    from app import cache as vcache
    cached_segments = [
        {"start": 0.0, "end": 1.0, "text": "Hello"},
        {"start": 1.0, "end": 2.0, "text": "World"},
    ]
    monkeypatch.setattr(vcache, "get_cached_segments", lambda url, d: cached_segments)
    monkeypatch.setattr(vcache, "save_segments_cache", lambda *a, **k: None)
    monkeypatch.setattr(vcache, "get_cached_video", lambda *a, **k: None)
    monkeypatch.setattr(vcache, "save_video_cache", lambda *a, **k: None)

    download_lecture_calls = []

    async def fake_download_lecture(**kwargs):
        download_lecture_calls.append(kwargs)
        await asyncio.sleep(0.2)  # deliberately slow — TTS must start before this returns
        call_order.append("download_done")
        os.makedirs(kwargs["output_dir"], exist_ok=True)
        video_file = os.path.join(kwargs["output_dir"], "test [id123].mp4")
        with open(video_file, "w") as f:
            f.write("dummy video data")
        return video_file

    async def fake_decide_config(segs, voices, metrics):
        return {"content_mode": "education", "voice": None, "tts_engine": "vieneu"}

    async def fake_acquire_guarded_translations(job, segs, content_mode, ai_mode=False, run_dir=None):
        call_order.append("translate_done")
        return ["Xin chào", "Thế giới"]

    async def fake_synthesize_tts_parallel(**kwargs):
        call_order.append("tts_start")
        return [(0, 1000, "a.wav", 0, {}), (1000, 1000, "b.wav", 0, {})]

    dub_video_called = []

    async def fake_dub_video(**kwargs):
        dub_video_called.append(kwargs)
        out_path = kwargs["output_path"]
        os.makedirs(os.path.dirname(out_path), exist_ok=True)
        with open(out_path, "w") as f:
            f.write("dummy video content")
        return True

    def fake_warm_vieneu_pool():
        return None

    def fake_list_preset_voices():
        return []

    def fake_compute_metrics(segs):
        return {}

    monkeypatch.setattr("app.main.download_lecture", fake_download_lecture)
    monkeypatch.setattr("app.ai_director.decide_config", fake_decide_config)
    monkeypatch.setattr("app.ai_director.compute_metrics", fake_compute_metrics)
    monkeypatch.setattr("app.dub_helpers.list_preset_voices", fake_list_preset_voices)
    monkeypatch.setattr(main, "acquire_guarded_translations", fake_acquire_guarded_translations)
    monkeypatch.setattr("app.main.dub_video", fake_dub_video)
    monkeypatch.setattr("app.dubbing.synthesize_tts_parallel", fake_synthesize_tts_parallel)
    monkeypatch.setattr("app.dub_helpers.warm_vieneu_pool", fake_warm_vieneu_pool)

    job = main.Job(
        "job-ai-overlap-1",
        "https://www.youtube.com/watch?v=abc123XYZ",
        source="youtube",
        ai_auto=True,
        use_cache=True,
    )

    await main.run_job(job)

    if job.status == "error":
        print("JOB ERROR:", job.error)
        print("JOB LOGS:", job.logs)
    assert job.status == "done"
    assert len(download_lecture_calls) == 1

    # Translation must finish, and TTS must START, before the (slow)
    # download resolves — this is the overlap the P1 audit found missing.
    assert call_order.index("translate_done") < call_order.index("download_done")
    assert call_order.index("tts_start") < call_order.index("download_done")

    assert len(dub_video_called) == 1
    assert dub_video_called[0]["pre_synthesized_results"] is not None
    assert dub_video_called[0]["timer"] is not None
