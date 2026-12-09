import asyncio
import os
import shutil
import wave
from array import array
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from app import main


def test_audiobook_routes_exist():
    paths = main.app.openapi()["paths"]
    assert "post" in paths["/api/audiobooks"]
    assert "get" in paths["/api/audiobooks/{job_id}"]


@pytest.fixture
def client(monkeypatch, tmp_path):
    from app.audiobook import AudiobookService
    from app import audiobook, routes_audiobook

    monkeypatch.setattr(audiobook, "list_preset_voices", lambda: [{"name": "Test"}])
    monkeypatch.setattr(audiobook, "load_builtin_preset_voice",
                        lambda _: (np.array([1], dtype=np.int64), None))
    monkeypatch.setattr(routes_audiobook, "service", AudiobookService(tmp_path))
    return TestClient(main.app)


def test_invalid_upload_and_artifact(client):
    assert client.post("/api/audiobooks", data={"preset": "Test"}).status_code == 422
    response = client.post("/api/audiobooks", data={"preset": "Test"},
                           files={"document": ("test.md", b"\xff")})
    assert response.status_code == 422
    assert client.get("/api/audiobooks/not-a-job/artifacts/audio").status_code == 404
    assert client.get("/api/audiobooks/" + "a" * 32).status_code == 404


def test_limits_and_single_source(client, monkeypatch):
    from app import routes_audiobook

    response = client.post("/api/audiobooks", data={"text": "Text", "preset": "Test"},
                           files={"document": ("test.md", b"Text")})
    assert response.status_code == 422
    monkeypatch.setattr(routes_audiobook, "MAX_REQUEST_BYTES", 50)
    response = client.post("/api/audiobooks", data={"preset": "Test"},
                           files={"document": ("test.md", b"Text")})
    assert response.status_code == 413


def test_audiobook_from_upload_to_artifacts(client, monkeypatch):
    from app import audiobook, routes_audiobook

    root = Path(__file__).resolve().parents[1]
    for binary in ("ffmpeg", "ffprobe"):
        if not shutil.which(binary) and not (os.name == "nt" and (root / f"{binary}.exe").is_file()):
            pytest.skip(f"{binary} is unavailable")

    async def run():
        async def synthesize(text, filename, **kwargs):
            assert kwargs["allow_edge_fallback"] is False
            with wave.open(str(filename), "wb") as audio:
                audio.setparams((1, 2, 48000, 0, "NONE", "not compressed"))
                audio.writeframes(array("h", [4000, -4000] * 4800).tobytes())
            return True

        # Use the ASGI app on the same loop as its background jobs.
        import httpx
        monkeypatch.setattr(audiobook, "synthesize_tts", synthesize)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=client.app),
                                     base_url="http://test") as api:
            response = await api.post("/api/audiobooks", data={"preset": "Test"},
                                      files={"document": ("test.md", b"## Book\n\nText.")})
            assert response.status_code == 202, response.text
            url = f"/api/audiobooks/{response.json()['id']}"
            assert (await api.get(url + "/artifacts/video")).status_code == 404
            assert (await api.get("/api/jobs/active")).json()["idle"] is False
            async with asyncio.timeout(60):
                while True:
                    state = (await api.get(url)).json()
                    if state["status"] in {"completed", "failed"}:
                        break
                    await asyncio.sleep(0.1)
            assert state["status"] == "completed", state
            assert (await api.get("/api/jobs/active")).json()["idle"] is True
            video = await api.get(url + "/artifacts/video", headers={"Range": "bytes=0-99"})
            assert video.status_code == 206
            assert video.headers["content-type"] == "video/mp4"
            audio = await api.get(url + "/artifacts/audio?download=1")
            assert audio.headers["content-disposition"].startswith("attachment")
            assert (await api.get(url + "/artifacts/captions")).text.startswith("WEBVTT")
            assert (await api.post(url + "/resume")).status_code == 409
            assert routes_audiobook.service.active() is False

    asyncio.run(run())
