"""Удаление из временной копии. Путь установки берём только из профиля Windows."""
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import gettempdir, NamedTemporaryFile
from time import sleep

from . import installer, instance, profile_files, windows_brand, windows_registration
from .progress import report
from .updates import digest, UpdateError


def begin(home):
    if not installer.managed(home):
        raise UpdateError("Откройте удаление установленной Docami через параметры Windows.")
    # Windows не позволяет удалять EXE работающей программы. Временная копия
    # имеет случайное имя, а её путь не подставляется в текст команды.
    with NamedTemporaryFile(prefix="Docami-remove-", suffix=".exe", delete=False) as out:
        helper = Path(out.name)
    try:
        shutil.copyfile(home / installer.NAME, helper)
        shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        script = (
            "try { Start-Process -FilePath $env:DOCAMI_REMOVER -ArgumentList '--confirm-uninstall' -Wait } "
            "finally { Remove-Item -LiteralPath $env:DOCAMI_REMOVER -Force }"
        )
        subprocess.Popen([str(shell), "-NoProfile", "-NonInteractive", "-Command", script],
                         cwd=helper.parent, creationflags=subprocess.CREATE_NO_WINDOW,
                         env=dict(os.environ, DOCAMI_REMOVER=str(helper), PYINSTALLER_RESET_ENVIRONMENT="1"))
    except OSError:
        helper.unlink(missing_ok=True)
        raise


def valid_helper(home):
    helper = Path(sys.executable)
    return (getattr(sys, "frozen", False) and helper.parent == Path(gettempdir())
            and re.fullmatch(r"Docami-remove-[a-z0-9_]+\.exe", helper.name)
            and digest(helper) == digest(home / installer.NAME))


def remove(home, personal):
    target = home / installer.NAME
    profile_files.check_profile(home)
    profile_files.check_path(target)
    busy = installer.file_lock(home, "install.lock")
    if not busy:
        raise UpdateError("Дождитесь окончания обновления и повторите удаление.")
    if not valid_helper(home):
        raise UpdateError("Установка изменилась. Повторите удаление через параметры Windows.")
    windows_registration.check_owner(target)
    report("Закрываем Docami…")
    lock = instance.close_and_lock(home)
    report("Удаляем файлы программы…")
    links = list(windows_brand.owned_links(target))
    # Загрузчик PyInstaller освобождает EXE после закрытия окна.
    for attempt in range(50):
        try:
            target.unlink()
            break
        except PermissionError:
            if attempt == 49:
                raise UpdateError("Файл Docami занят. Закройте программу и повторите удаление.")
            sleep(.2)
    try:
        profile_files.clean_cache(target)
        for link in links:
            if windows_brand.points_to(link, target):
                link.unlink(missing_ok=True)
        if personal:
            for name in profile_files.PERSONAL:
                (home / name).unlink(missing_ok=True)
        windows_registration.unregister(target)
    except (OSError, UpdateError):
        # Команда удаления должна остаться рабочей, если Windows отказала в удалении записи.
        with target.open("xb") as out, Path(sys.executable).open("rb") as source:
            shutil.copyfileobj(source, out)
        raise
    lock.unlock()
    busy.unlock()
    profile_files.remove_empty(home)
