"""Первый запуск EXE. Рабочее окно открывается только из установленной копии."""
from pathlib import Path
import sys

from PySide6.QtCore import Qt, QSettings, QStandardPaths
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

from . import ASSETS, NAME, __version__, installer, migration, uninstall, windows_registration
from .appearance import Switch
from .loading import Meter
from .shell import Job
from .widgets import box, row, panel, label, button, icon, theme


class ProfileDialog(QDialog):
    def __init__(self, home, operation, question, description):
        super().__init__()
        self.home = home
        self.job = None
        self.setObjectName("setup")
        self.setWindowTitle(operation + " " + NAME)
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
        self.title = label(text, question, "title")
        label(text, f"Версия {__version__}   ·   Windows x64", "sub")
        self.description = label(body, description, "", True)
        self.options = panel(body, pad=12)
        self.loading = Meter()
        self.options.addWidget(self.loading)
        note = row(body, 9)
        label(note, "").setPixmap(icon("shield", "#59cda4" if dark else "#12815c").pixmap(20, 20))
        self.note = label(note, "", "sub", True, 1)
        self.footer = row(body)
        self.footer.addStretch()

    def reject(self):
        if not self.job:
            super().reject()


class SetupDialog(ProfileDialog):
    def __init__(self, home):
        super().__init__(home, "Установка", f"Установить {NAME}?",
                         f"Для работы с документами установите {NAME} в свой профиль Windows. "
                         "Программа откроется сразу после установки.")
        self.transfer = migration.previous(home).is_file()
        if self.transfer:
            self.description.setText("Закройте прежнюю Docami. Новая версия установится в отдельную папку "
                                     "и обновит ярлыки Docami. Прежняя копия останется на диске.")
            self.option = Switch(self.options, "Перенести настройки Docami", True, lambda _: None)
        else:
            self.option = Switch(self.options, "Создать ярлык на рабочем столе", True, lambda _: None)
        self.note.setText("Работа с файлами происходит исключительно на вашем компьютере.")
        self.cancel = button(self.footer, "Выйти", self.reject, "link")
        self.action = button(self.footer, "Установить и открыть", self.start, "primary")
        self.action.setDefault(True)
        self.action.setFocus()

    def start(self):
        if self.job:
            return
        checked = self.option.isChecked()
        source = Path(sys.executable)
        if self.transfer:
            work = lambda: migration.install_manual(self.home, source, checked)
        else:
            desktop = Path(QStandardPaths.writableLocation(QStandardPaths.DesktopLocation)) if checked else None
            work = lambda: installer.install(self.home, source, desktop)
        self.title.setText("Установка " + NAME)
        self.option.hide()
        self.cancel.hide()
        self.action.setEnabled(False)
        self.action.setText("Установка…")
        state = self.loading.begin("Подготовка установки…")
        self.job = Job(lambda: state.track(work))
        self.job.finished.connect(self.finished_install)
        self.job.start()

    def finished_install(self):
        job, self.job = self.job, None
        error = job.error
        if not error:
            try:
                # После повторной установки с сохранёнными настройками нужен новый ярлык «Пуск».
                settings = QSettings(str(self.home/"preferences.ini"), QSettings.IniFormat)
                settings.remove("windows/brand")
                settings.setValue("windows/transferLinks", self.transfer)
                settings.sync()
                windows_registration.refresh(job.value)
                installer.launch(job.value)
                self.accept()
                return
            except OSError as exc:
                error = str(exc)
        self.loading.hide()
        self.option.show()
        self.cancel.show()
        self.action.setEnabled(True)
        self.action.setText("Повторить")
        QMessageBox.warning(self, NAME, "Не удалось завершить установку.\n" + error)


class UninstallDialog(ProfileDialog):
    def __init__(self, home):
        super().__init__(home, "Удаление", f"Удалить {NAME}?",
                         "Docami закроется. Будут удалены программа, её ярлыки, "
                         "резервная копия и загруженные обновления.")
        self.personal = Switch(self.options, "Удалить настройки и журнал ошибок", False, lambda _: None)
        self.done_removing = False
        self.note.setText("Ваши документы и сохранённые результаты останутся на компьютере.")
        self.cancel = button(self.footer, "Отмена", self.reject, "link")
        self.action = button(self.footer, "Удалить", self.start, "primary")
        self.action.setAutoDefault(False)
        self.cancel.setDefault(True)
        self.cancel.setFocus()

    def start(self):
        if self.job:
            return
        personal = self.personal.isChecked()
        self.personal.hide()
        self.cancel.hide()
        self.action.setEnabled(False)
        self.action.setText("Удаление…")
        self.title.setText("Удаление Docami")
        self.description.setText("Дождитесь закрытия программы и удаления её файлов.")
        state = self.loading.begin("Проверяем установку…")
        self.job = Job(lambda: state.track(lambda: uninstall.remove(self.home, personal)))
        self.job.finished.connect(self.finished_remove)
        self.job.start()

    def finished_remove(self):
        job, self.job = self.job, None
        self.loading.hide()
        self.cancel.show()
        if job.error:
            self.title.setText("Удаление остановлено")
            self.description.setText(job.error)
            self.personal.show()
            self.action.setEnabled(True)
            self.action.setText("Повторить")
            return
        self.title.setText("Docami удалена")
        self.description.setText("Настройки и журнал ошибок удалены." if self.personal.isChecked()
                                 else "Настройки и журнал ошибок сохранены.")
        self.options.parentWidget().hide()
        self.action.hide()
        self.cancel.setText("Закрыть")
        self.done_removing = True
        self.adjustSize()


def uninstall_installed(home, confirm):
    try:
        if not confirm:
            uninstall.begin(home)
            return 0
        if not uninstall.valid_helper(home):
            return 2
        dialog = UninstallDialog(home)
        dialog.exec()
        return 0 if dialog.done_removing else 1
    except (OSError, installer.UpdateError) as exc:
        QMessageBox.warning(None, NAME, f"Не удалось начать удаление.\n{exc}")
        return 1


def start_installed(home):
    target = home / installer.NAME
    if not target.is_file():
        SetupDialog(home).exec()
        return 0
    try:
        if getattr(sys, "frozen", False) and installer.digest(target) != installer.digest(Path(sys.executable)):
            choice = QMessageBox.question(None, NAME, "В профиле уже установлена другая сборка Docami. "
                "Для переустановки удалите её через параметры Windows, сохранив настройки, "
                "и повторно запустите скачанный файл.\n\nОткрыть уже установленную копию?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if choice != QMessageBox.Yes:
                return 0
        installer.launch(target)
        return 0
    except OSError as exc:
        QMessageBox.warning(None, NAME, f"Не удалось открыть установленную программу.\n{exc}")
        return 1
