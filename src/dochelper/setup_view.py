"""Первый запуск EXE. Рабочее окно открывается только из установленной копии."""
from pathlib import Path
import sys

from PySide6.QtCore import Qt, QStandardPaths
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

from . import ASSETS, NAME, __version__, installer
from .appearance import Switch
from .loading import Meter
from .shell import Job
from .widgets import box, row, panel, label, button, icon, theme


class SetupDialog(QDialog):
    def __init__(self, home):
        super().__init__()
        self.home = home
        self.job = None
        self.setObjectName("setup")
        self.setWindowTitle("Установка " + NAME)
        self.setWindowIcon(QIcon(str(ASSETS/"app.svg")))
        dark = QApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark
        self.setProperty("dark", dark)
        if dark:
            self.setStyleSheet(theme() + "\n" + (ASSETS/"dark.qss").read_text(encoding="utf-8"))
        self.setFixedWidth(550)
        body = box(self, pad=28, gap=17)
        header = row(body, 15)
        label(header, "").setPixmap(self.windowIcon().pixmap(62, 62))
        text = box(gap=1)
        header.addLayout(text, 1)
        self.title = label(text, f"Установить {NAME}?", "title")
        label(text, f"Версия {__version__}   ·   Windows x64", "sub")
        label(body, f"Для работы с документами установите {NAME} в свой профиль Windows. "
                    "Программа откроется сразу после установки.", "", True)
        options = panel(body, pad=12)
        self.desktop = Switch(options, "Создать ярлык на рабочем столе", True, lambda _: None)
        self.loading = Meter()
        options.addWidget(self.loading)
        note = row(body, 9)
        label(note, "").setPixmap(icon("shield", "#59cda4" if dark else "#12815c").pixmap(20, 20))
        label(note, "Работа с файлами происходит исключительно на вашем компьютере.", "sub", True, 1)
        footer = row(body)
        footer.addStretch()
        self.cancel = button(footer, "Выйти", self.reject, "link")
        self.action = button(footer, "Установить и открыть", self.start, "primary")
        self.action.setDefault(True)
        self.action.setFocus()

    def start(self):
        if self.job:
            return
        desktop = Path(QStandardPaths.writableLocation(QStandardPaths.DesktopLocation)) if self.desktop.isChecked() else None
        self.title.setText("Установка " + NAME)
        self.desktop.hide()
        self.cancel.hide()
        self.action.setEnabled(False)
        self.action.setText("Установка…")
        state = self.loading.begin("Подготовка установки…")
        self.job = Job(lambda: state.track(lambda: installer.install(self.home, Path(sys.executable), desktop)))
        self.job.finished.connect(self.finished_install)
        self.job.start()

    def finished_install(self):
        job, self.job = self.job, None
        error = job.error
        if not error:
            try:
                installer.launch(job.value)
                self.accept()
                return
            except OSError as exc:
                error = str(exc)
        self.loading.hide()
        self.desktop.show()
        self.cancel.show()
        self.action.setEnabled(True)
        self.action.setText("Повторить")
        QMessageBox.warning(self, NAME, "Не удалось завершить установку.\n" + error)

    def reject(self):
        if not self.job:
            super().reject()


def start_installed(home):
    target = home / installer.NAME
    if not target.is_file():
        SetupDialog(home).exec()
        return 0
    try:
        installer.launch(target)
        return 0
    except OSError as exc:
        QMessageBox.warning(None, NAME, f"Не удалось открыть установленную программу.\n{exc}")
        return 1
