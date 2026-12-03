"""User-facing behavior of the production Qt window."""

import time
from pathlib import Path

import pytest
from PySide6.QtCore import QItemSelectionModel, QMimeData, QPoint, QPointF, Qt, QTimer, QUrl
from PySide6.QtGui import QDropEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QLineEdit, QMessageBox, QPushButton

from formatdesk import settings
from formatdesk.ui import shell
from formatdesk.ui.drop_zone import DropZone
from formatdesk.ui.main_window import MainWindow

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture(scope="session")
def app():
    application = QApplication.instance() or QApplication([])
    application.setStyle("Fusion")
    return application


@pytest.fixture
def window(app, tmp_path, monkeypatch):
    config = tmp_path / "config"
    monkeypatch.setattr(settings, "APP_DIR", config)
    monkeypatch.setattr(settings, "SETTINGS_FILE", config / "settings.json")
    win = MainWindow()
    win.show()
    app.processEvents()
    yield win
    win.hide()
    win.deleteLater()
    app.processEvents()


def click(widget):
    QTest.mouseClick(widget, Qt.MouseButton.LeftButton)


def file_dialog(monkeypatch, *files):
    monkeypatch.setattr(QFileDialog, "getOpenFileNames", lambda *_: ([str(file) for file in files], ""))


def directory_dialog(monkeypatch, path):
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_: str(path))


def test_first_run_guides_word_to_save_then_start(window, monkeypatch, tmp_path):
    word = FIXTURES / "word-small.docx"
    file_dialog(monkeypatch, word)
    assert window.start.text() == "添加文件" and window.start.isEnabled()
    click(window.start)
    assert window.table.rowCount() == 1
    assert window.table.item(0, 1).text() == "Word → Markdown"
    assert window.target.isHidden()
    assert "确认输出格式" not in window.notice.text()
    assert window.start.text() == "选择保存位置"
    directory_dialog(monkeypatch, "")
    click(window.start)
    assert not window.batch and not window.output
    directory_dialog(monkeypatch, tmp_path)
    click(window.start)
    assert window.start.text() == "开始转换（1 项）"
    assert not window.batch and not list(tmp_path.glob(".formatdesk-*"))
    restored = MainWindow()
    assert restored.path_text.text() == str(tmp_path)
    assert restored.table.rowCount() == 0
    restored.deleteLater()


def test_first_run_epub_choices_and_fixed_routes(window, tmp_path):
    note = tmp_path / "notes.txt"
    note.write_text("text", encoding="utf8")
    draft = note.with_suffix(".md")
    draft.write_text("# text", encoding="utf8")
    window.add_paths([FIXTURES / "basic.epub"])
    assert all(x in window.format_label.text() for x in ("Markdown", "PDF"))
    assert not window.start.isEnabled() and window.target.currentData() == ""
    window.add_paths([FIXTURES / "svgcover.epub", FIXTURES / "pdf-small.pdf", note, draft])
    assert [window.table.item(i, 1).text() for i in range(2, 5)] == ["PDF → Markdown", "Markdown → PDF", "Markdown → PDF"]
    model = window.table.selectionModel()
    flags = QItemSelectionModel.SelectionFlag
    model.select(window.table.model().index(0, 0), flags.Select | flags.Rows)
    window.target.setCurrentIndex(window.target.findData("R3"))
    assert [window.table.item(i, 1).text() for i in (0, 1)] == ["EPUB → PDF"] * 2
    assert window.page_size.isVisible()
    window.target.setCurrentIndex(window.target.findData("R1"))
    assert [window.table.item(i, 1).text() for i in (0, 1)] == ["EPUB → Markdown"] * 2
    assert window.page_size.isHidden()
    window.add_paths([FIXTURES / "basic.epub"])
    window.target.setCurrentIndex(window.target.findData("R1"))
    assert window.table.item(5, 2).text() == "请选择输出格式"


@pytest.mark.parametrize("scheme", [Qt.ColorScheme.Dark, Qt.ColorScheme.Light])
def test_epub_popup_is_readable_and_selectable_after_drop(window, app, scheme):
    hints = app.styleHints()
    original = hints.colorScheme()
    hints.setColorScheme(scheme)
    try:
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(FIXTURES / "basic.epub"))])
        event = QDropEvent(QPointF(8, 8), Qt.DropAction.CopyAction, mime,
                           Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        window.findChild(DropZone).dropEvent(event)
        assert event.isAccepted() and not window.start.isEnabled()
        combo = window.target
        view = combo.view()
        viewport = view.viewport()
        arrow = QPoint(combo.width() - 12, combo.height() // 2)

        def open_popup():
            QTest.mouseClick(combo, Qt.MouseButton.LeftButton, pos=arrow)
            assert view.isVisible()

        open_popup()
        image = viewport.grab().toImage()
        scale = image.devicePixelRatio()
        for row, option in ((1, "Markdown"), (2, "PDF")):
            bounds = view.visualRect(view.model().index(row, 0))
            y = round(bounds.center().y() * scale)
            background = image.pixelColor(image.width() // 2, y)
            assert min(background.red(), background.green(), background.blue()) >= 230, (
                f"{scheme.name} {option}: unreadable option background {background.name()}"
            )
            assert any(image.pixelColor(x, py).value() < 100
                       for x in range(round(4 * scale), round(96 * scale))
                       for py in range(round((bounds.top() + 4) * scale), round((bounds.bottom() - 3) * scale))), (
                f"{scheme.name} {option}: dark text did not render"
            )
        for row, route in ((1, "EPUB → Markdown"), (2, "EPUB → PDF")):
            if row == 2:
                open_popup()
            point = view.visualRect(view.model().index(row, 0)).center()
            QTest.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=point)
            assert not view.isVisible()
            assert window.table.item(0, 1).text() == route
            assert window.start.isEnabled() and window.start.text() == "选择保存位置"
            assert window.page_size.isVisible() == (row == 2)
        QTest.mousePress(combo, Qt.MouseButton.LeftButton, pos=arrow)
        QTest.mouseRelease(combo, Qt.MouseButton.LeftButton, pos=QPoint(-6, arrow.y()))
        assert not view.isVisible() and window.table.item(0, 1).text() == "EPUB → PDF"
        combo.setFocus()
        QTest.keyClick(combo, Qt.Key.Key_Down, Qt.KeyboardModifier.AltModifier)
        assert view.isVisible()
        QTest.keyClick(view, Qt.Key.Key_Home)
        QTest.keyClick(view, Qt.Key.Key_Down)
        QTest.keyClick(view, Qt.Key.Key_Escape)
        assert not view.isVisible() and window.table.item(0, 1).text() == "EPUB → PDF"
        QTest.keyClick(combo, Qt.Key.Key_Down, Qt.KeyboardModifier.AltModifier)
        assert view.isVisible()
        QTest.keyClick(view, Qt.Key.Key_Home)
        QTest.keyClick(view, Qt.Key.Key_Down)
        QTest.keyClick(view, Qt.Key.Key_Return)
        assert not view.isVisible() and window.table.item(0, 1).text() == "EPUB → Markdown"
        assert window.page_size.isHidden()
    finally:
        window.target.hidePopup()
        hints.setColorScheme(original)


def test_readiness_reasons_and_contextual_tools(window, tmp_path, monkeypatch):
    good = window.tools
    assert good.pandoc and good.xelatex and good.edge
    absent = str(tmp_path / "missing.exe")
    window.config.update(pandoc_path=absent, xelatex_path=absent, edge_path=absent)
    window.tools = window.resolve_tools()
    note = tmp_path / "notes.txt"
    note.write_text("text", encoding="utf8")
    window.add_paths([FIXTURES / "word-small.docx", note, FIXTURES / "basic.epub"])
    window.table.selectRow(2)
    window.target.setCurrentIndex(window.target.findData("R3"))
    window.add_paths([FIXTURES / "svgcover.epub"])
    assert not window.start.isEnabled()
    window.add_paths([FIXTURES / "pdf-small.pdf"])
    for i, tools in enumerate((("Pandoc",), ("Pandoc", "XeLaTeX"), ("Microsoft Edge",))):
        assert all(tool in window.table.item(i, 2).text() for tool in tools)
    directory_dialog(monkeypatch, tmp_path)
    click(window.start)
    assert window.start.text() == "开始转换（1 项）"
    for row, name, key in ((2, "Microsoft Edge", "edge_path"), (1, "XeLaTeX", "xelatex_path"), (0, "Pandoc", "pandoc_path")):
        window.table.selectRow(row)
        buttons = [b for b in window.findChildren(QPushButton) if b.isVisible() and b.text() == f"设置 {name}"]
        assert len(buttons) == 1
        snapshots = []

        def close_dialog():
            dialog = QApplication.activeModalWidget()
            if isinstance(dialog, QDialog):
                snapshots.append(dialog.focusWidget().objectName())
                if key == "pandoc_path":
                    dialog.findChild(QLineEdit, key).setText(str(good.pandoc))
                    dialog.accept()
                else:
                    dialog.reject()

        QTimer.singleShot(0, close_dialog)
        click(buttons[0])
        assert snapshots == [key]
    assert window.start.text() == "开始转换（2 项）"
    assert window.table.item(0, 2).text() == "待转换"
    assert window.table.item(1, 2).text() == "缺少 XeLaTeX"


def wait_until(predicate, seconds=30):
    end = time.monotonic() + seconds
    while not predicate() and time.monotonic() < end:
        QTest.qWait(20)
    assert predicate(), "timed out waiting for the GUI state"


def test_results_use_published_paths_and_batch_counts(window, monkeypatch, tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    old_word = out / "word-small"
    old_word.mkdir()
    (old_word / "keep.txt").write_bytes(b"old word")
    old_pdf = out / "guide.pdf"
    old_pdf.write_bytes(b"old pdf")
    guide = tmp_path / "guide.md"
    guide.write_text("# Guide\n\nRead me.\n\n![skipped](../outside.png)\n", encoding="utf8")
    bad = tmp_path / "bad.epub"
    bad.write_bytes(b"bad epub")
    window.add_paths([FIXTURES / "word-small.docx", guide, bad, FIXTURES / "basic.epub"])
    window.table.selectRow(2)
    window.target.setCurrentIndex(window.target.findData("R1"))
    directory_dialog(monkeypatch, out)
    click(window.start)
    click(window.start)
    wait_until(lambda: not window.batch and window.rows[0].final is not None)
    assert [r.status for r in window.rows] == ["已完成", "完成，有警告", "失败", "待选格式"]
    assert all(x in window.batch_summary.text() for x in ("成功 2", "1 项有警告", "失败 1", "取消 0", "待处理 1"))
    assert (old_word / "keep.txt").read_bytes() == b"old word" and old_pdf.read_bytes() == b"old pdf"
    assert window.rows[1].final == out / "guide (2).pdf"
    other = tmp_path / "other"
    other.mkdir()
    directory_dialog(monkeypatch, other)
    click(window.findChild(QPushButton, "outputButton"))
    window.table.selectRow(0)
    final = out / "word-small (2)" / "word-small.md"
    assert final.is_file() and str(final.relative_to(out)) in window.result_name.text()
    opened = []
    monkeypatch.setattr(shell.os, "startfile", opened.append)
    click(window.open_result)
    click(window.open_folder)
    assert list(map(Path, opened)) == [final, final.parent]
    final.unlink()
    click(window.open_result)
    assert "无法打开" in window.notice.text() and window.rows[0].status == "已完成"
    click(window.open_folder)
    assert Path(opened[-1]) == final.parent and len(opened) == 3



def test_batch_progress_tracks_active_file_and_freezes_batch_size(window, monkeypatch, tmp_path):
    pdf = FIXTURES / "pdf-small.pdf"
    epub = FIXTURES / "basic.epub"
    window.add_paths([pdf, epub])
    window.table.selectRow(1)
    window.target.setCurrentIndex(window.target.findData("R3"))
    directory_dialog(monkeypatch, tmp_path)
    click(window.start)
    observed = []
    window.worker.progressed.connect(lambda *_: observed.append((
        window.activity_title.text(), window.activity_stage.text(), window.progress.isVisible(), window.start.isEnabled(),
    )))
    click(window.start)
    assert pdf.name in window.activity_title.text() and "第 1/2 项" in window.activity_title.text()
    window.add_paths([FIXTURES / "word-small.docx"])
    assert window.selected_row() is window.rows[2] and not window.start.isEnabled()
    wait_until(lambda: not window.batch, seconds=50)
    assert all(row.final and row.final.is_file() for row in window.rows[:2])
    assert any(pdf.name in title and "第 1/2 项" in title and "/ 4 页" in stage and percent
               for title, stage, percent, _ in observed), observed
    assert any(epub.name in title and "第 2/2 项" in title and "生成页面与目录" in stage and not percent
               for title, stage, percent, _ in observed), observed
    assert all(not enabled for *_, enabled in observed)
    assert window.rows[2].status == "待转换" and window.start.text() == "开始转换（1 项）"



def test_cancel_batch_preserves_finished_and_new_tasks(window, monkeypatch, tmp_path):
    book = Path(r"E:\pdfconvert\testbook\epub\测试驱动开发入门、实战与进阶.epub")
    queued = tmp_path / "queued.epub"
    queued.write_bytes((FIXTURES / "basic.epub").read_bytes())
    window.add_paths([FIXTURES / "word-small.docx", book, queued])
    for index, route in ((1, "R3"), (2, "R1")):
        window.table.selectRow(index)
        window.target.setCurrentIndex(window.target.findData(route))
    directory_dialog(monkeypatch, tmp_path)
    click(window.start)
    click(window.start)
    wait_until(lambda: window.active is window.rows[1] and window.active.message == "生成页面与目录")
    window.add_paths([FIXTURES / "pdf-small.pdf"])
    first = window.rows[0].final
    before = first.read_bytes()
    answer = iter((QMessageBox.StandardButton.No, QMessageBox.StandardButton.Yes))
    confirmations = []
    timer = QTimer(window)
    timer.setInterval(20)

    def answer_prompt():
        dialog = QApplication.activeModalWidget()
        if isinstance(dialog, QMessageBox):
            choice = next(answer)
            confirmations.append(choice)
            dialog.button(choice).click()

    timer.timeout.connect(answer_prompt)
    timer.start()
    click(window.cancel_batch_button)
    assert confirmations == [QMessageBox.StandardButton.No] and window.rows[2].status == "排队中"
    click(window.cancel_batch_button)
    timer.stop()
    wait_until(lambda: not window.batch)
    assert [row.status for row in window.rows] == ["已完成", "已取消", "已取消", "待转换"]
    assert first.read_bytes() == before and all(row.final is None for row in window.rows[1:])
    assert not list(tmp_path.glob(".formatdesk-*")) and "取消 2 · 待处理 1" in window.batch_summary.text()
    assert window.start.text() == "开始转换（1 项）"
    click(window.start)
    wait_until(lambda: not window.batch)
    assert window.rows[3].final.is_file() and first.read_bytes() == before


def test_cancel_confirmation_after_batch_completion_has_no_effect(window, monkeypatch, tmp_path):
    window.add_paths([FIXTURES / "word-small.docx"])
    directory_dialog(monkeypatch, tmp_path)
    click(window.start)
    click(window.start)
    window.add_paths([FIXTURES / "basic.epub"])
    window.target.setCurrentIndex(window.target.findData("R1"))
    old_batch = window.batch
    timer = QTimer(window)
    timer.setInterval(25)
    switched = []

    def switch_batch():
        dialog = QApplication.activeModalWidget()
        if dialog is not None and not window.batch:
            timer.stop()
            window.start.click()
            switched.append(window.batch is not old_batch)
            dialog.button(QMessageBox.StandardButton.Yes).click()

    timer.timeout.connect(switch_batch)
    QTimer.singleShot(12000, lambda: timer.isActive() and QApplication.activeModalWidget().reject())
    timer.start()
    click(window.cancel_batch_button)
    timer.stop()
    wait_until(lambda: not window.batch)
    assert switched == [True]
    assert window.rows[0].status == "已完成" and window.rows[0].final.is_file()
    assert window.rows[1].status in ("已完成", "完成，有警告") and window.rows[1].final.is_file()



def test_recovery_changes_destination_and_retries_only_selected_file(window, monkeypatch, tmp_path):
    a, b, c = (tmp_path / name for name in ("A", "B", "C"))
    for folder in (a, b, c):
        folder.mkdir()
    window.add_paths([FIXTURES / "word-small.docx"])
    directory_dialog(monkeypatch, a)
    click(window.start)
    click(window.start)
    wait_until(lambda: not window.batch)
    first = window.rows[0].final
    original = first.read_bytes()
    another = tmp_path / "another.docx"
    another.write_bytes((FIXTURES / "word-small.docx").read_bytes())
    window.add_paths([another])
    directory_dialog(monkeypatch, b)
    click(window.findChild(QPushButton, "outputButton"))
    b.rename(tmp_path / "previous-B")
    b.write_bytes(b"occupied")
    click(window.start)
    wait_until(lambda: not window.batch)
    assert window.rows[1].status == "失败" and window.rows[1].final is None
    assert window.change_output_button.isVisible() and window.retry_button.isVisible() and window.open_result.isHidden()
    directory_dialog(monkeypatch, c)
    click(window.change_output_button)
    click(window.retry_button)
    assert not window.batch and not list(c.iterdir()) and window.start.text() == "开始转换（1 项）"
    click(window.start)
    wait_until(lambda: not window.batch)
    assert window.rows[1].final.is_relative_to(c) and window.rows[1].final.is_file()
    assert window.rows[0].final == first and first.read_bytes() == original and b.read_bytes() == b"occupied"


def test_recovery_shows_only_known_dependency_and_page(window, monkeypatch, tmp_path):
    bad = tmp_path / "bad.epub"
    bad.write_bytes(b"bad input")
    window.config["ocr_model_dir"] = str(tmp_path / "no-weights")
    window.tools = window.resolve_tools()
    window.add_paths([FIXTURES / "pdf-small.pdf", bad])
    window.table.selectRow(1)
    window.target.setCurrentIndex(window.target.findData("R1"))
    directory_dialog(monkeypatch, tmp_path)
    click(window.start)
    click(window.start)
    wait_until(lambda: not window.batch)
    assert window.rows[1].status == "失败" and window.rows[1].error_page is None
    assert window.change_output_button.isHidden() and window.open_result.isHidden()
    window.table.selectRow(0)
    assert window.rows[0].status == "失败" and window.rows[0].error_page == 2 and "第 2 页" in window.info.text()
    assert window.tool_actions["ocr_model_dir"].isVisible() and window.retry_button.isVisible()



def test_input_access_drop_zone_and_keyboard_flow(window, monkeypatch, tmp_path):
    drop = window.findChild(DropZone)
    epub = tmp_path / (("测试长文档名称" * 15) + ".epub")
    epub.write_bytes((FIXTURES / "basic.epub").read_bytes())
    out = tmp_path / ("本地保存位置" * 12)
    out.mkdir()
    calls = []

    def select(*_):
        calls.append("open")
        return ([], "") if len(calls) < 4 else ([str(epub)], "")

    monkeypatch.setattr(QFileDialog, "getOpenFileNames", select)
    click(drop)
    window.start.setFocus()
    QTest.keyClick(window.start, Qt.Key.Key_Tab)
    assert drop.hasFocus() and drop.accessibleName()
    QTest.keyClick(drop, Qt.Key.Key_Return)
    QTest.keyClick(drop, Qt.Key.Key_Space)
    assert len(calls) == 3 and not window.rows
    QTest.keyClick(drop, Qt.Key.Key_Return)
    assert len(calls) == 4 and len(window.rows) == 1 and window.target.hasFocus()
    assert window.filename.toolTip() == str(epub)
    QTest.keyClick(window.target, Qt.Key.Key_Down)
    assert window.rows[0].route == "R1"
    directory_dialog(monkeypatch, out)
    window.start.setFocus()
    QTest.keyClick(window.start, Qt.Key.Key_Space)
    assert not window.batch and window.path_text.toolTip() == str(out)
    QTest.keyClick(window.start, Qt.Key.Key_Space)
    wait_until(lambda: not window.batch)
    assert window.rows[0].final.is_file()
    window.resize(window.minimumSize())
    QApplication.processEvents()
    for control in (window.start, window.open_result, window.open_folder):
        assert window.rect().contains(control.mapTo(window, control.rect().bottomRight()))
    assert window.result_name.toolTip() == str(window.rows[0].final)
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(FIXTURES / "word-small.docx"))])
    event = QDropEvent(QPointF(8, 8), Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    drop.dropEvent(event)
    assert event.isAccepted() and len(window.rows) == 2 and len(calls) == 4
