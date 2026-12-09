import pytest

from app.audiobook_text import MAX_TEXT_BYTES, decode_document, parse_document


def test_markdown_visible_text_and_heading_references():
    source = (
        "## **Lời tác giả**\r\n\r\n### Lời tác giả\r\n\r\n"
        "Alexei Fyodorovich Karamazov — «Chào»… [chú thích][a].\r\n\r\n"
        "## Lời tác giả\r\n\r\n**Câu kết.**\r\n\r\n"
        "[a]: https://example.com/path"
    )
    title, cues = parse_document(decode_document(source.encode("utf-8-sig")), True)
    assert title == "Lời tác giả"
    assert [c["text"] for c in cues] == [
        "Lời tác giả",
        "Alexei Fyodorovich Karamazov — «Chào»… chú thích.",
        "Lời tác giả",
        "Câu kết.",
    ]
    assert [c["kind"] for c in cues] == ["heading", "para", "heading", "para"]
    assert [c["heading_index"] for c in cues] == [0, 0, 2, 2]
    assert [c["pause_after_ms"] for c in cues] == [800, 500, 800, 0]


def test_plain_text_preserves_punctuation_and_splits_without_word_loss():
    source = "# 1 * 2 — «Tiếng Việt»… " + "đoạn văn, " * 80
    title, cues = parse_document(source, False, title="Tựa sách")
    assert title == "Tựa sách"
    assert max(len(c["text"]) for c in cues) <= 240
    assert " ".join(c["text"] for c in cues) == " ".join(source.split())


def test_document_reports_unbreakable_word_location_and_empty_markdown():
    with pytest.raises(ValueError, match="dòng 3"):
        parse_document("Lời đầu\n\n" + "à" * 241, True)
    with pytest.raises(ValueError):
        parse_document("---", True)


def test_document_limits_and_utf8():
    with pytest.raises(ValueError, match="UTF-8"):
        decode_document(b"\xff")
    with pytest.raises(ValueError, match="1 MiB"):
        decode_document(b"a" * (MAX_TEXT_BYTES + 1))
    with pytest.raises(ValueError, match="100.000"):
        parse_document(" " * 100_001, False)


def test_heading_separated_by_nonblank_markdown_is_preserved():
    _, cues = parse_document("# Chương\n\n---\n\n## Chương", True)
    assert [c["text"] for c in cues] == ["Chương", "Chương"]
