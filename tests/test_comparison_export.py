"""Проверки локального экспорта на синтетических документах."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile
from xml.etree import ElementTree as ET

import pypdfium2 as pdf
from test_documents import setUpModule, word, pdf as make_pdf
from test_parallel import book
from ui_helpers import ROOT
from dochelper.change_info import CONTENT, STYLE, STRUCTURE
from dochelper.comparison_data import collect
from dochelper.comparison_export import write_comparison
from dochelper.document_diff import compare_documents
from dochelper.grid_diff import compare_lines, compare_sheets
from dochelper.xml_diff import compare_xml
from dochelper.xlsx import Workbook


class ComparisonExportTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(dir=ROOT/"output")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def save(self, data, ext):
        target = self.root/("comparison."+ext)
        write_comparison(data, target)
        if ext == "html":
            return target.read_text(encoding="utf-8")
        if ext == "xlsx":
            with ZipFile(target) as z:
                for path in z.namelist():
                    ET.fromstring(z.read(path))
                return z.read("xl/worksheets/sheet1.xml").decode()
        with pdf.PdfDocument(target) as portable:
            return "\n".join(p.get_textpage().get_text_bounded() for p in portable)

    def test_six_pairs_three_outputs(self):
        paths = []
        for i, text in enumerate(("БЫЛО123", "СТАЛО456")):
            stem = self.root/str(i)
            docx = word(stem.with_suffix(".docx"), [text])
            portable = make_pdf(stem.with_suffix(".pdf"), [text])
            xlsx = book(stem.with_suffix(".xlsx"), {"Первый": [{"A": text}]})
            txt = stem.with_suffix(".txt")
            txt.write_text(text, encoding="utf-8")
            xml = stem.with_suffix(".xml")
            xml.write_text(f"<test>{text}</test>", encoding="utf-8")
            paths.append((docx, portable, xlsx, txt, xml))
        for i, j, fn in ((0, 0, None), (1, 1, None), (0, 1, None), (2, 2, compare_sheets),
                         (3, 3, compare_lines), (4, 4, compare_xml)):
            a, b = paths[0][i], paths[1][j]
            initial = a.read_bytes(), b.read_bytes()
            if fn:
                inputs = (), (), fn(a, b).sheets
            else:
                inputs = (*compare_documents(a, b), ())
            for fragments in (True, False):
                result = collect((a.name, b.name), *inputs, fragments=fragments)
                self.assertEqual(len(result.entries), 1)
                for ext in ("html", "xlsx", "pdf"):
                    with self.subTest(a=a.suffix, b=b.suffix, fragments=fragments, ext=ext):
                        output = self.save(result, ext)
                        self.assertIn("Docami", output)
                        self.assertNotIn(str(a.parent), output)
                        for text in ("БЫЛО123", "СТАЛО456"):
                            self.assertEqual(text in output, fragments)
            self.assertEqual(initial, (a.read_bytes(), b.read_bytes()))

    def test_filters_hidden_sheet_and_formulas(self):
        a = book(self.root/"a.xlsx", {"План": [], "Особый": [{"A": ("UNSAFE(A2)", 10)}]})
        b = book(self.root/"b.xlsx", {"План": [], "Особый": [{"A": 7}]}, {"Особый": "hidden"})
        sheets = compare_sheets(a, b).sheets
        args = (a.name, b.name), (), (), sheets
        filtered = collect(*args, categories=[STRUCTURE])
        self.assertEqual(filtered.total, 2)
        self.assertEqual([x.after for x in filtered.entries], ["скрыт"])
        self.assertNotIn("UNSAFE", self.save(filtered, "html"))
        raw = collect(*args, categories=[CONTENT])
        self.assertIn("UNSAFE", self.save(raw, "html"))
        private = collect(*args, fragments=False)
        for ext in ("html", "pdf", "xlsx"):
            output = self.save(private, ext)
            self.assertNotIn("UNSAFE", output)
            self.assertNotIn("Особый", output)
        empty = collect(*args, categories=[STYLE])
        self.assertFalse(empty.entries)
        self.assertIn("0 из 2", self.save(empty, "html"))

    def test_literal_text_and_html_escape(self):
        a, b = self.root/"a.txt", self.root/"b.txt"
        a.write_text('<script>alert("123")</script>', encoding="utf-8")
        b.write_text("=1+2", encoding="utf-8")
        data = collect(("a&b.txt", b.name), (), (), compare_lines(a, b).sheets)
        html = self.save(data, "html")
        self.assertIn("a&amp;b.txt", html)
        self.assertNotIn("<script>", html)
        self.assertIn("&lt;script&gt;", html)
        self.assertIn("default-src 'none'", html)
        self.save(data, "xlsx")
        sheet = Workbook(self.root/"comparison.xlsx").sheets["Отличия"]
        self.assertEqual(sheet.value("F6"), "=1+2")
        self.assertFalse(sheet.formula("F6"))

    def test_all_rows_beyond_preview(self):
        a, b = self.root/"a.txt", self.root/"b.txt"
        a.write_text("\n".join(f"исходник {i}" for i in range(250)), encoding="utf-8")
        b.write_text("\n".join(f"замена {i}" for i in range(250)), encoding="utf-8")
        data = collect((a.name, b.name), (), (), compare_lines(a, b).sheets)
        self.assertEqual(len(data.entries), 250)
        for ext in ("html", "xlsx", "pdf"):
            self.assertIn("замена 249", self.save(data, ext))

    def test_long_pdf_row_keeps_both_ends(self):
        a, b = self.root/"a.txt", self.root/"b.txt"
        a.write_text("Начало "+"данные "*1300+"Конец", encoding="utf-8")
        b.write_text("Короткая", encoding="utf-8")
        data = collect((a.name, b.name), (), (), compare_lines(a, b).sheets)
        text = self.save(data, "pdf")
        self.assertIn("Начало", text)
        self.assertIn("Конец", text)
        self.assertEqual(text.count("Короткая"), 1)
