"""Пакетные операции на временных файлах через публичные методы сервисов."""
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest.mock import patch

import pypdfium2 as pdf

from docami import ROOT
from docami.batch import Batch
from docami import conversion, office
from docami.convert_text import text_from_word
from docami.files import ReportError
from test_documents import setUpModule, pdf as make_pdf
from test_parallel import book


class BatchTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.queue = self.enterContext(Batch(self.root))
        self.enterContext(patch.object(office, "installed", return_value=False))
        self.text = self.root/"Данные.txt"
        self.text.write_text("Test 123", encoding="utf-8")
        self.table = book(self.root/"Данные.xlsx", {"One": [{"A": "first"}], "Two": [{"A": "second"}]})
        self.pdf = make_pdf(self.root/"pages.pdf", ["One", "Two"])
        self.dest = self.root/"out"
        self.dest.mkdir()

    def test_matrix_order_remove_and_common_target(self):
        a, b, c = self.queue.add([self.text, self.table, self.root/"bad.xml"])
        self.assertEqual(a.formats, ("docx", "pdf"))
        self.assertEqual(b.formats, ("pdf", "csv", "txt"))
        self.assertIn(".xml", c.problem)
        self.assertEqual(self.queue.common_formats, ())
        self.queue.remove(c)
        self.queue.move(1, 0)
        self.assertEqual(self.queue.jobs, (b, a))
        self.assertEqual(self.queue.common_formats, ("pdf",))
        self.queue.choose("pdf")
        with self.assertRaises(ReportError):
            self.queue.choose("csv")
        self.assertEqual([j.kind for j in self.queue.jobs], ["pdf", "pdf"])
        self.assertEqual(self.queue.run(), {"ready": 2})
        for row in (a, b):
            self.assertEqual(row.outputs[0].preview().count, 1)
        with self.assertRaises(ReportError):
            self.queue.add([self.pdf])
        with self.assertRaises(ReportError):
            self.queue.run()

    def test_incompatible_inputs_block_the_whole_run_until_removed(self):
        a, = self.queue.add([self.text], "docx")
        b, = self.queue.add([self.table])
        self.assertEqual(self.queue.common_formats, ("pdf",))
        self.assertIsNone(a.kind)
        with self.assertRaises(ReportError):
            self.queue.run()
        self.queue.choose("pdf")
        c, = self.queue.add([self.pdf])
        self.assertFalse(self.queue.common_formats)
        with self.assertRaises(ReportError):
            self.queue.run()
        self.assertTrue(all(j.status == "pending" for j in self.queue.jobs))
        self.queue.remove(c)
        self.queue.choose("pdf")
        self.assertEqual(self.queue.run(), {"ready": 2})
        self.assertEqual([j.outputs[0].result.path.suffix for j in (a,b)], [".pdf",".pdf"])

    def test_bad_rows_and_later_success(self):
        missing, bad = self.queue.add([self.root/"gone.txt", self.root/"bad.pdf"], "docx")
        bad.paths[0].write_bytes(b"not PDF")
        last, = self.queue.add([self.text], "docx")
        self.assertEqual(self.queue.run(), {"ready": 1, "failed": 2})
        self.assertTrue(all(j.error for j in (missing, bad)))
        self.assertEqual(last.outputs[0].preview().content, "Test 123")
        self.assertEqual(last.progress.value[1:3], (1, 1))
        self.assertFalse(list(self.dest.iterdir()))

    def test_cancel_during_job_finishes_only_current(self):
        a, b, c = self.queue.add([self.text]*3, "docx")
        original = conversion.convert

        def cancel_during_copy(*args, **kwargs):
            self.assertEqual(a.status, "running")
            self.assertEqual(b.status, "pending")
            self.queue.cancel()
            return original(*args, **kwargs)

        with patch.object(conversion, "convert", cancel_during_copy):
            worker = Thread(target=self.queue.run)
            worker.start()
            worker.join(10)
            self.assertFalse(worker.is_alive())
        self.assertEqual(self.queue.summary, {"ready": 1, "cancelled": 2})
        self.assertEqual(a.outputs[0].preview().content, "Test 123")
        self.assertFalse(b.outputs or c.outputs)
        self.assertEqual(self.queue.completed, 1)

    def test_multiple_splits_merge_and_zip(self):
        extra = make_pdf(self.root/"extra.pdf", ["Three"])
        first, second = self.queue.add_split([self.pdf, extra])
        merged = self.queue.add_merge([extra, self.pdf])
        partial, = self.queue.add_split([self.pdf], [(2, 2)])
        images, = self.queue.add([self.pdf], "png")
        self.assertEqual(self.queue.run(), {"ready": 5})
        self.assertEqual([len(first.outputs), len(second.outputs)], [2, 1])
        self.assertEqual(merged.outputs[0].preview().count, 3)
        self.assertEqual(merged.outputs[0].result.pages, 3)
        self.assertEqual(merged.outputs[0].preview().content, second.outputs[0].preview().content)
        self.assertEqual(partial.outputs[0].preview().content, first.outputs[1].preview().content)
        self.assertTrue(merged.outputs[0].result.warning)
        self.assertEqual(images.outputs[0].preview().count, 2)
        self.queue.save_selected([images.outputs[0], partial.outputs[0]], self.dest)
        self.assertEqual({p.name for p in self.dest.iterdir()}, {"pages.zip", "pages-002.pdf"})

    def test_preview_required_selection_duplicates_and_cleanup(self):
        old = self.root/"Данные.docx"
        old.write_bytes(b"keep")
        original = self.text.read_bytes()
        rows = self.queue.add([self.text]*3, "docx")
        self.queue.run()
        a, b, c = [j.outputs[0] for j in rows]
        with self.assertRaises(ReportError):
            self.queue.save_selected([a], self.root)
        self.assertFalse(a.saved)
        for out in (a, b, c):
            self.assertEqual(out.preview().content, "Test 123")
        self.queue.save_selected([a, c], self.root)
        self.assertEqual(a.saved.name, "Данные (2).docx")
        self.assertEqual(c.saved.name, "Данные (3).docx")
        self.assertFalse(b.saved)
        self.queue.close()
        self.assertFalse(any(o.result.path.exists() for o in (a, b, c)))
        self.assertEqual(text_from_word(a.saved), "Test 123")
        self.assertEqual(old.read_bytes(), b"keep")
        self.assertEqual(self.text.read_bytes(), original)

    def test_racing_destination_and_partial_save_retry(self):
        rows = self.queue.add([self.text]*2, "docx")
        self.queue.run()
        a, b = [j.outputs[0] for j in rows]
        a.preview()
        b.preview()
        copy = conversion.copy_with_progress
        occupied = self.dest/"Данные.docx"

        def interrupt(source, target, title):
            if source == b.result.path:
                raise PermissionError()
            if not occupied.exists():
                occupied.write_bytes(b"keep")
            copy(source, target, title)

        with patch.object(conversion, "copy_with_progress", interrupt):
            self.queue.save_selected([a, b], self.dest)
        self.assertEqual(occupied.read_bytes(), b"keep")
        self.assertEqual(a.saved.name, "Данные (2).docx")
        self.assertTrue(b.error)
        self.assertFalse(b.saved)
        self.queue.save_selected([a, b], self.dest)
        self.assertEqual(b.saved.name, "Данные (3).docx")
        self.assertFalse(b.error)
        self.assertEqual(len(list(self.dest.iterdir())), 3)

    def test_unavailable_preview_cannot_be_saved(self):
        job, = self.queue.add([self.text], "docx")
        self.queue.run()
        output, = job.outputs
        output.result.path.unlink()
        with self.assertRaises(ReportError):
            output.preview()
        with self.assertRaises(ReportError):
            self.queue.save_selected([output], self.dest)
        self.assertFalse(list(self.dest.iterdir()))

    def test_bad_pdf_does_not_lock_session_and_next_file_runs(self):
        empty = self.root/"empty.pdf"
        with pdf.PdfDocument.new() as book:
            book.save(empty)
        with Batch(self.root) as queue:
            bad, good = queue.add([empty, self.pdf], "txt")
            self.assertEqual(queue.run(), {"failed": 1, "ready": 1})
            self.assertIn("страниц", bad.error)
            self.assertIn("One", good.outputs[0].preview().content)

    def test_forbidden_destination_and_closed_queue(self):
        row, = self.queue.add([self.text], "docx")
        self.queue.run()
        out, = row.outputs
        out.preview()
        for folder in (out.result.path.parent, ROOT, self.dest/"missing"):
            self.queue.save_selected([out], folder)
            self.assertTrue(out.error)
            self.assertIsNone(out.saved)
        self.queue.close()
        with self.assertRaises(ReportError):
            self.queue.save_selected([out], self.dest)

    def test_merge_inputs_can_be_reordered_and_checked_before_run(self):
        invalid, = self.queue.add_split([self.table])
        self.assertIn("PDF", invalid.problem)
        self.assertTrue(self.queue.add_merge([]).problem)
        extra = make_pdf(self.root/"more.pdf", ["Three"])
        merged = self.queue.add_merge([self.pdf, extra])
        self.queue.move_input(merged, 1, 0)
        self.assertEqual(merged.paths, (extra, self.pdf))
        self.assertEqual(self.queue.run(), {"failed": 2, "ready": 1})
        self.assertEqual(merged.outputs[0].preview().count, 3)

    def test_only_results_remain_until_close(self):
        image, text = self.queue.add([self.pdf, self.pdf], "jpg")
        self.assertEqual(self.queue.run(), {"ready": 2})
        for job in (image, text):
            output, = job.outputs
            self.assertEqual(list(output.result.path.parent.iterdir()), [output.result.path])
            self.assertTrue(output.preview().content)

    def test_pdf_jobs_are_independent_when_range_does_not_fit(self):
        single = make_pdf(self.root/"short.pdf", ["One"])
        a, b = self.queue.add_split([single, self.pdf], [(2, 2)])
        self.assertEqual(self.queue.run(), {"ready": 1, "failed": 1})
        self.assertIn("1", a.error)
        self.assertEqual(b.outputs[0].preview().count, 1)

    def test_empty_destination_is_not_consent_to_write(self):
        row, = self.queue.add([self.text], "docx")
        self.queue.run()
        out, = row.outputs
        out.preview()
        with self.assertRaises(ReportError):
            self.queue.save_selected([out], "")
        self.assertIsNone(out.saved)
