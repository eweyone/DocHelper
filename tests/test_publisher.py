"""Проверка инструментов владельца с временным ключом и локальным архивом."""
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import publisher as p
from dochelper import updates as u


class PublisherTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.enterContext(patch.multiple(p, HOME=root, PRIVATE=root/"test.dpapi", DIST=root,
                                        PUBLIC_KEY=root/"config"/"test.pub", OUT=root/"transfer",
                                        RECEIPT=root/"verified.json"))
        self.enterContext(redirect_stdout(StringIO()))
        p.setup()

    def test_backup_restore(self):
        original = p.PUBLIC_KEY.read_bytes()
        p.setup()
        with patch.object(p, "getpass", return_value="only-a-temporary-test"):
            p.backup()
            pem = next(p.HOME.glob("backup*.pem"))
            self.assertIn(b"ENCRYPTED PRIVATE KEY", pem.read_bytes())
            with self.assertRaises(ValueError):
                p.setup(True)
            with patch.object(p, "PRIVATE", p.HOME / "restored.dpapi"), patch("builtins.input", return_value=str(pem)):
                p.setup(True)
                self.assertEqual(p.keypair().public_key().public_bytes_raw(), original)

    def test_open_only_completed_local_package(self):
        exe = p.DIST / "DocHelper-test.exe"
        exe.write_bytes(b"test")
        with patch.object(p.os, "startfile") as open_folder:
            with self.assertRaises(ValueError):
                p.main(["prepare", "--open"])
            open_folder.assert_not_called()
            p.record_build(exe)
            p.main(["prepare", "--open"])
            target, = p.OUT.iterdir()
            open_folder.assert_called_once_with(str(target))
            self.assertEqual({x.name for x in target.iterdir()}, {"releases", "latest.sig", "latest.json"})
            with self.assertRaises(ValueError):
                p.main(["prepare", "--open"])
            self.assertEqual(open_folder.call_count, 1)

    def test_signed_rollback_and_build_binding(self):
        exe = p.DIST / "DocHelper-test.exe"
        with patch.object(p, "__version__", "0.0.1b"):
            exe.write_bytes(b"first")
            p.record_build(exe)
            p.prepare()
            with self.assertRaises(ValueError):
                p.prepare()
        exe.write_bytes(b"modified")
        p.record_build(exe)
        exe.write_bytes(b"second")
        with self.assertRaises(ValueError):
            p.prepare()
        p.record_build(exe)
        p.prepare()
        with patch("builtins.input", return_value="1"):
            p.prepare(rollback=True)
        items = sorted(p.OUT.iterdir())
        self.assertEqual(len(items), 3)
        cache = p.HOME / "trial"
        back = u.check(items[-1], cache, p.PUBLIC_KEY.read_bytes())
        self.assertEqual(back.rollback_from, p.__version__)
        self.assertEqual(back.version, "0.0.1b")
        u.download(items[-1], cache, back)
        self.assertEqual((cache / "candidate.exe").read_bytes(), b"first")
