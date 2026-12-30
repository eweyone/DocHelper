"""Только синтетические данные. Office и сеть в автотестах не требуются."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import pypdfium2 as pdf
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QLabel

from dochelper import office
from dochelper.conversion import FORMATS, convert, formats, save_result
from dochelper.convert_text import text_from_word, text_to_word, csv_to_excel
from dochelper.files import ReportError
from dochelper.window import Window
from dochelper.result_preview import read_page
from dochelper.xlsx import Workbook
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
        page.choices["csv"][0].click()
        self.assertEqual(page.sheet.currentData(), "Один")
        self.assertFalse(page.orientation.isVisible())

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
                Path(env["DOCHELPER_TO"]).write_bytes(b"%PDF-damaged")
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
        page.choices["pdf"][0].click()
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
            with patch("dochelper.conversion_view.convert", side_effect=AssertionError):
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
        window.documents.click()
        badge = window.convert_link.findChild(QLabel, "betaBadge")
        self.assertEqual(badge.text(), "Beta")
        self.assertEqual(window.convert_link.toolTip(), "Возможна нестабильная работа")
        self.assertEqual(len(window.findChildren(QLabel, "betaBadge")), 3)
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
                          *([photo] for photo in photos), photos, []):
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
        self.assertFalse(window.compare_link.isVisible())
        self.assertTrue(window.appearance.auto.isChecked())
        window.documents.click()
        self.assertTrue(window.compare_link.isVisible())
        window.convert_link.click()
        window.documents.click()
        self.assertEqual(window.pages.currentIndex(), 2)
        original = window.appearance.dark
        window.theme_button.click()
        QTest.qWait(350)
        self.assertIsNone(window.appearance.cover)
        self.assertNotEqual(original, window.appearance.dark)
        self.assertFalse(window.appearance.auto.isChecked())
        window.settings_button.click()
        self.assertTrue(window.appearance.isVisible())
        window.settings.sync()
        other = Window(self.root, restore=False)
        self.addCleanup(other.close)
        self.assertEqual(other.appearance.dark, not original)
        self.assertFalse(other.appearance.system)
        window.appearance.auto.click()
        window.appearance.follow(Qt.ColorScheme.Dark)
        self.assertTrue(window.appearance.dark)
        window.appearance.follow(Qt.ColorScheme.Light)
        self.assertFalse(window.appearance.dark)
        QApplication.processEvents()
