import hashlib
from pathlib import Path

from formatdesk.tasks import Queue, JobResult, make_stage, publish_result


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
