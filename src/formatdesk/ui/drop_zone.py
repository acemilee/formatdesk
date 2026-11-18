"""File drop surface adapted from EPUB2PDF."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QDragEnterEvent, QDropEvent
from PySide6.QtWidgets import (
    QFrame,
    QLabel,
    QSizePolicy,
    QVBoxLayout,
)


class DropZone(QFrame):
    """A bordered frame that accepts drag-and-drop local files.

    Emits ``files_dropped(list[str])`` with the accepted file paths.
    """

    files_dropped = Signal(list)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAcceptDrops(True)
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self.setObjectName("DropZone")
        self.setMinimumHeight(100)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._hover = False

        self.title = QLabel("将文件拖到这里")
        self.title.setAlignment(Qt.AlignmentFlag.AlignLeft)
        font = self.title.font()
        font.setPointSize(13)
        font.setBold(True)
        self.title.setFont(font)

        self.subtitle = QLabel("EPUB、PDF、Markdown、Word · 可批量添加")
        self.subtitle.setAlignment(Qt.AlignmentFlag.AlignLeft)
        self.subtitle.setProperty("role", "muted")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(4)
        layout.addStretch(1)
        layout.addWidget(self.title)
        layout.addWidget(self.subtitle)
        layout.addStretch(1)

        self._apply_style()

    # ---------- Drag & drop ----------

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls() and any(
            u.isLocalFile()
            for u in event.mimeData().urls()
        ):
            event.acceptProposedAction()
            self._set_hover(True)
        else:
            event.ignore()

    def dragLeaveEvent(self, event) -> None:
        self._set_hover(False)
        event.accept()

    def dropEvent(self, event: QDropEvent) -> None:
        self._set_hover(False)
        paths = [
            u.toLocalFile()
            for u in event.mimeData().urls()
            if u.isLocalFile()
        ]
        if paths:
            self.files_dropped.emit(paths)
            event.acceptProposedAction()
        else:
            event.ignore()

    # ---------- Style ----------

    def _set_hover(self, hover: bool) -> None:
        self._hover = hover
        self._apply_style()

    def _apply_style(self) -> None:
        if self._hover:
            border = "#4b4d4e"
            bg = "#e4e5e6"
        else:
            border = "#a5a7a8"
            bg = "#f3f4f4"
        self.setStyleSheet(
            f"#DropZone {{ border: 2px dashed {border}; "
            f"background: {bg}; }}"
        )
