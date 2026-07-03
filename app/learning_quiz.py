"""Quiz planning and grading for live-sync learning mode.

The happy path is AI-generated, but every entry point has a deterministic
fallback so the extension can ask questions even when credentials are missing.
"""
from __future__ import annotations

import asyncio
import math
import re
from datetime import datetime
from typing import Any, Optional

from app import ai_client


BLOOM_LEVELS = ("remember", "understand", "apply", "analyze", "evaluate", "create")
QUESTION_TYPES = ("single_choice", "multiple_choice", "free_text")
AI_PLAN_TIMEOUT_SECONDS = 15.0


def question_count_for_duration(duration_seconds: float | int) -> int:
    minutes = max(0.0, float(duration_seconds or 0)) / 60.0
    if minutes < 3:
        return 5 if minutes < 2.5 else 6
    if minutes < 10:
        return max(6, min(10, round(6 + ((minutes - 3) / 7) * 4)))
    return max(11, min(24, math.ceil(minutes * 1.1)))


def _duration_seconds(manifest: dict[str, Any]) -> float:
    try:
        duration = float(manifest.get("duration_seconds") or 0)
    except (TypeError, ValueError):
        duration = 0.0
    if duration > 0:
        return duration

    end = 0.0
    for segment in manifest.get("segments") or []:
        try:
            end = max(end, float(segment.get("end") or 0))
        except (AttributeError, TypeError, ValueError):
            continue
    return max(1.0, end)


def _segment_text(segment: dict[str, Any]) -> str:
    return str(
        segment.get("translation")
        or segment.get("translated_text")
        or segment.get("vi")
        or segment.get("text")
        or "",
    ).strip()


def _brief(text: str, limit: int = 120) -> str:
    text = " ".join((text or "").split())
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "..."


def _keywords(text: str, limit: int = 6) -> list[str]:
    tokens = re.findall(r"[\wÀ-ỹ]+", (text or "").lower(), flags=re.UNICODE)
    skip = {
        "the", "and", "that", "this", "with", "from", "your", "you",
        "mot", "nhung", "trong", "cach", "khai", "niem", "giai", "thich",
    }
    out: list[str] = []
    for token in tokens:
        if len(token) < 4 or token in skip or token in out:
            continue
        out.append(token)
        if len(out) >= limit:
            break
    return out


def _segment_for_time(segments: list[dict[str, Any]], target: float) -> dict[str, Any]:
    if not segments:
        return {"start": max(0.0, target - 8), "end": target, "text": ""}
    best = segments[0]
    best_distance = float("inf")
    for segment in segments:
        try:
            start = float(segment.get("start") or 0)
            end = float(segment.get("end") or start)
        except (TypeError, ValueError):
            continue
        midpoint = (start + end) / 2
        distance = abs(midpoint - target)
        if distance < best_distance:
            best = segment
            best_distance = distance
    return best


def _make_question(
    index: int,
    question_type: str,
    bloom: str,
    segment: dict[str, Any],
    show_at_seconds: float,
    *,
    final_prompt: bool = False,
) -> dict[str, Any]:
    start = max(0.0, float(segment.get("start") or 0))
    end = max(start + 1.0, float(segment.get("end") or (start + 8)))
    text = _segment_text(segment) or "noi dung vua hoc"
    short = _brief(text, 120)
    rewind_to = max(0.0, start - 3.0)
    qid = f"q_{index + 1:03d}"

    base = {
        "id": qid,
        "type": question_type,
        "bloom": bloom,
        "show_at_seconds": round(float(show_at_seconds), 2),
        "anchor_start_seconds": round(start, 2),
        "anchor_end_seconds": round(end, 2),
        "rewind_to_seconds": round(rewind_to, 2),
        "expected_keywords": _keywords(text),
        "max_score": 3 if question_type == "free_text" else (2 if question_type == "multiple_choice" else 1),
    }

    if final_prompt:
        base.update({
            "prompt": (
                "Tom tat video nay bang loi cua ban, neu 1 insight quan trong "
                "va mot cach ban se ap dung no vao cong viec/hoc tap."
            ),
            "explanation": "Cau tra loi tot phai co tom tat, insight va cach ap dung cu the.",
        })
        return base

    if question_type == "single_choice":
        base.update({
            "prompt": f"Theo doan vua xem, y chinh gan nhat voi noi dung nao?",
            "choices": [
                {"id": "a", "text": f"Y chinh: {short}"},
                {"id": "b", "text": "Mot chi tiet khong lien quan den noi dung vua xem."},
                {"id": "c", "text": "Nguoi hoc nen bo qua phan nay vi khong co kien thuc moi."},
                {"id": "d", "text": "Doan nay chi noi ve giao dien, khong noi ve khai niem."},
            ],
            "correct_choice_ids": ["a"],
            "explanation": f"Dap an dung bam vao subtitle: {short}",
        })
        return base

    if question_type == "multiple_choice":
        base.update({
            "prompt": "Chon cac nhan dinh dung ve kien thuc vua duoc trinh bay.",
            "choices": [
                {"id": "a", "text": f"Noi dung co lien quan truc tiep den: {short}"},
                {"id": "b", "text": "Co the ket luan nguoc lai ma khong can bang chung."},
                {"id": "c", "text": "Nguoi hoc nen noi lai duoc y chinh va cach dung cua no."},
                {"id": "d", "text": "Tat ca cac lua chon deu sai."},
            ],
            "correct_choice_ids": ["a", "c"],
            "explanation": "Cau dung phai vua bam noi dung, vua yeu cau hieu/cach dung.",
        })
        return base

    base.update({
        "prompt": f"Giai thich bang loi cua ban: vi sao y nay quan trong? ({short})",
        "explanation": "Cau tra loi tot can nhac lai y chinh va noi duoc y nghia/cach ap dung.",
    })
    return base


def group_quiz_questions(questions: list[dict[str, Any]], duration_seconds: float) -> list[dict[str, Any]]:
    if not questions:
        return questions

    # Determine grouping interval W based on video duration
    if duration_seconds < 180:
        W = 60.0
    elif duration_seconds < 600:
        W = 120.0
    else:
        W = 180.0

    final_cutoff = duration_seconds * 0.85

    for q in questions:
        show_at = float(q.get("show_at_seconds") or 0.0)
        anchor_end = float(q.get("anchor_end_seconds") or q.get("anchor_start_seconds") or 0.0)

        if show_at < final_cutoff:
            # Round up to next multiple of W
            grouped_show_at = math.ceil(show_at / W) * W
            grouped_show_at = min(grouped_show_at, final_cutoff)
        else:
            # Group final questions at the very end
            grouped_show_at = duration_seconds - 1.0

        # Always guarantee that show_at is at least anchor_end to prevent validation issues
        q["show_at_seconds"] = round(max(grouped_show_at, anchor_end), 2)

    # Sort questions by show_at_seconds to keep them ordered
    questions.sort(key=lambda x: float(x.get("show_at_seconds") or 0.0))
    return questions


def build_fallback_quiz_plan(sync_id: str, manifest: dict[str, Any]) -> dict[str, Any]:
    duration = _duration_seconds(manifest)
    segments = [
        segment for segment in (manifest.get("segments") or [])
        if isinstance(segment, dict) and _segment_text(segment)
    ]
    count = question_count_for_duration(duration)
    final_count = min(4 if duration >= 600 else 3, max(1, count - 2))
    inline_count = count - final_count
    questions: list[dict[str, Any]] = []

    inline_types = ("single_choice", "multiple_choice", "free_text")
    inline_blooms = ("remember", "understand", "apply", "analyze", "evaluate")
    for i in range(inline_count):
        ratio = (i + 1) / (inline_count + 1)
        target = max(12.0, min(duration * 0.82, duration * ratio * 0.82))
        segment = _segment_for_time(segments, target)
        try:
            show_at = min(duration - 8, max(float(segment.get("end") or target) + 2, target))
        except (TypeError, ValueError):
            show_at = target
        questions.append(_make_question(
            len(questions),
            inline_types[i % len(inline_types)],
            inline_blooms[i % len(inline_blooms)],
            segment,
            max(5.0, show_at),
        ))

    final_blooms = (["apply", "evaluate", "create"] if final_count == 3 else ["analyze", "apply", "evaluate", "create"])
    final_types = (["single_choice", "multiple_choice", "free_text"] if final_count == 3 else ["single_choice", "multiple_choice", "free_text", "free_text"])
    final_start = duration * 0.88
    for i in range(final_count):
        show_at = final_start + ((duration - final_start - 4) * (i / max(1, final_count - 1)))
        segment = _segment_for_time(segments, show_at)
        is_last = i == final_count - 1
        questions.append(_make_question(
            len(questions),
            final_types[i],
            final_blooms[i],
            segment,
            max(5.0, show_at),
            final_prompt=is_last,
        ))

    questions = group_quiz_questions(questions, duration)

    return {
        "quiz_version": 1,
        "sync_id": sync_id,
        "source_url": manifest.get("source_url") or manifest.get("normalized_lecture_url") or "",
        "duration_seconds": round(duration, 2),
        "created_at": datetime.now().isoformat(),
        "question_count": len(questions),
        "questions": questions,
        "generated_by": "fallback",
    }


def _transcript_excerpt(manifest: dict[str, Any], limit: int = 7000) -> str:
    lines = []
    for i, segment in enumerate(manifest.get("segments") or []):
        if not isinstance(segment, dict):
            continue
        text = _segment_text(segment)
        if not text:
            continue
        lines.append(f"[{i}] {segment.get('start', 0)}-{segment.get('end', 0)}: {text}")
        if len("\n".join(lines)) >= limit:
            break
    return "\n".join(lines)


def _validate_ai_plan(raw: Any, fallback: dict[str, Any]) -> Optional[dict[str, Any]]:
    if not isinstance(raw, dict) or not isinstance(raw.get("questions"), list):
        return None
    questions = []
    fallback_questions = fallback["questions"]
    for i, raw_question in enumerate(raw["questions"][: fallback["question_count"]]):
        if not isinstance(raw_question, dict):
            continue
        safe = dict(fallback_questions[min(i, len(fallback_questions) - 1)])
        qtype = raw_question.get("type")
        bloom = raw_question.get("bloom")
        if qtype in QUESTION_TYPES:
            safe["type"] = qtype
        if bloom in BLOOM_LEVELS:
            safe["bloom"] = bloom
        for key in ("prompt", "explanation"):
            if isinstance(raw_question.get(key), str) and raw_question[key].strip():
                safe[key] = raw_question[key].strip()[:1000]
        if isinstance(raw_question.get("choices"), list) and raw_question["choices"]:
            choices = []
            for choice in raw_question["choices"][:6]:
                if isinstance(choice, dict) and choice.get("id") and choice.get("text"):
                    choices.append({"id": str(choice["id"])[:8], "text": str(choice["text"])[:300]})
            if choices:
                safe["choices"] = choices
        if isinstance(raw_question.get("correct_choice_ids"), list):
            safe["correct_choice_ids"] = [str(item)[:8] for item in raw_question["correct_choice_ids"][:6]]
        if isinstance(raw_question.get("expected_keywords"), list):
            safe["expected_keywords"] = [str(item)[:40] for item in raw_question["expected_keywords"][:8]]
        questions.append(safe)

    if len(questions) < max(3, fallback["question_count"] // 2):
        return None
    if questions[-1].get("bloom") != "create":
        questions[-1]["bloom"] = "create"
        questions[-1]["type"] = "free_text"
    plan = dict(fallback)
    plan["questions"] = questions
    plan["question_count"] = len(questions)
    plan["generated_by"] = "ai"
    plan["created_at"] = datetime.now().isoformat()
    return plan


async def build_quiz_plan(sync_id: str, manifest: dict[str, Any]) -> dict[str, Any]:
    fallback = build_fallback_quiz_plan(sync_id, manifest)
    if not ai_client.is_available():
        return fallback

    system = (
        "Ban la AI learning designer. Tao quiz tieng Viet theo Bloom taxonomy "
        "tu transcript video. Chi tra JSON hop le, khong them van ban ngoai JSON."
    )
    user = (
        f"Sync ID: {sync_id}\n"
        f"Thoi luong: {fallback['duration_seconds']} giay\n"
        f"So cau can tao: {fallback['question_count']}\n"
        "Yeu cau schema: {\"questions\":[{\"type\":\"single_choice|multiple_choice|free_text\","
        "\"bloom\":\"remember|understand|apply|analyze|evaluate|create\","
        "\"prompt\":\"...\",\"choices\":[{\"id\":\"a\",\"text\":\"...\"}],"
        "\"correct_choice_ids\":[\"a\"],\"explanation\":\"...\","
        "\"expected_keywords\":[\"...\"]}]}\n"
        "Phai co 3-4 cau cuoi video, cau cuoi la free_text/create bat hoc vien tom tat insight va cach ap dung.\n\n"
        f"TRANSCRIPT:\n{_transcript_excerpt(manifest)}"
    )
    try:
        raw = await asyncio.wait_for(
            ai_client.chat_json(system, user),
            timeout=AI_PLAN_TIMEOUT_SECONDS,
        )
    except (asyncio.TimeoutError, Exception):
        return fallback
    return _validate_ai_plan(raw, fallback) or fallback


def _answer_set(answer: Any) -> set[str]:
    if isinstance(answer, list):
        return {str(item) for item in answer}
    if answer is None:
        return set()
    return {str(answer)}


def grade_answer_local(question: dict[str, Any], answer: Any) -> dict[str, Any]:
    qtype = question.get("type")
    max_score = float(question.get("max_score") or 1)
    correct_ids = {str(item) for item in question.get("correct_choice_ids") or []}
    selected = _answer_set(answer)

    if qtype == "single_choice":
        correct = selected == correct_ids
        score = max_score if correct else 0.0
    elif qtype == "multiple_choice":
        if not correct_ids:
            correct = False
            score = 0.0
        else:
            hits = len(selected & correct_ids)
            extras = len(selected - correct_ids)
            score = max(0.0, (hits / len(correct_ids)) * max_score - extras * 0.5)
            correct = selected == correct_ids
    else:
        text = " ".join(str(item) for item in answer) if isinstance(answer, list) else str(answer or "")
        words = re.findall(r"[\wÀ-ỹ]+", text.lower(), flags=re.UNICODE)
        keywords = [str(item).lower() for item in question.get("expected_keywords") or []]
        if keywords:
            hits = sum(1 for keyword in keywords if keyword in text.lower())
            score = (hits / len(keywords)) * max_score
        else:
            score = max_score if len(words) >= 10 else max_score * (len(words) / 10)
        correct = score >= max_score * 0.6

    score = round(score, 2)
    return {
        "question_id": question.get("id"),
        "correct": bool(correct),
        "score": score,
        "max_score": max_score,
        "feedback": (
            question.get("explanation")
            if correct
            else f"Chua dung. Hay xem lai doan bat dau tu {question.get('rewind_to_seconds', 0)}s."
        ),
        "rewind_to_seconds": None if correct else question.get("rewind_to_seconds", 0),
    }


async def grade_answer(question: dict[str, Any], answer: Any) -> dict[str, Any]:
    if question.get("type") != "free_text" or not ai_client.is_available():
        return grade_answer_local(question, answer)

    max_score = float(question.get("max_score") or 3)
    system = (
        "Ban la giam khao hoc tap. Cham cau tra loi free-text bang tieng Viet. "
        "Chi tra JSON: {\"score\": number, \"correct\": boolean, \"feedback\": \"...\"}."
    )
    user = (
        f"Cau hoi: {question.get('prompt')}\n"
        f"Rubric/explanation: {question.get('explanation')}\n"
        f"Tu khoa mong doi: {question.get('expected_keywords')}\n"
        f"Diem toi da: {max_score}\n"
        f"Cau tra loi hoc vien: {answer}"
    )
    raw = await ai_client.chat_json(system, user)
    if not isinstance(raw, dict):
        return grade_answer_local(question, answer)
    try:
        score = max(0.0, min(max_score, float(raw.get("score"))))
    except (TypeError, ValueError):
        return grade_answer_local(question, answer)
    correct = bool(raw.get("correct", score >= max_score * 0.6))
    feedback = str(raw.get("feedback") or question.get("explanation") or "").strip()[:1000]
    return {
        "question_id": question.get("id"),
        "correct": correct,
        "score": round(score, 2),
        "max_score": max_score,
        "feedback": feedback or ("Dung." if correct else "Chua dung, hay xem lai doan lien quan."),
        "rewind_to_seconds": None if correct else question.get("rewind_to_seconds", 0),
    }


def summarize_attempts(plan: dict[str, Any], attempts: list[dict[str, Any]], learner_id: str) -> dict[str, Any]:
    latest: dict[str, dict[str, Any]] = {}
    for attempt in attempts:
        if str(attempt.get("learner_id") or "") != learner_id:
            continue
        qid = str(attempt.get("question_id") or "")
        if qid:
            latest[qid] = attempt

    total_score = 0.0
    max_score = 0.0
    bloom: dict[str, dict[str, float]] = {}
    final_reflection = ""
    for question in plan.get("questions") or []:
        qid = str(question.get("id") or "")
        qmax = float(question.get("max_score") or 1)
        max_score += qmax
        level = str(question.get("bloom") or "unknown")
        bucket = bloom.setdefault(level, {"score": 0.0, "max_score": 0.0, "percent": 0.0})
        bucket["max_score"] += qmax
        attempt = latest.get(qid)
        if attempt:
            score = float(attempt.get("score") or 0)
            total_score += score
            bucket["score"] += score
            if question.get("bloom") == "create" and question.get("type") == "free_text":
                final_reflection = str(attempt.get("answer") or "")[:2000]

    for bucket in bloom.values():
        bucket["score"] = round(bucket["score"], 2)
        bucket["max_score"] = round(bucket["max_score"], 2)
        bucket["percent"] = round((bucket["score"] / bucket["max_score"]) * 100, 1) if bucket["max_score"] else 0.0

    return {
        "sync_id": plan.get("sync_id"),
        "source_url": plan.get("source_url") or "",
        "learner_id": learner_id,
        "answered_questions": len(latest),
        "total_questions": int(plan.get("question_count") or len(plan.get("questions") or [])),
        "score": round(total_score, 2),
        "max_score": round(max_score, 2),
        "percent": round((total_score / max_score) * 100, 1) if max_score else 0.0,
        "bloom": bloom,
        "final_reflection": final_reflection,
        "completed_at": datetime.now().isoformat(),
    }


def validate_imported_quiz_plan(data: Any, manifest_segments: Optional[list[dict]] = None) -> tuple[bool, str, Optional[dict[str, Any]]]:
    if not isinstance(data, dict):
        return False, "Dữ liệu phải là JSON Object", None

    sync_id = data.get("sync_id")
    if not sync_id or not isinstance(sync_id, str):
        return False, "Thiếu hoặc sai kiểu dữ liệu sync_id (bắt buộc là chuỗi)", None

    try:
        duration_seconds = float(data.get("duration_seconds") or 0.0)
    except (TypeError, ValueError):
        return False, "duration_seconds phải là số", None

    if duration_seconds <= 0:
        return False, "duration_seconds phải lớn hơn 0", None

    raw_questions = data.get("questions")
    if not isinstance(raw_questions, list):
        return False, "questions phải là danh sách (Array)", None

    if not raw_questions:
        return False, "questions không được để trống", None

    try:
        question_count = int(data.get("question_count") or 0)
    except (TypeError, ValueError):
        return False, "question_count phải là số nguyên", None

    if question_count != len(raw_questions):
        return False, f"question_count ({question_count}) không khớp với số lượng câu hỏi thực tế ({len(raw_questions)})", None

    sanitized_questions = []
    for idx, q in enumerate(raw_questions):
        if not isinstance(q, dict):
            return False, f"Câu hỏi vị trí {idx + 1} phải là JSON Object", None

        qid = q.get("id")
        if not qid or not isinstance(qid, str):
            return False, f"Câu hỏi vị trí {idx + 1}: Thiếu hoặc sai kiểu dữ liệu id (bắt buộc là chuỗi)", None

        qtype = q.get("type")
        if qtype not in QUESTION_TYPES:
            return False, f"Câu hỏi '{qid}': type phải là một trong {QUESTION_TYPES}", None

        bloom = q.get("bloom")
        if bloom not in BLOOM_LEVELS:
            return False, f"Câu hỏi '{qid}': bloom phải là một trong {BLOOM_LEVELS}", None

        # Resolve timestamps from segment indices if manifest_segments is provided
        if manifest_segments and "show_after_segment_index" in q:
            try:
                seg_start_idx = int(q.get("segment_start_index") or 1)
                seg_end_idx = int(q.get("segment_end_index") or 1)
                show_after_idx = int(q.get("show_after_segment_index") or 1)

                def get_seg_time(idx: int, field: str) -> float:
                    bound_idx = max(1, min(len(manifest_segments), idx))
                    return float(manifest_segments[bound_idx - 1].get(field) or 0.0)

                q["anchor_start_seconds"] = get_seg_time(seg_start_idx, "start")
                q["anchor_end_seconds"] = get_seg_time(seg_end_idx, "end")
                q["show_at_seconds"] = get_seg_time(show_after_idx, "end")
                q["rewind_to_seconds"] = q["anchor_start_seconds"]
                if "max_score" not in q:
                    q["max_score"] = 3.0 if qtype == "free_text" else 1.0
            except Exception as e:
                return False, f"Câu hỏi '{qid}': Lỗi khi chuyển đổi chỉ số segment sang thời gian: {e}", None

        try:
            show_at = float(q["show_at_seconds"])
            anchor_start = float(q["anchor_start_seconds"])
            anchor_end = float(q["anchor_end_seconds"])
            rewind_to = float(q["rewind_to_seconds"])
            max_score = float(q["max_score"])
        except KeyError as e:
            return False, f"Câu hỏi '{qid}': Thiếu trường bắt buộc {e}", None
        except (TypeError, ValueError):
            return False, f"Câu hỏi '{qid}': Các trường thời gian/điểm số phải là số", None

        # Auto-clamp values to duration_seconds to prevent validation errors on slightly shorter videos
        if anchor_start > duration_seconds:
            anchor_start = duration_seconds
        if anchor_end > duration_seconds:
            anchor_end = duration_seconds
        if show_at > duration_seconds:
            show_at = duration_seconds
        if rewind_to > duration_seconds:
            rewind_to = duration_seconds



        if not (0 <= anchor_start <= show_at <= duration_seconds):
            return False, f"Câu hỏi '{qid}': Vi phạm logic thời gian (yêu cầu: 0 <= anchor_start_seconds <= show_at_seconds <= duration_seconds)", None

        if anchor_start > anchor_end:
            return False, f"Câu hỏi '{qid}': anchor_start_seconds ({anchor_start}) không được lớn hơn anchor_end_seconds ({anchor_end})", None

        if not (0 <= rewind_to <= duration_seconds):
            return False, f"Câu hỏi '{qid}': rewind_to_seconds phải nằm trong khoảng từ 0 đến {duration_seconds}", None

        sanitized_q = {
            "id": qid,
            "type": qtype,
            "bloom": bloom,
            "show_at_seconds": round(show_at, 2),
            "anchor_start_seconds": round(anchor_start, 2),
            "anchor_end_seconds": round(anchor_end, 2),
            "rewind_to_seconds": round(rewind_to, 2),
            "max_score": round(max_score, 2),
            "prompt": str(q.get("prompt") or "").strip(),
            "explanation": str(q.get("explanation") or "").strip(),
        }

        if not sanitized_q["prompt"]:
            return False, f"Câu hỏi '{qid}': Thiếu nội dung prompt", None

        if qtype in ("single_choice", "multiple_choice"):
            choices = q.get("choices")
            if not isinstance(choices, list) or not choices:
                return False, f"Câu hỏi '{qid}': Thiếu hoặc sai định dạng choices (Array các lựa chọn)", None

            sanitized_choices = []
            choice_ids = set()
            for c_idx, choice in enumerate(choices):
                if not isinstance(choice, dict):
                    return False, f"Câu hỏi '{qid}', choice {c_idx + 1} phải là Object", None
                cid = choice.get("id")
                ctext = choice.get("text")
                if not cid or not isinstance(cid, (str, int)):
                    return False, f"Câu hỏi '{qid}', choice {c_idx + 1}: Thiếu hoặc sai kiểu id", None
                if not ctext or not isinstance(ctext, str):
                    return False, f"Câu hỏi '{qid}', choice {c_idx + 1}: Thiếu hoặc sai kiểu text", None

                cid_str = str(cid).strip()
                choice_ids.add(cid_str)
                sanitized_choices.append({"id": cid_str, "text": ctext.strip()})

            sanitized_q["choices"] = sanitized_choices

            correct_ids = q.get("correct_choice_ids")
            if not isinstance(correct_ids, list) or not correct_ids:
                return False, f"Câu hỏi '{qid}': Thiếu hoặc sai định dạng correct_choice_ids (danh sách ID đúng)", None

            sanitized_correct_ids = []
            for cid in correct_ids:
                cid_str = str(cid).strip()
                if cid_str not in choice_ids:
                    return False, f"Câu hỏi '{qid}': correct_choice_id '{cid_str}' không tồn tại trong danh sách choices", None
                sanitized_correct_ids.append(cid_str)

            sanitized_q["correct_choice_ids"] = sanitized_correct_ids

            if qtype == "single_choice" and len(sanitized_correct_ids) != 1:
                return False, f"Câu hỏi '{qid}': single_choice phải có duy nhất 1 đáp án đúng (hiện tại có {len(sanitized_correct_ids)})", None
            if qtype == "multiple_choice" and len(sanitized_correct_ids) < 1:
                return False, f"Câu hỏi '{qid}': multiple_choice phải có ít nhất 1 đáp án đúng", None
        else:  # free_text
            rubric = q.get("rubric")
            if rubric is not None:
                if not isinstance(rubric, dict):
                    return False, f"Câu hỏi tự luận '{qid}': rubric phải là JSON Object", None
                try:
                    r_max = float(rubric.get("max_score") or 0)
                except (TypeError, ValueError):
                    return False, f"Câu hỏi '{qid}': max_score trong rubric phải là số", None

                criteria = rubric.get("criteria")
                if not isinstance(criteria, list) or not criteria:
                    return False, f"Câu hỏi '{qid}': rubric.criteria phải là danh sách tiêu chí chấm điểm", None

                sanitized_criteria = []
                for c_idx, crit in enumerate(criteria):
                    if not isinstance(crit, dict):
                        return False, f"Câu hỏi '{qid}', criteria {c_idx + 1} phải là Object", None
                    c_name = crit.get("name")
                    c_desc = crit.get("description")
                    try:
                        c_score = float(crit.get("score") or 0)
                    except (TypeError, ValueError):
                        return False, f"Câu hỏi '{qid}', criteria {c_idx + 1}: score phải là số", None
                    if not c_name or not isinstance(c_name, str):
                        return False, f"Câu hỏi '{qid}', criteria {c_idx + 1}: Thiếu hoặc sai kiểu name", None
                    sanitized_criteria.append({
                        "name": c_name.strip(),
                        "score": round(c_score, 2),
                        "description": str(c_desc or "").strip()
                    })

                sanitized_q["rubric"] = {
                    "max_score": round(r_max, 2),
                    "criteria": sanitized_criteria
                }

            if "expected_keywords" in q:
                if isinstance(q["expected_keywords"], list):
                    sanitized_q["expected_keywords"] = [str(k).strip() for k in q["expected_keywords"]]
            if "sample_answer" in q:
                sanitized_q["sample_answer"] = str(q["sample_answer"]).strip()

        sanitized_questions.append(sanitized_q)

    sanitized_questions = group_quiz_questions(sanitized_questions, duration_seconds)
    sanitized_plan = {
        "sync_id": sync_id,
        "duration_seconds": round(duration_seconds, 2),
        "question_count": len(sanitized_questions),
        "questions": sanitized_questions,
        "generated_by": "imported",
        "created_at": datetime.now().isoformat(),
        "quiz_version": 1,
        "source_url": data.get("source_url") or "",
    }
    return True, "Hợp lệ", sanitized_plan

