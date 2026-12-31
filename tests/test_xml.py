"""Синтетические XML разных схем и кодировок."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from dochelper.change_info import CONTENT, STRUCTURE
from dochelper.files import ReportError
from dochelper.xml_diff import compare_xml


class XmlTests(unittest.TestCase):
    def compare(self, a, b):
        with TemporaryDirectory() as temp:
            paths = [Path(temp)/name for name in ("before.xml", "after.xml")]
            for path, data in zip(paths, (a, b)):
                path.write_bytes(data if isinstance(data, bytes) else data.encode())
            original = [p.read_bytes() for p in paths]
            result = compare_xml(*paths)
            self.assertEqual(original, [p.read_bytes() for p in paths])
            return result.sheets[0]

    def test_namespace_and_formatting(self):
        a = '<p:r xmlns:p="urn:1" b="x" a="y">\n<p:t>А&amp;Б</p:t>\n</p:r>'
        b = '<r xmlns="urn:1" a="y" b="x"><?note ok?><!-- comment --><t><![CDATA[А&Б]]></t></r>'
        self.assertFalse(self.compare(a, b.encode("utf-16")).changes)
        self.assertTrue(self.compare(a, b.replace("urn:1", "urn:2")).changes)

    def test_attributes_and_text(self):
        a = '<?xml version="1.0" encoding="windows-1251"?><data>\n<x a="1">Привет</x></data>'
        b = '<data>\n\n<x b="2" a="0">привет</x></data>'
        sheet = self.compare(a.encode("cp1251"), b)
        self.assertEqual(sheet.line_numbers, ([1, 2, 2, None], [1, 3, 3, 3]))
        self.assertEqual([x.category for x in sheet.changes.values()], [CONTENT, CONTENT, STRUCTURE])
        self.assertEqual([x.details for x in sheet.changes.values()], ["/data/x", "/data/x/@a", "/data/x/@b"])
        self.assertEqual(self.compare(b, a.encode("cp1251")).changes[3, 0].title, "Удалён атрибут")

    def test_repeated_elements(self):
        a = '<r><x>A</x><x>B</x></r>'
        b = '<r><x>Новый</x><x>A</x><x>B</x></r>'
        sheet = self.compare(a, b)
        self.assertEqual(len(sheet.changes), 1)
        self.assertEqual(sheet.changes[1, 0].details, "/r/x[1]")
        self.assertEqual(sheet.line_numbers[0], [1, None, 1, 1])
        a = '<r><x id="a">A</x><x id="b">B</x></r>'
        b = '<r><x id="b">B</x><x id="a">Другое</x></r>'
        self.assertEqual([x.category for x in self.compare(a, b).changes.values()], [CONTENT, STRUCTURE])

    def test_repeated_key_and_order(self):
        a = '<r><x code="1">A</x><x code="1">B</x></r>'
        b = a.replace("<r>", '<r><x code="1">C</x>')
        self.assertEqual(len(self.compare(a, b).changes), 2)  # Новый элемент и его атрибут.
        sheet = self.compare("<r><a/><b/></r>", "<r><b/><a/></r>")
        self.assertIn("2 → 1", sheet.changes[2, 0].details)

    def test_mixed_content_and_spaces(self):
        for a, b in (("<r> a </r>", "<r>a</r>"), ("<r>x<i/>y</r>", "<r>x<i/>z</r>"),
                     ('<r xml:space="preserve"> <i/></r>', '<r xml:space="preserve"><i/></r>'),
                     ("<r><i/></r>", "<r/>"), ("<r><a/><b/></r>", "<r><b/><a/></r>")):
            with self.subTest(a=a):
                self.assertTrue(self.compare(a, b).changes)

    def test_malformed_and_unsupported(self):
        for bad in ("<r>\n</x>", "", '<!DOCTYPE r SYSTEM "external.dtd"><r/>',
                    '<!DOCTYPE r [<!ENTITY x "test">]><r>&x;</r>'.encode("utf-16"),
                    '<?xml version="1.0" encoding="bad_encoding"?><r/>', "<r>"*129+"</r>"*129):
            with self.subTest(bad=bad), self.assertRaisesRegex(ReportError, "XML"):
                self.compare("<r/>", bad)

    def test_split_unicode_and_inherited_spaces(self):
        prefix = "<r>" + "x"*65532  # Первую букву кириллицы разделит граница блока в 64 КБ.
        original = prefix + "Жёлтый</r>"
        self.assertFalse(self.compare(original, original.encode("utf-16")).changes)
        self.assertEqual(len(self.compare(original, prefix+"Белый</r>").changes), 1)
        nested = '<r xml:space="preserve"><a><b/>  <c/></a></r>'
        self.assertTrue(self.compare(nested, nested.replace("  ", "")).changes)
        reset = nested.replace("<a>", '<a xml:space="default">')
        self.assertFalse(self.compare(reset, reset.replace("  ", "")).changes)
