"""Local build acceptance entry point. It drives the production queue and worker."""

import json
import traceback
from pathlib import Path

from PySide6.QtCore import QItemSelectionModel, QTimer
from PySide6.QtWidgets import QApplication

from formatdesk.resources import local_path


def start_verification(window, manifest):
    manifest = local_path(manifest)
    spec = json.loads(manifest.read_text(encoding="utf-8"))
    record = manifest.with_suffix(".result.json")
    if record.exists():
        raise FileExistsError(record)

    app = QApplication.instance()
    timer = QTimer(window)
    timer.setInterval(150)
    action = spec.get("action")
    delay_ms = spec.get("action_delay_ms", 500)
    trigger = manifest.with_suffix(".cancel")
    action_scheduled = False
    observed_progress = []
    app.setQuitOnLastWindowClosed(False)

    def finish():
        items = [{
            "route": row.route, "source": str(row.source), "status": row.status, "message": row.message,
            "result": str(row.final) if row.final else None,
        } for row in window.rows]
        if spec.get("observe_progress"):
            manifest.with_suffix(".progress.json").write_text(
                json.dumps(observed_progress, ensure_ascii=False, indent=2), encoding="utf-8"
            )
        record.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
        timer.stop()
        app.exit(0)

    def act():
        if window.active:
            if action == "exit":
                QTimer.singleShot(70, confirm)
                window.close()
            elif action == "cancel_batch":
                QTimer.singleShot(70, confirm)
                window.cancel_batch_button.click()
            else:
                if len(window.rows) > 1:
                    window.table.selectRow(len(window.rows) - 1)
                window.cancel_current_button.click()

    def confirm():
        from PySide6.QtWidgets import QMessageBox

        dialog = app.activeModalWidget()
        if isinstance(dialog, QMessageBox):
            dialog.button(QMessageBox.StandardButton.Yes).click()

    def capture_progress(message, percent):
        if window.active is not None:
            observed_progress.append({"title": window.activity_title.text(), "stage": window.activity_stage.text(),
                                      "has_percent": window.progress.isVisible(),
                                      "selected": window.selected_row().source.name if window.selected_row() else None})

    def monitor():
        nonlocal action_scheduled
        if (action and window.active and not action_scheduled
                and (not spec.get("wait_for_process") or trigger.is_file())
                and window.active.message.startswith(spec.get("wait_for_stage", ""))):
            action_scheduled = True
            QTimer.singleShot(delay_ms, act)
        if window.active:
            return
        if window.closing or not window.batch:
            finish()

    def load():
        try:
            window.output = str(local_path(Path(spec["output"])))
            window.show_output_path()
            if "tools" in spec:
                window.config.update(spec["tools"])
                window.tools = window.resolve_tools()
            for item in spec["files"]:
                before = len(window.rows)
                if item.get("formula_edition"):
                    window.add_edition(Path(item["source"]))
                else:
                    window.add_paths([item["source"]])
                if len(window.rows) == before:
                    raise ValueError(window.notice.text())
                row = window.rows[-1]
                if item.get("route") in ("R1", "R3"):
                    window.table.selectionModel().clearSelection()
                    index = window.table.model().index(len(window.rows) - 1, 0)
                    window.table.selectionModel().setCurrentIndex(
                        index, QItemSelectionModel.SelectionFlag.ClearAndSelect | QItemSelectionModel.SelectionFlag.Rows
                    )
                    window.target.setCurrentIndex(window.target.findData(item["route"]))
                if item.get("toc"):
                    row.toc = True
                if item.get("page_size"):
                    row.page_size = item["page_size"]
                if item.get("formula_images"):
                    window.formula_images.setChecked(True)
            if spec.get("screenshot"):
                screenshot = Path(spec["screenshot"]).resolve()
                if screenshot.parent != manifest.parent:
                    raise ValueError("测试截图须保存在清单所在目录")
                QApplication.processEvents()
                window.grab().save(str(screenshot))
            if spec.get("observe_progress"):
                window.worker.progressed.connect(capture_progress)
            timer.start()
            window.start.click()
        except Exception:
            record.write_text(traceback.format_exc(), encoding="utf-8")
            app.exit(1)

    timer.timeout.connect(monitor)
    QTimer.singleShot(0, load)
