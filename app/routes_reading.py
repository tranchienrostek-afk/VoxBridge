"""Bai DOC Coursera hoac trang web CHU -> mp3 giong Viet (khung "Bài đọc" duoi o URL).

Trang web chu = link khong thuoc nen tang video nao (app/web_article.py): khong
co video/phu de/mp3 thi chu cua bai duoc lay lam ban tieng Anh [n].

  POST /api/reading/export {url}              -> chu tieng Anh [n] + media nhung
  POST /api/reading/{id}/dub {translation, voice}  -> bat dau doc (nen)
  POST /api/reading/{id}/live {voice}        -> DOC NGAY: tu dich + doc dan (app/reading_live.py)
  POST /api/reading/{id}/seek {line}          -> doc ngay: uu tien dich/doc tu dong nay
  GET  /api/reading/{id}/cue/<lDDDD_PP.mp3>   -> mot cau da doc (trinh phat doc ngay)
  GET  /api/reading/{id}                      -> trang thai / tien do / file mp3

State luu o `OUTPUT_DIR/readings/<id>.json` de tai lai trang (hoac khoi dong
lai server) van thay ket qua; tac vu doc chi song trong tien trinh hien tai.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import shutil
import time
from typing import Optional

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse

from app import coursera_reading as cr
from app import coursera_widget as cw
from app import web_article as wa
from app.coursera import CourseraError, safe_filename_stem
from app.sources import parse_coursera_supplement, parse_coursera_ungraded_widget

router = APIRouter()

# Thieu qua ty le nay so dong [n] thi chan, bat sua truoc (giong lo dich).
MAX_MISSING_RATIO = 0.2

_tasks: dict[str, asyncio.Task] = {}
_live_runs: dict = {}  # reading_id -> reading_live.LiveReading (chi song trong tien trinh nay)
_states: dict[str, dict] = {}


def reading_id_for(course_slug: str, item_id: str) -> str:
    return "rd-" + hashlib.sha1(f"{course_slug}~{item_id}".encode("utf-8")).hexdigest()[:12]


def _state_path(output_dir: str, reading_id: str) -> str:
    return os.path.join(output_dir, "readings", f"{reading_id}.json")


def _save(output_dir: str, state: dict) -> None:
    path = _state_path(output_dir, state["reading_id"])
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(state, fh, ensure_ascii=False, indent=1)
    os.replace(tmp, path)
    _states[state["reading_id"]] = state


def _load(output_dir: str, reading_id: str) -> Optional[dict]:
    if reading_id in _states:
        return _states[reading_id]
    if not reading_id.startswith("rd-") or not reading_id[3:].isalnum():
        return None
    try:
        with open(_state_path(output_dir, reading_id), encoding="utf-8") as fh:
            state = json.load(fh)
    except (OSError, ValueError):
        return None
    _states[reading_id] = state
    return state


def _cue_dir(output_dir: str, reading_id: str) -> str:
    return os.path.join(output_dir, "readings", f"{reading_id}_live")


def _live_snapshot(state: dict) -> Optional[dict]:
    """Doc ngay: snapshot cua lan chay dang song, hoac ban luu luc xong (tai lai trang van nghe lai duoc)."""
    run = _live_runs.get(state["reading_id"])
    if run is not None:
        rid = state["reading_id"]
        return run.snapshot(lambda name: f"/api/reading/{rid}/cue/{name}")
    return state.get("live_snapshot")


def public_state(state: dict) -> dict:
    status = state.get("status")
    task = _tasks.get(state["reading_id"])
    if status in ("dubbing", "live") and (task is None or task.done()):
        status = "interrupted"  # server khoi dong lai giua chung
    return {
        "reading_id": state["reading_id"],
        "url": state.get("url"),
        "title": state.get("title"),
        "total_lines": len(state.get("lines") or []),
        "media": state.get("media") or [],
        "status": status,
        "progress": state.get("progress") or {"done": 0, "total": 0},
        "output_file": state.get("output_file"),
        "duration_s": state.get("duration_s"),
        "failed_cues": state.get("failed_cues") or [],
        "missing_lines": state.get("missing_lines") or [],
        "error": state.get("error"),
        "live": _live_snapshot(state),
        "translation_text": state.get("translation_text") if state.get("status") == "done" else None,
    }


@router.post("/api/reading/export")
async def export_reading(request: Request):
    from app.main import OUTPUT_DIR

    body = await request.json()
    url = str((body or {}).get("url") or "").strip()
    loop = asyncio.get_running_loop()
    widget = parse_coursera_ungraded_widget(url)
    if parse_coursera_supplement(url):
        try:
            reading = await loop.run_in_executor(None, lambda: cr.fetch_reading_sync(url))
        except CourseraError as exc:
            raise HTTPException(status_code=502, detail=f"Coursera từ chối: {exc}") from exc
        reading_id = reading_id_for(reading.course_slug, reading.item_id)
    elif widget:
        # Widget tương tác (Storyline): nội dung nằm sau iframe, chỉ mở được với
        # phiên đăng nhập Coursera -> tự chọn file cookies mới nhất có coursera.org.
        from app.main import COOKIES_DIR

        cookie_file = cw.coursera_cookie_file(COOKIES_DIR)
        try:
            reading = await loop.run_in_executor(
                None, lambda: cw.fetch_widget_article_sync(url, cookie_file)
            )
        except wa.WebArticleError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        reading_id = reading_id_for(*widget)
    elif wa.is_web_page_url(url):
        # Trang chu bat ky (khong video/phu de/mp3): chu cua bai chinh la "phu de".
        url = wa.normalize_url(url)
        try:
            reading = await loop.run_in_executor(None, lambda: wa.fetch_article_sync(url))
        except wa.WebArticleError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        reading_id = reading_id_for("web", url)
    else:
        raise HTTPException(
            status_code=400,
            detail=(
                "Cần link bài đọc Coursera (/learn/<khóa>/supplement/<id>/...), "
                "widget tương tác (/learn/<khóa>/ungradedWidget/<id>/...) "
                "hoặc link một trang web chữ."
            ),
        )

    task = _tasks.get(reading_id)
    previous = _load(OUTPUT_DIR, reading_id) or {}
    state = {
        **previous,
        "reading_id": reading_id,
        "url": url,
        "title": reading.title,
        "item_id": reading.item_id,
        "lines": [{"text": line.text, "kind": line.kind} for line in reading.lines],
        "media": [vars(m) for m in reading.media],
        "exported_at": time.time(),
    }
    if not (task and not task.done()):
        state.setdefault("status", "exported")
    _save(OUTPUT_DIR, state)
    return {
        **public_state(state),
        "export_text": cr.build_export_text(reading) if reading.lines else "",
        "export_filename": f"{safe_filename_stem(reading.title, 60)}_en.txt",
        # Storyline: them ban doc theo slide (.md), so [n] trung voi file .txt.
        "export_markdown": getattr(reading, "markdown", "") or "",
        "export_markdown_filename": f"{safe_filename_stem(reading.title, 60)}_en.md",
    }


@router.get("/api/reading/{reading_id}")
async def get_reading(reading_id: str):
    from app.main import OUTPUT_DIR

    state = _load(OUTPUT_DIR, reading_id)
    if state is None:
        raise HTTPException(status_code=404, detail="Không tìm thấy bài đọc này — bấm \"Lấy chữ\" lại.")
    return public_state(state)


@router.post("/api/reading/{reading_id}/dub")
async def dub_reading(reading_id: str, request: Request):
    from app.main import OUTPUT_DIR

    state = _load(OUTPUT_DIR, reading_id)
    if state is None:
        raise HTTPException(status_code=404, detail="Không tìm thấy bài đọc này — bấm \"Lấy chữ\" lại.")
    task = _tasks.get(reading_id)
    if task and not task.done():
        raise HTTPException(status_code=409, detail="Bài này đang được đọc, chờ xong đã.")

    body = await request.json()
    translation = str((body or {}).get("translation") or "")
    voice = str((body or {}).get("voice") or "").strip() or None
    lines_en = state.get("lines") or []
    lines_vi, missing = cr.parse_translation(translation, expected=len(lines_en))
    if not any(lines_vi):
        raise HTTPException(status_code=400, detail="Bản dịch trống.")
    if lines_en and len(missing) > len(lines_en) * MAX_MISSING_RATIO:
        preview = ", ".join(f"[{n}]" for n in missing[:15]) + (" …" if len(missing) > 15 else "")
        raise HTTPException(
            status_code=400,
            detail=f"Thiếu {len(missing)}/{len(lines_en)} dòng ({preview}). Kiểm tra lại số [n] rồi nhập lại.",
        )

    from app.reading_dub import plan_cues

    kinds = [line.get("kind", "para") for line in lines_en] if lines_en else []
    cues = plan_cues(lines_vi, kinds)
    out_name = f"{safe_filename_stem(state.get('title') or reading_id, 60)}_{state.get('item_id') or reading_id}_vi.mp3"
    state = {
        **state,
        "status": "dubbing",
        "voice": voice,
        "translation_text": translation,
        "missing_lines": missing,
        "progress": {"done": 0, "total": len(cues)},
        "output_file": None,
        "error": None,
        "failed_cues": [],
    }
    _save(OUTPUT_DIR, state)
    _tasks[reading_id] = asyncio.create_task(_run(OUTPUT_DIR, reading_id, cues, out_name, voice))
    return public_state(state)


async def _run(output_dir: str, reading_id: str, cues, out_name: str, voice: Optional[str]) -> None:
    from app.main import _prewarm_vieneu_engine
    from app.reading_dub import render_reading_mp3

    def progress(done: int, total: int) -> None:
        _states[reading_id] = {**_states[reading_id], "progress": {"done": done, "total": total}}

    try:
        await asyncio.get_running_loop().run_in_executor(None, _prewarm_vieneu_engine)
        result = await render_reading_mp3(
            cues,
            os.path.join(output_dir, out_name),
            os.path.join(output_dir, "readings", f"{reading_id}_work"),
            voice=voice,
            on_progress=progress,
        )
        state = {**_states[reading_id], "status": "done", "output_file": out_name,
                 "duration_s": result["duration_s"], "failed_cues": result["failed"]}
        print(f"[READING] {reading_id}: {len(cues)} cau -> {out_name} ({result['duration_s']}s)", flush=True)
    except Exception as exc:  # loi doc khong duoc lam chet server
        print(f"[READING] {reading_id}: loi {type(exc).__name__}: {exc}", flush=True)
        state = {**_states[reading_id], "status": "error", "error": str(exc)}
    _save(output_dir, state)


@router.post("/api/reading/{reading_id}/live")
async def live_reading(reading_id: str, request: Request):
    """Doc ngay: dich tu dong theo lo nho + doc tung cau, cau nao xong phat duoc ngay."""
    from app.main import OUTPUT_DIR
    from app.reading_live import LiveReading

    state = _load(OUTPUT_DIR, reading_id)
    if state is None:
        raise HTTPException(status_code=404, detail="Không tìm thấy bài đọc này — bấm \"Lấy chữ\" lại.")
    task = _tasks.get(reading_id)
    if task and not task.done():
        raise HTTPException(status_code=409, detail="Bài này đang được đọc, chờ xong đã.")
    lines_en = state.get("lines") or []
    if not lines_en:
        raise HTTPException(status_code=400, detail="Bài không có chữ để đọc.")

    body = await request.json()
    voice = str((body or {}).get("voice") or "").strip() or None
    cue_dir = _cue_dir(OUTPUT_DIR, reading_id)
    if not (body or {}).get("force") and _reusable_live(state, voice, cue_dir):
        return public_state(state)  # da doc xong cung giong: phat lai ngay, khong dich/doc lai
    shutil.rmtree(cue_dir, ignore_errors=True)  # lan chay moi, giong co the khac
    run = LiveReading(
        [line["text"] for line in lines_en],
        [line.get("kind", "para") for line in lines_en],
        state.get("title") or "",
        cue_dir,
        voice,
        warmup=_warmup,
    )
    state = {**state, "status": "live", "voice": voice, "output_file": None, "error": None,
             "failed_cues": [], "missing_lines": [], "live_snapshot": None,
             "progress": {"done": 0, "total": 0}}
    _save(OUTPUT_DIR, state)
    _live_runs[reading_id] = run
    _tasks[reading_id] = asyncio.create_task(_run_live(OUTPUT_DIR, reading_id, run))
    return public_state(state)


def _reusable_live(state: dict, voice: Optional[str], cue_dir: str) -> bool:
    snap = state.get("live_snapshot") or {}
    if state.get("status") != "done" or not snap.get("done") or state.get("voice") != voice:
        return False
    if snap.get("total_lines") != len(state.get("lines") or []):
        return False  # "Lay chu" lai ra so dong khac: ban cu khong con khop
    names = [cue["url"].rsplit("/", 1)[-1] for cue in snap.get("cues") or []]
    return bool(names) and all(os.path.isfile(os.path.join(cue_dir, n)) for n in names)


@router.post("/api/reading/{reading_id}/seek")
async def seek_reading(reading_id: str, request: Request):
    run = _live_runs.get(reading_id)
    body = await request.json()
    try:
        line = int((body or {}).get("line"))
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail="Cần số dòng.") from exc
    if run is not None:
        run.seek(line)
    return {"ok": True, "running": run is not None}


@router.get("/api/reading/{reading_id}/cue/{name}")
async def reading_cue(reading_id: str, name: str):
    from app.main import OUTPUT_DIR
    from app.reading_live import CUE_NAME_RE

    if not reading_id.startswith("rd-") or not reading_id[3:].isalnum() or not CUE_NAME_RE.match(name):
        raise HTTPException(status_code=404, detail="Không có câu này.")
    path = os.path.join(_cue_dir(OUTPUT_DIR, reading_id), name)
    if not os.path.isfile(path):
        raise HTTPException(status_code=404, detail="Câu này chưa đọc xong.")
    return FileResponse(path, media_type="audio/mpeg")


def _warmup() -> None:
    from app.main import _prewarm_vieneu_engine

    _prewarm_vieneu_engine()


async def _run_live(output_dir: str, reading_id: str, run) -> None:
    from app.reading_dub import assemble_track

    rid = reading_id
    try:
        await run.run()
        state = _states[rid]
        out_name = (f"{safe_filename_stem(state.get('title') or rid, 60)}_"
                    f"{state.get('item_id') or rid}_vi.mp3")
        duration_s = await asyncio.get_running_loop().run_in_executor(
            None, assemble_track, run.ordered_entries(), os.path.join(output_dir, out_name))
        snapshot = run.snapshot(lambda name: f"/api/reading/{rid}/cue/{name}")
        state = {**_states[rid], "status": "done", "output_file": out_name,
                 "duration_s": round(duration_s, 1), "failed_cues": snapshot["failed"],
                 "translation_text": run.translation_text(), "live_snapshot": snapshot}
        print(f"[READING] {rid}: doc ngay xong {len(snapshot['cues'])} cau, cau dau sau "
              f"{run.first_audio_s}s -> {out_name} ({state['duration_s']}s)", flush=True)
    except Exception as exc:  # loi doc khong duoc lam chet server
        print(f"[READING] {rid}: doc ngay loi {type(exc).__name__}: {exc}", flush=True)
        state = {**_states[rid], "status": "error", "error": str(exc),
                 "live_snapshot": run.snapshot(lambda name: f"/api/reading/{rid}/cue/{name}")}
    _save(output_dir, state)  # luu truoc khi bo run: GET luon thay snapshot
    _live_runs.pop(rid, None)
