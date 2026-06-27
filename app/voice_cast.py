"""VieNeu voice catalog and scoring logic for AI Voice Casting.

Provides deterministic voice matching based on character gender, age, tone,
and adjacency constraints.
"""

from __future__ import annotations
from typing import Optional
from app.voice_models import (
    VoiceProfile,
    CharacterInference,
    TurnInference,
    VoiceCastEntry,
    VoiceCast,
    VoiceDirective,
    TurnPerformancePlan,
)

VOICE_CATALOG = [
    VoiceProfile(
        name="Ngọc Lan",
        gender="female",
        age_tags=["adult"],
        tone_tags=["gentle", "warm"],
        energy_tags=["low", "medium"],
        description="nữ, giọng dịu dàng, ấm áp, trưởng thành"
    ),
    VoiceProfile(
        name="Gia Bảo",
        gender="male",
        age_tags=["adult"],
        tone_tags=["smooth", "calm"],
        energy_tags=["medium"],
        description="nam, giọng mượt mà, điềm tĩnh, trưởng thành"
    ),
    VoiceProfile(
        name="Thái Sơn",
        gender="male",
        age_tags=["adult"],
        tone_tags=["strong", "firm"],
        energy_tags=["high"],
        description="nam, giọng chắc khỏe, mạnh mẽ, trưởng thành"
    ),
    VoiceProfile(
        name="Đức Trí",
        gender="male",
        age_tags=["adult"],
        tone_tags=["clear", "neutral"],
        energy_tags=["medium"],
        description="nam, giọng rõ ràng, trung lập, trưởng thành"
    ),
    VoiceProfile(
        name="Mỹ Duyên",
        gender="female",
        age_tags=["adult"],
        tone_tags=["smooth", "warm"],
        energy_tags=["medium"],
        description="nữ, giọng mượt mà, ấm áp, trưởng thành"
    ),
    VoiceProfile(
        name="Trúc Ly",
        gender="female",
        age_tags=["young"],
        tone_tags=["youthful", "bright"],
        energy_tags=["medium", "high"],
        description="nữ, giọng trẻ trung, tươi sáng"
    ),
    VoiceProfile(
        name="Xuân Vĩnh",
        gender="male",
        age_tags=["young", "adult"],
        tone_tags=["cheerful", "playful"],
        energy_tags=["high"],
        description="nam, giọng vui tươi, dí dỏm"
    ),
    VoiceProfile(
        name="Trọng Hữu",
        gender="male",
        age_tags=["mature"],
        tone_tags=["knowledgeable", "formal"],
        energy_tags=["low", "medium"],
        description="nam, giọng uyên bác, trang trọng, lớn tuổi"
    ),
    VoiceProfile(
        name="Bình An",
        gender="male",
        age_tags=["adult", "mature"],
        tone_tags=["calm", "composed"],
        energy_tags=["low"],
        description="nam, giọng điềm đạm, trầm tĩnh"
    ),
    VoiceProfile(
        name="Ngọc Linh",
        gender="female",
        age_tags=["young", "adult"],
        tone_tags=["bright", "default"],
        energy_tags=["medium"],
        description="nữ, giọng tươi sáng, tự nhiên, mặc định",
        is_default=True
    ),
]


def find_voice_profile(name: str) -> Optional[VoiceProfile]:
    """Finds a voice profile by name, ignoring diacritics, spaces, and casing."""
    if not name:
        return None
    import unicodedata

    def norm(s: str) -> str:
        s = unicodedata.normalize("NFKD", s)
        s = "".join([c for c in s if not unicodedata.combining(c)])
        return s.lower().replace(" ", "").replace("_", "").replace("-", "")
    
    target = norm(name)
    for vp in VOICE_CATALOG:
        if norm(vp.name) == target:
            return vp
    return None


def analyze_adjacencies(turns: list[TurnInference]) -> dict[str, set[str]]:
    """Analyzes which characters speak close to each other (within 5 turns)."""
    adjacencies: dict[str, set[str]] = {}
    n = len(turns)
    for i, t in enumerate(turns):
        char_id = t.character_id
        if not char_id or char_id == "unknown":
            continue
        if char_id not in adjacencies:
            adjacencies[char_id] = set()
        
        # Look forward and backward 5 turns
        start = max(0, i - 5)
        end = min(n, i + 6)
        for j in range(start, end):
            if j == i:
                continue
            other = turns[j].character_id
            if other and other != "unknown" and other != char_id:
                adjacencies[char_id].add(other)
    return adjacencies


def score_match(
    char: CharacterInference,
    voice: VoiceProfile,
    neighbor_voices: set[str],
    adjacency_penalty: float = -40.0,
) -> tuple[float, list[str]]:
    """Scores how well a character matches a voice profile."""
    score = 0.0
    reasons = []

    # 1. Gender Match
    char_gender = char.gender.lower() if char.gender else "unknown"
    voice_gender = voice.gender.lower()

    if char_gender in ("nữ", "female"):
        char_gender = "female"
    elif char_gender in ("nam", "male"):
        char_gender = "male"

    if char_gender != "unknown":
        if char_gender == voice_gender:
            score += 50.0
            reasons.append("Gender match")
        else:
            score -= 100.0
            reasons.append("Gender mismatch")

    # 2. Age Match
    char_age = char.age_range.lower() if char.age_range else "unknown"
    if char_age in ("tre", "young"):
        char_age = "young"
    elif char_age in ("truong thanh", "adult"):
        char_age = "adult"
    elif char_age in ("gia", "mature"):
        char_age = "mature"

    if char_age != "unknown":
        if char_age in voice.age_tags:
            score += 20.0
            reasons.append(f"Age match ({char_age})")
        else:
            score -= 10.0
            reasons.append(f"Age mismatch ({char_age})")

    # 3. Tone/Register Match
    char_tags = [t.lower() for t in char.personality_tags]
    if char.register:
        char_tags.append(char.register.lower())

    matched_tones = []
    for tag in char_tags:
        for vt in voice.tone_tags:
            if tag in vt or vt in tag:
                matched_tones.append(vt)
        if tag in voice.description.lower():
            score += 5.0
            reasons.append(f"Tone description match: {tag}")

    if matched_tones:
        score += len(matched_tones) * 5.0
        reasons.append(f"Matched tone tags: {', '.join(matched_tones)}")

    # 4. Adjacency Penalty (magnitude controlled by strictness)
    if voice.name in neighbor_voices:
        score += adjacency_penalty
        reasons.append("Voice already assigned to adjacent speaker")

    return score, reasons


_STRICTNESS_ADJACENCY_PENALTY = {
    "conservative": -70.0,
    "balanced": -40.0,
    "expressive": -20.0,
}


def solve_casting(
    characters: list[CharacterInference],
    turns: list[TurnInference],
    fallback_voice_name: str,
    allow_reuse: bool = True,
    overrides: dict[str, str] = None,
    strictness: str = "balanced",
) -> VoiceCast:
    """Deterministically casts voices to inferred characters."""
    if overrides is None:
        overrides = {}
        
    fb_prof = find_voice_profile(fallback_voice_name)
    fb_name = fb_prof.name if fb_prof else "Ngọc Linh"
    
    entries: list[VoiceCastEntry] = []
    assigned_voices: dict[str, str] = {}
    
    # 1. Apply overrides first
    for char in characters:
        char_id = char.character_id
        if char_id in overrides:
            v_name = overrides[char_id]
            ov_prof = find_voice_profile(v_name)
            v_name = ov_prof.name if ov_prof else v_name
            
            assigned_voices[char_id] = v_name
            entries.append(VoiceCastEntry(
                character_id=char_id,
                voice_name=v_name,
                match_score=100.0,
                match_reasons=["User overridden"],
                fallback_used=False,
                user_overridden=True
            ))
            
    # 2. Get neighbor adjacency lists
    adjacencies = analyze_adjacencies(turns)
    adj_penalty = _STRICTNESS_ADJACENCY_PENALTY.get(strictness, -40.0)

    # 3. Cast remaining characters ordered by dialogue line count
    remaining_chars = [c for c in characters if c.character_id not in assigned_voices]
    remaining_chars.sort(key=lambda c: len(c.evidence_turn_indices), reverse=True)

    for char in remaining_chars:
        char_id = char.character_id

        # Determine neighbor voices already assigned
        neighbor_ids = adjacencies.get(char_id, set())
        neighbor_voices = {assigned_voices[nid] for nid in neighbor_ids if nid in assigned_voices}

        # Candidate voices
        candidates = []
        for vp in VOICE_CATALOG:
            # If reuse is disallowed, filter out already assigned voices unless we have no other options
            if not allow_reuse and vp.name in assigned_voices.values() and len(assigned_voices) < len(VOICE_CATALOG):
                continue

            score, reasons = score_match(char, vp, neighbor_voices, adjacency_penalty=adj_penalty)
            candidates.append((score, vp, reasons))
            
        if candidates:
            candidates.sort(key=lambda x: x[0], reverse=True)
            best_score, best_vp, best_reasons = candidates[0]
            
            assigned_voices[char_id] = best_vp.name
            entries.append(VoiceCastEntry(
                character_id=char_id,
                voice_name=best_vp.name,
                match_score=best_score,
                match_reasons=best_reasons,
                fallback_used=(best_vp.name == fb_name and best_score < 0.0),
                user_overridden=False
            ))
        else:
            assigned_voices[char_id] = fb_name
            entries.append(VoiceCastEntry(
                character_id=char_id,
                voice_name=fb_name,
                match_score=0.0,
                match_reasons=["No candidates; fallback used"],
                fallback_used=True,
                user_overridden=False
            ))
            
    # Reorder entries to match the original characters list order
    orig_ids = [c.character_id for c in characters]
    entries.sort(key=lambda e: orig_ids.index(e.character_id) if e.character_id in orig_ids else 999)
    
    summary = f"Casted {len(entries)} characters using {len(set(assigned_voices.values()))} unique voices."
    source = "mixed" if any(e.user_overridden for e in entries) else "ai"
    
    return VoiceCast(entries=entries, summary=summary, source=source)


def build_performance_plan(
    characters: list[CharacterInference],
    turns: list[TurnInference],
    voice_cast: VoiceCast,
) -> TurnPerformancePlan:
    """Builds the TurnPerformancePlan mapping each turn to a specific voice directive."""
    char_to_voice = {e.character_id: e.voice_name for e in voice_cast.entries}
    
    # Track count of assignments per voice to apply pitch variations for reused voices
    voice_assignment_count: dict[str, int] = {}
    char_pitch_shifts: dict[str, float] = {}
    for e in voice_cast.entries:
        v_name = e.voice_name
        if v_name not in voice_assignment_count:
            voice_assignment_count[v_name] = 0
        else:
            voice_assignment_count[v_name] += 1
            
        count = voice_assignment_count[v_name]
        if count == 0:
            pitch = 0.0
        elif count == 1:
            pitch = -1.2
        elif count == 2:
            pitch = 1.2
        elif count == 3:
            pitch = -2.0
        else:
            pitch = 2.0
        char_pitch_shifts[e.character_id] = pitch
        
    directives = {}
    for turn in turns:
        v_name = char_to_voice.get(turn.character_id, "Ngọc Linh")
        pitch = char_pitch_shifts.get(turn.character_id, 0.0)
        
        # Map intensity [0.0, 1.0] -> energy_strength [0.3, 0.8] (VieNeu default 0.55)
        energy = 0.3 + (turn.intensity * 0.5)
        
        directives[turn.turn_idx] = VoiceDirective(
            turn_idx=turn.turn_idx,
            voice_name=v_name,
            emotion=turn.emotion,
            intensity=turn.intensity,
            tone=turn.tone,
            speed_factor=1.0,
            energy_strength=energy,
            pitch_shift_semitones=pitch,
            confidence=turn.confidence
        )
        
    return TurnPerformancePlan(
        directives=directives,
        characters=characters,
        voice_cast=voice_cast
    )
