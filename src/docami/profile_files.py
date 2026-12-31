"""Только известные файлы установленной программы, без обхода дерева профиля."""
from contextlib import suppress
import re
import stat

from .updates import UpdateError
from .windows_brand import ICON

PERSONAL = ("preferences.ini", "errors.log")
CACHE = {"apply.exe", "candidate.exe", "failed", "latest.json", "latest.sig", "seen.json"}


def check_path(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return
    if getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise UpdateError(f"Вместо файла или каталога обнаружена ссылка. Проверьте {path}.")


def check_profile(home):
    for path in (home, home/"updates", home/"backup"):
        check_path(path)


def remove_empty(path):
    with suppress(OSError):
        path.rmdir()


def clean_cache(target):
    home = target.parent
    check_profile(home)
    cache = home / "updates"
    if cache.exists():
        for path in cache.iterdir():
            if path.name in CACHE or re.fullmatch("[0-9a-f]{32}", path.name):
                path.unlink(missing_ok=True)
        remove_empty(cache)
    (home / "backup" / target.name).unlink(missing_ok=True)
    remove_empty(home / "backup")
    (home / ICON).unlink(missing_ok=True)
