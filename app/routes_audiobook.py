"""Upload, status and playback for narrated text documents."""
from pathlib import Path, PureWindowsPath
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Request
from starlette.datastructures import UploadFile
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.formparsers import MultiPartException
from starlette.responses import FileResponse

from app.audiobook import AudiobookService, InvalidPresetError
from app.audiobook_text import MAX_TEXT_BYTES, decode_document, parse_document

router = APIRouter(prefix="/api/audiobooks", tags=["Sách nói"])
service = AudiobookService(Path(__file__).resolve().parents[1] / "output" / "audiobooks")
MAX_COVER_BYTES = 10 * 1024 * 1024
MAX_REQUEST_BYTES = MAX_TEXT_BYTES + MAX_COVER_BYTES + 64 * 1024
ARTIFACTS = {
    "video": ("video.mp4", "video/mp4"),
    "audio": ("audio.mp3", "audio/mpeg"),
    "captions": ("captions.vtt", "text/vtt"),
}


async def _read_upload(upload: UploadFile, limit: int) -> bytes:
    data = await upload.read(limit + 1)
    if len(data) > limit:
        raise HTTPException(413, "Tệp tải lên vượt giới hạn dung lượng.")
    return data


async def _read_form(request: Request) -> tuple[str, bool, str, str, str, bytes | None]:
    # Bound the request before multipart can spool an arbitrarily large file.
    received = 0
    too_large = False

    async def receive():
        nonlocal received, too_large
        message = await request.receive()
        received += len(message.get("body", b""))
        if received > MAX_REQUEST_BYTES:
            too_large = True
            raise MultiPartException("Tệp tải lên vượt giới hạn dung lượng.")
        return message

    bounded_request = Request(request.scope, receive)
    try:
        async with bounded_request.form(max_files=2, max_fields=4) as form:
            text, document, cover = (form.get(field) for field in ("text", "document", "cover"))
            preset, title, text_format = (form.get(field, default) for field, default in
                                          (("preset", ""), ("title", ""), ("format", "plain")))
            if not all(isinstance(value, str) for value in (preset, title, text_format)):
                raise HTTPException(422, "Thông tin giọng, tiêu đề hoặc định dạng không hợp lệ.")
            if not preset or len(title) > 200:
                raise HTTPException(422, "Chọn giọng đọc và nhập tiêu đề tối đa 200 ký tự.")
            if text_format not in {"plain", "markdown"}:
                raise HTTPException(422, "Định dạng văn bản không hợp lệ.")
            if document is not None and not isinstance(document, UploadFile):
                raise HTTPException(422, "Tệp văn bản không hợp lệ.")
            if cover is not None and not isinstance(cover, UploadFile):
                raise HTTPException(422, "Tệp ảnh bìa không hợp lệ.")
            if text is not None and not isinstance(text, str):
                raise HTTPException(422, "Văn bản đã dán không hợp lệ.")
            if text and len(text.encode("utf-8")) > MAX_TEXT_BYTES:
                raise HTTPException(413, "Văn bản vượt giới hạn dung lượng.")
            if bool(text and text.strip()) == (document is not None):
                raise HTTPException(422, "Dán văn bản hoặc tải một tệp .txt / .md.")
            fallback_title = "Sách nói"
            markdown = text_format == "markdown"
            if document is not None:
                filename = PureWindowsPath(document.filename or "")
                extension = filename.suffix.lower()
                if extension not in {".txt", ".md"}:
                    raise HTTPException(422, "Chọn tệp .txt hoặc .md mã hóa UTF-8.")
                text = decode_document(await _read_upload(document, MAX_TEXT_BYTES))
                markdown = extension == ".md"
                fallback_title = filename.stem[:200] or fallback_title
            cover_data = await _read_upload(cover, MAX_COVER_BYTES) if cover is not None else None
            return text or "", markdown, title, fallback_title, preset, cover_data
    except (StarletteHTTPException, MultiPartException) as exc:
        if too_large:
            raise HTTPException(413, "Tệp tải lên vượt giới hạn dung lượng.") from exc
        raise


@router.post("", status_code=202)
async def create_audiobook(request: Request):
    try:
        text, markdown, title, fallback, preset, cover = await _read_form(request)
        title, cues = parse_document(text, markdown, title.strip() or None)
        return await service.create(title[:200] or fallback, cues, preset, cover)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


def _get_job(job_id: str) -> dict:
    try:
        return service.get(job_id)
    except FileNotFoundError as exc:
        raise HTTPException(404, "Không tìm thấy sách nói.") from exc


@router.get("/{job_id}")
async def audiobook_status(job_id: str):
    return _get_job(job_id)


@router.post("/{job_id}/resume", status_code=202)
async def resume_audiobook(job_id: str):
    try:
        return await service.resume(job_id)
    except FileNotFoundError as exc:
        raise HTTPException(404, "Không tìm thấy sách nói.") from exc
    except InvalidPresetError as exc:
        raise HTTPException(422, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.get("/{job_id}/artifacts/{kind}")
async def audiobook_artifact(job_id: str, kind: str, download: Annotated[bool, Query()] = False):
    if kind not in ARTIFACTS or _get_job(job_id)["status"] != "completed":
        raise HTTPException(404, "Tệp sách nói chưa sẵn sàng.")
    filename, media_type = ARTIFACTS[kind]
    root = service.root.resolve()
    path = (root / job_id / filename).resolve()
    if path.parent != root / job_id or not path.is_file():
        raise HTTPException(404, "Tệp sách nói chưa sẵn sàng.")
    return FileResponse(path, media_type=media_type, filename=filename if download else None)
