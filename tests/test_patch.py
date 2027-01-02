"""Проверки 0.5.1b. Вместо профиля, рабочего стола и оригиналов — временные данные."""
from io import BytesIO
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PySide6.QtCore import QFile
from PySide6.QtWidgets import QApplication, QFileDialog, QLabel, QMessageBox

from docami import installer, legacy_word, windows_brand
from docami.files import ReportError
from docami.progress import Progress, report
from docami.setup_view import SetupDialog, start_installed
from docami.window import Window
from test_documents import setUpModule, pdf, word
from ui_helpers import drop, wait


def streams(text):
    data = text.encode("utf-16le")
    header = bytearray(1024)
    struct.pack_into("<HH", header, 0, 0xa5ec, 0xc1)
    struct.pack_into("<I", header, 76, len(data)//2)
    struct.pack_into("<II", header, 418, 0, 21)
    clx = struct.pack("<BIIIHIH", 2, 16, 0, len(data)//2, 0, len(header), 0)
    return bytes(header)+data, clx


class PatchTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.home = self.root/"profile"
        self.desktop = self.root/"desktop"
        self.desktop.mkdir()

    def test_setup_required_and_existing(self):
        with patch("docami.setup_view.SetupDialog.exec", return_value=0) as prompt, \
                patch.object(installer, "launch") as launch:
            start_installed(self.home)
            prompt.assert_called_once()
            launch.assert_not_called()
            self.home.mkdir()
            target = self.home/installer.NAME
            target.write_bytes(b"existing")
            start_installed(self.home)
            launch.assert_called_once_with(target)
            prompt.assert_called_once()

    def test_first_install(self):
        for desktop in (False, True):
            home = self.home/str(desktop)
            dialog = SetupDialog(home)
            self.addCleanup(dialog.close)
            self.assertTrue(any("исключительно на вашем компьютере" in x.text()
                                for x in dialog.findChildren(QLabel)))
            dialog.option.setChecked(desktop)
            dialog.show()
            with patch("docami.setup_view.QStandardPaths.writableLocation", return_value=str(self.desktop)), \
                    patch.object(installer.windows_registration, "refresh") as refresh, \
                    patch.object(installer, "launch") as launch, patch.object(QMessageBox, "warning") as warn:
                dialog.action.click()
                self.assertIsNotNone(dialog.job)
                wait(dialog)
                warn.assert_not_called()
                refresh.assert_called_once_with(home/installer.NAME)
                launch.assert_called_once_with(home/installer.NAME)
            self.assertEqual((self.desktop/"Docami.lnk").exists(), desktop)
            self.assertEqual(dialog.result(), 1)

    def test_migrate_only_owned_link(self):
        self.home.mkdir()
        target = self.home/installer.NAME
        target.write_bytes(b"old")
        old = self.desktop/"DocHelper.lnk"
        self.assertTrue(QFile.link(str(target), str(old)))
        windows_brand.shortcut(self.desktop, target, create=False)
        self.assertFalse(old.exists())
        link = self.desktop/"Docami.lnk"
        self.assertTrue(windows_brand.points_to(link, target))
        for value in (windows_brand.APP_ID, windows_brand.ICON):
            self.assertIn(value.encode("utf-16le"), link.read_bytes())

    def test_progress(self):
        meter = Progress("Чтение")
        meter.track(lambda: report("Запись", 12, 24, "МБ"))
        report("Другая задача")
        self.assertEqual(meter.value, ("Запись", 12, 24, "МБ"))

    def test_doc_streams(self):
        binary, table = streams("Счёт \x13 FIELD \x14125\x15\rТекст\r")
        self.assertEqual(legacy_word.main_text(binary, table), "Счёт 125\nТекст")
        with self.assertRaises(ReportError):
            legacy_word.main_text(binary, table[:-1])
        with self.assertRaises(ReportError):
            legacy_word.main_text(binary[:1024], table)

    def test_word_legacy_pairs_and_conversions(self):
        doc = self.root/"Письмо.DOC"
        doc.write_bytes(b"test")
        other = word(self.root/"Документ.docx", ["Срок 11"])
        portable = pdf(self.root/"Документ.pdf", ["Срок 11"])
        binary, table = streams("Срок 10\r")
        mock = self.enterContext(patch.object(legacy_word.olefile, "OleFileIO"))
        stream = mock.return_value.__enter__.return_value.openstream
        stream.side_effect = lambda name: BytesIO(binary if name == "WordDocument" else table)
        self.enterContext(patch("docami.office.installed", return_value=False))
        window = Window(self.home, restore=False)
        self.addCleanup(window.close)
        errors = []
        window.error = errors.append
        window.show()
        window.compare_link.click()
        comp = window.document_comparison
        drop(comp.drops[0], [doc])
        self.assertEqual(comp.drops[1].strip.active, {".pdf", ".docx"})
        for path in (doc, other, portable):
            comp.pick(0, [doc, path])
            comp.start.click()
            wait(window)
            self.assertFalse(errors)
            self.assertEqual(bool(comp.changes), path != doc)
        window.convert_link.click()
        page = window.conversion
        page.pick([doc])
        self.assertEqual(page.examples.active, {".docx", ".pdf", ".txt"})
        with patch.object(QFileDialog, "getSaveFileName") as save:
            for kind in ("docx", "txt", "pdf"):
                page.choose(kind)
                page.action.click()
                wait(window)
                self.assertFalse(errors)
                self.assertTrue(page.preview.isVisible())
                self.assertEqual(page.suggested, doc.with_suffix("."+kind))
                page.preview.reject()
            save.assert_not_called()
        self.assertEqual(doc.read_bytes(), b"test")

    def test_centered(self):
        window = Window(self.home, restore=False)
        self.addCleanup(window.close)
        window.show()
        window.convert_link.click()
        page = window.conversion
        for width in (900, 1150, 1920, 2560):
            window.resize(width, 590 if width == 900 else 800)
            QApplication.processEvents()
            self.assertEqual(window.pages.currentWidget().horizontalScrollBar().maximum(), 0)
            middle = page.single.rect().center().x()
            self.assertLessEqual(abs(page.examples.geometry().center().x()-middle), 1)
            self.assertTrue(page.drop.rect().contains(page.drop.browse.geometry()))
            self.assertLessEqual(page.drop.height(), 84)
