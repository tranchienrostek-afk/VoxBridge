from app import jobs_store, main


def _make_job(job_id="abc12345", url="https://fpt.udemy.com/course/x/learn/lecture/1", output_mode="video"):
    return main.Job(
        job_id, url,
        source="udemy",
        tts_engine="vieneu",
        voice="Ngọc Linh",
        content_mode="education",
        ai_auto=True,
        output_mode=output_mode,
    )


def test_save_and_load_job_snapshot_roundtrip(tmp_path):
    output_dir = str(tmp_path / "output")
    job = _make_job()
    job.update("downloading", 10, "Dang tai video...")

    snapshot = jobs_store.save_job_snapshot(output_dir, job)

    loaded = jobs_store.load_job_snapshot(output_dir, job.id)
    assert loaded is not None
    assert loaded["id"] == job.id
    assert loaded["status"] == "downloading"
    assert loaded["progress"] == 10
    assert snapshot["settings"]["tts_engine"] == "vieneu"
    assert snapshot["settings"]["voice"] == "Ngọc Linh"


def test_snapshot_never_stores_cookies_or_tokens(tmp_path):
    output_dir = str(tmp_path / "output")
    job = _make_job()
    job.cookies_file = "cookies/cookies_secret123.txt"
    job.update("downloading", 5, "Dang tai...")

    snapshot = jobs_store.save_job_snapshot(output_dir, job)

    dumped = str(snapshot)
    assert "cookies_secret123" not in dumped
    assert "cookies_file" not in snapshot
    assert "cookies_file" not in snapshot["settings"]


def test_load_job_snapshot_returns_none_for_unknown_job(tmp_path):
    assert jobs_store.load_job_snapshot(str(tmp_path / "output"), "does-not-exist") is None


def test_jobs_index_reflects_latest_status(tmp_path):
    output_dir = str(tmp_path / "output")
    job = _make_job()
    job.update("downloading", 5, "Dang tai...")
    jobs_store.save_job_snapshot(output_dir, job)

    job.update("done", 100, "Hoan thanh!")
    jobs_store.save_job_snapshot(output_dir, job)

    idx = jobs_store.load_jobs_index(output_dir)
    assert idx[job.id]["status"] == "done"
    assert idx[job.id]["progress"] == 100


def test_build_snapshot_captures_live_sync_metadata_when_present(tmp_path):
    job = _make_job(output_mode="live_sync")
    job.live_sync_id = "ud_1_abc"
    job.live_sync_audio_url = "/api/live-sync/ud_1_abc/audio"
    job.live_sync_manifest_url = "/api/live-sync/ud_1_abc/manifest"
    job.update("done", 100, "Live sync san sang")

    snapshot = jobs_store.build_snapshot(job)
    assert snapshot["live_sync"]["sync_id"] == "ud_1_abc"
    assert snapshot["settings"]["output_mode"] == "live_sync"


def test_build_snapshot_captures_presentation_and_combined_files(tmp_path):
    job = _make_job()
    job.presentation_filename = "lecture_vi_present.mp4"
    job.combined_filename = "lecture_vi_combined.mp4"
    job.create_presentation = True
    job.update("done", 100, "Hoan thanh!")

    snapshot = jobs_store.build_snapshot(job)
    assert snapshot["presentation_file"] == "lecture_vi_present.mp4"
    assert snapshot["combined_file"] == "lecture_vi_combined.mp4"
    assert snapshot["settings"]["create_presentation"] is True


def test_build_snapshot_presentation_fields_default_to_none(tmp_path):
    job = _make_job()
    job.update("done", 100, "Hoan thanh!")

    snapshot = jobs_store.build_snapshot(job)
    assert snapshot["presentation_file"] is None
    assert snapshot["combined_file"] is None
    assert snapshot["settings"]["create_presentation"] is False
