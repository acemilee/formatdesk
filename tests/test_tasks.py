import hashlib
from pathlib import Path

import pytest

from formatdesk.tasks import (
    Queue, JobResult, make_stage, page_numbers, page_range_suffix, parse_page_range, publish_result, resolve_page_ranges,
)



def test_queue_deduplicates_a_route_but_can_keep_both_epub_targets(tmp_path):
    source = tmp_path / "同一本.epub"
    source.touch()
    queue = Queue()
    row = queue.add(source)
    assert row is not None and queue.add(source) is None
    assert queue.set_route(row, "R1")
    twin = queue.add(source)
    assert twin is not None
    assert not queue.set_route(twin, "R1")
    assert queue.set_route(twin, "R3")
    assert [row.route for row in queue.rows] == ["R1", "R3"]


def test_publish_keeps_existing_file_and_directory(tmp_path):
    original = tmp_path / "letter.pdf"
    original.write_bytes(b"leave this alone")
    old = tmp_path / "letter"
    old.mkdir()
    (old / "letter.md").write_bytes(b"leave this too")
    checksums = {p: hashlib.sha256(p.read_bytes()).digest() for p in (original, old / "letter.md")}
    import pymupdf

    stage = make_stage(tmp_path)
    pdf = stage / "result" / "letter.pdf"
    with pymupdf.open() as doc:
        doc.new_page()
        doc.save(pdf)
    assert publish_result(tmp_path, stage, "letter", JobResult(pdf)).name == "letter (2).pdf"
    stage = make_stage(tmp_path)
    md = stage / "result" / "letter.md"
    md.write_text("# Markdown", encoding="utf-8")
    assert publish_result(tmp_path, stage, "letter", JobResult(md)).relative_to(tmp_path) == Path("letter (2)/letter.md")
    assert all(hashlib.sha256(p.read_bytes()).digest() == v for p, v in checksums.items())


def test_page_range_parses_the_accepted_syntax():
    assert parse_page_range("") is None
    assert parse_page_range("  ") is None
    assert parse_page_range("15-25") == ((15, 25),)
    assert parse_page_range("3,5,7-9") == ((3, 3), (5, 5), (7, 9))
    assert parse_page_range("5") == ((5, 5),)
    assert parse_page_range("7-") == ((7, None),)
    assert parse_page_range("-25") == ((1, 25),)
    assert parse_page_range("1－3，5") == ((1, 3), (5, 5))


@pytest.mark.parametrize("text", ["0", "5-3", "x", "1-2-3", "3,,5", "-", "  ,  "])
def test_page_range_rejects_bad_syntax(text):
    with pytest.raises(ValueError, match="页码范围格式无效"):
        parse_page_range(text)


def test_page_range_resolves_open_ends_and_overlaps():
    assert resolve_page_ranges(((3, 3), (5, 7), (6, 9)), 20) == ((3, 3), (5, 9))
    assert resolve_page_ranges(((1, None),), 4) == ((1, 4),)
    assert resolve_page_ranges(((9, None),), 9) == ((9, 9),)
    assert page_numbers(((2, 3), (5, 5)), 8) == [2, 3, 5]
    assert page_numbers(None, 3) == [1, 2, 3]
    with pytest.raises(ValueError, match="超出 PDF 页数（共 4 页）"):
        resolve_page_ranges(((1, 9),), 4)


def test_page_range_suffix_names_the_subset():
    assert page_range_suffix(None) == ""
    assert page_range_suffix(()) == ""
    assert page_range_suffix(((19, 19),)) == "-p19"
    assert page_range_suffix(((15, 25),)) == "-p15-25"
    assert page_range_suffix(((3, 5), (7, 9))) == "-p3-5_7-9"


def test_worker_request_json_keeps_pages_and_ocr_mode(tmp_path):
    from formatdesk.worker import _request_from_raw

    raw = {"source": str(tmp_path / "书.pdf"), "route": "R4", "toc": False, "page_size": "auto",
           "page_range": [[2, 3], [5, 5]], "ocr_mode": "精修"}
    request = _request_from_raw(raw, tmp_path)
    assert request.page_range == ((2, 3), (5, 5))
    assert request.ocr_mode == "精修"
    assert _request_from_raw({key: value for key, value in raw.items() if key != "ocr_mode"},
                             tmp_path).ocr_mode == "速读"
