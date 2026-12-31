"""Запись Docami в списке установленных приложений текущего пользователя."""
from pathlib import Path
import sys
import winreg

from PySide6.QtCore import QStandardPaths
from PySide6.QtWidgets import QMessageBox

from . import NAME, __version__

KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\Docami"
PUBLISHER = "eweyone"


def check_owner(target):
    """Чужая папка установки никогда не становится источником путей для удаления."""
    try:
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, KEY)
    except FileNotFoundError:
        return False
    with key:
        location = winreg.QueryValueEx(key, "InstallLocation")[0]
        if not isinstance(location, str) or Path(location) != target.parent:
            raise OSError("Запись Docami принадлежит другой установке.")
    return True


def register(target, version):
    check_owner(target)
    values = {
        "InstallLocation": str(target.parent),
        "DisplayName": NAME,
        "DisplayVersion": version,
        "Publisher": PUBLISHER,
        "DisplayIcon": str(target),
        "UninstallString": f'"{target}" --uninstall',
    }
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, KEY, 0, winreg.KEY_SET_VALUE) as key:
        for field, value in values.items():
            winreg.SetValueEx(key, field, 0, winreg.REG_SZ, value)
        for field in ("NoModify", "NoRepair"):
            winreg.SetValueEx(key, field, 0, winreg.REG_DWORD, 1)


def refresh(target, version=__version__):
    # Не регистрируем распакованные тестовые копии и временные профили.
    home = Path(QStandardPaths.writableLocation(QStandardPaths.AppLocalDataLocation))
    if not getattr(sys, "frozen", False) or target.parent != home or not target.is_file():
        return
    try:
        register(target, version)
    except OSError as exc:
        QMessageBox.warning(None, NAME, "Не удалось обновить запись в списке приложений Windows. "
                            f"При следующем запуске Docami попробует снова.\n{exc}")


def unregister(target):
    if check_owner(target):
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, KEY)
