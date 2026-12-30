"""Точка входа Windows и проверки упакованного приложения."""
import sys
import os
import re
from pathlib import Path

if "--self-test" in sys.argv:
    os.environ["QT_QPA_PLATFORM"]="offscreen"

from PySide6.QtWidgets import QApplication, QMessageBox
from PySide6.QtCore import QLocale, QStandardPaths
from dochelper.setup_view import start_installed
from dochelper import windows_brand, installer, __version__, PROFILE, NAME
from dochelper.updates import PUBLIC_KEY
from dochelper.widgets import theme
from dochelper.history import HistoryDialog, releases
from dochelper.window import Window
from dochelper.document_menu import FORMATS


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
    window = Window(data=Path.cwd() if smoke else None, restore=not smoke)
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
        with pdf.PdfDocument.new() as book:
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
    if updated and installer.managed(home):
        (home / "updates" / sys.argv[2]).touch()
    if installer.managed(home) and window.settings.value("windows/brand") != __version__:
        try:
            windows_brand.refresh(home / installer.NAME)
        except (OSError, installer.UpdateError) as exc:
            QMessageBox.warning(window, NAME, f"Не удалось обновить ярлык.\n{exc}")
        else:
            window.settings.setValue("windows/brand", __version__)
    return app.exec()


if __name__=="__main__":
    sys.exit(main())
