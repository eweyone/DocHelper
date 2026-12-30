"""DocHelper. В окне доступны только инструменты для документов."""
from dochelper.shell import BaseWindow
from dochelper.widgets import button
from .document_view import DocumentComparison
from . import document_menu


class Window(BaseWindow):
    name = "DocHelper"
    stages = ("Документы", "Выбор форматов", "Сравнение")
    sections = (0, 0, 0)

    def create_navigation(self, links):
        self.documents = button(links, "  Документы", lambda: self.go(0), "nav", "doc")
        return (self.documents,)

    def create_pages(self):
        self.compare_nav = document_menu.documents(self.page(34), lambda: self.go(1))
        self.format_choices = document_menu.formats(self.page(24), lambda: self.go(0), self.open_pair)
        self.document_comparison = DocumentComparison(self, self.page(18))

    def open_pair(self, pair):
        self.document_comparison.select_pair(pair)
        self.go(2)

    def active_work(self):
        return bool(self.job or any(self.document_comparison.paths))
