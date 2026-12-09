import asyncio
import json
import wave
from concurrent.futures import Future
from pathlib import Path

import numpy as np
import pytest

from app import audiobook, dub_helpers


@pytest.fixture(autouse=True)
def builtin_voice(monkeypatch):
    voice = (np.array([10, 20], dtype=np.int64), 12)
    monkeypatch.setattr(audiobook, "load_builtin_preset_voice", lambda _: voice, raising=False)
    return voice


def _wave(path: Path):
    with wave.open(str(path), "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(8000)
        output.writeframes(b"\x10\x20" * 800)


def _cues():
    return [{"text": text, "pause_after_ms": 0} for text in ("đầu", "giữa", "cuối")]


async def _wait_for_job(service):
    for _ in range(500):
        if not service.active():
            return
        await asyncio.sleep(0.01)
    pytest.fail("audiobook job did not finish")


def test_failed_job_resumes_from_disk_and_replaces_corrupt_wav(monkeypatch, tmp_path, builtin_voice):
    monkeypatch.setattr(audiobook, "list_preset_voices", lambda: [{"name": "Narrator"}])
    monkeypatch.setattr(audiobook, "_vieneu_worker_count", lambda: 2)
    calls = []
    synthesized = []
    render_orders = []
    failing = True
    last_started = asyncio.Event()
    middle_finished = asyncio.Event()

    async def synth(text, outfile, **kwargs):
        assert kwargs.pop("preset_voice_codes") == builtin_voice
        assert kwargs == {"engine": "vieneu", "voice_name": "Narrator", "allow_edge_fallback": False}
        calls.append(text)
        if text == "giữa" and failing:
            await asyncio.wait_for(last_started.wait(), timeout=3)
            return False
        if text == "đầu" and not failing:
            await asyncio.wait_for(middle_finished.wait(), timeout=3)
        if text == "cuối":
            last_started.set()
        _wave(Path(outfile))
        synthesized.append(text)
        if text == "giữa":
            middle_finished.set()
        return True

    def render(job_dir, cues, title, cover):
        assert title == "Tựa" and cover is None
        assert all(audiobook.validate_audio(job_dir / "cues" / f"{index:05d}.wav") for index in range(3))
        render_orders.append([cue["text"] for cue in cues])
        for name in ("video.mp4", "audio.mp3", "captions.vtt"):
            (job_dir / name).write_bytes(b"rendered")

    monkeypatch.setattr(audiobook, "synthesize_tts", synth)
    monkeypatch.setattr(audiobook, "render_media", render)

    async def run():
        nonlocal failing
        service = audiobook.AudiobookService(tmp_path)
        state = await service.create("Tựa", _cues(), "Narrator", None)
        job_id = state["id"]
        assert state["status"] == "queued" and service.active()
        with pytest.raises(ValueError):
            await service.resume(job_id)
        await _wait_for_job(service)
        failed = service.get(job_id)
        assert failed["status"] == "failed"
        assert failed["completed_cues"] == 2
        assert failed["error"]["cue"] == 2
        assert calls.count("giữa") == 2
        assert not render_orders

        failing = False
        calls.clear()
        synthesized.clear()
        (tmp_path / job_id / "cues" / "00000.wav").write_bytes(b"corrupt")
        restarted = audiobook.AudiobookService(tmp_path)
        await restarted.resume(job_id)
        await _wait_for_job(restarted)
        assert restarted.get(job_id)["status"] == "completed"
        assert sorted(calls) == sorted(["đầu", "giữa"])
        assert synthesized == ["giữa", "đầu"]
        assert render_orders == [["đầu", "giữa", "cuối"]]

    asyncio.run(run())


def test_interrupted_state_and_unavailable_preset(monkeypatch, tmp_path):
    monkeypatch.setattr(audiobook, "list_preset_voices", lambda: [])
    job_id = "f" * 32
    job_dir = tmp_path / job_id
    job_dir.mkdir()
    (job_dir / "state.json").write_text(
        json.dumps({"id": job_id, "status": "rendering", "preset": "Removed"}),
        encoding="utf-8",
    )

    async def run():
        service = audiobook.AudiobookService(tmp_path)
        assert service.get(job_id)["status"] == "interrupted"
        assert not service.active()
        with pytest.raises(audiobook.InvalidPresetError):
            await service.resume(job_id)
        with pytest.raises(audiobook.InvalidPresetError):
            await service.create("Tựa", _cues(), "Removed", None)
        with pytest.raises(FileNotFoundError):
            service.get("../outside")

    asyncio.run(run())


def test_missing_media_tool_reports_specific_error(monkeypatch, tmp_path):
    monkeypatch.setattr(audiobook, "list_preset_voices", lambda: [{"name": "Narrator"}])

    async def synth(text, outfile, **kwargs):
        _wave(Path(outfile))
        return True

    def render(*args):
        raise audiobook.MissingMediaToolError("Không tìm thấy FFprobe.")

    monkeypatch.setattr(audiobook, "synthesize_tts", synth)
    monkeypatch.setattr(audiobook, "render_media", render)

    async def run():
        service = audiobook.AudiobookService(tmp_path)
        state = await service.create("Tựa", _cues(), "Narrator", None)
        await _wait_for_job(service)
        failed = service.get(state["id"])
        assert failed["status"] == "failed"
        assert failed["completed_cues"] == 3
        assert failed["error"] == {"stage": "rendering", "message": "Không tìm thấy FFprobe."}

    asyncio.run(run())


def test_resume_interrupted_render_uses_existing_cues(monkeypatch, tmp_path):
    monkeypatch.setattr(audiobook, "list_preset_voices", lambda: [{"name": "Narrator"}])
    cues = _cues()
    rendered = []

    async def unexpected_synthesis(*args, **kwargs):
        pytest.fail("resume synthesized a verified cue")

    async def run():
        initial = audiobook.AudiobookService(tmp_path)
        monkeypatch.setattr(initial, "_launch", lambda *args: None)
        job_id = (await initial.create("Tựa", cues, "Narrator", None))["id"]
        job_dir = tmp_path / job_id
        state_path = job_dir / "state.json"
        saved = json.loads(state_path.read_text(encoding="utf-8"))
        saved.update(status="rendering", completed_cues=3)
        state_path.write_text(json.dumps(saved), encoding="utf-8")
        for index in range(len(cues)):
            _wave(job_dir / "cues" / f"{index:05d}.wav")

        restarted = audiobook.AudiobookService(tmp_path)
        monkeypatch.setattr(audiobook, "synthesize_tts", unexpected_synthesis)
        monkeypatch.setattr(audiobook, "render_media", lambda *args: rendered.append(args))
        assert restarted.get(job_id)["status"] == "interrupted"
        await restarted.resume(job_id)
        await _wait_for_job(restarted)
        assert restarted.get(job_id)["status"] == "completed"
        assert rendered == [(job_dir, cues, "Tựa", None)]

    asyncio.run(run())


def test_changed_preset_rejects_resume(monkeypatch, tmp_path):
    monkeypatch.setattr(audiobook, "list_preset_voices", lambda: [{"name": "Narrator"}])

    async def run():
        service = audiobook.AudiobookService(tmp_path)
        monkeypatch.setattr(service, "_launch", lambda *args: None)
        state = await service.create("Tựa", _cues(), "Narrator", None)
        monkeypatch.setattr(audiobook, "load_builtin_preset_voice", lambda _: (np.array([11, 20]), 12))
        with pytest.raises(audiobook.InvalidPresetError, match="thay đổi"):
            await service.resume(state["id"])

    asyncio.run(run())


def test_catalog_lookup_requires_exact_builtin_name(monkeypatch):
    monkeypatch.setattr(dub_helpers, "_read_builtin_preset_catalog", lambda: {
        "default_voice": "Other",
        "presets": {"Narrator": {"codes": [1, 2], "reserved_id": 3}, "Other": {"codes": [4]}},
    }, raising=False)
    codes, token = dub_helpers.load_builtin_preset_voice("Narrator")
    assert codes.tolist() == [1, 2]
    assert token == 3
    with pytest.raises(ValueError):
        dub_helpers.load_builtin_preset_voice("narrator")


def test_synthesize_uses_pinned_codes_instead_of_fallback_resolver(monkeypatch, builtin_voice):
    def unexpected_resolver(*args):
        pytest.fail("pinned narration used a preset fallback resolver")

    class Pool:
        def submit(self, path, text, codes, token, directive):
            assert codes is builtin_voice[0]
            assert token == builtin_voice[1]
            future = Future()
            future.set_result((path, True))
            return future

    monkeypatch.setattr(dub_helpers, "resolve_voice_codes", unexpected_resolver)
    monkeypatch.setattr(dub_helpers, "_get_vieneu_pool", Pool)
    assert asyncio.run(dub_helpers.synthesize_tts(
        "Nội dung", "cue.wav", voice_name="Narrator", allow_edge_fallback=False,
        preset_voice_codes=builtin_voice,
    ))
