"""Đăng cả lô lên YouTube + dọn file sau đăng (app/batch_youtube.py, app/routes_batch_youtube.py)."""
import asyncio
import json
import os
import time

from app import batch_youtube as by
from app import live_sync
from app import linkedin_translate_batches as batches
from app import routes_batch_youtube as rby


def _key(url):
    return url.rsplit("/", 1)[-1]


def test_lectures_to_publish_skips_unfinished_published_and_registered():
    state = {"lectures": [
        {"order": 3, "status": "done", "sync_id": "s3", "url": "u/c"},
        {"order": 1, "status": "done", "sync_id": "s1", "url": "u/a"},
        {"order": 2, "status": "done", "sync_id": "s2", "url": "u/b", "youtube_url": "https://youtu.be/x"},
        {"order": 4, "status": "running", "sync_id": None, "url": "u/d"},
        {"order": 5, "status": "done", "sync_id": "s5", "url": "u/e"},
    ]}
    todo = by.lectures_to_publish(state, {"e": {"url": "y"}}, _key)
    assert [lec["order"] for lec in todo] == [1, 3]
    assert not by.is_batch_settled(state)
    assert by.is_batch_settled({"lectures": [{"status": "done"}, {"status": "error"}]})


def test_quota_errors_are_recognized():
    assert by.is_quota_error("Công cụ upload thất bại: HttpError 403 quotaExceeded")
    assert by.is_quota_error("The user has exceeded the number of videos they may upload (uploadLimitExceeded)")
    assert not by.is_quota_error("ffmpeg dựng video lỗi: Invalid data")


def test_title_uses_lecture_and_course_part():
    state = {"course_title": "AI in Healthcare · 2. Clinical Data · M1–M4"}
    assert by.publish_title(state, {"title": "Intro"}) == "Intro | M1–M4"
    assert by.publish_title({"course_title": "Module 3"}, {"title": "Intro"}) == "Intro"
    desc = by.publish_description(state, {"url": "https://coursera.org/x"})
    assert "Clinical Data" in desc and "https://coursera.org/x" in desc


def test_registry_roundtrip(tmp_path):
    by.record_published(str(tmp_path), "k1", {"url": "a"})
    by.record_published(str(tmp_path), "k2", {"url": "b"})
    assert set(by.load_registry(str(tmp_path))) == {"k1", "k2"}
    assert by.load_registry(str(tmp_path / "missing")) == {}


def test_prune_keeps_only_current_audio_of_complete_manifest(tmp_path):
    sync_id = "yt_abc_0123456789abcdef"
    art = live_sync.artifact_dir(str(tmp_path), sync_id)
    art.mkdir(parents=True)
    for i in range(4):
        (art / f"audio_{i:06d}.mp3").write_bytes(b"x" * 100)
    live_sync.save_manifest(str(tmp_path), {
        "sync_id": sync_id, "audio_filename": "audio_000003.mp3", "duration_seconds": 3,
        "segments_total": 1, "segments_ready": 1,
        "segments": [{"start": 0, "end": 1, "text": "a", "translation": "b", "ready": True}],
    })
    assert by.prune_live_sync_artifact(str(tmp_path), sync_id) == 300
    assert sorted(p.name for p in art.glob("audio_*.mp3")) == ["audio_000003.mp3"]


def test_prune_never_touches_unfinished_manifest(tmp_path):
    sync_id = "yt_def_0123456789abcdef"
    art = live_sync.artifact_dir(str(tmp_path), sync_id)
    art.mkdir(parents=True)
    (art / "audio_000000.mp3").write_bytes(b"x")
    (art / "audio_000001.mp3").write_bytes(b"x")
    live_sync.save_manifest(str(tmp_path), {
        "sync_id": sync_id, "audio_filename": "audio_000001.mp3", "duration_seconds": 3,
        "segments_total": 2, "segments_ready": 1,
        "segments": [{"start": 0, "end": 1, "text": "a", "translation": "b", "ready": False}],
    })
    assert by.prune_live_sync_artifact(str(tmp_path), sync_id) == 0
    assert len(list(art.glob("audio_*.mp3"))) == 2


def test_cleanup_removes_render_download_and_tts_cache_but_not_shared_dirs(tmp_path, monkeypatch):
    from app import cache

    url = "https://www.coursera.org/learn/intro-to-healthcare/lecture/Kc38u/providers"
    downloads = tmp_path / "downloads"
    shared = downloads / "_uploads"
    shared.mkdir(parents=True)
    (shared / "keep.mp4").write_bytes(b"k")
    own = downloads / "youtube_sync1"
    own.mkdir()
    video = own / "lecture.mp4"
    video.write_bytes(b"v" * 50)
    cache.save_video_cache(url, str(video), str(downloads))
    tts = by.tts_cache_dir(str(downloads), url)
    tts.mkdir(parents=True)
    (tts / "a.wav").write_bytes(b"w" * 20)
    render = tmp_path / "out" / "livesync_sync1_youtube.mp4"
    render.parent.mkdir()
    render.write_bytes(b"r" * 10)

    freed = by.cleanup_after_publish(str(tmp_path / "out"), str(downloads), "sync1", url, str(render))

    assert freed == 80
    assert not render.exists() and not own.exists() and not tts.exists()
    assert (shared / "keep.mp4").exists()
    assert cache.get_cached_video(url, str(downloads)) is None


def test_idle_tts_dirs_respects_keep_and_age(tmp_path):
    root = tmp_path / "_cache" / "tts"
    for name in ("old", "fresh", "kept"):
        (root / name).mkdir(parents=True)
        (root / name / "a.wav").write_bytes(b"x")
    old = time.time() - 3 * 86400
    for name in ("old", "kept"):
        os.utime(root / name / "a.wav", (old, old))
    stale = by.idle_tts_cache_dirs(str(tmp_path), keep_ids={"kept"})
    assert [p.name for p in stale] == ["old"]


def test_run_batch_publish_uploads_records_and_cleans(tmp_path, monkeypatch):
    output_dir, downloads = str(tmp_path / "out"), str(tmp_path / "dl")
    os.makedirs(output_dir)
    state = {"course_id": "list-x", "course_title": "AI · Part", "status": "done", "lectures": [
        {"lecture_id": "a", "order": 1, "title": "One", "status": "done", "sync_id": "s1", "url": "https://x/1"},
        {"lecture_id": "b", "order": 2, "title": "Two", "status": "done", "sync_id": "s2", "url": "https://x/2"},
    ]}
    path = batches.translate_batch_path(output_dir, "list-x")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state), encoding="utf-8")

    monkeypatch.setattr(rby, "_dirs", lambda: (output_dir, downloads))
    uploads, cleaned = [], []

    async def fake_render(job_id, plan, source, update):
        return os.path.join(output_dir, plan.render_name), "ignored"

    import app.routes_youtube as ry
    monkeypatch.setattr(ry, "render_publish_video", fake_render)
    monkeypatch.setattr(rby.youtube_external, "upload_with_tool",
                        lambda p, meta, cb: uploads.append(meta) or f"vid{len(uploads)}")
    monkeypatch.setattr(rby.by, "cleanup_after_publish", lambda *a: cleaned.append(a[2]) or 5)

    rby._status["list-x"] = {"status": "running", "published": [], "errors": [], "freed_bytes": 0}
    asyncio.run(rby.run_batch_publish("list-x", "private", follow=False))

    status = rby._status["list-x"]
    assert status["status"] == "done" and status["freed_bytes"] == 10
    assert [m["status"]["privacyStatus"] for m in uploads] == ["private", "private"]
    assert uploads[0]["snippet"]["title"] == "[Lồng tiếng Việt] One | Part"
    assert cleaned == ["s1", "s2"]
    saved = batches.load_translate_batch(output_dir, "list-x")
    assert [lec["youtube_url"] for lec in saved["lectures"]] == [
        "https://www.youtube.com/watch?v=vid1", "https://www.youtube.com/watch?v=vid2"]

    # Chạy lại: không đăng trùng.
    rby._status["list-x"] = {"status": "running", "published": [], "errors": [], "freed_bytes": 0}
    asyncio.run(rby.run_batch_publish("list-x", "private", follow=False))
    assert len(uploads) == 2


def test_run_batch_publish_stops_on_quota(tmp_path, monkeypatch):
    output_dir = str(tmp_path / "out")
    os.makedirs(output_dir)
    state = {"course_id": "list-q", "lectures": [
        {"lecture_id": "a", "order": 1, "title": "One", "status": "done", "sync_id": "s1", "url": "https://x/1"},
        {"lecture_id": "b", "order": 2, "title": "Two", "status": "done", "sync_id": "s2", "url": "https://x/2"},
    ]}
    path = batches.translate_batch_path(output_dir, "list-q")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state), encoding="utf-8")
    monkeypatch.setattr(rby, "_dirs", lambda: (output_dir, str(tmp_path)))
    calls = []

    async def fake_render(job_id, plan, source, update):
        return "r.mp4", ""

    def fail_upload(*_):
        calls.append(1)
        raise rby.YouTubePublishError("Công cụ upload thất bại: quotaExceeded")

    import app.routes_youtube as ry
    monkeypatch.setattr(ry, "render_publish_video", fake_render)
    monkeypatch.setattr(rby.youtube_external, "upload_with_tool", fail_upload)
    monkeypatch.setattr(rby, "QUOTA_RETRY_SECONDS", 0)
    monkeypatch.setattr(rby, "MAX_QUOTA_WAITS", 2)
    rby._status["list-q"] = {"status": "running", "published": [], "errors": [], "freed_bytes": 0}
    asyncio.run(rby.run_batch_publish("list-q", "private", follow=False))
    # Chờ hạn mức rồi thử lại cùng bài (không bỏ qua bài), tới khi quá số lần chờ.
    assert rby._status["list-q"]["status"] == "quota" and len(calls) == 3


def test_needs_publish_resume_only_for_requested_batches_with_work():
    done = {"lecture_id": "a", "order": 1, "status": "done", "sync_id": "s1", "url": "u/a"}
    pending = {"lecture_id": "b", "order": 2, "status": "pending", "url": "u/b"}
    assert not by.needs_publish_resume({"lectures": [done]}, {}, _key)  # chưa từng bấm đăng
    req = {"youtube_publish": {"privacy": "private", "follow": True}}
    assert by.needs_publish_resume({**req, "lectures": [done]}, {}, _key)
    assert not by.needs_publish_resume({**req, "lectures": [done]}, {"a": {}}, _key)
    assert by.needs_publish_resume({**req, "lectures": [{**done, "youtube_url": "x"}, pending]}, {}, _key)
    no_follow = {"youtube_publish": {"follow": False}, "lectures": [{**done, "youtube_url": "x"}, pending]}
    assert not by.needs_publish_resume(no_follow, {}, _key)


def test_resume_requested_publishes_relaunches_persisted_requests(tmp_path, monkeypatch):
    output_dir = str(tmp_path)
    root = batches.translate_batches_root(output_dir)
    root.mkdir(parents=True, exist_ok=True)
    lec = {"lecture_id": "a", "order": 1, "status": "done", "sync_id": "s1", "url": "https://x/1"}
    (root / "list-a.json").write_text(json.dumps(
        {"course_id": "list-a", "youtube_publish": {"privacy": "private", "follow": True}, "lectures": [lec]}),
        encoding="utf-8")
    (root / "list-b.json").write_text(json.dumps({"course_id": "list-b", "lectures": [lec]}), encoding="utf-8")
    launched = []
    monkeypatch.setattr(rby, "_launch", lambda b, p, f, c: launched.append((b, p, f)) or {})
    assert rby.resume_requested_publishes(output_dir) == ["list-a"]
    assert launched == [("list-a", "private", True)]


def test_publish_refuses_when_upload_tool_is_on_another_channel(tmp_path, monkeypatch):
    output_dir = str(tmp_path / "out")
    os.makedirs(output_dir)
    state = {"course_id": "list-c", "youtube_publish": {"privacy": "private", "follow": False, "channel": "Kênh A"},
             "lectures": [{"lecture_id": "a", "order": 1, "title": "One", "status": "done", "sync_id": "s1",
                           "url": "https://x/1"}]}
    path = batches.translate_batch_path(output_dir, "list-c")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state), encoding="utf-8")
    monkeypatch.setattr(rby, "_dirs", lambda: (output_dir, str(tmp_path)))
    uploads = []

    async def fake_render(job_id, plan, source, update):
        return "r.mp4", ""

    import app.routes_youtube as ry
    monkeypatch.setattr(ry, "render_publish_video", fake_render)
    monkeypatch.setattr(rby.youtube_external, "check_connection", lambda force=False: {"connected": True, "channel": "Kênh B"})
    monkeypatch.setattr(rby.youtube_external, "upload_with_tool", lambda *a: uploads.append(a) or "v")
    rby._status["list-c"] = {"status": "running", "published": [], "errors": [], "freed_bytes": 0}
    asyncio.run(rby.run_batch_publish("list-c", "private", follow=False))
    assert uploads == [] and "kênh khác" in rby._status["list-c"]["errors"][0]["error"]
