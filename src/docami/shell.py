"""Главное окно Docami, навигация, фоновые задания и журнал."""
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree.ElementTree import ParseError
from xml.parsers.expat import ExpatError
from zipfile import BadZipFile
from PySide6.QtCore import QSettings, QThread, QStandardPaths, QTimer
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (QMainWindow, QStackedWidget, QScrollArea, QWidget, QFrame,
                               QDialog, QPlainTextEdit)
from . import __version__, __windows_version__, ASSETS
from .files import ReportError
from .history import HistoryDialog, releases
from .update_view import Updates
from .updates import UpdateError
from .inspection import journal
from .widgets import box, row, button, label


class Job(QThread):
    def __init__(self, work):
        super().__init__()
        self.work = work
        self.error = None

    def run(self):
        try:
            self.value = self.work()
        except (ReportError, UpdateError) as exc:
            self.error = str(exc)
        except OSError as exc:
            self.error = f"Проверьте доступ к файлу или папке. {exc}"
        except (BadZipFile, ParseError, ExpatError, ValueError, KeyError, IndexError):
            self.error = "Не удалось прочитать структуру XLSX. Проверьте формат и целостность книг."
        except Exception as exc:
            self.error = f"Обработка остановлена ({type(exc).__name__}). Проверьте выбранные файлы."


class BaseWindow(QMainWindow):
    def __init__(self, data=None, restore=True):
        super().__init__()
        self.setWindowTitle(self.name)
        self.setWindowIcon(QIcon(str(ASSETS / "app.svg")))
        self.resize(1150, 800)
        self.setMinimumSize(900, 590)
        self.data = data or Path(QStandardPaths.writableLocation(QStandardPaths.AppLocalDataLocation))
        self.data.mkdir(parents=True, exist_ok=True)
        self.settings = QSettings(str(self.data / "preferences.ini"), QSettings.IniFormat)
        self.work = TemporaryDirectory(prefix="session-", dir=self.data, ignore_cleanup_errors=True)
        self.workspace = Path(self.work.name)
        self.job = None
        central = QWidget()
        self.setCentralWidget(central)
        layout = box(central, gap=0)
        header = QFrame()
        header.setObjectName("header")
        header.setFixedHeight(48)
        layout.addWidget(header)
        links = box(header, horizontal=True, gap=4)
        links.setContentsMargins(14, 0, 12, 0)
        label(links, "").setPixmap(self.windowIcon().pixmap(28, 28))
        label(links, self.name, "brand")
        links.addSpacing(14)
        self.navigation = self.create_navigation(links)
        links.addStretch(1)
        self.version_button = button(links, __version__, self.show_history, "version")
        self.version_button.setToolTip("История изменений")
        self.version_button.setAccessibleName("История изменений. Версия " + __version__)
        self.errors_button = button(links, "", self.show_errors, "headerAction", "alert")
        self.theme_button = button(links, "", self.toggle_theme, "theme")
        self.settings_button = button(links, "", self.open_settings, "headerAction", "gear")
        self.settings_button.setCheckable(True)
        for item, caption in ((self.errors_button, "Журнал ошибок"),
                              (self.theme_button, "Сменить тему"),
                              (self.settings_button, "Настройки")):
            item.setFixedSize(34, 34)
            item.setAccessibleName(caption)
            item.setToolTip(caption)
        self.navigation += (self.settings_button,)
        self.updates = Updates(self, links)
        self.pages = QStackedWidget()
        layout.addWidget(self.pages, 1)
        self.create_pages()
        self.go(0)
        self.init_theme()
        if restore:
            QTimer.singleShot(0,self.restore_session)
            QTimer.singleShot(1000,self.updates.start)

    def restore_session(self):
        # При откате на старую сборку не сбрасываем отметку о просмотре.
        current=".".join(map(str,__windows_version__))
        previous=self.settings.value("history/latest","")
        try:
            last=tuple(int(n) for n in str(previous).split("."))
        except ValueError:
            last=()
        if last < __windows_version__ and self.show_history():
            self.settings.setValue("history/latest",current)
            self.settings.sync()

    def show_history(self):
        try:
            items=releases()
        except (OSError,ValueError):
            return self.error("Не удалось прочитать историю изменений. Проверьте файл истории.")
        dialog=HistoryDialog(self,items)
        dialog.exec()
        dialog.deleteLater()
        return True

    def page(self, pad=28):
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        canvas = QWidget()
        canvas.setObjectName("canvas")
        scroll.setWidget(canvas)
        self.pages.addWidget(scroll)
        return box(canvas, pad=pad, gap=16)

    def go(self, index):
        for i, item in enumerate(self.navigation):
            item.setChecked(index == i)
        self.pages.setCurrentIndex(index)
        self.pages.currentWidget().verticalScrollBar().setValue(0)

    def run(self, work, done, finish, progress=None, *, lock_pages=True):
        if self.job:
            return
        self.job = Job((lambda: progress.track(work)) if progress else work)
        self.on_done = done
        self.on_finish = finish
        if lock_pages:
            self.pages.setEnabled(False)
        for item in self.navigation:
            item.setEnabled(False)
        self.errors_button.setEnabled(False)
        self.updates.nav.setEnabled(False)
        if self.updates.notice:
            self.updates.notice.open.setEnabled(False)
        self.job.finished.connect(self.finished)
        self.job.start()

    def finished(self):
        job, self.job = self.job, None
        self.on_finish(bool(job.error))
        self.pages.setEnabled(True)
        for item in self.navigation:
            item.setEnabled(True)
        self.errors_button.setEnabled(True)
        self.updates.nav.setEnabled(True)
        if self.updates.notice:
            self.updates.notice.open.setEnabled(True)
        self.updates.changed.emit()
        if job.error:
            self.error(job.error)
        else:
            self.on_done(job.value)

    def error(self, text):
        stage = self.stages[self.pages.currentIndex()]
        # Не сохранять в постоянном журнале произвольное содержимое документов.
        reason="Проверка данных не пройдена"
        for token, description in (
            ("повторно","Один файл выбран дважды"),
            ("обе книги","Не выбраны обе книги"),
            ("именем уже","Имя файла уже занято"),
            ("доступ","Ошибка доступа к файлу или папке"),
            ("xml","Проверьте структуру и кодировку XML"),
            ("txt","Проверьте текстовый файл и кодировку"),
            ("сравнения","Проверьте файлы для сравнения"),
            ("xlsx","Формат или структура XLSX не поддерживается"),
            ("структур","Неизвестная структура книги"),
            ("книг","Не удалось проверить книгу")):
            if token in text.casefold():
                reason=description
                break
        try:
            with (self.data/"errors.log").open("a",encoding="utf-8") as log:
                log.write(f"{datetime.now():%Y-%m-%d %H:%M:%S}\t{stage}\t{reason}\n")
        except OSError:
            text+="\nНе удалось записать журнал ошибок."
        message = QDialog(self)
        message.setObjectName("failure")
        message.setWindowTitle(self.name + " · Ошибка")
        message.setMinimumWidth(460)
        layout = box(message,pad=22)
        label(layout,reason,"errorTitle",True)
        details = QPlainTextEdit()
        details.setReadOnly(True)
        details.setPlainText(text)
        details.setMinimumHeight(90)
        layout.addWidget(details)
        controls = row(layout)
        controls.addStretch()
        button(controls,"Понятно",message.accept,"primary").setDefault(True)
        message.exec()
        message.deleteLater()

    def show_errors(self):
        path=self.data/"errors.log"
        rows=[]
        try:
            lines=path.read_text(encoding="utf-8").splitlines() if path.exists() else []
        except (OSError,UnicodeError):
            return self.error("Нет доступа к журналу ошибок.")
        for text in reversed(lines):
            fields=text.split("\t",2)
            rows.append((fields if len(fields)==3 else [text[:19],"Прошлая версия",text],text))
        journal(self,"Журнал ошибок",rows)

    def closeEvent(self,event):
        if self.job:
            event.ignore()
            return
        for renderer in (self.pdf_editor.composer.renderer, self.pdf_editor.parts.renderer):
            if renderer.job:
                event.ignore()
                if not renderer.stopping:
                    self.setEnabled(False)
                    renderer.stopping = True
                    renderer.reset()
                    renderer.idle.connect(self.close)
                return
        self.updates.on_close()
        self.document_comparison.clear_export()
        self.conversion.invalidate()
        self.conversion.batch.dispose()
        self.pdf_editor.dispose()
        self.work.cleanup()
        super().closeEvent(event)
