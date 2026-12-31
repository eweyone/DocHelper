"""Локальная установка и замена EXE. Помощник запускается из копии текущего EXE."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
from tempfile import TemporaryDirectory
from uuid import uuid4

from PySide6.QtCore import QLockFile
from .windows_brand import shortcut
from .progress import report, copy_with_progress
from .updates import PUBLIC_KEY, UpdateError, atomic, digest, staged, validate_file

from . import NAME as TITLE, PROFILE, windows_registration

NAME = PROFILE + ".exe"


def managed(home):
    return getattr(sys, "frozen", False) and Path(sys.executable) == home / NAME


def file_lock(home, name, timeout=0):
    lock = QLockFile(str(home / name))
    lock.setStaleLockTime(0)
    return lock if lock.tryLock(timeout) else None


def instance_lock(home, updated=False):
    lock = file_lock(home, "app.lock")
    if lock and not updated:
        busy = file_lock(home, "install.lock")
        if not busy:
            lock.unlock()
            return None
        busy.unlock()
    return lock


def launch(exe, *args):
    return subprocess.Popen([str(exe), *args], cwd=exe.parent,
                            env=dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1"))


def install(home, source, desktop=None):
    home.mkdir(parents=True, exist_ok=True)
    target = home / NAME
    if not target.exists():
        with TemporaryDirectory(dir=home) as tmp:
            copy = Path(tmp) / NAME
            copy_with_progress(source, copy, "Копируем файлы")
            report("Проверяем установку…")
            if digest(copy) != digest(source):
                raise UpdateError("Не удалось проверить локальную копию.")
            copy.rename(target)  # Windows откажет при совпадении имён.
    elif digest(target) != digest(source):
        raise UpdateError(f"В профиле уже есть другая версия. Запустите её через ярлык {TITLE}.")
    if desktop is not None:
        report("Создаём ярлык…")
        shortcut(desktop, target)
    return target


def begin(home, restart, expected=None):
    if not managed(home):
        raise UpdateError(f"Сначала установите {TITLE} в профиль Windows.")
    helper = home / "updates" / "apply.exe"
    if expected is not None:
        # Отказ до закрытия окна сохраняет работу, если кэш был повреждён.
        report("Проверяем пакет обновления…")
        if staged(helper.parent, PUBLIC_KEY.read_bytes()) != expected:
            raise UpdateError("Пакет обновления изменился. Повторите проверку.")
    with TemporaryDirectory(dir=helper.parent) as tmp:
        copy = Path(tmp) / helper.name
        copy_with_progress(home / NAME, copy, "Подготавливаем установку")
        report("Проверяем файлы установщика…")
        if digest(copy) != digest(home / NAME):
            raise UpdateError("Не удалось проверить копию установщика.")
        copy.replace(helper)
    report("Запускаем установку…")
    launch(helper, "--apply-update", "restart" if restart else "close")


def replace_retry(source, target):
    # Загрузчик PyInstaller освобождает EXE чуть позже закрытия главного окна.
    for _ in range(100):
        try:
            source.replace(target)
            return
        except PermissionError:
            time.sleep(.2)
    raise UpdateError(f"Файл занят. Закройте все экземпляры {TITLE} и повторите установку.")


def probe(target):
    with TemporaryDirectory(dir=target.parent / "updates") as tmp:
        subprocess.run([str(target), "--self-test"], cwd=tmp, timeout=90, check=True,
                       env=dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1"))


def start_checked(target, mode="--updated", attempts=450):
    """Дождаться рабочего окна. Не завершать зависший процесс принудительно."""
    token = uuid4().hex
    ready = target.parent / "updates" / token
    process = launch(target, mode, token)
    for _ in range(attempts):
        if ready.exists():
            ready.unlink(missing_ok=True)
            return True
        if process.poll() is not None:
            raise UpdateError("Программа завершилась до открытия окна.")
        time.sleep(.2)
    return False


def apply(home, key, current, restart):
    cache = home / "updates"
    release = staged(cache, key, current)
    target = home / NAME
    backup = home / "backup"
    backup.mkdir(exist_ok=True)
    old = backup / NAME
    with TemporaryDirectory(dir=backup) as tmp:
        saved = Path(tmp) / NAME
        shutil.copyfile(target, saved)
        if digest(saved) != digest(target):
            raise UpdateError("Не удалось проверить резервную копию.")
        saved.replace(old)
    replace_retry(cache / "candidate.exe", target)
    try:
        validate_file(target, release)
        probe(target)
    except Exception:
        replace_retry(old, target)
        atomic(cache / "failed", str(release.sequence).encode())
        raise UpdateError("Новая сборка не прошла проверку запуска. Восстановлена предыдущая версия.")
    if restart:
        try:
            if start_checked(target):
                return release.version
        except (OSError, UpdateError):
            replace_retry(old, target)
            atomic(cache / "failed", str(release.sequence).encode())
            raise UpdateError("Не удалось запустить обновление. Восстановлена предыдущая версия.")
        raise UpdateError(f"Запуск занял больше обычного. Проверьте окно {TITLE} и папку backup.")
    return release.version


def helper(home, current, restart):
    cache = home / "updates"
    if not getattr(sys, "frozen", False) or Path(sys.executable) != cache / "apply.exe":
        return 2
    from PySide6.QtWidgets import QMessageBox
    lock = file_lock(home, "app.lock", 30000)
    if not lock:
        QMessageBox.warning(None, TITLE, f"Закройте {TITLE} и повторите обновление.")
        return 1
    try:
        if digest(Path(sys.executable)) != digest(home / NAME):
            raise UpdateError("Установленная версия изменилась. Повторите проверку.")
        # Отдельная блокировка не пускает второй обычный запуск во время замены.
        busy = file_lock(home, "install.lock")
        if not busy:
            raise UpdateError("Другое обновление ещё выполняется.")
        lock.unlock()
        version = apply(home, PUBLIC_KEY.read_bytes(), current, restart)
        windows_registration.refresh(home / NAME, version)
        return 0
    except Exception as exc:
        QMessageBox.warning(None, f"Обновление {TITLE}", f"Установка остановлена.\n{exc}")
        return 1
