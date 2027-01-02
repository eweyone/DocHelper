"""Переезд, регистрация и удаление. Изолированные папки и имитация HKCU."""
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch

from test_documents import setUpModule
from ui_helpers import ROOT, wait
from PySide6.QtCore import QFile, QSettings, QStandardPaths
from PySide6.QtNetwork import QLocalSocket
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

from docami import (__version__, installer, instance, migration, uninstall,
                    windows_brand, windows_registration as registry)
from docami.setup_view import SetupDialog, UninstallDialog, start_installed
from docami.shell import Job
from docami.window import Window


class ProfileTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(prefix="Два профиля ", dir=ROOT/"output")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.home = self.root / "Docami"
        self.target = self.home / "Docami.exe"
        self.company = self.root / "DocHelper" / "DocHelper.exe"
        self.desktop = self.root / "Рабочий стол"
        self.menu = self.root / "Пуск"
        for directory in (self.company.parent, self.desktop, self.menu):
            directory.mkdir()
        self.company.write_bytes(b"company")
        (self.company.parent/"preferences.ini").write_bytes(b"work")
        self.link = self.desktop / "DocHelper.lnk"
        self.assertTrue(QFile.link(str(self.company), str(self.link)))
        self.reg = self.enterContext(patch.object(registry, "winreg"))
        self.reg.OpenKey.side_effect = FileNotFoundError
        paths = {QStandardPaths.ApplicationsLocation: self.menu, QStandardPaths.DesktopLocation: self.desktop,
                 QStandardPaths.AppLocalDataLocation: self.home}
        self.enterContext(patch.object(QStandardPaths, "writableLocation", side_effect=lambda x: str(paths[x])))

    def company_unchanged(self):
        self.assertEqual(self.company.read_bytes(), b"company")
        self.assertEqual((self.company.parent/"preferences.ini").read_bytes(), b"work")
        self.assertTrue(windows_brand.points_to(self.link, self.company))

    def install(self):
        exe = self.root / "Docami-remove-abc123.exe"
        exe.write_bytes(b"test app")
        self.assertEqual(installer.install(self.home, exe, self.desktop), self.target)
        windows_brand.refresh(self.target)
        self.enterContext(patch.object(sys, "frozen", True, create=True))
        self.enterContext(patch.object(sys, "executable", str(exe)))
        self.enterContext(patch.object(uninstall, "gettempdir", return_value=str(self.root)))
        self.reg.OpenKey.side_effect = None
        self.reg.QueryValueEx.return_value = str(self.home), self.reg.REG_SZ
        for name in ("preferences.ini", "errors.log", "вложение.txt", "updates/latest.sig",
                     "updates/apply.exe", "updates/seen.json", "backup/Docami.exe"):
            path = self.home/name
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(b"keep")

    def test_registration_repaired_on_start(self):
        self.install()
        self.reg.OpenKey.side_effect = FileNotFoundError
        import main
        token = "b"*32
        with (patch.object(sys, "executable", str(self.target)),
              patch.object(sys, "argv", [str(self.target), "--updated", token]),
              patch.object(main, "Window") as window, patch.object(main, "QApplication") as app,
              patch.object(instance, "listen"), patch.object(windows_brand, "identify"),
              patch.object(windows_brand, "refresh") as shortcuts):
            app.return_value.primaryScreen.return_value.availableGeometry.return_value = QApplication.primaryScreen().availableGeometry()
            app.return_value.exec.return_value = 0
            window.return_value.settings.value.return_value = __version__
            self.assertEqual(main.main(), 0)
            self.assertTrue((self.home/"updates"/token).is_file())
            shortcuts.assert_not_called()
        self.reg.CreateKeyEx.assert_called_once_with(self.reg.HKEY_CURRENT_USER, registry.KEY, 0,
                                                     self.reg.KEY_SET_VALUE)
        fields = {call.args[1]: call.args[4] for call in self.reg.SetValueEx.call_args_list}
        self.assertEqual(fields["DisplayName"], "Docami")
        self.assertEqual(fields["DisplayVersion"], __version__)
        self.assertEqual(fields["DisplayIcon"], str(self.target))
        self.assertEqual(fields["InstallLocation"], str(self.home))
        self.assertEqual(fields["UninstallString"], f'"{self.target}" --uninstall')
        self.assertTrue(fields["Publisher"])
        self.assertTrue(registry.KEY.endswith(r"\Uninstall\Docami"))

    def test_no_external_registration_or_removal(self):
        self.install()
        registry.refresh(self.company)
        self.reg.CreateKeyEx.assert_not_called()
        with self.assertRaises(installer.UpdateError):
            uninstall.begin(self.home)
        with patch.object(sys, "executable", str(self.target)), patch("subprocess.Popen") as start:
            uninstall.begin(self.home)
            helper = Path(start.call_args.kwargs["env"]["DOCAMI_REMOVER"])
            try:
                self.assertEqual(helper.read_bytes(), self.target.read_bytes())
                self.assertIn("--confirm-uninstall", start.call_args.args[0][-1])
            finally:
                helper.unlink(missing_ok=True)
        self.company_unchanged()

    def previous_install(self):
        source = migration.previous(self.home)
        old = source.parent
        (old/"updates").mkdir(parents=True)
        source.write_bytes(b"previous")
        (old/"updates/seen.json").write_bytes(b"sequence")
        (old/"updates/candidate.exe").write_bytes(b"unrelated download")
        (old/"preferences.ini").write_bytes(b"[theme]\ndark=true\n")
        windows_brand.shortcut(self.desktop, source)
        setup = self.root / "download.exe"
        setup.write_bytes(b"manual setup")
        return source, setup

    def test_manual_install_instead_of_launching_previous(self):
        source, setup = self.previous_install()
        with patch.object(SetupDialog, "exec", return_value=0) as prompt, patch.object(installer, "launch") as launch:
            start_installed(self.home)
            prompt.assert_called_once()
            launch.assert_not_called()
        self.assertFalse(self.target.exists())
        self.assertTrue(windows_brand.points_to(self.desktop/"Docami.lnk", source))
        target = migration.install_manual(self.home, setup, True)
        self.assertEqual(target.read_bytes(), setup.read_bytes())
        self.assertEqual((self.home/"preferences.ini").read_bytes(), (source.parent/"preferences.ini").read_bytes())
        self.assertFalse((self.home/"updates").exists())
        self.assertFalse((self.home/"backup").exists())
        windows_brand.refresh(target, source)
        self.assertTrue(windows_brand.points_to(self.desktop/"Docami.lnk", target))
        self.assertTrue(windows_brand.points_to(self.menu/"Docami.lnk", target))
        self.assertEqual(source.read_bytes(), b"previous")
        self.assertEqual((source.parent/"updates/candidate.exe").read_bytes(), b"unrelated download")
        self.company_unchanged()

    def test_installer_busy_then_success(self):
        source, setup = self.previous_install()
        old = source.parent
        busy = installer.file_lock(old, "install.lock")
        self.addCleanup(busy.unlock)
        dialog = SetupDialog(self.home)
        self.addCleanup(dialog.close)
        dialog.show()
        dialog.activateWindow()
        QApplication.processEvents()
        self.assertTrue(dialog.option.isChecked())
        self.assertTrue(dialog.transfer)
        with (patch.object(sys, "executable", str(setup)), patch.object(installer, "launch") as launch,
              patch.object(QMessageBox, "warning") as warn, patch.object(registry, "refresh") as register):
            dialog.action.click()
            wait(dialog)
            launch.assert_not_called()
            register.assert_not_called()
            warn.assert_called_once()
            self.assertTrue(dialog.option.isVisible())
            self.assertFalse(self.target.exists())
            busy.unlock()
            release = Event()
            install = migration.install_manual
            with patch.object(migration, "install_manual", side_effect=lambda *a: (release.wait(8), install(*a))[1]):
                dialog.action.click()
                try:
                    self.assertTrue(dialog.loading.isVisible())
                    if os.getenv("DOCAMI_SCREENSHOTS"):
                        QTest.qWait(350)
                        dialog.grab().save(str(ROOT/"output/loading-migration.png"))
                finally:
                    release.set()
                    wait(dialog)
            launch.assert_called_once_with(self.target)
            register.assert_called_once_with(self.target)
        settings = QSettings(str(self.home/"preferences.ini"), QSettings.IniFormat)
        self.assertTrue(settings.value("windows/transferLinks", False, type=bool))
        self.assertTrue(settings.value("theme/dark", False, type=bool))
        self.assertEqual(dialog.result(), 1)
        self.company_unchanged()

    def test_manual_install_without_settings(self):
        source, setup = self.previous_install()
        migration.install_manual(self.home, setup, False)
        self.assertFalse((self.home/"preferences.ini").exists())
        self.assertTrue((source.parent/"preferences.ini").is_file())
        self.company_unchanged()

    def test_no_overwrite_of_existing_install_or_settings(self):
        source, setup = self.previous_install()
        self.home.mkdir()
        prefs = self.home/"preferences.ini"
        prefs.write_bytes(b"new settings")
        migration.install_manual(self.home, setup, True)
        self.assertEqual(prefs.read_bytes(), b"new settings")
        self.target.write_bytes(b"other")
        with self.assertRaises(installer.UpdateError):
            migration.install_manual(self.home, setup, True)
        with (patch.object(sys, "frozen", True, create=True), patch.object(sys, "executable", str(setup)),
              patch.object(QMessageBox, "question", return_value=QMessageBox.No),
              patch.object(installer, "launch") as launch):
            start_installed(self.home)
            launch.assert_not_called()
        self.assertEqual(source.read_bytes(), b"previous")
        self.assertEqual(self.target.read_bytes(), b"other")

    def test_cancel_and_delete_settings(self):
        self.install()
        dialog = UninstallDialog(self.home)
        dialog.show()
        self.assertFalse(dialog.personal.isChecked())
        self.assertTrue(dialog.cancel.isDefault())
        dialog.cancel.click()
        self.assertTrue(self.target.exists())
        self.reg.DeleteKey.assert_not_called()
        uninstall.remove(self.home, True)
        for name in ("preferences.ini", "errors.log"):
            self.assertFalse((self.home/name).exists())
        self.assertTrue((self.home/"вложение.txt").is_file())
        self.company_unchanged()

    def test_remove_preserves_personal_and_unrelated(self):
        self.install()
        other = self.home/"updates"/"чужой.txt"
        other.write_bytes(b"other")
        self.reg.DeleteKey.side_effect = lambda *_: self.assertFalse(self.target.exists())
        uninstall.remove(self.home, False)
        self.reg.DeleteKey.assert_called_once_with(self.reg.HKEY_CURRENT_USER, registry.KEY)
        for name in ("preferences.ini", "errors.log", "вложение.txt"):
            self.assertEqual((self.home/name).read_bytes(), b"keep")
        self.assertEqual(other.read_bytes(), b"other")
        for path in (self.target, self.home/"backup", self.desktop/"Docami.lnk",
                     self.menu/"Docami.lnk", self.home/"updates/seen.json", self.home/windows_brand.ICON):
            self.assertFalse(path.exists(), path)
        self.company_unchanged()

    def test_busy_or_foreign_registry_never_deletes(self):
        self.install()
        busy = installer.file_lock(self.home, "install.lock")
        with self.assertRaises(installer.UpdateError):
            uninstall.remove(self.home, True)
        busy.unlock()
        self.reg.QueryValueEx.return_value = str(self.company.parent), self.reg.REG_SZ
        with self.assertRaises(OSError):
            uninstall.remove(self.home, True)
        self.assertTrue(self.target.is_file())
        self.assertTrue((self.home/"preferences.ini").exists())
        self.reg.DeleteKey.assert_not_called()
        self.company_unchanged()

    def test_locked_exe_keeps_registration(self):
        self.install()
        unlink = Path.unlink

        def guarded(path, **kwargs):
            if path == self.target:
                raise PermissionError
            unlink(path, **kwargs)

        with patch.object(Path, "unlink", guarded), patch.object(uninstall, "sleep"):
            with self.assertRaises(installer.UpdateError):
                uninstall.remove(self.home, False)
        self.reg.DeleteKey.assert_not_called()
        self.assertTrue(self.target.is_file())
        self.assertTrue(windows_brand.points_to(self.desktop/"Docami.lnk", self.target))

    def test_registry_failure_keeps_command_working(self):
        self.install()
        self.reg.DeleteKey.side_effect = PermissionError
        with self.assertRaises(PermissionError):
            uninstall.remove(self.home, False)
        self.assertEqual(self.target.read_bytes(), b"test app")

    def test_graceful_close(self):
        window = Window(self.home, restore=False)
        # Проверяем состояние до отложенного уничтожения окна и дочернего QLocalServer.
        closed = []
        self.addCleanup(lambda: None if closed else window.close())
        window.show()
        app_lock = installer.instance_lock(self.home)
        busy = installer.file_lock(self.home, "install.lock")
        self.addCleanup(app_lock.unlock)
        self.addCleanup(busy.unlock)
        server = instance.listen(window)
        self.assertTrue(server.isListening(), server.errorString())
        window.document_comparison.paths = [self.company, None]
        socket = QLocalSocket()
        socket.connectToServer(instance.channel(self.home))
        self.assertTrue(socket.waitForConnected(1000))
        socket.write(b"uninstall\n")
        socket.flush()
        QTest.qWait(120)
        self.assertTrue(window.isVisible())
        self.assertFalse(window.updates.later)
        window.document_comparison.paths = [None, None]
        close = window.close

        def accept():
            if close():
                closed.append((window.isVisible(), window.updates.later))
                app_lock.unlock()

        with patch.object(window, "close", accept):
            job = Job(lambda: instance.close_and_lock(self.home))
            job.start()
            while not job.isFinished():
                QTest.qWait(20)
            self.assertIsNone(job.error)
            self.addCleanup(job.value.unlock)
            self.assertEqual(closed, [(False, True)])

    def test_remove_dialog_error_retry_and_success(self):
        self.install()
        dialog = UninstallDialog(self.home)
        self.addCleanup(dialog.close)
        dialog.show()
        release = Event()
        remove = uninstall.remove
        with patch.object(uninstall, "remove", side_effect=installer.UpdateError("Повторите")):
            dialog.action.click()
            wait(dialog)
        self.assertTrue(dialog.personal.isVisible())
        self.assertTrue(dialog.action.isEnabled())
        with patch.object(uninstall, "remove", side_effect=lambda *a: (release.wait(8), remove(*a))):
            dialog.action.click()
            QApplication.processEvents()
            try:
                self.assertTrue(dialog.loading.isVisible())
                if os.getenv("DOCAMI_SCREENSHOTS"):
                    QTest.qWait(500)
                    dialog.grab().save(str(ROOT/"output/loading-uninstall.png"))
            finally:
                release.set()
                wait(dialog)
        self.assertFalse(dialog.loading.isVisible())
        self.assertEqual(dialog.title.text(), "Docami удалена")
        if os.getenv("DOCAMI_SCREENSHOTS"):
            dialog.grab().save(str(ROOT/"output/ready-uninstall.png"))
