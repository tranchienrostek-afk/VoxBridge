import pytest
from app.voice_models import (
    CharacterInference,
    TurnInference,
    VoiceCastEntry,
    VoiceCast,
)
from app.voice_cast import (
    find_voice_profile,
    analyze_adjacencies,
    score_match,
    solve_casting,
    build_performance_plan,
    VOICE_CATALOG,
)

def test_find_voice_profile():
    # Test case insensitivity and diacritics removal
    vp1 = find_voice_profile("Ngọc Lan")
    assert vp1 is not None
    assert vp1.name == "Ngọc Lan"

    vp2 = find_voice_profile("ngoclan")
    assert vp2 is not None
    assert vp2.name == "Ngọc Lan"

    vp3 = find_voice_profile("gia-bao")
    assert vp3 is not None
    assert vp3.name == "Gia Bảo"

    vp4 = find_voice_profile("Non Existent Voice")
    assert vp4 is None


def test_analyze_adjacencies():
    turns = [
        TurnInference(turn_idx=0, character_id="char_a"),
        TurnInference(turn_idx=1, character_id="char_b"),
        TurnInference(turn_idx=2, character_id="char_a"),
        TurnInference(turn_idx=3, character_id="unknown"),
        TurnInference(turn_idx=4, character_id="char_c"),
    ]
    adj = analyze_adjacencies(turns)
    
    assert "char_b" in adj["char_a"]
    assert "char_c" in adj["char_a"]
    assert "char_a" in adj["char_b"]
    assert "char_c" in adj["char_b"]
    assert "char_a" in adj["char_c"]
    assert "char_b" in adj["char_c"]
    assert "unknown" not in adj


def test_score_match():
    # Character with female, young, bright/youthful tone
    char = CharacterInference(
        character_id="girl",
        gender="female",
        age_range="young",
        register="neutral",
        personality_tags=["bright", "youthful"]
    )
    
    # Target profile: Trúc Ly (female, young, bright/youthful)
    truc_ly = find_voice_profile("Trúc Ly")
    assert truc_ly is not None
    
    # Target profile: Gia Bảo (male, adult, smooth/calm)
    gia_bao = find_voice_profile("Gia Bảo")
    assert gia_bao is not None

    score_match_truc_ly, reasons_truc_ly = score_match(char, truc_ly, set())
    score_match_gia_bao, reasons_gia_bao = score_match(char, gia_bao, set())

    assert score_match_truc_ly > score_match_gia_bao
    assert "Gender match" in reasons_truc_ly
    assert "Gender mismatch" in reasons_gia_bao
    
    # Test adjacency penalty
    score_adj_penalty, reasons_adj_penalty = score_match(char, truc_ly, {"Trúc Ly"})
    assert score_adj_penalty == score_match_truc_ly - 40.0
    assert "Voice already assigned to adjacent speaker" in reasons_adj_penalty


def test_solve_casting():
    chars = [
        CharacterInference(character_id="student_girl", gender="female", age_range="young", personality_tags=["bright"], evidence_turn_indices=[0, 2]),
        CharacterInference(character_id="teacher_man", gender="male", age_range="adult", personality_tags=["formal"], evidence_turn_indices=[1, 3]),
    ]
    turns = [
        TurnInference(turn_idx=0, character_id="student_girl"),
        TurnInference(turn_idx=1, character_id="teacher_man"),
        TurnInference(turn_idx=2, character_id="student_girl"),
        TurnInference(turn_idx=3, character_id="teacher_man"),
    ]

    # Run solver
    cast = solve_casting(chars, turns, fallback_voice_name="Ngọc Linh")
    assert len(cast.entries) == 2
    
    student_entry = next(e for e in cast.entries if e.character_id == "student_girl")
    teacher_entry = next(e for e in cast.entries if e.character_id == "teacher_man")

    # Female young should match youthful female voice like Trúc Ly or Ngọc Linh
    assert find_voice_profile(student_entry.voice_name).gender == "female"
    # Male adult should match male voice like Đức Trí or Gia Bảo or Thái Sơn
    assert find_voice_profile(teacher_entry.voice_name).gender == "male"


def test_solve_casting_overrides():
    chars = [
        CharacterInference(character_id="teacher_man", gender="male", age_range="adult", evidence_turn_indices=[0]),
    ]
    turns = [
        TurnInference(turn_idx=0, character_id="teacher_man"),
    ]
    
    # Override male teacher to Ngọc Lan (female)
    overrides = {"teacher_man": "Ngọc Lan"}
    cast = solve_casting(chars, turns, fallback_voice_name="Ngọc Linh", overrides=overrides)
    
    entry = cast.entries[0]
    assert entry.voice_name == "Ngọc Lan"
    assert entry.user_overridden is True


def test_build_performance_plan():
    chars = [
        CharacterInference(character_id="char_1", evidence_turn_indices=[0]),
        CharacterInference(character_id="char_2", evidence_turn_indices=[1]),
        CharacterInference(character_id="char_3", evidence_turn_indices=[2]),
    ]
    turns = [
        TurnInference(turn_idx=0, character_id="char_1", intensity=0.8),
        TurnInference(turn_idx=1, character_id="char_2", intensity=0.4),
        TurnInference(turn_idx=2, character_id="char_3", intensity=0.0),
    ]
    
    # Cast all to same voice "Ngọc Linh" to test pitch shifting reuse logic
    entries = [
        VoiceCastEntry(character_id="char_1", voice_name="Ngọc Linh"),
        VoiceCastEntry(character_id="char_2", voice_name="Ngọc Linh"),
        VoiceCastEntry(character_id="char_3", voice_name="Ngọc Linh"),
    ]
    voice_cast = VoiceCast(entries=entries)

    plan = build_performance_plan(chars, turns, voice_cast)
    
    dir_1 = plan.directive_for(0)
    dir_2 = plan.directive_for(1)
    dir_3 = plan.directive_for(2)

    assert dir_1.voice_name == "Ngọc Linh"
    assert dir_2.voice_name == "Ngọc Linh"
    assert dir_3.voice_name == "Ngọc Linh"
    
    # Pitch shifts should differ:
    # First: 0.0
    # Second: -1.2
    # Third: 1.2
    assert dir_1.pitch_shift_semitones == 0.0
    assert dir_2.pitch_shift_semitones == -1.2
    assert dir_3.pitch_shift_semitones == 1.2
    
    # Energy strength should map from intensity: energy = 0.3 + intensity * 0.5
    assert dir_1.energy_strength == pytest.approx(0.3 + 0.8 * 0.5)  # 0.7
    assert dir_2.energy_strength == pytest.approx(0.3 + 0.4 * 0.5)  # 0.5
    assert dir_3.energy_strength == pytest.approx(0.3 + 0.0 * 0.5)  # 0.3


def test_score_match_adjacency_penalty_magnitude():
    """Conservative strictness applies a larger adjacency penalty than expressive."""
    from app.voice_cast import _STRICTNESS_ADJACENCY_PENALTY

    char = CharacterInference(character_id="c", gender="female", age_range="adult")
    vp = find_voice_profile("Ngọc Lan")
    assert vp is not None

    score_conservative, _ = score_match(
        char, vp, {"Ngọc Lan"},
        adjacency_penalty=_STRICTNESS_ADJACENCY_PENALTY["conservative"]
    )
    score_expressive, _ = score_match(
        char, vp, {"Ngọc Lan"},
        adjacency_penalty=_STRICTNESS_ADJACENCY_PENALTY["expressive"]
    )
    assert score_conservative < score_expressive


def test_solve_casting_conservative_avoids_reuse():
    """Under conservative strictness adjacent same-voice is strongly penalised."""
    # Two adjacent characters — conservative should prefer distinct voices.
    chars = [
        CharacterInference(character_id="c_female", gender="female", age_range="adult", evidence_turn_indices=[0, 2]),
        CharacterInference(character_id="c_female2", gender="female", age_range="adult", evidence_turn_indices=[1, 3]),
    ]
    turns = [
        TurnInference(turn_idx=0, character_id="c_female"),
        TurnInference(turn_idx=1, character_id="c_female2"),
        TurnInference(turn_idx=2, character_id="c_female"),
        TurnInference(turn_idx=3, character_id="c_female2"),
    ]

    cast_conservative = solve_casting(chars, turns, "Ngọc Linh", strictness="conservative")
    cast_expressive = solve_casting(chars, turns, "Ngọc Linh", strictness="expressive")

    # Both should produce 2 entries
    assert len(cast_conservative.entries) == 2
    assert len(cast_expressive.entries) == 2

    # Conservative: voices should differ (strong adjacency penalty avoids reuse)
    voice_names_conservative = {e.voice_name for e in cast_conservative.entries}
    # Conservative should have assigned distinct voices to two adjacent female chars
    assert len(voice_names_conservative) == 2
