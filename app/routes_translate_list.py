"""Dịch theo DANH SÁCH link (hoặc một module/lesson Coursera): xuất MỘT file
transcript "[n] text" gộp mọi video → người dùng dịch một lần → nhập lại →
hệ thống tự lồng tiếng tuần tự từng video, không hỏi lại từng bài.

Không phải pipeline mới: dùng lại nguyên bộ "dịch cả khóa LinkedIn"
(`app/routes_linkedin_translate.py` + `app/linkedin_translate_batch.py` +
`app/linkedin_translate_batches.py`). Bộ đó vốn chỉ khóa cứng nguồn LinkedIn
ở hai chỗ — lấy danh sách bài (curriculum LinkedIn) và nguồn của job con —
nên ở đây chỉ thay bước lấy danh sách bằng danh sách link người dùng dán, và
mỗi bài mang `source` riêng (một lô có thể trộn Coursera/YouTube/Udemy).
Import/tiếp tục/hủy/tiến độ là các endpoint sẵn có, keyed theo id lô, được
gắn thêm đường dẫn chung `/api/translate-batch/...` ở cuối file.
"""
from __future__ import annotations

import asyncio
import hashlib
import re
from typing import Optional
from urllib.parse import urlparse

from fastapi import APIRouter, HTTPException, Request

from app import chatgpt_bridge
from app import linkedin_translate_batches as batches
from app import routes_linkedin_translate as li_routes
from app.sources import is_coursera_url, resolve_profile

router = APIRouter()

MAX_BATCH_URLS = 60
# Tải phụ đề song song nhưng có trần — YouTube trả 429 khi bị dồn request.
_EXPORT_CONCURRENCY = 4

_LIST_PREAMBLE = (
    "Dịch toàn bộ các dòng [n] sau đây sang tiếng Việt tự nhiên, dùng CHO HỆ THỐNG TTS.\n"
    "Giữ NGUYÊN định dạng \"[n] bản dịch\" — một số một dòng, không gộp hai dòng, không tách "
    "một dòng thành hai.\n"
    "Các dòng bắt đầu bằng \"<<<\" là mốc phân tách giữa các video — GIỮ NGUYÊN Y NHƯ CŨ, "
    "không dịch, không xóa, không đổi số thứ tự bên trong đó.\n"
    "Đây là toàn bộ {total_segments} câu của {total_lectures} video liên tiếp — dịch xuyên suốt "
    "nhưng đừng để ngữ cảnh của video này lẫn sang video khác."
)

_URL_RE = re.compile(r"https?://\S+", re.IGNORECASE)
_NUMBERED_LINE_RE = re.compile(r"^\[(\d+)\]")


def parse_batch_items(body: dict) -> list[dict]:
    """`items: [{url, title?}]` (từ mục lục Coursera) và/hoặc `urls` (list hoặc
    văn bản dán tự do, mỗi dòng một link). Bỏ trùng theo URL đã chuẩn hóa,
    giữ thứ tự người dùng đưa vào."""
    raw: list[dict] = []
    for item in body.get("items") or []:
        if isinstance(item, dict) and item.get("url"):
            raw.append({"url": str(item["url"]).strip(), "title": str(item.get("title") or "").strip()})
    urls = body.get("urls") or []
    if isinstance(urls, str):
        urls = _URL_RE.findall(urls)
    for url in urls:
        if isinstance(url, str) and url.strip():
            raw.append({"url": url.strip().rstrip(",;"), "title": ""})

    seen: set[str] = set()
    items: list[dict] = []
    for entry in raw:
        url = entry["url"]
        if not url.lower().startswith(("http://", "https://")):
            raise HTTPException(status_code=400, detail=f"Link không hợp lệ: {url}")
        key = batches.lecture_match_key(url)
        if key in seen:
            continue
        seen.add(key)
        items.append(entry)
    if not items:
        raise HTTPException(status_code=400, detail="Chưa có link video nào.")
    if len(items) > MAX_BATCH_URLS:
        raise HTTPException(
            status_code=400,
            detail=f"Tối đa {MAX_BATCH_URLS} video một lô (đang có {len(items)}). Hãy chia thành nhiều lô.",
        )
    return items


def _title_from_url(url: str) -> str:
    slug = [part for part in urlparse(url).path.split("/") if part]
    text = (slug[-1] if slug else url).replace("-", " ").replace("_", " ").strip()
    return text[:1].upper() + text[1:] if text else url


def describe_item(entry: dict, order: int) -> dict:
    url = entry["url"]
    profile = resolve_profile(url)
    if profile.name == "local":
        raise HTTPException(status_code=400, detail=f"Lô dịch chỉ nhận link web, không nhận file cục bộ: {url}")
    lecture_id = profile.extract_id(url) or hashlib.sha1(url.encode("utf-8")).hexdigest()[:12]
    return {
        "lecture_id": str(lecture_id),
        "title": entry.get("title") or _title_from_url(url),
        "order": order,
        "chapter": None,
        "url": url,
        "source": profile.name,
    }


def batch_id_for(items: list[dict]) -> str:
    digest = hashlib.sha1("\n".join(item["url"] for item in items).encode("utf-8")).hexdigest()
    return f"list-{digest[:12]}"


def carry_over_done(previous: Optional[dict], lectures: list[dict]) -> list[dict]:
    """Xuất lại CÙNG danh sách không được xóa tiến độ cũ: bài đã xong trước đó
    (cùng URL, cùng số câu) giữ nguyên `done` + `sync_id`, bài khác reset."""
    if not previous:
        return lectures
    done = {
        (lec.get("url"), lec.get("segment_count")): lec
        for lec in previous.get("lectures", [])
        if lec.get("status") == "done"
    }
    merged = []
    for lecture in lectures:
        old = done.get((lecture["url"], lecture["segment_count"]))
        if old:
            lecture = {**lecture, "status": "done", "sync_id": old.get("sync_id"),
                       "translation_text": old.get("translation_text")}
        merged.append(lecture)
    return merged


async def _segment_items(items: list[dict], cookie_ref: Optional[str]) -> dict[str, list[dict]]:
    from app.linkedin_translate_batch import _resolve_cookie_info
    from app.main import FFMPEG_EXE, cookie_refs

    gate = asyncio.Semaphore(_EXPORT_CONCURRENCY)

    async def one(item: dict) -> tuple[str, list[dict]]:
        async with gate:
            cookies_file, user_agent = _resolve_cookie_info(cookie_ref, cookie_refs, item["source"])
            try:
                segments = await li_routes._segment_one_lecture(
                    item["url"], cookies_file, user_agent, FFMPEG_EXE, source=item["source"]
                )
            except Exception as exc:  # một video lỗi không được làm hỏng cả lần xuất
                print(f"[WARN] translate-list export: {item['url']} loi tai phu de: {exc}", flush=True)
                segments = []
            return item["url"], segments

    results = await asyncio.gather(*(one(item) for item in items))
    return dict(results)


@router.post("/api/translate-batch/export-urls")
async def export_url_list_batch(request: Request):
    from app.main import OUTPUT_DIR

    body = await request.json()
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="Body phải là JSON object.")
    entries = parse_batch_items(body)
    items = [describe_item(entry, order) for order, entry in enumerate(entries, start=1)]
    cookie_ref = body.get("cookie_ref") or None

    from app.linkedin_translate_batch import running_translate_batches, translate_batch_tasks
    batch_id = batch_id_for(items)
    task = translate_batch_tasks.get(batch_id)
    if batch_id in running_translate_batches or (task and not task.done()):
        raise HTTPException(
            status_code=409,
            detail="Lô này đang lồng tiếng — xuất lại lúc này sẽ ghi đè tiến độ. Chờ xong hoặc bấm Hủy trước.",
        )

    segments_by_url = await _segment_items(items, cookie_ref)

    async def _segmenter(item: dict) -> list[dict]:
        return segments_by_url.get(item["url"], [])

    lectures, body_parts, total_segments = await li_routes.build_batch_lectures(items, _segmenter)
    if total_segments == 0:
        raise HTTPException(status_code=404, detail="Không lấy được phụ đề cho video nào trong danh sách.")

    title = str(body.get("title") or "").strip() or f"Danh sách {len(items)} video"
    settings = li_routes.batch_settings(
        body.get("tts_engine"), body.get("voice"), body.get("content_mode"), body.get("create_quiz"),
    )
    lectures = carry_over_done(batches.load_translate_batch(OUTPUT_DIR, batch_id), lectures)
    state = batches.new_translate_batch_state(
        course_id=batch_id,
        course_url=items[0]["url"],
        course_title=title,
        cookie_ref=cookie_ref,
        settings=settings,
        lectures=lectures,
        total_segments=total_segments,
    )
    state["source_host"] = "url_list"
    state["export_lines"] = body_parts  # để chia đợt gửi ChatGPT (chatgpt-chunks)
    batches.save_translate_batch(OUTPUT_DIR, state)

    preamble = _LIST_PREAMBLE.format(total_segments=total_segments, total_lectures=len(items))
    return {
        "course_id": batch_id,
        "course_title": title,
        "total_lectures": len(items),
        "total_segments": total_segments,
        "export_text": preamble + "\n\n" + "\n".join(body_parts) + "\n",
        "export_filename": f"{li_routes._safe_filename(title, 60)}_transcript.txt",
        "lectures": [
            {"title": lec["title"], "url": lec["url"], "source": lec["source"],
             "segment_count": lec["segment_count"], "status": lec["status"]}
            for lec in lectures
        ],
    }


def _done_urls(output_dir: str) -> set[str]:
    from app import jobs_store

    done = set()
    for entry in jobs_store.load_jobs_index(output_dir).values():
        if isinstance(entry, dict) and entry.get("status") == "done":
            for key in ("source_url", "url"):
                if entry.get(key):
                    done.update(_done_keys(entry[key]))
    # Job con của lô dịch là Job tổng hợp, KHÔNG ghi vào Lịch sử — bài xong
    # qua lô phải lấy từ chính state của lô, không thì mở lại module sẽ tưởng
    # chưa làm và người dùng dịch lại.
    for batch_id in batches.load_translate_batches_index(output_dir):
        state = batches.load_translate_batch(output_dir, batch_id) or {}
        for lecture in state.get("lectures", []):
            if lecture.get("status") == "done" and lecture.get("url"):
                done.update(_done_keys(lecture["url"]))
    return done


def _done_keys(url: str) -> set[str]:
    """URL đã làm sạch + khóa id bài: link DLAI trong Lịch sử có thể khác slug
    hoặc cách encode (`%3A` / `:`) với link trong mục lục mà vẫn là cùng bài."""
    from app.progress import sanitize_url_for_display

    return {sanitize_url_for_display(url), batches.lecture_match_key(url)}


def _flag_already_done(outline: dict, done: set[str]) -> dict:
    for module in outline["modules"]:
        for lesson in module["lessons"]:
            for lecture in lesson["lectures"]:
                lecture["already_done"] = bool(_done_keys(lecture["url"]) & done)
    return outline


@router.get("/api/coursera/outline")
async def coursera_outline(url: str):
    """Mục lục module → lesson → video của khoa Coursera chứa link này, kèm cờ
    `already_done` cho video đã có bản lồng tiếng trong Lịch sử — để người
    dùng chọn nguyên module mà không vô tình dịch lại 3 bài đã xong."""
    if not is_coursera_url(url or ""):
        raise HTTPException(status_code=400, detail="Cần một link Coursera (/learn/<khóa>/...).")
    return await course_outline(url)


@router.get("/api/course-outline")
async def course_outline(url: str):
    """Mục lục cho mọi nền tảng hỗ trợ (Coursera, DeepLearning.AI), cùng một
    dạng {modules:[{number, name, lessons:[{name, lectures}]}]} để thẻ chọn
    bài trên dashboard không phải biết nguồn."""
    from app import coursera, deeplearning_ai
    from app.main import OUTPUT_DIR

    url = (url or "").strip()
    if is_coursera_url(url):
        fetch, error_type = coursera.fetch_course_outline, coursera.CourseraError
    elif deeplearning_ai.parse_course_slug(url):
        fetch, error_type = deeplearning_ai.fetch_course_outline, deeplearning_ai.DeepLearningAIError
    else:
        raise HTTPException(
            status_code=400,
            detail="Cần link một khóa Coursera (/learn/<khóa>/...) hoặc DeepLearning.AI (/courses/<khóa>/...).",
        )
    try:
        outline = await fetch(url)
    except error_type as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return _flag_already_done(outline, _done_urls(OUTPUT_DIR))


def prefill_from_done_lectures(state: dict) -> tuple[str, set[int]]:
    """Bài đã lồng tiếng xong (giữ lại khi xuất lại danh sách) không cần dịch
    lại: trả bản dịch đã lưu của chúng, đánh lại số [n] TOÀN CỤC, để extension
    ghép vào trước khi import — import kiểm tra đủ dòng cho MỌI bài."""
    from app.dub_helpers import parse_numbered_lines

    lines: list[str] = []
    covered: set[int] = set()
    for lecture in state.get("lectures", []):
        if lecture.get("status") != "done" or not lecture.get("translation_text"):
            continue
        start = int(lecture.get("global_start_index") or 0)
        for local_n, text in sorted(parse_numbered_lines(lecture["translation_text"]).items()):
            global_n = start + local_n - 1
            if text and lecture["global_start_index"] <= global_n <= lecture["global_end_index"]:
                lines.append(f"[{global_n}] {text}")
                covered.add(global_n)
    return "\n".join(lines), covered


@router.get("/api/translate-batch/{course_id}/chatgpt-chunks")
async def chatgpt_chunks(course_id: str, max_lines: int = chatgpt_bridge.DEFAULT_MAX_LINES):
    """Các đợt câu cần dịch cho cầu nối ChatGPT của extension."""
    from app.main import OUTPUT_DIR

    state = batches.load_translate_batch(OUTPUT_DIR, course_id)
    if state is None:
        raise HTTPException(status_code=404, detail="Không tìm thấy lô dịch này.")
    export_lines = state.get("export_lines")
    if not export_lines:
        raise HTTPException(
            status_code=409,
            detail="Lô này xuất từ phiên bản cũ, chưa lưu danh sách câu. Bấm \"Xuất\" lại trên dashboard rồi thử lại.",
        )
    prefill_text, covered = prefill_from_done_lectures(state)
    remaining = [
        line for line in export_lines
        if not (m := _NUMBERED_LINE_RE.match(line)) or int(m.group(1)) not in covered
    ]
    chunks = chatgpt_bridge.build_chunks(remaining, max_lines=max(10, min(max_lines, 300)))
    return {
        "course_id": course_id,
        "course_title": state.get("course_title"),
        "total_segments": state.get("total_segments", 0),
        "status": state.get("status"),
        "translation_status": state.get("translation_status"),
        "prefill_text": prefill_text,
        "prefilled_count": len(covered),
        "chunks": chunks,
    }


# --- Đường dẫn chung cho mọi loại lô (cùng handler với bản LinkedIn) ---------
router.add_api_route("/api/translate-batch", li_routes.list_translate_batches, methods=["GET"])
router.add_api_route("/api/translate-batch/{course_id}", li_routes.get_translate_batch_detail, methods=["GET"])
router.add_api_route("/api/translate-batch/{course_id}/import", li_routes.import_translate_batch, methods=["POST"])
router.add_api_route("/api/translate-batch/{course_id}/resume", li_routes.resume_translate_batch, methods=["POST"])
router.add_api_route("/api/translate-batch/{course_id}/cancel", li_routes.cancel_translate_batch, methods=["POST"])
