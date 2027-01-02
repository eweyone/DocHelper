"""Сравнение синтетических документов без запуска Office."""
import os
os.environ["QT_QPA_PLATFORM"] = "offscreen"
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from xml.sax.saxutils import escape
from zipfile import ZipFile

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QFontDatabase, QPainter, QPdfWriter
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog

from docami.document_diff import W, compare_documents, differences
from docami.change_info import STYLE, MIXED, STRUCTURE
from docami.window import Window
from docami.widgets import theme
from docami.files import ReportError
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
    def test_unpaired_scan_in_mixed_comparison(self):
        import pypdfium2 as reader
        from docami.word_preview import word_pdf
        docx = word(self.root/"a.docx", ["Hello"])
        extra = self.root/"extra.pdf"
        same = self.root/"same.pdf"
        same.write_bytes(word_pdf(docx)[0])
        with reader.PdfDocument(same) as base, reader.PdfDocument(pdf(self.root/"scan.pdf", [None])) as scan:
            base.import_pages(scan)
            base.save(extra)
        self.assertFalse(compare_documents(docx, same)[1])
        for pair, title in (((docx, extra), "Страница добавлена"), ((extra, docx), "Страница удалена")):
            _, changes = compare_documents(*pair)
            self.assertEqual([change.info.title for change in changes], [title])
            self.assertIn("2", changes[0].info.details)

    def test_inserted_scan_at_start_or_middle(self):
        import pypdfium2 as reader
        from docami.word_preview import word_pdf
        docx = word(self.root/"first.docx", ["One"],
                    "<w:p><w:pPr><w:pageBreakBefore/></w:pPr><w:r><w:t>Two</w:t></w:r></w:p>")
        same = self.root/"same.pdf"
        same.write_bytes(word_pdf(docx)[0])
        scan = pdf(self.root/"scan.pdf", [None])
        for index in (0, 1):
            extra = self.root/f"extra-{index}.pdf"
            with reader.PdfDocument(same) as base, reader.PdfDocument(scan) as image:
                self.assertEqual(len(base), 2)
                base.import_pages(image, index=index)
                base.save(extra)
            for pair, title, side in (((docx, extra), "Страница добавлена", 0),
                                      ((extra, docx), "Страница удалена", 1)):
                with self.subTest(index=index, title=title):
                    _, changes = compare_documents(*pair)
                    self.assertEqual([(c.info.category, c.info.title) for c in changes], [(STRUCTURE, title)])
                    self.assertEqual(changes[0].info.details, f"Страница {index+1}")
                    self.assertEqual(changes[0].missing_side, side)
                    self.assertEqual(changes[0].areas[1-side][0], index)

        replaced = self.root/"replaced.pdf"
        with reader.PdfDocument(same) as base, reader.PdfDocument(scan) as image:
            base.del_page(0)
            base.import_pages(image, index=0)
            base.save(replaced)
        _, changes = compare_documents(docx, replaced)
        self.assertIn("Визуальное отличие", [c.info.title for c in changes])
        self.assertFalse(any(c.info.title.startswith("Страница ") for c in changes))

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

    def open_comparison(self):
        window = Window(self.root, restore=False)
        self.addCleanup(window.close)
        self.errors = []
        window.error = self.errors.append
        window.resize(900,590)
        window.show()
        app.processEvents()
        self.assertEqual(window.pages.count(), 4)
        window.compare_link.click()
        app.processEvents()
        self.assertTrue(window.compare_link.isChecked())
        self.assertEqual(window.pages.currentWidget().horizontalScrollBar().maximum(), 0)
        self.assertEqual(window.pages.currentWidget().verticalScrollBar().maximum(), 0)
        return window.document_comparison

    def assert_formats(self, zone, active):
        self.assertTrue(zone.prompt.isVisible())
        self.assertEqual(set(zone.icons), {".docx", ".pdf", ".xlsx", ".txt", ".xml"})
        for ext, (art, caption) in zone.icons.items():
            self.assertTrue(art.isVisible())
            self.assertEqual(caption.isEnabled(), ext in active)
            image = art.pixmap().toImage()
            alpha = image.pixelColor(image.width()//3, image.height()//4).alpha()
            self.assertEqual(alpha == 255, ext in active)
            self.assertGreater(alpha, 0)

    def test_start_drop_and_remove_on_either_side(self):
        page = self.open_comparison()
        self.assertFalse(page.start.isEnabled())
        self.assertFalse(page.reset.isEnabled())
        options = {".docx": {".docx",".pdf"}, ".pdf": {".docx",".pdf"},
                   ".xlsx": {".xlsx"}, ".txt": {".txt"}, ".xml": {".xml"}}
        for side in range(2):
            zone, other = page.drops[side], page.drops[1-side]
            for ext, compatible in options.items():
                with self.subTest(side=side, ext=ext):
                    path = self.root/("Файл" + ext.upper())
                    path.touch()
                    drop(zone, [path])
                    app.processEvents()
                    self.assert_formats(zone, {ext})
                    self.assert_formats(other, compatible)
                    self.assertTrue(page.reset.isEnabled())
                    self.assertFalse(page.start.isEnabled())
                    self.assertEqual(zone.slot.name.full_name, path.name)
                    self.assertIn("Заменить файл", zone.slot.replace.toolTip())
                    self.assertTrue(zone.slot.remove.isVisible())
                    self.assertFalse(other.slot.remove.isVisible())
                    QTest.mouseClick(zone.slot.remove, Qt.LeftButton)
                    self.assertEqual(page.paths, [None, None])
                    self.assertFalse(page.reset.isEnabled())
                    self.assert_formats(zone, options)
                    self.assert_formats(other, options)
                    self.assertTrue(path.exists())
        self.assertFalse(self.errors)

    def test_replace_filter_and_invalid_drop(self):
        page = self.open_comparison()
        left, right = page.drops
        a = word(self.root/"Договор.DOCX", ["Текст"])
        b = pdf(self.root/"Подпись.pdf", ["Текст"])
        c = self.root/"Лист.xlsx"
        c.touch()
        with patch.object(QFileDialog, "getOpenFileName", return_value=(str(a), "")) as dialog:
            left.slot.browse.click()
            self.assertIn("*.docx *.pdf *.xlsx *.txt *.xml", dialog.call_args.args[3])
            self.assertEqual(right.status.text(), "Подойдут Word или PDF")
            dialog.return_value = str(b), ""
            right.slot.browse.click()
            self.assertEqual(dialog.call_args.args[3], "Документы (*.docx *.pdf *.doc)")
            self.assertTrue(page.start.isEnabled())
            dialog.return_value = "", ""
            left.slot.replace.click()
            self.assertEqual(page.paths, [a,b])
            dialog.return_value = str(b), ""
            left.slot.replace.click()
            self.assertEqual(page.paths, [b,b])
            self.assert_formats(left, {".pdf"})
        for paths in ([c], [a,c], [a,b,c], [self.root/"нет.txt"]):
            drop(left, paths)
            self.assertEqual(page.paths, [b,b])
            self.assertTrue(page.start.isEnabled())
        self.assertEqual(len(self.errors), 4)
        drop(right, [b,a])
        self.assertEqual(page.paths,[b,a])
        page.start.click()
        wait(page.window)
        self.assertTrue(page.export.isVisible())
        self.assertTrue(left.remove.isVisible())
        left.remove.click()
        self.assertFalse(page.export.isVisible())
        self.assertFalse(page.start.isEnabled())
        self.assertEqual(page.paths,[None,a])
        self.assert_formats(left, {".docx", ".pdf"})
        self.assert_formats(right, {".docx"})
        self.assertTrue(all(view.document is None for view in page.views))
        page.reset.click()
        self.assertEqual(page.paths,[None,None])

    def test_changes_follow_selection_shortcuts_filters_and_clear(self):
        page = self.open_comparison()
        a = pdf(self.root/"1.pdf", ["Срок 10 дней", "Тираж 40 шт."])
        b = pdf(self.root/"2.pdf", ["Срок 15 дней", "Тираж 50 шт."])
        page.pick(0, [a, b])
        page.start.click()
        wait(page.window)
        self.assertFalse(self.errors)
        panel = page.bar
        changes = panel.list
        self.assertEqual(changes.model().rowCount(), 2)
        self.assertIn("40", changes.model().index(1).data())
        self.assertEqual(changes.currentIndex().row(), 0)
        self.assertTrue(all(d.compact_strip.active == {".pdf"} for d in page.drops))
        self.assertLess(page.views[1].geometry().right(), panel.x())
        self.assertTrue(all(d.summary.width() >= 80 for d in page.drops))
        self.assertEqual(page.window.pages.currentWidget().horizontalScrollBar().maximum(), 0)
        QTest.mouseClick(changes.viewport(), Qt.LeftButton,
                         pos=changes.visualRect(changes.model().index(1)).center())
        self.assertEqual(page.index, 1)
        self.assertIn("50", page.details[1].text())
        QTest.keyClick(changes, Qt.Key_F3)
        self.assertEqual(changes.currentIndex().row(), 0)
        page.show_list.click()
        app.processEvents()
        self.assertFalse(panel.isVisible())
        page.next.click()
        page.show_list.click()
        app.processEvents()
        self.assertEqual(changes.currentIndex().row(), 1)
        panel.categories.click()
        control = panel.filters[page.changes[0].info.category]
        self.assertTrue(control.isVisible())
        control.click()
        self.assertEqual(changes.model().rowCount(), 0)
        self.assertFalse(changes.currentIndex().isValid())
        control.click()
        self.assertEqual(changes.currentIndex().row(), 0)
        page.clear()
        self.assertEqual(changes.model().rowCount(), 0)
        self.assertFalse(panel.isVisible())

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
        window.compare_link.click()
        page = window.document_comparison
        drop(page.drops[0], [a,b])
        page.start.click()
        wait(window)
        self.assertFalse(errors)
        self.assertTrue(all(zone.small.isVisible() for zone in page.drops))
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
        window.compare_link.click()
        self.assertEqual(page.index, 1)
        QTest.keyClick(window, Qt.Key_F3)
        self.assertEqual(page.index, 0)
        self.assertFalse(hasattr(window, "period"))
        page.pick(1,[a])
        self.assertEqual(page.changes, [])
        self.assertIsNone(page.views[1].document)
        page.clear()
        self.assertFalse(page.start.isEnabled())

    def test_zoom_below_width_and_hit_testing(self):
        a = word(self.root/"first.docx", ["Срок 10 дней"])
        b = word(self.root/"second.docx", ["Срок 15 дней"])
        page = self.open_comparison()
        page.pick(0, [a, b])
        page.run()
        wait(page.window)
        self.assertEqual(page.scale.currentData(), 1)
        for zoom in (.9, .75, .67, .5):
            page.scale.setCurrentIndex(page.scale.findData(zoom))
            app.processEvents()
            for view in page.views:
                self.assertEqual(view.zoom, zoom)
                self.assertEqual(view.horizontalScrollBar().maximum(), 0)
                self.assertEqual(view.hit(view.mapFromScene(view.targets[0])), 0)
