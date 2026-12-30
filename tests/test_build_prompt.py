"""Проверка настоящих BAT с заглушками вместо тяжёлой сборки и публикации."""
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest


@unittest.skipUnless(os.name == "nt", "Командные файлы Windows")
class BuildPrompt(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "build").mkdir()
        (self.root / "build" / "verified.json").write_text("previous")
        for name in ("build.bat", "prepare_update.bat"):
            source = (Path(__file__).resolve().parents[1] / name).read_text(encoding="utf-8")
            (self.root / name).write_text(source.replace(r".venv\Scripts\python.exe", f'"{sys.executable}"'),
                                           encoding="utf-8")
        (self.root / "test.bat").write_text("@exit /b 0\n")
        (self.root / "build_windows.py").write_text("print('build OK')\n")
        (self.root / "publisher.py").write_text("import sys\nprint('called', *sys.argv[1:])\n")

    def build(self, answer, *args):
        return subprocess.run(["cmd.exe", "/d", "/c", "build.bat", *args], input=answer,
                              cwd=self.root, timeout=15, capture_output=True)

    def test_choice(self):
        only = self.build(b"1\r\n")
        self.assertEqual(only.returncode, 0, only.stderr)
        self.assertFalse((self.root / "build" / "verified.json").exists())
        self.assertNotIn(b"called", only.stdout)
        package = self.build(b"2\r\n")
        self.assertEqual(package.returncode, 0, package.stderr)
        self.assertIn(b"called prepare --open", package.stdout)
        self.assertNotIn(b"called draft", package.stdout)
        draft = self.build(b"3\r\n")
        self.assertEqual(draft.returncode, 0, draft.stderr)
        self.assertIn(b"called draft", draft.stdout)
        self.assertNotIn(b"called prepare", draft.stdout)
        self.assertNotIn(b"called", self.build(b"").stdout)
        skip = self.build(b"3\r\n", "--no-package")
        self.assertEqual(skip.returncode, 0)
        self.assertNotIn(b"called", skip.stdout)

    def test_no_prompt_on_failure(self):
        (self.root / "build_windows.py").write_text("raise SystemExit(1)\n")
        failed = self.build(b"3\r\n")
        self.assertNotEqual(failed.returncode, 0)
        self.assertNotIn(b"called", failed.stdout)
        (self.root / "test.bat").write_text("@exit /b 1\n")
        self.assertNotEqual(self.build(b"3\r\n").returncode, 0)

    def test_draft_failure_is_reported(self):
        (self.root / "publisher.py").write_text("raise SystemExit(7)\n")
        self.assertEqual(self.build(b"3\r\n").returncode, 7)
