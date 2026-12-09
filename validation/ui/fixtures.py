"""API fixtures for dashboard screenshots.

The dashboard renders from about ten GET endpoints. Recording them once and
replaying them keeps screenshots comparable between the old and the new UI and
keeps the capture run off the live server, which shares one process with TTS.

    python validation/ui/fixtures.py --out temp_runs/ui/fixtures

Recorded responses hold the owner's own job URLs and course names. They belong
under `temp_runs/` (gitignored), never in a committed folder.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import quote

LIVE_BASE = "http://127.0.0.1:8899"
TIMEOUT_SECONDS = 30
LIST_ENDPOINTS: tuple[str, ...] = (
    "/api/voices",
    "/api/tts-settings",
    "/api/acronym-glossary",
    "/api/courses",
    "/api/linkedin-learning/translate-batch",
    "/api/translate-batch",
    "/api/jobs/history",
    "/api/live-sync/artifacts",
    "/api/learning/scores",
)
_UNSAFE = re.compile(r"[^A-Za-z0-9._-]+")


def fixture_name(method: str, path_and_query: str) -> str:
    """File name for one request, e.g. GET /api/jobs/history -> GET__api_jobs_history.json."""
    return f"{method.upper()}_{_UNSAFE.sub('_', path_and_query)}.json"


def _get(path: str) -> bytes:
    with urllib.request.urlopen(LIVE_BASE + path, timeout=TIMEOUT_SECONDS) as response:
        return response.read()


def _save(out_dir: Path, path: str) -> object | None:
    try:
        body = _get(path)
    except (urllib.error.URLError, TimeoutError) as error:
        print(f"SKIP {path}: {error}")
        return None
    (out_dir / fixture_name("GET", path)).write_bytes(body)
    print(f"OK   {path} ({len(body)} bytes)")
    try:
        return json.loads(body)
    except json.JSONDecodeError:
        return None


def _first_id(payload: object, list_key: str, id_key: str) -> str | None:
    if not isinstance(payload, dict):
        return None
    items = payload.get(list_key) or []
    for item in items:
        if isinstance(item, dict) and item.get(id_key):
            return str(item[id_key])
    return None


def record(out_dir: Path) -> None:
    """Fetch every list endpoint once, plus one detail record per list that has one."""
    out_dir.mkdir(parents=True, exist_ok=True)
    payloads = {path: _save(out_dir, path) for path in LIST_ENDPOINTS}
    details = (
        ("/api/courses", "courses", "course_id", "/api/courses/{}"),
        ("/api/linkedin-learning/translate-batch", "courses", "course_id", "/api/linkedin-learning/translate-batch/{}"),
    )
    for list_path, list_key, id_key, template in details:
        record_id = _first_id(payloads.get(list_path), list_key, id_key)
        if record_id:
            _save(out_dir, template.format(quote(record_id, safe="")))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, default=Path("temp_runs/ui/fixtures"))
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    record(args.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
