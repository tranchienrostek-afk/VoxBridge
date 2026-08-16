"""Unit tests for the quality metrics calculations (P0)."""

import os
import unittest
from unittest.mock import patch, MagicMock
import pytest

from app.quality_metrics import (
    calculate_wer,
    calculate_ebur128,
    calculate_clipping,
    run_all_quality_metrics,
    _calculate_variance
)

class TestQualityMetrics(unittest.TestCase):
    
    def test_calculate_wer_exact_match(self):
        """Test WER when reference and hypothesis match exactly."""
        ref = "chào mừng bạn đến với khóa học"
        hyp = "chào mừng bạn đến với khóa học"
        self.assertEqual(calculate_wer(ref, hyp), 0.0)
        
    def test_calculate_wer_empty(self):
        """Test WER with empty values."""
        self.assertEqual(calculate_wer("", ""), 0.0)
        self.assertEqual(calculate_wer("hello", ""), 1.0)
        self.assertEqual(calculate_wer("", "world"), 1.0)
        
    def test_calculate_wer_differences(self):
        """Test WER with insertions, deletions, substitutions."""
        ref = "chào mừng bạn đến với khóa học"
        # 1 substitution (chào -> hello), 1 insertion (mới), 1 deletion (học)
        hyp = "hello mừng bạn đến mới với khóa"
        # ref words: ['chào', 'mừng', 'bạn', 'đến', 'với', 'khóa', 'học'] -> 7 words
        # distance: 3.0
        # expected wer: 3 / 7 = ~0.4285
        wer = calculate_wer(ref, hyp)
        self.assertAlmostEqual(wer, 3 / 7, places=4)

    @patch("subprocess.run")
    def test_calculate_ebur128_parsing(self, mock_run):
        """Test that ebur128 output parsing extracts the correct metrics."""
        mock_stderr = """
[Parsed_ebur128_0 @ 000001802ecec700] Summary:

  Integrated loudness:
    I:         -23.1 LUFS
    Threshold: -33.5 LUFS

  Loudness range:
    LRA:        10.5 LU
    Threshold: -43.8 LUFS
    LRA low:   -30.0 LUFS
    LRA high:  -19.5 LUFS

  True peak:
    Peak:       -1.5 dBFS
"""
        mock_proc = MagicMock()
        mock_proc.stderr = mock_stderr
        mock_run.return_value = mock_proc
        
        metrics = calculate_ebur128("dummy_audio.wav", ffmpeg_exe="ffmpeg")
        self.assertEqual(metrics["integrated_loudness"], -23.1)
        self.assertEqual(metrics["loudness_range"], 10.5)
        self.assertEqual(metrics["true_peak"], -1.5)

    @patch("subprocess.run")
    def test_calculate_clipping_parsing(self, mock_run):
        """Test that astats output parsing extracts the correct clipping metrics."""
        mock_stderr = """
[Parsed_astats_0 @ 000001e8eb0a1d00] Channel: 1
[Parsed_astats_0 @ 000001e8eb0a1d00] Peak level dB: -0.000000
[Parsed_astats_0 @ 000001e8eb0a1d00] Flat factor: 0.050000
[Parsed_astats_0 @ 000001e8eb0a1d00] Peak count: 120.000000
"""
        mock_proc = MagicMock()
        mock_proc.stderr = mock_stderr
        mock_run.return_value = mock_proc
        
        metrics = calculate_clipping("dummy_audio.wav", ffmpeg_exe="ffmpeg")
        self.assertEqual(metrics["clipping_count"], 120)
        self.assertEqual(metrics["flat_factor"], 0.05)
        self.assertEqual(metrics["peak_level_db"], -0.0)

    def test_calculate_variance(self):
        """Test the variance helper."""
        self.assertEqual(_calculate_variance([]), 0.0)
        self.assertEqual(_calculate_variance([5.0]), 0.0)
        
        # samples: [2, 4, 4, 4, 5, 5, 7, 9]
        # mean: 5
        # sum((x - 5)^2) = 9 + 1 + 1 + 1 + 0 + 0 + 4 + 16 = 32
        # variance: 32 / 7 = 4.5714
        samples = [2.0, 4.0, 4.0, 4.0, 5.0, 5.0, 7.0, 9.0]
        self.assertAlmostEqual(_calculate_variance(samples), 32 / 7, places=4)

    @patch("app.quality_metrics.load_artifact")
    @patch("os.path.exists")
    def test_run_all_quality_metrics(self, mock_exists, mock_load):
        """Test full metrics suite runner with mock timeline."""
        # Setup mock artifacts
        mock_timeline = [
            {
                "idx": 0,
                "text_en": "Hello world",
                "text_vi": "Xin chào thế giới",
                "segment_start_ms": 1000,
                "actual_audio_start_ms": 1050,  # 50ms offset
                "actual_audio_end_ms": 2000,
                "wav_dur_ms": 900,
                "required_tempo": 1.0,
                "applied_tempo": 1.0,
                "exceeded_cap": False,
                "shift_reason": "snap",
                "is_non_speech": False
            },
            {
                "idx": 1,
                "text_en": "This is a test",
                "text_vi": "Đây là bài kiểm tra",
                "segment_start_ms": 3000,
                "actual_audio_start_ms": 3250,  # 250ms offset (violates normal)
                "actual_audio_end_ms": 4500,
                "wav_dur_ms": 1200,
                "required_tempo": 1.45,
                "applied_tempo": 1.35,
                "exceeded_cap": True,  # tempo overflow
                "shift_reason": "overlap_shift",
                "is_non_speech": False
            }
        ]
        
        # We Mock load_artifact to return the timeline for cue_timeline, None for episode_plan
        mock_load.side_effect = lambda run_dir, name: mock_timeline if name == "cue_timeline" else None
        # Mock file exists to return False for wavs so we skip EBU/Astats calculations
        mock_exists.return_value = False
        
        res = run_all_quality_metrics("dummy_run_dir")
        
        # Assert sync offset distribution and metrics
        sync = res["sync_offset"]
        self.assertEqual(sync["violations_closeup"], 0)
        self.assertEqual(sync["violations_normal"], 1)  # the 250ms offset turn 1
        self.assertEqual(sync["max_offset_ms"], 250)
        self.assertEqual(sync["mean_offset_ms"], 150.0) # (50 + 250) / 2
        
        # Assert tempo overflow
        tempo = res["tempo_overflow"]
        self.assertEqual(tempo["overflow_count"], 1)
        self.assertEqual(tempo["overflow_rate"], 0.5)
        
        # Assert missing lines
        missing = res["missing_line"]
        self.assertEqual(missing["missing_count"], 0)
        self.assertEqual(missing["missing_rate"], 0.0)

    @patch("app.quality_metrics.load_artifact")
    @patch("os.path.exists")
    def test_run_all_quality_metrics_translation_errors(self, mock_exists, mock_load):
        """Test that translation errors in cue_timeline are detected by run_all_quality_metrics."""
        mock_timeline = [
            {
                "idx": 0,
                "text_en": "Hello world",
                "text_vi": "Hello world",  # english_unchanged
                "segment_start_ms": 1000,
                "actual_audio_start_ms": 1050,
                "actual_audio_end_ms": 2000,
                "is_non_speech": False
            },
            {
                "idx": 1,
                "text_en": "This is a test",
                "text_vi": "",  # missing_translation
                "segment_start_ms": 3000,
                "actual_audio_start_ms": 3250,
                "actual_audio_end_ms": 4500,
                "is_non_speech": False
            }
        ]
        mock_load.side_effect = lambda run_dir, name: mock_timeline if name == "cue_timeline" else None
        mock_exists.return_value = False
        
        res = run_all_quality_metrics("dummy_run_dir")
        t_quality = res["translation_quality"]
        self.assertEqual(t_quality["status"], "ok")
        self.assertEqual(t_quality["english_unchanged"], 1)
        self.assertEqual(t_quality["missing"], 1)
        self.assertEqual(t_quality["total_speech_cues"], 2)

    def test_split_non_speech_from_speech(self):
        """Test split_non_speech_from_speech splits bracketed effects from text."""
        from app.dub_helpers import split_non_speech_from_speech
        
        # 1. No non-speech
        segs = [{"start": 0.0, "end": 2.0, "text": "Hello world"}]
        res = split_non_speech_from_speech(segs)
        self.assertEqual(len(res), 1)
        self.assertEqual(res[0]["text"], "Hello world")
        
        # 2. Pure non-speech
        segs = [{"start": 0.0, "end": 2.0, "text": "[Music]"}]
        res = split_non_speech_from_speech(segs)
        self.assertEqual(len(res), 1)
        self.assertEqual(res[0]["text"], "[Music]")
        
        # 3. Mixed non-speech and speech
        segs = [{"start": 0.0, "end": 3.0, "text": "[Music] Hello everyone"}]
        res = split_non_speech_from_speech(segs)
        self.assertEqual(len(res), 2)
        self.assertEqual(res[0]["text"], "[Music]")
        # 7 chars out of 21 total chars -> 1/3 duration = 1.0s
        self.assertAlmostEqual(res[0]["end"], 1.0)
        self.assertEqual(res[1]["text"], "Hello everyone")
        self.assertAlmostEqual(res[1]["start"], 1.0)
        self.assertAlmostEqual(res[1]["end"], 3.0)

    def test_audit_transcript(self):
        """Test audit_transcript checks cleanliness of input segments."""
        from app.ai_director import audit_transcript

        # 1. Good transcript
        segs = [
            {"text": "Hello"},
            {"text": "Welcome to the class"}
        ]
        res = audit_transcript(segs)
        self.assertTrue(res["clean"])
        self.assertEqual(len(res["findings"]), 0)

        # 2. Empty transcript
        res = audit_transcript([])
        self.assertFalse(res["clean"])

        # 3. Too many empty segments
        segs = [
            {"text": "Hello"},
            {"text": ""},
            {"text": "  "}
        ]
        res = audit_transcript(segs)
        self.assertFalse(res["clean"])
        self.assertTrue(any("rỗng" in f for f in res["findings"]))

    def test_run_all_quality_metrics_status_fields(self):
        """Đảm bảo run_all_quality_metrics trả về 'status' field trên mọi nhóm chỉ số."""
        from unittest.mock import patch
        with patch("app.quality_metrics.load_artifact") as mock_load, \
             patch("os.path.exists", return_value=False):
            mock_load.side_effect = lambda run_dir, name: [] if name == "cue_timeline" else None
            res = run_all_quality_metrics("dummy_run_dir")

        # Khi cue_timeline rỗng và audio không tồn tại → timing metrics phải có status unavailable
        for key in ("sync_offset", "tempo_overflow", "missing_line"):
            self.assertIn("status", res[key], f"'{key}' thiếu 'status' field")
            self.assertEqual(res[key]["status"], "unavailable",
                             f"'{key}' phải là unavailable khi không có dữ liệu, không được trả 0.0")
        for key in ("loudness", "clipping", "consistency", "dialogue_intelligibility"):
            self.assertIn("status", res[key], f"'{key}' thiếu 'status' field")
            self.assertEqual(res[key]["status"], "unavailable")


class TestSuccessGates(unittest.TestCase):
    """Integration tests cho check_success_gates (PASS/FAIL/INSUFFICIENT_DATA).

    Bug gốc: gate N/A (dữ liệu rỗng) vẫn cho quyết định PASS — nguy hiểm như
    nhiệt kế kẹt ở 36.5°C. Các test này khóa hành vi đúng.
    """

    @classmethod
    def setUpClass(cls):
        import importlib.util
        _root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        _spec = importlib.util.spec_from_file_location(
            "run_quality_report",
            os.path.join(_root, "validation", "run_quality_report.py"),
        )
        _mod = importlib.util.module_from_spec(_spec)
        _spec.loader.exec_module(_mod)
        cls.check_gates = staticmethod(_mod.check_success_gates)

    def _ok_metrics(self, lufs=-22.0, tp=-3.0, clips=0, closeup_v=0, normal_v=0, missing=0, overflow=0, t_unchanged=0, t_missing=0, t_status="ok"):
        return {
            "loudness": {"status": "ok", "integrated_loudness": lufs, "true_peak": tp},
            "clipping": {"status": "ok", "clipping_count": clips},
            "sync_offset": {"status": "ok", "violations_closeup": closeup_v, "violations_normal": normal_v},
            "missing_line": {"status": "ok", "missing_count": missing},
            "tempo_overflow": {"status": "ok", "overflow_count": overflow},
            "translation_quality": {
                "status": t_status,
                "english_unchanged": t_unchanged,
                "missing": t_missing,
                "leakage": 0,
                "over_budget": 0,
                "total_speech_cues": 10
            }
        }

    def test_pass_when_all_gates_ok(self):
        gates = self.check_gates(self._ok_metrics())
        self.assertEqual(gates["decision"], "PASS")

    def test_fail_on_clipping(self):
        gates = self.check_gates(self._ok_metrics(clips=5))
        self.assertEqual(gates["decision"], "FAIL")
        self.assertEqual(gates["clipping"]["status"], "FAIL")

    def test_fail_on_loudness_out_of_range(self):
        gates = self.check_gates(self._ok_metrics(lufs=-16.0))  # tooải loud
        self.assertEqual(gates["decision"], "FAIL")

    def test_fail_on_sync_closeup_violations(self):
        gates = self.check_gates(self._ok_metrics(closeup_v=2))
        self.assertEqual(gates["decision"], "FAIL")

    def test_insufficient_data_when_loudness_unavailable(self):
        """Thiếu audio stem → loudness N/A → INSUFFICIENT_DATA, không được PASS."""
        metrics = self._ok_metrics()
        metrics["loudness"] = {"status": "unavailable", "reason": "thiếu file"}
        metrics["clipping"] = {"status": "unavailable", "reason": "thiếu file"}
        gates = self.check_gates(metrics)
        self.assertEqual(
            gates["decision"], "INSUFFICIENT_DATA",
            "PASS từ dữ liệu rỗng là silent bug — phải INSUFFICIENT_DATA",
        )

    def test_insufficient_data_when_sync_unavailable(self):
        """Không có cue_timeline → sync N/A → INSUFFICIENT_DATA."""
        metrics = self._ok_metrics()
        metrics["sync_offset"] = {"status": "unavailable"}
        metrics["missing_line"] = {"status": "unavailable"}
        metrics["tempo_overflow"] = {"status": "unavailable"}
        gates = self.check_gates(metrics)
        self.assertEqual(gates["decision"], "INSUFFICIENT_DATA")

    def test_fail_beats_insufficient_data(self):
        """FAIL > INSUFFICIENT_DATA khi cả hai xảy ra đồng thời."""
        metrics = self._ok_metrics()
        metrics["loudness"] = {"status": "unavailable", "reason": "thiếu file"}
        metrics["clipping"] = {"status": "unavailable", "reason": "thiếu file"}
        metrics["sync_offset"] = {"status": "ok", "violations_closeup": 3, "violations_normal": 0}
        gates = self.check_gates(metrics)
        self.assertEqual(gates["decision"], "FAIL",
                         "Khi có FAIL thật, không được downgrade xuống INSUFFICIENT_DATA")

    def test_fail_on_translation_english_unchanged(self):
        gates = self.check_gates(self._ok_metrics(t_unchanged=1))
        self.assertEqual(gates["decision"], "FAIL")
        self.assertEqual(gates["translation_english_unchanged"]["status"], "FAIL")

    def test_fail_on_translation_missing(self):
        gates = self.check_gates(self._ok_metrics(t_missing=1))
        self.assertEqual(gates["decision"], "FAIL")
        self.assertEqual(gates["translation_missing"]["status"], "FAIL")

    def test_insufficient_data_when_translation_quality_unavailable(self):
        gates = self.check_gates(self._ok_metrics(t_status="unavailable"))
        self.assertEqual(gates["decision"], "INSUFFICIENT_DATA")
        self.assertEqual(gates["translation_english_unchanged"]["status"], "N/A")
        self.assertEqual(gates["translation_missing"]["status"], "N/A")

    def test_voice_drift_gate_na_without_tts_quality_events(self):
        gates = self.check_gates(self._ok_metrics())
        self.assertEqual(gates["voice_drift"]["status"], "N/A")
        # voice_drift is warning-only — must never block an otherwise clean PASS.
        self.assertEqual(gates["decision"], "PASS")

    def test_voice_drift_gate_pass_when_zero_events(self):
        metrics = self._ok_metrics()
        metrics["tts_quality_events"] = {
            "tts_quality_event_count": 0, "tts_fallback_count": 0,
            "tts_retake_count": 0, "tts_cue_failed_count": 0,
        }
        gates = self.check_gates(metrics)
        self.assertEqual(gates["voice_drift"]["status"], "PASS")
        self.assertEqual(gates["decision"], "PASS")

    def test_voice_drift_gate_warns_but_does_not_block_release(self):
        metrics = self._ok_metrics()
        metrics["tts_quality_events"] = {
            "tts_quality_event_count": 2, "tts_fallback_count": 1,
            "tts_retake_count": 0, "tts_cue_failed_count": 1,
        }
        gates = self.check_gates(metrics)
        self.assertEqual(gates["voice_drift"]["status"], "WARN")
        self.assertIn("note", gates["voice_drift"])
        # Warning-only: must not flip an otherwise clean run to FAIL.
        self.assertEqual(gates["decision"], "PASS")


# ---------------------------------------------------------------------------
# _measure_naturalness: voice_consistency + f0_continuity (Phase 3)
# ---------------------------------------------------------------------------

import numpy as np
import soundfile as sf

from app.quality_metrics import _measure_naturalness

_NAT_SR = 24000


def _tone(freq: float, duration_s: float, sr: int = _NAT_SR, amplitude: float = 0.4) -> np.ndarray:
    t = np.arange(int(sr * duration_s)) / sr
    return (amplitude * np.sin(2 * np.pi * freq * t)).astype(np.float32)


def _write_stem(path: str, cues_hz: list, cue_ms: int = 500, gap_ms: int = 100, sr: int = _NAT_SR) -> list:
    """Write a WAV made of N back-to-back tones and return the cue_timeline
    entries (idx/actual_audio_start_ms/end_ms/segment_start_ms/applied_tempo)
    needed to slice each tone back out inside _measure_naturalness."""
    chunks = []
    cue_timeline = []
    cursor_ms = 0
    for i, freq in enumerate(cues_hz):
        chunks.append(_tone(freq, cue_ms / 1000.0, sr=sr))
        chunks.append(np.zeros(int(sr * gap_ms / 1000.0), dtype=np.float32))
        cue_timeline.append({
            "idx": i,
            "is_non_speech": False,
            "segment_start_ms": cursor_ms,
            "actual_audio_start_ms": cursor_ms,
            "actual_audio_end_ms": cursor_ms + cue_ms,
            "wav_dur_ms": cue_ms,
            "applied_tempo": 1.0,
        })
        cursor_ms += cue_ms + gap_ms
    audio = np.concatenate(chunks)
    sf.write(path, audio, sr)
    return cue_timeline


def test_measure_naturalness_voice_consistency_high_for_same_timbre(tmp_path):
    orig_wav = str(tmp_path / "orig.wav")
    vi_wav = str(tmp_path / "vi.wav")
    cue_timeline = _write_stem(vi_wav, [150.0, 150.0, 150.0, 150.0])
    _write_stem(orig_wav, [150.0, 150.0, 150.0, 150.0])

    result = _measure_naturalness(cue_timeline, orig_wav, vi_wav)

    assert result["status"] == "ok"
    assert result["metrics"]["voice_consistency"] is not None
    assert result["metrics"]["voice_consistency"] > 0.9
    assert result["voice_consistency_outliers"] == []


def test_measure_naturalness_voice_consistency_flags_outlier_cue(tmp_path):
    orig_wav = str(tmp_path / "orig.wav")
    vi_wav = str(tmp_path / "vi.wav")
    # Cue 3 uses a very different tone — simulates an edge_tts voice swap
    # slipping into an otherwise single-VieNeu-voiced video.
    cue_timeline = _write_stem(vi_wav, [150.0, 150.0, 150.0, 900.0])
    _write_stem(orig_wav, [150.0, 150.0, 150.0, 900.0])

    result = _measure_naturalness(cue_timeline, orig_wav, vi_wav)

    assert result["status"] == "ok"
    assert 3 in result["voice_consistency_outliers"]


def test_measure_naturalness_f0_continuity_high_for_stable_pitch(tmp_path):
    orig_wav = str(tmp_path / "orig.wav")
    vi_wav = str(tmp_path / "vi.wav")
    cue_timeline = _write_stem(vi_wav, [150.0, 150.0, 150.0, 150.0])
    _write_stem(orig_wav, [150.0, 150.0, 150.0, 150.0])

    result = _measure_naturalness(cue_timeline, orig_wav, vi_wav)

    assert result["metrics"]["f0_continuity"] is not None
    assert result["metrics"]["f0_continuity"] > 0.9


def test_measure_naturalness_f0_continuity_penalizes_pitch_jump(tmp_path):
    orig_stable = str(tmp_path / "orig_stable.wav")
    vi_stable = str(tmp_path / "vi_stable.wav")
    stable_cues = _write_stem(vi_stable, [150.0, 150.0, 150.0, 150.0])
    _write_stem(orig_stable, [150.0, 150.0, 150.0, 150.0])

    orig_jumpy = str(tmp_path / "orig_jumpy.wav")
    vi_jumpy = str(tmp_path / "vi_jumpy.wav")
    # A full-octave jump (150Hz -> 300Hz) between adjacent cues.
    jumpy_cues = _write_stem(vi_jumpy, [150.0, 150.0, 300.0, 300.0])
    _write_stem(orig_jumpy, [150.0, 150.0, 300.0, 300.0])

    stable = _measure_naturalness(stable_cues, orig_stable, vi_stable)
    jumpy = _measure_naturalness(jumpy_cues, orig_jumpy, vi_jumpy)

    assert jumpy["metrics"]["f0_continuity"] is not None
    assert stable["metrics"]["f0_continuity"] is not None
    assert jumpy["metrics"]["f0_continuity"] < stable["metrics"]["f0_continuity"]


def test_measure_naturalness_status_unavailable_without_cue_timeline():
    result = _measure_naturalness([], "orig.wav", "vi.wav")

    assert result["status"] == "unavailable"
