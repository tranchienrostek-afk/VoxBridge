"""Nạp model VieNeu sớm để người bấm "Lồng tiếng" không chờ thêm ~1 phút.

Đo 2026-09-28: live-sync chỉ nạp engine SAU khi dịch + kiểm xong, nên thời
gian nạp (~60s) cộng nối tiếp vào thời gian chờ câu đầu tiên.
"""
import inspect

from app import main


def test_prewarm_on_startup_by_default(monkeypatch):
    monkeypatch.delenv("VIENEU_PREWARM_ON_STARTUP", raising=False)
    monkeypatch.delenv("VIENEU_POOL", raising=False)
    assert main._should_prewarm_vieneu(in_tests=False) is True


def test_prewarm_can_be_disabled(monkeypatch):
    monkeypatch.setenv("VIENEU_PREWARM_ON_STARTUP", "0")
    assert main._should_prewarm_vieneu(in_tests=False) is False


def test_no_startup_prewarm_for_process_pool(monkeypatch):
    # force_thread_pool() khi prewarm sẽ lặng lẽ đè cấu hình process pool.
    monkeypatch.delenv("VIENEU_PREWARM_ON_STARTUP", raising=False)
    monkeypatch.setenv("VIENEU_POOL", "process")
    assert main._should_prewarm_vieneu(in_tests=False) is False


def test_never_prewarm_under_pytest(monkeypatch):
    monkeypatch.delenv("VIENEU_PREWARM_ON_STARTUP", raising=False)
    assert main._should_prewarm_vieneu() is False


def test_live_sync_starts_engine_warmup_before_translating():
    source = inspect.getsource(main.run_live_sync_job)
    kick = source.index("_kick_vieneu_warmup(job)")
    translate = source.index("acquire_guarded_translations(")
    assert kick < translate


def test_first_voiced_cue_is_exported_immediately():
    """Đo 2026-09-28: TTS bắt đầu ở 99s nhưng tiếng đầu tiên chỉ vào file ở
    164s, vì lần xuất audio đầu phải chờ đủ EXPORT_EVERY_N=8 câu. Khi file
    đang phục vụ vẫn là bản placeholder chưa chứa câu nào, xuất ngay."""
    source = inspect.getsource(main.run_live_sync_job)
    done_body = source[source.index("async def on_segment_done"):]
    due_block = done_body[:done_body.index("if not urgent and")]
    # Theo nội dung file (đã có câu nào chưa), không theo số phiên bản: câu xong
    # đầu tiên thường KHÔNG phải câu 0, bản xuất lúc đó vẫn rỗng.
    assert 'not audio_export_state["exported_indices"]' in due_block
