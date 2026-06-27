"""Tests cho First Slice của thiết kế lồng tiếng điện ảnh (Phase 1).

Bao phủ: cinematic data models + converter, artifact persistence (JSON dưới
run_dir), và QC metrics (missing line / tempo overflow / voice assignment).
Tất cả thuần Python — không cần Azure, audio, hay ffmpeg.
"""

import json

import pytest

from app import artifacts
from app import qc
from app.cinematic_models import (
    DialogueTurn,
    EmotionBeat,
    EpisodePlan,
    LipSyncClass,
    LIP_SYNC_TEMPO_CAP,
    QcMetric,
    QcSeverity,
    UNKNOWN_SPEAKER,
    episode_plan_from_segments,
)


# ─── Models + converter ──────────────────────────────────────────────────────

def test_lip_sync_tempo_caps_ordered():
    # Close-up phải chặt nhất, narration lỏng nhất (khớp §2/§5 của spec).
    assert LIP_SYNC_TEMPO_CAP[LipSyncClass.TIGHT_CLOSEUP] <= 1.18
    assert LIP_SYNC_TEMPO_CAP[LipSyncClass.NARRATION] >= 1.5
    assert (
        LIP_SYNC_TEMPO_CAP[LipSyncClass.TIGHT_CLOSEUP]
        < LIP_SYNC_TEMPO_CAP[LipSyncClass.NORMAL_ONSCREEN]
        <= LIP_SYNC_TEMPO_CAP[LipSyncClass.OFFSCREEN]
    )


def test_dialogue_turn_duration_and_cap():
    t = DialogueTurn(idx=0, text="Hello", start=1.0, end=3.5,
                     lip_sync_class=LipSyncClass.TIGHT_CLOSEUP)
    assert t.duration == pytest.approx(2.5)
    assert t.tempo_cap() == LIP_SYNC_TEMPO_CAP[LipSyncClass.TIGHT_CLOSEUP]


def test_episode_plan_from_segments_defaults():
    segs = [
        {"start": 0.0, "end": 1.0, "text": "Hi"},
        {"start": 1.0, "end": 2.0, "text": "Bye"},
    ]
    plan = episode_plan_from_segments(segs)
    assert len(plan.turns) == 2
    assert [t.idx for t in plan.turns] == [0, 1]
    # Mặc định: speaker chưa rõ, lớp narration, emotion neutral (chưa có diarization).
    assert all(t.speaker == UNKNOWN_SPEAKER for t in plan.turns)
    assert all(t.lip_sync_class == LipSyncClass.NARRATION for t in plan.turns)
    assert all(t.emotion == EmotionBeat.NEUTRAL for t in plan.turns)
    assert plan.turns[0].text == "Hi"


def test_episode_plan_roundtrip():
    segs = [{"start": 0.0, "end": 1.2, "text": "Hello"}]
    plan = episode_plan_from_segments(segs)
    plan.turns[0].translation = "Xin chào"
    plan.turns[0].lip_sync_class = LipSyncClass.TIGHT_CLOSEUP
    plan.turns[0].emotion = EmotionBeat.ANGER

    d = plan.to_dict()
    # Phải JSON-hoá được (enum → giá trị chuỗi).
    raw = json.dumps(d, ensure_ascii=False)
    back = EpisodePlan.from_dict(json.loads(raw))

    assert back.turns[0].translation == "Xin chào"
    assert back.turns[0].lip_sync_class == LipSyncClass.TIGHT_CLOSEUP
    assert back.turns[0].emotion == EmotionBeat.ANGER
    assert back.turns[0].idx == 0


# ─── Artifact persistence ────────────────────────────────────────────────────

def test_save_and_load_artifact_roundtrip(tmp_path):
    run_dir = str(tmp_path)
    plan = episode_plan_from_segments([{"start": 0, "end": 1, "text": "Hi"}])
    path = artifacts.save_artifact(run_dir, "episode_plan", plan)
    assert path.endswith(".json")
    loaded = artifacts.load_artifact(run_dir, "episode_plan")
    assert loaded is not None
    assert loaded["turns"][0]["text"] == "Hi"


def test_save_artifact_handles_list_of_dataclasses(tmp_path):
    findings = [QcMetric("x", QcSeverity.WARNING, "msg", 0)]
    artifacts.save_artifact(str(tmp_path), "qc", findings)
    loaded = artifacts.load_artifact(str(tmp_path), "qc")
    assert loaded[0]["severity"] == "warning"
    assert loaded[0]["turn_idx"] == 0


def test_load_missing_artifact_returns_none(tmp_path):
    assert artifacts.load_artifact(str(tmp_path), "nope") is None


# ─── QC metrics ──────────────────────────────────────────────────────────────

def _res(required_tempo, exceeded):
    fit = {"required_tempo": required_tempo, "applied_tempo": min(required_tempo, 1.5),
           "exceeded_cap": exceeded, "overflow_ms": 0}
    return (0, 1000, "p.wav", 0.0, fit)


def test_qc_missing_translation_is_blocking():
    turns = [DialogueTurn(idx=0, text="Hello", start=0, end=1, translation="")]
    findings = qc.qc_missing_lines(turns)
    assert any(f.code == "missing_translation" and f.severity == QcSeverity.BLOCKING
               for f in findings)


def test_qc_missing_audio_when_result_none():
    turns = [DialogueTurn(idx=0, text="Hello", start=0, end=1, translation="Xin chào")]
    findings = qc.qc_missing_lines(turns, results=[None])
    assert any(f.code == "missing_audio" and f.severity == QcSeverity.BLOCKING
               for f in findings)


def test_qc_tempo_overflow_release_vs_class():
    # Câu close-up: trần lớp ~1.18, trần phát hành 1.35.
    turns = [
        DialogueTurn(idx=0, text="a", start=0, end=1, lip_sync_class=LipSyncClass.TIGHT_CLOSEUP),
        DialogueTurn(idx=1, text="b", start=0, end=1, lip_sync_class=LipSyncClass.TIGHT_CLOSEUP),
    ]
    results = [_res(1.25, True), _res(1.50, True)]
    findings = qc.qc_tempo_overflow(turns, results)
    codes = {(f.turn_idx, f.code, f.severity) for f in findings}
    # 1.25 > 1.18 (trần lớp) nhưng < 1.35 → warning lớp.
    assert (0, "tempo_overflow_class", QcSeverity.WARNING) in codes
    # 1.50 > 1.35 → blocking phát hành.
    assert (1, "tempo_overflow_release", QcSeverity.BLOCKING) in codes


def test_qc_voice_assignment_info_for_unknown():
    turns = [DialogueTurn(idx=0, text="Hello", start=0, end=1, speaker=UNKNOWN_SPEAKER)]
    findings = qc.qc_voice_assignment(turns)
    assert any(f.code == "unassigned_speaker" and f.severity == QcSeverity.INFO
               for f in findings)


def test_run_qc_and_summary_counts():
    turns = [
        DialogueTurn(idx=0, text="Hello", start=0, end=1, translation="Xin chào",
                     speaker=UNKNOWN_SPEAKER, lip_sync_class=LipSyncClass.TIGHT_CLOSEUP),
    ]
    results = [_res(1.6, True)]  # > release cap → blocking
    findings = qc.run_qc(turns, results)
    summary = qc.summarize_qc(findings)
    assert summary["blocking"] >= 1   # tempo release overflow
    assert summary["info"] >= 1       # unassigned speaker
    assert summary["total"] == len(findings)


def test_build_and_save_qc_writes_artifacts(tmp_path):
    segs = [{"start": 0, "end": 1, "text": "Hello"}]
    translations = ["Xin chào"]
    results = [_res(1.05, False)]
    summary = qc.build_and_save_qc(str(tmp_path), segs, translations, results)
    assert "blocking" in summary and "total" in summary
    # Cả episode_plan lẫn qc artifact đều được ghi.
    assert artifacts.load_artifact(str(tmp_path), "episode_plan") is not None
    assert artifacts.load_artifact(str(tmp_path), "qc") is not None


# ─── Drama mode đã đăng ký ────────────────────────────────────────────────────

def test_drama_mode_registered():
    from app import ai_director
    from app import dub_helpers
    assert "drama" in ai_director._MODE_GUIDANCE
    assert "drama" in dub_helpers._PROMPT_TEMPLATES


# ─── QC multi-voice ──────────────────────────────────────────────────────────

def _write_artifact(run_dir: str, name: str, data) -> None:
    artifacts.save_artifact(run_dir, name, data)


def test_qc_multi_voice_fallback_warning(tmp_path):
    run_dir = str(tmp_path)
    _write_artifact(run_dir, "voice_cast", {
        "entries": [
            {"character_id": "char_a", "voice_name": "Ngọc Linh", "fallback_used": True},
            {"character_id": "char_b", "voice_name": "Gia Bảo", "fallback_used": False},
        ],
        "summary": "", "source": "ai",
    })
    findings = qc.qc_multi_voice(run_dir)
    codes = [f.code for f in findings]
    assert "voice_fallback_used" in codes
    # Only char_a used fallback
    assert sum(1 for f in findings if f.code == "voice_fallback_used") == 1


def test_qc_multi_voice_low_confidence(tmp_path):
    run_dir = str(tmp_path)
    _write_artifact(run_dir, "voice_cast", {
        "entries": [{"character_id": "char_a", "voice_name": "Ngọc Linh", "fallback_used": False}],
        "summary": "", "source": "ai",
    })
    _write_artifact(run_dir, "character_inference", [
        {"character_id": "char_a", "confidence": 0.3},
        {"character_id": "char_b", "confidence": 0.9},
    ])
    findings = qc.qc_multi_voice(run_dir)
    codes = [f.code for f in findings]
    assert "low_confidence_character" in codes
    # Only char_a is below 0.5
    assert sum(1 for f in findings if f.code == "low_confidence_character") == 1


def test_qc_multi_voice_adjacent_reuse(tmp_path):
    run_dir = str(tmp_path)
    _write_artifact(run_dir, "voice_cast", {
        "entries": [
            {"character_id": "char_a", "voice_name": "Ngọc Linh", "fallback_used": False},
            {"character_id": "char_b", "voice_name": "Ngọc Linh", "fallback_used": False},
        ],
        "summary": "", "source": "ai",
    })
    # Turn 0 = char_a, Turn 1 = char_b, same voice → adjacent reuse warning
    _write_artifact(run_dir, "turn_inference", [
        {"turn_idx": 0, "character_id": "char_a"},
        {"turn_idx": 1, "character_id": "char_b"},
    ])
    _write_artifact(run_dir, "turn_performance_plan", {
        "directives": {
            "0": {"turn_idx": 0, "voice_name": "Ngọc Linh"},
            "1": {"turn_idx": 1, "voice_name": "Ngọc Linh"},
        },
        "characters": [], "voice_cast": {"entries": [], "summary": "", "source": "ai"},
    })
    findings = qc.qc_multi_voice(run_dir)
    codes = [f.code for f in findings]
    assert "voice_reuse_adjacent" in codes


def test_qc_multi_voice_no_reuse_when_same_character(tmp_path):
    """Same voice AND same character in adjacent turns is not a warning."""
    run_dir = str(tmp_path)
    _write_artifact(run_dir, "voice_cast", {
        "entries": [{"character_id": "char_a", "voice_name": "Ngọc Linh", "fallback_used": False}],
        "summary": "", "source": "ai",
    })
    _write_artifact(run_dir, "turn_inference", [
        {"turn_idx": 0, "character_id": "char_a"},
        {"turn_idx": 1, "character_id": "char_a"},
    ])
    _write_artifact(run_dir, "turn_performance_plan", {
        "directives": {
            "0": {"turn_idx": 0, "voice_name": "Ngọc Linh"},
            "1": {"turn_idx": 1, "voice_name": "Ngọc Linh"},
        },
        "characters": [], "voice_cast": {"entries": [], "summary": "", "source": "ai"},
    })
    findings = qc.qc_multi_voice(run_dir)
    codes = [f.code for f in findings]
    assert "voice_reuse_adjacent" not in codes


def test_qc_multi_voice_no_cast_artifact_returns_empty(tmp_path):
    assert qc.qc_multi_voice(str(tmp_path)) == []
