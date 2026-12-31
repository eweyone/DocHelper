"""Контрольные пары без отличий и проверка обоих направлений после правки."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from test_documents import setUpModule, word
from test_parallel import book
from ui_helpers import ROOT
from dochelper.document_diff import compare_documents
from dochelper.document_menu import PAIRS, EXCEL, TEXT, XML
from dochelper.grid_diff import compare_lines, compare_sheets
from dochelper.word_preview import word_pdf
from dochelper.xml_diff import compare_xml


def version(folder, number):
    folder.mkdir()
    value = f"Срок {number}"
    docx = word(folder/"акт.docx", [value])
    pdf = folder/"акт.pdf"
    pdf.write_bytes(word_pdf(docx)[0])
    workbook = book(folder/"акт.xlsx", {"Лист": [{"A": value}]})
    text = folder/"акт.txt"
    text.write_text(value, encoding="utf-8")
    xml = folder/"акт.xml"
    xml.write_text(f"<акт>{value}</акт>", encoding="utf-8")
    return {p.suffix: p for p in (docx, pdf, workbook, text, xml)}


class RoundTripTests(unittest.TestCase):
    def test_all_pairs_both_orders_without_writes(self):
        tmp = TemporaryDirectory(dir=ROOT/"output")
        self.addCleanup(tmp.cleanup)
        first, same, other = (version(Path(tmp.name)/name, n)
                              for name, n in (("Исходник", 10), ("Копия", 10), ("Правка", 20)))
        originals = {p: p.read_bytes() for files in (first, same, other) for p in files.values()}
        grid = {TEXT: compare_lines, EXCEL: compare_sheets, XML: compare_xml}
        for pair in PAIRS:
            for right, count in ((same, 0), (other, 1)):
                a, b = first[pair[0]], right[pair[1]]
                for paths in ((a, b), (b, a)):
                    with self.subTest(paths=paths):
                        if pair in grid:
                            changes = grid[pair](*paths).sheets[0].changes
                        else:
                            changes = compare_documents(*paths)[1]
                        self.assertEqual(len(changes), count)
        for path, data in originals.items():
            self.assertEqual(path.read_bytes(), data, path)
