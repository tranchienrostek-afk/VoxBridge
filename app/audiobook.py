"""Persist audiobook jobs and resume synthesis from verified cue files."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

from numpy import ndarray

from app.audiobook_media import MissingMediaToolError, normalize_cover, render_media, validate_audio
from app.dub_helpers import _vieneu_worker_count, list_preset_voices, load_builtin_preset_voice, synthesize_tts

_RUNNING_STATES = {"queued", "synthesizing", "rendering"}
_RETRYABLE_STATES = {"failed", "interrupted"}
_INTERRUPTED_MESSAGE = "Tác vụ bị gián đoạn. Có thể chạy tiếp từ các đoạn đã đọc."
_logger = logging.getLogger(__name__)


class InvalidPresetError(ValueError):
    """The saved or requested preset cannot be used for audiobook narration."""


def _resolve_preset(preset: str) -> tuple[ndarray, int | None]:
    voices = list_preset_voices()
    custom_names = {voice["name"] for voice in voices if voice.get("is_custom")}
    # Use the same built-in voice choices as the dashboard.
    if preset in custom_names or not any(voice["name"] == preset for voice in voices):
        raise InvalidPresetError("Giọng VieNeu dựng sẵn này không có trong danh sách hiện tại.")
    try:
        return load_builtin_preset_voice(preset)
    except (OSError, ImportError, ValueError, KeyError, TypeError, OverflowError):
        raise InvalidPresetError("Không thể đọc dữ liệu của giọng VieNeu đã chọn.") from None


def _preset_fingerprint(voice: tuple[ndarray, int | None]) -> str:
    codes, token = voice
    payload = json.dumps([codes.tolist(), token], separators=(",", ":")).encode("ascii")
    return sha256(payload).hexdigest()


def _write_json(path: Path, data: dict | list) -> None:
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    os.replace(temporary, path)


def _read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def _cue_path(job_dir: Path, index: int) -> Path:
    return job_dir / "cues" / f"{index:05d}.wav"


class AudiobookService:
    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self._tasks: dict[str, asyncio.Task] = {}
        self._tts_gate: asyncio.Semaphore | None = None

    async def create(self, title: str, cues: list[dict], preset: str, cover: bytes | None) -> dict:
        voice = _resolve_preset(preset)
        if not cues:
            raise ValueError("Không có nội dung để đọc.")
        job_id = uuid4().hex
        job_dir = self.root / job_id
        staging = self.root / f".{job_id}"
        (staging / "cues").mkdir(parents=True)
        state = {
            "id": job_id,
            "status": "queued",
            "title": title,
            "preset": preset,
            "preset_fingerprint": _preset_fingerprint(voice),
            "completed_cues": 0,
            "total_cues": len(cues),
            "error": None,
        }
        try:
            if cover is not None:
                await asyncio.to_thread(normalize_cover, cover, staging / "cover.png")
            _write_json(staging / "script.json", cues)
            _write_json(staging / "state.json", state)
            staging.rename(job_dir)
        finally:
            if staging.exists():
                shutil.rmtree(staging)
        self._launch(job_dir, voice)
        return state

    def _job_dir(self, job_id: str) -> Path:
        if not re.fullmatch(r"[0-9a-f]{32}", job_id):
            raise FileNotFoundError(job_id)
        job_dir = self.root / job_id
        if job_dir.resolve() != self.root.resolve() / job_id:
            raise FileNotFoundError(job_id)
        return job_dir

    def _running(self, job_id: str) -> bool:
        task = self._tasks.get(job_id)
        return task is not None and not task.done()

    def active(self) -> bool:
        return any(not task.done() for task in self._tasks.values())

    def get(self, job_id: str) -> dict:
        state = _read_json(self._job_dir(job_id) / "state.json")
        if state["status"] in _RUNNING_STATES and not self._running(job_id):
            state["error"] = {
                "stage": state["status"],
                "message": _INTERRUPTED_MESSAGE,
            }
            state["status"] = "interrupted"
        return state

    async def resume(self, job_id: str) -> dict:
        if self._running(job_id):
            raise ValueError("Tác vụ đang chạy.")
        state = self.get(job_id)
        if state["status"] not in _RETRYABLE_STATES:
            raise ValueError("Tác vụ này không thể chạy tiếp.")
        voice = _resolve_preset(state["preset"])
        if state.get("preset_fingerprint") != _preset_fingerprint(voice):
            raise InvalidPresetError("Dữ liệu giọng VieNeu đã thay đổi hoặc chưa được lưu cho tác vụ này.")
        job_dir = self._job_dir(job_id)
        state.update(status="queued", error=None)
        _write_json(job_dir / "state.json", state)
        self._launch(job_dir, voice)
        return state

    def _launch(self, job_dir: Path, voice: tuple[ndarray, int | None]) -> None:
        task = asyncio.create_task(self._run(job_dir, voice))
        self._tasks[job_dir.name] = task

        def forget(done: asyncio.Task) -> None:
            if self._tasks.get(job_dir.name) is done:
                self._tasks.pop(job_dir.name)

        task.add_done_callback(forget)

    async def _synthesize(
        self, text: str, path: Path, preset: str, voice: tuple[ndarray, int | None],
    ) -> bool:
        for _ in range(2):
            temporary = path.with_name(f".{path.stem}.{uuid4().hex}.wav")
            try:
                ok = await synthesize_tts(
                    text, str(temporary), engine="vieneu", voice_name=preset, allow_edge_fallback=False,
                    preset_voice_codes=voice,
                )
                if ok and await asyncio.to_thread(validate_audio, temporary):
                    temporary.replace(path)
                    return True
            except Exception:
                # The persisted error identifies the failed cue without leaking its text.
                pass
            finally:
                temporary.unlink(missing_ok=True)
        return False

    async def _run(self, job_dir: Path, voice: tuple[ndarray, int | None]) -> None:
        state_path = job_dir / "state.json"
        state = _read_json(state_path)

        def update(**changes) -> None:
            state.update(changes)
            _write_json(state_path, state)

        try:
            update(status="synthesizing")
            cues = _read_json(job_dir / "script.json")
            workers = max(1, _vieneu_worker_count())
            if self._tts_gate is None:
                self._tts_gate = asyncio.Semaphore(workers)
            gate = self._tts_gate

            def find_missing() -> list[int]:
                return [index for index in range(len(cues))
                        if not validate_audio(_cue_path(job_dir, index))]

            pending = await asyncio.to_thread(find_missing)
            complete = len(cues) - len(pending)
            update(completed_cues=complete)
            remaining = iter(pending)
            failed: list[int] = []

            async def synthesize_pending() -> None:
                nonlocal complete
                for index in remaining:
                    async with gate:
                        if failed:
                            return
                        ok = await self._synthesize(
                            cues[index]["text"], _cue_path(job_dir, index), state["preset"], voice,
                        )
                    if not ok:
                        failed.append(index)
                        return
                    complete += 1
                    update(completed_cues=complete)

            count = min(len(pending), workers)
            results = await asyncio.gather(*(synthesize_pending() for _ in range(count)), return_exceptions=True)
            for result in results:
                if isinstance(result, BaseException):
                    raise result
            if failed:
                cue = min(failed) + 1
                update(status="failed", error={
                    "stage": "synthesizing",
                    "cue": cue,
                    "message": f"Không thể tạo giọng đọc hợp lệ cho đoạn {cue}.",
                })
                return

            update(status="rendering")
            cover = job_dir / "cover.png"
            render = asyncio.create_task(asyncio.to_thread(
                render_media, job_dir, cues, state["title"], cover if cover.is_file() else None,
            ))
            try:
                await asyncio.shield(render)
            except asyncio.CancelledError:
                # The renderer runs in a thread and can still publish output after cancellation.
                await asyncio.gather(render, return_exceptions=True)
                raise
            update(status="completed")
        except asyncio.CancelledError:
            update(status="interrupted", error={
                "stage": state["status"],
                "message": _INTERRUPTED_MESSAGE,
            })
            raise
        except MissingMediaToolError as exc:
            update(status="failed", error={"stage": state["status"], "message": str(exc)})
        except Exception as exc:
            if state["status"] == "rendering":
                # Rendering diagnostics reference internal cue/artifact names and tool stderr.
                _logger.warning("Audiobook %s rendering failed: %s", job_dir.name, exc)
                message = "Không thể dựng video sách nói."
            else:
                _logger.warning("Audiobook %s preparation failed (%s)", job_dir.name, type(exc).__name__)
                message = "Không thể chuẩn bị các đoạn đọc."
            update(status="failed", error={"stage": state["status"], "message": message})
