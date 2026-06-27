"""Cinematic dubbing data models (Phase 1 của thiết kế lồng tiếng điện ảnh).

Đây là *bộ khung metadata* mà mọi cải tiến điện ảnh về sau dựa vào, nhưng KHÔNG
thay renderer hiện tại. Một câu thoại không còn là "segment vô danh" mà là một
``DialogueTurn`` của một nhân vật trong một cảnh, có lớp lip-sync và sắc thái.

Mọi model đều JSON round-trip được (xem ``EpisodePlan.to_dict/from_dict``) để
lưu thành artifact dưới run directory — phục vụ QC và review.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Optional


UNKNOWN_SPEAKER = "unknown"


class LipSyncClass(str, Enum):
    """Mức ràng buộc khẩu hình của một câu thoại (quyết định trần tempo)."""

    TIGHT_CLOSEUP = "tight_closeup"
    NORMAL_ONSCREEN = "normal_onscreen"
    OFFSCREEN = "offscreen"
    BACKGROUND_OR_OVERLAP = "background_or_overlap"
    NARRATION = "narration"


# Trần kéo giãn tempo theo lớp lip-sync (spec §2 + §5). Close-up chặt nhất để
# giữ khẩu hình; narration giữ hành vi fit hiện tại (1.5x).
LIP_SYNC_TEMPO_CAP: dict[LipSyncClass, float] = {
    LipSyncClass.TIGHT_CLOSEUP: 1.18,
    LipSyncClass.NORMAL_ONSCREEN: 1.30,
    LipSyncClass.OFFSCREEN: 1.35,
    LipSyncClass.BACKGROUND_OR_OVERLAP: 1.35,
    LipSyncClass.NARRATION: 1.5,
}

# Trần tuyệt đối cho bản phát hành (spec §2): vượt → chặn release.
RELEASE_TEMPO_CAP = 1.35


class EmotionBeat(str, Enum):
    """Sắc thái diễn xuất của một câu thoại."""

    NEUTRAL = "neutral"
    ANGER = "anger"
    FEAR = "fear"
    SARCASM = "sarcasm"
    INTIMACY = "intimacy"
    WHISPER = "whisper"
    SOB = "sob"
    SHOUT = "shout"
    PANIC = "panic"
    CALM = "calm"
    COMEDIC = "comedic"


class QcSeverity(str, Enum):
    BLOCKING = "blocking"
    WARNING = "warning"
    INFO = "info"


@dataclass
class Character:
    """Danh tính nhân vật bền vững trong tập/mùa."""

    id: str
    name: str = ""
    gender: Optional[str] = None
    age_range: Optional[str] = None
    register: Optional[str] = None  # ghi chú vị thế xã hội / giọng điệu


@dataclass
class Shot:
    """Đơn vị hình ảnh/camera (close-up / wide / off-screen)."""

    id: str
    kind: str = "unknown"
    start: float = 0.0
    end: float = 0.0


@dataclass
class Scene:
    """Đơn vị kịch: địa điểm, thời gian, không khí; gom các turn theo index."""

    id: str
    location: str = ""
    time: str = ""
    mood: str = ""
    turn_indices: list[int] = field(default_factory=list)


@dataclass
class DialogueTurn:
    """Một lượt thoại. ``idx`` khớp với ``segments``/``translations``/``results``."""

    idx: int
    text: str
    start: float
    end: float
    speaker: str = UNKNOWN_SPEAKER
    translation: Optional[str] = None
    lip_sync_class: LipSyncClass = LipSyncClass.NARRATION
    emotion: EmotionBeat = EmotionBeat.NEUTRAL
    intensity: float = 0.5
    is_overlap: bool = False

    @property
    def duration(self) -> float:
        return max(0.0, self.end - self.start)

    def tempo_cap(self) -> float:
        return LIP_SYNC_TEMPO_CAP.get(self.lip_sync_class, 1.5)

    def to_dict(self) -> dict:
        return {
            "idx": self.idx,
            "text": self.text,
            "start": self.start,
            "end": self.end,
            "speaker": self.speaker,
            "translation": self.translation,
            "lip_sync_class": self.lip_sync_class.value,
            "emotion": self.emotion.value,
            "intensity": self.intensity,
            "is_overlap": self.is_overlap,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "DialogueTurn":
        return cls(
            idx=int(d["idx"]),
            text=d.get("text", ""),
            start=float(d.get("start", 0.0)),
            end=float(d.get("end", 0.0)),
            speaker=d.get("speaker", UNKNOWN_SPEAKER),
            translation=d.get("translation"),
            lip_sync_class=LipSyncClass(d.get("lip_sync_class", LipSyncClass.NARRATION.value)),
            emotion=EmotionBeat(d.get("emotion", EmotionBeat.NEUTRAL.value)),
            intensity=float(d.get("intensity", 0.5)),
            is_overlap=bool(d.get("is_overlap", False)),
        )


@dataclass
class Take:
    """Một bản thu TTS ứng viên cho một câu (phục vụ take-selection sau này)."""

    turn_idx: int
    path: str
    duration_ms: int = 0
    required_tempo: float = 1.0
    applied_tempo: float = 1.0
    score: float = 0.0
    selected: bool = False


@dataclass
class QcMetric:
    """Một phát hiện QC (blocking/warning/info), tham chiếu câu nếu có."""

    code: str
    severity: QcSeverity
    message: str
    turn_idx: Optional[int] = None


@dataclass
class EpisodePlan:
    """Artifact trung tâm: tập hợp turn/scene/shot/character của một tập."""

    turns: list[DialogueTurn] = field(default_factory=list)
    scenes: list[Scene] = field(default_factory=list)
    shots: list[Shot] = field(default_factory=list)
    characters: list[Character] = field(default_factory=list)
    source: str = "segments"

    def to_dict(self) -> dict:
        return {
            "source": self.source,
            "turns": [t.to_dict() for t in self.turns],
            "scenes": [vars(s) for s in self.scenes],
            "shots": [vars(s) for s in self.shots],
            "characters": [vars(c) for c in self.characters],
        }

    @classmethod
    def from_dict(cls, d: dict) -> "EpisodePlan":
        return cls(
            source=d.get("source", "segments"),
            turns=[DialogueTurn.from_dict(t) for t in d.get("turns", [])],
            scenes=[Scene(**s) for s in d.get("scenes", [])],
            shots=[Shot(**s) for s in d.get("shots", [])],
            characters=[Character(**c) for c in d.get("characters", [])],
        )


def dialogue_turns_from_segments(segments: list[dict]) -> list[DialogueTurn]:
    """Chuyển ``segments`` hiện tại (start/end/text) thành ``DialogueTurn``.

    Chưa có diarization nên speaker = ``unknown`` và lớp lip-sync mặc định là
    ``narration`` (hành vi fit hiện tại). Các phase sau sẽ làm giàu thông tin.
    """
    turns: list[DialogueTurn] = []
    for i, seg in enumerate(segments):
        turns.append(
            DialogueTurn(
                idx=i,
                text=(seg.get("text") or "").strip(),
                start=float(seg.get("start", 0.0)),
                end=float(seg.get("end", 0.0)),
                speaker=UNKNOWN_SPEAKER,
                lip_sync_class=LipSyncClass.NARRATION,
                emotion=EmotionBeat.NEUTRAL,
            )
        )
    return turns


def episode_plan_from_segments(segments: list[dict]) -> EpisodePlan:
    """Dựng ``EpisodePlan`` tối thiểu từ segments (1 turn / segment)."""
    return EpisodePlan(turns=dialogue_turns_from_segments(segments), source="segments")
