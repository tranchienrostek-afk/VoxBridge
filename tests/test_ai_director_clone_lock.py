"""Người dùng bật clone giọng thì AI Director không được tắt nó.

Lỗi gặp thật (2026-10-07): job Coursera bật clone_voice + ai_auto, AI trả
`clone_voice: false` (đúng mẫu trong prompt) + giọng preset "Đức Trí" →
video ra giọng preset thay vì giọng giảng viên.
"""
from app.ai_director import apply_user_voice_locks


def test_user_clone_overrides_ai_clone_false():
    cfg = {"clone_voice": False, "voice": "Đức Trí", "tts_engine": "vieneu"}

    locked = apply_user_voice_locks(cfg, user_clone=True)

    assert locked["clone_voice"] is True
    assert locked["tts_engine"] == "vieneu"


def test_user_clone_overrides_ai_switch_to_edge_tts():
    # edge_tts không clone được → phải giữ vieneu khi người dùng bật clone.
    cfg = {"tts_engine": "edge_tts"}

    locked = apply_user_voice_locks(cfg, user_clone=True)

    assert locked["tts_engine"] == "vieneu"
    assert locked["clone_voice"] is True


def test_no_user_clone_keeps_ai_choice():
    cfg = {"clone_voice": True, "tts_engine": "vieneu", "voice": None}

    locked = apply_user_voice_locks(cfg, user_clone=False)

    assert locked == cfg


def test_does_not_mutate_input():
    cfg = {"clone_voice": False}

    apply_user_voice_locks(cfg, user_clone=True)

    assert cfg == {"clone_voice": False}


def test_empty_cfg_with_user_clone():
    locked = apply_user_voice_locks({}, user_clone=True)

    assert locked["clone_voice"] is True
    assert locked["tts_engine"] == "vieneu"
