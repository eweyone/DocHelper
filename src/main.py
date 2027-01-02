"""Точка входа Windows и проверки упакованного приложения."""
import sys
import os
import re
from pathlib import Path

if "--self-test" in sys.argv:
    os.environ["QT_QPA_PLATFORM"]="offscreen"

from PySide6.QtWidgets import QApplication, QMessageBox
from PySide6.QtCore import QLocale, QStandardPaths
from docami.setup_view import start_installed, uninstall_installed
from docami import windows_brand, windows_registration, installer, instance, migration, __version__, PROFILE, NAME
from docami.updates import PUBLIC_KEY
from docami.widgets import theme
from docami.history import HistoryDialog, releases
from docami.window import Window
from docami.document_menu import FORMATS


def main():
    if getattr(sys, "frozen", False) and "--self-test" not in sys.argv:
        windows_brand.identify()
    app = QApplication(sys.argv)
    app.setApplicationName(PROFILE)
    app.setApplicationDisplayName(NAME)
    app.setStyle("Fusion")
    QLocale.setDefault(QLocale(QLocale.Russian, QLocale.Russia))
    app.setStyleSheet(theme())
    smoke = "--self-test" in sys.argv
    home = Path(QStandardPaths.writableLocation(QStandardPaths.AppLocalDataLocation))
    if not smoke and "--apply-update" in sys.argv:
        return installer.helper(home, __version__, sys.argv[-1] == "restart")
    if not smoke and sys.argv[1:] in (["--uninstall"], ["--confirm-uninstall"]):
        return uninstall_installed(home, sys.argv[1] == "--confirm-uninstall")
    updated = (len(sys.argv) == 3 and sys.argv[1] == "--updated"
               and re.fullmatch("[0-9a-f]{32}", sys.argv[2]))
    if smoke:
        lock = installer.instance_lock(Path.cwd())
        if lock is None:
            return 1
    elif installer.managed(home):
        lock = installer.instance_lock(home, updated)
        if lock is None:
            QMessageBox.information(None, NAME, "Программа уже открыта или обновляется.")
            return 0
    elif getattr(sys, "frozen", False):
        return start_installed(home)
    data = Path.cwd() if smoke else None
    if not smoke and not getattr(sys, "frozen", False):
        data = Path(__file__).resolve().parents[1] / "output" / "dev-profile"
    window = Window(data=data, restore=not smoke)
    if smoke:
        if len(PUBLIC_KEY.read_bytes()) != 32:
            return 1
        if window.pages.count() != 4 or window.pages.currentIndex() != 0:
            return 1
        window.theme_button.click()
        window.theme_button.click()
        history=HistoryDialog(window,releases())
        if history.grab().isNull() or window.windowTitle() != NAME:
            return 1
        page = window.document_comparison
        if (hasattr(window, "reports") or len(page.drops) != 2 or page.start.isEnabled()
                or any(drop.icons.keys() != FORMATS.keys() for drop in page.drops)):
            return 1
        import pypdfium2 as pdf
        from docami.pdf_runtime import pdf_lock
        with pdf_lock, pdf.PdfDocument.new() as book:
            book.new_page(200, 200).close()
        history.close()
        for index in range(window.pages.count()):
            window.go(index)
            if window.grab().isNull():
                return 1
        window.close()
        return 0
    size=app.primaryScreen().availableGeometry()
    window.resize(min(1150,size.width()-26),min(800,size.height()-60))
    window.show()
    if installer.managed(home):
        instance.listen(window)
        if updated:
            (home / "updates" / sys.argv[2]).touch()
        target = home / installer.NAME
        windows_registration.refresh(target)
    if installer.managed(home) and window.settings.value("windows/brand") != __version__:
        transfer = window.settings.value("windows/transferLinks", False, type=bool)
        try:
            windows_brand.refresh(target, migration.previous(home) if transfer else None)
        except (OSError, installer.UpdateError) as exc:
            QMessageBox.warning(window, NAME, f"Не удалось обновить ярлык.\n{exc}")
        else:
            window.settings.setValue("windows/brand", __version__)
            window.settings.remove("windows/transferLinks")
    return app.exec()


if __name__=="__main__":
    sys.exit(main())
