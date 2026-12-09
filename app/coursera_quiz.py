"""Tự động làm quiz Coursera bằng Playwright + AI (Azure OpenAI).

Vì sao cần Playwright chứ không gọi API nội bộ như ``app/coursera.py``: trang
quiz ``/learn/<course>/assignment-submission/<itemId>/<part>/attempt`` là một
SPA React; câu hỏi chỉ xuất hiện sau khi JS render, và cơ chế nộp bài dùng
endpoint/token sinh ở client. Cách bền nhất (và là cách các extension
Coursera-solver đang dùng) là mở thật trang bằng trình duyệt đã có cookie
phiên, đọc DOM, điền đáp án, rồi tuỳ chọn bấm nộp.

Luồng:
    parse URL -> mở trang (cookie phiên) -> trích câu hỏi từ DOM
    -> hỏi AI (app.ai_client) -> điền đáp án -> [--submit] nộp bài.

Cách dùng::

    python -m app.coursera_quiz <quiz-attempt-url>
    python -m app.coursera_quiz <url> --submit
    python -m app.coursera_quiz <url> --cookies cookies/cookies_generic_shared.txt --headed

MẶC ĐỊNH KHÔNG NỘP: chỉ điền đáp án vào DOM và in bảng để người dùng tự kiểm
tra rồi bấm Submit. Truyền ``--submit`` để hệ thống tự nộp.
"""
from __future__ import annotations

import argparse
import asyncio
import os
import re
import sys
from typing import Optional
from urllib.parse import urlparse

from app.ai_client import chat_json, is_available as ai_is_available

COURSERA_BASE = "https://www.coursera.org"

# /learn/<course>/assignment-submission/<itemId>/<partSlug>/attempt
_QUIZ_ATTEMPT_RE = re.compile(
    r"/learn/(?P<course>[^/?#]+)/assignment-submission/"
    r"(?P<item>[^/?#]+)/(?P<part>[^/?#]+)/attempt"
)

_LETTERS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"


def option_letter(index: int) -> str:
    """0 -> A, 1 -> B ... dùng để hiển thị lựa chọn cho AI/người đọc."""
    return _LETTERS[index] if 0 <= index < len(_LETTERS) else "#%d" % (index + 1)


def letter_to_index(token) -> Optional[int]:
    """'B' / 'b.' / '(C)' / 'A,B' (lấy ký tự đầu) -> chỉ số 0-based. None nếu lạ."""
    if token is None:
        return None
    text = str(token).strip().upper()
    for ch in text:
        if "A" <= ch <= "Z":
            return ord(ch) - ord("A")
    return None


# ─── Hàm thuần (không cần trình duyệt) ────────────────────────────────────────

def parse_quiz_attempt_url(url: str) -> Optional[dict]:
    """Tách (course_slug, item_id, part_slug) từ URL attempt; None nếu không phải."""
    try:
        path = urlparse(url).path or ""
    except ValueError:
        return None
    match = _QUIZ_ATTEMPT_RE.search(path)
    if not match:
        return None
    return {
        "course_slug": match.group("course"),
        "item_id": match.group("item"),
        "part_slug": match.group("part"),
    }


def parse_netscape_cookies(path: str, domain_filter: Optional[str] = "coursera.org") -> list[dict]:
    """Đọc cookies.txt kiểu Netscape thành list cookie Playwright.

    Khoá trả về đúng những gì ``BrowserContext.add_cookies`` cần. Dòng
    ``#HttpOnly_<domain>`` vẫn là cookie thật (chỉ có tiền tố), nên phải bóc
    trước khi bỏ qua comment — nếu không sẽ mất cookie phiên quan trọng nhất.
    """
    cookies: list[dict] = []
    with open(path, "r", encoding="utf-8", errors="ignore") as handle:
        for raw in handle:
            line = raw.rstrip("\n")
            http_only = False
            if line.startswith("#HttpOnly_"):
                http_only = True
                line = line[len("#HttpOnly_"):]
            elif line.startswith("#") or not line.strip():
                continue
            parts = line.split("\t")
            if len(parts) < 7:
                continue
            domain, _flag, cpath, secure, expires, name, value = parts[:7]
            if domain_filter:
                clean = domain.lstrip(".").lower()
                if not (clean == domain_filter or clean.endswith("." + domain_filter)):
                    continue
            if not name:
                continue
            cookie = {
                "name": name,
                "value": value,
                "domain": domain,
                "path": cpath or "/",
                "secure": secure.strip().upper() == "TRUE",
                "httpOnly": http_only,
            }
            try:
                expires_int = int(expires)
            except (TypeError, ValueError):
                expires_int = 0
            if expires_int > 0:
                cookie["expires"] = expires_int
            cookies.append(cookie)
    return cookies


def build_quiz_prompt(questions: list[dict]) -> tuple[str, str]:
    """(system, user) cho ``ai_client.chat_json``."""
    system = (
        "Bạn là trợ lý giải bài kiểm tra trắc nghiệm của một khoá học trực tuyến. "
        "Chọn đáp án ĐÚNG nhất cho từng câu dựa trên kiến thức của bạn. "
        "Chỉ trả về JSON, không giải thích ngoài JSON."
    )
    lines = [
        "Hãy trả về DUY NHẤT một đối tượng JSON đúng định dạng sau:",
        '{"answers":['
        '{"index":0,"choice":"B","confidence":0.87,"reason":"ngắn gọn"},'
        '{"index":1,"choices":["A","C"],"confidence":0.8,"reason":"ngắn gọn"},'
        '{"index":2,"text":"nội dung trả lời tự luận","confidence":0.5,"reason":"ngắn gọn"}'
        "]}",
        "Quy tắc:",
        "- 'index' là số thứ tự câu (bắt đầu từ 0) đúng như liệt kê bên dưới.",
        "- Câu MỘT đáp án: dùng 'choice' (một chữ cái).",
        "- Câu NHIỀU đáp án: dùng 'choices' (mảng chữ cái).",
        "- Câu tự luận/điền khuyết: dùng 'text'.",
        "- 'confidence' là số thực 0..1 thể hiện độ chắc chắn; 'reason' một câu ngắn.",
        "",
    ]
    for q in questions:
        lines.append("Câu %d (loại: %s): %s" % (q["index"] + 1, q["qtype"], q["prompt"]))
        for opt in q.get("options") or []:
            lines.append("   %s. %s" % (option_letter(opt["idx"]), opt["text"]))
        lines.append("")
    return system, "\n".join(lines)


def _match_option_by_text(token, options: list[dict]) -> Optional[int]:
    """Tìm option theo nội dung (khi AI trả về text thay vì chữ cái)."""
    want = str(token).strip().lower()
    if not want:
        return None
    for opt in options:
        if str(opt.get("text", "")).strip().lower() == want:
            return opt["idx"]
    return None


def normalize_ai_answers(data, questions: list[dict]) -> dict:
    """JSON của AI -> {question_index: {option_indices, text, confidence, reason}}.

    Chịu được AI trả index 1-based hoặc kèm chữ ("Câu 3"), và trả lựa chọn bằng
    nội dung thay vì chữ cái.
    """
    result: dict = {}
    if not isinstance(data, dict):
        return result
    raw = data.get("answers")
    if not isinstance(raw, list):
        return result

    by_index = {q["index"]: q for q in questions}
    for entry in raw:
        if not isinstance(entry, dict):
            continue
        idx = entry.get("index")
        try:
            idx = int(idx)
        except (TypeError, ValueError):
            digits = re.search(r"\d+", str(idx or ""))
            if not digits:
                continue
            idx = int(digits.group(0))
            if idx not in by_index and (idx - 1) in by_index:
                idx -= 1
        if idx not in by_index:
            continue
        question = by_index[idx]
        options = question.get("options") or []

        raw_choices = entry.get("choices")
        if isinstance(raw_choices, list):
            tokens = list(raw_choices)
        elif entry.get("choice") is not None:
            tokens = [entry.get("choice")]
        else:
            tokens = []

        selected: list[int] = []
        for token in tokens:
            oi = letter_to_index(token)
            if oi is None or (options and oi >= len(options)):
                oi = _match_option_by_text(token, options)
            if oi is not None and oi not in selected:
                selected.append(oi)

        text = entry.get("text")
        if not isinstance(text, str) or not text.strip():
            text = None

        try:
            confidence = float(entry.get("confidence"))
        except (TypeError, ValueError):
            confidence = None
        reason = entry.get("reason")
        result[idx] = {
            "option_indices": selected,
            "text": text,
            "confidence": confidence,
            "reason": reason if isinstance(reason, str) else None,
        }
    return result


def describe_answers(questions: list[dict], answers: dict) -> str:
    """Bảng đọc được để người dùng kiểm tra trước khi nộp."""
    lines = []
    for q in questions:
        ans = answers.get(q["index"]) or {}
        if ans.get("text"):
            chosen = ans["text"]
        else:
            chosen = ", ".join(
                "%s. %s" % (option_letter(i), q["options"][i]["text"])
                for i in ans.get("option_indices") or []
                if 0 <= i < len(q.get("options") or [])
            ) or "(chưa có đáp án)"
        conf = ans.get("confidence")
        conf_text = " (%.0f%%)" % (conf * 100) if isinstance(conf, float) else ""
        lines.append("Câu %d [%s]: %s%s" % (q["index"] + 1, q["qtype"], chosen, conf_text))
    return "\n".join(lines)


# ─── Trích câu hỏi từ DOM (chạy trong trang) ──────────────────────────────────
# Selector bám theo DOM React của Coursera (rc-FormPartsQuestion / rc-Option /
# rc-TextInputBox / [data-test="legend"]). Khi Coursera đổi UI, sửa ở đây —
# giống cách chatgpt-dom.js gom SELECTORS một chỗ.
_EXTRACT_JS = r"""
() => {
  const out = [];
  const blocks = document.querySelectorAll('div.rc-FormPartsQuestion');
  blocks.forEach((block, i) => {
    const legend = block.querySelector('[data-test="legend"]');
    const prompt =
      (legend ? legend.innerText : '') ||
      (block.querySelector('.rc-FormPartsQuestion__contentCell') || {}).innerText ||
      '';
    const options = [];
    const optEls = block.querySelectorAll('div.rc-Option');
    optEls.forEach((el, j) => {
      const t = (el.innerText || '').trim();
      options.push({ idx: j, text: t });
    });
    let inputKind = null;
    if (block.querySelector('input[type="radio"]')) inputKind = 'radio';
    else if (block.querySelector('input[type="checkbox"]')) inputKind = 'checkbox';
    const textBoxes = block.querySelectorAll(
      'div.rc-TextInputBox, textarea, input[type="text"], [contenteditable="true"]'
    );
    let qtype = 'text';
    if (inputKind === 'radio') qtype = 'single';
    else if (inputKind === 'checkbox') qtype = 'multiple';
    else if (options.length && textBoxes.length === 0) qtype = 'single';
    out.push({
      index: i,
      qtype: qtype,
      prompt: prompt.trim(),
      options: options,
      has_text_input: textBoxes.length > 0,
    });
  });
  return out;
}
"""


def extract_questions(page) -> list[dict]:
    return page.evaluate(_EXTRACT_JS)


# ─── Điều khiển trình duyệt ────────────────────────────────────────────────────

def _build_context(playwright, cookies_file: Optional[str], headed: bool):
    browser = playwright.chromium.launch(headless=not headed)
    context = browser.new_context(
        locale="en-US",
        viewport={"width": 1400, "height": 1000},
    )
    if cookies_file and os.path.exists(cookies_file):
        cookies = parse_netscape_cookies(cookies_file)
        if cookies:
            context.add_cookies(cookies)
    return browser, context


def _maybe_start_attempt(page) -> None:
    """Nếu trang đang ở màn 'Start/Resume' thì bấm để vào phần câu hỏi."""
    for sel in (
        'button:has-text("Resume assignment")',
        'button:has-text("Start assignment")',
        'button:has-text("Continue")',
        'button:has-text("Resume")',
        'button:has-text("Start")',
    ):
        loc = page.locator(sel).first
        try:
            if loc.count() and loc.is_visible():
                loc.click()
                page.wait_for_timeout(2000)
                return
        except Exception:
            continue


def apply_answers(page, questions: list[dict], answers: dict) -> int:
    """Điền đáp án vào DOM. Trả về số câu đã điền được."""
    applied = 0
    blocks = page.locator("div.rc-FormPartsQuestion")
    for q in questions:
        ans = answers.get(q["index"])
        if not ans:
            continue
        block = blocks.nth(q["index"])
        did = False
        if ans.get("text"):
            box = block.locator(
                'div.rc-TextInputBox textarea, div.rc-TextInputBox input, '
                'textarea, [contenteditable="true"]'
            ).first
            try:
                if box.count():
                    if box.evaluate("el => el.isContentEditable"):
                        box.click()
                        page.keyboard.type(ans["text"])
                    else:
                        box.fill(ans["text"])
                    did = True
            except Exception as exc:  # pragma: no cover - chỉ chạy live
                print("  [WARN] không điền được câu %d: %s" % (q["index"] + 1, exc))
        for oi in ans.get("option_indices") or []:
            opt = block.locator("div.rc-Option").nth(oi)
            if not opt.count():
                continue
            try:
                label = opt.locator("label").first
                target = label if label.count() else opt
                target.click()
                did = True
            except Exception as exc:  # pragma: no cover
                print("  [WARN] không chọn được câu %d đáp án %s: %s"
                      % (q["index"] + 1, option_letter(oi), exc))
        if did:
            applied += 1
    return applied


def submit_quiz(page) -> bool:
    """Bấm Submit (kể cả hộp thoại xác nhận). Trả về True nếu đã bấm được."""
    clicked = False
    for sel in (
        'button[data-testid="submit-button"]',
        'button:has-text("Submit")',
        'button:has-text("Nộp")',
        ".rc-QuizFooter button",
    ):
        loc = page.locator(sel).last
        try:
            if loc.count() and loc.is_visible():
                loc.click()
                clicked = True
                break
        except Exception:
            continue
    if not clicked:
        return False
    page.wait_for_timeout(1800)
    for sel in (
        'button[data-testid="dialog-submit-button"]',
        '[role="dialog"] button:has-text("Submit")',
        'button:has-text("Submit")',
    ):
        loc = page.locator(sel).last
        try:
            if loc.count() and loc.is_visible():
                loc.click()
                break
        except Exception:
            continue
    page.wait_for_timeout(2000)
    return True


def solve_quiz(
    url: str,
    cookies_file: Optional[str] = None,
    submit: bool = False,
    headed: bool = False,
    discover: bool = False,
) -> dict:
    """Mở quiz, hỏi AI, điền đáp án, tuỳ chọn nộp. Trả về tóm tắt.

    ``discover=True`` chỉ mở trang và in câu hỏi đọc được từ DOM — KHÔNG hỏi AI,
    KHÔNG điền, KHÔNG nộp. Dùng để kiểm chứng selector an toàn trước.
    """
    parsed = parse_quiz_attempt_url(url)
    if not parsed:
        raise SystemExit("URL không phải trang làm bài Coursera (…/assignment-submission/<id>/…/attempt).")

    if not discover and not ai_is_available():
        raise SystemExit("AI chưa cấu hình (thiếu AZURE_OPENAI_ENDPOINT/API_KEY trong .env).")

    from playwright.sync_api import sync_playwright

    summary: dict = {"url": url, "questions": 0, "applied": 0, "submitted": False}

    with sync_playwright() as p:
        browser, context = _build_context(p, cookies_file, headed)
        page = context.new_page()
        try:
            print("[OPEN] %s" % url, flush=True)
            page.goto(url, wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(4000)
            if "coursera.org/login" in page.url or "/login" in page.url:
                raise SystemExit(
                    "Phiên Coursera hết hạn (bị chuyển tới trang đăng nhập). "
                    "Hãy tạo cookies.txt mới cho Coursera rồi chạy lại."
                )
            _maybe_start_attempt(page)
            # Chờ câu hỏi render (SPA).
            try:
                page.wait_for_selector("div.rc-FormPartsQuestion", timeout=20000)
            except Exception:
                pass
            questions = extract_questions(page)
            summary["questions"] = len(questions)
            if not questions:
                page.screenshot(path="coursera_quiz_debug.png", full_page=True)
                raise SystemExit(
                    "Không tìm thấy câu hỏi trong DOM. Đã lưu ảnh coursera_quiz_debug.png "
                    "và HTML để kiểm tra.")
            print("[QUIZ] Tìm thấy %d câu hỏi." % len(questions), flush=True)

            if discover:
                for q in questions:
                    print("\nCâu %d (loại: %s): %s" % (q["index"] + 1, q["qtype"], q["prompt"]))
                    for opt in q.get("options") or []:
                        print("   %s. %s" % (option_letter(opt["idx"]), opt["text"]))
                return summary

            system, user = build_quiz_prompt(questions)
            print("[AI] Đang hỏi model...", flush=True)
            data = asyncio.run(chat_json(system, user))
            answers = normalize_ai_answers(data, questions)
            if not answers:
                raise SystemExit("AI không trả về đáp án hợp lệ. Dừng (không điền gì).")
            print("[AI] Đã có đáp án cho %d/%d câu.\n" % (len(answers), len(questions)), flush=True)

            applied = apply_answers(page, questions, answers)
            summary["applied"] = applied
            print("[FILL] Đã điền %d câu." % applied, flush=True)
            print("\n===== BẢNG ĐÁP ÁN (kiểm tra trước khi nộp) =====\n"
                  + describe_answers(questions, answers) + "\n", flush=True)

            if submit:
                summary["submitted"] = submit_quiz(page)
                print("[SUBMIT] %s" % ("Đã bấm nộp." if summary["submitted"] else "Không tìm thấy nút nộp."),
                      flush=True)
            else:
                print("[DONE] KHÔNG nộp (chế độ mặc định). Kiểm tra rồi bấm Submit trên trang.",
                      flush=True)
                if headed:
                    input("Nhấn Enter để đóng trình duyệt...")
                else:
                    page.wait_for_timeout(30000)
        finally:
            context.close()
            browser.close()
    return summary


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Tự động điền đáp án quiz Coursera bằng AI.")
    parser.add_argument("url", help="URL trang làm bài …/assignment-submission/<id>/<part>/attempt")
    parser.add_argument("--cookies", default="cookies/cookies_generic_shared.txt",
                        help="File cookies.txt kiểu Netscape cho phiên Coursera.")
    parser.add_argument("--submit", action="store_true",
                        help="Tự nộp bài sau khi điền (mặc định chỉ điền để người dùng kiểm tra).")
    parser.add_argument("--headed", action="store_true", help="Hiện cửa sổ trình duyệt.")
    parser.add_argument("--discover", action="store_true",
                        help="Chỉ đọc và in câu hỏi từ DOM (không hỏi AI, không điền, không nộp).")
    args = parser.parse_args(argv)

    summary = solve_quiz(args.url, cookies_file=args.cookies, submit=args.submit,
                         headed=args.headed, discover=args.discover)
    print("\n[SUMMARY] %s" % summary, flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
