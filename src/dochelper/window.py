"""DocHelper. В окне доступны только инструменты для документов."""
from dochelper.shell import BaseWindow
from dochelper.widgets import button
from .document_view import DocumentComparison


class Window(BaseWindow):
    name = "DocHelper"
    stages = ("Сравнение",)
    sections = (0,)

    def create_navigation(self, links):
        self.documents = button(links, "  Документы", lambda: self.go(0), "nav", "doc")
        return (self.documents,)

    def create_pages(self):
        self.document_comparison = DocumentComparison(self, self.page())

    def active_work(self):
        return bool(self.job or any(self.document_comparison.paths))
