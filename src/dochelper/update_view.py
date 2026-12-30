"""Интерфейс обновлений. Сетевой поток не обращается к объектам Qt."""
from datetime import datetime
from pathlib import Path
from queue import Queue, Empty
import sys
from threading import Thread

from PySide6.QtCore import QObject, QStandardPaths, Qt, QTimer, Signal
from PySide6.QtWidgets import QMessageBox, QPlainTextEdit, QWidget

from . import NAME, __version__, installer, updates
from .loading import Skeleton
from .appearance import Switch
from .widgets import box, row, label, button, panel


def background(work, results):
    try:
        results.put((work(), ""))
    except updates.UpdateError as exc:
        results.put((None, str(exc)))
    except FileNotFoundError:
        results.put((None, "Файлы выпуска пока недоступны. Можно продолжать работу."))
    except OSError:
        results.put((None, "Не удалось прочитать выпуск или сохранить копию. Проверьте сеть и место на диске."))
    except Exception:
        results.put((None, "Не удалось проверить обновление. Текущая версия сохранена."))


class UpdateNotice(QWidget):
    """Уведомление остаётся на экране, не забирая фокус у текущего окна."""

    def __init__(self, control):
        super().__init__(control.window)
        self.open = button(box(self), "", control.show, "updateNotice")
        line = box(self.open, horizontal=True, pad=14, gap=12)
        text = box(gap=4)
        line.addLayout(text, 1)
        self.title = label(text, "", "noticeTitle")
        self.detail = label(text, "", "noticeDetail")
        for item in (self.title, self.detail):
            item.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.dismiss = button(line, "×", self.hide, "noticeClose")
        self.dismiss.setAccessibleName("Закрыть уведомление")
        self.dismiss.setFixedSize(30, 30)
        line.setAlignment(self.dismiss, Qt.AlignTop)

    def present(self, window, release):
        word = "Возврат к предыдущей версии" if release.rollback_from else "Доступно обновление"
        self.title.setText(f"{NAME}  ·  {word}")
        self.detail.setText(f"Версия {release.version}   ·   Подробнее  ›")
        self.open.setAccessibleName(f"{self.title.text()}. Версия {release.version}. Открыть обновления")
        self.ensurePolished()
        size = self.open.layout().sizeHint()
        self.open.setFixedSize(max(325, size.width() + 4), size.height() + 4)
        self.setFixedSize(self.open.size())
        self.open.setEnabled(not window.job)
        self.show()
        self.raise_()
        window.place_notice()

    def hideEvent(self, event):
        super().hideEvent(event)
        self.parentWidget().place_notice()


class Updates(QObject):
    changed = Signal()

    def __init__(self, window, layout):
        super().__init__(window)
        self.window = window
        self.settings = window.settings
        self.home = window.data
        self.cache = self.home / "updates"
        self.installed = installer.managed(self.home)
        self.source = updates.source_path() if self.installed else None
        self.available = None
        self.ready = self.busy = self.installing = self.later = False
        self.downloading = self.automatic = False
        self.notice = None
        self.notified = None
        self.hourly = QTimer(self, interval=60 * 60 * 1000)
        self.hourly.timeout.connect(self.automatic_check)
        self.results = Queue()
        self.timer = QTimer(self, interval=100)
        self.timer.timeout.connect(self.poll)
        self.timeout = QTimer(self, interval=12000, singleShot=True)
        self.timeout.timeout.connect(self.waiting)
        self.nav = button(layout, "", self.show, "updateAvailable", "download")
        self.nav.setFixedSize(36, 36)
        self.nav.setToolTip("Доступно обновление")
        self.nav.setAccessibleName(self.nav.toolTip())
        self.nav.hide()
        self.status = "Проверка ещё не выполнялась в этом сеансе."
        if self.source is None:
            self.status = "В этой версии автоматические обновления отключены."
        if not self.installed:
            self.status = "Установите DocHelper в профиль Windows, чтобы создать ярлык на рабочем столе."
            if not getattr(sys, "frozen", False):
                self.status = "Запуск из исходного кода. Автоматические обновления отключены."

    def enabled(self, name):
        return self.settings.value("updates/" + name, name != "onClose", type=bool)

    def start(self):
        if self.installed and self.source is not None and self.enabled("auto"):
            self.hourly.start()
            self.automatic_check()

    def set_option(self, name, value):
        self.settings.setValue("updates/" + name, value)
        if name == "auto":
            if value:
                self.start()
            else:
                self.hourly.stop()

    def automatic_check(self):
        if self.enabled("auto"):
            self.check(automatic=True)

    def check(self, automatic=False):
        if self.busy or self.installing or not self.installed or self.source is None:
            return
        self.automatic = automatic
        self.downloading = False
        source, cache = self.source, self.cache
        self.run(lambda: updates.check(source, cache, updates.PUBLIC_KEY.read_bytes()),
                 "Проверяю наличие обновлений…")

    def fetch(self):
        if self.busy or not self.available or not self.installed or self.source is None:
            return
        self.downloading = True
        release, source, cache = self.available, self.source, self.cache
        self.run(lambda: updates.download(source, cache, release), "Загружаю и проверяю файлы…")

    def run(self, work, status):
        self.busy = True
        self.status = status
        self.changed.emit()
        self.timer.start()
        self.timeout.start()
        Thread(target=background, args=(work, self.results), daemon=True).start()

    def waiting(self):
        self.status = "Ожидаю ответа сети. Можно продолжить работу или закрыть программу."
        self.changed.emit()

    def poll(self):
        try:
            result, error = self.results.get_nowait()
        except Empty:
            return
        self.timer.stop()
        self.timeout.stop()
        self.busy = False
        if error:
            self.status = error
        elif self.downloading:
            self.ready = True
            self.status = "Подпись и файл проверены. Можно установить обновление."
        else:
            self.settings.setValue("updates/last", datetime.now().strftime("%d.%m.%Y в %H:%M"))
            if self.available != result:
                self.ready = self.later = False
                if self.notice:
                    self.notice.hide()
            self.available = result
            self.nav.setVisible(bool(result))
            if result and self.notified != result.sequence:
                self.notified = result.sequence
                if self.automatic and not self.window.update_page.isVisible():
                    if not self.notice:
                        self.notice = UpdateNotice(self)
                    self.notice.present(self.window, result)
            if result and not self.ready and self.enabled("download"):
                self.fetch()
                return
            self.status = ("Подпись и файл проверены. Можно установить обновление." if self.ready else
                           "Подпись выпуска проверена." if result else "Для этой версии обновлений нет.")
        self.changed.emit()

    def active_work(self):
        return self.window.active_work()

    def show(self):
        if self.notice:
            self.notice.hide()
        if not self.window.job:
            self.window.open_settings(True)

    def install(self):
        if self.active_work():
            QMessageBox.information(self.window, "Установка", "Завершите работу с документами и освободите список загрузки.")
            return
        try:
            desktop = Path(QStandardPaths.writableLocation(QStandardPaths.DesktopLocation))
            target = installer.install(self.home, Path(sys.executable), desktop)
            self.settings.sync()
            installer.launch(target)
            self.window.close()
        except (OSError, updates.UpdateError) as exc:
            QMessageBox.warning(self.window, "Установка", f"Не удалось завершить установку.\n{exc}")

    def apply(self, restart):
        if not self.ready or self.installing or self.busy or self.window.job:
            return False
        if self.active_work():
            if not restart:
                return False
            if QMessageBox.question(self.window, "Перезапуск " + NAME,
                    "При перезапуске текущий выбор файлов и несохранённый результат будут потеряны. "
                    "Продолжить без сохранения?", QMessageBox.Yes | QMessageBox.No,
                    QMessageBox.No) != QMessageBox.Yes:
                return False
        try:
            self.settings.sync()
            installer.begin(self.home, restart)
        except (OSError, updates.UpdateError) as exc:
            QMessageBox.warning(self.window, "Обновления", f"Не удалось начать установку.\n{exc}")
            return False
        self.installing = True
        if restart:
            self.window.close()
        return True

    def on_close(self):
        self.hourly.stop()
        self.timer.stop()
        self.timeout.stop()
        if self.notice:
            self.notice.close()
        if (self.ready and not self.installing and not self.later and self.enabled("onClose")
                and not self.available.rollback_from):
            self.apply(False)


class UpdatePage(QWidget):
    def __init__(self, control):
        super().__init__()
        self.control = control
        layout = box(self, gap=12)
        heading = row(layout)
        label(heading, "DocHelper", "heading", weight=1)
        label(heading, "Версия " + __version__, "currentRelease")
        card = panel(layout, pad=18, gap=8)
        self.title = label(card, "", "heading", True)
        self.status = label(card, "", "sub", True)
        self.notes = QPlainTextEdit()
        self.notes.setReadOnly(True)
        self.notes.setFixedHeight(85)
        card.addWidget(self.notes)
        self.pending_notes = Skeleton(notes=True)
        self.pending_notes.setFixedHeight(85)
        card.addWidget(self.pending_notes)
        self.last = label(card, "", "sub", True)
        if control.installed and control.source is not None:
            options = panel(layout, pad=14, gap=2)
            for name, caption in (("auto", "Проверять наличие обновлений при запуске и каждый час"),
                                  ("download", "Автоматически загружать обновления"),
                                  ("onClose", "Устанавливать при закрытии, если нет открытых документов")):
                Switch(options, caption, control.enabled(name), lambda state, n=name: control.set_option(n, state))
        layout.addStretch()
        actions = row(layout)
        self.check = button(actions, "Проверить сейчас", control.check, "link")
        actions.addStretch()
        self.close_btn = button(actions, "Позже", self.defer)
        self.action = button(actions, "", self.perform, "primary")
        self.pending_action = Skeleton()
        self.pending_action.setFixedSize(145, 41)
        actions.addWidget(self.pending_action)
        self.action.setAutoDefault(False)
        control.changed.connect(self.refresh)
        self.refresh()

    def refresh(self):
        c = self.control
        release = c.available
        self.status.setText(c.status)
        self.last.setVisible(c.installed and c.source is not None)
        self.check.setVisible(c.installed and c.source is not None)
        self.check.setEnabled(not c.busy)
        checking = c.busy and not c.downloading
        self.pending_notes.setVisible(checking)
        self.pending_action.setVisible(c.busy)
        self.notes.setVisible(bool(release) and not checking)
        self.close_btn.setVisible(bool(release) and not c.later)
        if not c.installed:
            self.title.setText("Установка на этот компьютер")
            self.action.setText("Установить и открыть")
            self.action.setVisible(getattr(sys, "frozen", False))
            return
        if c.source is None:
            self.title.setText("Автономная версия")
            self.action.hide()
            return
        last = c.settings.value("updates/last", "ещё не выполнялась")
        self.last.setText(f"Последняя успешная проверка — {last}")
        self.action.setVisible(bool(release) and not c.busy)
        self.action.setEnabled(not c.busy and not c.window.job)
        self.title.setText("Обновления")
        if release:
            word = "Возврат к версии" if release.rollback_from else "Доступно обновление до версии"
            self.title.setText(f"{word} {release.version}  ·  {release.size / 1024**2:.1f} МБ")
            self.notes.setPlainText(release.notes)
            self.action.setText("Установить и перезапустить" if c.ready else "Загрузить")
        self.action.setToolTip("Дождитесь завершения обработки." if c.window.job else "")

    def perform(self):
        if not self.control.installed:
            self.control.install()
        elif self.control.ready:
            self.control.apply(True)
        else:
            self.control.fetch()

    def defer(self):
        self.control.later = True
        self.refresh()
        self.control.window.go(0)
