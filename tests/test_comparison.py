"""Небольшие книги без общей таблицы строк, внешних приложений и реальных данных."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from dochelper.compare import compare
from dochelper.compare import SMALL
from dochelper.files import ReportError
from dochelper.xlsx import MAIN


def fixture(path, cells, extra=False):
    tabs = ["Тест"] + (["Второй"] if extra else [])
    sheets, links = [], []
    with ZipFile(path, "w") as archive:
        for i, name in enumerate(tabs,1):
            sheets.append(f'<sheet name="{name}" sheetId="{i}" r:id="rId{i}"/>')
            links.append(f'<Relationship Id="rId{i}" Target="worksheets/sheet{i}.xml"/>')
            archive.writestr(f"xl/worksheets/sheet{i}.xml",
                f'<worksheet xmlns="{MAIN}"><sheetData><row r="1" hidden="1">'
                f'{cells if i==1 else ""}</row></sheetData></worksheet>')
        archive.writestr("xl/workbook.xml",
            f'<workbook xmlns="{MAIN}" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            f'<sheets>{"".join(sheets)}</sheets></workbook>')
        archive.writestr("xl/_rels/workbook.xml.rels",f'<Relationships>{"".join(links)}</Relationships>')


class ComparisonTests(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.a,self.b=(Path(tmp.name)/name for name in ("1.xlsx","2.xlsx"))

    def test_cells(self):
        fixture(self.a, '<c r="A1"><v>20</v></c><c r="B1" t="inlineStr"><is><r><t>те</t></r><r><t>ст</t></r></is></c>'
                '<c r="C1"><f>A1+1</f><v>21</v></c><c r="E1"><v>1.00000001</v></c><c r="F1" t="e"/>')
        fixture(self.b, '<c r="A1"><v>18</v></c><c r="B1" t="inlineStr"><is><t>тест!</t></is></c>'
                '<c r="C1"><f>A1+3</f><v>21</v></c><c r="D1"><v>0</v></c><c r="E1"><v>1</v></c>',True)
        result=compare(self.a,self.b)
        self.assertEqual(result.checked,5)
        self.assertEqual([x.kind for x in result.rows],["Разные числа","Текст или тип","Разные формулы",
                          "Пустая ячейка",SMALL,"Нет листа"])
        self.assertEqual(result.rows[0].delta,"-2,00")
        self.assertEqual(result.rows[1].first,"тест")
        self.assertEqual(result.rows[-1].sheet,"Второй")
        self.assertIn("-0,00000001",result.rows[4].details)

    def test_supported_and_unresolved(self):
        fixture(self.a, '<c r="A1"><v>3</v></c><c r="B1"><f>IF(COUNT(A1:A2)=1,SUM(A1:A2)/2,1/0)</f></c>'
                '<c r="C1"><f>UNKNOWN(A1)</f></c><c r="D1"><f>D1+1</f></c><c r="E1" t="e"><v>#DIV/0!</v></c>')
        fixture(self.b, '<c r="A1"><v>3</v></c><c r="B1"><v>1.5</v></c>')
        result=compare(self.a,self.b)
        self.assertEqual(result.calculated,1)
        self.assertEqual(result.unresolved,3)
        self.assertEqual([x.left for x in result.rows],["B1","C1","D1","E1"])
        self.assertEqual(result.rows[0].kind,"Разные формулы")
        self.assertEqual(result.rows[-1].kind,"Ошибка Excel")

    def test_reject_invalid(self):
        fixture(self.a, '<c r="A1"><v>2</v></c>')
        self.b.write_bytes(b"broken")
        for path in (self.a,self.b,self.b.with_suffix(".xls")):
            with self.assertRaises(ReportError):
                compare(self.a,path)
        fixture(self.b, '<c r="A1"><v>NaN</v></c>')
        with self.assertRaisesRegex(ReportError,"Тест!A1"):
            compare(self.a,self.b)
