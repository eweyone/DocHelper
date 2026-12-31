"""Стартовая страница, дерево документов и настройки."""
from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QLabel, QStackedWidget

from . import ASSETS, NAME
from .appearance import Appearance
from .conversion_view import Conversion, beta_badge
from .document_view import DocumentComparison
from .shell import BaseWindow
from .update_view import UpdatePage
from .widgets import box, button, icon, label, row
from .winter import Winter


class Window(BaseWindow):
    name = NAME
    stages = ("Главная", "Сравнение", "Конвертация", "Настройки")
    sections = (0, 2, 3, 4)

    def create_navigation(self, links):
        self.home = button(links, "  Главная", lambda: self.go(0), "nav", "home")
        self.documents = button(links, "  Документы", self.expand, "nav", "doc")
        self.documents.setProperty("tree", True)
        line = box(self.documents, horizontal=True)
        line.setContentsMargins(0, 0, 8, 0)
        line.addStretch()
        self.caret = label(line, "")
        self.caret.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.compare_link = button(links, "  Сравнение", lambda: self.go(1), "nav", "compare")
        self.convert_link = button(links, "  Конвертация", lambda: self.go(2), "nav", "convert")
        line = box(self.convert_link, horizontal=True, gap=0)
        line.setContentsMargins(0, 0, 7, 0)
        line.addStretch()
        beta_badge(line, self.convert_link)
        for item in (self.compare_link, self.convert_link):
            item.setProperty("nested", True)
        self.expand()
        return self.home, self.documents, self.compare_link, self.convert_link

    def expand(self):
        opened = self.documents.isChecked()
        for item in (self.compare_link, self.convert_link):
            item.setVisible(opened)
        color = "#aeaeae" if self.property("dark") else "#586780"
        self.caret.setPixmap(icon("down" if opened else "right", color).pixmap(16, 16))
        self.documents.setAccessibleDescription("Свернуть" if opened else "Развернуть")

    def go(self, index):
        opened = self.documents.isChecked() or index in (1, 2)
        super().go(index)
        self.documents.setChecked(opened)
        self.expand()
        self.place_notice()

    def place_notice(self):
        notice = self.updates.notice
        if not notice:
            return
        notice.move(self.width()-notice.width()-20, 20)
        # На рабочих страницах действия занимают правый край заголовка.
        reserve = not notice.isHidden() and self.pages.currentIndex() in (1, 2)
        self.pages.setContentsMargins(0, notice.height()+16 if reserve else 0, 0, 0)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.place_notice()

    def create_pages(self):
        start = self.page()
        self.winter = Winter(start.parentWidget())
        label(start, "Главная", "title")
        start.addSpacing(12)
        label(start, "Документы", "heading")
        cards = row(start, 18)
        for i, (key, title, caption) in enumerate((
                ("compare", "Сравнение", "Сравните две версии документа и посмотрите, что изменилось."),
                ("convert", "Конвертация", "Сохраните копию файла в другом формате.")), 1):
            tile = button(cards, "", lambda n=i: self.go(n), "toolCard")
            tile.setAccessibleName(title)
            tile.setFixedSize(282, 265)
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
        self.conversion = Conversion(self, self.page())
        settings = self.page()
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
        self.options.addWidget(self.update_page)

    def init_theme(self):
        self.appearance.apply(self.appearance.dark)

    def toggle_theme(self):
        self.appearance.choose(not self.appearance.dark)

    def open_settings(self, updates=False):
        self.go(3)
        self.look.setChecked(not updates)
        self.updates_tab.setChecked(updates)
        self.options.setCurrentIndex(int(updates))

    def active_work(self):
        return bool(self.job or any(self.document_comparison.paths) or self.conversion.paths)
