"""Импорт страниц на синтетических PDF, без окон и Office."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import pypdfium2 as pdf

from docami.files import ReportError
from docami import pdf_operations as ops
from docami.progress import Progress
from docami.result_preview import read_page
from test_documents import setUpModule, pdf as make_pdf


class PdfOperationsTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.work = self.root/"work"
        self.work.mkdir()
        self.a = make_pdf(self.root/"А.pdf", ["Alpha", "Beta"])
        self.b = self.root/"Б.PDF"
        with pdf.PdfDocument.new() as book:
            page = book.new_page(200, 300)
            page.set_rotation(90)
            page.close()
            book.save(self.b)

    def test_merge_order_rotation_and_content(self):
        originals = [p.read_bytes() for p in (self.a, self.b)]
        progress = Progress("PDF")
        result = progress.track(lambda: ops.merge_pdf([self.b, self.a], self.work))
        self.assertEqual(progress.value[1:3], (3, 3))
        self.assertEqual(result.pages, 3)
        self.assertIn("подпис", result.warning)
        with pdf.PdfDocument(result.path) as book:
            self.assertEqual(len(book), 3)
            self.assertEqual(book[0].get_rotation(), 90)
            self.assertEqual(book[0].get_size(), (300, 200))
            self.assertIn("Alpha", book[1].get_textpage().get_text_bounded())
            self.assertIn("Beta", book[2].get_textpage().get_text_bounded())
        self.assertEqual(read_page(result.path, 2).content, read_page(self.a, 1).content)
        self.assertEqual([p.read_bytes() for p in (self.a, self.b)], originals)

    def test_each_page_and_ranges(self):
        progress = Progress("PDF")
        results = progress.track(lambda: ops.split_pdf(self.a, self.work, [(2, 2), (1, 2)]))
        self.assertEqual([r.pages for r in results], [1, 2])
        self.assertEqual(progress.value[1:3], (3, 3))
        self.assertEqual(read_page(results[0].path).content, read_page(self.a, 1).content)
        single = ops.split_pdf(self.a, self.work)
        self.assertEqual([read_page(r.path).count for r in single], [1, 1])
        self.assertEqual(read_page(single[0].path).content, read_page(self.a).content)
        self.assertEqual(len({r.path for r in results + single}), 4)

    def test_boundaries_fail_before_writing(self):
        for ranges in ([], [(1, 1), (2, 3)], [(0, 1)], [(2, 1)], [(1,)], [(1.0, 2)]):
            with self.subTest(ranges=ranges), self.assertRaises(ReportError):
                ops.split_pdf(self.a, self.work, ranges)
        for paths in ([], [self.a], [self.a, self.root/"absent.pdf"], [self.a, self.root/"a.csv"]):
            with self.subTest(paths=paths), self.assertRaises(ReportError):
                ops.merge_pdf(paths, self.work)
        self.assertEqual(list(self.work.iterdir()), [])

    def test_empty_invalid_and_protected(self):
        bad = self.root/"bad.pdf"
        for data, message in [(b"", "пуст"), (b"not a pdf", "повреж")]:
            bad.write_bytes(data)
            with self.assertRaisesRegex(ReportError, message):
                ops.merge_pdf([self.a, bad], self.work)
        with pdf.PdfDocument.new() as empty:
            empty.save(bad)
        with self.assertRaisesRegex(ReportError, "страниц"):
            ops.split_pdf(bad, self.work)
        # Синтетический словарь защиты, PDFium требует пароль уже при открытии.
        header = b"trailer\r\n<<"
        protected = b"/Encrypt<</Filter/Standard/V 1/R 2/P -4/O("+b"0"*32+b")/U("+b"0"*32+b")>>"
        bad.write_bytes(self.b.read_bytes().replace(header, header+protected))
        with self.assertRaisesRegex(ReportError, "защищ"):
            ops.split_pdf(bad, self.work)
        with patch.object(pdf.raw, "FPDF_GetSecurityHandlerRevision", return_value=3):
            with self.assertRaisesRegex(ReportError, "защищ"):
                ops.split_pdf(self.a, self.work)
        self.assertEqual(list(self.work.iterdir()), [])

    def test_failure_does_not_leave_partial_outputs(self):
        original = self.a.read_bytes()
        save = pdf.PdfDocument.save
        calls = 0

        def interrupted(book, dest):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise OSError("disk full")
            return save(book, dest)

        with patch.object(pdf.PdfDocument, "save", interrupted), self.assertRaises(OSError):
            ops.split_pdf(self.a, self.work)
        self.assertEqual(list(self.work.iterdir()), [])
        self.assertEqual(self.a.read_bytes(), original)

    def test_too_many_repeated_ranges_fail_before_writing(self):
        with self.assertRaisesRegex(ReportError, "500"):
            ops.split_pdf(self.a, self.work, [(1, 2)]*251)
        self.assertEqual(list(self.work.iterdir()), [])

    def test_count_before_choosing_ranges_and_rotated_split(self):
        self.assertEqual(ops.page_count(self.a, self.work), 2)
        self.assertEqual(list(self.work.iterdir()), [])
        result, = ops.split_pdf(self.b, self.work)
        with pdf.PdfDocument(result.path) as book:
            self.assertEqual(book[0].get_rotation(), 90)
            self.assertEqual(book[0].get_size(), (300, 200))
