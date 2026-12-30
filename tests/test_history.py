"""Проверка окна, версий и журнала DocHelper."""
from pathlib import Path
from tempfile import TemporaryDirectory
import os
import unittest
from unittest.mock import patch
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QPushButton
from dochelper.history import HistoryDialog, releases
from dochelper import CHANGELOG, __version__, windows_version
from dochelper.window import Window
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
                if os.getenv("DOCHELPER_SCREENSHOTS"):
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

    def test_once_after_update(self):
        w=self.w
        with patch.object(w,"show_history",return_value=True) as popup:
            w.restore_session()
            popup.assert_not_called()
            major,minor,patch_number,_ = windows_version(__version__)
            with patch("dochelper.shell.__windows_version__",(major,minor,patch_number+1,1)):
                w.restore_session()
                w.restore_session()
                popup.assert_called_once()
            w.restore_session()
            popup.assert_called_once()
            with patch("dochelper.shell.__windows_version__",(major,minor+1,0,1)):
                w.restore_session()
                w.restore_session()
            self.assertEqual(popup.call_count,2)

