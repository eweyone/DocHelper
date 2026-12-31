"""Раздельная установка, импорт и каналы. Только временные локальные файлы."""
import json
from dataclasses import asdict, replace
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

os.environ["QT_QPA_PLATFORM"] = "offscreen"
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from PySide6.QtCore import QFile
from PySide6.QtWidgets import QApplication

from docami import PROFILE, NAME, LEGACY_PROFILE, updates, installer
from build_windows import check_modules


class SplitTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.old = self.root / "DocHelper"
        self.old.mkdir()
        self.app = QApplication.instance() or QApplication([])

    def test_other_product_rejected_even_with_same_signer(self):
        key = Ed25519PrivateKey.generate()
        release = updates.Release(1, "1.0.0", 1, "0"*64, "test")
        for product in ("DocHelper", "DocHelperDocuments", "Docami", "OtherApp"):
            raw = json.dumps(asdict(replace(release, product=product+"/windows-x64/v1"))).encode()
            args = raw, key.sign(raw), key.public_key().public_bytes_raw()
            if product in (LEGACY_PROFILE, NAME):
                checked = updates.verify(*args)
                self.assertEqual(checked.product, product+"/windows-x64/v1")
                self.assertEqual(checked.filename, f"{product}-1.0.0-1.exe")
            else:
                with self.assertRaises(updates.UpdateError):
                    updates.verify(*args)

    def test_old_shortcut_survives(self):
        home = self.root / PROFILE
        home.mkdir()
        old = self.old / "DocHelper.exe"
        old.write_bytes(b"old")
        shortcut = self.root / "DocHelper.lnk"
        self.assertTrue(QFile.link(str(old), str(shortcut)))
        source = self.root / "new.exe"
        source.write_bytes(b"new")
        target = installer.install(home, source, self.root)
        installer.install(home, source, self.root)
        self.assertEqual(old.read_bytes(), b"old")
        self.assertEqual(Path(QFile.symLinkTarget(str(shortcut))), old)
        new, = [p for p in self.root.glob("*.lnk") if p != shortcut]
        self.assertEqual(new.name, "Docami.lnk")
        self.assertEqual(Path(QFile.symLinkTarget(str(new))), target)
        self.assertEqual(target.read_bytes(), b"new")

    def test_independent_entry_point(self):
        root = Path(__file__).resolve().parents[1]
        key = Ed25519PrivateKey.generate()
        (self.root / "test.pub").write_bytes(key.public_key().public_bytes_raw())
        check = ("import main; from pathlib import Path; main.PUBLIC_KEY = Path('test.pub'); "
                 "raise SystemExit(main.main())")
        subprocess.run([sys.executable, "-B", "-c", check, "--self-test"], check=True,
                       cwd=self.root, timeout=40, env=dict(os.environ, PYTHONPATH=str(root/"src")))
        sources = {p.name for p in (root / "src").iterdir() if p.is_dir() or p.suffix == ".py"}
        self.assertEqual(sources - {"__pycache__"}, {"main.py", "docami"})

    def test_build_modules(self):
        check_modules(["docami", "docami.window", "pathlib", "PySide6.QtCore"])
        for modules in (["pathlib"], ["docami", "unrelated_package.module"]):
            with self.assertRaises(RuntimeError):
                check_modules(modules)

    def test_profile(self):
        self.assertEqual(PROFILE, "Docami")
        release = updates.Release(42, "0.5.2b", 1, "0"*64, "test")
        self.assertEqual(release.product, "DocHelperDocuments/windows-x64/v1")
        self.assertEqual(release.filename, "DocHelperDocuments-0.5.2b-42.exe")
        self.assertEqual(NAME, "Docami")
        self.assertEqual(installer.NAME, PROFILE + ".exe")
