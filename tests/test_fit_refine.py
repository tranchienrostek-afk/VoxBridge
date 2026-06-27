"""Tests cho vòng lặp fit + giám khảo độ tự nhiên (AI auto v2).

Không cần Azure / audio thật: AI fail-open được kiểm bằng cách ép
``ai_client.is_available()`` = False; vòng lặp fit được kiểm bằng cách
monkeypatch ``synthesize_tts_parallel`` để trả kết quả có kiểm soát.
"""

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
