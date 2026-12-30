"""Локальная установка и замена EXE. Помощник запускается из копии текущего EXE."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
from tempfile import TemporaryDirectory
from uuid import uuid4

from PySide6.QtCore import QFile, QLockFile
from .updates import PUBLIC_KEY, UpdateError, atomic, digest, staged, validate_file

from . import NAME as TITLE, PROFILE

NAME = PROFILE + ".exe"


def managed(home):
    return getattr(sys, "frozen", False) and Path(sys.executable) == home / NAME


def instance_lock(home, updated=False):
    lock = QLockFile(str(home / "app.lock"))
    lock.setStaleLockTime(0)
    if not lock.tryLock(0):
        return None
    if not updated:
        busy = QLockFile(str(home / "install.lock"))
        busy.setStaleLockTime(0)
        if not busy.tryLock(0):
            lock.unlock()
            return None
        busy.unlock()
    return lock


def launch(exe, *args):
    return subprocess.Popen([str(exe), *args], cwd=exe.parent,
                            env=dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1"))


def install(home, source, desktop):
    target = home / NAME
    if not target.exists():
        with TemporaryDirectory(dir=home) as tmp:
            copy = Path(tmp) / NAME
            shutil.copyfile(source, copy)
            if digest(copy) != digest(source):
                raise UpdateError("Не удалось проверить локальную копию.")
            copy.rename(target)  # Windows откажет при совпадении имён.
    elif digest(target) != digest(source):
        raise UpdateError(f"В профиле уже есть другая версия. Запустите её через ярлык {TITLE}.")
    link = desktop / f"{TITLE}.lnk"
    if link.exists():
        if QFile.symLinkTarget(str(link)) and Path(QFile.symLinkTarget(str(link))) == target:
            return target
        link = desktop / f"{TITLE} (новая версия).lnk"
    if link.exists() and Path(QFile.symLinkTarget(str(link))) != target:
        raise UpdateError(f"Ярлык уже занят. Создайте ярлык вручную для {target}")
    if not link.exists() and not QFile.link(str(target), str(link)):
        raise UpdateError(f"Программа скопирована. Создайте ярлык вручную для {target}")
    return target


def begin(home, restart):
    if not managed(home):
        raise UpdateError(f"Сначала установите {TITLE} в профиль Windows.")
    helper = home / "updates" / "apply.exe"
    shutil.copyfile(home / NAME, helper)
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
        # Дождаться реального открытия окна. Не закрывать принудительно работающий процесс.
        token = uuid4().hex
        ready = cache / token
        try:
            process = launch(target, "--updated", token)
            for _ in range(450):
                if ready.exists():
                    ready.unlink(missing_ok=True)
                    return
                if process.poll() is not None:
                    raise UpdateError("Программа завершилась до открытия окна.")
                time.sleep(.2)
        except (OSError, UpdateError):
            replace_retry(old, target)
            atomic(cache / "failed", str(release.sequence).encode())
            raise UpdateError("Не удалось запустить обновление. Восстановлена предыдущая версия.")
        raise UpdateError(f"Запуск занял больше обычного. Проверьте окно {TITLE} и папку backup.")


def helper(home, current, restart):
    cache = home / "updates"
    if not getattr(sys, "frozen", False) or Path(sys.executable) != cache / "apply.exe":
        return 2
    from PySide6.QtWidgets import QMessageBox
    lock = QLockFile(str(home / "app.lock"))
    lock.setStaleLockTime(0)
    if not lock.tryLock(30000):
        QMessageBox.warning(None, TITLE, f"Закройте {TITLE} и повторите обновление.")
        return 1
    try:
        if digest(Path(sys.executable)) != digest(home / NAME):
            raise UpdateError("Установленная версия изменилась. Повторите проверку.")
        # Отдельная блокировка не пускает второй обычный запуск во время замены.
        busy = QLockFile(str(home / "install.lock"))
        busy.setStaleLockTime(0)
        if not busy.tryLock(0):
            raise UpdateError("Другое обновление ещё выполняется.")
        lock.unlock()
        apply(home, PUBLIC_KEY.read_bytes(), current, restart)
        return 0
    except Exception as exc:
        QMessageBox.warning(None, f"Обновление {TITLE}", f"Установка остановлена.\n{exc}")
        return 1
