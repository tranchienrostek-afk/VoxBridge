"""Test cho app/coursera_quiz.py — CHỈ phần logic thuần (không mở trình duyệt).

Các hàm đọc/parse cookies, dựng prompt, chuẩn hoá đáp án AI được viết thuần để
test được mà không cần Playwright hay mạng. Phần điều khiển DOM phải kiểm bằng
một lần chạy thật (không có trong file này).
"""
from app.coursera_quiz import (
    parse_quiz_attempt_url,
    parse_netscape_cookies,
    build_quiz_prompt,
    normalize_ai_answers,
    describe_answers,
    option_letter,
    letter_to_index,
)

QUIZ_URL = (
    "https://www.coursera.org/learn/uva-darden-design-thinking-ideas-to-action"
    "/assignment-submission/CZVij/week-1-quiz/attempt"
)


def test_parse_quiz_attempt_url():
    parsed = parse_quiz_attempt_url(QUIZ_URL)
    assert parsed == {
        "course_slug": "uva-darden-design-thinking-ideas-to-action",
        "item_id": "CZVij",
        "part_slug": "week-1-quiz",
    }


def test_parse_quiz_attempt_url_rejects_lecture_and_junk():
    assert parse_quiz_attempt_url("https://www.coursera.org/learn/x/lecture/abcd/slug") is None
    assert parse_quiz_attempt_url("not a url") is None
    assert parse_quiz_attempt_url("") is None


def test_option_letter_and_letter_to_index_roundtrip():
    assert option_letter(0) == "A"
    assert option_letter(25) == "Z"
    assert letter_to_index("B") == 1
    assert letter_to_index("b.") == 1
    assert letter_to_index("(C)") == 2
    assert letter_to_index("A, D") == 0
    assert letter_to_index(None) is None
    assert letter_to_index("??") is None


def test_parse_netscape_cookies_reads_httponly_and_filters_domain(tmp_path):
    path = tmp_path / "cookies.txt"
    path.write_text(
        "# Netscape HTTP Cookie File\n"
        "#HttpOnly_.coursera.org\tTRUE\t/\tTRUE\t1893456000\tCAUTH\tsecret-token\n"
        ".www.coursera.org\tTRUE\t/\tFALSE\t0\tCSRF3-Token\tabc\n"
        ".udemy.com\tTRUE\t/\tFALSE\t0\taccess_token\tnope\n",
        encoding="utf-8",
    )
    cookies = parse_netscape_cookies(str(path))
    names = {c["name"]: c for c in cookies}
    # HttpOnly phai duoc doc (dong bi co tien to van la cookie that), Udemy bi loc bo.
    assert set(names) == {"CAUTH", "CSRF3-Token"}
    assert names["CAUTH"]["httpOnly"] is True
    assert names["CAUTH"]["secure"] is True
    assert names["CAUTH"]["expires"] == 1893456000
    # Cookie phien (expires=0) khong mang khoa 'expires'.
    assert "expires" not in names["CSRF3-Token"]
    assert names["CSRF3-Token"]["httpOnly"] is False


def _q(index, qtype, prompt, options):
    return {
        "index": index,
        "qtype": qtype,
        "prompt": prompt,
        "options": [{"idx": i, "text": t} for i, t in enumerate(options)],
    }


def test_build_quiz_prompt_lists_questions_with_letters():
    questions = [
        _q(0, "single", "2+2=?", ["3", "4", "5"]),
        _q(1, "multiple", "Chọn số chẵn", ["1", "2", "4"]),
        _q(2, "text", "Nêu tên bạn", []),
    ]
    system, user = build_quiz_prompt(questions)
    assert "JSON" in user
    assert "Câu 1 (loại: single): 2+2=?" in user
    assert "A. 3" in user and "B. 4" in user
    assert "Câu 2 (loại: multiple)" in user
    assert "Câu 3 (loại: text)" in user


def test_normalize_ai_answers_single_multiple_text():
    questions = [
        _q(0, "single", "?", ["a", "b", "c"]),
        _q(1, "multiple", "?", ["w", "x", "y"]),
        _q(2, "text", "?", []),
    ]
    data = {
        "answers": [
            {"index": 0, "choice": "B", "confidence": 0.9},
            {"index": 1, "choices": ["A", "C"], "confidence": 0.8},
            {"index": 2, "text": "xin chào", "confidence": 0.5},
        ]
    }
    answers = normalize_ai_answers(data, questions)
    assert answers[0]["option_indices"] == [1]
    assert answers[0]["confidence"] == 0.9
    assert answers[1]["option_indices"] == [0, 2]
    assert answers[2]["text"] == "xin chào"


def test_normalize_ai_answers_handles_one_based_and_text_match():
    questions = [_q(0, "single", "?", ["yes", "no", "maybe"])]
    # AI tra index 1-based ("Câu 2" -> 1) va lua chon bang noi dung.
    data = {"answers": [{"index": "Câu 1", "choice": "maybe"}]}
    answers = normalize_ai_answers(data, questions)
    assert answers[0]["option_indices"] == [2]


def test_normalize_ai_answers_ignores_garbage():
    questions = [_q(0, "single", "?", ["a", "b"])]
    assert normalize_ai_answers(None, questions) == {}
    assert normalize_ai_answers({"answers": "nope"}, questions) == {}
    assert normalize_ai_answers({"answers": [{"index": 99, "choice": "A"}]}, questions) == {}


def test_describe_answers_renders_choice_and_text():
    questions = [
        _q(0, "single", "?", ["a", "b"]),
        _q(1, "text", "?", []),
    ]
    answers = {
        0: {"option_indices": [1], "text": None, "confidence": 0.75},
        1: {"option_indices": [], "text": "câu trả lời", "confidence": None},
    }
    text = describe_answers(questions, answers)
    assert "Câu 1" in text and "B. b" in text and "75%" in text
    assert "Câu 2" in text and "câu trả lời" in text
