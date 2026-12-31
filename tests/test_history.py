"""Проверка окна, версий и журнала Docami."""
from pathlib import Path
from tempfile import TemporaryDirectory
import os
import unittest
from unittest.mock import patch
from PySide6.QtCore import QTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QScrollArea
from docami.history import HistoryDialog, ReleaseCard, releases
from docami import CHANGELOG, __version__, windows_version
from docami.window import Window
from test_documents import setUpModule
from ui_helpers import ROOT


class HistoryTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.w = Window(self.folder, restore=False)
        self.addCleanup(self.w.close)

    def test_beta_and_history(self):
        w=self.w
        self.assertIn(__version__,w.version_button.text())
        self.assertTrue(w.documents.isEnabled())
        self.assertFalse(hasattr(w, "generation"))
        self.assertEqual(w.pages.currentIndex(),0)
        self.assertFalse(any("Сравнить с ручной книгой" in b.text() for b in w.findChildren(QPushButton)))
        opened=[]
        def inspect():
            dialog=QApplication.activeModalWidget()
            opened.append(isinstance(dialog,HistoryDialog))
            if dialog:
                if os.getenv("DOCAMI_SCREENSHOTS"):
                    dialog.grab().save(str(ROOT/"output"/"beta-history.png"))
                dialog.accept()
        QTimer.singleShot(100,inspect)
        w.version_button.click()
        self.assertEqual(opened,[True])
        first=CHANGELOG.read_text(encoding="utf-8")
        file=self.folder/"history.md"
        file.write_text(first+"\n## 0.0.1 | 10.01.2026\n### Архив\n- Пример\n",encoding="utf-8")
        self.assertEqual(len(releases(file)),len(releases())+1)
        file.write_text(first+"\n"+first,encoding="utf-8")
        with self.assertRaises(ValueError):
            releases(file)

    def test_build_numbers(self):
        versions=["0.1.0b","0.1.0b2","0.1.0b10","0.1.0","0.1.1b","0.2.0b","0.2.0","0.2.1b","0.3.0b","1.0.0"]
        keys=list(map(windows_version,versions))
        self.assertEqual(keys,sorted(set(keys)))
        for invalid in ("0.1","1.2.3b0","1.2.3b65535","1.2.70000","test"):
            with self.assertRaises(ValueError):
                windows_version(invalid)

    def test_collapsed_releases_and_keyboard(self):
        items = releases()
        for dark in (True, False):
            self.w.appearance.choose(dark)
            dialog = HistoryDialog(self.w, items)
            self.addCleanup(dialog.close)
            dialog.show()
            QTest.qWait(50)
            cards = dialog.findChildren(ReleaseCard)
            self.assertEqual(len(cards), len(items))
            self.assertTrue(cards[0].details.isVisible())
            self.assertTrue(all(not c.toggle.isChecked() and c.details is None for c in cards[1:]))
            for item, card in zip(items, cards):
                texts = [lab.text() for lab in card.toggle.findChildren(QLabel) if lab.text()]
                self.assertEqual(texts, [item.version, item.groups[0][0]])
            if os.getenv("DOCAMI_SCREENSHOTS"):
                mode = "dark" if dark else "light"
                dialog.grab().save(str(ROOT/"output"/f"release-history-{mode}.png"))
            cards[1].toggle.click()
            self.assertTrue(cards[1].details.isVisible())
            self.assertTrue(cards[0].toggle.isChecked())
            self.assertEqual([x.text() for x in cards[1].details.findChildren(QLabel,"change")],
                             [point for _, points in items[1].groups for point in points])
            QTest.keyClick(cards[1].toggle, Qt.Key_Space)
            self.assertFalse(cards[1].details.isVisible())
            cards[0].toggle.click()
            self.assertFalse(cards[0].details.isVisible())
            dialog.resize(450,360)
            QApplication.processEvents()
            self.assertEqual(dialog.findChild(QScrollArea).horizontalScrollBar().maximum(), 0)
            dialog.close()

    def test_first_start_and_menu_reset_expansion(self):
        states = []
        def inspect():
            dialog = QApplication.activeModalWidget()
            if isinstance(dialog, HistoryDialog):
                cards = dialog.findChildren(ReleaseCard)
                states.append([i for i, card in enumerate(cards) if card.toggle.isChecked()])
                cards[1].toggle.click()
                dialog.accept()
        for show in (self.w.restore_session, self.w.version_button.click):
            QTimer.singleShot(60, inspect)
            show()
        self.assertEqual(states, [[0], [0]])

    def test_once_after_update(self):
        w=self.w
        with patch.object(w,"show_history",return_value=True) as popup:
            w.restore_session()
            w.restore_session()
            popup.assert_called_once()
            popup.reset_mock()
            major,minor,patch_number,_ = windows_version(__version__)
            with patch("docami.shell.__windows_version__",(major,minor,patch_number+1,1)):
                w.restore_session()
                w.restore_session()
                popup.assert_called_once()
            w.restore_session()
            popup.assert_called_once()
            with patch("docami.shell.__windows_version__",(major,minor+1,0,1)):
                w.restore_session()
                w.restore_session()
            self.assertEqual(popup.call_count,2)

