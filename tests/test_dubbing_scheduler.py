import asyncio

import pytest

from app.dubbing import (
    TTSScheduler,
    get_scheduler,
    register_scheduler,
    synthesize_tts_parallel,
    unregister_scheduler,
)


def test_scheduler_default_order_is_chronological():
    sched = TTSScheduler([0, 1, 2, 3, 4])
    popped = [sched.pop_next() for _ in range(5)]
    assert popped == [0, 1, 2, 3, 4]
    assert sched.pop_next() is None


def test_scheduler_bump_moves_indices_to_front_preserving_order():
    sched = TTSScheduler([0, 1, 2, 3, 4, 5])
    moved = sched.bump([4, 2])
    assert moved == [4, 2]
    popped = [sched.pop_next() for _ in range(6)]
    assert popped == [4, 2, 0, 1, 3, 5]


def test_scheduler_remembers_bumped_indices_for_unthrottled_export():
    """run_live_sync_job exports immediately when a bumped cue finishes —
    a viewer is paused waiting on it — so bump() must remember what it moved
    (only what was actually pending)."""
    sched = TTSScheduler([0, 1, 2, 3, 4, 5])
    sched.pop_next()  # 0 in flight: not movable
    sched.bump([0, 4, 5])
    assert sched.bumped == {4, 5}
    sched.pop_next()  # 4
    sched.bump([2])
    assert sched.bumped == {2, 4, 5}


def test_scheduler_bump_ignores_already_done_or_in_flight_indices():
    sched = TTSScheduler([0, 1, 2, 3])
    sched.pop_next()  # 0 is now "in flight" (removed from pending)
    sched.done.add(0)
    moved = sched.bump([0, 2])
    assert moved == [2]  # 0 is not pending anymore, silently skipped
    popped = [sched.pop_next() for _ in range(3)]
    assert popped == [2, 1, 3]


def test_scheduler_bump_with_no_matching_pending_indices_is_a_noop():
    sched = TTSScheduler([0, 1])
    sched.pop_next()
    sched.pop_next()
    assert sched.bump([0, 1]) == []


def test_scheduler_is_pending():
    sched = TTSScheduler([0, 1, 2])
    assert sched.is_pending(1) is True
    sched.pop_next()
    assert sched.is_pending(0) is False


def test_scheduler_tracks_in_flight_indices():
    sched = TTSScheduler([0, 1, 2])
    assert sched.processing_indices() == []
    sched.mark_processing(1)
    sched.mark_processing(2)
    assert sched.processing_indices() == [1, 2]
    sched.mark_done(1)
    assert sched.processing_indices() == [2]
    assert 1 in sched.done


def test_register_get_unregister_scheduler_roundtrip():
    sched = TTSScheduler([0, 1])
    register_scheduler("sync-abc", sched)
    assert get_scheduler("sync-abc") is sched
    unregister_scheduler("sync-abc")
    assert get_scheduler("sync-abc") is None


def test_get_scheduler_returns_none_for_unknown_key():
    assert get_scheduler("does-not-exist") is None


@pytest.mark.asyncio
async def test_synthesize_tts_parallel_registers_and_unregisters_scheduler(monkeypatch):
    from app import dubbing

    async def fake_synthesize_and_fit(i, seg, vi_text, ffmpeg_exe, work_dir, stretch_sem,
                                       engine, prosody_ctx, max_tempo, voice_directive=None,
                                       voice_name=None, video_id=None, active_subprocesses=None):
        await asyncio.sleep(0)
        return (i * 1000, 500, f"fake_{i}.wav", 0, {})

    monkeypatch.setattr(dubbing, "synthesize_and_fit", fake_synthesize_and_fit)

    segments = [{"start": i, "end": i + 1, "text": f"seg {i}"} for i in range(5)]
    translations = [f"vi {i}" for i in range(5)]

    seen_order = []
    seen_processing = []

    async def on_done(idx, res):
        seen_order.append(idx)

    async def on_start(idx):
        sched = get_scheduler("test-sync-id")
        assert sched is not None
        seen_processing.append((idx, sched.processing_indices()))

    results = await synthesize_tts_parallel(
        segments, translations, "ffmpeg", "/tmp/work",
        scheduler_key="test-sync-id", on_segment_start=on_start, on_segment_done=on_done,
    )

    assert len(results) == 5
    assert all(r is not None for r in results)
    assert seen_order == [0, 1, 2, 3, 4]  # default worker pool + chronological queue -> in order
    assert seen_processing
    assert all(idx in processing for idx, processing in seen_processing)
    assert get_scheduler("test-sync-id") is None  # unregistered after completion


@pytest.mark.asyncio
async def test_synthesize_tts_parallel_bump_reprioritizes_mid_run(monkeypatch):
    from app import dubbing

    release_first = asyncio.Event()

    async def fake_synthesize_and_fit(i, seg, vi_text, ffmpeg_exe, work_dir, stretch_sem,
                                       engine, prosody_ctx, max_tempo, voice_directive=None,
                                       voice_name=None, video_id=None, active_subprocesses=None):
        if i == 0:
            # Hold segment 0 "in flight" long enough to bump priority for
            # a later segment before segment 1+ would naturally start.
            await release_first.wait()
        return (i * 1000, 500, f"fake_{i}.wav", 0, {})

    monkeypatch.setattr(dubbing, "synthesize_and_fit", fake_synthesize_and_fit)

    segments = [{"start": i, "end": i + 1, "text": f"seg {i}"} for i in range(4)]
    translations = [f"vi {i}" for i in range(4)]

    async def bump_after_delay():
        await asyncio.sleep(0.05)
        sched = get_scheduler("bump-sync-id")
        assert sched is not None
        sched.bump([3])
        release_first.set()

    bump_task = asyncio.create_task(bump_after_delay())

    results = await synthesize_tts_parallel(
        segments, translations, "ffmpeg", "/tmp/work",
        scheduler_key="bump-sync-id",
    )
    await bump_task

    assert len(results) == 4
    assert all(r is not None for r in results)


@pytest.mark.asyncio
async def test_lpt_sorts_batch_mode_longest_translation_first(monkeypatch):
    """Batch mode (no scheduler_key): LPT should process the longest
    translated line first, regardless of its original chronological index."""
    from app import dubbing

    monkeypatch.setenv("TTS_LPT", "1")
    seen_order = []

    async def fake_synthesize_and_fit(i, seg, vi_text, ffmpeg_exe, work_dir, stretch_sem,
                                       engine, prosody_ctx, max_tempo, voice_directive=None,
                                       voice_name=None, video_id=None, active_subprocesses=None):
        seen_order.append(i)
        return (i * 1000, 500, f"fake_{i}.wav", 0, {})

    monkeypatch.setattr(dubbing, "synthesize_and_fit", fake_synthesize_and_fit)

    segments = [{"start": i, "end": i + 1, "text": f"seg {i}"} for i in range(4)]
    # Index 0 has the shortest text, index 2 the longest — LPT should start
    # index 2 (and finish the whole batch) without waiting behind index 0.
    translations = ["short", "medium len", "the very longest translation here", "mid"]

    # Force a single worker so processing order is exactly the pop order.
    monkeypatch.setattr(dubbing, "vieneu_effective_workers", lambda: 1)

    results = await synthesize_tts_parallel(
        segments, translations, "ffmpeg", "/tmp/work",
    )

    assert len(results) == 4
    assert seen_order[0] == 2  # longest translation processed first


@pytest.mark.asyncio
async def test_lpt_disabled_keeps_chronological_batch_order(monkeypatch):
    from app import dubbing

    monkeypatch.setenv("TTS_LPT", "0")
    seen_order = []

    async def fake_synthesize_and_fit(i, seg, vi_text, ffmpeg_exe, work_dir, stretch_sem,
                                       engine, prosody_ctx, max_tempo, voice_directive=None,
                                       voice_name=None, video_id=None, active_subprocesses=None):
        seen_order.append(i)
        return (i * 1000, 500, f"fake_{i}.wav", 0, {})

    monkeypatch.setattr(dubbing, "synthesize_and_fit", fake_synthesize_and_fit)
    monkeypatch.setattr(dubbing, "vieneu_effective_workers", lambda: 1)

    segments = [{"start": i, "end": i + 1, "text": f"seg {i}"} for i in range(4)]
    translations = ["short", "medium len", "the very longest translation here", "mid"]

    results = await synthesize_tts_parallel(
        segments, translations, "ffmpeg", "/tmp/work",
    )

    assert len(results) == 4
    assert seen_order == [0, 1, 2, 3]


@pytest.mark.asyncio
async def test_lpt_does_not_apply_when_scheduler_key_given(monkeypatch):
    """Live-sync always passes a scheduler_key and must stay chronological —
    LPT must never reorder that path even if TTS_LPT=1."""
    from app import dubbing

    monkeypatch.setenv("TTS_LPT", "1")
    seen_order = []

    async def fake_synthesize_and_fit(i, seg, vi_text, ffmpeg_exe, work_dir, stretch_sem,
                                       engine, prosody_ctx, max_tempo, voice_directive=None,
                                       voice_name=None, video_id=None, active_subprocesses=None):
        seen_order.append(i)
        return (i * 1000, 500, f"fake_{i}.wav", 0, {})

    monkeypatch.setattr(dubbing, "synthesize_and_fit", fake_synthesize_and_fit)
    monkeypatch.setattr(dubbing, "vieneu_effective_workers", lambda: 1)

    segments = [{"start": i, "end": i + 1, "text": f"seg {i}"} for i in range(4)]
    translations = ["short", "medium len", "the very longest translation here", "mid"]

    results = await synthesize_tts_parallel(
        segments, translations, "ffmpeg", "/tmp/work",
        scheduler_key="live-sync-order-check",
    )

    assert len(results) == 4
    assert seen_order == [0, 1, 2, 3]
