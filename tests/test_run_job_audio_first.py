import os
import pytest
import asyncio
from unittest.mock import MagicMock, patch
from app import main

@pytest.mark.asyncio
async def test_run_job_audio_first_success(monkeypatch, tmp_path):
    output_dir = tmp_path / "output"
    downloads_dir = tmp_path / "downloads"
    run_dir = tmp_path / "run"
    monkeypatch.setattr(main, "OUTPUT_DIR", str(output_dir))
    monkeypatch.setattr(main, "DOWNLOADS_DIR", str(downloads_dir))
    monkeypatch.setattr(main, "FFMPEG_EXE", "ffmpeg")
    monkeypatch.setattr(main, "create_run_dir", lambda _b: str(run_dir))
    monkeypatch.setattr(main, "cleanup_run_dir", lambda _r: None)

    # 1. Mock downloader / helpers
    async def fake_download_subtitles_only(**kwargs):
        return None  # No subtitle to trigger fallback

    async def fake_resolve_subtitle_gap(_job, _progress_cb, _job_download_dir):
        # Simulate the user immediately picking "download video" so this
        # test can keep exercising the Whisper fallback path end-to-end
        # without an external call to resume the awaiting_subtitle_choice pause.
        return None

    monkeypatch.setattr(main, "_resolve_subtitle_gap", fake_resolve_subtitle_gap)

    download_lecture_calls = []
    async def fake_download_lecture(**kwargs):
        download_lecture_calls.append(kwargs)
        video_file = os.path.join(kwargs["output_dir"], "test [abc123XYZ].mp4")
        with open(video_file, "w") as f:
            f.write("dummy video data")
        return video_file

    download_audio_calls = []
    async def fake_download_audio_only(**kwargs):
        download_audio_calls.append(kwargs)
        wav_path = os.path.join(kwargs["output_dir"], "temp.wav")
        import wave
        with wave.open(wav_path, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(16000)
            wf.writeframes(b"\x00" * 32000)
        return wav_path

    transcribe_calls = []
    def fake_transcribe_audio(audio_path, **kwargs):
        transcribe_calls.append(kwargs)
        return {
            "segments": [
                {"start": 0.0, "end": 1.0, "text": "Hello world from Audio-First"}
            ],
            "language": "en"
        }

    async def fake_acquire_guarded_translations(job, segs, content_mode, ai_mode=False, run_dir=None):
        return ["Xin chào thế giới từ Audio-First"]

    dub_video_called = []
    async def fake_dub_video(**kwargs):
        dub_video_called.append(kwargs)
        out_path = kwargs["output_path"]
        os.makedirs(os.path.dirname(out_path), exist_ok=True)
        with open(out_path, "w") as f:
            f.write("dummy video content")
        return True

    async def fake_synthesize_tts_parallel(**kwargs):
        return []

    def fake_warm_vieneu_pool():
        return None

    monkeypatch.setattr("app.downloader.download_subtitles_only", fake_download_subtitles_only)
    monkeypatch.setattr("app.main.download_lecture", fake_download_lecture)
    monkeypatch.setattr("app.downloader.download_audio_only", fake_download_audio_only)
    monkeypatch.setattr("app.dub_helpers.transcribe_audio", fake_transcribe_audio)
    monkeypatch.setattr(main, "acquire_guarded_translations", fake_acquire_guarded_translations)
    monkeypatch.setattr("app.main.dub_video", fake_dub_video)
    monkeypatch.setattr("app.dubbing.synthesize_tts_parallel", fake_synthesize_tts_parallel)
    monkeypatch.setattr("app.dub_helpers.warm_vieneu_pool", fake_warm_vieneu_pool)

    job = main.Job(
        "job-audio-first-1",
        "https://www.youtube.com/watch?v=abc123XYZ",
        source="youtube",
        ai_auto=False,
        auto_translate=True,
    )

    await main.run_job(job)

    if job.status == "error":
        print("JOB ERROR:", job.error)
        print("JOB LOGS:", job.logs)
    assert job.status == "done"
    # Ensure audio-first transcription ran in parallel
    assert len(download_audio_calls) == 1
    assert len(transcribe_calls) == 1
    # Ensure full video was downloaded exactly once
    assert len(download_lecture_calls) == 1
    # Check that dub_video was called with the generated segments
    assert len(dub_video_called) == 1
    assert dub_video_called[0]["segments"] is not None
    assert dub_video_called[0]["segments"][0]["text"] == "Hello world from Audio-First"
