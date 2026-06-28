"""Tests for Naturalness Director (Phase 1-5).

Phase 1: _modulation_cosine, _measure_naturalness (quality_metrics.py)
Phase 2: check_speakability, _count_vi_syllables (ai_director.py)
Phase 3: score_lite_naturalness (dub_helpers.py)
Phase 5: solve_timeline, TimelineSlot (timeline_solver.py)
Phase 4: diarization_whisperx module (is_enabled, fail-open)
"""

import math
import os
import unittest
from unittest.mock import MagicMock, patch

import numpy as np


# ─── Phase 1: Modulation cosine ───────────────────────────────────────────────

class TestModulationCosine(unittest.TestCase):
    def _call(self, a, b, hop_ms=10.0):
        from app.quality_metrics import _modulation_cosine
        return _modulation_cosine(np.array(a), np.array(b), hop_ms)

    def test_identical_signals_returns_one(self):
        sig = [1.0, 2.0, 1.5, 0.8, 1.2, 0.9, 1.1, 2.0, 1.3, 0.7,
               1.4, 1.6, 1.8, 0.6, 1.0, 1.9, 2.1, 0.5, 1.7, 1.3]
        result = self._call(sig, sig)
        self.assertAlmostEqual(result, 1.0, places=3)

    def test_zero_signal_returns_nan(self):
        sig = [0.0] * 20
        result = self._call(sig, sig)
        self.assertTrue(math.isnan(result))

    def test_too_short_returns_nan(self):
        result = self._call([1.0, 2.0, 1.5], [1.0, 2.0, 1.5])
        self.assertTrue(math.isnan(result))

    def test_modulated_signals_valid_range(self):
        # Signals with modulation energy in 1-8 Hz band should return valid [0,1]
        n = 100
        t = np.linspace(0, n / 100.0, n)
        a = np.abs(np.sin(2 * np.pi * 3.0 * t)) + 0.1
        b = np.abs(np.sin(2 * np.pi * 6.0 * t)) + 0.1  # different frequency
        result = self._call(list(a), list(b))
        # Different frequencies → lower cosine similarity but still valid
        self.assertFalse(math.isnan(result))
        self.assertGreaterEqual(result, 0.0)
        self.assertLessEqual(result, 1.0)

    def test_different_length_arrays_handled(self):
        # Use signals with actual modulation in 1-8 Hz band (4 Hz @ sr_mod=100 Hz)
        n = 100
        t = np.linspace(0, n / 100.0, n)
        a = np.abs(np.sin(2 * np.pi * 4.0 * t)) + 0.01  # 4 Hz modulation
        b = np.abs(np.sin(2 * np.pi * 4.0 * t + 0.5)) + 0.01  # same freq, phase shift
        result = self._call(list(a), list(b[:80]))  # different lengths
        self.assertFalse(math.isnan(result))
        self.assertGreaterEqual(result, 0.0)
        self.assertLessEqual(result, 1.0)


# ─── Phase 1: _measure_naturalness ────────────────────────────────────────────

class TestMeasureNaturalness(unittest.TestCase):
    def _make_cue_timeline(self):
        return [
            {
                "idx": 0,
                "segment_start_ms": 1000,
                "actual_audio_start_ms": 1050,
                "actual_audio_end_ms": 2050,
                "wav_dur_ms": 1000,
                "required_tempo": 1.1,
                "applied_tempo": 1.1,
                "exceeded_cap": False,
                "is_non_speech": False,
                "text_en": "Hello world",
                "text_vi": "Xin chào",
            }
        ]

    def test_returns_dict_with_status_when_no_wav_files(self):
        # Without WAV files, function still computes isochrony/sync/tone from cue metadata.
        # rhythm_sync and pause_match are skipped; function may still return "ok" with partial data.
        from app.quality_metrics import _measure_naturalness
        result = _measure_naturalness(self._make_cue_timeline(), "/nonexist_orig.wav", "/nonexist_vi.wav")
        self.assertIsInstance(result, dict)
        self.assertIn("status", result)
        # status must be "ok" or "unavailable", never a crash
        self.assertIn(result["status"], ("ok", "unavailable", "warning", "poor"))

    def test_returns_dict_structure(self):
        from app.quality_metrics import _measure_naturalness
        result = _measure_naturalness(self._make_cue_timeline(), "/nonexist.wav", "/nonexist.wav")
        self.assertIsInstance(result, dict)
        self.assertIn("status", result)

    def test_never_returns_zero_score(self):
        """Fail-open: missing data must not return 0.0 (reads as 'perfect')."""
        from app.quality_metrics import _measure_naturalness
        result = _measure_naturalness(self._make_cue_timeline(), "/nonexist.wav", "/nonexist.wav")
        score = result.get("naturalness_score")
        # Either unavailable (no score) or score > 0
        if score is not None:
            self.assertGreater(score, 0.0)

    def test_empty_timeline_returns_unavailable(self):
        from app.quality_metrics import _measure_naturalness
        result = _measure_naturalness([], "/any.wav", "/any.wav")
        self.assertEqual(result.get("status"), "unavailable")


# ─── Phase 2: Speakability ────────────────────────────────────────────────────

class TestCountViSyllables(unittest.TestCase):
    def _call(self, text):
        from app.ai_director import _count_vi_syllables
        return _count_vi_syllables(text)

    def test_empty_string(self):
        self.assertEqual(self._call(""), 0)

    def test_single_word(self):
        self.assertEqual(self._call("xin"), 1)

    def test_multiple_words(self):
        # "xin chào thế giới" = 4 words = 4 syllables
        self.assertEqual(self._call("xin chào thế giới"), 4)

    def test_extra_spaces_trimmed(self):
        self.assertEqual(self._call("  xin  chào  "), 2)

    def test_sentence_with_punctuation(self):
        # Punctuation tokens don't count
        result = self._call("xin chào, thế giới!")
        # "xin", "chào,", "thế", "giới!" — 4 tokens but commas/bangs attached
        # The function splits on whitespace, so 4 words
        self.assertEqual(result, 4)


class TestCheckSpeakability(unittest.TestCase):
    def _make_seg(self, start_ms=0, end_ms=3000):
        return {"start": start_ms / 1000.0, "end": end_ms / 1000.0}

    def test_short_text_in_long_slot_ok(self):
        from app.ai_director import check_speakability
        seg = self._make_seg(0, 5000)  # 5 giây
        result = check_speakability(seg, "xin chào")  # 2 syllables, ~5s
        self.assertTrue(result["ok"])
        self.assertFalse(result.get("recommend_shorter", False))

    def test_overlong_text_triggers_recommend_shorter(self):
        from app.ai_director import check_speakability
        seg = self._make_seg(0, 1000)  # 1 giây — rất ngắn
        text = "xin chào bạn đến với khóa học lập trình tiếng Việt rất thú vị và hấp dẫn"
        result = check_speakability(seg, text)
        self.assertFalse(result["ok"])
        self.assertTrue(result.get("recommend_shorter", False))

    def test_score_in_range(self):
        from app.ai_director import check_speakability
        seg = self._make_seg(0, 3000)
        result = check_speakability(seg, "xin chào thế giới")
        self.assertGreaterEqual(result["score"], 0.0)
        self.assertLessEqual(result["score"], 1.0)

    def test_budget_syllables_correct(self):
        from app.ai_director import check_speakability, DEFAULT_TARGET_RATE
        seg = self._make_seg(0, 2000)  # 2 giây
        result = check_speakability(seg, "bất kỳ")
        # budget = max(2.0, dur * rate) = max(2.0, 2.0 * 4.8) = 9.6 → round(9.6) = 10
        expected_budget = round(max(2.0, 2.0 * DEFAULT_TARGET_RATE))
        self.assertEqual(result["budget_syllables"], expected_budget)


# ─── Phase 3: score_lite_naturalness ─────────────────────────────────────────

class TestScoreLiteNaturalness(unittest.TestCase):
    def _call(self, fit):
        from app.dub_helpers import score_lite_naturalness
        return score_lite_naturalness(fit)

    def test_none_returns_half(self):
        self.assertAlmostEqual(self._call(None), 0.5)

    def test_empty_dict_returns_half(self):
        self.assertAlmostEqual(self._call({}), 0.5)

    def test_perfect_tempo_score(self):
        # tempo = 1.0 → isochrony = 1.0, tone_health = 1.0, fit_success = 1.0
        result = self._call({"applied_tempo": 1.0, "exceeded_cap": False})
        self.assertAlmostEqual(result, 1.0, places=2)

    def test_high_tempo_penalized(self):
        # tempo = 1.5 (over cap) → lower score
        high_score = self._call({"applied_tempo": 1.5, "exceeded_cap": True})
        low_score = self._call({"applied_tempo": 1.0, "exceeded_cap": False})
        self.assertLess(high_score, low_score)

    def test_exceeded_cap_reduces_score(self):
        exceeded = self._call({"applied_tempo": 1.3, "exceeded_cap": True})
        not_exceeded = self._call({"applied_tempo": 1.3, "exceeded_cap": False})
        self.assertLess(exceeded, not_exceeded)

    def test_score_in_range(self):
        for tempo in [0.8, 1.0, 1.2, 1.4, 1.6]:
            result = self._call({"applied_tempo": tempo, "exceeded_cap": tempo > 1.5})
            self.assertGreaterEqual(result, 0.0)
            self.assertLessEqual(result, 1.0)

    def test_tone_health_degraded_above_1_3(self):
        # 1.1 → tone_health = 1.0; 1.4 → tone_health < 0.8
        score_safe = self._call({"applied_tempo": 1.1, "exceeded_cap": False})
        score_risky = self._call({"applied_tempo": 1.4, "exceeded_cap": False})
        self.assertGreater(score_safe, score_risky)


# ─── Phase 5: Timeline Solver ─────────────────────────────────────────────────

class TestTimelineSolver(unittest.TestCase):
    def _make_slot(self, idx, start_ms, end_ms, vi_dur_ms=1000):
        from app.timeline_solver import TimelineSlot
        return TimelineSlot(
            idx=idx, seg_start_ms=start_ms, seg_end_ms=end_ms,
            vi_dur_ms=vi_dur_ms,
        )

    def test_single_slot_at_natural_position(self):
        from app.timeline_solver import solve_timeline
        slot = self._make_slot(0, 1000, 3000, vi_dur_ms=1500)
        result = solve_timeline([slot], track_len_ms=60_000)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["idx"], 0)
        self.assertEqual(result[0]["start_ms"], 1000)

    def test_solver_avoids_overlap_when_shift_cost_lower(self):
        # slot 0: 1000-2000 (vi_dur=1000)
        # slot 1 desired=1500 → overlap=500ms → overlap_cost=12.5
        # shift to 2000 → sync_cost=|2000-1500|/100=5.0 < 12.5 → solver prefers 2000
        from app.timeline_solver import solve_timeline
        slots = [
            self._make_slot(0, 1000, 2000, vi_dur_ms=1000),
            self._make_slot(1, 1500, 3000, vi_dur_ms=500),
        ]
        result = solve_timeline(slots, track_len_ms=60_000)
        self.assertEqual(len(result), 2)
        # Solver should shift slot 1 to avoid overlap (shift cost < overlap cost)
        self.assertGreaterEqual(result[1]["start_ms"], result[0]["end_ms"])

    def test_is_overlap_allows_intentional_overlap(self):
        from app.timeline_solver import TimelineSlot, solve_timeline
        slots = [
            TimelineSlot(idx=0, seg_start_ms=1000, seg_end_ms=3000, vi_dur_ms=2000),
            TimelineSlot(idx=1, seg_start_ms=1500, seg_end_ms=3000, vi_dur_ms=500,
                         is_overlap=True),
        ]
        result = solve_timeline(slots, track_len_ms=60_000)
        # Intentional overlap: slot 1 CAN land at 1500 even though it overlaps slot 0
        self.assertEqual(result[1]["start_ms"], 1500)

    def test_result_aligned_to_indices(self):
        from app.timeline_solver import solve_timeline
        slots = [self._make_slot(i, i * 2000, i * 2000 + 1000) for i in range(5)]
        result = solve_timeline(slots, track_len_ms=60_000)
        self.assertEqual(len(result), 5)
        for i, r in enumerate(result):
            self.assertEqual(r["idx"], i)

    def test_end_ms_equals_start_plus_dur(self):
        from app.timeline_solver import solve_timeline
        slot = self._make_slot(0, 1000, 3000, vi_dur_ms=1200)
        result = solve_timeline([slot], track_len_ms=60_000)
        self.assertEqual(result[0]["end_ms"], result[0]["start_ms"] + 1200)

    def test_clamped_to_track_length(self):
        from app.timeline_solver import solve_timeline
        # Slot starts right before end of track
        slot = self._make_slot(0, 59_500, 60_000, vi_dur_ms=2000)
        result = solve_timeline([slot], track_len_ms=60_000)
        self.assertLessEqual(result[0]["end_ms"], 60_000)

    def test_is_enabled_off_by_default(self):
        from app.timeline_solver import is_enabled
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("TIMELINE_SOLVER", None)
            self.assertFalse(is_enabled())

    def test_is_enabled_on_when_env_set(self):
        from app.timeline_solver import is_enabled
        with patch.dict(os.environ, {"TIMELINE_SOLVER": "1"}):
            self.assertTrue(is_enabled())

    def test_empty_slots_returns_empty(self):
        from app.timeline_solver import solve_timeline
        result = solve_timeline([], track_len_ms=60_000)
        self.assertEqual(result, [])


# ─── Phase 4: diarization_whisperx (fail-open) ───────────────────────────────

class TestDiarizationWhisperX(unittest.TestCase):
    def test_is_enabled_false_by_default(self):
        from app.diarization_whisperx import is_enabled
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("DIARIZATION_BACKEND", None)
            self.assertFalse(is_enabled())

    def test_is_enabled_true_when_set_and_package_available(self):
        from app import diarization_whisperx as dw
        orig = dw._WHISPERX_AVAILABLE
        try:
            dw._WHISPERX_AVAILABLE = True
            with patch.dict(os.environ, {"DIARIZATION_BACKEND": "whisperx"}):
                self.assertTrue(dw.is_enabled())
        finally:
            dw._WHISPERX_AVAILABLE = orig

    def test_diarize_audio_returns_none_when_disabled(self):
        from app.diarization_whisperx import diarize_audio
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("DIARIZATION_BACKEND", None)
            result = diarize_audio("/some/audio.wav")
            self.assertIsNone(result)

    def test_enrich_segments_returns_original_when_disabled(self):
        from app.diarization_whisperx import enrich_segments_with_speakers
        segs = [{"start": 0.0, "end": 1.0, "text": "hello"}]
        result = enrich_segments_with_speakers(segs, "/any.wav")
        # Same list (may be copy but same content)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["text"], "hello")

    def test_diarize_audio_fail_open_on_error(self):
        """Even if enabled, bad audio path should return None (not raise)."""
        from app import diarization_whisperx as dw
        orig = dw._WHISPERX_AVAILABLE
        try:
            dw._WHISPERX_AVAILABLE = True
            with patch.dict(os.environ, {"DIARIZATION_BACKEND": "whisperx"}):
                # Mock whisperx to raise
                mock_wx = MagicMock()
                mock_wx.load_model.side_effect = RuntimeError("no model")
                dw._whisperx = mock_wx
                result = dw.diarize_audio("/nonexist.wav")
                self.assertIsNone(result)
        finally:
            dw._WHISPERX_AVAILABLE = orig


if __name__ == "__main__":
    unittest.main()
