"""Проверка синхронного просмотра только на специально созданных книгах и TXT."""
import os
os.environ["QT_QPA_PLATFORM"] = "offscreen"
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from xml.sax.saxutils import escape
from zipfile import ZipFile, ZIP_DEFLATED

from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPlainTextEdit
from docami.change_info import STRUCTURE
from docami.compare import compare
from docami.document_menu import EXCEL, TEXT
from docami.grid_diff import compare_lines, compare_sheets
from docami.window import Window
from docami.files import ReportError
from docami.xlsx import MAIN
from ui_helpers import ROOT, drop, wait
from test_documents import setUpModule

REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PACKAGE = "http://schemas.openxmlformats.org/package/2006/relationships"


def book(path, sheets, states=None):
    with ZipFile(path, "w", ZIP_DEFLATED) as z:
        z.writestr("_rels/.rels", f'<Relationships xmlns="{PACKAGE}"><Relationship Id="rId1" '
                   f'Type="{REL}/officeDocument" Target="xl/workbook.xml"/></Relationships>')
        names, links, parts = [], [], []
        for i, (name, rows) in enumerate(sheets.items(), 1):
            target = f"worksheets/sheet{i}.xml"
            state = f' state="{states[name]}"' if states and name in states else ""
            names.append(f'<sheet name="{escape(name)}" sheetId="{i}" r:id="rId{i}"{state}/>')
            links.append(f'<Relationship Id="rId{i}" Type="{REL}/worksheet" Target="{target}"/>')
            parts.append(f'<Override PartName="/xl/{target}" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>')
            data = []
            for n, values in enumerate(rows, 1):
                cells = []
                for col, value in values.items():
                    ref = f'{col}{n}'
                    if isinstance(value, tuple):
                        cells.append(f'<c r="{ref}"><f>{value[0]}</f><v>{value[1]}</v></c>')
                    elif isinstance(value, str):
                        cells.append(f'<c r="{ref}" t="inlineStr"><is><t>{escape(value)}</t></is></c>')
                    else:
                        cells.append(f'<c r="{ref}"><v>{value}</v></c>')
                data.append(f'<row r="{n}">{"".join(cells)}</row>')
            z.writestr("xl/"+target, f'<worksheet xmlns="{MAIN}"><sheetData>{"".join(data)}</sheetData></worksheet>')
        z.writestr("xl/workbook.xml", f'<workbook xmlns="{MAIN}" xmlns:r="{REL}"><sheets>{"".join(names)}</sheets></workbook>')
        z.writestr("xl/_rels/workbook.xml.rels", f'<Relationships xmlns="{PACKAGE}">{"".join(links)}</Relationships>')
        z.writestr("[Content_Types].xml", '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
            + "".join(parts) + "</Types>")
    return path


def examples(root):
    common = [{"A":"Месяц","B":"Заявки","C":"В работе","D":"Закрыто"},
              {"A":"Январь","B":120,"C":15,"D":105},
              {"A":"Февраль","B":160,"C":20,"D":140},
              {"A":"Март","B":180,"C":35,"D":145}]
    changed = [dict(r) for r in common]
    changed[2].update(B=175, D=155)
    rows = [{"A":f"Заявка {n}", "B":"Открыта","M":n} for n in range(1, 81)]
    left = book(root/"01 Исходный.xlsx", {"Свод":common, "План":common, "Заявки":rows, "Архив":[{"A":"Старый лист"}]})
    rows[55]["M"] = 60
    right = book(root/"02 Изменённый.xlsx", {"Заявки":rows, "Свод":changed, "План":common, "Июль":[{"A":"Новый лист"}]})
    a, b = root/"01 Исходный.txt", root/"02 Изменённый.txt"
    a.write_text("Отчёт за неделю\nПолучено 160 заявок\nВ работе 20 заявок\nИтог проверен\nЧерновик", encoding="cp1251")
    b.write_text("Отчёт за неделю\nПолучено 175 заявок\nВ работе 20 заявок\nДобавлены уточнения\nИтог проверен", encoding="utf-8-sig")
    return left, right, a, b


class ParallelTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(dir=ROOT/"output")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.x, self.y, self.a, self.b = examples(self.root)

    def test_sheet_visibility(self):
        for before, after in (("", "hidden"), ("hidden", "veryHidden"), ("veryHidden", "visible"),
                              ("hidden", "hidden"), ("", "visible")):
            with self.subTest(before=before, after=after):
                for path, state in ((self.x, before), (self.y, after)):
                    book(path, {"Свод": [], "Архив": []}, {"Архив": state} if state else None)
                count = int((before or "visible") != after)
                self.assertEqual(len(compare(self.x, self.y).rows), count)
                sheet = compare_sheets(self.x, self.y).sheets[1]
                self.assertEqual(len(sheet.changes), count)
                if count:
                    self.assertIsNone(sheet.missing)
                    self.assertEqual(sheet.changes[None].category, STRUCTURE)

    def test_visibility_and_cell_navigation(self):
        book(self.x, {"План": [], "Архив": [{"A": 1}]})
        book(self.y, {"План": [], "Архив": [{"A": 2}]}, {"Архив": "hidden"})
        page = self.start(EXCEL, [self.x, self.y])
        self.assertEqual(page.changes, [(1, None), (1, (0, 0))])
        self.assertIn("виден", page.details[0].text())
        self.assertIn("скрыт", page.details[1].text())
        self.assertIn("Архив · скрыт", page.description(0)[1])
        changes = page.bar.list
        self.assertIn("Архив", changes.model().index(0).data())
        self.assertIn("A1", changes.model().index(1).data())
        changes.setCurrentIndex(changes.model().index(1))
        self.assertIn("A1", page.details[0].text())
        page.prev.click()
        self.assertIsNone(page.parallel.tables[0].model().active)
        page.bar.filters[STRUCTURE].click()
        self.assertEqual(page.changes, [(1, (0, 0))])
        self.assertEqual(changes.model().rowCount(), 1)
        page.parallel.tabs.setCurrentIndex(0)
        self.assertFalse(changes.currentIndex().isValid())
        page.next.click()
        self.assertEqual(changes.currentIndex().row(), 0)
        self.assertEqual(page.parallel.tab, 1)

    def start(self, pair, paths):
        w = Window(self.root, restore=False)
        self.addCleanup(w.close)
        self.w = w
        self.errors = []
        w.error = self.errors.append
        w.resize(900, 590)
        w.show()
        w.compare_link.click()
        p = w.document_comparison
        drop(p.drops[0], paths)
        self.assertEqual(p.pair, pair)
        p.start.click()
        wait(w)
        QApplication.processEvents()
        self.assertFalse(self.errors, self.errors)
        self.assertEqual(w.pages.currentWidget().horizontalScrollBar().maximum(), 0)
        if os.getenv("DOCAMI_SCREENSHOTS"):
            w.grab().save(str(ROOT/"output"/("parallel"+pair[0]+".png")))
        return p

    def test_book_order_missing_and_formula(self):
        data = compare_sheets(self.x, self.y)
        self.assertEqual([s.name for s in data.sheets], ["Свод", "План", "Заявки", "Архив", "Июль"])
        self.assertEqual([len(s.changes) for s in data.sheets], [2,0,1,1,1])
        self.assertEqual([s.missing for s in data.sheets[-2:]], [1,0])
        book(self.x, {"Формулы":[{"A":("1+2",3),"C":0}]})
        book(self.y, {"Формулы":[{"A":("2+1",3)}]})
        sheet = compare_sheets(self.x, self.y).sheets[0]
        self.assertEqual(sheet.changes[0,0][0], "Разные формулы")
        self.assertIn("=1+2", sheet.cells[0][0,0].formula)
        self.assertEqual(sheet.changes[0,2][0], "Пустая ячейка")
        self.y.write_bytes(b"bad")
        with self.assertRaises(ReportError):
            compare_sheets(self.x,self.y)

    def test_excel_views_and_navigation(self):
        before = self.x.read_bytes(), self.y.read_bytes()
        page = self.start(EXCEL, [self.x, self.y])
        grid = page.parallel
        self.assertEqual(page.counter.text(), "1 из 5")
        self.assertIn("B3",page.details[0].text())
        self.assertIn("175",page.details[1].text())
        self.assertEqual(grid.tabs.count(), 5)
        grid.tabs.setCurrentIndex(1)
        self.assertIn("совпадает",page.kind.text())
        QTest.keyClick(self.w, Qt.Key_F3)
        self.assertEqual(grid.tabs.currentIndex(), 2)
        left, right = grid.tables
        for table in grid.tables:
            self.assertEqual(table.model().sheet.name,"Заявки")
            self.assertEqual(table.model().active, (55,12))
            self.assertGreater(table.horizontalScrollBar().value(),0)
            self.assertGreater(table.verticalScrollBar().value(),0)
        page.scale.setCurrentIndex(2)
        left.verticalScrollBar().setValue(100)
        left.horizontalScrollBar().setValue(80)
        self.assertEqual(right.verticalScrollBar().value(),100)
        self.assertEqual(right.horizontalScrollBar().value(),80)
        page.sync.setChecked(False)
        left.verticalScrollBar().setValue(0)
        self.assertEqual(right.verticalScrollBar().value(),100)
        page.next.click()
        self.assertEqual(grid.stacks[1].currentIndex(),1)
        page.next.click()
        self.assertEqual(grid.stacks[0].currentIndex(),1)
        page.next.click()
        self.assertEqual(grid.tab, 0)
        grid.tabs.setCurrentIndex(1)
        page.prev.click()
        self.assertEqual(page.index, 1)
        page.pick(0,[self.a])
        self.assertTrue(self.errors)
        self.assertEqual(page.paths,[self.x,self.y])
        page.clear()
        self.assertFalse(grid.result)
        self.assertEqual(before,(self.x.read_bytes(),self.y.read_bytes()))

    def test_txt(self):
        page = self.start(TEXT,[self.a,self.b])
        self.assertEqual(page.counter.text(), "1 из 3")
        self.assertIn("Windows-1251",page.hint.text())
        self.assertIn("160",page.details[0].text())
        self.assertIn("175",page.details[1].text())
        page.next.click()
        self.assertEqual(page.kind.text(),"Добавлено")
        self.assertEqual(page.details[0].text(),"Нет строки")
        self.assertIn("Строка 4",page.details[1].text())
        page.next.click()
        self.assertEqual(page.kind.text(),"Удалено")
        self.assertEqual(page.details[1].text(),"Нет строки")
        page.reset.click()
        self.assertIsNone(page.parallel.result)
        self.assertEqual(page.paths, [None,None])

    def test_small_grid_zoom(self):
        page = self.start(EXCEL, [self.x, self.y])
        table = page.parallel.tables[0]
        initial = table.columnWidth(0), table.rowHeight(0)
        page.scale.setCurrentIndex(page.scale.findData(.5))
        self.assertEqual(table.factor, .5)
        self.assertLess(table.columnWidth(0), initial[0])
        self.assertLess(table.rowHeight(0), initial[1])
        page.next.click()
        self.assertEqual(page.index, 1)

    def test_many_sheets_and_details(self):
        names = [f"Подразделение № {n}" for n in range(25)]
        book(self.x, {name:[{"A":"Сохранилось","B":("1+2",3)}] for name in names})
        book(self.y, {name:[{"A":"Сохранилось","B":("2+1",3)}] for name in reversed(names)})
        page = self.start(EXCEL, [self.x,self.y])
        grid = page.parallel
        page.prev.click()
        self.assertEqual(grid.tab, 24)
        self.assertEqual(grid.tabs.currentIndex(), 24)
        self.assertTrue(grid.tabs.rect().intersects(grid.tabs.tabRect(24)))
        self.assertEqual(page.kind.text(), "Разные формулы")
        text = []
        def capture():
            dialog = QApplication.activeModalWidget()
            text.extend(f.toPlainText() for f in dialog.findChildren(QPlainTextEdit))
            dialog.accept()
        QTimer.singleShot(20, capture)
        grid.inspect(grid.tables[0].model().index(0,1))
        self.assertIn("=1+2", text[0])
        self.assertIn("=2+1", text[1])
        self.w.compare_link.click()
        self.assertEqual(grid.tab, 24)
        book(self.y, {name:[{"A":"Сохранилось","B":("1+2",3)}] for name in reversed(names)})
        page.start.click()
        wait(self.w)
        self.assertFalse(page.changes)
        self.assertFalse(page.next.isEnabled())
        self.assertEqual(grid.tabs.count(),25)
        self.assertIn("совпадает",page.kind.text())

    def test_empty_txt_and_invalid_workbook(self):
        self.a.write_bytes(b"")
        self.b.write_bytes(b"")
        page = self.start(TEXT,[self.a,self.b])
        self.assertFalse(page.changes)
        self.assertIn("совпадает",page.kind.text())
        self.y.write_bytes(b"broken")
        page.pick(0,[self.x, self.y])
        page.run()
        wait(self.w)
        self.assertTrue(self.errors)
        self.assertIsNone(page.parallel.result)

    def test_txt_empty_encoding_whitespace(self):
        self.a.write_bytes("Итог\r\n14".encode("utf-16"))
        self.b.write_bytes("Итог\n14".encode("utf-8"))
        self.assertFalse(compare_lines(self.a,self.b).sheets[0].changes)
        self.b.write_bytes("итог\n14 ".encode())
        self.assertEqual(len(compare_lines(self.a,self.b).sheets[0].changes),2)
        self.a.write_bytes(b"")
        self.assertEqual(compare_lines(self.a,self.b).sheets[0].line_numbers[0], [None,None])
        self.b.write_bytes(b"")
        self.assertFalse(compare_lines(self.a,self.b).sheets[0].changes)
        self.b.write_bytes(b"\x00bad")
        with self.assertRaises(ReportError):
            compare_lines(self.a,self.b)


if __name__ == "__main__":
    unittest.main()
