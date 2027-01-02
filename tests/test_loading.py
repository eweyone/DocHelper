"""Проверки экранов ожидания на синтетических файлах и локальной имитации обновления."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch

from test_documents import pdf, setUpModule, word
from test_parallel import examples, book
from ui_helpers import ROOT, wait
from PySide6.QtCore import QSizeF
from PySide6.QtGui import QPageSize, QPainter, QPdfWriter
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QPushButton

from docami.shell import Job
from docami.change_info import STYLE
from docami.update_view import UpdatePage
from docami.updates import Release
from docami.window import Window


class LoadingTests(unittest.TestCase):
    def test_batch_loading_cancel_and_restore(self):
        w = self.window
        w.convert_link.click()
        w.conversion.batch_mode.click()
        panel = w.conversion.batch
        path = self.root/"Текст.txt"
        path.write_text("test", encoding="utf-8")
        panel.add([path, path])
        run = Job.run
        release = Event()

        def delayed(job):
            release.wait(8)
            run(job)

        with patch.object(Job, "run", delayed):
            panel.start.click()
            try:
                self.assertTrue(panel.skeleton.isVisible())
                self.assertTrue(panel.loading.timer.isActive())
                self.assertTrue(panel.cancel.isEnabled())
                self.assertFalse(panel.inputs.isEnabled())
                panel.cancel.click()
            finally:
                release.set()
                wait(w)
        self.assertFalse(panel.loading.timer.isActive())
        self.assertFalse(panel.save.isEnabled())
        self.assertIn("Отменено — 2", panel.status.text())
        panel.again.click()
        self.assertTrue(panel.start.isEnabled())

    def setUp(self):
        tmp = TemporaryDirectory(dir=ROOT/"output")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.window = Window(self.root, restore=False)
        self.addCleanup(self.window.close)
        self.errors = []
        self.window.error = self.errors.append
        self.window.show()
        self.window.compare_link.click()
        self.page = self.window.document_comparison

    def capture(self, widget, name, *, ready=False):
        QApplication.processEvents()
        if os.getenv("DOCAMI_SCREENSHOTS"):
            QTest.qWait(60 if ready else 640)
            prefix = "ready-" if ready else "loading-"
            self.assertTrue(widget.grab().save(str(ROOT/"output"/(prefix+name+".png"))))

    def during_job(self, button, name, skeleton, widget=None):
        # Удерживаем только тестовый поток до снимка, затем выполняем настоящую операцию.
        release = Event()
        run = Job.run

        def delayed(job):
            release.wait(10)
            run(job)

        with patch.object(Job, "run", delayed):
            button.click()
            try:
                self.assertIsNotNone(self.window.job)
                self.assertTrue(skeleton.isVisible())
                self.assertTrue(skeleton.timer.isActive())
                self.assertFalse(self.window.pages.isEnabled())
                self.capture(widget or self.window, name)
                if skeleton is self.page.loading:
                    for width, height in ((900,590), (1150,800)):
                        self.window.resize(width, height)
                        QApplication.processEvents()
                        self.assertEqual(skeleton.size(), self.page.canvas.size())
                        self.assertEqual(self.window.pages.currentWidget().horizontalScrollBar().maximum(), 0)
                        self.assertTrue(all(v.isVisible() for v in self.page.views))
                        self.assertTrue(all(d.summary.isVisible() for d in self.page.drops))
                        if width == 900 and name == "mixed":
                            self.capture(self.window, "compact")
            finally:
                release.set()
                wait(self.window)
        self.assertFalse(skeleton.isVisible())
        self.assertFalse(skeleton.timer.isActive())
        self.assertTrue(self.window.pages.isEnabled())

    def test_comparisons_and_export(self):
        p = self.page
        a = word(self.root/"Договор.docx", ["Срок поставки", "В течение 10 рабочих дней."])
        b = word(self.root/"Новая редакция.docx", ["Срок поставки", "В течение 15 рабочих дней."])
        c = pdf(self.root/"Договор.pdf", ["Срок поставки 10 дней."])
        d = pdf(self.root/"Новая редакция.pdf", ["Срок поставки 15 дней."])
        x, y, t, u = examples(self.root)
        for name, files in (("word",[a,b]), ("pdf",[c,d]), ("excel",[x,y]),
                            ("text",[t,u]), ("mixed",[a,d])):
            with self.subTest(name=name):
                p.pick(0, files)
                self.during_job(p.start, name, p.loading)
                self.assertFalse(self.errors)
                self.assertTrue(p.bar.isVisible())
                self.assertTrue(p.changes)
                self.assertEqual(bool(p.parallel.result), name in ("excel","text"))
                self.capture(self.window, name, ready=True)
        self.window.resize(900, 590)
        self.capture(self.window, "compact", ready=True)
        self.window.resize(1150, 800)
        self.assertTrue(p.export.isVisible())
        with TemporaryDirectory() as dest, patch.object(QFileDialog, "getSaveFileName") as chooser:
            target = Path(dest)/"Копия.docx"
            chooser.return_value = str(target), ""
            self.during_job(p.export, "export", p.saving)
            chooser.assert_not_called()
            self.capture(p.pdf_preview, "export", ready=True)
            p.pdf_preview.save.click()
            wait(self.window)
            self.assertEqual(Path(chooser.call_args.args[2]).parent, d.parent)
            self.assertTrue(target.is_file())
            self.assertFalse(self.errors)
            self.assertTrue(p.export.isVisible())
            hint = p.hint.text()
            p.export.click()
            wait(self.window)
            self.during_job(p.pdf_preview.save, "export-error", p.pdf_preview.loading)
            self.assertTrue(self.errors)
            self.assertTrue(p.pdf_preview.isVisible())
            p.pdf_preview.reject()
            self.assertEqual(p.hint.text(), hint)
            self.assertTrue(p.export.isVisible())

    def test_xml_comparison(self):
        p = self.page
        files = [self.root/"Каталог.xml", self.root/"Новая редакция.xml"]
        for file, price, count in zip(files, (120, 150), (4, 6)):
            file.write_text(f'<Каталог>\n  <Товар код="101">\n    <Название>Блокнот</Название>\n'
                            f'    <Цена>{price}</Цена>\n    <Количество>{count}</Количество>\n'
                            '  </Товар>\n</Каталог>', encoding="utf-8")
        p.pick(0, files)
        self.during_job(p.start, "xml", p.loading)
        self.assertFalse(self.errors)
        self.assertEqual(len(p.changes), 2)
        self.assertIn("/Каталог/Товар/Цена", p.kind.toolTip())
        self.capture(self.window, "xml", ready=True)
        other = self.root/"Текст.txt"
        other.touch()
        p.pick(0, [other])
        self.assertTrue(self.errors.pop())
        self.assertEqual(p.paths, files)
        self.assertEqual(len(p.changes), 2)
        files[1].write_bytes(b"<broken>")
        p.pick(0, files)
        self.during_job(p.start, "xml-error", p.loading)
        self.assertIn("XML", self.errors.pop())
        self.assertTrue(p.start.isEnabled())
        self.assertFalse(p.bar.isVisible())

    def test_failed_comparison(self):
        p = self.page
        path = self.root/"Повреждённый.pdf"
        path.write_bytes(b"broken")
        p.pick(0, [path, path])
        self.during_job(p.start, "invalid", p.loading)
        self.assertTrue(self.errors)
        self.assertFalse(p.bar.isVisible())
        self.assertTrue(p.start.isEnabled())
        self.assertTrue(all(d.prompt.isVisible() for d in p.drops))

    def test_convert_loading_and_error(self):
        self.window.convert_link.click()
        page = self.window.conversion
        src = self.root/"Письмо.txt"
        src.write_text("Программа встречи\n\n10:00   Знакомство с проектом\n10:30   Обсуждение плана\n11:00   Вопросы и ответы", encoding="utf-8")
        page.pick([src])
        page.examples.buttons[".pdf"].click()
        with patch.object(QFileDialog, "getSaveFileName", return_value=("", "")) as chooser:
            self.during_job(page.action, "conversion", page.loading)
            self.assertTrue(page.result)
            chooser.assert_not_called()
            self.capture(page.preview, "conversion", ready=True)
            page.preview.save.click()
            page.preview.back.click()
            page.clear()
            src.write_bytes(b"bad\x00file")
            page.pick([src])
            self.during_job(page.action, "conversion-error", page.loading)
            self.assertTrue(self.errors)
            self.assertTrue(page.action.isEnabled())
            self.assertIsNone(page.result)
            self.capture(self.window, "conversion-error", ready=True)
            chooser.assert_called_once()

    def test_excel_export_modes(self):
        source = book(self.root/"Данные.xlsx", {"Цены": [{"A": "Код", "B": "Цена"}, {"A": "003", "B": 23}]})
        self.window.convert_link.click()
        self.window.resize(900, 590)
        p = self.window.conversion
        p.pick([source])
        wait(self.window)
        self.assertFalse(p.displayed.isVisible())
        p.choose("csv")
        self.assertTrue(p.displayed.isChecked())
        self.assertTrue(p.displayed.isVisible())
        self.during_job(p.action, "values", p.loading)
        self.assertFalse(self.errors)
        self.capture(p.preview, "values", ready=True)
        p.preview.back.click()
        p.displayed.click()
        self.assertIsNone(p.result)
        p.choose("txt")
        self.assertFalse(p.displayed.isChecked())
        self.assertIn("Исходные", p.hint.text())
        self.assertEqual(self.window.pages.currentWidget().verticalScrollBar().maximum(), 0)
        source.write_bytes(b"bad")
        self.during_job(p.action, "values-error", p.loading)
        self.assertTrue(self.errors)
        self.assertTrue(p.action.isEnabled())
        self.assertFalse(p.displayed.isChecked())

    def test_comparison_export_dialog(self):
        first, second = self.root/"Было.txt", self.root/"Стало.txt"
        first.write_text("Цена 100\nСрок 10\nГород", encoding="utf-8")
        second.write_text("Цена 120\nСрок  10\nГород", encoding="utf-8")
        p = self.page
        self.window.resize(900, 590)
        p.pick(0, [first, second])
        self.assertFalse(p.results.isVisible())
        p.start.click()
        wait(self.window)
        self.assertEqual(len(p.changes), 2)
        p.bar.filters[STYLE].click()
        self.assertEqual(len(p.changes), 1)
        for dark in (True, False):
            self.window.appearance.choose(dark)
            QTest.qWait(310)
            p.results.click()
            dialog = p.export_dialog
            QApplication.processEvents()
            self.assertEqual(dialog.formats.active, {".xlsx", ".pdf", ".html"})
            for ext, (art, caption) in dialog.formats.icons.items():
                self.assertTrue(caption.isVisible())
                self.assertLessEqual(caption.geometry().bottom(), dialog.formats.buttons[ext].height())
                self.assertFalse(art.pixmap().isNull())
            self.capture(dialog, "options-dark" if dark else "options-light", ready=True)
            if dark:
                dialog.reject()
        with TemporaryDirectory() as destination, patch.object(QFileDialog, "getSaveFileName") as chooser:
            dialog.visible.click()
            self.during_job(dialog.action, "comparison-export", dialog.loading, dialog)
            self.assertFalse(self.errors)
            chooser.assert_not_called()
            preview = dialog.preview
            self.assertTrue(preview.isVisible())
            self.assertEqual(preview.view.rowCount(), 1)
            self.capture(preview, "comparison-export", ready=True)
            preview.back.click()
            dialog.visible.click()
            dialog.fragments.click()
            dialog.formats.buttons[".xlsx"].click()
            dialog.action.click()
            wait(self.window)
            self.assertEqual(dialog.preview.view.rowCount(), 2)
            self.assertEqual(dialog.preview.view.columnCount(), 4)
            dialog.preview.back.click()
            with patch("docami.export_view.write_comparison", side_effect=OSError("test")):
                self.during_job(dialog.action, "comparison-export-error", dialog.loading, dialog)
                self.assertTrue(self.errors.pop())
                self.assertTrue(dialog.action.isEnabled())
                self.assertIsNone(dialog.temp)
            dialog.formats.buttons[".pdf"].click()
            dialog.action.click()
            wait(self.window)
            self.assertIsNotNone(dialog.preview.picture)
            chooser.return_value = "", ""
            dialog.preview.save.click()
            self.assertEqual(Path(chooser.call_args.args[2]).parent, self.root)
            target = Path(destination)/"Сравнение.pdf"
            chooser.return_value = str(target), ""
            dialog.preview.save.click()
            wait(self.window)
            self.assertTrue(target.read_bytes().startswith(b"%PDF-"))
            self.assertEqual(len(p.changes), 1)
            self.assertFalse(self.errors)
        p.clear()
        self.assertFalse(p.results.isVisible())

    def test_card_border_around_illustration(self):
        w = self.window
        w.home.click()
        cards = w.findChildren(QPushButton, "toolCard")
        self.assertEqual(len(cards), 3)
        for dark, border in ((True, "#777777"), (False, "#788dea")):
            w.appearance.choose(dark)
            QTest.qWait(350)
            for card in cards:
                QTest.mouseMove(card, card.rect().center())
                QApplication.processEvents()
                image = card.grab().toImage()
                width, height = image.width(), image.height()
                for x, y in ((width//2, 0), (0, height//4), (width-1, height//4),
                             (0, height*3//4), (width//2, height-1)):
                    self.assertEqual(image.pixelColor(x, y).name(), border)
            self.capture(w, "home-dark" if dark else "home-light", ready=True)

    def test_winter_visibility_and_preferences(self):
        w = self.window
        self.assertFalse(w.winter.timer.isActive())
        w.home.click()
        QApplication.processEvents()
        self.assertTrue(w.winter.timer.isActive())
        image = w.winter.grab().toImage()
        QTest.qWait(220)
        self.assertNotEqual(w.winter.grab().toImage(), image)
        w.compare_link.click()
        self.assertFalse(w.winter.timer.isActive())
        w.open_settings()
        w.appearance.winter.click()
        w.home.click()
        self.assertFalse(w.winter.isVisible())
        w.settings.sync()
        other = Window(self.root, restore=False)
        self.addCleanup(other.close)
        other.show()
        self.assertFalse(other.winter.isVisible())
        self.assertFalse(other.appearance.winter.isChecked())

    def test_pdf_layout_and_scan_error(self):
        source = pdf(self.root/"Скан.pdf", [""])
        self.window.convert_link.click()
        p = self.window.conversion
        p.pick([source])
        self.during_job(p.action, "pdf-word", p.loading)
        self.capture(p.preview, "pdf-word", ready=True)
        self.assertFalse(self.errors)
        p.preview.back.click()
        p.keep_layout.click()
        self.during_job(p.action, "scan-error", p.loading)
        self.assertIn("слоя", self.errors.pop())
        self.assertTrue(p.keep_layout.isEnabled())
        p.keep_layout.click()
        self.assertTrue(p.action.isEnabled())

    def test_linked_pages(self):
        files = [self.root/"Краткая версия.pdf", self.root/"Полная версия.pdf"]
        for path, heights in zip(files, ((600, 1200, 780), (1250, 580, 780, 740))):
            writer = QPdfWriter(str(path))
            writer.setResolution(72)
            with QPainter() as painter:
                for i, height in enumerate(heights):
                    writer.setPageSize(QPageSize(QSizeF(540, height), QPageSize.Point))
                    if not i:
                        painter.begin(writer)
                    else:
                        writer.newPage()
                    for y in range(45, height-40, 54):
                        painter.drawText(38, y, f"Страница {i+1}     Раздел {y//54+1}     Условия договора")
                painter.end()
            del writer
        p = self.page
        p.pick(0, files)
        self.during_job(p.start, "scroll", p.loading)
        self.assertFalse(self.errors)
        left, right = p.views
        bars = [v.verticalScrollBar() for v in p.views]
        self.assertEqual(len(left.slots), 4)
        for zoom in (1, 1.5):
            p.scale.setCurrentIndex(p.scale.findData(zoom))
            QApplication.processEvents()
            self.assertLessEqual(abs(bars[0].maximum()-bars[1].maximum()), 1)
            for n, shorter in enumerate((left, right)):
                scale = shorter.transform().m22()
                y = round(shorter.pages[n].bottom()*scale-shorter.viewport().height()+95)
                bars[n].setValue(y)
                self.assertEqual(bars[0].value(), bars[1].value())
                def bottom():
                    return shorter.mapFromScene(shorter.pages[n].bottomLeft()+shorter.page_offset(n)).y()
                edge = bottom()
                self.assertLess(edge, shorter.viewport().height())
                bars[1-n].setValue(y+45)
                self.assertAlmostEqual(bottom(), edge, delta=1)
                if not n and zoom == 1:
                    self.capture(self.window, "scroll", ready=True)
                bars[n].setValue(round(shorter.slots[n+1].top()*scale))
                for view in p.views:
                    self.assertLessEqual(abs(view.mapFromScene(view.pages[n+1].topLeft()).y()), 1)
            bars[1].setValue(bars[1].maximum())
            self.assertAlmostEqual(bars[0].value(), bars[0].maximum(), delta=1)
            bars[0].setValue(0)
            self.assertEqual(bars[1].value(), 0)
        p.sync.click()
        self.assertEqual(len(left.slots), 3)
        bars[0].setValue(150)
        self.assertEqual(bars[1].value(), 0)
        p.sync.click()
        self.assertEqual(bars[0].value(), bars[1].value())

    def test_install_progress_only_in_settings(self):
        from docami import installer
        from docami.progress import report
        w = self.window
        c = w.updates
        panel = w.update_page
        c.installed = c.ready = True
        c.source = self.root
        c.available = Release(1, "0.5.3b", 54000000, "0"*64, "Пример локального обновления.")
        w.open_settings(True)
        c.changed.emit()
        with patch.object(installer, "begin", side_effect=installer.UpdateError("Повреждён файл")):
            panel.action.click()
            wait(w)
        self.assertEqual(self.errors, ["Повреждён файл"])
        self.assertTrue(w.isVisible())
        self.assertFalse(panel.meter.isVisible())
        self.assertEqual(panel.action.text(), "Загрузить")
        c.ready = True
        c.changed.emit()
        started, resume = Event(), Event()

        def prepare(*args):
            report("Подготавливаем установку", 34560000, 54000000, "МБ")
            started.set()
            resume.wait(8)

        with patch.object(installer, "begin", side_effect=prepare), patch.object(w, "close") as close:
            panel.action.click()
            try:
                self.assertTrue(started.wait(3))
                self.assertTrue(panel.meter.isVisible())
                self.assertFalse(panel.action.isVisible())
                self.assertFalse(w.pages.isEnabled())
                self.capture(w, "install")
                close.assert_not_called()
            finally:
                resume.set()
                wait(w)
            close.assert_called_once()

    def test_update_placeholders(self):
        c = self.window.updates
        c.installed = True
        c.source = self.root
        panel = UpdatePage(c)
        self.addCleanup(panel.close)
        panel.show()
        c.busy = True
        c.status = "Проверяю наличие обновлений…"
        c.changed.emit()
        self.capture(panel, "check")
        self.assertTrue(panel.pending_notes.timer.isActive())
        self.assertFalse(panel.action.isVisible())
        self.assertFalse(hasattr(panel, "pending_action"))
        self.assertFalse(self.page.loading.isVisible())
        c.available = Release(1, "1.0.0b", 54000000, "0"*64, "Пример локального обновления для проверки интерфейса.")
        c.busy = False
        c.status = "Подпись выпуска проверена."
        c.changed.emit()
        self.capture(panel, "check", ready=True)
        c.busy = True
        c.downloading = True
        c.status = "Загружаю и проверяю файлы…"
        c.progress.value = ("Скачиваем обновление", 40500000, 54000000, "МБ")
        c.changed.emit()
        self.capture(panel, "download")
        self.assertTrue(panel.notes.isVisible())
        self.assertFalse(panel.pending_notes.timer.isActive())
        self.assertFalse(panel.action.isVisible())
        panel.meter.grab()
        self.assertIn("38,6 из 51,5 МБ", panel.meter.accessibleName())
        self.assertIn("75 %", panel.meter.accessibleName())
        c.busy = False
        c.ready = True
        c.status = "Подпись и файл проверены. Можно установить обновление."
        c.changed.emit()
        self.capture(panel, "download", ready=True)
        self.assertFalse(panel.meter.timer.isActive())
        self.assertTrue(panel.action.isVisible())
