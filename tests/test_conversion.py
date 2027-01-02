"""Только синтетические данные. Office и сеть в автотестах не требуются."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile
from xml.etree import ElementTree as ET
from xml.sax.saxutils import quoteattr

import pypdfium2 as pdf
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPainter, QPageSize, QPdfWriter
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QLabel

from docami import office
from docami.conversion import FORMATS, convert, formats, save_result
from docami.convert_text import text_from_word, text_to_word, csv_to_excel
from docami.files import ReportError
from docami.window import Window
from docami.result_preview import read_page
from docami.progress import Progress
from docami.xlsx import Workbook
from test_documents import setUpModule, pdf as make_pdf
from test_parallel import book
from ui_helpers import drop, wait


class ConversionTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.enterContext(patch.object(office, "installed", return_value=False))
        self.txt = self.root/"Соглашение.txt"
        self.txt.write_text("Текст 123\nДоговор", encoding="utf-8")
        self.csv = self.root/"Таблица.csv"
        self.csv.write_text("Имя;Код\nА;001\nБ;=2+2", encoding="utf-8-sig")
        self.docx = self.root/"Договор.docx"
        text_to_word("Договор 125", self.docx)
        self.xlsx = self.root/"Расчёт.xlsx"
        csv_to_excel(self.csv, self.xlsx)
        self.pdf = make_pdf(self.root/"Страницы.pdf", ["Первая 111", "Вторая 222"])

    def convert(self, items, kind, **opts):
        folder = TemporaryDirectory(dir=self.root)
        self.addCleanup(folder.cleanup)
        return convert(items, kind, Path(folder.name), **opts)

    def test_all_formats_without_office(self):
        originals = [self.txt, self.csv, self.docx, self.xlsx, self.pdf]
        image = QImage(40, 30, QImage.Format_RGB32)
        image.fill(Qt.blue)
        for ext in (".jpg", ".jpeg", ".png"):
            p = self.root/("image"+ext)
            self.assertTrue(image.save(str(p)))
            originals.append(p)
        with patch.object(office.subprocess, "run", side_effect=AssertionError):
            for source in originals:
                data = source.read_bytes()
                for kind in FORMATS[source.suffix]:
                    with self.subTest(source=source.name, kind=kind):
                        result = self.convert([source], kind)
                        target = result.path
                        self.assertEqual(result.engine, "Docami")
                        self.assertGreater(target.stat().st_size, 0)
                        preview = read_page(target)
                        self.assertTrue(preview.content)
                        if isinstance(preview.content, QImage):
                            self.assertFalse(preview.content.isNull())
                        if preview.count > 1:
                            self.assertFalse(read_page(target, preview.count-1).content.isNull())
                        if kind == "xlsx":
                            self.assertEqual(preview.content[1][1], "001")
                        if target.suffix == ".pdf":
                            with pdf.PdfDocument(target) as doc:
                                self.assertGreater(len(doc), 0)
                                if source.suffix not in (".jpeg", ".jpg", ".png"):
                                    self.assertTrue(doc[0].get_textpage().get_text_bounded())
                        elif target.suffix == ".zip":
                            with ZipFile(target) as z:
                                self.assertEqual(len(z.namelist()), 2)
                                self.assertFalse(QImage.fromData(z.read(z.namelist()[1])).isNull())
                        elif target.suffix in (".png", ".jpg"):
                            self.assertEqual(QImage(str(target)).size(), image.size())
                        elif kind == "xlsx":
                            sheet = Workbook(target).sheets["Лист1"]
                            self.assertEqual(sheet.value("B2"), "001")
                            self.assertEqual(sheet.value("B3"), "=2+2")
                            self.assertFalse(sheet.formula("B3"))
                        elif kind == "csv":
                            self.assertIn("'=2+2", target.read_text(encoding="utf-8-sig"))
                        elif kind == "editable":
                            self.assertIn("222", text_from_word(target))
                        elif kind == "docx" and source == self.pdf:
                            with ZipFile(target) as z:
                                self.assertIn("word/media/page2.png", z.namelist())
                        elif kind == "docx":
                            self.assertIn("123", text_from_word(target))
                        else:
                            self.assertIn({self.xlsx:"001", self.pdf:"222", self.docx:"125"}[source],
                                          target.read_text(encoding="utf-8-sig"))
                        self.assertEqual(source.read_bytes(), data)

    def test_visible_sheet_selection(self):
        path = book(self.root/"Данные.xlsx", {"Один":[{"A":11}], "Два":[{"A":22}]})
        result = self.convert([path], "csv", sheet="Два")
        self.assertEqual(result.path.read_text(encoding="utf-8-sig").strip(), "22")
        result = self.convert([path], "pdf", sheet="Два", orientation=2, fit=True)
        with pdf.PdfDocument(result.path) as doc:
            page = doc[0]
            self.assertGreater(page.get_width(), page.get_height())
            self.assertIn("22", page.get_textpage().get_text_bounded())
        with self.assertRaises(ReportError):
            self.convert([path], "csv", sheet="Исчез")
        window = Window(self.root, restore=False)
        self.addCleanup(window.close)
        window.show()
        window.convert_link.click()
        page = window.conversion
        page.pick([path])
        wait(window)
        self.assertEqual(page.sheet.count(), 3)
        page.examples.buttons[".csv"].click()
        self.assertEqual(page.sheet.currentData(), "Один")
        self.assertFalse(page.orientation.isVisible())

    def test_csv_uneven_rows(self):
        for delimiter in (";", ",", "\t"):
            with self.subTest(delimiter=delimiter):
                rows = [["Имя", "Цена", "Код"], ["А", "12"], ["Б", "0", "001"], ["Итог"]]
                self.csv.write_text("\n".join(delimiter.join(r) for r in rows), encoding="utf-8-sig")
                self.assertEqual(read_page(self.convert([self.csv], "xlsx").path).content, rows)

    def test_csv_quoted_separators_and_decimal_comma(self):
        self.csv.write_text('Имя;Цена;Код\n"А;Б";1,50;001\n"Текст,\nещё";2,50\nВ;0,00;=1+2', encoding="utf-8")
        result = self.convert([self.csv], "xlsx")
        self.assertEqual(read_page(result.path).content[1:],
                         [["А;Б", "1,50", "001"], ["Текст,\nещё", "2,50"], ["В", "0,00", "=1+2"]])

    def test_decimal_csv_without_header(self):
        for delimiter in (";", "\t"):
            self.csv.write_text(f"1,50{delimiter}2,40\n-3,50{delimiter}4,40", encoding="utf-8")
            self.assertEqual(read_page(self.convert([self.csv], "xlsx").path).content,
                             [["1,50", "2,40"], ["-3,50", "4,40"]])
        for data, row in [('1,2,3\n4,5,6', ["1","2","3"]), ('"1;2",3,4\n"5;6",7,8', ["1;2","3","4"])]:
            self.csv.write_text(data, encoding="utf-8")
            self.assertEqual(read_page(self.convert([self.csv], "xlsx").path).content[0], row)

    def test_completed_progress(self):
        for n in (2, 129):
            self.txt.write_text("a\n"*(n-1)+"b", encoding="utf-8")
            state = Progress("test")
            state.track(lambda: self.convert([self.txt], "docx"))
            self.assertEqual(state.value[1:3], (n, n))
        chars = len(self.csv.read_text(encoding="utf-8-sig"))
        for source, kind, n in [(self.pdf, "txt", 2), (self.xlsx, "csv", 3), (self.csv, "xlsx", chars)]:
            state = Progress("test")
            state.track(lambda: self.convert([source], kind))
            self.assertEqual(state.value[1:3], (n, n))

    def time_book(self, a, b, first, second):
        book(self.xlsx, {"Data": [{"A": a, "B": b}]})
        with ZipFile(self.xlsx) as z:
            parts = {k: z.read(k) for k in z.namelist()}
        key = "xl/worksheets/sheet1.xml"
        parts[key] = parts[key].replace(b'r="A1"', b'r="A1" s="1"').replace(b'r="B1"', b'r="B1" s="2"')
        parts["xl/styles.xml"] = (
            f'<styleSheet><numFmts><numFmt numFmtId="164" formatCode={quoteattr(first)}/>'
            f'<numFmt numFmtId="165" formatCode={quoteattr(second)}/></numFmts>'
            '<cellXfs><xf/><xf numFmtId="164"/><xf numFmtId="165"/></cellXfs></styleSheet>')
        with ZipFile(self.xlsx, "w") as z:
            for name, data in parts.items():
                z.writestr(name, data)

    def test_excel_time_before_date_and_elapsed_hours(self):
        self.time_book(46386.5, 1.5, "hh:mm dd.mm.yyyy", "[h]:mm:ss")
        for kind, delim in (("txt", "\t"), ("csv", ";")):
            for displayed, values in ((True, ["12:00 30.12.2026", "36:00:00"]), (False, ["46386,5", "1,5"])):
                path = self.convert([self.xlsx], kind, displayed=displayed).path
                self.assertEqual(path.read_text(encoding="utf-8-sig").strip().split(delim), values)
        with pdf.PdfDocument(self.convert([self.xlsx], "pdf").path) as doc:
            text = doc[0].get_textpage().get_text_bounded()
            self.assertIn("12:00 30.12.2026", text)
            self.assertIn("36:00:00", text)

    def test_excel_time_literals_and_fractional_seconds(self):
        self.time_book(0.520833333, 0.0007291667, 'hh"h"mm', "mm:ss.000")
        for kind, delim in (("txt", "\t"), ("csv", ";")):
            path = self.convert([self.xlsx], kind).path
            self.assertEqual(path.read_text(encoding="utf-8-sig").strip().split(delim), ["12h30", "01:03,000"])
        with pdf.PdfDocument(self.convert([self.xlsx], "pdf").path) as doc:
            text = doc[0].get_textpage().get_text_bounded()
            self.assertIn("12h30", text)
            self.assertIn("01:03,000", text)

    def test_excel_time_rounding_and_unknown_formats(self):
        from decimal import Decimal
        from docami.excel_styles import formatted
        for mask, value, expected in (('hh"H"mm', "0.520833333", "12H30"),
                                      ("mm:ss.000", "0.0007291667", "01:03,000"),
                                      ("mm:ss.000", "0.00069444444", "01:00,000"),
                                      ("hh:mm:ss.000", "0.50000125", "12:00:00,108"),
                                      ("h:mm:ss AM/PM", "0.7813078704", "6:45:05 PM"),
                                      ("mm:ss.0000", "0.125", "0,125"),
                                      ("hh:mm:ss.##", "0.125", "0,125"),
                                      ("[m]:ss", "2.5", "2,5")):
            with self.subTest(mask=mask):
                self.assertEqual(formatted(Decimal(value), mask), expected)

    def test_hidden_sheets_never_exported(self):
        for state in ("hidden", "veryHidden"):
            book(self.xlsx, {"Архив": [{"A": "Скрыто"}], "Итог": [{"A": "Видно"}]}, {"Архив": state})
            for kind in ("txt", "csv", "pdf"):
                with self.subTest(state=state, kind=kind):
                    with self.assertRaises(ReportError):
                        self.convert([self.xlsx], kind, sheet="Архив")
                    path = self.convert([self.xlsx], kind).path
                    if kind == "pdf":
                        with pdf.PdfDocument(path) as doc:
                            content = doc[0].get_textpage().get_text_bounded()
                    else:
                        content = path.read_text(encoding="utf-8-sig")
                    self.assertIn("Видно", content)
                    self.assertNotIn("Скрыто", content)

    def test_csv_roundtrip_and_limits(self):
        self.csv.write_text('Код;Текст;Пустая\n012;"Первая ""строка""\nВторая";\n007;А', encoding="cp1251")
        xlsx = self.convert([self.csv], "xlsx").path
        out = self.convert([xlsx], "csv").path
        self.assertEqual(read_page(out).content,
                         [["Код", "Текст", "Пустая"], ["012", 'Первая "строка"\nВторая', ""], ["007", "А", ""]])
        for text in ("Код;Текст\n1;"+"а"*32768, "a\x00b", "a,b\n1,\"bad", 'a;b\n1;"bad'):
            self.csv.write_text(text, encoding="utf-8")
            with self.assertRaises(ReportError):
                self.convert([self.csv], "xlsx")

    def test_excel_displayed_and_raw(self):
        book(self.xlsx, {"Лист": [{"A": 46386, "B": ("1/5", 0.2), "C": "=1+2", "D": "001", "F": 0}]})
        with ZipFile(self.xlsx) as z:
            parts = {k: z.read(k) for k in z.namelist()}
        key = "xl/worksheets/sheet1.xml"
        parts[key] = parts[key].replace(b'<sheetData>', b'<cols><col min="1" max="1" style="1"/></cols><sheetData>')
        parts[key] = parts[key].replace(b'r="B1"', b'r="B1" s="2"')
        parts["xl/styles.xml"] = (b'<styleSheet><cellXfs><xf/><xf numFmtId="14"/>'
                                  b'<xf numFmtId="9"/></cellXfs></styleSheet>')
        for date1904, date in ((False, "30.12.2026"), (True, "31.12.2030")):
            if date1904:
                parts["xl/workbook.xml"] = parts["xl/workbook.xml"].replace(
                    b"<sheets>", b'<workbookPr date1904="1"/><sheets>')
            with ZipFile(self.xlsx, "w") as z:
                for name, data in parts.items():
                    z.writestr(name, data)
            for kind, separator in (("txt", "\t"), ("csv", ";")):
                for displayed in (True, False):
                    with self.subTest(kind=kind, displayed=displayed, date1904=date1904):
                        result = self.convert([self.xlsx], kind, displayed=displayed)
                        row = result.path.read_text(encoding="utf-8-sig").strip().split(separator)
                        self.assertEqual(row[:2], [date, "20%"] if displayed else ["46386", "0,2"])
                        self.assertEqual(row[2:], ["'=1+2" if kind == "csv" else "=1+2", "001", "", "0"])
            result = self.convert([self.xlsx], "pdf")
            with pdf.PdfDocument(result.path) as doc:
                text = doc[0].get_textpage().get_text_bounded()
                self.assertIn(date, text)
                self.assertIn("20%", text)

    def test_pdf_copy_page_size_pixels_and_progress(self):
        writer = QPdfWriter(str(self.pdf))
        writer.setPageSize(QPageSize(QPageSize.A5))
        writer.setResolution(96)
        with QPainter(writer) as painter:
            painter.fillRect(25, 45, 80, 120, Qt.red)
            painter.drawText(120, 45, "Подпись")
            writer.setPageSize(QPageSize(QPageSize.A4))
            writer.newPage()
            painter.fillRect(100, 150, 320, 95, Qt.blue)
        del writer
        state = Progress("Копия")
        result = state.track(lambda: self.convert([self.pdf], "docx"))
        self.assertEqual(state.value[1:3], (2, 2))
        with ZipFile(result.path) as z, pdf.PdfDocument(self.pdf) as source:
            xml = ET.fromstring(z.read("word/document.xml"))
            sizes = xml.findall(".//{*}pgSz")
            self.assertEqual(len(sizes), 2)
            self.assertNotEqual(sizes[0].attrib, sizes[1].attrib)
            for i, page in enumerate(source):
                dims = page.get_size()
                self.assertEqual([int(v) for k, v in sizes[i].attrib.items() if k.endswith(("}w", "}h"))],
                                 [round(v*20) for v in dims])
                bitmap = page.render(scale=min(300/72, 3500/max(dims)), rev_byteorder=True)
                image = QImage(bitmap.buffer, bitmap.width, bitmap.height, bitmap.stride, QImage.Format_RGB888)
                self.assertEqual(read_page(result.path, i).content, image.convertToFormat(QImage.Format_RGB32))
                bitmap.close()
                page.close()

    def test_pdf_mode_and_reset(self):
        window = Window(self.root, restore=False)
        self.addCleanup(window.close)
        window.show()
        window.convert_link.click()
        page = window.conversion
        page.pick([self.pdf])
        self.assertTrue(page.keep_layout.isVisible())
        self.assertTrue(page.keep_layout.isChecked())
        page.action.click()
        wait(window)
        self.assertIsNotNone(page.preview.picture)
        page.preview.back.click()
        page.keep_layout.click()
        self.assertIsNone(page.result)
        page.action.click()
        wait(window)
        self.assertIn("222", page.page.content)
        page.preview.back.click()
        page.pick([self.pdf])
        self.assertTrue(page.keep_layout.isChecked())
        page.choose("txt")
        self.assertFalse(page.keep_layout.isVisible())

    def test_selection_and_save(self):
        result = self.convert([self.pdf], "jpg", first=2)
        self.assertEqual(result.path.suffix, ".jpg")
        with self.assertRaises(ReportError):
            self.convert([self.pdf], "png", first=4)
        dest = self.root/"Страница.jpg"
        self.assertEqual(save_result(result, dest), dest)
        with self.assertRaises(ReportError):
            save_result(result, dest)
        self.assertEqual(dest.read_bytes(), result.path.read_bytes())
        self.assertEqual(formats([dest, self.pdf]), ())
        copy = self.convert([dest, dest], "pdf")
        with pdf.PdfDocument(copy.path) as doc:
            self.assertEqual(len(doc), 2)
        scan = make_pdf(self.root/"Скан.pdf", [""])
        with self.assertRaisesRegex(ReportError, "слоя"):
            self.convert([scan], "editable")

    def test_engine_priority(self):
        def export(source, dest):
            self.assertNotEqual(source, self.docx)
            self.assertEqual(source.read_bytes(), self.docx.read_bytes())
            dest.write_bytes(self.pdf.read_bytes())
            return "Microsoft Word"
        with patch.object(office, "export_pdf", export):
            result = self.convert([self.docx], "pdf")
            self.assertEqual(result.engine, "Microsoft Word")
            self.assertEqual(result.path.read_bytes(), self.pdf.read_bytes())
        with patch.object(office, "installed", return_value=True), \
                patch.object(office.subprocess, "run", side_effect=OSError) as com:
            self.assertEqual(self.convert([self.xlsx], "pdf").engine, "Docami")
            com.assert_called_once()

            def corrupt(*args, env, **kwargs):
                Path(env["DOCAMI_TO"]).write_bytes(b"%PDF-damaged")
            with patch.object(office.subprocess, "run", corrupt):
                self.assertEqual(self.convert([self.docx], "pdf").engine, "Docami")
            with ZipFile(self.docx, "a") as archive:
                archive.writestr("word/vbaProject.bin", b"test")
            self.assertEqual(self.convert([self.docx], "pdf").engine, "Docami")
            other = book(self.root/"Связи.xlsx", {"Лист":[{"A":("WEBSERVICE(A2)",42)}]})
            self.assertFalse(office.passive_package(other))
            com.assert_called_once()

    def test_cancel_save_and_retry(self):
        window = Window(self.root, restore=False)
        self.addCleanup(window.close)
        errors = []
        window.error = errors.append
        window.show()
        window.convert_link.click()
        page = window.conversion
        drop(page.drop, [self.txt])
        page.examples.buttons[".pdf"].click()
        dest = self.txt.with_suffix(".pdf")
        with patch.object(QFileDialog, "getSaveFileName", side_effect=[("", ""), (str(dest), "")]) as ask:
            page.action.click()
            wait(window)
            self.assertFalse(errors)
            ask.assert_not_called()
            self.assertTrue(page.preview.isVisible())
            page.preview.save.click()
            self.assertTrue(page.preview.isVisible())
            self.assertEqual(Path(ask.call_args.args[2]), dest)
            self.assertTrue(page.result)
            self.assertFalse(dest.exists())
            with patch("docami.conversion_view.convert", side_effect=AssertionError):
                page.preview.back.click()
                page.action.click()
                page.preview.save.click()
                wait(window)
            self.assertTrue(page.saved)
            self.assertTrue(dest.read_bytes().startswith(b"%PDF-"))
            self.assertFalse(errors)

    def test_preview_navigation_and_save_failure(self):
        window = Window(self.root, restore=False)
        self.addCleanup(window.close)
        errors = []
        window.error = errors.append
        window.show()
        window.convert_link.click()
        page = window.conversion
        page.pick([self.pdf])
        for kind in ("docx", "png", "jpg"):
            page.choose(kind)
            page.action.click()
            wait(window)
            dialog = page.preview
            self.assertTrue(dialog.next.isEnabled())
            dialog.next.click()
            wait(window)
            self.assertEqual(dialog.index, 1)
            self.assertFalse(dialog.next.isEnabled())
            dialog.prev.click()
            wait(window)
            self.assertEqual(dialog.index, 0)
            dialog.zoom.click()
            self.assertTrue(dialog.actual)
            dialog.back.click()
        self.assertFalse(errors)
        existing = self.root/"original.zip"
        existing.write_bytes(b"keep")
        page.action.click()
        with patch.object(QFileDialog,"getSaveFileName", return_value=(str(existing), "")) as chooser:
            page.preview.save.click()
            wait(window)
            self.assertEqual(Path(chooser.call_args.args[2]), self.pdf.with_suffix(".zip"))
        self.assertEqual(existing.read_bytes(), b"keep")
        self.assertTrue(errors)
        self.assertTrue(page.preview.isVisible())
        self.assertTrue(page.result.path.exists())
        page.preview.reject()
        page.clear()

    def test_beta_and_format_icons(self):
        window = Window(self.root, restore=False)
        self.addCleanup(window.close)
        window.resize(900, 590)
        window.show()
        badge = window.convert_link.findChild(QLabel, "betaBadge")
        self.assertEqual(badge.text(), "Beta")
        self.assertEqual(window.convert_link.toolTip(), "Возможна нестабильная работа")
        self.assertEqual(len(window.findChildren(QLabel, "betaBadge")), 2)
        QTest.mouseClick(window.convert_link, Qt.LeftButton, pos=badge.geometry().center())
        self.assertEqual(window.pages.currentIndex(), 2)
        page = window.conversion
        icons = page.examples.icons
        self.assertEqual(set(icons), set(FORMATS) - {".jpg", ".doc"})
        photos = [self.root/("фото"+ext) for ext in (".png", ".jpg", ".jpeg")]
        for photo in photos:
            photo.touch()
        for dark in (True, False):
            window.appearance.choose(dark)
            QTest.qWait(300)
            self.assertGreaterEqual(badge.x() - window.convert_link.fontMetrics().horizontalAdvance(
                window.convert_link.text()) - window.convert_link.iconSize().width() - 26, 4)
            for paths in ([self.docx], [self.txt], [self.csv], [self.pdf], [self.xlsx],
                          *([photo] for photo in photos), []):
                page.pick(paths)
                wait(window)
                active = {{"editable": ".docx", "jpg": ".jpeg"}.get(k, "."+k)
                          for k in formats(paths)} if paths else set(icons)
                self.assertEqual(page.examples.active, active)
                for ext, (art, _) in icons.items():
                    self.assertTrue(art.isVisible())
                    image = art.pixmap().toImage()
                    alpha = image.pixelColor(image.width()//3, image.height()//4).alpha()
                    self.assertGreater(alpha, 0)
                    self.assertEqual(alpha == 255, ext in active)

    def test_navigation_and_theme(self):
        window = Window(self.root, restore=False)
        self.addCleanup(window.close)
        window.show()
        self.assertEqual(window.pages.currentIndex(), 0)
        self.assertTrue(window.compare_link.isVisible())
        self.assertTrue(window.convert_link.isVisible())
        self.assertEqual(window.compare_link.y(), window.convert_link.y())
        self.assertLess(window.home.x(), window.compare_link.x())
        self.assertLess(window.compare_link.x(), window.convert_link.x())
        self.assertFalse(hasattr(window, "documents"))
        self.assertTrue(window.appearance.system)
        window.resize(1600, 900)
        QApplication.processEvents()
        badge = window.convert_link.findChild(QLabel, "betaBadge")
        self.assertLess(badge.x(), 170)
        self.assertTrue(window.compare_link.isVisible())
        window.convert_link.click()
        self.assertTrue(window.convert_link.isChecked())
        self.assertEqual(window.pages.currentIndex(), 2)
        original = window.appearance.dark
        window.theme_button.click()
        QTest.qWait(350)
        self.assertIsNone(window.appearance.cover)
        self.assertNotEqual(original, window.appearance.dark)
        self.assertFalse(window.appearance.system)
        window.settings_button.click()
        self.assertTrue(window.appearance.isVisible())
        window.settings.sync()
        other = Window(self.root, restore=False)
        self.addCleanup(other.close)
        self.assertEqual(other.appearance.dark, not original)
        self.assertFalse(other.appearance.system)
        window.appearance.selector.setCurrentIndex(0)
        window.appearance.follow(Qt.ColorScheme.Dark)
        self.assertTrue(window.appearance.dark)
        window.appearance.follow(Qt.ColorScheme.Light)
        self.assertFalse(window.appearance.dark)
        QApplication.processEvents()
