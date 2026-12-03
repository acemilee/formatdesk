"""Quiet neutral controls and one set of line icons for application actions."""

from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap


STYLE = """
QMainWindow, QDialog, QWidget#desk { background: #f3f4f4; color: #191a1b; }
QLabel { color: #191a1b; }
QLabel[role="muted"] { color: #53595b; }
QLabel[role="error"] { color: #852c2b; }
QLabel#heading { font-size: 22px; font-weight: 600; }
QLabel[role="section"] { font-weight: 600; font-size: 14px; }
QFrame#rules { color: #d0d2d2; }
QPushButton { background: #fff; color: #191a1b; border: 1px solid #bfc2c3;
              border-radius: 0px; min-height: 34px; padding: 0px 12px; }
QPushButton:hover { background: #e7e9e9; }
QPushButton:focus, QComboBox:focus, QLineEdit:focus { border: 2px solid #4c5256; }
QPushButton:disabled { background: #e9ebeb; color: #606365; }
QPushButton#startButton:enabled { background: #24292c; border-color: #24292c; color: #fff; font-weight: 600; }
QPushButton#startButton:hover:enabled { background: #404749; }
QPushButton#startButton:focus:enabled { border: 2px solid #75848a; }
QTableWidget { background: #fff; alternate-background-color: #f8f9f9; color: #191a1b;
               border: 1px solid #c8caca; gridline-color: #e5e6e6; selection-background-color: #dce3e4;
               selection-color: #131718; }
QTableWidget::item { padding: 4px 8px; border-bottom: 1px solid #edeeee; }
QTableWidget::item:focus { border-bottom: 2px solid #525c60; }
QHeaderView::section { background: #e9eaea; color: #242829; padding: 8px;
                       border: none; border-bottom: 1px solid #c8caca; font-weight: 600; }
QLineEdit, QComboBox { background: #fff; color: #191a1b; border: 1px solid #bfc2c3;
                       border-radius: 0px; min-height: 32px; padding: 0px 8px; }
QComboBox QAbstractItemView { background: #fff; color: #191a1b; border: 1px solid #bfc2c3;
                              selection-background-color: #dce3e4; selection-color: #131718; }
QLineEdit#outputPath { background: transparent; color: #53595b; }
QProgressBar { border: 1px solid #b7bcbc; border-radius: 0px; background: #f3f4f4;
                color: #191a1b; min-height: 16px; text-align: center; }
QProgressBar::chunk { background: #bac6c8; }
"""

ICONS = {
    "add": [(8, 3), (8, 13), None, (3, 8), (13, 8)],
    "folder": [(2, 4), (6, 4), (8, 6), (14, 6), (14, 12), (2, 12), (2, 4)],
    "start": [(5, 3), (13, 8), (5, 13), (5, 3)],
    "open": [(3, 6), (3, 13), (10, 13), None, (7, 9), (13, 3), (8, 3), None, (13, 3), (13, 8)],
}


def icon(name: str, light: bool = False) -> QIcon:
    canvas = QPixmap(32, 32)
    canvas.fill(QColor(0, 0, 0, 0))
    painter = QPainter(canvas)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.scale(2, 2)
    painter.setPen(QPen(QColor("#ffffff" if light else "#353a3c"), 1.25))
    path = QPainterPath()
    move = True
    for point in ICONS[name]:
        if point is None:
            move = True
        elif move:
            path.moveTo(*point)
            move = False
        else:
            path.lineTo(*point)
    painter.drawPath(path)
    painter.end()
    result = QIcon(canvas)
    return result
