"""Read-only delivery sidecar for the live-sync browser extension.

The main server shares its process with TTS synthesis; under real load the
GIL/CPU is saturated and the event loop stalls for seconds to a minute per
request (measured 12-64s on 2026-07-08) — so the extension's manifest polls
and audio downloads effectively never arrive while a job is running, which is
exactly when progressive delivery matters. This sidecar runs as a SEPARATE
PROCESS (spawned by app.main at startup) and serves only what the extension
needs to play: everything it returns comes straight from files the job
already persists under ``output/live_sync/`` — no job state, no TTS imports,
nothing that can be starved by synthesis.

Endpoints (mirroring the main server's paths so the extension can use either
base URL interchangeably):
  GET /healthz
  GET /api/live-sync/resolve?url=...
  GET /api/live-sync/{sync_id}/manifest
  GET /api/live-sync/{sync_id}/audio

``prioritize`` intentionally stays on the main server only — it needs the
in-memory TTS scheduler, and the extension already treats it as best-effort.

Run standalone (what app.main spawns):
  uvicorn app.delivery_sidecar:app --host 127.0.0.1 --port 8898
with OUTPUT_DIR in the environment (defaults to ./output).
"""
from __future__ import annotations

import os
from pathlib import Path

from fastapi import FastAPI, HTTPException, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse

from app import live_sync

OUTPUT_DIR = os.environ.get("OUTPUT_DIR", "output")

app = FastAPI(title="Live Sync Delivery Sidecar", version="1.0.0")

# Kept in lockstep with app.main's CORS config — the extension performs the
# same cross-origin fetches against this port.
_main_port = os.environ.get("LIVE_SYNC_MAIN_PORT", "8899")
# + dashboard của server chính (khác cổng = khác origin) để panel 📊 đọc /api/perf.
_cors_origins = [
    "http://127.0.0.1", "http://localhost",
    f"http://127.0.0.1:{_main_port}", f"http://localhost:{_main_port}",
]
_cors_origin_regex = (
    r"(chrome-extension://.*|https://.*\.udemy\.com|https://(.*\.)?youtube\.com"
    r"|https://(.*\.)?facebook\.com|https://(.*\.)?x\.com|https://(.*\.)?twitter\.com"
    r"|https://(.*\.)?instagram\.com|https://(.*\.)?linkedin\.com"
    r"|https://(.*\.)?coursera\.org|https://(.*\.)?deeplearning\.ai)"
)
if os.getenv("LIVE_SYNC_ANY_ORIGIN") == "1":
    _cors_origins = ["*"]
    _cors_origin_regex = None

app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=_cors_origin_regex,
    allow_origins=_cors_origins,
    allow_methods=["GET", "OPTIONS"],
    allow_headers=["*"],
)

_NO_CACHE_HEADERS = {
    "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
    "Pragma": "no-cache",
    "Expires": "0",
}


def _apply_no_cache(response: Response) -> None:
    for key, value in _NO_CACHE_HEADERS.items():
        response.headers[key] = value


@app.get("/healthz")
async def healthz() -> dict:
    return {"ok": True, "role": "live-sync-delivery-sidecar"}


@app.get("/api/perf/{job_id}")
async def job_perf(job_id: str) -> Response:
    """Snapshot số đo do server chính ghi mỗi 2s (app.perf_monitor) — phục vụ
    từ đây vì cổng chính trả lời trễ nhiều giây khi đang TTS."""
    from app.perf_monitor import perf_file_path

    path = perf_file_path(OUTPUT_DIR, job_id)
    if path is None or not os.path.isfile(path):
        raise HTTPException(status_code=404, detail="No perf snapshot")
    with open(path, encoding="utf-8") as fh:
        body = fh.read()
    response = Response(content=body, media_type="application/json")
    _apply_no_cache(response)
    return response


@app.get("/api/live-sync/resolve")
async def resolve_manifest(url: str, response: Response):
    if not url or not url.strip() or len(url) > 2000:
        raise HTTPException(status_code=400, detail="Invalid URL")

    # Cross-process is_active: the main process stamps streaming sync_ids
    # into active_streams.json while their TTS scheduler is registered.
    active_ids = live_sync.load_active_stream_ids(OUTPUT_DIR)
    manifest = live_sync.resolve_manifest_for_url(
        OUTPUT_DIR, url, is_active=lambda sid: sid in active_ids
    )
    if not manifest:
        raise HTTPException(status_code=404, detail="Chua co ban dich audio/sub cho video nay")

    _apply_no_cache(response)
    return live_sync.public_manifest_payload(manifest, str(manifest["sync_id"]))


@app.get("/api/live-sync/{sync_id}/manifest")
async def get_manifest(sync_id: str, response: Response):
    manifest = live_sync.load_manifest(OUTPUT_DIR, sync_id)
    if not manifest:
        raise HTTPException(status_code=404, detail="Live sync job not found")

    _apply_no_cache(response)
    return live_sync.public_manifest_payload(manifest, sync_id)


@app.get("/api/live-sync/{sync_id}/audio")
async def get_audio(sync_id: str):
    manifest = live_sync.load_manifest(OUTPUT_DIR, sync_id)
    if not manifest:
        raise HTTPException(status_code=404, detail="Live sync job not found")

    audio_path = Path(manifest["audio_path"]).resolve()
    output_root = Path(OUTPUT_DIR).resolve()
    try:
        audio_path.relative_to(output_root)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid live sync path")

    media_type = "audio/wav" if audio_path.suffix.lower() == ".wav" else "audio/mpeg"
    return FileResponse(
        str(audio_path),
        media_type=media_type,
        filename=audio_path.name,
        headers=dict(_NO_CACHE_HEADERS),
    )
