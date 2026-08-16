"""Tests cho vòng lặp fit + giám khảo độ tự nhiên (AI auto v2).

Không cần Azure / audio thật: AI fail-open được kiểm bằng cách ép
``ai_client.is_available()`` = False; vòng lặp fit được kiểm bằng cách
monkeypatch ``synthesize_tts_parallel`` để trả kết quả có kiểm soát.
"""

import os

import pytest

from app import ai_director
from app import dubbing


def _fit(exceeded):
    return {
        "required_tempo": 1.8 if exceeded else 1.0,
        "applied_tempo": 1.5 if exceeded else 1.0,
        "exceeded_cap": exceeded,
        "overflow_ms": 500 if exceeded else 0,
    }


def _res(start_ms, exceeded, path="x.wav"):
    # (start_ms, orig_dur, path, onset, fit) — đúng shape synthesize_and_fit mới.
    return (start_ms, 1000, path, 0.0, _fit(exceeded))


# ─── Fail-open: AI không khả dụng ───────────────────────────────────────────

@pytest.mark.asyncio
async def test_judge_and_refine_failopen_returns_unchanged(monkeypatch):
    monkeypatch.setattr(ai_director.ai_client, "is_available", lambda: False)
    segments = [{"start": 0, "end": 1, "text": "Hello"}]
    translations = ["Xin chào"]
    out = await ai_director.judge_and_refine(segments, translations, "default")
    assert out == translations


@pytest.mark.asyncio
async def test_judge_and_refine_failopen_on_judge_error(monkeypatch):
    monkeypatch.setattr(ai_director.ai_client, "is_available", lambda: True)

    async def fake_chat_json(system, user):
        raise RuntimeError("judge unavailable")

    monkeypatch.setattr(ai_director.ai_client, "chat_json", fake_chat_json)

    segments = [{"start": 0, "end": 1, "text": "Hello"}]
    translations = ["Xin chào"]
    out = await ai_director.judge_and_refine(segments, translations, "default")
    assert out == translations


@pytest.mark.asyncio
async def test_retranslate_tighter_failopen_returns_empty(monkeypatch):
    monkeypatch.setattr(ai_director.ai_client, "is_available", lambda: False)
    items = [{"idx": 0, "text": "Hello", "budget": 4}]
    out = await ai_director.retranslate_tighter(items, "default")
    assert out == {}


# ─── Vòng lặp fit ────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_fit_loop_noop_when_nothing_overflows(monkeypatch):
    called = {"refine": 0, "tts": 0}

    async def fake_refine(items):
        called["refine"] += 1
        return {}

    async def fake_tts(*a, **k):
        called["tts"] += 1
        return []

    monkeypatch.setattr(dubbing, "synthesize_tts_parallel", fake_tts)

    segments = [{"start": 0, "end": 1, "text": "a"}, {"start": 1, "end": 2, "text": "b"}]
    translations = ["A", "B"]
    results = [_res(0, False), _res(1000, False)]

    out = await dubbing._refine_fit_loop(
        results, segments, translations, refine_cb=fake_refine,
        ffmpeg_exe="ffmpeg", work_dir=".", progress_callback=None,
        engine="vieneu", prosody_ctx=None, max_tempo=1.5,
    )
    assert out is results
    assert called["refine"] == 0  # không có câu tràn → không gọi refine
    assert called["tts"] == 0


@pytest.mark.asyncio
async def test_fit_loop_retranslates_and_splices_overflow(monkeypatch):
    refine_calls = []

    async def fake_refine(items):
        refine_calls.append([it["idx"] for it in items])
        # Câu 0 được rút ngắn lại.
        return {0: "ngắn"}

    async def fake_tts(segments, translations, *a, only_indices=None, **k):
        # Chỉ re-synth tập con; câu 0 giờ KHỚP (exceeded=False).
        out = [None] * len(segments)
        for i in (only_indices or set()):
            out[i] = _res(i * 1000, False, path="fixed.wav")
        return out

    monkeypatch.setattr(dubbing, "synthesize_tts_parallel", fake_tts)

    segments = [{"start": 0, "end": 1, "text": "a"}, {"start": 1, "end": 2, "text": "b"}]
    translations = ["A_dài_quá", "B"]
    results = [_res(0, True), _res(1000, False)]  # câu 0 tràn

    out = await dubbing._refine_fit_loop(
        results, segments, translations, refine_cb=fake_refine,
        ffmpeg_exe="ffmpeg", work_dir=".", progress_callback=None,
        engine="vieneu", prosody_ctx=None, max_tempo=1.5,
    )
    assert refine_calls == [[0]]              # gọi đúng 1 lần, đúng câu 0
    assert translations[0] == "ngắn"          # bản dịch đã thay
    assert out[0][2] == "fixed.wav"           # kết quả câu 0 đã splice
    assert out[1] == results[1]               # câu 1 giữ nguyên


@pytest.mark.asyncio
async def test_retake_weak_cues_enabled_by_explicit_optin(monkeypatch, tmp_path):
    # Retake now requires explicit MULTITAKE=1 / TTS_RETAKE=1, NOT the cinematic
    # quality profile (which must stay single-voice safe by default).
    monkeypatch.setenv("MULTITAKE", "1")
    calls = []

    async def fake_synthesize_and_fit(i, seg, vi_text, *args, take_id=0, **kwargs):
        calls.append((i, take_id))
        return _res(i * 1000, False, path=str(tmp_path / f"take{i}_{take_id}.wav"))

    monkeypatch.setattr(dubbing, "synthesize_and_fit", fake_synthesize_and_fit)

    weak = _res(0, True, path=str(tmp_path / "weak.wav"))
    strong = _res(1000, False, path=str(tmp_path / "strong.wav"))
    for p in [weak[2], strong[2]]:
        tmp_path.joinpath(os.path.basename(p)).write_bytes(b"wav")

    out = await dubbing._retake_weak_cues(
        [weak, strong],
        [{"start": 0, "end": 1, "text": "a"}, {"start": 1, "end": 2, "text": "b"}],
        ["A", "B"],
        ffmpeg_exe="ffmpeg",
        work_dir=str(tmp_path),
        engine="vieneu",
        prosody_ctx=None,
        max_tempo=1.5,
    )

    assert calls == [(0, 1)]
    assert out[0][2].endswith("take0_1.wav")
    assert out[1] == strong


@pytest.mark.asyncio
async def test_retake_default_matrix(monkeypatch, tmp_path):
    # Phase 4: ma trận default retake (balanced off / cinematic on / TTS_RETAKE=0 off / MULTITAKE=1 on)
    
    # 1. Cinematic profile + single-voice lock -> ON by default
    monkeypatch.setenv("TTS_QUALITY_PROFILE", "cinematic")
    monkeypatch.delenv("MULTITAKE", raising=False)
    monkeypatch.delenv("TTS_RETAKE", raising=False)
    monkeypatch.delenv("SINGLE_VOICE_LOCK", raising=False)
    
    calls = []
    async def fake_synthesize_and_fit(i, seg, vi_text, *args, take_id=0, **kwargs):
        calls.append((i, take_id))
        return _res(i * 1000, False, path=str(tmp_path / f"take{i}_{take_id}.wav"))
    
    monkeypatch.setattr(dubbing, "synthesize_and_fit", fake_synthesize_and_fit)
    
    weak = _res(0, True, path=str(tmp_path / "weak.wav"))
    await dubbing._retake_weak_cues(
        [weak],
        [{"start": 0, "end": 1, "text": "a"}],
        ["A"],
        ffmpeg_exe="ffmpeg",
        work_dir=str(tmp_path),
        engine="vieneu",
        prosody_ctx=None,
        max_tempo=1.5,
    )
    assert calls == [(0, 1)]

    # 2. Balanced profile -> OFF by default
    monkeypatch.setenv("TTS_QUALITY_PROFILE", "balanced")
    calls.clear()
    await dubbing._retake_weak_cues(
        [weak],
        [{"start": 0, "end": 1, "text": "a"}],
        ["A"],
        ffmpeg_exe="ffmpeg",
        work_dir=str(tmp_path),
        engine="vieneu",
        prosody_ctx=None,
        max_tempo=1.5,
    )
    assert calls == []

    # 3. Cinematic profile nhưng SINGLE_VOICE_LOCK=0 -> OFF by default
    monkeypatch.setenv("TTS_QUALITY_PROFILE", "cinematic")
    monkeypatch.setenv("SINGLE_VOICE_LOCK", "0")
    calls.clear()
    await dubbing._retake_weak_cues(
        [weak],
        [{"start": 0, "end": 1, "text": "a"}],
        ["A"],
        ffmpeg_exe="ffmpeg",
        work_dir=str(tmp_path),
        engine="vieneu",
        prosody_ctx=None,
        max_tempo=1.5,
    )
    assert calls == []

    # 4. Balanced profile nhưng MULTITAKE=1 -> ON
    monkeypatch.setenv("TTS_QUALITY_PROFILE", "balanced")
    monkeypatch.setenv("MULTITAKE", "1")
    calls.clear()
    await dubbing._retake_weak_cues(
        [weak],
        [{"start": 0, "end": 1, "text": "a"}],
        ["A"],
        ffmpeg_exe="ffmpeg",
        work_dir=str(tmp_path),
        engine="vieneu",
        prosody_ctx=None,
        max_tempo=1.5,
    )
    assert calls == [(0, 1)]


@pytest.mark.asyncio
async def test_retake_never_replaces_vieneu_take_with_edge_tts(monkeypatch, tmp_path):
    # Voice-safety gate: even if an edge_tts retake scores higher on tempo, it
    # must NOT replace a vieneu take — that would swap the narrator's voice.
    monkeypatch.setenv("MULTITAKE", "1")

    def _res_engine(start_ms, exceeded, engine, path):
        fit = _fit(exceeded)
        fit["engine_used"] = engine
        return (start_ms, 1000, path, 0.0, fit)

    take1_path = str(tmp_path / "take0_1.wav")

    async def fake_synthesize_and_fit(i, seg, vi_text, *args, take_id=0, **kwargs):
        # take-1 fell back to edge_tts but has a "perfect" fit (higher score).
        tmp_path.joinpath(os.path.basename(take1_path)).write_bytes(b"wav")
        return _res_engine(i * 1000, False, "edge_tts", take1_path)

    monkeypatch.setattr(dubbing, "synthesize_and_fit", fake_synthesize_and_fit)

    # take-0 is the correct vieneu voice but scores low (exceeded cap).
    weak = _res_engine(0, True, "vieneu", str(tmp_path / "weak.wav"))

    out = await dubbing._retake_weak_cues(
        [weak],
        [{"start": 0, "end": 1, "text": "a"}],
        ["A"],
        ffmpeg_exe="ffmpeg",
        work_dir=str(tmp_path),
        engine="vieneu",
        prosody_ctx=None,
        max_tempo=1.5,
    )

    # Original vieneu take is kept despite the higher-scoring edge_tts retake.
    assert out[0] == weak
    # The rejected edge_tts take file is cleaned up.
    assert not os.path.exists(take1_path)


@pytest.mark.asyncio
async def test_retake_weak_cues_can_be_disabled_in_cinematic_profile(monkeypatch, tmp_path):
    monkeypatch.setenv("TTS_QUALITY_PROFILE", "cinematic")
    monkeypatch.setenv("TTS_RETAKE", "0")
    monkeypatch.delenv("MULTITAKE", raising=False)
    calls = []

    async def fake_synthesize_and_fit(i, seg, vi_text, *args, take_id=0, **kwargs):
        calls.append((i, take_id))
        return _res(i * 1000, False, path=str(tmp_path / f"take{i}_{take_id}.wav"))

    monkeypatch.setattr(dubbing, "synthesize_and_fit", fake_synthesize_and_fit)

    weak = _res(0, True, path=str(tmp_path / "weak.wav"))

    out = await dubbing._retake_weak_cues(
        [weak],
        [{"start": 0, "end": 1, "text": "a"}],
        ["A"],
        ffmpeg_exe="ffmpeg",
        work_dir=str(tmp_path),
        engine="vieneu",
        prosody_ctx=None,
        max_tempo=1.5,
    )

    assert calls == []
    assert out == [weak]


@pytest.mark.asyncio
async def test_fit_loop_bounded_to_two_rounds(monkeypatch):
    refine_calls = []

    async def fake_refine(items):
        refine_calls.append(1)
        return {0: "vẫn dài"}

    async def fake_tts(segments, translations, *a, only_indices=None, **k):
        out = [None] * len(segments)
        for i in (only_indices or set()):
            out[i] = _res(i * 1000, True, path="still.wav")  # vẫn tràn
        return out

    monkeypatch.setattr(dubbing, "synthesize_tts_parallel", fake_tts)

    segments = [{"start": 0, "end": 1, "text": "a"}]
    translations = ["A"]
    results = [_res(0, True)]

    await dubbing._refine_fit_loop(
        results, segments, translations, refine_cb=fake_refine,
        ffmpeg_exe="ffmpeg", work_dir=".", progress_callback=None,
        engine="vieneu", prosody_ctx=None, max_tempo=1.5, max_rounds=2,
    )
    assert len(refine_calls) == 2  # dừng đúng ≤2 vòng dù vẫn còn tràn


# ─── Regression: video_id must be defined on the pre_synthesized_results path ──

def _write_silent_wav(path, duration_s=1.0, rate=48000):
    import wave
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"\x00\x00" * int(rate * duration_s))


@pytest.mark.asyncio
async def test_dub_video_pre_synthesized_results_passes_video_id_to_retake(monkeypatch, tmp_path):
    """dub_video() used to only assign `video_id` inside the "compute our own
    TTS" branch (pre_synthesized_results is None). The unconditional
    `_retake_weak_cues(..., video_id=video_id, ...)` call right after that
    if/else crashed with UnboundLocalError whenever a caller passed
    pre_synthesized_results (e.g. the AI-auto/pipelined overlap path, or any
    local-file job whose sidecar subtitle let it skip Whisper)."""
    video_path = str(tmp_path / "input [abc123].mp4")
    with open(video_path, "wb") as f:
        f.write(b"dummy")
    work_dir = str(tmp_path / "work")
    os.makedirs(work_dir, exist_ok=True)

    def fake_run_subprocess_tracked(cmd, **kwargs):
        out = cmd[-1]
        if str(out).endswith(".wav"):
            _write_silent_wav(out, duration_s=1.0)
        return type("R", (), {"returncode": 0})()

    monkeypatch.setattr(dubbing, "run_subprocess_tracked", fake_run_subprocess_tracked)
    monkeypatch.setattr(dubbing, "warm_vieneu_pool", lambda: None)
    monkeypatch.setattr(dubbing, "force_thread_pool", lambda: None)

    retake_calls = []

    class _ReachedRetakeMarker(Exception):
        pass

    async def fake_retake(results, segments, translations, **kwargs):
        retake_calls.append(kwargs)
        raise _ReachedRetakeMarker("stop here on purpose")

    monkeypatch.setattr(dubbing, "_retake_weak_cues", fake_retake)

    segments = [{"start": 0.0, "end": 1.0, "text": "Hi", "idx": 0}]
    translations = ["Chao"]
    pre_synth = [_res(0, False, path=str(tmp_path / "a.wav"))]
    tmp_path.joinpath("a.wav").write_bytes(b"wav")

    ok = await dubbing.dub_video(
        video_path=video_path,
        output_path=str(tmp_path / "output_vi.mp4"),
        translations=translations,
        pre_synthesized_results=pre_synth,
        segments=segments,
        work_dir=work_dir,
    )

    # Swallowed by dub_video's outer except -> False + logged message.
    assert ok is False
    assert len(retake_calls) == 1  # proves we got PAST the video_id line
    assert retake_calls[0]["video_id"] is not None  # would be UnboundLocalError before the fix
