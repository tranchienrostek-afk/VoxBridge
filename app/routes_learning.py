"""Learning quiz API for live-sync videos."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Optional

from fastapi import APIRouter, HTTPException, Request

from app import learning_quiz, learning_store, live_sync


router = APIRouter()


def _safe_float(val) -> float:
    try:
        return float(val) if val is not None else 0.0
    except (ValueError, TypeError):
        return 0.0


def _question_by_id(plan: dict[str, Any], question_id: str) -> dict[str, Any] | None:
    for question in plan.get("questions") or []:
        if str(question.get("id") or "") == question_id:
            return question
    return None


async def _load_or_create_plan(output_dir: str, sync_id: str) -> dict[str, Any]:
    plan = learning_store.load_quiz_plan(output_dir, sync_id)
    if plan:
        return plan

    manifest = live_sync.load_manifest(output_dir, sync_id)
    if not manifest:
        raise HTTPException(status_code=404, detail="Live sync manifest not found")

    # Check if quiz is enabled in manifest settings
    if not (manifest.get("settings") or {}).get("quiz_enabled", True):
        return {
            "quiz_version": 1,
            "sync_id": sync_id,
            "source_url": manifest.get("source_url") or manifest.get("normalized_lecture_url") or "",
            "duration_seconds": manifest.get("duration_seconds") or 0.0,
            "question_count": 0,
            "questions": [],
            "generated_by": "disabled",
        }

    plan = await learning_quiz.build_quiz_plan(sync_id, manifest)
    learning_store.save_quiz_plan(output_dir, plan)
    return plan


@router.get("/api/live-sync/{sync_id}/quiz-plan")
async def get_quiz_plan(sync_id: str):
    from app.main import OUTPUT_DIR

    return await _load_or_create_plan(OUTPUT_DIR, sync_id)


@router.post("/api/live-sync/{sync_id}/quiz/answer")
async def answer_quiz_question(sync_id: str, request: Request):
    from app.main import OUTPUT_DIR

    try:
        body = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid JSON")
    question_id = str(body.get("question_id") or "")
    if not question_id:
        raise HTTPException(status_code=400, detail="Missing question_id")
    learner_id = str(body.get("learner_id") or "anonymous")[:120]

    plan = await _load_or_create_plan(OUTPUT_DIR, sync_id)
    question = _question_by_id(plan, question_id)
    if not question:
        raise HTTPException(status_code=404, detail="Question not found")

    result = await learning_quiz.grade_answer(question, body.get("answer"))
    attempt = {
        "sync_id": sync_id,
        "learner_id": learner_id,
        "question_id": question_id,
        "answer": body.get("answer"),
        "video_time_seconds": body.get("video_time_seconds"),
        "answered_at": datetime.now().isoformat(),
        **result,
    }
    learning_store.append_attempt(OUTPUT_DIR, sync_id, attempt)
    return result


@router.post("/api/live-sync/{sync_id}/quiz/complete")
async def complete_quiz(sync_id: str, request: Request):
    from app.main import OUTPUT_DIR

    try:
        body = await request.json()
    except Exception:
        body = {}
    learner_id = str(body.get("learner_id") or "anonymous")[:120]
    plan = await _load_or_create_plan(OUTPUT_DIR, sync_id)
    attempts = learning_store.load_attempts(OUTPUT_DIR, sync_id)
    summary = learning_quiz.summarize_attempts(plan, attempts, learner_id)
    learning_store.save_score_summary(OUTPUT_DIR, summary)
    return summary


def resolve_sync_id(output_dir: str, target: str) -> str:
    # If target is already a valid sync_id with a manifest, return it
    if live_sync.load_manifest(output_dir, target):
        return target

    # Otherwise, try resolving it as a URL
    from app.live_sync import _candidate_sync_ids_from_index
    try:
        candidates = _candidate_sync_ids_from_index(output_dir, target)
        if candidates:
            for cid in candidates:
                if live_sync.load_manifest(output_dir, cid):
                    return cid
    except Exception:
        pass
    return target


@router.post("/api/live-sync/{sync_id}/quiz/import")
async def import_quiz_for_sync(sync_id: str, request: Request):
    from app.main import OUTPUT_DIR, jobs as active_jobs

    # 1. Check if sync_id is actually an active job ID (manual translation phase)
    active_job = active_jobs.get(sync_id)
    if active_job and active_job.segments_raw:
        try:
            body = await request.json()
        except Exception:
            raise HTTPException(status_code=400, detail="JSON không hợp lệ")

        body["sync_id"] = sync_id
        # Estimate duration from segments
        duration = float(active_job.segments_raw[-1].get("end") or 100.0)
        body["duration_seconds"] = duration

        ok, message, plan = learning_quiz.validate_imported_quiz_plan(body, active_job.segments_raw)
        if not ok or not plan:
            raise HTTPException(status_code=400, detail=f"Lỗi validate quiz plan: {message}")

        # Store temporarily in the job; it will be saved with the final sync_id once translation is submitted
        active_job.imported_quiz = plan
        return {"status": "success", "message": "Đã ghi nhận bộ câu hỏi (sẽ lưu chính thức sau khi hoàn thành dịch video)", "plan": plan}

    # 2. Standard flow: load manifest for resolved_sync_id
    resolved_sync_id = resolve_sync_id(OUTPUT_DIR, sync_id)

    try:
        body = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="JSON không hợp lệ")

    body["sync_id"] = resolved_sync_id

    manifest = live_sync.load_manifest(OUTPUT_DIR, resolved_sync_id)
    if not manifest or not manifest.get("segments"):
        raise HTTPException(
            status_code=400,
            detail="Không thể import bộ câu hỏi: Video này chưa được tải phụ đề hoặc chưa có manifest."
        )

    # Validate or override duration_seconds using the actual manifest duration
    manifest_duration = _safe_float(manifest.get("duration_seconds"))
    if manifest_duration > 0:
        body["duration_seconds"] = manifest_duration

    ok, message, plan = learning_quiz.validate_imported_quiz_plan(body, manifest.get("segments"))
    if not ok or not plan:
        raise HTTPException(status_code=400, detail=f"Lỗi validate quiz plan: {message}")

    learning_store.save_quiz_plan(OUTPUT_DIR, plan)
    return {"status": "success", "message": "Đã import bộ câu hỏi thành công", "plan": plan}


@router.post("/api/learning/quiz/import")
async def import_quiz_general(request: Request, video_url: Optional[str] = None):
    from app.main import OUTPUT_DIR

    try:
        body = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="JSON không hợp lệ")

    sync_id = body.get("sync_id")
    target_to_resolve = video_url or sync_id
    if target_to_resolve:
        resolved = resolve_sync_id(OUTPUT_DIR, target_to_resolve)
        if resolved:
            sync_id = resolved
            body["sync_id"] = sync_id

    if not sync_id:
        raise HTTPException(status_code=400, detail="JSON thiếu trường sync_id")

    manifest = live_sync.load_manifest(OUTPUT_DIR, sync_id)
    if not manifest or not manifest.get("segments"):
        raise HTTPException(
            status_code=400,
            detail="Không thể import bộ câu hỏi: Video này chưa được tải phụ đề hoặc chưa có manifest."
        )

    # Validate or override duration_seconds using the actual manifest duration
    manifest_duration = _safe_float(manifest.get("duration_seconds"))
    if manifest_duration > 0:
        body["duration_seconds"] = manifest_duration

    ok, message, plan = learning_quiz.validate_imported_quiz_plan(body, manifest.get("segments"))
    if not ok or not plan:
        raise HTTPException(status_code=400, detail=f"Lỗi validate quiz plan: {message}")

    learning_store.save_quiz_plan(OUTPUT_DIR, plan)
    return {"status": "success", "message": "Đã import bộ câu hỏi thành công", "plan": plan}


@router.get("/api/learning/scores")
async def list_learning_scores():
    from app.main import OUTPUT_DIR

    return {"scores": learning_store.list_score_summaries(OUTPUT_DIR)}

