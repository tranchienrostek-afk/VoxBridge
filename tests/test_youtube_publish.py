import time
import os
import sys
import textwrap

import pytest
from fastapi.testclient import TestClient

from app import jobs_store, main, routes_youtube, youtube_external
from app.youtube_publish import (
    Cue,
    YouTubePublishError,
    build_render_command_from_dubbed,
    build_render_command_from_live_sync,
    build_small_subtitle_ass,
    build_video_metadata,
    cues_from_manifest,
    cues_from_srt,
    title_from_filename,
)

client = TestClient(main.app)

SRT = textwrap.dedent("""\
    1
    00:00:00,000 --> 00:00:02,500
    <font color="yellow">Xin chào các bạn.</font>

    2
    00:00:03,000 --> 00:00:05,000
    <font color="yellow">Hôm nay ta học {mã} Python.</font>

""")


def _video_job_files(tmp_path, stem="Bai giang [abc123]_vi"):
    for suffix in (".mp4", ".srt", "_combined.mp4", "_present.mp4", "_subbed.mp4"):
        content = SRT if suffix == ".srt" else "x"
        (tmp_path / f"{stem}{suffix}").write_text(content, encoding="utf-8")
    return {
        "id": "job1",
        "status": "done",
        "output_mode": "video",
        "output_file": f"{stem}.mp4",
        "subtitle_file": f"{stem}.srt",
        "subtitle_styled_video_file": f"{stem}_subbed.mp4",
        "presentation_file": f"{stem}_present.mp4",
        "combined_file": f"{stem}_combined.mp4",
        "url": "https://www.youtube.com/watch?v=abc123",
    }


# ─── Chọn nguồn: luôn là bản lồng tiếng sạch, không slide/ghép/burn-in cũ ───

def test_video_job_publishes_clean_dub_never_presentation_or_combined(tmp_path):
    plan = routes_youtube.plan_publish_source(_video_job_files(tmp_path), str(tmp_path))

    assert plan.kind == "dubbed"
    assert os.path.basename(plan.dubbed_video) == "Bai giang [abc123]_vi.mp4"
    assert plan.render_name == "Bai giang [abc123]_vi_youtube.mp4"
    assert plan.title == "Bai giang"
    for forbidden in ("_present", "_combined", "_subbed"):
        assert forbidden not in plan.dubbed_video


def test_video_job_without_srt_is_rejected(tmp_path):
    data = _video_job_files(tmp_path)
    os.remove(tmp_path / data["subtitle_file"])
    with pytest.raises(YouTubePublishError, match="phụ đề"):
        routes_youtube.plan_publish_source(data, str(tmp_path))


def test_unfinished_job_is_rejected(tmp_path):
    data = {**_video_job_files(tmp_path), "status": "dubbing"}
    with pytest.raises(YouTubePublishError, match="lồng tiếng xong"):
        routes_youtube.plan_publish_source(data, str(tmp_path))


def test_live_sync_job_plans_source_video_plus_vi_track(tmp_path):
    data = {
        "id": "job2", "status": "done", "output_mode": "live_sync", "output_file": None,
        "live_sync": {"sync_id": "cs_abc_123", "source_url": "https://www.coursera.org/learn/x/lecture/1"},
    }
    plan = routes_youtube.plan_publish_source(data, str(tmp_path))

    assert plan.kind == "live_sync"
    assert plan.sync_id == "cs_abc_123"
    assert plan.source_url == "https://www.coursera.org/learn/x/lecture/1"
    assert plan.render_name == "livesync_cs_abc_123_youtube.mp4"


# ─── Phụ đề nhỏ ở đáy ─────────────────────────────────────────────────────

def test_cues_from_srt_strip_color_and_brace_tags(tmp_path):
    srt = tmp_path / "a.srt"
    srt.write_text(SRT, encoding="utf-8")
    cues = cues_from_srt(str(srt))

    assert [c.text for c in cues] == ["Xin chào các bạn.", "Hôm nay ta học Python."]
    assert cues[0].start == 0.0 and cues[0].end == 2.5


def test_cues_from_manifest_skip_untranslated_segments():
    manifest = {"segments": [
        {"start": 0, "end": 2, "text": "Hi", "translation": "Chào"},
        {"start": 2, "end": 4, "text": "skip", "translation": ""},
        {"start": 4, "end": 4, "text": "zero", "translation": "Rỗng"},
    ]}
    assert cues_from_manifest(manifest) == [Cue(0.0, 2.0, "Chào")]


def test_small_subtitle_is_bottom_centered_vietnamese_only():
    ass = build_small_subtitle_ass([Cue(1.0, 2.5, "Xin chào")], 1920, 1080)
    style = next(line for line in ass.splitlines() if line.startswith("Style: Default"))
    fields = style.split(",")

    assert int(fields[2]) == 39            # nhỏ hơn mặc định 48px của burn-in thường
    assert fields[18] == "2"               # Alignment 2 = giữa, đáy
    assert "Dialogue: 0,0:00:01.00,0:00:02.50,Default,,0,0,0,,Xin chào" in ass
    assert ass.count("Dialogue:") == 1     # không có dòng tiếng Anh kèm theo


def test_small_subtitle_scales_with_video_height():
    style = next(l for l in build_small_subtitle_ass([], 1280, 720).splitlines() if l.startswith("Style:"))
    assert int(style.split(",")[2]) == 26


# ─── Lệnh ffmpeg ──────────────────────────────────────────────────────────

def test_dubbed_render_burns_subs_and_keeps_dubbed_audio():
    cmd = build_render_command_from_dubbed("ffmpeg", "in_vi.mp4", "j.ass", "out.mp4")

    assert cmd.count("-i") == 1
    assert cmd[cmd.index("-vf") + 1] == "ass=j.ass"
    assert cmd[cmd.index("-c:a") + 1] == "copy"


def test_live_sync_render_mixes_vi_track_with_ducking():
    cmd = build_render_command_from_live_sync("ffmpeg", "src.mp4", "vi.mp3", "j.ass", "out.mp4")
    graph = cmd[cmd.index("-filter_complex") + 1]

    assert cmd.count("-i") == 2
    assert "sidechaincompress" in graph and "[0:v]ass=j.ass[v]" in graph
    assert ["-map", "[v]", "-map", "[a]"] == cmd[cmd.index("-map"):cmd.index("-map") + 4]


# ─── Metadata ─────────────────────────────────────────────────────────────

def test_metadata_defaults_private_education_and_strips_angle_brackets(monkeypatch):
    monkeypatch.delenv("YOUTUBE_DEFAULT_PRIVACY", raising=False)
    meta = build_video_metadata("a <b> " + "x" * 200, source_url="https://u/1")

    assert meta["status"]["privacyStatus"] == "private"
    assert meta["snippet"]["categoryId"] == "27"
    assert meta["snippet"]["defaultAudioLanguage"] == "vi"
    assert "<" not in meta["snippet"]["title"] and ">" not in meta["snippet"]["title"]
    assert len(meta["snippet"]["title"]) <= 100
    assert "https://u/1" in meta["snippet"]["description"]


def test_metadata_rejects_unknown_privacy():
    assert build_video_metadata("t", privacy="everyone")["status"]["privacyStatus"] == "private"
    assert build_video_metadata("t", privacy="unlisted")["status"]["privacyStatus"] == "unlisted"


def test_title_from_filename_drops_id_and_suffixes():
    assert title_from_filename("Intro to AI [xYz_12]_vi.mp4") == "Intro to AI"
    assert title_from_filename("1f004b7e_How_to_Build.mp4") == "How to Build"


# ─── Công cụ upload của skill youtube-upload ───────────────────────────────

def test_parse_check_output():
    assert youtube_external.parse_check_output("Video: 3\nOK Kênh A (UC1)") == {
        "connected": True, "channel": "Kênh A (UC1)",
    }
    assert youtube_external.parse_check_output("TOKEN_DEAD invalid_grant")["connected"] is False


def _fake_tool(tmp_path, body):
    tools = tmp_path / "proj" / "tools"
    tools.mkdir(parents=True)
    script = tools / "yt_upload_one.py"
    script.write_text(textwrap.dedent(body), encoding="utf-8")
    return script


def _point_tool(monkeypatch, tool, check=None):
    monkeypatch.setenv("YOUTUBE_UPLOAD_PYTHON", sys.executable)
    monkeypatch.setenv("YOUTUBE_UPLOAD_TOOL", str(tool))
    monkeypatch.setenv("YOUTUBE_UPLOAD_CHECK", str(check) if check else str(tool.parent / "missing.py"))
    youtube_external._check_cache.clear()


def test_upload_with_tool_passes_metadata_and_reports_progress(tmp_path, monkeypatch):
    args_log = tmp_path / "args.txt"
    tool = _fake_tool(tmp_path, f"""
        import sys, pathlib
        pathlib.Path(r"{args_log}").write_text("\\n".join(sys.argv[1:]) + "\\n" +
            pathlib.Path(sys.argv[sys.argv.index("--desc-file") + 1]).read_text(encoding="utf-8"), encoding="utf-8")
        print("  Upload: 40%", flush=True)
        print("  Upload: 100%", flush=True)
        print("Da upload: https://youtu.be/AbC_123-xyz", flush=True)
    """)
    _point_tool(monkeypatch, tool)
    video = tmp_path / "v.mp4"
    video.write_bytes(b"x")
    seen = []

    video_id = youtube_external.upload_with_tool(
        str(video), build_video_metadata("Bài 1", source_url="https://u/1"),
        progress=lambda sent, total: seen.append(sent),
    )

    assert video_id == "AbC_123-xyz"
    assert seen == [40, 100]
    logged = args_log.read_text(encoding="utf-8")
    assert "--privacy\nprivate" in logged and "--category\n27" in logged
    assert "[Lồng tiếng Việt] Bài 1" in logged and "https://u/1" in logged


def test_upload_with_tool_refuses_when_token_dead(tmp_path, monkeypatch):
    tool = _fake_tool(tmp_path, "raise SystemExit('should not run')")
    check = tool.parent / "check.py"
    check.write_text("print('TOKEN_DEAD invalid_grant')", encoding="utf-8")
    _point_tool(monkeypatch, tool, check)
    video = tmp_path / "v.mp4"
    video.write_bytes(b"x")

    with pytest.raises(YouTubePublishError, match="hết hạn"):
        youtube_external.upload_with_tool(str(video), build_video_metadata("t"))


def test_upload_with_tool_surfaces_tool_failure(tmp_path, monkeypatch):
    tool = _fake_tool(tmp_path, "print('quotaExceeded'); raise SystemExit(1)")
    _point_tool(monkeypatch, tool)
    video = tmp_path / "v.mp4"
    video.write_bytes(b"x")

    with pytest.raises(YouTubePublishError, match="quotaExceeded"):
        youtube_external.upload_with_tool(str(video), build_video_metadata("t"))


# ─── API ──────────────────────────────────────────────────────────────────

@pytest.fixture
def done_video_job(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "OUTPUT_DIR", str(tmp_path))
    files = _video_job_files(tmp_path)
    job = main.Job("ytjob1", files["url"], source="youtube", output_mode="video")
    job.status = "done"
    job.video_filename = files["output_file"]
    job.subtitle_filename = files["subtitle_file"]
    main.jobs[job.id] = job
    routes_youtube._publish_tasks.pop(job.id, None)
    yield job
    main.jobs.pop(job.id, None)
    routes_youtube._publish_tasks.pop(job.id, None)


def test_publish_requires_logged_in_channel(done_video_job, monkeypatch):
    monkeypatch.setattr(routes_youtube, "uploader_status", lambda force_check=False: {
        "configured": True, "connected": False,
    })
    res = client.post(f"/api/jobs/{done_video_job.id}/youtube", json={})
    assert res.status_code == 409
    assert "đăng nhập lại" in res.json()["detail"]


def test_refused_publish_stays_visible_to_status_polls(done_video_job, monkeypatch):
    # Regression (2026-10-16): the popup polls GET every 2s. A refusal that
    # was only in the POST response got replaced by "idle" on the next poll,
    # so the click looked like a silent background upload.
    monkeypatch.setattr(routes_youtube, "uploader_status", lambda force_check=False: {
        "configured": True, "connected": False,
    })
    client.post(f"/api/jobs/{done_video_job.id}/youtube", json={})

    status = client.get(f"/api/jobs/{done_video_job.id}/youtube").json()
    assert status["status"] == "error"
    assert "đăng nhập lại" in status["error"]
    assert status["reason"] == "token_dead"


# ─── Đăng nhập lại YouTube bằng nút (chạy lệnh đăng nhập của công cụ) ─────

def _fake_login_project(tmp_path, monkeypatch, get_service_body):
    tool = _fake_tool(tmp_path, "print('upload')")
    root = tool.parent.parent
    (root / "pipeline").mkdir()
    (root / "pipeline" / "__init__.py").write_text("", encoding="utf-8")
    (root / "pipeline" / "youtube.py").write_text(
        "import pathlib, time\ndef get_service():\n    " + get_service_body + "\n", encoding="utf-8",
    )
    check = tmp_path / "check.py"
    check.write_text(
        "import pathlib\n"
        f"print('OK Kenh Test' if pathlib.Path(r'{root / 'token.json'}').exists() else 'TOKEN_DEAD')\n",
        encoding="utf-8",
    )
    _point_tool(monkeypatch, tool, check)
    monkeypatch.setattr(youtube_external, "_login", youtube_external._new_login_state())


def _wait_login_finished(timeout=30.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        status = youtube_external.login_status()
        if status["state"] != "running":
            return status
        time.sleep(0.2)
    raise AssertionError("login never finished")


def test_login_runs_tool_login_then_reports_connected_channel(tmp_path, monkeypatch):
    _fake_login_project(tmp_path, monkeypatch, "pathlib.Path('token.json').write_text('t')")

    started = youtube_external.start_login()
    assert started["state"] == "running"
    assert youtube_external.start_login()["state"] == "running"  # bấm 2 lần không mở 2 trình duyệt

    status = _wait_login_finished()
    assert status["state"] == "done"
    assert status["channel"] == "Kenh Test"


def test_login_reports_error_when_token_still_dead(tmp_path, monkeypatch):
    _fake_login_project(tmp_path, monkeypatch, "pass")
    youtube_external.start_login()
    status = _wait_login_finished()
    assert status["state"] == "error"
    assert status["message"]


def test_login_gives_up_when_nobody_clicks_allow(tmp_path, monkeypatch):
    _fake_login_project(tmp_path, monkeypatch, "time.sleep(60)")
    monkeypatch.setattr(youtube_external, "_LOGIN_TIMEOUT_SECONDS", 0.5)
    youtube_external.start_login()
    status = _wait_login_finished(timeout=10)
    assert status["state"] == "error"
    assert "5 phút" in status["message"] or "huỷ" in status["message"]


def test_login_success_clears_token_dead_refusals(done_video_job, monkeypatch):
    monkeypatch.setattr(routes_youtube, "uploader_status", lambda force_check=False: {
        "configured": True, "connected": False,
    })
    client.post(f"/api/jobs/{done_video_job.id}/youtube", json={})
    monkeypatch.setattr(youtube_external, "start_login", lambda: {"state": "running", "message": "m"})
    monkeypatch.setattr(youtube_external, "login_status", lambda: {
        "state": "done", "message": "Đã kết nối kênh: X", "channel": "X",
    })

    assert client.post("/api/youtube/login").json()["state"] == "running"
    assert client.get("/api/youtube/login").json()["channel"] == "X"
    assert client.get(f"/api/jobs/{done_video_job.id}/youtube").json()["status"] == "idle"


def test_publish_runs_render_then_upload_and_persists_url(done_video_job, monkeypatch, tmp_path):
    monkeypatch.setattr(routes_youtube, "uploader_status", lambda force_check=False: {
        "configured": True, "connected": True,
    })
    rendered = tmp_path / "r.mp4"
    rendered.write_bytes(b"x")
    calls = {}

    async def fake_render(job_id, plan, source, update):
        calls["plan"] = plan
        return str(rendered), "Bai giang"

    def fake_upload(path, metadata, progress=None):
        calls["upload"] = (path, metadata["status"]["privacyStatus"])
        return "VID123"

    monkeypatch.setattr(routes_youtube, "render_publish_video", fake_render)
    monkeypatch.setattr(youtube_external, "upload_with_tool", fake_upload)

    # Client trong `with`: một event loop sống suốt test. Không có `with`, mỗi
    # request chạy trên loop riêng bị đóng ngay sau đó -> tác vụ đăng nền (chạy
    # upload trong thread) có lúc bị bỏ dở ở "uploading" (test chập chờn).
    with TestClient(main.app) as live:
        res = live.post(f"/api/jobs/{done_video_job.id}/youtube", json={})
        assert res.status_code == 200
        for _ in range(100):
            status = live.get(f"/api/jobs/{done_video_job.id}/youtube").json()
            if status["status"] != "running":
                break
            time.sleep(0.02)

    assert status["status"] == "done", status
    assert status["url"] == "https://www.youtube.com/watch?v=VID123"
    assert calls["upload"] == (str(rendered), "private")
    assert calls["plan"].kind == "dubbed"
    snapshot = jobs_store.load_job_snapshot(str(tmp_path), done_video_job.id)
    assert snapshot["youtube_url"] == "https://www.youtube.com/watch?v=VID123"

    # Bấm lần nữa: không upload trùng.
    calls.pop("upload")
    again = client.post(f"/api/jobs/{done_video_job.id}/youtube", json={})
    assert again.json()["status"] == "done" and "upload" not in calls


# ─── Popup extension: tìm job đã xong trong lịch sử sau khi server khởi động lại ───

def _write_snapshot(output_dir, snapshot):
    path = jobs_store.job_snapshot_path(str(output_dir), snapshot["id"])
    path.parent.mkdir(parents=True, exist_ok=True)
    import json
    path.write_text(json.dumps(snapshot), encoding="utf-8")
    jobs_store.update_jobs_index(str(output_dir), snapshot)


def test_quick_dub_status_falls_back_to_done_history_job(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "OUTPUT_DIR", str(tmp_path))
    url = "https://www.youtube.com/watch?v=hist01"
    _write_snapshot(tmp_path, {"id": "old1", "url": url, "source_url": url, "status": "error",
                               "output_mode": "live_sync", "updated_at": "2026-10-01T10:00:00"})
    _write_snapshot(tmp_path, {"id": "old2", "url": url, "source_url": url, "status": "done",
                               "output_mode": "live_sync", "updated_at": "2026-10-02T10:00:00",
                               "live_sync": {"sync_id": "yt_x"}, "youtube_url": None})

    body = client.get("/api/quick-dub/status", params={"url": url}).json()

    assert body["job"]["id"] == "old2"
    assert body["job"]["status"] == "done"


def test_quick_dub_status_unknown_url_is_null(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "OUTPUT_DIR", str(tmp_path))
    body = client.get("/api/quick-dub/status", params={"url": "https://www.youtube.com/watch?v=none"}).json()
    assert body["job"] is None


def test_history_index_exposes_youtube_url(tmp_path):
    _write_snapshot(tmp_path, {"id": "y1", "status": "done", "youtube_url": "https://www.youtube.com/watch?v=Z"})
    assert jobs_store.load_jobs_index(str(tmp_path))["y1"]["youtube_url"] == "https://www.youtube.com/watch?v=Z"


def test_publish_accepts_live_sync_job_that_history_repairs_to_done(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "OUTPUT_DIR", str(tmp_path))
    url = "https://www.youtube.com/watch?v=stale1"
    _write_snapshot(tmp_path, {"id": "stale1", "url": url, "source_url": url, "status": "translating",
                               "output_mode": "live_sync"})
    from app import routes_jobs_history

    def fake_repair(_output_dir, entry):
        return routes_jobs_history._apply_live_sync_manifest(
            entry, url, {"sync_id": "yt_stale", "segments_total": 2, "segments_ready": 2},
        )

    monkeypatch.setattr(routes_jobs_history, "_repair_stale_live_sync_entry", fake_repair)
    data = routes_youtube._job_data("stale1")
    plan = routes_youtube.plan_publish_source(data, str(tmp_path))

    assert plan.kind == "live_sync" and plan.sync_id == "yt_stale"


# ─── Nút "🗑 Xoá file trên máy" sau khi đã đăng YouTube ─────────────────────

def _published_live_sync_job(tmp_path, monkeypatch, youtube_url="https://www.youtube.com/watch?v=UP1"):
    out, dl = tmp_path / "out", tmp_path / "dl"
    out.mkdir()
    dl.mkdir()
    monkeypatch.setattr(main, "OUTPUT_DIR", str(out))
    monkeypatch.setattr(main, "DOWNLOADS_DIR", str(dl))
    url = "https://www.youtube.com/watch?v=src01"
    _write_snapshot(out, {"id": "pub1", "url": url, "source_url": url, "status": "done",
                          "output_mode": "live_sync", "youtube_url": youtube_url,
                          "live_sync": {"sync_id": "yt_src01_h", "source_url": url}})
    render = out / "livesync_yt_src01_h_youtube.mp4"
    render.write_bytes(b"x" * 1000)
    (out / "livesync_yt_src01_h_youtube.mp4.json").write_text("{}", encoding="utf-8")
    (dl / "youtube_yt_src01_h").mkdir()
    (dl / "youtube_yt_src01_h" / "src.mp4").write_bytes(b"y" * 500)
    return out, dl, render


def test_cleanup_refuses_before_the_video_is_on_youtube(tmp_path, monkeypatch):
    _, _, render = _published_live_sync_job(tmp_path, monkeypatch, youtube_url=None)
    res = client.post("/api/jobs/pub1/youtube/cleanup")
    assert res.status_code == 409
    assert render.exists()


def test_cleanup_after_publish_frees_render_and_source_but_keeps_the_dub(tmp_path, monkeypatch):
    out, dl, render = _published_live_sync_job(tmp_path, monkeypatch)
    assert client.get("/api/jobs/pub1/youtube").json()["local_files"] is True

    body = client.post("/api/jobs/pub1/youtube/cleanup").json()

    assert body["freed_bytes"] >= 1500
    assert not render.exists()
    assert not (dl / "youtube_yt_src01_h").exists()
    assert (out / "jobs").is_dir()  # lịch sử job vẫn còn
    after = client.get("/api/jobs/pub1/youtube").json()
    assert after["status"] == "done" and after["local_files"] is False
