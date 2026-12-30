"""Сравнение синтетических документов без запуска Office."""
import os
os.environ["QT_QPA_PLATFORM"] = "offscreen"
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from xml.sax.saxutils import escape
from zipfile import ZipFile

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QFontDatabase, QPainter, QPdfWriter
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPushButton

from dochelper.document_diff import W, compare_documents, differences
from dochelper.change_info import STYLE, MIXED
from dochelper.window import Window
from dochelper.widgets import theme
from dochelper.files import ReportError
from ui_helpers import ROOT, drop, wait


def setUpModule():
    global app
    app = QApplication.instance() or QApplication([])
    app.setStyle("Fusion")
    app.setStyleSheet(theme())
    for font in ("times", "timesbd", "segoeui", "seguisb", "segoeuib", "seguisym"):
        QFontDatabase.addApplicationFont(str(Path(os.environ["WINDIR"])/"Fonts"/(font+".ttf")))
    (ROOT/"output").mkdir(exist_ok=True)


def word(path, lines, extra=""):
    paragraphs = "".join(f"<w:p><w:r><w:t>{escape(s)}</w:t></w:r></w:p>" for s in lines)
    with ZipFile(path, "w") as archive:
        archive.writestr("word/document.xml",
            f'<w:document xmlns:w="{W[1:-1]}"><w:body>{paragraphs}{extra}</w:body></w:document>')
    return path


def pdf(path, pages):
    writer = QPdfWriter(str(path))
    writer.setResolution(96)
    with QPainter(writer) as painter:
        painter.setFont(QFont("Times New Roman", 14))
        for i, line in enumerate(pages):
            if i:
                writer.newPage()
            if line:
                painter.drawText(50, 180, line)
            else:
                painter.drawRect(20, 20, 100, 100)
    return path


class Documents(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(dir=ROOT/"output")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_mixed_formats(self):
        a = word(self.root/"Было.docx", ["Срок    10 дней.", "Сумма 150 рублей."])
        b = pdf(self.root/"Стало.pdf", ["Срок 10 дней.", "Сумма 180 рублей."])
        before = (a.read_bytes(), b.read_bytes())
        (left, right), changes = compare_documents(a,b)
        # DOCX по умолчанию 13 пт, в PDF задано 14 пт. Раньше это не проверялось.
        self.assertTrue(any(c.info.category == STYLE and "Размер" in c.info.details for c in changes))
        change, = [c for c in changes if c.kind == "replace"]
        self.assertEqual(change.info.category, MIXED)
        self.assertEqual(change.kind, "replace")
        self.assertEqual(left.words[change.left[0]].text, "150")
        item = right.words[change.right[0]]
        self.assertEqual((item.text,item.page), ("180",1))
        self.assertTrue(item.rect.isValid())
        self.assertEqual(before, (a.read_bytes(), b.read_bytes()))
        self.assertFalse(compare_documents(b,b)[1])

    def test_insert_delete_table(self):
        table = ("<w:tbl><w:tr><w:tc><w:p><w:r><w:t>Дополнение</w:t></w:r>"
                 "</w:p></w:tc></w:tr></w:tbl>")
        a = word(self.root/"1.docx", ["Акт", "Итог"])
        b = word(self.root/"2.docx", ["Акт", "Итог"], table)
        self.assertEqual([x.kind for x in compare_documents(a,b)[1]], ["insert"])
        self.assertEqual([x.kind for x in compare_documents(b,a)[1]], ["delete"])

    def test_long_repeating_document(self):
        body = ["пункт", "договора"] * 3000
        changes = differences(["версия","1"] + body, ["версия","2"] + body)
        self.assertEqual(len(changes),1)
        self.assertEqual(changes[0].left,(1,2))
        self.assertEqual(changes[0].right,(1,2))

    def test_insert_sentence_keeps_its_period(self):
        a = ["Старое", ".", "Общее", "."]
        b = ["Новое", ".", "Общее", ".", "Дополнение", "."]
        changes = differences(a,b)
        self.assertEqual(changes[-1].kind, "insert")
        self.assertEqual(changes[-1].right, (4,6))

    def test_no_false_match(self):
        a = pdf(self.root/"scan.pdf", [""])
        docs, changes = compare_documents(a,a)
        self.assertEqual(docs[0].empty, [1])
        self.assertFalse(changes)
        b = pdf(self.root/"mixed.pdf", ["Срок", ""])
        self.assertEqual(compare_documents(b,b)[0][0].empty, [2])
        for ext in (".pdf",".docx",".doc"):
            path = self.root/("broken"+ext)
            path.write_bytes(b"broken")
            with self.assertRaisesRegex(ReportError, "Документ 1"):
                compare_documents(path,b)

    def test_document_menu_and_attachments(self):
        a = word(self.root/"1.DOCX", ["Текст"])
        b = pdf(self.root/"2.pdf", ["Текст"])
        window = Window(self.root, restore=False)
        self.addCleanup(window.close)
        errors = []
        window.error = errors.append
        window.resize(900,590)
        window.show()
        window.documents.click()
        app.processEvents()
        items = window.pages.currentWidget().findChildren(QPushButton, "documentChoice")
        self.assertEqual({i.accessibleName():i.isEnabled() for i in items},
                         {"Сравнение":True,"Конвертация":False})
        self.assertGreater(window.compare_nav.height(), 60)
        QTest.mouseClick(window.compare_nav, Qt.LeftButton)
        app.processEvents()
        self.assertEqual(window.pages.currentIndex(), 1)
        self.assertEqual(window.pages.currentWidget().horizontalScrollBar().maximum(),0)
        choices = window.format_choices
        self.assertEqual({k for k,v in choices.items() if v.isEnabled()},
                         {(".docx",".docx"),(".pdf",".pdf"),(".docx",".pdf"),(".xlsx",".xlsx"),(".txt",".txt")})
        for pair in ((".xlsx",".xlsx"),(".txt",".txt")):
            choices[pair].click()
            self.assertEqual(window.pages.currentIndex(),2)
            self.assertEqual(window.document_comparison.pair, pair)
            window.document_comparison.back.click()
        choices[(".docx",".pdf")].click()
        page = window.document_comparison
        drop(page.drops[0], [b])
        self.assertEqual(page.expected(1),[".docx"])
        self.assertFalse(page.start.isEnabled())
        drop(page.drops[1], [a])
        self.assertTrue(page.start.isEnabled())
        self.assertTrue(window.documents.isChecked())
        for art, status, small in page.attachments:
            self.assertTrue(art.isVisible())
            self.assertFalse(art.pixmap().isNull())
            self.assertIn("прикреплён",status.text())
        self.assertNotEqual(*(entry[0].pixmap().toImage() for entry in page.attachments))
        page.pick(0,[a,a])
        self.assertEqual(len(errors),1)
        self.assertEqual(page.paths,[b,a])
        page.back.click()
        choices[(".docx",".pdf")].click()
        self.assertEqual(page.paths,[b,a])
        page.back.click()
        choices[(".docx",".docx")].click()
        self.assertEqual(page.paths,[None,None])
        page.pick(1,[b])
        self.assertEqual(len(errors),2)
        page.pick(0,[a,a])
        self.assertTrue(page.start.isEnabled())
        page.clear()
        self.assertTrue(all(small.pixmap().isNull() for _,_,small in page.attachments))

    def test_navigation_and_isolation(self):
        a = pdf(self.root/"1.pdf", ["Цена 100 рублей.", "Срок 15 дней."])
        b = pdf(self.root/"2.pdf", ["Цена 200 рублей.", "Срок 20 дней."])
        window = Window(self.root, restore=False)
        self.addCleanup(window.close)
        errors = []
        window.error = errors.append
        window.resize(900,590)
        window.show()
        self.assertFalse(hasattr(window, "reports"))
        window.documents.click()
        window.compare_nav.click()
        window.format_choices[(".pdf",".pdf")].click()
        page = window.document_comparison
        drop(page.drops[0], [a,b])
        page.start.click()
        wait(window)
        self.assertFalse(errors)
        self.assertTrue(all(small.isVisible() for _,_,small in page.attachments))
        self.assertEqual(page.counter.text(), "1 из 2")
        self.assertEqual(window.pages.currentWidget().horizontalScrollBar().maximum(),0)
        self.assertIn("100",page.details[0].text())
        QTest.keyClick(window, Qt.Key_F3)
        self.assertEqual(page.index, 1)
        for view in page.views:
            self.assertTrue(view.viewport().rect().contains(view.mapFromScene(view.targets[1])))
            self.assertGreater(view.verticalScrollBar().value(), 0)
        QTest.keyClick(window, Qt.Key_F3, Qt.ShiftModifier)
        self.assertEqual(page.index, 0)
        QTest.keyClick(window, Qt.Key_F, Qt.ControlModifier)
        self.assertEqual(page.index, 1)
        page.scale.setCurrentIndex(2)
        page.next.click()
        self.assertEqual(page.index, 0)
        page.prev.click()
        self.assertEqual(page.index, 1)
        window.documents.click()
        QTest.keyClick(window, Qt.Key_F3)
        self.assertEqual(page.index, 1)
        self.assertFalse(hasattr(window, "period"))
        page.pick(1,[a])
        self.assertEqual(page.changes, [])
        self.assertIsNone(page.views[1].document)
        page.clear()
        self.assertFalse(page.start.isEnabled())
