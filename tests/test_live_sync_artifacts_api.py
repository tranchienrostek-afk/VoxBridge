import json

from fastapi.testclient import TestClient

from app import live_sync, main


client = TestClient(main.app)


def _write_artifact(output_dir, sync_id, *, total, ready, with_audio=True, corrupt=False):
    art = live_sync.artifact_dir(output_dir, sync_id)
    art.mkdir(parents=True, exist_ok=True)
    if corrupt:
        # Ghi do dang y het luc mat dien: JSON bi cut giua chung.
        (art / "manifest.json").write_text('{"segments": [{"end":', encoding="utf-8")
        return
    manifest = {
        "sync_id": sync_id,
        "source_url": f"https://www.youtube.com/watch?v={sync_id}",
        "lecture_id": sync_id,
        "audio_filename": "audio_000001.mp3",
        "segments_total": total,
        "segments_ready": ready,
        "duration_seconds": 100.0,
        "created_at": "2026-08-19T10:00:00",
        "segments": [{"ready": i < ready} for i in range(total)],
    }
    (art / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    if with_audio:
        (art / "audio_000001.mp3").write_bytes(b"x" * 2048)


def test_lists_only_broken_artifacts_by_default(monkeypatch, tmp_path):
    out = str(tmp_path / "output")
    monkeypatch.setattr(main, "OUTPUT_DIR", out)
    _write_artifact(out, "yt_done_aaaaaaaaaaaaaaaa", total=10, ready=10)
    _write_artifact(out, "yt_zombie_bbbbbbbbbbbbbb", total=1977, ready=228)

    body = client.get("/api/live-sync/artifacts").json()
    ids = [a["sync_id"] for a in body["artifacts"]]

    assert "yt_zombie_bbbbbbbbbbbbbb" in ids
    assert "yt_done_aaaaaaaaaaaaaaaa" not in ids, "ban hoan chinh khong duoc lam nhieu danh sach"
    assert body["total_broken"] == 1
    zombie = body["artifacts"][0]
    assert zombie["percent"] == 12
    assert zombie["health"] == "incomplete"


def test_corrupt_manifest_is_listed_not_crashing(monkeypatch, tmp_path):
    # Manifest ghi do dang lam json.load nem loi; danh sach phai van tra 200
    # va bao cao no la 'corrupt' thay vi 500 keo sap ca trang.
    out = str(tmp_path / "output")
    monkeypatch.setattr(main, "OUTPUT_DIR", out)
    _write_artifact(out, "yt_corrupt_cccccccccccc", total=0, ready=0, corrupt=True)

    response = client.get("/api/live-sync/artifacts")
    assert response.status_code == 200
    assert response.json()["artifacts"][0]["health"] == "corrupt"


def test_complete_manifest_with_missing_audio_counts_as_broken(monkeypatch, tmp_path):
    # Du cue nhung mat file audio thi extension van khong phat duoc -> phai bi
    # coi la hong, khong phai 'xong'.
    out = str(tmp_path / "output")
    monkeypatch.setattr(main, "OUTPUT_DIR", out)
    _write_artifact(out, "yt_noaudio_dddddddddddd", total=5, ready=5, with_audio=False)

    body = client.get("/api/live-sync/artifacts").json()
    assert body["total_broken"] == 1
    assert body["artifacts"][0]["health"] == "incomplete"


def test_delete_removes_broken_artifact_and_prunes_index(monkeypatch, tmp_path):
    out = str(tmp_path / "output")
    monkeypatch.setattr(main, "OUTPUT_DIR", out)
    sync_id = "yt_zombie_eeeeeeeeeeeeee"
    _write_artifact(out, sync_id, total=100, ready=3)
    live_sync.save_index(out, {"url:https://x": sync_id, "url:https://keep": "other"})

    response = client.delete(f"/api/live-sync/artifacts/{sync_id}")
    assert response.status_code == 200
    assert not live_sync.artifact_dir(out, sync_id).exists()
    # Khoa tro toi artifact da xoa phai bien mat, neu khong resolve se tro vao
    # thu muc khong con ton tai.
    assert live_sync.load_index(out) == {"url:https://keep": "other"}


def test_delete_refuses_a_healthy_artifact(monkeypatch, tmp_path):
    out = str(tmp_path / "output")
    monkeypatch.setattr(main, "OUTPUT_DIR", out)
    _write_artifact(out, "yt_good_ffffffffffffff", total=8, ready=8)

    response = client.delete("/api/live-sync/artifacts/yt_good_ffffffffffffff")
    assert response.status_code == 400
    assert live_sync.artifact_dir(out, "yt_good_ffffffffffffff").exists()


def test_delete_unknown_artifact_404(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "OUTPUT_DIR", str(tmp_path / "output"))
    assert client.delete("/api/live-sync/artifacts/yt_nope_000000000000").status_code == 404


def test_resume_plan_recovers_settings_and_translations(monkeypatch, tmp_path):
    # TTS dung giua chung KHONG lam mat ban dich: manifest do dang van giu
    # translation cua moi cue. Bat nguoi dung dan lai toan bo la vo ly.
    # Cau hinh (giong/engine) khong nam trong manifest ma trong JOB SNAPSHOT.
    from app import jobs_store

    out = str(tmp_path / "output")
    monkeypatch.setattr(main, "OUTPUT_DIR", out)
    sync_id = "yt_partial_gggggggggggg"
    url = f"https://www.youtube.com/watch?v={sync_id}"

    art = live_sync.artifact_dir(out, sync_id)
    art.mkdir(parents=True, exist_ok=True)
    (art / "audio_000001.mp3").write_bytes(b"x" * 512)
    (art / "manifest.json").write_text(json.dumps({
        "sync_id": sync_id, "source_url": url, "audio_filename": "audio_000001.mp3",
        "segments_total": 4, "segments_ready": 1,
        # Moi cue deu co ban dich, du chi 1 cue kip TTS.
        "segments": [{"ready": i == 0, "translation": f"cau {i}"} for i in range(4)],
    }), encoding="utf-8")

    jobs_store.save_jobs_index(out, {"job1": {"source_url": url, "updated_at": "2026-08-19T10:00:00"}})
    (jobs_store.job_snapshot_path(out, "job1")).write_text(json.dumps({
        "id": "job1", "source_url": url,
        "settings": {"tts_engine": "vieneu", "voice": "Thái Sơn",
                     "content_mode": "coding", "output_mode": "live_sync",
                     "source": "youtube"},
    }), encoding="utf-8")

    plan = client.get(f"/api/live-sync/artifacts/{sync_id}/resume-plan").json()
    assert plan["settings_recovered"] is True
    assert plan["settings"]["voice"] == "Thái Sơn"
    # 'source' khong phai tham so cua POST /api/jobs -> khong duoc lot ra ngoai.
    assert "source" not in plan["settings"]
    assert plan["translated_cues"] == 4
    assert plan["total_cues"] == 4
    assert plan["can_reuse_translation"] is True


def test_resume_plan_reports_when_no_old_job_config_exists(monkeypatch, tmp_path):
    # Khong co job snapshot -> KHONG duoc doan bua cau hinh; UI dua nguoi dung
    # ve form de tu chon.
    out = str(tmp_path / "output")
    monkeypatch.setattr(main, "OUTPUT_DIR", out)
    _write_artifact(out, "yt_orphan_hhhhhhhhhhhh", total=3, ready=1)

    plan = client.get("/api/live-sync/artifacts/yt_orphan_hhhhhhhhhhhh/resume-plan").json()
    assert plan["settings_recovered"] is False
    assert plan["settings"] is None


def test_stored_translation_text_is_numbered_and_counts_all_cues(monkeypatch, tmp_path):
    from app.live_sync_resume import stored_translation_text

    out = str(tmp_path / "output")
    sync_id = "yt_txt_iiiiiiiiiiiiiiii"
    art = live_sync.artifact_dir(out, sync_id)
    art.mkdir(parents=True, exist_ok=True)
    (art / "manifest.json").write_text(json.dumps({
        "segments": [{"translation": "mot"}, {"translation": ""}, {"translation": "ba"}],
    }), encoding="utf-8")

    text, total = stored_translation_text(out, sync_id)
    # Dong rong PHAI duoc giu cho: apply_manual_translation bu dong thieu bang
    # Google Translate, nhung chi khi so thu tu con thang hang.
    assert text == "[1] mot\n[2] \n[3] ba"
    assert total == 3


def test_artifacts_are_sorted_newest_first(monkeypatch, tmp_path):
    # Danh sach phai xep theo lan sua GAN NHAT: ban vua hong xong la thu nguoi
    # dung dang tim. Truoc day mtime lay tu `live_sync._manifest_mtime`, ma ham
    # do doc khoa `manifest_path` chi `load_manifest` moi bom vao -> tra 0.0 cho
    # MOI ban va thu tu thanh ngau nhien theo iterdir.
    import os

    out = str(tmp_path / "output")
    monkeypatch.setattr(main, "OUTPUT_DIR", out)
    _write_artifact(out, "yt_older_jjjjjjjjjjjjjj", total=10, ready=1)
    _write_artifact(out, "yt_newer_kkkkkkkkkkkkkk", total=10, ready=2)

    old_path = live_sync.artifact_dir(out, "yt_older_jjjjjjjjjjjjjj") / "manifest.json"
    new_path = live_sync.artifact_dir(out, "yt_newer_kkkkkkkkkkkkkk") / "manifest.json"
    os.utime(old_path, (1_700_000_000, 1_700_000_000))
    os.utime(new_path, (1_800_000_000, 1_800_000_000))

    body = client.get("/api/live-sync/artifacts").json()
    assert [a["sync_id"] for a in body["artifacts"]] == [
        "yt_newer_kkkkkkkkkkkkkk",
        "yt_older_jjjjjjjjjjjjjj",
    ]
    assert body["artifacts"][0]["mtime"] == 1_800_000_000
