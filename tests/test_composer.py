"""Только синтетические документы и локальные временные каталоги."""
import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch

import pypdfium2 as pdfium
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage
from test_documents import pdf, setUpModule
from docami.files import ReportError
from docami.pdf_operations import compose_pages, prepare_sources
from docami.result_preview import read_page


class ComposerTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.work = self.root/"session"
        self.work.mkdir()
        self.a = pdf(self.root/"A.pdf", ["A1","A2","A3"])
        self.b = pdf(self.root/"B.pdf", ["B1","B2"])
        self.img = []
        for ext, color in zip(("png","jpeg","jpg"), (Qt.red, Qt.blue, Qt.green)):
            path = self.root/f"Фото.{ext}"
            image = QImage(90, 50, QImage.Format_RGB32)
            image.fill(color)
            self.assertTrue(image.save(str(path)))
            self.img.append(path)

    def test_interleave_snapshots_text_and_photos(self):
        paths = [self.a,self.b,*self.img]
        sha = lambda: [hashlib.sha256(p.read_bytes()).digest() for p in paths]
        before = sha()
        a,b,r,blue,g = prepare_sources(paths, self.work)
        self.assertEqual(sha(), before)
        self.a.write_bytes(b"source changed after selection")
        refs = [(a,0),(b,1),(a,2),(r,0),(a,0),(blue,0),(g,0)]
        result = compose_pages(refs, self.work)
        self.assertEqual(result.pages, 7)
        with pdfium.PdfDocument(result.path) as doc:
            self.assertEqual([page.get_textpage().get_text_bounded().strip() for page in doc],
                             ["A1","B2","A3","","A1","",""])
        for i,channel in ((3,0),(5,2),(6,1)):
            page = read_page(result.path,i).content
            pixel = page.pixelColor(page.width()//2,page.height()//2).getRgb()
            self.assertGreater(pixel[channel], 245)
            self.assertLess(sum(pixel[:3])-pixel[channel], 12)
        self.assertEqual(self.a.read_bytes(), b"source changed after selection")
        self.assertEqual(sha()[1:], before[1:])

    def test_scan_photo_and_rotated_text(self):
        from PySide6.QtGui import QPdfWriter, QPainter
        scan = self.root/"Скан.pdf"
        writer = QPdfWriter(str(scan))
        with QPainter(writer) as painter:
            painter.fillRect(painter.viewport(), Qt.darkYellow)
        del writer
        rotated = self.root/"Поворот.pdf"
        with pdfium.PdfDocument(self.a) as book:
            book[1].set_rotation(90)
            book.save(rotated)
        a, b, photo = prepare_sources([rotated,scan,self.img[0]], self.work)
        result = compose_pages([(b,0),(photo,0),(a,1),(b,0)], self.work)
        with pdfium.PdfDocument(result.path) as doc:
            self.assertEqual(doc[2].get_rotation(),90)
            self.assertEqual(doc[2].get_textpage().get_text_bounded().strip(),"A2")
        for i, (src, n) in enumerate([(scan,0),(photo.copy,0),(rotated,1),(scan,0)]):
            self.assertEqual(read_page(result.path,i).content,read_page(src,n).content)

    def test_limits_and_cancel(self):
        from docami.pdf_operations import check_inputs
        check_inputs([64*1024**2], 150)
        for sizes,photos in (([64*1024**2,1],1), ([1],151)):
            with self.assertRaises(ReportError):
                check_inputs(sizes,photos)
        with self.assertRaisesRegex(ReportError,"150"):
            prepare_sources([self.img[0]]*151,self.work)
        photos = prepare_sources([self.img[0]]*150, self.work)
        self.assertEqual(len(photos),150)
        with self.assertRaisesRegex(ReportError,"150"):
            prepare_sources(self.img[:1],self.work,photos)
        a, = prepare_sources([self.a], self.work)
        for refs in ([],[(a,-1)],[(a,3)],[(a,0)]*501):
            with self.assertRaises(ReportError):
                compose_pages(refs,self.work)
        stop = Event()
        stop.set()
        before = set(self.work.iterdir())
        self.assertIsNone(compose_pages([(a,0)],self.work,stop))
        self.assertEqual(set(self.work.iterdir()),before)
        self.assertEqual(compose_pages([(a,1)]*500,self.work).pages,500)

    def test_exact_input_budget(self):
        p = self.root/"large.pdf"
        data = self.a.read_bytes()
        # Дополняем PDF пробельными байтами перед startxref, сохраняя смещения объектов.
        tail = data.index(b"startxref")
        with p.open("wb") as stream:
            stream.write(data[:tail])
            stream.seek(64*1024**2 - len(data) + tail)
            stream.write(data[tail:])
        source, = prepare_sources([p], self.work)
        self.assertEqual(source.size,64*1024**2)
        self.assertEqual(source.pages,3)
        with self.assertRaisesRegex(ReportError, "64"):
            prepare_sources([self.img[0],p], self.work)
        with p.open("ab") as stream:
            stream.write(b" ")
        with self.assertRaisesRegex(ReportError, "64"):
            prepare_sources([p], self.work)

    def test_invalid_source_is_atomic(self):
        for suffix in ("png","pdf","txt"):
            bad = self.root/f"Плохой.{suffix}"
            bad.write_bytes(b"bad")
            with self.assertRaisesRegex(ReportError,"Плохой"):
                prepare_sources([self.a,bad],self.work)
            self.assertFalse(list(self.work.iterdir()))

    def test_comparison_releases_bitmap_on_error(self):
        from docami.document_diff import read_document
        alive = []
        render = pdfium.PdfPage.render
        def remember(*args, **kwargs):
            bitmap = render(*args, **kwargs)
            alive.append(bitmap)
            return bitmap
        with patch.object(pdfium.PdfPage, "render", remember), \
                patch("docami.document_diff.page_words", side_effect=ReportError("stop")):
            with self.assertRaisesRegex(ReportError, "stop"):
                read_document(self.a)
        self.assertIsNone(alive[0].raw)

    def test_pdfium_serialization(self):
        from concurrent.futures import ThreadPoolExecutor
        from docami.conversion import pdf_text
        from docami.pdf_copy import pdf_to_word
        from docami.document_diff import read_document
        from docami.pdf_runtime import pdf_lock
        a, = prepare_sources([self.a], self.work)
        operations = [lambda: read_page(self.a), lambda: pdf_text(self.a),
                      lambda: pdf_to_word(self.a,self.work/"a.docx"),
                      lambda: read_document(self.a), lambda: compose_pages([(a,0)],self.work)]
        with ThreadPoolExecutor(max_workers=5) as pool:
            entered = Event()
            real = pdfium.PdfDocument.__init__
            def observe(*args,**kwargs):
                entered.set()
                real(*args,**kwargs)
            with patch.object(pdfium.PdfDocument,"__init__",observe):
                with pdf_lock:
                    futures = [pool.submit(fn) for fn in operations]
                    self.assertFalse(entered.wait(.15))
                for f in futures:
                    self.assertIsNotNone(f.result(timeout=10))
            self.assertTrue(entered.is_set())
