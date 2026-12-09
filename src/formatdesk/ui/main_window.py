"""Queue-first desktop window."""

import shutil
import sys
from pathlib import Path

from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QFrame, QHeaderView, QHBoxLayout, QLabel, QLineEdit,
    QMainWindow, QMessageBox, QPlainTextEdit, QProgressBar, QPushButton, QScrollArea, QSizePolicy, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget, QComboBox,
)

from formatdesk import settings
from formatdesk.pdf_markdown import default_model_dir
from formatdesk.process import WorkerProcess
from formatdesk.resources import local_path
from formatdesk.tasks import (
    find_ocr_workspace,
    JobError, JobRequest, OCR_MODES, Queue, ROUTE_NAMES, ResolvedTools, UNFINISHED, make_stage, page_range_suffix,
    parse_page_range, publish_result, resolve_page_ranges,
)
from formatdesk.ui.drop_zone import DropZone
from formatdesk.ui.shell import open_directory, open_file
from formatdesk.ui.style import STYLE, icon


TOOL_FIELDS = {
    "pandoc_path": "Pandoc", "xelatex_path": "XeLaTeX", "edge_path": "Microsoft Edge", "ocr_model_dir": "OCR 模型",
    "ocr_workspace": "OCR 工作区",
}


def label(text, role=None):
    widget = QLabel(text)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    if role:
        widget.setProperty("role", role)
    return widget


def button(text, name, glyph=None):
    widget = QPushButton(text)
    widget.setObjectName(name)
    if glyph:
        widget.setIcon(icon(glyph, name == "startButton"))
        widget.setIconSize(QSize(16, 16))
    return widget


class TargetComboBox(QComboBox):
    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            # Opening on press arms Qt's release guard, which can swallow a fast choice.
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            event.accept()
            if self.rect().contains(event.position().toPoint()):
                self.showPopup()
        else:
            super().mouseReleaseEvent(event)


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("文档转换台")
        self.resize(1056, 672)
        self.setMinimumSize(720, 488)
        self.setStyleSheet(STYLE)
        self.queue = Queue()
        self.rows = self.queue.rows
        self.batch = []
        self.active = None
        self.stage = None
        self.closing = False
        self.config = settings.load()
        self.tools = self.resolve_tools()
        self.output = self.config["output_dir"]
        self.worker = WorkerProcess(self)
        self.worker.progressed.connect(self.on_progress)
        self.worker.logged.connect(self.on_log)
        self.worker.stopped.connect(self.on_stopped)

        desk = QWidget()
        desk.setObjectName("desk")
        layout = QVBoxLayout(desk)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(16)
        self.setCentralWidget(desk)
        top = QHBoxLayout()
        top.setSpacing(8)
        title = label("文档转换台")
        title.setObjectName("heading")
        top.addWidget(title)
        top.addStretch()
        top.addWidget(label("本地工作区", "muted"))
        tool_button = button("工具设置", "toolsButton")
        tool_button.clicked.connect(lambda: self.edit_tools())
        top.addWidget(tool_button)
        layout.addLayout(top)

        body = QHBoxLayout()
        body.setSpacing(20)
        layout.addLayout(body, 1)
        left = QVBoxLayout()
        left.setSpacing(12)
        body.addLayout(left, 1)
        drop = DropZone()
        drop.files_dropped.connect(self.add_paths)
        drop.browse_requested.connect(self.choose_files)
        left.addWidget(drop)
        queue_header = QHBoxLayout()
        queue_header.addWidget(label("任务队列", "section"))
        self.count = label("0 项", "muted")
        queue_header.addWidget(self.count)
        queue_header.addStretch()
        add = button("添加文件", "addButton", "add")
        add.clicked.connect(self.choose_files)
        queue_header.addWidget(add)
        left.addLayout(queue_header)
        self.table = QTableWidget(0, 3)
        self.table.setObjectName("taskTable")
        self.table.setHorizontalHeaderLabels(["文件名", "转换方向", "状态"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(36)
        self.table.horizontalHeader().setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.setColumnWidth(1, 144)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.table.itemSelectionChanged.connect(self.show_selection)
        left.addWidget(self.table, 1)
        self.activity_title = label("", "section")
        self.activity_stage = label("", "muted")
        for activity in (self.activity_title, self.activity_stage):
            activity.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            left.addWidget(activity)
        self.progress = QProgressBar()
        self.progress.setAccessibleName("当前转换进度")
        left.addWidget(self.progress)
        log_row = QHBoxLayout()
        log_row.addStretch()
        self.log_toggle = button("显示日志", "logButton")
        self.log_toggle.clicked.connect(self.toggle_log)
        log_row.addWidget(self.log_toggle)
        left.addLayout(log_row)
        self.log_view = QPlainTextEdit()
        self.log_view.setObjectName("logView")
        self.log_view.setAccessibleName("转换日志")
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(500)
        self.log_view.setMaximumHeight(132)
        self.log_view.setVisible(False)
        left.addWidget(self.log_view)
        batch_actions = QHBoxLayout()
        batch_actions.setSpacing(8)
        self.cancel_current_button = button("取消当前转换", "cancelCurrentButton")
        self.cancel_current_button.clicked.connect(self.cancel_current)
        batch_actions.addWidget(self.cancel_current_button)
        self.cancel_batch_button = button("取消本批次", "cancelBatchButton")
        self.cancel_batch_button.clicked.connect(self.cancel_batch)
        batch_actions.addWidget(self.cancel_batch_button)
        batch_actions.addStretch()
        left.addLayout(batch_actions)
        self.notice = label("添加要转换的文档", "muted")
        self.notice.setWordWrap(True)
        left.addWidget(self.notice)
        self.batch_summary = label("", "muted")
        self.batch_summary.setWordWrap(True)
        self.batch_summary.hide()
        left.addWidget(self.batch_summary)

        panel = QWidget()
        panel.setFixedWidth(280)
        right = QVBoxLayout(panel)
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(12)
        body.addWidget(panel)
        right.addWidget(label("所选任务", "section"))
        task_scroll = QScrollArea()
        task_scroll.setObjectName("taskDetails")
        task_scroll.setFrameShape(QFrame.Shape.NoFrame)
        task_scroll.setWidgetResizable(True)
        task_scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        task_panel = QWidget()
        task_panel.setObjectName("desk")
        detail = QVBoxLayout(task_panel)
        detail.setContentsMargins(0, 0, 0, 0)
        detail.setSpacing(8)
        task_scroll.setWidget(task_panel)
        right.addWidget(task_scroll, 1)
        self.filename = label("尚未选择文件")
        self.filename.setWordWrap(True)
        detail.addWidget(self.filename)
        self.format_label = label("输出格式：Markdown 或 PDF", "muted")
        detail.addWidget(self.format_label)
        self.target = TargetComboBox()
        self.target.setObjectName("targetCombo")
        self.target.setAccessibleName("EPUB 输出格式")
        self.target.addItem("请选择输出格式", "")
        self.target.addItem("Markdown", "R1")
        self.target.addItem("PDF", "R3")
        self.target.currentIndexChanged.connect(self.change_target)
        detail.addWidget(self.target)
        self.page_size = QComboBox()
        self.page_size.setObjectName("pageSizeCombo")
        self.page_size.addItem("自动（按封面比例）", "auto")
        self.page_size.addItem("A4", "a4")
        self.page_size.currentIndexChanged.connect(self.change_options)
        detail.addWidget(self.page_size)
        self.toc = QCheckBox("生成目录")
        self.toc.setObjectName("tocCheck")
        self.toc.toggled.connect(self.change_options)
        detail.addWidget(self.toc)
        self.page_range_label = label("页码范围", "muted")
        detail.addWidget(self.page_range_label)
        self.page_range = QLineEdit()
        self.page_range.setObjectName("pageRangeEdit")
        self.page_range.setAccessibleName("页码范围")
        # 列出完整语法：单页、多页、区间、开放区间；入框即可照抄。
        self.page_range.setPlaceholderText("15-25、3,5,7-9、1-、-25")
        self.page_range.setClearButtonEnabled(True)
        self.page_range.setToolTip(
            "页码范围格式：15-25（区间）、3,5,7-9（单页与区间混用）、"
            "1-（从第 1 页到末页）、-25（从首页到第 25 页）；留空为全书。"
        )
        self.page_range.editingFinished.connect(self.change_options)
        detail.addWidget(self.page_range)
        self.ocr_mode_label = label("识别档位", "muted")
        detail.addWidget(self.ocr_mode_label)
        self.ocr_mode = QComboBox()
        self.ocr_mode.setObjectName("ocrModeCombo")
        self.ocr_mode.setAccessibleName("识别档位")
        self.ocr_mode.addItems(OCR_MODES)
        self.ocr_mode.currentIndexChanged.connect(self.change_options)
        detail.addWidget(self.ocr_mode)
        self.info = label("", "muted")
        self.info.setWordWrap(True)
        detail.addWidget(self.info)
        self.tool_actions = {}
        for key, name in TOOL_FIELDS.items():
            action = button(f"设置 {name}", f"set_{key}")
            action.clicked.connect(lambda checked=False, field=key: self.edit_tools(field))
            self.tool_actions[key] = action
            detail.addWidget(action)
        self.change_output_button = button("更改保存位置", "changeOutputButton", "folder")
        self.change_output_button.clicked.connect(self.choose_output)
        detail.addWidget(self.change_output_button)
        self.result_name = label("")
        self.result_name.setWordWrap(True)
        detail.addWidget(self.result_name)
        result_actions = QHBoxLayout()
        result_actions.setSpacing(8)
        self.open_result = button("打开结果", "openResult", "open")
        self.open_result.clicked.connect(self.open_selected_result)
        result_actions.addWidget(self.open_result)
        self.open_folder = button("打开所在文件夹", "openFolder", "folder")
        self.open_folder.clicked.connect(self.open_selected_folder)
        result_actions.addWidget(self.open_folder)
        detail.addLayout(result_actions)
        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.cancel_button = button("取消所选任务", "cancelButton")
        self.cancel_button.clicked.connect(self.cancel_selected)
        actions.addWidget(self.cancel_button)
        self.retry_button = button("重试", "retryButton")
        self.retry_button.clicked.connect(self.retry_selected)
        actions.addWidget(self.retry_button)
        detail.addLayout(actions)
        detail.addStretch()
        line = QFrame()
        line.setFrameShape(QFrame.Shape.HLine)
        line.setObjectName("rules")
        right.addWidget(line)
        right.addWidget(label("输出目录", "section"))
        self.path_text = QLineEdit()
        self.path_text.setObjectName("outputPath")
        self.path_text.setAccessibleName("输出目录路径")
        self.path_text.setReadOnly(True)
        self.path_text.setPlaceholderText("尚未选择输出目录")
        self.show_output_path()
        right.addWidget(self.path_text)
        out = button("更改目录", "outputButton", "folder")
        out.clicked.connect(self.choose_output)
        right.addWidget(out)
        self.start = button("开始转换", "startButton", "start")
        self.start.clicked.connect(self.take_primary_action)
        right.addWidget(self.start)
        focus_order = [self.start, drop, add, self.table, self.target, self.page_size, self.toc,
                       self.page_range, self.ocr_mode,
                       *self.tool_actions.values(), self.change_output_button, self.open_result, self.open_folder,
                       self.cancel_button, self.retry_button, self.log_toggle, self.cancel_current_button,
                       self.cancel_batch_button, self.path_text, out, tool_button]
        for current, following in zip(focus_order, focus_order[1:]):
            self.setTabOrder(current, following)
        self.show_selection()
        self.show_activity()
        self.start.setFocus()

    def selected_row(self):
        row = self.table.currentRow()
        return self.rows[row] if 0 <= row < len(self.rows) else None

    def choose_files(self):
        paths, _ = QFileDialog.getOpenFileNames(
            self, "添加文件", "",
            "支持的文档 (*.epub *.pdf *.md *.markdown *.mkd *.mdown *.txt *.docx);;所有文件 (*)",
        )
        self.add_paths(paths)

    def add_paths(self, paths):
        if not paths:
            return
        first = len(self.rows)
        notes = []
        for raw in paths:
            try:
                path = local_path(Path(raw))
                if not path.is_file():
                    raise JobError("请选择文件。", "unsupported")
                if self.queue.add(path) is None:
                    notes.append(f"{path.name} 已在队列中")
                else:
                    self.check_ready(self.rows[-1])
            except JobError as exc:
                notes.append(f"{Path(raw).name}：{exc}")
        self.notice.setText("\n".join(notes))
        self.refresh()
        if len(self.rows) > first:
            self.table.selectRow(first)
            if self.rows[first].status == "待选格式":
                self.target.setFocus()
            elif not self.batch and self.start.isEnabled():
                self.start.setFocus()

    def choose_output(self):
        path = QFileDialog.getExistingDirectory(self, "选择输出目录", self.output)
        if path:
            try:
                self.output = str(local_path(Path(path)))
            except JobError as exc:
                self.notice.setText(str(exc))
                return
            self.show_output_path()
            self.notice.clear()
            self.config["output_dir"] = self.output
            settings.save(self.config)
            self.show_selection()
            if self.start.isEnabled():
                self.start.setFocus()

    def show_output_path(self):
        self.path_text.setText(self.output)
        self.path_text.setToolTip(self.output)
        self.path_text.setCursorPosition(0)

    def change_target(self):
        for selection in self.table.selectionModel().selectedRows():
            row = self.rows[selection.row()]
            if row.source.suffix.lower() == ".epub" and row.status in ("待选格式", "待转换", "待就绪"):
                if not self.queue.set_route(row, self.target.currentData()):
                    self.notice.setText(f"{row.source.name} 的目标格式已经在队列中")
                else:
                    self.check_ready(row)
        self.refresh()

    def change_options(self):
        row = self.selected_row()
        if not row:
            return
        previous_range = row.page_range
        previous_mode = row.ocr_mode
        row.page_size = self.page_size.currentData()
        row.toc = self.toc.isChecked()
        row.page_range = self.page_range.text().strip()
        row.page_ranges = None
        if row.route == "R4":
            row.ocr_mode = self.ocr_mode.currentText()
        changed = row.page_range != previous_range or (
            row.route == "R4" and row.ocr_mode != previous_mode
        )
        # 已转换/失败/取消的行：改了页码或档位就放回待转换，原文件保留，
        # 可以直接再次转换同一 PDF 的另一页，不必重新导入。
        if row.route == "R4" and changed and row.status in (
            "已完成", "完成，有警告", "失败", "已取消"
        ):
            row.status = "待转换"
            row.message = ""
            row.error_kind = None
            row.final = None
            row.final_relative = None
        if row.status in ("待转换", "待就绪"):
            self.check_ready(row)
        self.refresh()

    def refresh(self):
        old = self.table.currentRow()
        selections = [index.row() for index in self.table.selectionModel().selectedRows()]
        self.table.blockSignals(True)
        self.table.setRowCount(len(self.rows))
        for index, row in enumerate(self.rows):
            status = row.status
            if status == "待选格式":
                status = "请选择输出格式"
            elif status == "待就绪":
                status = "缺少 " + "、".join(TOOL_FIELDS[key] for key in self.missing_tools(row))
            values = [row.source.name, ROUTE_NAMES.get(row.route, ""), status]
            for col, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setToolTip(str(row.source) if col == 0 else value)
                self.table.setItem(index, col, item)
        if 0 <= old < len(self.rows):
            from PySide6.QtCore import QItemSelectionModel

            flags = QItemSelectionModel.SelectionFlag
            model = self.table.selectionModel()
            model.setCurrentIndex(self.table.model().index(old, 0), flags.NoUpdate)
            for index in selections:
                if index < len(self.rows):
                    model.select(self.table.model().index(index, 0), flags.Select | flags.Rows)
        self.table.blockSignals(False)
        self.count.setText(f"{len(self.rows)} 项")
        self.show_selection()
        self.show_activity()

    def show_selection(self):
        row = self.selected_row()
        if row and row.route == "R4" and row.ocr_mode == "精修" and not self.tools.ocr_workspace:
            self.tools = self.resolve_tools()
        self.filename.setText(row.source.name if row else "尚未选择文件")
        self.filename.setToolTip(str(row.source) if row else "")
        self.target.blockSignals(True)
        self.target.setCurrentIndex(self.target.findData(row.route if row else ""))
        self.target.blockSignals(False)
        is_epub = bool(row and row.source.suffix.lower() == ".epub")
        is_r4 = bool(row and row.route == "R4")
        rerun_statuses = ("已完成", "完成，有警告", "失败", "已取消")
        editable = bool(
            row
            and (
                row.status in ("待选格式", "待转换", "待就绪")
                or (is_r4 and row.status in rerun_statuses)
            )
        )
        self.target.setVisible(is_epub)
        self.format_label.setVisible(is_epub)
        self.target.setEnabled(editable and is_epub)
        self.page_size.blockSignals(True)
        self.toc.blockSignals(True)
        self.page_size.setCurrentIndex(self.page_size.findData(row.page_size if row else "auto"))
        self.toc.setChecked(bool(row and row.toc))
        self.page_size.blockSignals(False)
        self.toc.blockSignals(False)
        self.page_size.setVisible(bool(row and row.route == "R3"))
        self.toc.setVisible(bool(row and row.route == "R2"))
        self.page_size.setEnabled(editable)
        self.toc.setEnabled(editable)
        self.page_range.blockSignals(True)
        self.page_range.setText(row.page_range if row else "")
        self.page_range.blockSignals(False)
        self.page_range.setVisible(is_r4)
        self.page_range.setEnabled(editable)
        self.page_range_label.setVisible(is_r4)
        self.ocr_mode.blockSignals(True)
        self.ocr_mode.setCurrentText(row.ocr_mode if row and row.ocr_mode in OCR_MODES else "速读")
        self.ocr_mode.blockSignals(False)
        self.ocr_mode.setVisible(is_r4)
        self.ocr_mode.setEnabled(editable)
        self.ocr_mode_label.setVisible(is_r4)
        info = row.message if row else ""
        missing = self.missing_tools(row) if row and row.status == "待就绪" else []
        if row and row.status == "失败":
            if row.error_kind == "dependency":
                if row.route == "R4" and row.ocr_mode == "精修":
                    missing = ["ocr_workspace"]
                elif row.route == "R4":
                    missing = ["ocr_model_dir"]
                elif row.route in ("R3", "R5"):
                    missing = ["edge_path" if row.route == "R3" else "pandoc_path"]
                else:
                    info += "\n请在工具设置中核对缺少的程序，再重试。"
            elif row.error_kind in ("input", "unsupported", "ocr", "pdf_page"):
                info += "\n请检查源文件后再重试。"
        self.info.setText(info)
        self.info.setToolTip(info)
        self.change_output_button.setVisible(bool(row and row.status == "失败" and row.error_kind == "output_directory"))
        for key, action in self.tool_actions.items():
            action.setVisible(key in missing)
        has_result = bool(row and row.final)
        self.result_name.setText(str(row.final_relative) if has_result else "")
        self.result_name.setToolTip(str(row.final) if has_result else "")
        self.result_name.setVisible(has_result)
        self.open_result.setVisible(has_result)
        self.open_folder.setVisible(has_result)
        self.cancel_button.setVisible(bool(row and row.status in ("待选格式", "待就绪", "待转换", "排队中")))
        self.retry_button.setVisible(bool(row and row.status in ("失败", "已取消")))
        self.retry_button.setEnabled(not self.batch)
        ready = len(self.ready_rows())
        if self.batch:
            text, glyph, enabled = "转换中", "start", False
        elif not self.rows:
            text, glyph, enabled = "添加文件", "add", True
        elif not ready:
            text, glyph, enabled = "没有可转换的任务", "start", False
        elif not self.output:
            text, glyph, enabled = "选择保存位置", "folder", True
        else:
            text, glyph, enabled = f"开始转换（{ready} 项）", "start", True
        if self.start.text() != text:
            self.start.setText(text)
            self.start.setIcon(icon(glyph, enabled))
        self.start.setEnabled(enabled)

    def ready_rows(self):
        return [row for row in self.rows if row.status == "待转换"]

    def take_primary_action(self):
        if self.batch:
            return
        if not self.rows:
            self.choose_files()
        elif self.ready_rows():
            if self.output:
                self.start_conversion()
            else:
                self.choose_output()

    def missing_tools(self, row):
        missing = []
        if row.route in ("R2", "R5") and not self.tools.pandoc:
            missing.append("pandoc_path")
        if row.route == "R2" and not self.tools.xelatex:
            missing.append("xelatex_path")
        if row.route == "R3" and not self.tools.edge:
            missing.append("edge_path")
        if row.route == "R4" and row.ocr_mode == "精修":
            if not (self.tools.ocr_workspace and Path(self.tools.ocr_workspace).is_dir()):
                missing.append("ocr_workspace")
        return missing

    def check_ready(self, row):
        if row.route == "R4" and row.ocr_mode == "精修" and not self.tools.ocr_workspace:
            self.tools = self.resolve_tools()
        if row.route and row.status in ("待转换", "待就绪"):
            missing = self.missing_tools(row)
            row.status = "待就绪" if missing else "待转换"
            row.message = "缺少 " + "、".join(TOOL_FIELDS[key] for key in missing) + "。请设置对应程序。" if missing else ""

    def resolve_tools(self):
        from md2pdf.core import _find_program, _pandoc_candidates, _xelatex_candidates
        from epub2pdf.core.renderer import find_msedge

        def find(path, program, candidates):
            if path:
                candidate = Path(path).expanduser()
                return candidate if candidate.is_file() else None
            return _find_program(program, None, candidates)

        pandoc = find(self.config["pandoc_path"], "pandoc", [*_pandoc_candidates(), Path(r"F:\conda\Scripts\pandoc.exe")])
        xelatex = find(self.config["xelatex_path"], "xelatex", _xelatex_candidates())
        if xelatex is None and not self.config["xelatex_path"]:
            xelatex = find("", "xelatex", [Path(r"D:\texlive\texlive\2024\bin\windows\xelatex.exe")])
        edge = self.config["edge_path"] or find_msedge()
        edge = Path(edge) if edge and Path(edge).is_file() else None
        raw_models = self.config["ocr_model_dir"]
        if raw_models:
            model_dir = Path(raw_models)
        else:
            model_dir = default_model_dir()
        workspace = find_ocr_workspace(self.config.get("ocr_workspace", ""))
        return ResolvedTools(pandoc=pandoc, xelatex=xelatex, edge=edge, ocr_model_dir=model_dir,
                             ocr_workspace=workspace)

    def edit_tools(self, focus_field=None):
        dialog = QDialog(self)
        dialog.setWindowTitle("工具设置")
        dialog.resize(656, 256)
        form = QFormLayout(dialog)
        form.setContentsMargins(20, 20, 20, 20)
        form.setSpacing(12)
        fields = {}
        for key, title in (
            ("pandoc_path", "Pandoc 程序"),
            ("xelatex_path", "XeLaTeX 程序"),
            ("edge_path", "Microsoft Edge 程序"),
            ("ocr_model_dir", "OCR 模型目录"),
            ("ocr_workspace", "OCR 工作区目录"),
        ):
            field = QLineEdit(self.config[key])
            field.setObjectName(key)
            field.setPlaceholderText("留空时自动查找")
            fields[key] = field
            form.addRow(title, field)
        buttons = QDialogButtonBox()
        buttons.addButton("保存", QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.addButton("取消", QDialogButtonBox.ButtonRole.RejectRole)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        if focus_field:
            fields[focus_field].setFocus()
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.config.update({key: field.text().strip() for key, field in fields.items()})
            settings.save(self.config)
            self.tools = self.resolve_tools()
            for row in self.rows:
                self.check_ready(row)
            self.refresh()

    def retry_selected(self):
        if self.batch:
            return
        row = self.selected_row()
        if row and row.status in ("失败", "已取消"):
            if self.queue.set_route(row, row.route):
                self.check_ready(row)
            else:
                self.notice.setText(f"{row.source.name} 已有同方向任务")
            self.refresh()

    def cancel_selected(self):
        row = self.selected_row()
        if row and row.status in ("待选格式", "待就绪", "待转换", "排队中"):
            row.status = "已取消"
            row.message = "未开始转换"
            self.refresh()

    def cancel_current(self):
        row = self.active
        if row and row.status == "转换中":
            row.status = "正在取消"
            row.message = "正在等待工作进程退出"
            self.worker.cancel()
            self.refresh()

    def cancel_batch(self):
        batch = self.batch
        if not batch:
            return
        answer = QMessageBox.question(self, "取消本批次", "停止当前转换，并取消本批次尚未开始的任务？")
        if answer != QMessageBox.StandardButton.Yes or self.batch is not batch:
            return
        for row in batch:
            if row.status == "排队中":
                row.status = "已取消"
                row.message = "未开始转换"
        self.cancel_current()
        self.refresh()

    def open_selected_result(self):
        row = self.selected_row()
        if row and row.final:
            self.notice.setText("" if open_file(str(row.final)) else "无法打开结果文件。请检查文件是否还在。")

    def open_selected_folder(self):
        row = self.selected_row()
        if row and row.final:
            self.notice.setText("" if open_directory(str(row.final.parent)) else "无法打开结果所在文件夹。")

    def resolve_row_page_range(self, row):
        text = row.page_range.strip()
        if not text:
            return None
        ranges = parse_page_range(text)
        import pymupdf

        try:
            with pymupdf.open(row.source) as document:
                count = document.page_count
        except (RuntimeError, ValueError) as exc:
            raise ValueError("无法读取 PDF 页数，请检查文件后重试。") from exc
        return resolve_page_ranges(ranges, count)

    def start_conversion(self):
        if self.batch or not self.output:
            return
        self.change_options()
        for row in self.rows:
            self.check_ready(row)
        invalid = False
        for row in self.ready_rows():
            if row.route != "R4":
                continue
            try:
                row.page_ranges = self.resolve_row_page_range(row)
            except ValueError as exc:
                row.page_ranges = None
                row.message = str(exc)
                invalid = True
        if invalid:
            self.refresh()
            return
        self.batch = self.ready_rows()
        if not self.batch:
            self.refresh()
            return
        self.batch_summary.hide()
        self.batch_output = self.output
        self.batch_tools = self.tools
        for row in self.batch:
            row.status = "排队中"
        self.start_next()

    def start_next(self):
        if self.closing:
            self.close()
            return
        row = next((r for r in self.batch if r.status == "排队中"), None)
        if row is None:
            if self.batch:
                states = [item.status for item in self.batch]
                warnings = states.count("完成，有警告")
                pending = sum(item.status in ("待转换", "待就绪", "待选格式") for item in self.rows)
                self.batch_summary.setText(
                    f"本批次：成功 {states.count('已完成') + warnings}（{warnings} 项有警告） · "
                    f"失败 {states.count('失败')} · 取消 {states.count('已取消')} · 待处理 {pending}"
                )
                self.batch = []
                self.batch_summary.show()
            self.refresh()
            return
        self.active = row
        try:
            try:
                self.output_for_job = local_path(Path(self.batch_output))
            except JobError as exc:
                raise JobError(str(exc), "output_directory") from exc
            self.stage = make_stage(self.output_for_job)
            row.status = "转换中"
            row.message = "正在启动工作进程"
            self.refresh()
            self.log_view.clear()
            self.log_view.setVisible(False)
            self.log_toggle.setText("显示日志")
            self.worker.start(JobRequest(row.source, row.route, self.stage, row.toc, row.page_size,
                                         row.page_ranges, row.ocr_mode), self.batch_tools)
        except Exception as exc:
            self.on_stopped(None, exc, False)

    def show_activity(self):
        row = self.active
        self.log_toggle.setVisible(bool(self.batch) or self.log_view.blockCount() > 1)
        self.cancel_current_button.setVisible(bool(self.batch))
        self.cancel_current_button.setEnabled(bool(row and row.status == "转换中"))
        self.cancel_batch_button.setVisible(bool(self.batch))
        self.cancel_batch_button.setEnabled(bool(self.batch and (self.cancel_current_button.isEnabled() or
                                                                  any(item.status == "排队中" for item in self.batch))))
        self.activity_title.setVisible(row is not None)
        self.activity_stage.setVisible(row is not None)
        self.progress.setVisible(bool(row and row.status == "转换中" and row.percent is not None))
        if row:
            title = f"正在转换第 {self.batch.index(row) + 1}/{len(self.batch)} 项 · {row.source.name}"
            stage = row.message if row.status in ("转换中", "正在取消") else "正在收尾"
            for widget, text in ((self.activity_title, title), (self.activity_stage, stage)):
                widget.setText(widget.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, widget.width()))
                widget.setToolTip(text)
            if row.percent is not None:
                self.progress.setValue(row.percent)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.show_activity()

    def on_log(self, text):
        self.log_view.appendPlainText(text)

    def toggle_log(self):
        visible = not self.log_view.isVisible()
        self.log_view.setVisible(visible)
        self.log_toggle.setText("隐藏日志" if visible else "显示日志")
        if visible:
            bar = self.log_view.verticalScrollBar()
            bar.setValue(bar.maximum())
            self.log_view.setFocus()

    def on_progress(self, message, percent):
        if self.active and self.active.status == "转换中":
            self.active.message = message
            self.active.percent = percent
            self.show_activity()
        if self.selected_row() is self.active:
            self.show_selection()

    def on_stopped(self, result, error, cancelled):
        row = self.active
        if cancelled:
            row.status = "已取消"
            row.message = "此任务已停止"
        elif error is None:
            try:
                row.final = publish_result(self.output_for_job, self.stage,
                                           row.source.stem + page_range_suffix(row.page_ranges), result)
                row.final_relative = row.final.relative_to(self.output_for_job)
                row.status = "完成，有警告" if result.warnings else "已完成"
                row.message = "\n".join(result.warnings)
            except JobError as exc:
                error = exc
        if error:
            row.status = "失败"
            row.message = str(error)
            if isinstance(error, JobError):
                row.error_kind = error.kind
                row.error_page = error.page
        self.show_activity()
        self.clean_stage(row)

    def clean_stage(self, row, attempts=10):
        if self.stage:
            # Edge profiles can contain paths longer than MAX_PATH and Brief Windows file locks.
            try:
                shutil.rmtree("\\\\?\\" + str(self.stage))
            except FileNotFoundError:
                pass
            except OSError as exc:
                if attempts > 1 and exc.winerror in (5, 32, 33, 145):
                    QTimer.singleShot(200, lambda: self.clean_stage(row, attempts - 1))
                    return
                if row.status == "已完成":
                    row.status = "完成，有警告"
                row.message += f"\n无法清理任务暂存目录：{self.stage}。{exc.strerror}"
        self.stage = None
        self.active = None
        row.percent = None
        self.refresh()
        QTimer.singleShot(0, self.start_next)

    def closeEvent(self, event):
        if not self.closing and any(r.status in UNFINISHED for r in self.rows):
            confirmation = QMessageBox.question(self, "退出", "取消未完成的任务并退出？")
            if confirmation != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
            self.closing = True
        if self.active:
            event.ignore()
            self.worker.cancel()
            return
        event.accept()
