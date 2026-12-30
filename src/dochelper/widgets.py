"""Небольшие элементы интерфейса и общая палитра."""
from pathlib import Path
from PySide6.QtCore import Qt, Signal, QSize, QByteArray
from PySide6.QtGui import QIcon
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtGui import QPainter, QPixmap
from PySide6.QtWidgets import (QApplication, QFrame, QHBoxLayout, QLabel, QPushButton,
    QVBoxLayout, QComboBox, QSpinBox, QScrollArea)
from . import ASSETS


def theme():
    return (ASSETS / "style.qss").read_text(encoding="utf-8").replace("@assets",ASSETS.as_posix())


ICONS = {
    "reports": "M5 3h14q2 0 2 2v14q0 2-2 2H5q-2 0-2-2V5q0-2 2-2 M8 16v-3m4 3V7m4 9v-6",
    "doc": "M6 2h8l6 6v12a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2zm8 0v6h6M8 12h8m-8 4h6",
    "sheet": "M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z M14 2v6h6 M8 12h8v6H8z M8 15h8 M12 12v6",
    "upload": "M4 15v4a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-4 M12 16V4 M7 9l5-5 5 5",
    "back": "M20 12H4m6-6-6 6 6 6",
    "clock": "M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0 M12 7v5l3 2",
    "check": "M5 12l4 4L19 6",
    "folder": "M3 17V6a2 2 0 0 1 2-2h5l2 3h7a2 2 0 0 1 2 2v1 M3 18l3-7h16l-3 8a2 2 0 0 1-2 1H5a2 2 0 0 1-2-2Z",
}


def icon(key, color="#405bd0", size=20):
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
           f'stroke="{color}" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">'
           f'<path d="{ICONS[key]}"/></svg>')
    image = QPixmap(size*2, size*2)
    image.fill(Qt.transparent)
    with QPainter(image) as painter:
        QSvgRenderer(QByteArray(svg.encode())).render(painter)
    image.setDevicePixelRatio(2)
    return QIcon(image)


def box(parent=None, horizontal=False, pad=0, gap=10):
    layout = QHBoxLayout(parent) if horizontal else QVBoxLayout(parent)
    layout.setContentsMargins(pad, pad, pad, pad)
    layout.setSpacing(gap)
    return layout


def row(layout, gap=10):
    line = box(horizontal=True, gap=gap)
    layout.addLayout(line)
    return line


def panel(layout, weight=0, pad=20, gap=12):
    frame = QFrame()
    frame.setObjectName("panel")
    layout.addWidget(frame, weight)
    return box(frame, pad=pad, gap=gap)


def label(layout, text, kind="", wrap=False, weight=0):
    item = QLabel()
    item.setTextFormat(Qt.PlainText)
    item.setText(text)
    item.setObjectName(kind)
    item.setWordWrap(wrap)
    layout.addWidget(item, weight)
    return item


def button(layout, text, action, kind="", image=None, weight=0):
    b = QPushButton(text)
    b.setObjectName(kind)
    b.setCursor(Qt.PointingHandCursor)
    if image:
        b.setIcon(icon(image))
        b.setIconSize(QSize(19,19))
    if kind in {"tab","nav","segment"}:
        b.setCheckable(True)
    b.clicked.connect(lambda: action())
    layout.addWidget(b, weight)
    return b


class Drop(QFrame):
    files = Signal(list)

    def __init__(self):
        super().__init__()
        self.setAcceptDrops(True)
        self.setObjectName("drop")

    def highlight(self, state):
        self.setProperty("hovering", state)
        self.style().unpolish(self)
        self.style().polish(self)
        self.update()

    def dragEnterEvent(self, e):
        valid = e.mimeData().hasUrls() and all(u.isLocalFile() for u in e.mimeData().urls())
        if valid:
            self.highlight(True)
            e.acceptProposedAction()

    def dragLeaveEvent(self, e):
        self.highlight(False)

    def dropEvent(self, e):
        self.highlight(False)
        e.setDropAction(Qt.CopyAction)
        self.files.emit([Path(u.toLocalFile()) for u in e.mimeData().urls()])
        e.accept()

