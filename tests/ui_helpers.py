"""Вспомогательные действия с окнами DocHelper."""
from pathlib import Path
from time import monotonic, sleep
from PySide6.QtWidgets import QApplication
from PySide6.QtGui import QDragEnterEvent, QDropEvent
from PySide6.QtCore import QMimeData, QUrl, QPoint, Qt

ROOT = Path(__file__).resolve().parents[1]


def wait(window):
    until = monotonic()+180
    while window.job is not None:
        QApplication.processEvents()
        sleep(0.04)
        if monotonic()>until:
            raise TimeoutError("Задача не завершилась")
    QApplication.processEvents()


def drop(zone, paths):
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(p)) for p in paths])
    args = (QPoint(10,10),Qt.CopyAction,mime,Qt.LeftButton,Qt.NoModifier)
    for cls in (QDragEnterEvent,QDropEvent):
        event=cls(*args)
        QApplication.sendEvent(zone,event)
        assert event.isAccepted(),cls


