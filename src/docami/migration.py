"""Переезд после запуска нового выпуска старым установщиком Docami."""
from contextlib import suppress
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory

from PySide6.QtCore import QTimer

from . import LEGACY_PROFILE, installer, profile_files
from .updates import UpdateError, digest


def previous(home):
    return home.parent / LEGACY_PROFILE / (LEGACY_PROFILE + ".exe")


def from_previous(home):
    return getattr(sys, "frozen", False) and Path(sys.executable) == previous(home)


def copy_missing(source, destination):
    profile_files.check_path(source)
    profile_files.check_path(destination)
    if not source.is_file() or destination.exists():
        return None
    destination.parent.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=destination.parent) as temp:
        copy = Path(temp) / destination.name
        shutil.copyfile(source, copy)
        checksum = digest(copy)
        if checksum != digest(source):
            raise UpdateError("Не удалось проверить перенос настроек.")
        copy.rename(destination)
        return checksum


def migrate(home, token=None):
    """Старый помощник ждёт подтверждения в старом профиле, даже при смене имени EXE."""
    source = previous(home)
    old = source.parent
    target = home / installer.NAME
    for folder in (old, home):
        profile_files.check_profile(folder)
    for path in (source, target):
        profile_files.check_path(path)
    lock = installer.instance_lock(old, updated=bool(token))
    if not lock:
        raise UpdateError("Закройте Docami и повторите перенос.")
    home.mkdir(exist_ok=True)
    busy = installer.file_lock(home, "install.lock")
    current = installer.file_lock(home, "app.lock")
    if not busy or not current:
        raise UpdateError("В новом профиле уже работает Docami.")
    if target.exists() and digest(target) != digest(source):
        raise UpdateError("В новом профиле уже есть другая версия. Откройте её из меню «Пуск».")
    (home / "updates").mkdir(exist_ok=True)
    copied = {name: copy_missing(old / name, home / name) for name in profile_files.PERSONAL}
    copy_missing(old / "updates/seen.json", home / "updates/seen.json")
    copy_missing(old / "backup" / source.name, home / "backup" / target.name)
    created = not target.exists()
    installer.install(home, source)
    current.unlock()
    try:
        ready = installer.start_checked(target, "--migrated", attempts=300)
    except (OSError, UpdateError):
        if created:
            target.unlink(missing_ok=True)
        raise
    if not ready:
        raise UpdateError("Открытие Docami занимает больше времени. Проверьте окно приложения.")
    if token:
        (old / "updates" / token).touch()
    # Новое окно уже могло обновить свои настройки. Сверяем исходник со снимком до запуска.
    for name, checksum in copied.items():
        with suppress(OSError):
            if checksum and (home / name).is_file() and digest(old / name) == checksum:
                (old / name).unlink()


def finish(home, retries=20):
    """Дождаться выхода загрузчика предыдущей копии. Чужой EXE не удалять."""
    source = previous(home)
    old = source.parent
    try:
        profile_files.check_profile(old)
        profile_files.check_path(source)
        if not source.is_file():
            return
        lock = installer.instance_lock(old)
        if not lock:
            raise PermissionError
        if digest(source) != digest(home / installer.NAME):
            return
        profile_files.clean_cache(source)
        source.unlink()
        lock.unlock()
        profile_files.remove_empty(old)
    except PermissionError:
        if retries:
            QTimer.singleShot(500, lambda: finish(home, retries-1))
    except (OSError, UpdateError):
        # Невозможность убрать остатки старого профиля не мешает запуску.
        return
