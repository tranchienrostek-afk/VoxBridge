"""Data models for AI Voice Casting in dubbing.

Provides serialized/deserialized representations of character inferences,
voice casts, directives, and turn-based performance plans.
"""

from __future__ import annotations
from dataclasses import dataclass, field
from typing import Optional, Any


@dataclass
class VoiceProfile:
    """Attributes of a VieNeu preset voice used for matching."""
    name: str
    gender: str
    age_tags: list[str] = field(default_factory=list)
    tone_tags: list[str] = field(default_factory=list)
    energy_tags: list[str] = field(default_factory=list)
    description: str = ""
    is_default: bool = False

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "gender": self.gender,
            "age_tags": self.age_tags,
            "tone_tags": self.tone_tags,
            "energy_tags": self.energy_tags,
            "description": self.description,
            "is_default": self.is_default,
        }

    @classmethod
    def from_dict(cls, d: dict) -> VoiceProfile:
        return cls(
            name=d["name"],
            gender=d["gender"],
            age_tags=d.get("age_tags") or [],
            tone_tags=d.get("tone_tags") or [],
            energy_tags=d.get("energy_tags") or [],
            description=d.get("description", ""),
            is_default=bool(d.get("is_default", False)),
        )


@dataclass
class CharacterInference:
    """Details inferred for a specific character across the episode."""
    character_id: str
    name: str = ""
    aliases: list[str] = field(default_factory=list)
    gender: str = "unknown"
    age_range: str = "unknown"
    register: str = "neutral"
    personality_tags: list[str] = field(default_factory=list)
    confidence: float = 0.5
    evidence_turn_indices: list[int] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "character_id": self.character_id,
            "name": self.name,
            "aliases": self.aliases,
            "gender": self.gender,
            "age_range": self.age_range,
            "register": self.register,
            "personality_tags": self.personality_tags,
            "confidence": self.confidence,
            "evidence_turn_indices": self.evidence_turn_indices,
        }

    @classmethod
    def from_dict(cls, d: dict) -> CharacterInference:
        return cls(
            character_id=d["character_id"],
            name=d.get("name", ""),
            aliases=d.get("aliases") or [],
            gender=d.get("gender", "unknown"),
            age_range=d.get("age_range", "unknown"),
            register=d.get("register", "neutral"),
            personality_tags=d.get("personality_tags") or [],
            confidence=float(d.get("confidence", 0.5)),
            evidence_turn_indices=d.get("evidence_turn_indices") or [],
        )


@dataclass
class TurnInference:
    """Inferred speaker and style for a specific dialogue turn."""
    turn_idx: int
    character_id: str = "unknown"
    gender: str = "unknown"
    age_range: str = "unknown"
    emotion: str = "neutral"
    intensity: float = 0.5
    tone: str = "neutral"
    register: str = "neutral"
    confidence: float = 0.5
    evidence: str = ""

    def to_dict(self) -> dict:
        return {
            "turn_idx": self.turn_idx,
            "character_id": self.character_id,
            "gender": self.gender,
            "age_range": self.age_range,
            "emotion": self.emotion,
            "intensity": self.intensity,
            "tone": self.tone,
            "register": self.register,
            "confidence": self.confidence,
            "evidence": self.evidence,
        }

    @classmethod
    def from_dict(cls, d: dict) -> TurnInference:
        return cls(
            turn_idx=int(d["turn_idx"]),
            character_id=d.get("character_id", "unknown"),
            gender=d.get("gender", "unknown"),
            age_range=d.get("age_range", "unknown"),
            emotion=d.get("emotion", "neutral"),
            intensity=float(d.get("intensity", 0.5)),
            tone=d.get("tone", "neutral"),
            register=d.get("register", "neutral"),
            confidence=float(d.get("confidence", 0.5)),
            evidence=d.get("evidence", ""),
        )


@dataclass
class VoiceCastEntry:
    """Casting decision for a single character."""
    character_id: str
    voice_name: str
    match_score: float = 0.0
    match_reasons: list[str] = field(default_factory=list)
    fallback_used: bool = False
    user_overridden: bool = False

    def to_dict(self) -> dict:
        return {
            "character_id": self.character_id,
            "voice_name": self.voice_name,
            "match_score": self.match_score,
            "match_reasons": self.match_reasons,
            "fallback_used": self.fallback_used,
            "user_overridden": self.user_overridden,
        }

    @classmethod
    def from_dict(cls, d: dict) -> VoiceCastEntry:
        return cls(
            character_id=d["character_id"],
            voice_name=d["voice_name"],
            match_score=float(d.get("match_score", 0.0)),
            match_reasons=d.get("match_reasons") or [],
            fallback_used=bool(d.get("fallback_used", False)),
            user_overridden=bool(d.get("user_overridden", False)),
        )


@dataclass
class VoiceCast:
    """Collection of casting decisions."""
    entries: list[VoiceCastEntry] = field(default_factory=list)
    summary: str = ""
    source: str = "ai"  # ai | manual | mixed

    def to_dict(self) -> dict:
        return {
            "entries": [e.to_dict() for e in self.entries],
            "summary": self.summary,
            "source": self.source,
        }

    @classmethod
    def from_dict(cls, d: dict) -> VoiceCast:
        return cls(
            entries=[VoiceCastEntry.from_dict(e) for e in d.get("entries", [])],
            summary=d.get("summary", ""),
            source=d.get("source", "ai"),
        )


@dataclass
class VoiceDirective:
    """Voice performance directive passed to a single segment TTS synthesis."""
    turn_idx: int
    voice_name: str
    emotion: str = "neutral"
    intensity: float = 0.5
    tone: str = "neutral"
    speed_factor: float = 1.0
    energy_strength: float = 0.55
    pitch_shift_semitones: float = 0.0
    confidence: float = 0.5

    def to_dict(self) -> dict:
        return {
            "turn_idx": self.turn_idx,
            "voice_name": self.voice_name,
            "emotion": self.emotion,
            "intensity": self.intensity,
            "tone": self.tone,
            "speed_factor": self.speed_factor,
            "energy_strength": self.energy_strength,
            "pitch_shift_semitones": self.pitch_shift_semitones,
            "confidence": self.confidence,
        }

    @classmethod
    def from_dict(cls, d: dict) -> VoiceDirective:
        return cls(
            turn_idx=int(d["turn_idx"]),
            voice_name=d["voice_name"],
            emotion=d.get("emotion", "neutral"),
            intensity=float(d.get("intensity", 0.5)),
            tone=d.get("tone", "neutral"),
            speed_factor=float(d.get("speed_factor", 1.0)),
            energy_strength=float(d.get("energy_strength", 0.55)),
            pitch_shift_semitones=float(d.get("pitch_shift_semitones", 0.0)),
            confidence=float(d.get("confidence", 0.5)),
        )


@dataclass
class TurnPerformancePlan:
    """Plan specifying the performance voice directives for all dialogue turns."""
    directives: dict[int, VoiceDirective] = field(default_factory=dict)
    characters: list[CharacterInference] = field(default_factory=list)
    voice_cast: VoiceCast = field(default_factory=VoiceCast)

    def directive_for(self, idx: int) -> Optional[VoiceDirective]:
        return self.directives.get(idx)

    def to_dict(self) -> dict:
        return {
            "directives": {str(k): v.to_dict() for k, v in self.directives.items()},
            "characters": [c.to_dict() for c in self.characters],
            "voice_cast": self.voice_cast.to_dict(),
        }

    @classmethod
    def from_dict(cls, d: dict) -> TurnPerformancePlan:
        directives_raw = d.get("directives", {})
        directives = {}
        for k, v in directives_raw.items():
            directives[int(k)] = VoiceDirective.from_dict(v)
        
        return cls(
            directives=directives,
            characters=[CharacterInference.from_dict(c) for c in d.get("characters", [])],
            voice_cast=VoiceCast.from_dict(d.get("voice_cast", {})),
        )
