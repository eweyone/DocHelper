"""Проверка оформления на синтетических документах. Не требует Office."""
import os
os.environ["QT_QPA_PLATFORM"] = "offscreen"
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile
from xml.etree import ElementTree as ET

from PySide6.QtCore import Qt, QEvent, QBuffer, QIODevice
from PySide6.QtGui import QHelpEvent, QFont, QImage, QPainter, QPdfWriter
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QToolTip, QCheckBox, QPushButton

from docami.change_info import STYLE, CONTENT, STRUCTURE, MIXED, REVIEW
from docami.document_diff import compare_documents, Document, page_pairs, W
from docami.document_menu import PAIRS, EXCEL, TEXT
from docami.grid_diff import compare_sheets, compare_lines
from docami.window import Window
from docami.word_preview import word_pdf
from docami.pdf_copy import write_copy
from docami.files import ReportError
from ui_helpers import ROOT, wait
from test_documents import setUpModule, word, pdf
from test_parallel import book, REL, PACKAGE


def styled(path, title, props="", paragraph=""):
    return word(path, [], f'<w:p><w:pPr>{paragraph}</w:pPr><w:r><w:rPr>{props}</w:rPr>'
                f'<w:t>{title}</w:t></w:r></w:p>')


def workbook(path, changed):
    book(path, {"Лист":[{"A":0.15,"B":12 if changed else 15,"D":45292},{"B":25}],
                "Второй":[{"A":1},{"A":2}]})
    with ZipFile(path) as archive:
        parts = {k:archive.read(k) for k in archive.namelist()}
    part = "xl/worksheets/sheet1.xml"
    xml = parts[part].decode().replace('r="D1"', 'r="D1" s="2"')
    if changed:
        xml = xml.replace('r="A1"', 'r="A1" s="1"').replace('r="B1"', 'r="B1" s="1"')
        xml = xml.replace('<row r="2">','<row r="2" ht="30" hidden="1"><c r="A2" s="1"/>')
        xml = xml.replace('<sheetData>', '<cols><col min="3" max="3" width="21"/></cols><sheetData>')
        xml = xml.replace('</worksheet>', '<mergeCells><mergeCell ref="C3:D3"/></mergeCells>'
                          '<conditionalFormatting sqref="D1"><cfRule type="expression">'
                          '<formula>D1&gt;3</formula></cfRule></conditionalFormatting></worksheet>')
    parts[part] = xml.encode()
    parts["xl/styles.xml"] = b"""<styleSheet>
      <fonts><font/><font><name val="Arial"/><b/><i/><color rgb="FFFF0000"/></font></fonts>
      <fills><fill/><fill><patternFill patternType="solid"><fgColor rgb="FFFFFF00"/></patternFill></fill></fills>
      <borders><border/><border><bottom style="thin"><color rgb="FF0000FF"/></bottom></border></borders>
      <cellXfs><xf/><xf fontId="1" fillId="1" borderId="1" numFmtId="9">
        <alignment horizontal="center" wrapText="1"/></xf><xf numFmtId="14"/></cellXfs></styleSheet>"""
    with ZipFile(path,"w") as archive:
        for key,data in parts.items():
            archive.writestr(key,data)
    return path


class Formatting(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(dir=ROOT/"output")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.a = styled(self.root/"first.docx","Сумма договора")
        self.b = styled(self.root/"second.docx","Сумма договора",
                        '<w:b/><w:i/><w:color w:val="cc0000"/><w:u w:val="single"/>'
                        '<w:rFonts w:ascii="Arial"/><w:sz w:val="36"/>',
                        '<w:jc w:val="center"/><w:spacing w:line="360"/>')
        self.p = self.root/"first.pdf"
        self.q = self.root/"second.pdf"
        self.p.write_bytes(word_pdf(self.a)[0])
        self.q.write_bytes(word_pdf(self.b)[0])

    def test_styles_and_pdf_round_trip(self):
        original = [f.read_bytes() for f in (self.a,self.b,self.p,self.q)]
        for a,b in [(self.a,self.b),(self.p,self.q),(self.a,self.q),(self.q,self.a)]:
            docs, changes = compare_documents(a,b)
            self.assertNotEqual(docs[0].pages,docs[1].pages)
            self.assertTrue(changes)
            self.assertEqual(changes[0].info.category,STYLE)
            for prop in ("Полужирный","Цвет","Шрифт","Размер"):
                self.assertIn(prop,changes[0].info.details)
        self.assertFalse(compare_documents(self.a,self.p)[1])
        self.assertFalse(compare_documents(self.b,self.q)[1])
        for prop in ("Подчёркивание","Выравнивание","Межстрочный"):
            self.assertIn(prop,compare_documents(self.a,self.b)[1][0].info.details)
        self.assertEqual(original,[f.read_bytes() for f in (self.a,self.b,self.p,self.q)])

    def test_inheritance_and_partial_runs(self):
        for path,prop in ((self.a,""),(self.b,"<w:b/>")):
            word(path,[], '<w:p><w:pPr><w:pStyle w:val="Header"/></w:pPr>'
                 '<w:r><w:t>Ито</w:t></w:r><w:r><w:rPr><w:b w:val="0"/></w:rPr><w:t>го</w:t></w:r></w:p>')
            with ZipFile(path,"a") as z:
                z.writestr("word/styles.xml",f'<w:styles xmlns:w="{W[1:-1]}">'
                           f'<w:style w:styleId="Base"><w:rPr>{prop}</w:rPr></w:style>'
                           '<w:style w:styleId="Header"><w:basedOn w:val="Base"/></w:style></w:styles>')
        docs,changes = compare_documents(self.a,self.b)
        self.assertIn("Полужирный",changes[0].info.details)
        self.assertEqual(changes[0].info.category,STYLE)

    def test_date_and_paragraph(self):
        word(self.a,["Срок 15.12.2026","Итог"])
        word(self.b,["Срок 20.12.2026 Итог"])
        _,changes = compare_documents(self.a,self.b)
        self.assertEqual(changes[0].info.title,"Изменена дата")
        self.assertEqual(changes[1].info.category,STRUCTURE)

    def test_graphics(self):
        for path,x in ((self.p,40),(self.q,90)):
            writer = QPdfWriter(str(path))
            writer.setResolution(96)
            with QPainter(writer) as painter:
                painter.drawRect(x,40,130,130)
            del writer
        docs,changes = compare_documents(self.p,self.q)
        self.assertTrue(docs[0].empty)
        # При сдвиге рамки середина двух горизонтальных линий совпадает.
        self.assertEqual(len(changes),2)
        self.assertLess(changes[0].areas[0][1].right(),changes[1].areas[0][1].left())
        for change in changes:
            self.assertEqual(change.info.title,"Визуальное отличие")
            self.assertGreater(change.areas[0][1].width(),0)
        docs,changes = compare_documents(self.p,self.a)
        self.assertTrue(docs[1].visual_only)
        self.assertEqual(changes[0].kind,"page")

    def add_picture(self, path, color):
        image = QImage(100, 50, QImage.Format_RGB32)
        image.fill(color)
        buf = QBuffer()
        buf.open(QIODevice.WriteOnly)
        self.assertTrue(image.save(buf, "PNG"))
        with ZipFile(path, "a") as z:
            z.writestr("word/media/image.png", bytes(buf.data()))
            z.writestr("word/_rels/document.xml.rels", f'<Relationships xmlns="{PACKAGE}">'
                       f'<Relationship Id="picture" Type="{REL}/image" Target="media/image.png"/></Relationships>')

    def test_adjacent_scan_before_after_and_replacement(self):
        import pypdfium2 as reader
        drawing = (f'<w:p xmlns:r="{REL}"><w:pPr><w:pageBreakBefore/></w:pPr>'
                   '<w:r><w:drawing><extent cx="952500" cy="476250"/>'
                   '<blip r:embed="picture"/></w:drawing></w:r></w:p>')
        for path, target, color in ((self.a, self.p, Qt.red), (self.b, self.q, Qt.blue)):
            word(path, ["One"], "<w:p><w:pPr><w:pageBreakBefore/></w:pPr>"
                 "<w:r><w:t>Two</w:t></w:r></w:p>" + drawing)
            self.add_picture(path, color)
            target.write_bytes(word_pdf(path)[0])
        self.assertFalse(compare_documents(self.a, self.p)[1])
        replacement = self.root/"replacement.pdf"
        with reader.PdfDocument(self.p) as base, reader.PdfDocument(self.q) as scan:
            base.del_page(2)
            base.import_pages(scan, [2])
            base.save(replacement)
        _, changed = compare_documents(self.a, replacement)
        self.assertEqual([(c.info.category, c.info.title) for c in changed], [(STYLE, "Визуальное отличие")])

        for index, source in ((2, self.q), (3, self.q), (3, self.p), (1, self.p)):
            path = self.root/f"{source.stem}-{index}.pdf"
            with reader.PdfDocument(self.p) as base, reader.PdfDocument(source) as scan:
                base.import_pages(scan, [2], index=index)
                base.save(path)
            for pair, title, side in (((self.a, path), "Страница добавлена", 0),
                                      ((path, self.a), "Страница удалена", 1)):
                with self.subTest(index=index, source=source, side=side):
                    docs, changes = compare_documents(*pair)
                    self.assertEqual([(c.info.category, c.info.title) for c in changes], [(STRUCTURE, title)])
                    change = changes[0]
                    self.assertEqual(change.missing_side, side)
                    self.assertEqual(change.areas[1-side][0], index)
                    self.assertTrue(change.info.details.startswith(f"Страница {index+1}"))
                    if source == self.p and index == 3:
                        self.assertIn("одинаков", change.info.details.lower())
                    else:
                        self.assertEqual(change.info.details, f"Страница {index+1}")
                    matched = [p for p in page_pairs(*docs, True) if None not in p]
                    self.assertEqual(matched[-1][1-side], 3 if index < 3 else 2)
                    self.assertEqual(docs[0].pages[matched[-1][0]], docs[1].pages[matched[-1][1]])

    def test_scan_runs_keep_text_boundaries_and_visual_edits(self):
        def doc(sequence):
            return Document(list(sequence), [], [], [i for i, v in enumerate(sequence, 1) if v != "|"])

        for old, new, gaps in (("|rg|", "|brg|", {1}), ("|rg|", "|rbg|", {2}),
                               ("|rg|", "|bry|", {1}), ("|rr|", "|rbr|", {2}),
                               ("|rr|", "|rrr|", {3}), ("|rg|", "|bcrgd|", {1, 2, 5}),
                               ("|r|b|", "|br|b|", {1}), ("|r|b|", "|b|br|", {4})):
            with self.subTest(old=old, new=new):
                pairs = list(page_pairs(doc(old), doc(new), True))
                self.assertEqual({j for i,j in pairs if i is None}, gaps)
                self.assertEqual([(j,i) for i,j in pairs], list(page_pairs(doc(new), doc(old), True)))
                self.assertEqual([i for i,j in pairs if i is not None], list(range(len(old))))
                self.assertTrue(all((old[i] == "|") == (new[j] == "|") for i,j in pairs if i is not None))

    def test_docx_changed_image_with_same_text(self):
        drawing = (f'<w:p xmlns:r="{REL}"><w:r><w:drawing><extent cx="952500" cy="476250"/>'
                   '<blip r:embed="picture"/></w:drawing></w:r></w:p>')
        for path, color in ((self.a, Qt.red), (self.b, Qt.blue)):
            word(path, ["Одинаковый текст"], drawing)
            self.add_picture(path, color)
        docs, changes = compare_documents(self.a, self.b)
        self.assertNotEqual(docs[0].pages, docs[1].pages)
        self.assertEqual([c.info.category for c in changes], [STYLE])
        self.assertLess(changes[0].areas[0][1].width(), docs[0].sizes[0][0]/2)
        self.assertFalse(compare_documents(self.a, self.a)[1])

    def test_docx_header_and_footer(self):
        for part, tag, title in (("header", "hdr", "Верхний"), ("footer", "ftr", "Нижний")):
            with self.subTest(part=part):
                for i, path in enumerate((self.a, self.b), 1):
                    word(path, ["Основной текст"], f'<w:sectPr xmlns:r="{REL}">'
                         f'<w:{part}Reference w:type="default" r:id="r{i}"/></w:sectPr>')
                    with ZipFile(path, "a") as z:
                        z.writestr("word/_rels/document.xml.rels", f'<Relationships xmlns="{PACKAGE}">'
                                   f'<Relationship Id="r{i}" Type="{REL}/{part}" Target="{part}{i}.xml"/></Relationships>')
                        z.writestr(f"word/{part}{i}.xml", f'<w:{tag} xmlns:w="{W[1:-1]}">'
                                   f'<w:p><w:r><w:t>Версия </w:t></w:r><w:r><w:t>{i}</w:t></w:r></w:p></w:{tag}>')
                _, changes = compare_documents(self.a, self.b)
                self.assertEqual(len(changes), 1)
                self.assertEqual(changes[0].info.category, CONTENT)
                self.assertIn(title+" колонтитул", changes[0].info.title)
                self.assertIn("Версия 1", changes[0].info.details)
                self.assertIn("Версия 2", changes[0].info.details)
                self.assertFalse(compare_documents(self.a, self.a)[1])

    def test_graphic_regions_on_mixed_page(self):
        # Десять правок в тексте и две удалённые друг от друга линии.
        word(self.a,[" ".join(f"Пункт {i}" for i in range(10))])
        writer = QPdfWriter(str(self.q))
        writer.setResolution(96)
        with QPainter(writer) as painter:
            painter.setFont(QFont("Times New Roman",13))
            painter.drawText(50,90," ".join(f"Пункт {i+10}" for i in range(10)))
            painter.drawLine(50,120,230,120)
            painter.drawLine(480,880,640,880)
        del writer
        docs,changes = compare_documents(self.a,self.q)
        self.assertEqual(len(changes),12)
        for change in changes[10:]:
            self.assertLess(change.areas[0][1].height(),docs[0].sizes[0][1]*0.03)
            self.assertIn("линия видна только справа",change.info.details)
            self.assertEqual(change.missing_side,0)
        self.assertIn("верхняя часть",changes[10].info.details)
        self.assertIn("нижняя часть",changes[11].info.details)
        w = Window(self.root,restore=False)
        self.addCleanup(w.close)
        w.compare_link.click()
        page = w.document_comparison
        page.pick(0,[self.a,self.q])
        page.ready((docs,changes))
        page.step(10)
        self.assertIn("линия видна только справа",page.hint.text())
        self.assertIn("Здесь фрагмента нет",page.details[0].text())
        page.step(1)
        self.assertIn("нижняя часть",page.hint.text())
        page.step(1)
        self.assertNotIn("линия видна",page.hint.text())

    def test_pdf_copy(self):
        pdf(self.p,["Один","Два"])
        docs,_ = compare_documents(self.p,self.a)
        path = write_copy(docs[0],self.root/"Копия.docx")
        with ZipFile(path) as book:
            for entry in book.namelist():
                if not entry.endswith(".png"):
                    ET.fromstring(book.read(entry))
            for n,page in enumerate(docs[0].pages,1):
                self.assertEqual(book.read(f"word/media/page{n}.png"),page)
            self.assertEqual(len(ET.fromstring(book.read("word/document.xml")).findall(".//{*}sectPr")),2)
        with self.assertRaises(ReportError):
            write_copy(docs[0],path)
        docs,changes = compare_documents(path,path)
        self.assertFalse(changes)
        self.assertEqual(len(docs[0].pages),2)

    def test_sheet(self):
        a,b = workbook(self.root/"a.xlsx",False),workbook(self.root/"b.xlsx",True)
        sheet = compare_sheets(a,b).sheets[0]
        self.assertEqual(sheet.cells[1][0,0].text,"15%")
        self.assertEqual(sheet.cells[1][0,3].text,"01.01.2024")
        self.assertEqual(sheet.changes[0,0].category,STYLE)
        self.assertEqual(sheet.changes[0,1].category,MIXED)
        self.assertEqual(sheet.changes[0,2].category,STRUCTURE)
        self.assertEqual(sheet.changes[2,2].category,STRUCTURE)
        self.assertIn("Условное",sheet.changes[0,3].details)
        self.assertIn("Граница",sheet.changes[0,0].details)
        self.assertIn("Заливка",sheet.changes[1,0].details)
        self.assertIn("скрыта",sheet.changes[1,0].details)
        a.write_bytes(b.read_bytes())
        self.assertFalse(compare_sheets(a,b).sheets[0].changes)

    def test_text(self):
        a,b = self.root/"a.txt",self.root/"b.txt"
        for x,y in [("Один два","Один\nдва"),("  Итог","\tИтог"),("Два","Два\n"),("А Б","А  Б")]:
            a.write_text(x,encoding="utf-8")
            b.write_text(y,encoding="utf-8")
            changes = compare_lines(a,b).sheets[0].changes
            self.assertTrue(changes)
            self.assertEqual({i.category for i in changes.values()},{STYLE})

    def test_pending_formulas(self):
        a = book(self.root/"a.xlsx", {"Лист":[{"A":("UNSUPPORTED()",""), "B":("UNKNOWN()","")}]})
        b = book(self.root/"b.xlsx", {"Лист":[{"A":("UNSUPPORTED()",""), "B":("OTHER()","")}]})
        sheet = compare_sheets(a,b).sheets[0]
        self.assertEqual(sheet.changes[0,0].category,REVIEW)
        self.assertEqual(sheet.changes[0,1].category,CONTENT)

    def test_all_views(self):
        a,b = self.root/"a.txt",self.root/"b.txt"
        a.write_text("Цена  1\nИтог\nА",encoding="utf-8")
        b.write_text("Цена 1\nИтог\nБ",encoding="utf-8")
        x,y = workbook(self.root/"a.xlsx",False),workbook(self.root/"b.xlsx",True)
        w = Window(self.root,restore=False)
        self.addCleanup(w.close)
        errors = []
        w.error = errors.append
        w.resize(900,590)
        w.show()
        w.compare_link.click()
        for pair,files in zip(PAIRS,[(self.a,self.b),(self.p,self.q),(self.a,self.q),(x,y),(a,b)]):
            page = w.document_comparison
            page.pick(0,list(files))
            self.assertEqual(page.pair, pair)
            self.assertTrue(page.start.isEnabled())
            page.start.click()
            wait(w)
            QApplication.processEvents()
            self.assertFalse(errors)
            self.assertEqual(w.pages.currentWidget().horizontalScrollBar().maximum(),0)
            self.assertTrue(page.bar.isVisible())
            self.assertFalse(page.canvas.findChildren(QCheckBox))
            self.assertTrue(page.canvas.findChild(QPushButton,"clearComparison"))
            self.assertTrue(page.sync.isCheckable())
            self.assertTrue(page.parallel.reveal.isCheckable())
            self.assertTrue(page.bar.filters[STYLE].badge.text().isdigit())
            self.assertTrue(page.bar.filters[STYLE].badge.property("active"))
            self.assertTrue(page.changes)
            if pair in (TEXT,EXCEL):
                view = page.parallel.tables[0]
                point = view.visualRect(view.model().index(0,0)).center()
            else:
                view = page.views[0]
                point = view.mapFromScene(view.targets[0])
            viewport = view.viewport()
            self.assertTrue(viewport.rect().contains(point))
            event = QHelpEvent(QEvent.ToolTip,point,viewport.mapToGlobal(point))
            QApplication.sendEvent(viewport,event)
            self.assertIn("оформление",QToolTip.text())
            page.bar.tips.click()
            QApplication.sendEvent(viewport,event)
            page.bar.tips.click()
            QTest.mouseClick(viewport,Qt.LeftButton,pos=point)
            QApplication.processEvents()
            self.assertTrue(page.card.isVisible(),pair)
            self.assertIn("Было",page.card.field.toPlainText())
            if len(page.changes)>1:
                page.card.step(1)
                self.assertEqual(page.index,1)
            QTest.keyClick(page.card,Qt.Key_Escape)
            QApplication.processEvents()
            self.assertFalse(page.card.isVisible())
            page.bar.highlight.click()
            self.assertFalse(page.bar.highlight.isChecked())
            page.bar.highlight.click()
            for check in page.bar.filters.values():
                if check.isEnabled():
                    check.click()
            self.assertFalse(page.changes)
            self.assertFalse(page.bar.filters[STYLE].badge.property("active"))
            self.assertFalse(page.next.isEnabled())
            QTest.mouseClick(page.bar.filters[STYLE],Qt.LeftButton)
            self.assertTrue(page.changes)
            if pair == EXCEL:
                right = page.parallel.tables[1]
                self.assertEqual(right.columnSpan(2,2),2)
                self.assertTrue(right.isRowHidden(1))
                page.parallel.tabs.setCurrentIndex(1)
                self.assertFalse(right.isRowHidden(1))
                page.parallel.tabs.setCurrentIndex(0)
                self.assertTrue(right.isRowHidden(1))
                page.parallel.reveal.click()
                self.assertFalse(right.isRowHidden(1))
                page.parallel.tabs.setCurrentIndex(1)
                self.assertEqual(right.columnSpan(2,2),1)
            if pair == TEXT:
                self.assertEqual(len(page.changes),1)
                page.bar.filters[CONTENT].click()
                self.assertEqual(len(page.changes),2)
            page.drops[1].remove.click()
            self.assertEqual(page.paths, [files[0], None])
            self.assertFalse(page.start.isEnabled())
            self.assertIsNone(page.parallel.result)
            self.assertFalse(page.bar.isVisible())
