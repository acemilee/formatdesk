"""Queue-first desktop window."""

import os
import shutil
from pathlib import Path

from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QFrame, QHeaderView, QHBoxLayout, QLabel, QLineEdit,
    QMainWindow, QMessageBox, QProgressBar, QPushButton, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget, QComboBox,
)

from formatdesk import settings
from formatdesk.pdf_markdown import default_model_dir
from formatdesk.process import WorkerProcess
from formatdesk.resources import local_path
from formatdesk.tasks import JobError, JobRequest, Queue, ROUTE_NAMES, ResolvedTools, UNFINISHED, make_stage, publish_result
from formatdesk.ui.drop_zone import DropZone
from formatdesk.ui.shell import open_directory
from formatdesk.ui.style import STYLE, icon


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
        tool_button.clicked.connect(self.edit_tools)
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
        self.table.setColumnWidth(2, 112)
        self.table.itemSelectionChanged.connect(self.show_selection)
        left.addWidget(self.table, 1)
        self.notice = label("添加文件后选择目标格式", "muted")
        self.notice.setWordWrap(True)
        left.addWidget(self.notice)

        panel = QWidget()
        panel.setFixedWidth(280)
        right = QVBoxLayout(panel)
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(12)
        body.addWidget(panel)
        right.addWidget(label("所选任务", "section"))
        self.filename = label("尚未选择文件")
        self.filename.setWordWrap(True)
        right.addWidget(self.filename)
        self.format_label = label("输出格式", "muted")
        right.addWidget(self.format_label)
        self.target = QComboBox()
        self.target.setObjectName("targetCombo")
        self.target.addItem("请选择格式", "")
        self.target.addItem("Markdown", "R1")
        self.target.addItem("PDF", "R3")
        self.target.currentIndexChanged.connect(self.change_target)
        right.addWidget(self.target)
        self.page_size = QComboBox()
        self.page_size.setObjectName("pageSizeCombo")
        self.page_size.addItem("自动（按封面比例）", "auto")
        self.page_size.addItem("A4", "a4")
        self.page_size.currentIndexChanged.connect(self.change_options)
        right.addWidget(self.page_size)
        self.toc = QCheckBox("生成目录")
        self.toc.setObjectName("tocCheck")
        self.toc.toggled.connect(self.change_options)
        right.addWidget(self.toc)
        self.info = label("", "muted")
        self.info.setWordWrap(True)
        right.addWidget(self.info)
        self.progress = QProgressBar()
        self.progress.hide()
        right.addWidget(self.progress)
        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.open_result = button("打开结果目录", "openResult", "open")
        self.open_result.clicked.connect(self.open_selected_result)
        actions.addWidget(self.open_result)
        self.cancel_button = button("取消任务", "cancelButton")
        self.cancel_button.clicked.connect(self.cancel_selected)
        actions.addWidget(self.cancel_button)
        self.retry_button = button("重试", "retryButton")
        self.retry_button.clicked.connect(self.retry_selected)
        actions.addWidget(self.retry_button)
        right.addLayout(actions)
        right.addStretch()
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
        self.start.clicked.connect(self.start_conversion)
        right.addWidget(self.start)
        self.show_selection()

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
        self.notice.setText("\n".join(notes) if notes else "请在右侧确认输出格式")
        self.refresh()
        if len(self.rows) > first:
            self.table.selectRow(first)

    def choose_output(self):
        path = QFileDialog.getExistingDirectory(self, "选择输出目录", self.output)
        if path:
            try:
                self.output = str(local_path(Path(path)))
            except JobError as exc:
                self.notice.setText(str(exc))
                return
            self.show_output_path()
            self.config["output_dir"] = self.output
            settings.save(self.config)
            self.show_selection()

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
        if row:
            row.page_size = self.page_size.currentData()
            row.toc = self.toc.isChecked()

    def refresh(self):
        old = self.table.currentRow()
        selections = [index.row() for index in self.table.selectionModel().selectedRows()]
        self.table.blockSignals(True)
        self.table.setRowCount(len(self.rows))
        for index, row in enumerate(self.rows):
            values = [row.source.name, ROUTE_NAMES.get(row.route, "待选格式"), row.status]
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

    def show_selection(self):
        row = self.selected_row()
        self.filename.setText(row.source.name if row else "尚未选择文件")
        self.filename.setToolTip(str(row.source) if row else "")
        self.target.blockSignals(True)
        self.target.setCurrentIndex(self.target.findData(row.route if row else ""))
        self.target.blockSignals(False)
        editable = bool(row and row.status in ("待选格式", "待转换", "待就绪"))
        is_epub = bool(row and row.source.suffix.lower() == ".epub")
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
        self.info.setText(row.message if row else "")
        self.open_result.setVisible(bool(row and row.final))
        self.open_result.setEnabled(bool(row and row.final))
        self.cancel_button.setVisible(bool(row and row.status in UNFINISHED))
        self.cancel_button.setEnabled(bool(row and row.status != "正在取消"))
        self.retry_button.setVisible(bool(row and row.status in ("失败", "已取消")))
        self.progress.setVisible(bool(row is not None and row is self.active and row.percent is not None))
        if row and row.percent is not None:
            self.progress.setValue(row.percent)
        self.start.setEnabled(bool(self.output and not self.active and any(r.status == "待转换" for r in self.rows)))

    def check_ready(self, row):
        if row.route and row.status in ("待转换", "待就绪"):
            missing = []
            if row.route in ("R2", "R5") and not self.tools.pandoc:
                missing.append("Pandoc")
            if row.route == "R2" and not self.tools.xelatex:
                missing.append("XeLaTeX")
            if row.route == "R3" and not self.tools.edge:
                missing.append("Microsoft Edge")
            row.status = "待就绪" if missing else "待转换"
            row.message = "缺少 " + "、".join(missing) + "。请打开工具设置。" if missing else ""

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
        return ResolvedTools(pandoc=pandoc, xelatex=xelatex, edge=edge, ocr_model_dir=model_dir)

    def edit_tools(self):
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
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.config.update({key: field.text().strip() for key, field in fields.items()})
            settings.save(self.config)
            self.tools = self.resolve_tools()
            for row in self.rows:
                self.check_ready(row)
            self.refresh()

    def retry_selected(self):
        row = self.selected_row()
        if row and row.status in ("失败", "已取消"):
            if self.queue.set_route(row, row.route):
                self.check_ready(row)
            else:
                self.notice.setText(f"{row.source.name} 已有同方向任务")
            self.refresh()

    def cancel_selected(self):
        row = self.selected_row()
        if row is None:
            return
        if row is self.active:
            row.status = "正在取消"
            row.message = "正在等待工作进程退出"
            self.worker.cancel()
        elif row.status in UNFINISHED:
            row.status = "已取消"
            row.message = "未开始转换"
        self.refresh()

    def open_selected_result(self):
        row = self.selected_row()
        if row and row.final and not open_directory(str(row.final.parent)):
            self.notice.setText("找不到结果目录")

    def start_conversion(self):
        if self.active:
            return
        for row in self.rows:
            self.check_ready(row)
        self.batch = [row for row in self.rows if row.status == "待转换"]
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
            self.refresh()
            return
        self.active = row
        try:
            self.output_for_job = local_path(Path(self.batch_output))
            self.stage = make_stage(self.output_for_job)
            row.status = "转换中"
            row.message = "正在启动工作进程"
            self.refresh()
            self.worker.start(JobRequest(row.source, row.route, self.stage, row.toc, row.page_size), self.batch_tools)
        except Exception as exc:
            self.on_stopped(None, exc, False)

    def on_progress(self, message, percent):
        if self.active and self.active.status == "转换中":
            self.active.message = message
            self.active.percent = percent
        if self.selected_row() is self.active:
            self.show_selection()

    def on_stopped(self, result, error, cancelled):
        row = self.active
        if cancelled:
            row.status = "已取消"
            row.message = "此任务已停止"
        elif error is None:
            try:
                row.final = publish_result(self.output_for_job, self.stage, row.source.stem, result)
                row.status = "完成，有警告" if result.warnings else "已完成"
                row.message = "\n".join(result.warnings) or row.final.name
            except JobError as exc:
                error = exc
        if error:
            row.status = "失败"
            row.message = str(error)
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
        self.progress.hide()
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
