"""Các lượt AI kiểm bản dịch phải chia khúc + chạy song song.

Đo thật (2026-09-28, video 1 giờ / 559 câu, gpt-5.4): judge_and_refine gửi
CẢ 559 cặp câu trong MỘT lời gọi, _retranslate cũng vậy → bước "AI kiểm bản
dịch trước TTS" mất ~3 phút, người bấm "Lồng tiếng" phải chờ ~4,5 phút mới
nghe được câu đầu tiên. Dịch chính đã chia khúc 50 câu / 4 song song.
"""
import asyncio
import re

import pytest

from app import ai_director


def _segments(n):
    return [{"start": i, "end": i + 1, "text": f"Line {i + 1}"} for i in range(n)]


class ConcurrencyProbe:
    def __init__(self):
        self.active = 0
        self.peak = 0
        self.calls = 0

    async def run(self, coro_factory):
        self.calls += 1
        self.active += 1
        self.peak = max(self.peak, self.active)
        try:
            await asyncio.sleep(0.01)
            return coro_factory()
        finally:
            self.active -= 1


@pytest.fixture
def ai_on(monkeypatch):
    monkeypatch.setattr(ai_director.ai_client, "is_available", lambda: True)


@pytest.mark.asyncio
async def test_retranslate_splits_large_sets_into_parallel_batches(monkeypatch, ai_on):
    probe = ConcurrencyProbe()

    async def fake_chat_text(system, user):
        def answer():
            nums = re.findall(r"^\[(\d+)\]", user, re.M)
            return "\n".join(f"[{n}] vi {n}" for n in nums)
        return await probe.run(answer)

    monkeypatch.setattr(ai_director.ai_client, "chat_text", fake_chat_text)
    items = [{"idx": i, "text": f"Line {i}", "budget": 6} for i in range(130)]

    out = await ai_director._retranslate(items, "default", "")

    assert probe.calls == 3  # 50 + 50 + 30
    assert probe.peak > 1
    assert sorted(out) == list(range(130))
    # Đánh số cục bộ theo từng khúc vẫn map đúng về idx gốc.
    assert out[0] == "vi 1" and out[129] == "vi 30"


@pytest.mark.asyncio
async def test_judge_runs_per_chunk_in_parallel_and_merges_flags(monkeypatch, ai_on):
    probe = ConcurrencyProbe()
    judged_numbers = []

    async def fake_chat_json(system, user):
        def answer():
            nums = [int(n) for n in re.findall(r"^\[(\d+)\] EN:", user, re.M)]
            judged_numbers.extend(nums)
            # Mỗi khúc gắn cờ câu đầu tiên của nó (đánh số toàn cục).
            return {"flagged": [{"n": nums[0]}]}
        return await probe.run(answer)

    retranslated = []

    async def fake_retranslate(items, content_mode, extra_guidance):
        retranslated.extend(it["idx"] for it in items)
        return {it["idx"]: f"sửa {it['idx']}" for it in items}

    monkeypatch.setattr(ai_director.ai_client, "chat_json", fake_chat_json)
    monkeypatch.setattr(ai_director, "_retranslate", fake_retranslate)
    n = ai_director._JUDGE_BATCH * 3
    segments = _segments(n)
    translations = [f"vi {i}" for i in range(n)]

    out = await ai_director.judge_and_refine(segments, translations, "default")

    assert probe.calls == 3
    assert probe.peak > 1
    assert sorted(judged_numbers) == list(range(1, n + 1))  # mọi câu được chấm đúng 1 lần
    firsts = [0, ai_director._JUDGE_BATCH, ai_director._JUDGE_BATCH * 2]
    assert retranslated == firsts
    assert [out[i] for i in firsts] == [f"sửa {i}" for i in firsts]
    assert out[1] == "vi 1"


@pytest.mark.asyncio
async def test_judge_ignores_numbers_outside_its_chunk(monkeypatch, ai_on):
    async def fake_chat_json(system, user):
        return {"flagged": [{"n": 99999}, {"n": "abc"}]}

    async def fake_retranslate(items, content_mode, extra_guidance):
        raise AssertionError("không được dịch lại câu ngoài phạm vi")

    monkeypatch.setattr(ai_director.ai_client, "chat_json", fake_chat_json)
    monkeypatch.setattr(ai_director, "_retranslate", fake_retranslate)
    segments = _segments(5)
    translations = [f"vi {i}" for i in range(5)]

    assert await ai_director.judge_and_refine(segments, translations, "default") == translations


@pytest.mark.asyncio
async def test_one_failing_judge_chunk_does_not_drop_the_others(monkeypatch, ai_on):
    calls = {"n": 0}

    async def flaky_chat_json(system, user):
        calls["n"] += 1
        nums = [int(n) for n in re.findall(r"^\[(\d+)\] EN:", user, re.M)]
        if nums[0] == 1:
            raise RuntimeError("timeout")
        return {"flagged": [{"n": nums[0]}]}

    async def fake_retranslate(items, content_mode, extra_guidance):
        return {it["idx"]: "sửa" for it in items}

    monkeypatch.setattr(ai_director.ai_client, "chat_json", flaky_chat_json)
    monkeypatch.setattr(ai_director, "_retranslate", fake_retranslate)
    n = ai_director._JUDGE_BATCH * 2
    out = await ai_director.judge_and_refine(_segments(n), [f"vi {i}" for i in range(n)], "default")

    assert calls["n"] == 2
    assert out[ai_director._JUDGE_BATCH] == "sửa"
    assert out[0] == "vi 0"
