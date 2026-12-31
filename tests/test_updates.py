"""Только локальные каталоги и одноразовые ключи. Тесты не обращаются к серверу."""
from dataclasses import replace
from hashlib import sha256
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from PySide6.QtWidgets import QApplication, QCheckBox
from PySide6.QtGui import QFontDatabase
from PySide6.QtCore import QFile, QLockFile, QPoint, Qt
from PySide6.QtTest import QTest
from docami import PROFILE, NAME, __version__, installer, updates as u
from docami.update_view import UpdatePage
from docami.window import Window
from docami.widgets import theme
import publisher


class UpdateTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.home = self.root / "Тест профиля"
        self.home.mkdir()
        self.cache = self.home / "updates"
        self.private = Ed25519PrivateKey.generate()
        self.pub = self.private.public_key().public_bytes_raw()
        self.exe = self.root / "test.exe"
        self.content = b"test exe"
        self.exe.write_bytes(self.content)
        self.release = u.Release(1, "10.0.0b", len(self.content), sha256(self.content).hexdigest(),
                                 "Тест обновления")
        self.source = self.package(self.release)
        self.target = self.home / installer.NAME
        self.target.write_bytes(b"old")

    def package(self, release):
        return publisher.make_package(self.root / "transfer", self.exe, release, self.private)

    def stage(self):
        release = u.check(self.source, self.cache, self.pub)
        u.download(self.source, self.cache, release)
        self.assertEqual(u.staged(self.cache, self.pub), release)

    def test_next_docami_channel_preserves_settings(self):
        self.release = replace(self.release, product="Docami/windows-x64/v1", sequence=2)
        self.source = self.package(self.release)
        self.assertTrue((self.source/"releases"/"Docami-10.0.0b-2.exe").is_file())
        self.stage()
        (self.home/"preferences.ini").write_bytes(b"settings")
        with patch.object(installer, "probe"):
            self.assertEqual(installer.apply(self.home, self.pub, __version__, False), self.release.version)
        self.assertEqual(self.target.read_bytes(), self.content)
        self.assertEqual((self.home/"preferences.ini").read_bytes(), b"settings")

    def test_no_update_channel_for_portable_or_source(self):
        app = QApplication.instance() or QApplication([])
        with patch.object(u, "source_path", side_effect=AssertionError):
            window = Window(self.home, restore=False)
        self.addCleanup(window.close)
        control = window.updates
        with patch.object(control, "run") as worker:
            control.start()
            control.check()
            worker.assert_not_called()
        self.assertFalse(control.hourly.isActive())
        panel = UpdatePage(control)
        self.assertTrue(panel.check.isHidden())
        self.assertTrue(panel.action.isHidden())
        panel.close()

    def test_package_and_upgrade(self):
        self.assertEqual({str(i.relative_to(self.source).as_posix()) for i in self.source.rglob("*")
                          if i.is_file()}, {"latest.json", "latest.sig", "releases/"+self.release.filename})
        self.assertIsNone(u.check(self.source, self.cache, self.pub, "10.0.0b"))
        self.assertIsNone(u.check(self.source, self.cache, self.pub, "10.0.0"))
        self.stage()
        (self.home / "preferences.ini").write_bytes(b"settings")
        with patch.object(installer, "probe") as smoke, patch.object(installer, "launch") as launch:
            installer.apply(self.home, self.pub, __version__, False)
            smoke.assert_called_once_with(self.target)
            launch.assert_not_called()
        self.assertEqual(self.target.read_bytes(), self.content)
        self.assertEqual((self.home / "backup" / installer.NAME).read_bytes(), b"old")
        self.assertEqual((self.home / "preferences.ini").read_bytes(), b"settings")

    def test_hourly_notification_and_page(self):
        app = QApplication.instance() or QApplication([])
        app.setStyleSheet(theme())
        with patch.object(installer, "managed", return_value=True):
            window = Window(self.home, restore=False)
        self.addCleanup(window.close)
        window.show()
        c = window.updates
        self.assertIsInstance(c.source, u.github.GitHub)
        panel = UpdatePage(c)
        options = panel.findChildren(QCheckBox)
        self.assertEqual([o.isChecked() for o in options], [True, True, False])
        self.assertEqual(options[0].text(), "Проверять наличие обновлений при запуске и каждый час")
        panel.deleteLater()
        key = self.root / "test.pub"
        key.write_bytes(self.pub)
        self.enterContext(patch.object(u, "PUBLIC_KEY", key))
        c.source = self.source
        c.set_option("download", False)

        def finish():
            end = time.monotonic() + 5
            while c.busy and time.monotonic() < end:
                QTest.qWait(20)
            self.assertFalse(c.busy)

        c.start()
        self.assertTrue(c.hourly.isActive())
        self.assertEqual(c.hourly.interval(), 3600000)
        finish()
        self.assertFalse(c.ready)
        self.assertEqual(c.nav.objectName(), "updateAvailable")
        self.assertTrue(c.notice.isVisible())
        self.assertEqual(c.nav.text(), "")
        self.assertEqual(c.nav.toolTip(), "Доступно обновление")
        self.assertTrue(c.nav.isVisible())
        self.assertIn(c.nav.toolTip(), c.notice.title.text())
        self.assertIn(self.release.version, c.notice.detail.text())
        window.resize(990, 650)
        app.processEvents()
        self.assertFalse(c.notice.isWindow())
        area = window.rect()
        self.assertEqual(c.notice.geometry().topRight(), area.topRight() + QPoint(-20, 20))
        self.assertGreater(c.notice.height(), c.notice.title.height() + c.notice.detail.height())
        QTest.mouseClick(c.notice.dismiss, Qt.LeftButton)
        self.assertFalse(c.notice.isVisible())
        c.hourly.timeout.emit()
        finish()
        self.assertFalse(c.notice.isVisible())

        newer = replace(self.release, version="10.0.1b", sequence=2)
        c.source = self.package(newer)
        c.set_option("download", True)
        c.hourly.timeout.emit()
        finish()
        self.assertTrue(c.notice.isVisible())
        self.assertTrue(c.ready)
        QTest.mouseClick(c.notice.open, Qt.LeftButton)
        self.assertTrue(window.update_page.isVisible())
        self.assertIn(newer.version, window.update_page.title.text())
        self.assertFalse(c.notice.isVisible())
        window.update_page.close_btn.click()
        self.assertTrue(c.later)
        c.hourly.timeout.emit()
        finish()
        self.assertTrue(c.later)
        self.assertTrue(c.ready)
        c.source = self.root / "offline"
        c.hourly.timeout.emit()
        finish()
        self.assertTrue(c.ready)
        self.assertEqual(c.available, newer)
        self.assertFalse(c.notice.isVisible())
        c.set_option("auto", False)
        self.assertFalse(c.hourly.isActive())
        c.source = self.package(replace(newer, sequence=3, version=__version__))
        c.check()
        finish()
        self.assertIsNone(c.available)
        self.assertTrue(c.nav.isHidden())
        self.assertFalse(c.ready)

    def test_invalid_key_partial_copy_and_large_metadata(self):
        with self.assertRaises(u.UpdateError):
            u.check(self.source, self.cache, bytes(32))
        raw = self.source / "latest.json"
        raw.write_bytes(raw.read_bytes() + b" ")
        with self.assertRaises(u.UpdateError):
            u.check(self.source, self.cache, self.pub)
        raw.write_bytes(bytes(u.MAX_METADATA + 1))
        with self.assertRaises(u.UpdateError):
            u.check(self.source, self.cache, self.pub)
        self.assertFalse(self.cache.exists())

    def test_bad_signed_fields(self):
        for fields in (dict(version="../bad"), dict(version="2.3b"), dict(size=0),
                       dict(sequence=True), dict(sha256="0"), dict(product="Another app"),
                       dict(rollback_from="1.0.0b")):
            with self.subTest(fields=fields), self.assertRaises(u.UpdateError):
                self.package(replace(self.release, **fields))

    def test_tampering_and_truncation(self):
        self.stage()
        (self.cache / "candidate.exe").write_bytes(b"tampered")
        with self.assertRaises(u.UpdateError):
            installer.apply(self.home, self.pub, __version__, False)
        exe = self.source / "releases" / self.release.filename
        for data in (b"tampered", b"", self.content+b"extra"):
            exe.write_bytes(data)
            with self.assertRaises(u.UpdateError):
                u.download(self.source, self.cache, self.release)
        self.assertEqual(self.target.read_bytes(), b"old")

    def test_rollback_and_replay(self):
        self.stage()
        back = replace(self.release, sequence=2, version="1.0.0b", rollback_from="10.0.0b")
        folder = self.package(back)
        self.assertIsNone(u.check(folder, self.cache, self.pub, "2.0.0b"))
        self.assertEqual(u.check(folder, self.cache, self.pub, "10.0.0b"), back)
        with self.assertRaises(u.UpdateError):
            u.check(self.source, self.cache, self.pub)
        with self.assertRaises(u.UpdateError):
            u.staged(self.cache, self.pub)

    def test_automatic_recovery(self):
        self.stage()
        with patch.object(installer, "probe", side_effect=OSError), self.assertRaises(u.UpdateError):
            installer.apply(self.home, self.pub, __version__, True)
        self.assertEqual(self.target.read_bytes(), b"old")
        with self.assertRaises(u.UpdateError):
            u.check(self.source, self.cache, self.pub)

    def test_prepare_install_before_closing(self):
        self.stage()
        key = self.root / "test.pub"
        key.write_bytes(self.pub)
        with (patch.object(installer, "managed", return_value=True), patch.object(installer, "PUBLIC_KEY", key),
              patch.object(installer, "launch") as launch):
            installer.begin(self.home, True, self.release)
            helper = self.cache/"apply.exe"
            self.assertEqual(helper.read_bytes(), self.target.read_bytes())
            launch.assert_called_once_with(helper, "--apply-update", "restart")
            launch.reset_mock()
            (self.cache/"candidate.exe").write_bytes(b"damaged")
            with self.assertRaises(u.UpdateError):
                installer.begin(self.home, True, self.release)
            launch.assert_not_called()
            self.assertEqual(self.target.read_bytes(), b"old")

    def test_managed_lock_and_helper(self):
        self.stage()
        lock = installer.instance_lock(self.home)
        self.assertIsNotNone(lock)
        self.assertIsNone(installer.instance_lock(self.home))
        lock.unlock()
        installing = QLockFile(str(self.home / "install.lock"))
        self.assertTrue(installing.tryLock(0))
        self.assertIsNone(installer.instance_lock(self.home))
        restarted = installer.instance_lock(self.home, updated=True)
        self.assertIsNotNone(restarted)
        restarted.unlock()
        installing.unlock()
        helper = self.cache / "apply.exe"
        helper.write_bytes(self.target.read_bytes())
        key = self.root / "test.pub"
        key.write_bytes(self.pub)
        with (patch.object(installer, "PUBLIC_KEY", key), patch.object(installer, "probe"),
              patch("sys.executable", str(helper)), patch("sys.frozen", True, create=True),
              patch.object(installer.windows_registration, "refresh") as refresh,
              patch("PySide6.QtWidgets.QMessageBox.warning") as warning):
            self.assertEqual(installer.helper(self.home, __version__, False), 0, warning.call_args)
            refresh.assert_called_once_with(self.target, self.release.version)
        self.assertEqual(self.target.read_bytes(), self.content)
        self.assertFalse(installing.isLocked())

    def test_restart_recovery(self):
        self.stage()
        with patch.object(installer, "probe"), patch.object(installer, "launch", side_effect=OSError):
            with self.assertRaises(u.UpdateError):
                installer.apply(self.home, self.pub, __version__, True)
        self.assertEqual(self.target.read_bytes(), b"old")

    def test_offline_or_no_space(self):
        with self.assertRaises(OSError):
            u.check(self.root / "missing", self.cache, self.pub)
        with patch("shutil.disk_usage") as disk:
            disk.return_value.free = 0
            with self.assertRaises(u.UpdateError):
                u.download(self.source, self.cache, self.release)
        self.assertEqual(self.target.read_bytes(), b"old")

    def test_shortcut_and_existing_install(self):
        desktop = self.root / "desktop"
        desktop.mkdir()
        with self.assertRaises(u.UpdateError):
            installer.install(self.home, self.exe, desktop)
        self.target.unlink()
        installer.install(self.home, self.exe, desktop)
        installer.install(self.home, self.exe, desktop)
        self.assertEqual(Path(QFile.symLinkTarget(str(desktop / (NAME + ".lnk")))), self.target)
        self.assertEqual(len(list(desktop.iterdir())), 1)

    def test_update_window(self):
        app = QApplication.instance() or QApplication([])
        for font in ["segoeui", "seguisb", "segoeuib"]:
            QFontDatabase.addApplicationFont(str(Path(os.environ["WINDIR"]) / "Fonts" / (font + ".ttf")))
        app.setStyleSheet(theme())
        w = Window(self.home, restore=False)
        self.addCleanup(w.close)
        c = w.updates
        self.assertFalse(c.installed)
        c.installed = True
        c.source = self.source
        key = self.root / "mock.pub"
        key.write_bytes(self.pub)
        panel = UpdatePage(c)
        panel.show()
        with patch.object(u, "PUBLIC_KEY", key), patch.object(u, "source_path", return_value=self.source):
            c.start()
            end = time.monotonic() + 5
            while c.busy and time.monotonic() < end:
                app.processEvents()
                time.sleep(.01)
        self.assertTrue(c.ready, c.status)
        self.assertIn(self.release.version, panel.title.text())
        if os.getenv("DOCAMI_SCREENSHOTS"):
            panel.grab().save(str(publisher.PROJECT / "output" / "update-dialog.png"))
        with patch.object(installer, "begin") as begin:
            c.on_close()
            begin.assert_not_called()
            w.settings.setValue("updates/onClose", True)
            w.document_comparison.paths = [self.exe, None]
            c.on_close()
            begin.assert_not_called()
            w.document_comparison.paths = [None, None]
            panel.defer()
            c.on_close()
            begin.assert_not_called()
            c.later = False
            c.on_close()
            begin.assert_called_once_with(self.home, False)
        panel.close()
