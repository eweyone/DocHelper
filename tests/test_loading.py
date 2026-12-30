"""Проверки экранов ожидания на синтетических файлах и локальной имитации обновления."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch

from test_documents import pdf, setUpModule, word
from test_parallel import examples
from ui_helpers import ROOT, wait
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog

from dochelper.shell import Job
from dochelper.update_view import UpdatePage
from dochelper.updates import Release
from dochelper.window import Window


class LoadingTests(unittest.TestCase):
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
        if os.getenv("DOCHELPER_SCREENSHOTS"):
            QTest.qWait(60 if ready else 640)
            prefix = "ready-" if ready else "loading-"
            self.assertTrue(widget.grab().save(str(ROOT/"output"/(prefix+name+".png"))))

    def during_job(self, button, name, skeleton):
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
                self.capture(self.window, name)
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
        page.choices["pdf"][0].click()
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
        self.assertTrue(panel.pending_action.timer.isActive())
        self.assertFalse(self.page.loading.isVisible())
        c.available = Release(1, "1.0.0b", 54000000, "0"*64, "Пример локального обновления для проверки интерфейса.")
        c.busy = False
        c.status = "Подпись выпуска проверена."
        c.changed.emit()
        self.capture(panel, "check", ready=True)
        c.busy = True
        c.downloading = True
        c.status = "Загружаю и проверяю файлы…"
        c.progress.value = ("Загрузка обновления", 40500000, 54000000, "МБ")
        c.changed.emit()
        self.capture(panel, "download")
        self.assertTrue(panel.notes.isVisible())
        self.assertFalse(panel.pending_notes.timer.isActive())
        self.assertTrue(panel.pending_action.isVisible())
        c.busy = False
        c.ready = True
        c.status = "Подпись и файл проверены. Можно установить обновление."
        c.changed.emit()
        self.capture(panel, "download", ready=True)
        self.assertFalse(panel.pending_action.timer.isActive())
        self.assertTrue(panel.action.isVisible())
