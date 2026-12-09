"""Coursera "ungradedWidget" (Articulate Storyline) -> cac dong [n] de dich.

Gap lan dau 2026-10-23 voi khoa introduction-to-systems-architecture, bai
`/learn/<khoa>/ungradedWidget/cJRFI/storyline-...`:

- Trang Coursera chi la SPA: HTML an danh (va ca HTML co phien dang nhap) KHONG
  chua chu cua bai, cung khong chua iframe. Noi dung that nam sau API
  `onDemandWidgetSessions.v1/<userId>~<courseId>~<itemId>?fields=session,sessionId`
  -> `session.src` (mot goi Storyline tren CloudFront).
- API do tra 403 khi an danh, nen phai co cookies dang nhap Coursera. `userId`
  lay tu `/api/idVerifications.v1?q=me` (cung phien do).
- `session.src` tro toi wrapper SCORM (`index.html` chi load `scormApp.js`);
  goi Storyline that la `session.configuration.SCORM_entry` (thuong
  `scorm-content/index_lms.html`, KHONG can dang nhap). Cat o do thi
  `app/storyline.py` doc duoc `html5/data/js/*.js` nhu lab IBM.

Khoa cho hoc thu (audit) van khong can dang nhap de xem VIDEO, nhung widget
tuong tac thi can — do la hanh vi phia Coursera, khong phai lua chon cua app.
"""
from __future__ import annotations

import os
import re
from typing import Optional
from urllib.parse import urljoin

from app import storyline, web_article
from app.cookies import netscape_file_domains
from app.coursera import COURSERA_BASE, CourseraError, _get_json
from app.sources import parse_coursera_ungraded_widget

_TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.I | re.S)
_WS_RE = re.compile(r"\s+")


class CourseraWidgetError(web_article.WebArticleError):
    """Loi doc widget Coursera (hien nguyen van cho nguoi dung)."""


def coursera_cookie_file(cookies_dir: Optional[str]) -> Optional[str]:
    """File cookies moi nhat co cookie coursera.org (shared truoc, roi *.txt).

    Extension luu cookies cua moi trang khong thuoc Udemy/Instagram/LinkedIn
    vao `cookies_generic_shared.txt` (xem app/main.py::sync_cookies_from_extension),
    nen Coursera nam o do. Chon theo mtime de lan dong bo sau cung thang.
    """
    if not cookies_dir or not os.path.isdir(cookies_dir):
        return None
    shared = os.path.join(cookies_dir, "cookies_generic_shared.txt")
    candidates: list[tuple[float, str]] = []
    try:
        names = os.listdir(cookies_dir)
    except OSError:
        return None
    for name in names:
        if not name.lower().endswith(".txt"):
            continue
        path = os.path.join(cookies_dir, name)
        try:
            candidates.append((os.path.getmtime(path), path))
        except OSError:
            continue
    # File shared cua extension duoc uu tien (no la file duoc ghi de moi lan
    # dong bo, con cookies_<jobid>.txt chi la ban sao theo job), roi moi den
    # cac file khac theo mtime.
    candidates.sort(key=lambda item: (item[1] != shared, -item[0]))
    for _, path in candidates:
        if _has_coursera_domain(path):
            return path
    return None


def _has_coursera_domain(path: str) -> bool:
    for domain in netscape_file_domains(path):
        if domain == "coursera.org" or domain.endswith(".coursera.org"):
            return True
    return False


def _current_user_id(cookies_file: Optional[str], user_agent: Optional[str]) -> str:
    payload = _get_json(COURSERA_BASE + "/api/idVerifications.v1?q=me", cookies_file, user_agent)
    for element in payload.get("elements") or []:
        if element.get("id"):
            return str(element["id"])
    raise CourseraWidgetError(
        "Coursera khong tra ve userId cua phien dang nhap — cookies da het han? "
        "Mo Coursera tren trinh duyet roi dong bo cookies lai."
    )


def widget_session(
    course_id: str,
    item_id: str,
    user_id: str,
    cookies_file: Optional[str] = None,
    user_agent: Optional[str] = None,
) -> dict:
    """session cua widget (src + configuration) — can phien dang nhap."""
    payload = _get_json(
        COURSERA_BASE
        + "/api/onDemandWidgetSessions.v1/"
        + "~".join((user_id, course_id, item_id))
        + "?fields=session,sessionId",
        cookies_file,
        user_agent,
    )
    elements = payload.get("elements") or []
    session = (elements[0] or {}).get("session") if elements else None
    if not isinstance(session, dict) or not session.get("src"):
        raise CourseraWidgetError("Widget nay khong tra ve duong dan noi dung (session.src).")
    return session


def widget_content_url(session: dict) -> str:
    """URL trang Storyline that: uu tien SCORM_entry, khong thi chinh session.src."""
    src = str((session or {}).get("src") or "")
    entry = str(((session or {}).get("configuration") or {}).get("SCORM_entry") or "")
    if not src:
        raise CourseraWidgetError("Widget khong co URL noi dung.")
    return urljoin(src, entry) if entry else src


def _item_name(materials: dict, item_id: str) -> str:
    for item in (materials.get("linked") or {}).get("onDemandCourseMaterialItems.v2") or []:
        if item.get("id") == item_id:
            return str(item.get("name") or "").strip()
    return ""


def _course_id(materials: dict, course_slug: str) -> str:
    elements = materials.get("elements") or []
    if not elements or not elements[0].get("id"):
        raise CourseraWidgetError("Khong tim thay courseId cho khoa '%s'." % (course_slug,))
    return str(elements[0]["id"])


def _page_title(html: str) -> str:
    match = _TITLE_RE.search(html or "")
    return _WS_RE.sub(" ", match.group(1)).strip() if match else ""


def fetch_widget_article_sync(
    url: str,
    cookies_file: Optional[str] = None,
    user_agent: Optional[str] = None,
) -> web_article.WebArticle:
    """Widget Coursera -> WebArticle (lines [n] + ban .md theo slide)."""
    parsed = parse_coursera_ungraded_widget(url)
    if not parsed:
        raise CourseraWidgetError(
            "Khong phai link widget Coursera (/learn/<khoa>/ungradedWidget/<id>/...)."
        )
    course_slug, item_id = parsed

    try:
        materials = _get_json(
            COURSERA_BASE + "/api/onDemandCourseMaterials.v2/?q=slug&slug=" + course_slug
            + "&includes=items&fields=onDemandCourseMaterialItems.v2(name,slug)",
            cookies_file,
            user_agent,
        )
        course_id = _course_id(materials, course_slug)
        user_id = _current_user_id(cookies_file, user_agent)
        session = widget_session(course_id, item_id, user_id, cookies_file, user_agent)
    except CourseraError as exc:
        raise CourseraWidgetError(
            "Coursera tu choi (bai widget tuong tac can dang nhap): %s. "
            "Mo Coursera tren trinh duyet, bam dong bo cookies cua extension roi thu lai." % (exc,)
        ) from exc

    content_url = widget_content_url(session)
    try:
        html, final_url = web_article.fetch_html(content_url, user_agent)
    except web_article.WebArticleHTTPError as exc:
        raise CourseraWidgetError(
            "Khong tai duoc noi dung widget (HTTP %s)." % (exc.status,)
        ) from exc

    title = _item_name(materials, item_id) or _page_title(html) or "Coursera widget"

    if not storyline.is_storyline_html(html):
        # Widget khong phai Storyline: van thu doc chu binh thuong, neu khong co
        # chu thi bao ro thay vi tra ve bai rong.
        article = web_article.html_to_article(html, final_url)
        if not article.lines:
            raise CourseraWidgetError(
                "Widget nay khong phai Storyline va cung khong co chu doc duoc (co the can JavaScript)."
            )
        return web_article.WebArticle(
            url=url, item_id=item_id, title=title,
            lines=article.lines, media=article.media,
        )

    def fetch_text(file_url: str) -> Optional[str]:
        try:
            return web_article.fetch_html(file_url, user_agent)[0]
        except web_article.WebArticleHTTPError as exc:
            if exc.status in (403, 404):  # S3 tra 403 cho file khong ton tai
                return None
            raise

    try:
        slides, media = storyline.fetch_slides(final_url, fetch_text)
    except storyline.StorylineError as exc:
        raise CourseraWidgetError(str(exc)) from exc
    lines = storyline.build_lines(slides)
    if not lines:
        raise CourseraWidgetError("Bai Storyline nay khong co chu nao trong cac slide.")
    return web_article.WebArticle(
        url=url,
        item_id=item_id,
        title=title,
        lines=lines,
        media=media,
        markdown=storyline.build_markdown(title, slides),
    )
