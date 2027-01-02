"""Пользовательские пути очереди и PDF в Qt offscreen. Только синтетика."""
import hashlib
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch

from test_documents import setUpModule, pdf
from ui_helpers import drop, wait, ROOT
import pypdfium2 as reader
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPdfWriter
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog

from docami import conversion
from docami.window import Window
from docami.shell import Job


def digest(path):
    return hashlib.sha256(path.read_bytes()).digest()


def texts(path):
    with reader.PdfDocument(path) as book:
        return [page.get_textpage().get_text_bounded() for page in book]


def example(path, titles):
    writer = QPdfWriter(str(path))
    writer.setResolution(96)
    with QPainter(writer) as painter:
        for i, title in enumerate(titles):
            if i:
                writer.newPage()
            painter.fillRect(40, 45, 644, 122, QColor("#e4f0ff"))
            painter.setPen(QColor("#175da6"))
            painter.setFont(QFont("Segoe UI", 13))
            painter.drawText(65, 87, "ОБРАЗЕЦ   /   ПРОЕКТНАЯ ДОКУМЕНТАЦИЯ")
            painter.setFont(QFont("Segoe UI", 26, QFont.DemiBold))
            painter.drawText(64, 139, title)
            for n, line in enumerate(("Описание работ", "Материалы", "Сроки", "Примечания")):
                y = 240+n*166
                painter.setFont(QFont("Segoe UI", 17))
                painter.drawText(48, y, f"0{n+1}     {line}")
                for j, width in enumerate((610, 540, 420)):
                    painter.fillRect(48, y+26+23*j, width-18*i, 8, QColor("#dce2e9"))
            painter.setFont(QFont("Segoe UI", 13))
            painter.drawText(48, 980, f"Тестовый документ   /   Страница {i+1}")
    return path


class BatchViewTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.dest = self.root/"out"
        self.dest.mkdir()
        self.w = Window(self.root, restore=False)
        self.addCleanup(self.w.close)
        self.errors = []
        self.w.error = self.errors.append
        self.w.resize(900, 590)
        self.w.show()
        self.a = pdf(self.root/"Заявление.pdf", ["Statement 1", "Statement 2"])
        self.b = pdf(self.root/"Приложение.pdf", ["Appendix 3"])
        self.files = []
        for marker in "AB":
            folder = self.root/marker
            folder.mkdir()
            path = folder/"Акт.txt"
            path.write_text(f"Marker {marker}", encoding="utf-8")
            self.files.append(path)
        self.originals = {p: digest(p) for p in [self.a, self.b, *self.files]}
        self.enterContext(patch("docami.office.installed", return_value=False))

    def tearDown(self):
        self.assertFalse(self.errors)
        self.assertEqual(self.originals, {p: digest(p) for p in self.originals})

    def test_layout_themes_and_previews(self):
        examples = [example(self.root/"План.pdf", ["План работ", "Программа выезда"]),
                    example(self.root/"Схема.pdf", ["Порядок проверки"])]
        def capture(name, widget=None):
            QApplication.processEvents()
            canvas = self.w.pages.currentWidget()
            self.assertEqual(canvas.horizontalScrollBar().maximum(), 0, name)
            self.assertEqual(canvas.verticalScrollBar().maximum(), 0, name)
            self.assertLessEqual(self.w.width(), width)
            if os.getenv("DOCAMI_BATCH_SCREENSHOTS"):
                folder = ROOT/"output"/"qa-ux2-batch"/f"{theme}-{width}"
                folder.mkdir(parents=True, exist_ok=True)
                self.assertTrue((widget or self.w).grab().save(str(folder/(name+".png"))))

        for theme in ("light", "dark"):
            self.w.appearance.choose(theme == "dark")
            QTest.qWait(310)
            for width, height in ((900,590), (1150,800)):
                self.w.resize(width, height)
                self.w.home.click()
                capture("home")
                for kind in ("batch", "split"):
                    p = self.batch() if kind == "batch" else self.editor()
                    capture(kind+"-empty")
                    drop(p.drop, examples if p.pdf else [*self.files, examples[0]])
                    wait(self.w)
                    if kind == "split":
                        p.method.setCurrentIndex(1)
                        p.ranges.setText("1")
                    if kind == "batch":
                        drop(p.drop, [self.root/"Данные.csv"])
                        capture("batch-incompatible")
                        viewport = p.inputs.viewport().grab().toImage()
                        row = p.inputs.visualItemRect(p.inputs.item(3, 0))
                        color = viewport.pixelColor(int((row.right()-8)*viewport.devicePixelRatio()),
                                                    int(row.center().y()*viewport.devicePixelRatio()))
                        self.assertGreater(color.red(), color.green()+10, theme)
                        p.inputs.cellWidget(3, 3).layout().itemAt(1).widget().click()
                        self.assertEqual(p.common.currentData(), "docx")
                    if kind == "split":
                        p.pages.click()
                        wait(self.w)
                        capture("pdf-pages", p.preview)
                        p.preview.back.click()
                    capture(kind+"-input")
                    release = Event()
                    run = Job.run

                    def delayed(job):
                        release.wait(10)
                        run(job)

                    with patch.object(Job, "run", delayed):
                        p.start.click()
                        try:
                            self.assertTrue(p.loading.timer.isActive())
                            capture(kind+"-loading")
                        finally:
                            release.set()
                            wait(self.w)
                    self.assertTrue(p.save.isEnabled())
                    capture(kind+"-ready")
                    p.open_preview.click()
                    wait(self.w)
                    capture(kind+"-preview", p.preview)
                    p.preview.back.click()
                    self.save(p, self.dest)
                    capture(kind+"-saved")
                    p.again.click()
                    p.clear.click()
                drop(p.drop, [self.root/"Ошибка.pdf"])
                wait(self.w)
                capture("pdf-error")
                p.clear.click()

    def batch(self):
        self.w.convert_link.click()
        self.w.conversion.batch_mode.click()
        return self.w.conversion.batch

    def editor(self):
        self.w.pdf_link.click()
        self.assertEqual(self.w.pages.currentIndex(), 3)
        self.w.pdf_editor.split.click()
        return self.w.pdf_editor.parts

    def save(self, panel, folder):
        with patch.object(QFileDialog, "getExistingDirectory", return_value=str(folder)) as dialog:
            panel.save.click()
            wait(self.w)
            dialog.assert_called_once()
            self.assertEqual(Path(dialog.call_args.args[2]), panel.paths[0].parent)

    def test_windows_collision_selected_save_and_retry(self):
        panel = self.batch()
        existing = self.dest/"акт.PDF"
        existing.write_bytes(b"ORIGINAL")
        drop(panel.drop, self.files)
        self.assertEqual(panel.strip.active, {".pdf", ".docx"})
        panel.common.setCurrentIndex(panel.common.findData("pdf"))
        with patch.object(QFileDialog, "getExistingDirectory", side_effect=AssertionError):
            panel.start.click()
            wait(self.w)
            self.assertEqual(panel.results.rowCount(), 2)
            panel.open_preview.click()
            wait(self.w)
            self.assertTrue(panel.preview.isVisible())
            panel.preview.back.click()
        self.save(panel, "")
        self.assertEqual(list(self.dest.iterdir()), [existing])
        panel.results.item(1, 0).setCheckState(Qt.Unchecked)
        self.save(panel, self.dest)
        self.assertEqual(len(list(self.dest.iterdir())), 2)
        panel.select_all.click()
        self.save(panel, self.dest)
        self.assertEqual(existing.read_bytes(), b"ORIGINAL")
        new = [p for p in self.dest.iterdir() if p != existing]
        self.assertEqual(len(new), 2)
        self.assertEqual({texts(p)[0].strip() for p in new}, {"Marker A", "Marker B"})
        self.assertIn("Сохранено — 2", panel.status.text())
        panel.again.click()
        self.assertTrue(panel.inputs.isVisible())
        panel.start.click()
        wait(self.w)
        self.assertEqual(panel.results.rowCount(), 2)

    def test_multiple_documents_route_and_image_modes(self):
        self.w.convert_link.click()
        c = self.w.conversion
        drop(c.drop, self.files)
        self.assertTrue(c.batch.isVisible())
        c.single_mode.click()
        image = QImage(24, 24, QImage.Format_RGB32)
        image.fill(Qt.blue)
        photos = [self.root/"a.png", self.root/"b.png"]
        for path in photos:
            self.assertTrue(image.save(str(path)))
        def choose():
            dialog = QApplication.activeModalWidget()
            next(b for b in dialog.buttons() if b.text() == "Собрать один PDF").click()
        QTimer.singleShot(30, choose)
        drop(c.drop, photos)
        wait(self.w)
        editor = self.w.pdf_editor.composer
        self.assertTrue(editor.isVisible())
        self.assertEqual([s.path for s,n in editor.refs], photos)
        editor.start.click()
        wait(self.w)
        self.assertEqual(editor.result.pages, 2)
        editor.preview.back.click()
        self.w.convert_link.click()
        c.batch_mode.click()
        c.batch.clear.click()
        drop(c.batch.drop, photos)
        self.assertEqual(c.batch.inputs.rowCount(), 2)
        c.batch.start.click()
        wait(self.w)
        self.assertEqual(c.batch.results.rowCount(), 2)

    def test_merge_move_keyboard_remove_and_preview(self):
        self.w.pdf_link.click()
        p = self.w.pdf_editor.composer
        with patch.object(QFileDialog, "getOpenFileNames", return_value=([str(self.a),str(self.b)], "")):
            p.browse.click()
        wait(self.w)
        p.add_all.click()
        p.input.setCurrentIndex(p.input.model().index(2))
        QTest.keyClick(p.input,Qt.Key_Space)
        self.assertEqual(len(p.refs),3)
        for _ in range(2):
            QTest.keyClick(p.output, Qt.Key_Left, Qt.AltModifier)
        self.assertEqual([s.path for s,n in p.refs], [self.b, self.a, self.a])
        self.assertIn("500", p.status.text())
        self.assertIn("64", p.status.text())
        self.assertTrue(self.w.active_work())
        p.start.click()
        wait(self.w)
        self.assertIn("подпис", p.preview.warning.text().lower())
        p.preview.number.setValue(2)
        QTest.keyClick(p.preview.number,Qt.Key_Return)
        wait(self.w)
        self.assertEqual(p.preview.index, 1)
        p.preview.next.click()
        wait(self.w)
        self.assertEqual(p.preview.index, 2)
        saved = self.dest/"Результат.pdf"
        with patch.object(QFileDialog, "getSaveFileName", return_value=(str(saved),"")):
            p.preview.save.click()
            wait(self.w)
        self.assertEqual([x.strip() for x in texts(saved)], ["Appendix 3", "Statement 1", "Statement 2"])
        self.w.settings_button.click()
        self.assertEqual(self.w.pages.currentIndex(), 3)
        self.assertTrue(self.w.settings_dialog.isVisible())

    def test_common_format_intersection_and_no_individual_controls(self):
        p = self.batch()
        drop(p.drop, self.files)
        p.common.setCurrentIndex(p.common.findData("pdf"))
        drop(p.drop, [self.a])
        self.assertEqual(p.strip.active, {".docx"})
        self.assertEqual(p.common.findData("pdf"), -1)
        self.assertTrue(all(p.inputs.cellWidget(i, 1) is None for i in range(3)))
        drop(p.drop, [self.root/"data.csv"])
        self.assertFalse(p.strip.active)
        self.assertFalse(p.start.isEnabled())
        self.assertIn("общего формата", p.status.text())
        self.assertIn("Нет общего", p.inputs.item(3, 2).text())
        self.assertIn("data.csv", p.strip.icons[".docx"][0].toolTip())
        self.assertIn("Заявление.pdf", p.strip.icons[".pdf"][0].toolTip())
        p.inputs.selectRow(3)
        p.inputs.setFocus()
        QApplication.processEvents()
        QTest.keyClick(p.inputs, Qt.Key_Delete)
        self.assertEqual(p.strip.active, {".docx"})
        self.assertNotIn("Нет общего", p.inputs.item(2, 2).text())
        p.common.setCurrentIndex(p.common.findData("docx"))
        p.start.click()
        wait(self.w)
        self.assertEqual([o.result.path.suffix for _,o in p.outputs], [".docx"]*3)
        self.save(p, self.dest)
        self.assertEqual(len(list(self.dest.glob("*.docx"))), 3)
        p.again.click()
        p.clear.click()
        self.assertEqual(p.strip.active, set(p.strip.icons))

    def test_limiters_follow_the_matrix_and_groups(self):
        p = self.batch()
        book = self.root/"Лист.xlsx"
        drop(p.drop, [*self.files, book])
        self.assertEqual(p.strip.active, {".pdf"})
        self.assertTrue(p.start.isEnabled())
        self.assertIn(book.name, p.strip.icons[".docx"][0].toolTip())
        self.assertNotIn("Нет общего", p.inputs.item(2, 2).text())
        drop(p.drop, [self.a, self.b])
        self.assertFalse(p.start.isEnabled())
        self.assertIn("Нет общего", p.inputs.item(2, 2).text())
        p.inputs.selectRow(2)
        p.inputs.setFocus()
        QApplication.processEvents()
        QTest.keyClick(p.inputs, Qt.Key_Delete)
        self.assertEqual(p.strip.active, {".docx"})
        self.assertTrue(p.start.isEnabled())
        drop(p.drop, [self.root/"one.csv", self.root/"two.csv"])
        for index in (4,5):
            self.assertIn("Нет общего", p.inputs.item(index, 2).text())

    def test_split_error_starts_with_reason_in_narrow_table(self):
        p = self.editor()
        missing = self.root/"Отсутствующее приложение к комплекту чертежей.pdf"
        empty = self.root/"Пустой документ.pdf"
        empty.touch()
        drop(p.drop,[missing,empty])
        wait(self.w)
        self.assertFalse(p.start.isEnabled())
        self.assertEqual(p.inputs.item(0,2).text(),"Файл не найден")
        for i,path in enumerate((missing,empty)):
            item = p.inputs.item(i,2)
            self.assertNotIn(path.name,item.text())
            self.assertIn(path.name,item.toolTip())
            self.assertLess(p.inputs.fontMetrics().horizontalAdvance(item.text()),p.inputs.columnWidth(2)-16)

    def test_protected_pdf_rejected_before_start(self):
        bad = self.root/"locked.pdf"
        with reader.PdfDocument.new() as book:
            book.new_page(250,300).close()
            book.save(bad)
        header = b"trailer\r\n<<"
        protected = b"/Encrypt<</Filter/Standard/V 1/R 2/P -4/O("+b"0"*32+b")/U("+b"0"*32+b")>>"
        bad.write_bytes(bad.read_bytes().replace(header, header+protected))
        p = self.editor()
        drop(p.drop, [bad, self.a])
        wait(self.w)
        self.assertFalse(p.start.isEnabled())
        self.assertIn("защищ", p.inputs.item(0, 2).text())

    def test_limit_feedback_before_run(self):
        p = self.editor()
        with patch("docami.pdf_operations.page_count", return_value=501):
            drop(p.drop, [self.a, self.b])
            wait(self.w)
        self.assertFalse(p.start.isEnabled())
        self.assertIn("500", p.status.text())
        p.method.setCurrentIndex(1)
        p.ranges.setText("1-251, 1-251")
        self.assertFalse(p.start.isEnabled())
        p.ranges.setText("1-2")
        self.assertTrue(p.start.isEnabled())
        p.clear.click()
        large = self.root/"large.pdf"
        with large.open("wb") as stream:
            stream.truncate(64*1024**2 + 1)
        drop(p.drop, [large, self.a])
        wait(self.w)
        self.assertFalse(p.start.isEnabled())
        self.assertIn("64", p.inputs.item(0, 2).text())

    def test_retry_preview_rechecks_save_permission(self):
        p = self.batch()
        drop(p.drop, self.files)
        p.start.click()
        wait(self.w)
        with patch("docami.result_preview.read_page", side_effect=OSError):
            p.open_preview.click()
            wait(self.w)
        self.assertIn("предпросмотр", self.errors.pop())
        self.assertIn("Ошибок — 1", p.status.text())
        self.assertEqual(p.save.text(), "Сохранить (1)")
        self.assertEqual(p.results.item(0, 0).checkState(), Qt.Unchecked)
        p.open_preview.click()
        wait(self.w)
        p.preview.back.click()
        self.assertNotIn("Ошибок", p.status.text())
        p.select_all.click()
        self.assertEqual(p.save.text(), "Сохранить (2)")

    def test_partial_save_counts_only_written_outputs(self):
        p = self.batch()
        drop(p.drop, self.files)
        p.start.click()
        wait(self.w)
        original = conversion.copy_with_progress
        denied = p.outputs[1][1].result.path

        def partial(source, target, title):
            if source == denied:
                raise PermissionError()
            return original(source, target, title)

        with patch.object(conversion, "copy_with_progress", partial):
            self.save(p, self.dest)
        self.assertIn("Сохранено — 1", p.status.text())
        self.assertIn("Ошибок — 1", p.status.text())
        self.assertEqual(len(list(self.dest.iterdir())), 1)
        self.save(p, self.dest)
        self.assertIn("Сохранено — 2", p.status.text())
        self.assertEqual(len(list(self.dest.iterdir())), 2)

    def test_split_ranges_and_preflight(self):
        p = self.editor()
        p.method.setCurrentIndex(1)
        broken = self.root/"Повреждён.pdf"
        broken.write_bytes(b"bad")
        drop(p.drop, [broken])
        wait(self.w)
        self.assertFalse(p.start.isEnabled())
        self.assertIn("повреж", p.inputs.item(0, 2).text())
        p.clear.click()
        drop(p.drop, [self.a, self.b])
        wait(self.w)
        p.method.setCurrentIndex(1)
        p.ranges.setText("0-2")
        self.assertFalse(p.start.isEnabled())
        p.ranges.setText("1-2, 1")
        self.assertFalse(p.start.isEnabled())
        p.ranges.setText("1")
        p.start.click()
        wait(self.w)
        self.assertEqual(p.results.rowCount(), 2)
        self.save(p, self.dest)
        self.assertEqual({p.name for p in self.dest.iterdir()}, {"Заявление-001.pdf", "Приложение-001.pdf"})

    def test_stop_message_persists_until_current_job_finishes(self):
        p = self.batch()
        drop(p.drop, self.files)
        started, resume = Event(), Event()
        convert = conversion.convert

        def pause(paths, *args, **kwargs):
            started.set()
            resume.wait(8)
            return convert(paths, *args, **kwargs)

        with patch.object(conversion, "convert", side_effect=pause) as run:
            p.start.click()
            try:
                self.assertTrue(started.wait(5))
                QTest.mouseClick(p.cancel, Qt.LeftButton)
                QTest.qWait(260)
                self.assertFalse(p.cancel.isEnabled())
                self.assertIn("Завершаем текущее задание", p.status.text())
                self.assertEqual(p.queue.summary, {"running": 1, "pending": 1})
            finally:
                resume.set()
                wait(self.w)
            run.assert_called_once()
        self.assertEqual(p.queue.summary, {"ready": 1, "cancelled": 1})
        self.assertIn("Отменено — 1", p.status.text())
        self.assertNotIn("Завершаем", p.status.text())
        self.assertEqual(len(p.selected()), 1)
        self.save(p, self.dest)
        p.again.click()
        p.start.click()
        wait(self.w)
        self.assertEqual(p.queue.summary, {"ready": 2})

    def test_cancel_and_partial_error(self):
        p = self.batch()
        missing = self.root/"Нет.txt"
        invalid = self.root/"Нет.xml"
        drop(p.drop, [invalid, missing, *self.files])
        self.assertIn("xml", p.inputs.item(0, 2).text())
        self.assertFalse(p.start.isEnabled())
        p.inputs.selectRow(0)
        p.inputs.setFocus()
        QApplication.processEvents()
        QTest.keyClick(p.inputs, Qt.Key_Delete)
        self.assertIsNone(p.common.currentData())
        self.assertFalse(p.start.isEnabled())
        p.common.setCurrentIndex(p.common.findData("pdf"))
        go = Event()
        started = Event()
        convert = conversion.convert

        def pause(paths, *args, **kwargs):
            if paths[0] == self.files[0]:
                started.set()
                go.wait(8)
            return convert(paths, *args, **kwargs)

        with patch.object(conversion, "convert", pause):
            p.start.click()
            try:
                self.assertTrue(started.wait(5))
                self.assertTrue(p.cancel.isEnabled())
                p.cancel.click()
            finally:
                go.set()
                wait(self.w)
        self.assertEqual(p.queue.summary, {"ready":1, "failed":1, "cancelled":1})
        self.assertEqual(p.results.rowCount(), 3)
        self.save(p, self.dest)
        self.assertEqual(len(list(self.dest.iterdir())), 1)
