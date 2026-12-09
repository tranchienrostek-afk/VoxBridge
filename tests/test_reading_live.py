"""Doc ngay (app/reading_live.py): dich theo lo nho + doc tung cau, phat dan.

Khong goi AI/Google/VieNeu that: dich va TTS duoc thay bang ham gia ghi lai
thu tu goi, de kiem lo dau nho, uu tien theo con tro (seek) va cac duong loi.
"""
import asyncio
import os

import pytest

from app import reading_live as rl
from app.reading_dub import PAUSE_AFTER_HEADING_MS, PAUSE_BETWEEN_LINES_MS, PAUSE_WITHIN_LINE_MS


def test_plan_batches_small_first_then_regular():
    assert rl.plan_batches(60, first=8, size=25) == [(0, 8), (8, 33), (33, 58), (58, 60)]
    assert rl.plan_batches(5, first=8, size=25) == [(0, 5)]
    assert rl.plan_batches(0) == []


def test_line_cues_split_and_pauses():
    long_para = " ".join(["Câu dài số một."] * 30)
    cues = rl.line_cues(long_para, 3, "para")
    assert len(cues) > 1 and all(c.line_index == 3 for c in cues)
    assert [c.pause_after_ms for c in cues[:-1]] == [PAUSE_WITHIN_LINE_MS] * (len(cues) - 1)
    assert cues[-1].pause_after_ms == PAUSE_BETWEEN_LINES_MS
    assert rl.line_cues("Tiêu đề", 0, "heading")[0].pause_after_ms == PAUSE_AFTER_HEADING_MS
    assert rl.line_cues("", 0, "para") == []


def test_cue_name_matches_route_regex():
    assert rl.CUE_NAME_RE.match(rl.cue_name(12, 3))
    assert not rl.CUE_NAME_RE.match("../secret.mp3")


class Recorder:
    def __init__(self, fail_lines=(), fail_tts=()):
        self.batches = []
        self.synth_calls = []
        self.fail_lines = set(fail_lines)
        self.fail_tts = set(fail_tts)

    async def translate(self, batch, title):
        self.batches.append([n for n, _ in batch])
        return {n: f"Dòng {n}." for n, _ in batch if n not in self.fail_lines}

    async def synth(self, text, outfile, **kwargs):
        self.synth_calls.append(text)
        await asyncio.sleep(0)
        if text in self.fail_tts:
            return False
        with open(outfile, "wb") as fh:
            fh.write(b"wav")
        return True

    @staticmethod
    def to_mp3(wav, mp3):
        os.replace(wav, mp3)
        return 1000


def _run(tmp_path, n=30, rec=None, workers=1, before=None):
    rec = rec or Recorder()
    run = rl.LiveReading([f"Line {i}" for i in range(n)], ["para"] * n, "T", str(tmp_path / "cues"), None,
                         translate=rec.translate, synth=rec.synth, to_mp3=rec.to_mp3, workers=workers)
    if before:
        before(run)
    asyncio.run(run.run())
    return run, rec


def test_run_reads_every_line_in_order_and_first_batch_is_small(tmp_path):
    run, rec = _run(tmp_path)
    assert rec.batches[0] == list(range(1, rl.FIRST_BATCH + 1))
    assert rec.synth_calls == [f"Dòng {i}." for i in range(1, 31)]  # 1 worker -> dung thu tu
    entries = run.ordered_entries()
    assert len(entries) == 30 and all(os.path.isfile(p) for p, _ in entries)
    assert entries[-1][1] == PAUSE_BETWEEN_LINES_MS
    snap = run.snapshot(lambda name: f"/cue/{name}")
    assert snap["done"] and snap["translated"] == 30 and snap["plan"] == [1] * 30
    assert snap["cues"][0]["url"] == "/cue/l0000_00.mp3"
    assert run.first_audio_s is not None
    assert run.translation_text().splitlines()[0] == "[1] Dòng 1."


def test_seek_before_start_translates_and_reads_from_cursor_first(tmp_path):
    run, rec = _run(tmp_path, n=60, before=lambda r: r.seek(40))
    # lo chua dong 41 duoc dich truoc lo dau
    assert 41 in rec.batches[0]
    assert rec.synth_calls[0] == "Dòng 41."
    assert sorted(rec.synth_calls) == sorted(f"Dòng {i}." for i in range(1, 61))


def test_translation_gaps_are_skipped_not_fatal(tmp_path):
    run, _ = _run(tmp_path, n=10, rec=Recorder(fail_lines={3, 4}))
    snap = run.snapshot(lambda name: name)
    assert snap["plan"][2] == 0 and snap["plan"][3] == 0
    assert len(snap["cues"]) == 8 and snap["done"]


def test_tts_failure_marks_cue_failed_and_continues(tmp_path):
    run, _ = _run(tmp_path, n=5, rec=Recorder(fail_tts={"Dòng 2."}))
    snap = run.snapshot(lambda name: name)
    assert snap["failed"] == [[1, 0]]
    assert len(snap["cues"]) == 4 and snap["done"]


def test_total_translation_failure_raises(tmp_path):
    rec = Recorder(fail_lines=set(range(1, 6)))
    run = rl.LiveReading(["a"] * 5, ["para"] * 5, "T", str(tmp_path / "c"), None,
                         translate=rec.translate, synth=rec.synth, to_mp3=rec.to_mp3, workers=1)
    with pytest.raises(RuntimeError, match="Không dịch được"):
        asyncio.run(run.run())


def test_audio_starts_before_translation_finishes(tmp_path):
    """Cau dau co tieng khi cac lo sau con dang dich — muc dich cua tinh nang."""
    rec = Recorder()
    seen = {}

    async def scenario():
        gate = asyncio.Event()  # cac lo sau lo dau bi giu cho toi khi co tieng

        async def translate(batch, title):
            if batch[0][0] != 1:
                await gate.wait()
            return await rec.translate(batch, title)

        run = rl.LiveReading([f"L{i}" for i in range(80)], ["para"] * 80, "T", str(tmp_path / "c"), None,
                             translate=translate, synth=rec.synth, to_mp3=rec.to_mp3, workers=2)
        task = asyncio.create_task(run.run())
        while not run.ready:
            await asyncio.sleep(0.005)
        seen["translated_when_first_audio"] = sum(v is not None for v in run.vi)
        gate.set()
        await task
        seen["cues"] = len(run.ready)

    asyncio.run(scenario())
    assert seen["translated_when_first_audio"] == rl.FIRST_BATCH
    assert seen["cues"] == 80


# --- API -----------------------------------------------------------------------

HTML = ("<html><head><title>Doc</title></head><body><article>"
        + "".join(f"<p>Paragraph number {i} with enough words to count as real article text here.</p>"
                  for i in range(12))
        + "</article></body></html>")
URL = "https://blog.example.com/post"


@pytest.fixture
def api(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient

    from app import main, routes_reading, web_article

    monkeypatch.setattr(main, "OUTPUT_DIR", str(tmp_path / "output"))
    monkeypatch.setattr(routes_reading, "_states", {})
    monkeypatch.setattr(routes_reading, "_tasks", {})
    monkeypatch.setattr(routes_reading, "_live_runs", {})
    monkeypatch.setattr(routes_reading, "_warmup", lambda: None)
    monkeypatch.setattr(web_article, "fetch_html", lambda url, ua=None: (HTML, url))
    rec = Recorder()
    monkeypatch.setattr(rl, "translate_lines_default", rec.translate)
    monkeypatch.setattr("app.dub_helpers.synthesize_tts", rec.synth)

    def fake_mp3(wav, mp3):
        from pydub import AudioSegment
        AudioSegment.silent(duration=200).export(mp3, format="mp3")
        os.remove(wav)
        return 200

    monkeypatch.setattr(rl, "_to_mp3", fake_mp3)
    # TestClient khong giu event loop giua cac request -> tac vu nen bi huy;
    # bat coroutine lai va chay no trong test.
    pending = []

    def capture(coro):
        pending.append(coro)

        class _Pending:
            def done(self):
                return False

        return _Pending()

    monkeypatch.setattr(routes_reading.asyncio, "create_task", capture)
    return TestClient(main.app), rec, pending


def _finish(client, rid, pending):
    from app import routes_reading

    assert client.get(f"/api/reading/{rid}").json()["status"] == "live"
    asyncio.run(pending.pop())
    routes_reading._tasks.pop(rid, None)
    return client.get(f"/api/reading/{rid}").json()


def test_live_endpoint_streams_cues_then_writes_full_mp3(api, tmp_path):
    client, rec, pending = api
    rid = client.post("/api/reading/export", json={"url": URL}).json()["reading_id"]
    started = client.post(f"/api/reading/{rid}/live", json={"voice": "Ngọc Huyền"})
    assert started.status_code == 200, started.text
    assert started.json()["status"] == "live"
    body = _finish(client, rid, pending)
    assert body["status"] == "done", body
    assert body["output_file"].endswith("_vi.mp3")
    assert (tmp_path / "output" / body["output_file"]).is_file()
    live = body["live"]
    assert live["done"] and len(live["cues"]) == body["total_lines"]
    cue = client.get(live["cues"][0]["url"])
    assert cue.status_code == 200 and cue.headers["content-type"] == "audio/mpeg"
    assert body["translation_text"].startswith("[1] ")


def test_live_endpoint_replays_finished_run_same_voice(api):
    client, rec, pending = api
    rid = client.post("/api/reading/export", json={"url": URL}).json()["reading_id"]
    client.post(f"/api/reading/{rid}/live", json={"voice": "A"})
    _finish(client, rid, pending)
    calls = len(rec.synth_calls)
    again = client.post(f"/api/reading/{rid}/live", json={"voice": "A"}).json()
    assert again["status"] == "done" and again["live"]["done"] and not pending
    assert len(rec.synth_calls) == calls  # khong doc lai
    other = client.post(f"/api/reading/{rid}/live", json={"voice": "B"}).json()
    assert other["status"] == "live" and len(pending) == 1  # doi giong -> doc lai
    pending.pop().close()


def test_live_endpoint_refuses_second_start_and_unknown_reading(api):
    client, _, _ = api
    assert client.post("/api/reading/rd-000000000000/live", json={}).status_code == 404
    rid = client.post("/api/reading/export", json={"url": URL}).json()["reading_id"]
    from app import routes_reading

    class Running:
        def done(self):
            return False

    routes_reading._tasks[rid] = Running()
    assert client.post(f"/api/reading/{rid}/live", json={}).status_code == 409


def test_cue_route_rejects_bad_names(api):
    client, _, _ = api
    assert client.get("/api/reading/rd-000000000000/cue/..%2F..%2Fsecret.mp3").status_code == 404
    assert client.get("/api/reading/rd-000000000000/cue/l0000_00.mp3").status_code == 404
    assert client.get("/api/reading/bad/cue/l0000_00.mp3").status_code == 404


def test_seek_route_validates_line(api):
    client, _, _ = api
    assert client.post("/api/reading/rd-000000000000/seek", json={"line": "x"}).status_code == 400
    assert client.post("/api/reading/rd-000000000000/seek", json={"line": 3}).json() == {"ok": True, "running": False}
