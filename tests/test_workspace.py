"""Приёмочные сценарии утверждённого общего редактора и компактных экранов."""
from pathlib import Path
import hashlib
import os
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt, QPoint, QPointF
from PySide6.QtGui import QImage, QDragEnterEvent, QDragMoveEvent, QDropEvent
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox
from PySide6.QtTest import QTest

from test_documents import setUpModule, word
from test_batch_view import texts, example
from test_parallel import book
from ui_helpers import drop, wait, ROOT
from docami.window import Window


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.w = Window(self.root, restore=False)
        self.w.resize(900,590)
        self.w.show()
        self.addCleanup(self.w.close)
        self.errors = []
        self.w.error = self.errors.append
        self.a = example(self.root/"План.pdf", ["A1","A2","A3"])
        self.b = example(self.root/"Схема.pdf", ["B1","B2"])
        self.photo = self.root/"Парк.jpg"
        pic = QImage(260,145,QImage.Format_RGB32)
        pic.fill(Qt.darkCyan)
        self.assertTrue(pic.save(str(self.photo)))
        self.doc = word(self.root/"Задание.docx",["Word"])
        self.sheet = book(self.root/"Смета.xlsx", {"Цены":[{"A":1}]})
        self.csv = self.root/"Контакты.csv"
        self.csv.write_text("A;B\n1;2",encoding="utf-8")
        self.paths = [self.a,self.b,self.photo,self.doc,self.sheet,self.csv]
        self.sha = lambda: [hashlib.sha256(p.read_bytes()).digest() for p in self.paths]
        self.before = self.sha()

    def tearDown(self):
        self.assertFalse(self.errors)
        self.assertEqual(self.sha(), self.before)

    def test_batch_replace_recalculates(self):
        self.w.convert_link.click()
        self.w.conversion.batch_mode.click()
        p = self.w.conversion.batch
        drop(p.edit,[self.doc,self.sheet])
        self.assertEqual(p.strip.active,{".pdf",".txt"})
        p.common.setCurrentIndex(p.common.findData("txt"))
        drop(p.drop,[self.csv])
        self.assertFalse(p.start.isEnabled())
        self.assertIn(self.csv.name,p.hint.text())
        action = p.inputs.cellWidget(2,3).layout().itemAt(0).widget()
        self.assertIn(self.csv.name,action.accessibleName())
        with patch.object(QFileDialog,"getOpenFileName",side_effect=[("",""),(str(self.photo),"")]):
            action.setFocus()
            QTest.qWait(20)
            QTest.keyClick(action,Qt.Key_Return)
            self.assertEqual(p.paths[-1],self.csv)
            action.click()
        self.assertEqual(p.paths[-1],self.photo)
        self.assertEqual(p.common.currentData(),"pdf")
        self.assertEqual(p.strip.active,{".pdf"})
        self.assertTrue(p.start.isEnabled())
        p.inputs.cellWidget(2,3).layout().itemAt(1).widget().click()
        self.assertEqual(p.paths,[self.doc,self.sheet])
        self.assertEqual(p.common.currentData(),"pdf")
        p.clear.click()
        self.assertEqual(p.strip.active,set(p.strip.icons))

    def test_repeat_selected_difference(self):
        self.w.compare_link.click()
        c = self.w.document_comparison
        from test_documents import pdf
        prev = pdf(self.root/"было.pdf",["A","B"])
        after = pdf(self.root/"стало.pdf",["A","B",None])
        drop(c.drops[0],[prev,after])
        c.start.click()
        wait(self.w)
        self.assertEqual(len(c.changes),1)
        QTest.qWait(240)
        bar = c.views[1].verticalScrollBar()
        listing = c.bar.list
        self.assertEqual(listing.currentIndex().row(),0)
        for action in (lambda: QTest.mouseClick(listing.viewport(),Qt.LeftButton,
                                               pos=listing.visualRect(listing.currentIndex()).center()),
                       c.next.click, lambda: QTest.keyClick(self.w,Qt.Key_F3)):
            bar.setValue(0)
            QTest.qWait(40)
            self.assertEqual(bar.value(),0)
            action()
            QTest.qWait(35)
            self.assertGreater(bar.value(),0)

    def editor(self):
        self.w.pdf_link.click()
        return self.w.pdf_editor.composer

    def render(self,p):
        for _ in range(600):
            QTest.qWait(15)
            if not p.renderer.job and not p.renderer.pending:
                return
        self.fail("Истекло ожидание миниатюр")

    def click_page(self, strip, i, check=False, mods=Qt.NoModifier):
        idx = strip.model().index(i)
        strip.scrollTo(idx)
        QApplication.processEvents()
        rect = strip.visualRect(idx)
        point = rect.topLeft()+QPoint(15,15) if check else rect.center()
        self.assertTrue(strip.viewport().rect().contains(point))
        QTest.mouseClick(strip.viewport(), Qt.LeftButton, mods, point)

    def test_preview_follows_keyboard_focus_without_changing_checks(self):
        p = self.editor()
        drop(p,[self.a,self.b])
        wait(self.w)
        self.click_page(p.input,1)
        p.add_all.click()
        self.render(p)
        self.click_page(p.output,4)
        self.render(p)
        self.assertEqual(p.viewer.key,(p.sources[1],1))
        p.input.setFocus(Qt.BacktabFocusReason)
        self.render(p)
        self.assertEqual(p.viewer.key,(p.sources[0],1))
        self.assertTrue(p.input.previewing)
        self.assertFalse(p.output.previewing)
        self.assertFalse(p.input.checked)
        p.output.setFocus(Qt.TabFocusReason)
        self.render(p)
        self.assertEqual(p.viewer.key,p.refs[4])
        self.assertTrue(p.output.previewing)
        self.assertFalse(p.input.previewing)
        self.assertEqual(p.output.checked,set(range(5)))
        self.assertIn("5",p.remove.text())

    def test_source_checkbox_hit_area_matches_column_edges(self):
        p = self.editor()
        drop(p,[self.a])
        wait(self.w)
        strip = p.input
        p.work.setSizes([314,230,326])
        self.render(p)
        self.assertEqual(strip.columns,3)
        for i in range(3):
            rect = strip.visualRect(strip.model().index(i))
            for corner in (rect.topLeft(),rect.bottomRight()):
                self.assertEqual(strip.indexAt(corner).row(),i)
            for delta in (QPoint(0,15),QPoint(29,33)):
                QTest.mouseClick(strip.viewport(),Qt.LeftButton,pos=rect.topLeft()+delta)
                self.assertEqual(strip.checked,{i} if delta.x()==0 else set())
            QTest.mouseClick(strip.viewport(),Qt.LeftButton,pos=rect.topLeft()+QPoint(30,15))
            self.assertFalse(strip.checked)
            self.assertEqual(p.viewer.key,(p.sources[0],i))
        QTest.mouseClick(p.all,Qt.LeftButton,pos=QPoint(2,2))
        self.assertEqual(strip.checked,{0,1,2})
        QTest.keyClick(p.all,Qt.Key_Space)
        self.assertFalse(strip.checked)
        self.render(p)

    def test_preview_independent_of_cross_file_selection(self):
        p = self.editor()
        drop(p,[self.a,self.b])
        wait(self.w)
        self.render(p)
        self.assertEqual(p.input.model().rowCount(),5)
        self.assertFalse(p.input.checked)
        self.assertFalse(p.insert.isEnabled())
        self.click_page(p.input,4,True)
        self.click_page(p.input,0,True)
        drop(p,[self.photo])
        wait(self.w)
        self.assertEqual(p.input.checked,{0,4})
        self.click_page(p.input,5,True)
        self.click_page(p.input,2)
        self.render(p)
        self.assertEqual(p.viewer.key,(p.sources[0],2))
        self.assertEqual(p.input.checked,{0,4,5})
        self.assertIn("(3)",p.insert.text())
        self.assertFalse(p.refs)
        p.insert.click()
        self.assertEqual([(s.path,n) for s,n in p.refs],[(self.a,0),(self.b,1),(self.photo,0)])
        self.assertFalse(p.input.checked)
        self.assertFalse(p.insert.isEnabled())
        self.assertIs(p.active,p.output)
        self.click_page(p.input,3)
        self.assertIs(p.active,p.input)
        p.start.click()
        wait(self.w)
        target = self.root/"Состав.pdf"
        with patch.object(QFileDialog,"getSaveFileName",return_value=(str(target),"")):
            p.preview.save.click()
            wait(self.w)
        self.render(p)
        from docami.result_preview import read_page
        self.assertEqual(len(texts(target)),3)
        for i,(path,index) in enumerate(((self.a,0),(self.b,1),(p.sources[2].copy,0))):
            self.assertEqual(read_page(target,i).content,read_page(path,index).content)
        self.assertIn("A1",texts(target)[0])
        self.assertIn("B2",texts(target)[1])

    def test_groups_and_add_everything(self):
        p = self.editor()
        drop(p,[self.a,self.b,self.photo])
        wait(self.w)
        self.render(p)
        self.assertEqual(p.input.model().rowCount(),6)
        self.assertEqual(p.viewer.key,(p.sources[0],0))
        self.assertFalse(p.input.checked)
        self.assertTrue(p.add_all.isEnabled())
        self.assertFalse(p.insert.isEnabled())
        QTest.mouseClick(p.input.viewport(),Qt.LeftButton,pos=QPoint(p.input.viewport().width()-32,16))
        self.assertEqual(p.input.checked,{0,1,2})
        self.assertEqual(p.all.checkState(),Qt.PartiallyChecked)
        self.click_page(p.input,4,False,Qt.ControlModifier)
        self.assertEqual(p.input.checked,{0,1,2})
        QTest.keyClick(p.input,Qt.Key_Space,Qt.ControlModifier)
        self.assertEqual(p.input.checked,set(range(5)))
        QTest.keyClick(p.input,Qt.Key_Down)
        self.assertEqual(p.viewer.key,(p.sources[2],0))
        QTest.keyClick(p.input,Qt.Key_Up)
        self.assertEqual(p.viewer.key,(p.sources[1],0))
        self.assertEqual(p.input.checked,set(range(5)))
        p.all.click()
        self.assertEqual(p.input.checked,set(range(6)))
        self.assertFalse(p.refs)
        p.uncheck.click()
        self.assertFalse(p.input.checked)
        self.assertFalse(p.insert.isEnabled())
        p.add_all.click()
        self.assertEqual(p.refs,[(s,n) for s in p.sources for n in range(s.pages)])
        p.start.click()
        wait(self.w)
        self.assertEqual(p.result.pages,6)
        target = self.root/"Все страницы.pdf"
        with patch.object(QFileDialog,"getSaveFileName",return_value=(str(target),"")):
            p.preview.save.click()
            wait(self.w)
        from docami.result_preview import read_page
        self.assertEqual(len(texts(target)),6)
        for i,(source,index) in enumerate(p.refs):
            self.assertEqual(read_page(target,i).content,read_page(source.copy,index).content)
        self.render(p)

    def test_compose_reorder_save_revision_and_error(self):
        p = self.editor()
        drop(p,[self.a,self.b,self.photo])
        wait(self.w)
        self.assertEqual(len(p.sources),3)
        self.render(p)
        self.assertTrue(p.viewer.picture.pixmap())
        for i in (0,2):
            QTest.mouseClick(p.input.viewport(),Qt.LeftButton,
                             pos=p.input.visualRect(p.input.model().index(i)).topLeft()+QPoint(13,13))
        p.insert.click()
        self.click_page(p.input,4,True)
        p.insert.click()
        self.assertEqual([n for s,n in p.refs],[0,2,1])
        p.output.setCurrentIndex(p.output.model().index(2))
        QTest.keyClick(p.output,Qt.Key_Left,Qt.AltModifier)
        self.assertEqual([n for s,n in p.refs],[0,1,2])
        self.click_page(p.input,5,True)
        p.insert.click()
        p.start.click()
        wait(self.w)
        self.assertTrue(p.preview.isVisible())
        old = p.result.path
        self.assertEqual([next(x for x in ("A1","B2","A3") if x in t) for t in texts(old)[:3]],["A1","B2","A3"])
        p.preview.back.click()
        p.start.click()
        wait(self.w)
        self.assertEqual(p.result.path,old)
        p.preview.back.click()
        p.output.setCurrentIndex(p.output.model().index(3))
        QTest.keyClick(p.output,Qt.Key_Delete)
        self.assertIsNone(p.result)
        self.assertEqual(len(p.refs),3)
        refs = p.refs[:]
        bad = self.root/"сломанный.pdf"
        bad.write_bytes(b"bad")
        drop(p,[bad])
        wait(self.w)
        self.assertIn(bad.name,self.errors.pop())
        self.assertEqual(refs,p.refs)
        p.start.click()
        wait(self.w)
        target = self.root/"result.pdf"
        with patch.object(QFileDialog,"getSaveFileName",side_effect=[(str(self.a),""),(str(target),"")]):
            p.preview.save.click()
            wait(self.w)
            self.assertTrue(self.errors.pop())
            p.preview.save.click()
            wait(self.w)
        self.assertEqual(len(texts(target)),3)
        self.assertTrue(p.saved)

    def test_modal_settings(self):
        self.w.convert_link.click()
        self.w.settings_button.click()
        self.assertEqual(self.w.pages.currentIndex(),2)
        dlg = self.w.settings_dialog
        self.assertTrue(dlg.isModal())
        self.assertLessEqual(dlg.width(),650)
        self.w.appearance.selector.setCurrentIndex(2)
        self.assertTrue(self.w.appearance.dark)
        QTest.keyClick(dlg,Qt.Key_Escape)
        self.assertFalse(dlg.isVisible())
        self.assertTrue(self.w.convert_link.isChecked())

    def test_drag_thumbnails_group_position_and_duplicates(self):
        p = self.editor()
        drop(p,[self.a,self.b,self.photo])
        wait(self.w)
        self.render(p)
        dest = p.output
        self.assertTrue(dest.viewport().acceptDrops())

        def drag(src, start, end, scroll=False):
            from PySide6.QtGui import QDrag
            class LocalDrag(QDrag):
                def exec(drag, action):
                    for kind in (QDragEnterEvent, QDragMoveEvent, QDropEvent):
                        class LocalEvent(kind):
                            def source(self):
                                return src
                        event = LocalEvent(QPointF(end),action,drag.mimeData(),Qt.LeftButton,Qt.NoModifier)
                        QApplication.sendEvent(dest.viewport(),event)
                        self.assertTrue(event.isAccepted(),kind)
                        if scroll and kind is QDragMoveEvent:
                            self.assertTrue(dest.edge.isActive())
                            QTest.qWait(220)
                            self.assertGreater(dest.verticalScrollBar().value(),0)
                    return action
            src.scrollTo(src.model().index(start))
            rect = src.visualRect(src.model().index(start))
            with patch("docami.page_strip.QDrag", LocalDrag):
                QTest.mousePress(src.viewport(), Qt.LeftButton, pos=rect.center())
                QTest.mouseMove(src.viewport(), rect.center()+QPoint(28,0))
                QTest.mouseRelease(src.viewport(), Qt.LeftButton, pos=rect.center()+QPoint(28,0))
            QApplication.processEvents()

        for i in [0,2]:
            self.click_page(p.input,i,True)
        drag(p.input,0,QPoint(40,40))
        self.assertEqual([n for s,n in p.refs],[0,2])
        self.click_page(p.input,4,True)
        p.insert.click()
        self.click_page(p.input,1,True)
        drag(p.input,5,dest.visualRect(dest.model().index(1)).bottomLeft()+QPoint(36,-12))
        self.assertEqual(p.input.checked,{1})
        p.uncheck.click()
        self.assertEqual([(s.path,n) for s,n in p.refs],
                         [(self.a,0),(self.a,2),(self.photo,0),(self.b,1)])
        self.assertEqual(p.viewer.key,p.refs[2])
        self.assertIn("Парк.jpg",dest.currentIndex().data(Qt.AccessibleTextRole))
        drag(dest,2,QPoint(5,45))
        self.assertEqual(p.refs[0][0].path,self.photo)
        self.click_page(p.input,5,True)
        p.at.setValue(2)
        p.insert.click()
        self.assertEqual(p.refs[0],p.refs[1])
        self.assertEqual(len(p.refs),5)
        p.insert_refs([(p.sources[1],0)]*12,5)
        dest.reset_items(p.refs,0,checked=(0,2))
        QTest.qWait(80)
        first, third = p.refs[0],p.refs[2]
        drag(dest,0,QPoint(40,dest.viewport().height()-4),scroll=True)
        self.assertFalse(dest.edge.isActive())
        self.assertIsNone(dest.marker)
        self.assertGreater(min(dest.checked),1)
        self.assertEqual([p.refs[i] for i in dest.selected_rows()],[first,third])
        self.render(p)

    def test_conversion_options_keep_short_fields_together(self):
        self.w.convert_link.click()
        c = self.w.conversion
        drop(c.single,[self.a])
        for width,height in ((900,590),(1150,800)):
            self.w.resize(width,height)
            for kind in ("png","jpg","docx"):
                c.choose(kind)
                QTest.qWait(35)
                for field in (c.first,c.last,c.quality,c.keep_layout):
                    if field.isVisible():
                        self.assertLessEqual(field.width(), field.sizeHint().width()+32)
                        self.assertGreaterEqual(field.width(), field.minimumSizeHint().width())

    def test_resize_panes_and_preview_without_check(self):
        p = self.editor()
        drop(p,[self.a,self.b,self.photo])
        wait(self.w)
        self.click_page(p.input,4,True)
        for sizes in ([1,1,700],[350,500,1],[190,230,450]):
            p.work.setSizes(sizes)
            self.render(p)
            self.assertGreaterEqual(p.all.width(),p.all.sizeHint().width())
            self.assertGreaterEqual(p.viewer.width(),310)
            self.click_page(p.input,2,False,Qt.ShiftModifier)
            self.assertEqual(p.viewer.key,(p.sources[0],2))
            self.assertEqual(p.input.checked,{4})
        self.render(p)

    def test_long_feed_limits_keyboard_and_sticky_header(self):
        p = self.editor()
        long = example(self.root/"Длинный.pdf",[f"A{i}" for i in range(1,500)])
        before = hashlib.sha256(long.read_bytes()).digest()
        drop(p,[long,self.b,self.photo])
        wait(self.w)
        self.render(p)
        strip = p.input
        self.assertEqual(strip.model().rowCount(),502)
        self.assertLess(len(p.renderer.cache),40)
        self.assertFalse(p.add_all.isEnabled())
        self.assertIn("500",p.tip.text())
        strip.setFocus()
        QTest.keyClick(strip,Qt.Key_End)
        QTest.keyClick(strip,Qt.Key_Space)
        self.assertEqual(strip.checked,{501})
        QTest.keyClick(strip,Qt.Key_A,Qt.ControlModifier)
        self.assertIn("500",self.errors.pop())
        self.assertEqual(strip.checked,{501})
        self.assertEqual(strip.group_at(QPoint(10,12)),0)
        QTest.mouseClick(strip.viewport(),Qt.LeftButton,pos=QPoint(strip.viewport().width()-40,12))
        self.assertEqual(strip.checked,set(range(499))|{501})
        self.assertTrue(p.insert.isEnabled())
        self.assertIn("(500)",p.insert.text())
        self.click_page(strip,500,True)
        self.assertIn("500",self.errors.pop())
        self.assertEqual(strip.checked,set(range(499))|{501})
        self.assertLessEqual(len(p.renderer.pending),25)
        self.render(p)
        if os.getenv("DOCAMI_FEED_SCREENSHOTS"):
            folder = ROOT/"output"/"qa-pdf-sources"
            folder.mkdir(parents=True,exist_ok=True)
            self.assertTrue(self.w.grab().save(str(folder/"limit.png")))
        p.insert.click()
        self.assertEqual(len(p.refs),500)
        self.assertEqual(p.refs[-1],(p.sources[2],0))
        self.assertFalse(p.add_all.isEnabled())
        self.click_page(strip,499,True)
        self.assertIn("500",p.tip.text())
        self.assertFalse(p.insert.isEnabled())
        self.render(p)
        self.assertLessEqual(p.renderer.used,p.renderer.budget)
        self.assertEqual(hashlib.sha256(long.read_bytes()).digest(),before)

    def test_feed_add_cancel_or_failure_keeps_selection(self):
        from docami.pdf_editor import prepare_sources
        p = self.editor()
        drop(p,[self.a])
        wait(self.w)
        self.click_page(p.input,1,True)
        self.render(p)
        bad = self.root/"Ошибка.pdf"
        bad.write_bytes(b"bad")
        drop(p,[self.b,bad])
        wait(self.w)
        self.assertIn(bad.name,self.errors.pop())
        entered,release = Event(),Event()
        def hold(*args):
            result = prepare_sources(*args)
            entered.set()
            release.wait(5)
            return result
        with patch("docami.pdf_editor.prepare_sources",side_effect=hold):
            drop(p,[self.b,self.photo])
            try:
                self.assertTrue(entered.wait(4))
                p.cancel.click()
            finally:
                release.set()
                wait(self.w)
        self.assertEqual(p.input.model().rowCount(),3)
        self.assertEqual(p.input.checked,{1})
        self.assertEqual(p.viewer.key,(p.sources[0],1))
        self.assertTrue(p.insert.isEnabled())
        self.assertEqual(list(Path(p.session.name).glob("*.pdf")),[p.sources[0].copy])

    def test_long_strip_preserves_visible_position_and_group_count(self):
        p = self.editor()
        drop(p,[self.a])
        wait(self.w)
        p.insert_refs([(p.sources[0],i%3) for i in range(500)],0)
        self.render(p)
        strip = p.output
        strip.setFocus()
        QTest.keyClick(strip,Qt.Key_End)
        QTest.qWait(70)
        self.w.resize(1150,800)
        QTest.qWait(120)
        self.assertEqual(strip.currentIndex().row(),499)
        self.assertTrue(strip.viewport().rect().contains(strip.visualRect(strip.currentIndex()).center()))
        self.assertIn("Выбрано 500",p.count.text())
        self.assertLessEqual(p.count.sizeHint().width(),p.count.width())

    def test_boundary_move_keeps_preview_and_keyboard_group(self):
        p = self.editor()
        drop(p,[self.a])
        wait(self.w)
        for i in (2,1,0):
            p.insert_refs([(p.sources[0],i)],0)
        p.start.click()
        wait(self.w)
        path = p.result.path
        p.preview.back.click()
        QTest.keyClick(p.output,Qt.Key_Left,Qt.AltModifier)
        self.assertTrue(path.exists())
        QTest.keyClick(p.output,Qt.Key_Right,Qt.ShiftModifier)
        self.assertEqual(p.output.checked,{0,1})
        QTest.keyClick(p.output,Qt.Key_Right,Qt.AltModifier)
        self.assertEqual([n for _,n in p.refs],[2,0,1])
        self.assertFalse(path.exists())

    def test_viewer_zoom_steps_and_logical_size(self):
        p = self.editor()
        v = p.viewer
        self.assertFalse(v.zoom.isEnabled())
        drop(p,[self.a])
        wait(self.w)
        self.render(p)
        self.assertTrue(v.zoom.isEnabled())
        fitted = v.picture.height()
        v.step(1)
        self.assertEqual(v.zoom.currentText(),"50 %")
        self.assertGreater(v.picture.height(),fitted)
        self.assertAlmostEqual(v.picture.height(),750,delta=1)
        v.step(-1)
        self.assertEqual(v.picture.height(),fitted)
        p.clear.click()
        self.assertFalse(v.zoom.isEnabled())

    def test_dispose_and_cancel_discard_late_work(self):
        from docami.result_preview import read_page
        p = self.editor()
        entered, release = Event(), Event()
        def pause(*args, **kwargs):
            entered.set()
            release.wait(5)
            return read_page(*args, **kwargs)
        with patch("docami.page_strip.read_page", side_effect=pause):
            drop(p,[self.a])
            wait(self.w)
            try:
                self.assertTrue(entered.wait(2))
                old = Path(p.session.name)
                p.clear.click()
                self.assertFalse(p.sources)
                self.assertTrue(old.exists())
            finally:
                release.set()
                self.render(p)
            self.assertFalse(old.exists())
            self.assertFalse(p.renderer.cache)
        drop(p,[self.photo])
        wait(self.w)
        p.add_all.click()
        self.render(p)
        entered.clear()
        release.clear()
        with patch("docami.pdf_editor.read_page", side_effect=pause):
            p.start.click()
            try:
                self.assertTrue(entered.wait(4))
                p.cancel.click()
            finally:
                release.set()
                wait(self.w)
        self.assertFalse(p.preview)
        self.assertTrue(p.start.isEnabled())
        self.assertEqual(len(list(Path(p.session.name).glob("*.pdf"))),1)

    def test_batch_assembly_preserves_previous_and_split_snapshot(self):
        self.w.convert_link.click()
        c = self.w.conversion
        c.batch_mode.click()
        drop(c.batch.edit,[self.doc,self.photo])
        c.batch.assemble.click()
        self.assertIn(self.doc.name,self.errors.pop())
        c.batch.clear.click()
        drop(c.batch.edit,[self.a,self.photo])
        c.batch.assemble.click()
        wait(self.w)
        p = self.w.pdf_editor.composer
        self.assertEqual(len(p.refs),4)
        self.w.convert_link.click()
        with patch.object(QMessageBox,"question",return_value=QMessageBox.Cancel):
            c.batch.assemble.click()
        self.assertEqual(len(p.refs),4)
        self.assertEqual(self.w.pages.currentIndex(),2)
        self.w.pdf_link.click()
        self.w.pdf_editor.split.click()
        q = self.w.pdf_editor.parts
        other = self.root/"Снимок.PDF"
        other.write_bytes(self.b.read_bytes())
        drop(q.edit,[other])
        wait(self.w)
        self.render(q)
        self.assertTrue(q.viewer.picture.pixmap())
        q.viewer.next.click()
        q.pages.click()
        wait(self.w)
        self.assertEqual(q.preview.index, 1)
        q.preview.back.click()
        other.write_bytes(self.a.read_bytes())
        q.start.click()
        wait(self.w)
        self.assertEqual(len(q.outputs),2)
        self.assertIn("B2", texts(q.outputs[1][1].result.path)[0])
        self.assertEqual(other.read_bytes(),self.a.read_bytes())
        self.render(p)

    def test_editor_limits_overflow_and_late_revision(self):
        p = self.editor()
        drop(p,[self.a]*6)
        wait(self.w)
        self.render(p)
        self.click_page(p.input,0,True)
        QTest.keyClick(p.input,Qt.Key_End)
        self.assertIs(p.viewer.key[0],p.sources[5])
        self.assertGreater(p.input.verticalOffset(),0)
        self.assertEqual(p.input.checked,{0})
        p.insert_refs([(p.sources[1],0)]*500,0)
        self.click_page(p.input,17,True)
        self.assertFalse(p.insert.isEnabled())
        self.assertFalse(p.add_all.isEnabled())
        self.assertIn("500",p.insert.toolTip())
        self.assertEqual(len(p.refs), 500)
        p.output.checked = set(range(1,500))
        p.remove.click()
        self.assertEqual(len(p.refs),1)
        self.render(p)
        entered, release = Event(), Event()
        from docami.result_preview import read_page
        def delayed(*args):
            entered.set()
            release.wait(5)
            return read_page(*args)
        with patch("docami.pdf_editor.read_page", side_effect=delayed):
            p.start.click()
            try:
                self.assertTrue(entered.wait(4))
                p.invalidate()
            finally:
                release.set()
                wait(self.w)
        self.assertIsNone(p.result)
        self.assertIsNone(p.preview)
        self.assertEqual(len(list(Path(p.session.name).glob("*.pdf"))),6)

    def test_close_while_thumbnail_is_pending(self):
        from docami.result_preview import read_page
        p = self.editor()
        entered, release = Event(), Event()
        def delayed(*args, **kwargs):
            entered.set()
            release.wait(5)
            return read_page(*args, **kwargs)
        other = Window(self.root/"close-test", restore=False)
        other.show()
        other.pdf_link.click()
        panel = other.pdf_editor.composer
        workspace = other.workspace
        with patch("docami.page_strip.read_page", side_effect=delayed):
            drop(panel,[self.a])
            wait(other)
            try:
                self.assertTrue(entered.wait(3))
                self.assertFalse(other.close())
                self.assertTrue(workspace.exists())
            finally:
                release.set()
            for _ in range(150):
                QTest.qWait(20)
                if not workspace.exists():
                    break
            self.assertFalse(workspace.exists())

    def test_workspace_layouts(self):
        w = self.w
        c = w.conversion
        p = self.editor()
        drop(p,[self.a,self.b,self.photo])
        wait(w)
        self.render(p)
        for theme in ("light","dark"):
            w.appearance.choose(theme=="dark")
            QTest.qWait(365)
            for width,height in ((900,590),(1150,800)):
                def capture(name, widget=None):
                    QTest.qWait(40)
                    canvas = w.pages.currentWidget()
                    self.assertEqual(canvas.verticalScrollBar().maximum(),0,name)
                    self.assertEqual(canvas.horizontalScrollBar().maximum(),0,name)
                    self.assertEqual((w.width(),w.height()),(width,height))
                    if os.getenv("DOCAMI_FEED_SCREENSHOTS"):
                        folder = ROOT/"output"/"qa-pdf-sources"/f"{theme}-{width}"
                        folder.mkdir(parents=True,exist_ok=True)
                        self.assertTrue((widget or w).grab().save(str(folder/(name+".png"))))
                w.resize(width,height)
                w.compare_link.click()
                drop(w.document_comparison.drops[0],[self.doc])
                capture("compare")
                w.convert_link.click()
                c.single_mode.click()
                drop(c.single,[self.sheet])
                wait(w)
                capture("single")
                c.batch_mode.click()
                c.batch.clear.click()
                drop(c.batch.edit,[self.doc,self.sheet,self.csv])
                capture("conflict")
                c.batch.clear.click()
                drop(c.batch.edit,[self.photo,self.photo])
                capture("photos")
                w.settings_button.click()
                capture("settings",w.settings_dialog)
                w.settings_dialog.reject()
                w.pdf_link.click()
                self.click_page(p.input,0)
                self.render(p)
                capture("loaded")
                self.assertEqual(p.input.verticalScrollBar().maximum(),0)
                self.assertGreaterEqual(p.input.height_px,84)
                self.assertGreaterEqual(p.viewer.width(),310)
                self.assertGreaterEqual(p.viewer.picture.height(),260)
                p.all.click()
                capture("all")
                p.uncheck.click()
                for i in [5,0,4]:
                    self.click_page(p.input,i,True)
                self.click_page(p.input,1)
                self.render(p)
                capture("select")
                p.insert.click()
                self.click_page(p.output,1)
                self.render(p)
                capture("result")
                self.click_page(p.output,2)
                self.render(p)
                self.assertEqual(p.viewer.key,(p.sources[2],0))
                self.assertTrue(p.viewer.picture.pixmap())
                p.start.click()
                wait(w)
                p.preview.page_list.setCurrentIndex(2)
                wait(w)
                capture("preview",p.preview)
                p.preview.back.click()
                p.output.checked = set(range(3))
                p.remove.click()
                self.render(p)
                self.assertFalse(p.refs)
                self.assertIsNone(p.result)
                self.assertLessEqual(p.renderer.used,p.renderer.budget)
