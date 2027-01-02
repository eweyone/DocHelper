"""Стартовая страница, прямые вкладки и настройки."""
from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QDialog, QScrollArea, QLabel, QStackedWidget

from . import ASSETS, NAME
from .appearance import Appearance
from .pdf_editor import PdfEditor
from .conversion_view import Conversion, beta_badge
from .document_view import DocumentComparison
from .shell import BaseWindow
from .update_view import UpdatePage
from .widgets import box, button, icon, label, row
from .winter import Winter


class Window(BaseWindow):
    name = NAME
    stages = ("Главная", "Сравнение", "Конвертация", "Редактор PDF")

    def create_navigation(self, links):
        self.home = button(links, " Главная", lambda: self.go(0), "nav", "home")
        self.compare_link = button(links, " Сравнение", lambda: self.go(1), "nav", "compare")
        self.convert_link = button(links, " Конвертация", lambda: self.go(2), "nav", "convert")
        self.convert_link.setProperty("beta", True)
        line = box(self.convert_link, horizontal=True, gap=0)
        line.setContentsMargins(0, 0, 8, 0)
        line.addStretch()
        beta_badge(line, self.convert_link)
        self.pdf_link = button(links, " Редактор PDF", lambda: self.go(3), "nav", "doc")
        return self.home, self.compare_link, self.convert_link, self.pdf_link

    def go(self, index):
        self.settings_dialog.close()
        super().go(index)
        self.place_notice()

    def place_notice(self):
        notice = self.updates.notice
        if not notice:
            return
        notice.move(self.width()-notice.width()-20, 20)
        # Уведомление не должно перекрывать действия шапки.
        reserve = 0 if notice.isHidden() else notice.height() + 28
        self.centralWidget().layout().setContentsMargins(0, reserve, 0, 0)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.place_notice()

    def create_pages(self):
        self.setAttribute(Qt.WA_DeleteOnClose)
        start = self.page(pad=18)
        self.winter = Winter(start.parentWidget())
        label(start, "Главная", "title")
        cards = row(start, 12)
        for i, (key, title, caption) in enumerate((
                ("compare", "Сравнение", "Сравните две версии документа и посмотрите, что изменилось."),
                ("convert", "Конвертация", "Преобразуйте один файл или сразу несколько документов."),
                ("pdf", "Редактор PDF", "Соберите PDF из страниц и фото или разделите его на части.")), 1):
            tile = button(cards, "", lambda n=i: self.go(n), "toolCard")
            tile.setAccessibleName(title)
            tile.setFixedSize(276, 265)
            content = box(tile, gap=0)
            # Фон иллюстрации оставляет видимой рамку кнопки по всему контуру.
            content.setContentsMargins(1, 1, 1, 1)
            art = label(content, "", key+"Art")
            art.setFixedHeight(128)
            art.setPixmap(QIcon(str(ASSETS/(key+".svg"))).pixmap(194, 114))
            art.setAlignment(Qt.AlignCenter)
            head = row(content)
            head.setContentsMargins(20, 17, 18, 0)
            label(head, title, "heading")
            if key == "convert":
                beta_badge(head, tile)
            head.addStretch()
            label(head, "", "arrow").setPixmap(icon("arrow").pixmap(20, 20))
            text = label(content, caption, "sub", True)
            text.setContentsMargins(20, 9, 18, 15)
            content.addStretch()
            for child in tile.findChildren(QLabel):
                child.setAttribute(Qt.WA_TransparentForMouseEvents)
        cards.addStretch()
        start.addStretch()
        label(start, "Файлы обрабатываются на этом компьютере.", "sub")
        self.document_comparison = DocumentComparison(self, self.page())
        self.conversion = Conversion(self, self.page(pad=14))
        self.pdf_editor = PdfEditor(self)
        self.page(pad=10).addWidget(self.pdf_editor, 1)
        dialog = self.settings_dialog = QDialog(self)
        dialog.setWindowTitle("Настройки Docami")
        dialog.setModal(True)
        dialog.resize(600, 428)
        dialog.finished.connect(lambda: self.settings_button.setChecked(False))
        settings = box(dialog, pad=18)
        label(settings, "Настройки", "title")
        tabs = row(settings, 18)
        self.look = button(tabs, "  Внешний вид", self.open_settings, "tab", "pc")
        self.updates_tab = button(tabs, "  Обновления", self.updates.show, "tab", "update")
        tabs.addStretch()
        self.options = QStackedWidget()
        settings.addWidget(self.options, 1)
        self.appearance = Appearance(self)
        self.update_page = UpdatePage(self.updates)
        self.options.addWidget(self.appearance)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(self.update_page)
        self.options.addWidget(scroll)
        footer = row(settings)
        footer.addStretch()
        button(footer, "Закрыть", dialog.accept, "primary")

    def init_theme(self):
        self.appearance.apply(self.appearance.dark)

    def toggle_theme(self):
        self.appearance.choose(not self.appearance.dark)

    def open_settings(self, updates=False):
        self.settings_button.setChecked(True)
        self.look.setChecked(not updates)
        self.updates_tab.setChecked(updates)
        self.options.setCurrentIndex(int(updates))
        self.settings_dialog.open()

    def active_work(self):
        return bool(self.job or any(self.document_comparison.paths) or self.conversion.paths
                    or self.conversion.batch.paths or self.pdf_editor.composer.sources or self.pdf_editor.parts.paths)
