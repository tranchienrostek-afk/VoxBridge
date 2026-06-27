import pytest
from app.voice_models import (
    VoiceProfile,
    CharacterInference,
    TurnInference,
    VoiceCastEntry,
    VoiceCast,
    VoiceDirective,
    TurnPerformancePlan,
)

def test_voice_profile_serialization():
    vp = VoiceProfile(
        name="Test Voice",
        gender="male",
        age_tags=["young"],
        tone_tags=["cheerful"],
        energy_tags=["high"],
        description="A test voice",
        is_default=True
    )
    d = vp.to_dict()
    assert d["name"] == "Test Voice"
    assert d["gender"] == "male"
    assert d["age_tags"] == ["young"]
    assert d["is_default"] is True

    vp2 = VoiceProfile.from_dict(d)
    assert vp2.name == vp.name
    assert vp2.gender == vp.gender
    assert vp2.age_tags == vp.age_tags
    assert vp2.is_default is True


def test_character_inference_serialization():
    ci = CharacterInference(
        character_id="giang_vien",
        name="Giảng viên",
        aliases=["instructor"],
        gender="male",
        age_range="adult",
        register="formal",
        personality_tags=["calm"],
        confidence=0.85,
        evidence_turn_indices=[1, 2, 5]
    )
    d = ci.to_dict()
    assert d["character_id"] == "giang_vien"
    assert d["confidence"] == 0.85

    ci2 = CharacterInference.from_dict(d)
    assert ci2.character_id == ci.character_id
    assert ci2.confidence == ci.confidence
    assert ci2.evidence_turn_indices == ci.evidence_turn_indices


def test_turn_inference_serialization():
    ti = TurnInference(
        turn_idx=10,
        character_id="hoc_vien",
        gender="female",
        age_range="young",
        emotion="neutral",
        intensity=0.6,
        tone="gentle",
        register="neutral",
        confidence=0.75,
        evidence="Some text"
    )
    d = ti.to_dict()
    assert d["turn_idx"] == 10
    assert d["intensity"] == 0.6

    ti2 = TurnInference.from_dict(d)
    assert ti2.turn_idx == ti.turn_idx
    assert ti2.intensity == ti.intensity
    assert ti2.confidence == ti.confidence


def test_voice_cast_serialization():
    entry = VoiceCastEntry(
        character_id="giang_vien",
        voice_name="Gia Bảo",
        match_score=85.0,
        match_reasons=["Gender match"],
        fallback_used=False,
        user_overridden=False
    )
    vc = VoiceCast(
        entries=[entry],
        summary="Casted 1 character",
        source="ai"
    )
    d = vc.to_dict()
    assert d["entries"][0]["voice_name"] == "Gia Bảo"
    assert d["source"] == "ai"

    vc2 = VoiceCast.from_dict(d)
    assert len(vc2.entries) == 1
    assert vc2.entries[0].voice_name == "Gia Bảo"
    assert vc2.source == "ai"


def test_voice_directive_serialization():
    vd = VoiceDirective(
        turn_idx=3,
        voice_name="Ngọc Lan",
        emotion="intimacy",
        intensity=0.8,
        tone="warm",
        speed_factor=1.1,
        energy_strength=0.7,
        pitch_shift_semitones=-1.0,
        confidence=0.9
    )
    d = vd.to_dict()
    assert d["voice_name"] == "Ngọc Lan"
    assert d["pitch_shift_semitones"] == -1.0

    vd2 = VoiceDirective.from_dict(d)
    assert vd2.voice_name == vd.voice_name
    assert vd2.pitch_shift_semitones == vd.pitch_shift_semitones


def test_turn_performance_plan():
    vd1 = VoiceDirective(turn_idx=0, voice_name="Gia Bảo")
    vd2 = VoiceDirective(turn_idx=1, voice_name="Ngọc Lan")
    
    char1 = CharacterInference(character_id="giang_vien")
    vc = VoiceCast(entries=[VoiceCastEntry(character_id="giang_vien", voice_name="Gia Bảo")])
    
    plan = TurnPerformancePlan(
        directives={0: vd1, 1: vd2},
        characters=[char1],
        voice_cast=vc
    )
    
    assert plan.directive_for(0) == vd1
    assert plan.directive_for(1) == vd2
    assert plan.directive_for(2) is None
    
    d = plan.to_dict()
    assert "0" in d["directives"]
    assert d["directives"]["0"]["voice_name"] == "Gia Bảo"
    
    plan2 = TurnPerformancePlan.from_dict(d)
    assert plan2.directive_for(0).voice_name == "Gia Bảo"
    assert len(plan2.characters) == 1
    assert plan2.voice_cast.entries[0].voice_name == "Gia Bảo"
