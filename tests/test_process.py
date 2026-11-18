from pathlib import Path

from PySide6.QtCore import QEventLoop, QMimeData, QPoint, QPointF, Qt, QTimer, QUrl
from PySide6.QtGui import QDragEnterEvent, QDropEvent
from PySide6.QtWidgets import QApplication, QFileDialog, QPushButton

from formatdesk import settings
from formatdesk.ui.drop_zone import DropZone
from formatdesk.ui.main_window import MainWindow
from _epub_fixture import build_epub


def wait_for(predicate, timeout=15000):
    loop = QEventLoop()
    poll = QTimer()
    poll.timeout.connect(lambda: loop.quit() if predicate() else None)
    poll.start(25)
    QTimer.singleShot(timeout, loop.quit)
    loop.exec()
    assert predicate(), 'desktop action timed out'


def test_r1_window_starts_one_job_and_publishes_after_worker(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    source = build_epub(tmp_path / '用于原样复用的中文 输入.epub')
    output = tmp_path / '结果'
    output.mkdir()
    monkeypatch.setattr(settings, 'APP_DIR', tmp_path)
    monkeypatch.setattr(settings, 'SETTINGS_FILE', tmp_path / 'settings.json')
    monkeypatch.setattr(QFileDialog, 'getOpenFileNames', lambda *args: ([str(source)], ''))
    monkeypatch.setattr(QFileDialog, 'getExistingDirectory', lambda *args: str(output))
    window = MainWindow()
    window.show()
    app.processEvents()
    try:
        window.findChild(QPushButton, 'addButton').click()
        assert window.table.rowCount() == 1
        assert not window.start.isEnabled()
        window.target.setCurrentIndex(window.target.findData('R1'))
        assert window.start.isEnabled() and window.start.text() == '选择保存位置'
        window.start.click()
        assert window.start.isEnabled()
        assert list(output.iterdir()) == []
        window.start.click()
        wait_for(lambda: window.table.item(0, 2).text() != '转换中')
        assert window.table.item(0, 2).text() == '完成，有警告', window.info.text()
        final = output / source.stem / (source.stem + '.md')
        assert '脚注内容' in final.read_text(encoding='utf-8')
        assert window.open_result.isEnabled()
    finally:
        if window.active:
            window.worker.cancel()
            wait_for(lambda: not window.active)
        if window.rows and window.rows[0].status in ("待选格式", "待转换", "待就绪"):
            window.cancel_selected()
        window.close()


def test_drop_validates_mixed_files_and_retry_uses_new_output(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    word = tmp_path / "中文 输入.DOCX"
    word.write_bytes((Path(__file__).parent / "fixtures" / "word-small.docx").read_bytes())
    legacy = tmp_path / "旧格式.doc"
    legacy.write_bytes(b"legacy")
    blocked_output = tmp_path / "输出不可写"
    blocked_output.touch()
    output = tmp_path / "正常目录"
    output.mkdir()
    monkeypatch.setattr(settings, 'APP_DIR', tmp_path)
    monkeypatch.setattr(settings, 'SETTINGS_FILE', tmp_path / 'settings.json')
    settings.save(settings.DEFAULTS | {"output_dir": str(blocked_output)})
    monkeypatch.setattr(QFileDialog, 'getExistingDirectory', lambda *args: str(output))
    window = MainWindow()
    window.show()
    try:
        drop = window.findChild(DropZone)
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(word)), QUrl.fromLocalFile(str(legacy)), QUrl.fromLocalFile(str(word))])
        enter = QDragEnterEvent(QPoint(8, 8), Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton,
                                Qt.KeyboardModifier.NoModifier)
        dropped = QDropEvent(QPointF(8, 8), Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton,
                             Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(drop, enter)
        QApplication.sendEvent(drop, dropped)
        assert enter.isAccepted() and dropped.isAccepted()
        assert len(window.rows) == 1 and window.rows[0].route == "R5"
        assert ".docx" in window.notice.text() and "已在队列中" in window.notice.text()
        window.start.click()
        wait_for(lambda: not window.batch)
        assert window.rows[0].status == "失败" and "输出目录" in window.rows[0].message
        window.change_output_button.click()
        window.retry_button.click()
        window.start.click()
        wait_for(lambda: window.rows[0].status != "转换中")
        assert window.rows[0].status == "已完成", window.info.text()
        assert "核对中文正文" in window.rows[0].final.read_text(encoding="utf-8")
        assert not list(output.glob(".formatdesk-*"))
    finally:
        if window.active:
            window.worker.cancel()
            wait_for(lambda: not window.active)
        if window.rows and window.rows[0].status == "待转换":
            window.cancel_selected()
        window.close()
