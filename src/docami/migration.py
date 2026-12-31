"""Ручная установка из скачанного EXE рядом с прежней документной версией."""
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from . import LEGACY_PROFILE, installer, profile_files
from .progress import report
from .updates import UpdateError, digest


def previous(home):
    return home.parent / LEGACY_PROFILE / (LEGACY_PROFILE + ".exe")


def copy_settings(old, home):
    source = old / "preferences.ini"
    destination = home / source.name
    profile_files.check_path(source)
    profile_files.check_path(destination)
    if not source.is_file() or destination.exists():
        return
    report("Переносим настройки Docami…")
    with TemporaryDirectory(dir=home) as temp:
        copy = Path(temp) / source.name
        shutil.copyfile(source, copy)
        if digest(copy) != digest(source):
            raise UpdateError("Не удалось проверить перенос настроек.")
        copy.rename(destination)


def install_manual(home, source, transfer):
    """Запускается по подтверждению в установщике. Старый EXE и пакеты не копируем."""
    old = previous(home)
    for path in (old.parent, old, home, home / installer.NAME):
        profile_files.check_path(path)
    if not old.is_file():
        raise UpdateError("Прежняя установка изменилась. Откройте скачанный файл ещё раз.")
    previous_lock = installer.instance_lock(old.parent)
    if not previous_lock:
        raise UpdateError("Закройте прежнюю Docami и повторите установку.")
    home.mkdir(exist_ok=True)
    busy = installer.file_lock(home, "install.lock")
    current = installer.file_lock(home, "app.lock")
    if not busy or not current:
        raise UpdateError("Другая копия Docami открыта или обновляется.")
    if (home / installer.NAME).exists():
        raise UpdateError("В новом профиле уже есть Docami. Откройте её из меню «Пуск».")
    if transfer:
        copy_settings(old.parent, home)
    return installer.install(home, source)
