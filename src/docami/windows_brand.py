"""Идентификатор приложения и ярлыки Windows x64."""
from contextlib import contextmanager
import ctypes as c
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID

from PySide6.QtCore import QFile, QStandardPaths
from . import ASSETS, NAME
from .updates import UpdateError, atomic

APP_ID = "Docami.Documents.Windows"
ICON = "Docami-bird.ico"


def identify():
    c.windll.shell32.SetCurrentProcessExplicitAppUserModelID(c.c_wchar_p(APP_ID))


def guid(value):
    return (c.c_byte * 16).from_buffer_copy(UUID(value).bytes_le)


def invoke(obj, slot, *args):
    """Метод COM из таблицы интерфейса. Все параметры здесь — указатели или DWORD."""
    table = c.cast(obj, c.POINTER(c.POINTER(c.c_void_p))).contents
    method = c.WINFUNCTYPE(c.c_long, c.c_void_p, *[type(a) for a in args])(table[slot])
    result = method(obj, *args)
    if result < 0:
        raise OSError(f"Не удалось создать ярлык Windows (0x{result & 0xffffffff:08x}).")


@contextmanager
def interface(obj, iid):
    out = c.c_void_p()
    invoke(obj, 0, c.pointer(guid(iid)), c.pointer(out))  # QueryInterface
    try:
        yield out
    finally:
        invoke(out, 2)  # Release


def write_link(path, target, icon):
    # IShellLinkW, IPropertyStore и IPersistFile. Работаем только с новым ярлыком.
    ole = c.OleDLL("ole32")
    ole.CoInitializeEx(None, 2)
    link = c.c_void_p()
    try:
        cls = guid("00021401-0000-0000-c000-000000000046")
        iid = guid("000214f9-0000-0000-c000-000000000046")
        ole.CoCreateInstance(c.byref(cls), None, 1, c.byref(iid), c.byref(link))
        invoke(link, 20, c.c_wchar_p(str(target)))  # SetPath
        invoke(link, 7, c.c_wchar_p(NAME))
        invoke(link, 9, c.c_wchar_p(str(target.parent)))
        invoke(link, 17, c.c_wchar_p(str(icon)), c.c_int(0))
        with interface(link, "886d8eeb-8cf2-4446-8d02-cdba1dbdcf99") as store:
            # PKEY_AppUserModel_ID, VT_LPWSTR. SetValue копирует строку.
            key = (c.c_byte * 20).from_buffer_copy(
                UUID("9f4c2855-9f79-4b39-a8d0-e1d42de1d5f3").bytes_le + (5).to_bytes(4, "little"))
            value = c.create_unicode_buffer(APP_ID)
            variant = (c.c_uint64 * 3)(31, c.addressof(value), 0)
            invoke(store, 6, c.pointer(key), c.pointer(variant))
            invoke(store, 7)
        with interface(link, "0000010b-0000-0000-c000-000000000046") as file:
            invoke(file, 6, c.c_wchar_p(str(path)), c.c_int(1))
    finally:
        if link:
            invoke(link, 2)
        ole.CoUninitialize()


def points_to(link, target):
    return link.is_file() and Path(QFile.symLinkTarget(str(link))) == target


def links(folder, name):
    return [folder / f"{name}{suffix}.lnk" for suffix in ("", " (новая версия)")]


def owned_links(target):
    for location in (QStandardPaths.DesktopLocation, QStandardPaths.ApplicationsLocation):
        folder = QStandardPaths.writableLocation(location)
        if folder:
            for name in (NAME, "DocHelper"):
                for link in links(Path(folder), name):
                    if points_to(link, target):
                        yield link


def shortcut(folder, target, create=True, previous=None):
    """Меняем только ярлыки своего EXE, даже если на столе есть тёзки."""
    old = links(folder, "DocHelper")
    managed = [p for p in old if points_to(p, target)]
    choices = links(folder, NAME)
    if previous:
        managed.extend(p for p in old + choices if points_to(p, previous))
    link = next((p for p in choices if points_to(p, target)), None)
    if not link:
        if not create and not managed:
            return
        link = next((p for p in choices if p in managed or not p.exists()), None)
        if not link:
            raise UpdateError("Имена ярлыков Docami заняты другими программами.")
    icon = target.parent / ICON
    data = (ASSETS/"app.ico").read_bytes()
    if not icon.exists() or icon.read_bytes() != data:
        atomic(icon, data)
    with TemporaryDirectory(dir=folder) as temp:
        new = Path(temp)/link.name
        write_link(new, target, icon)
        if not points_to(new, target):
            raise UpdateError("Не удалось проверить ярлык Docami.")
        if points_to(link, target) or (previous and points_to(link, previous)):
            new.replace(link)
        else:
            new.rename(link)
    for old_link in managed:
        if old_link != link and (points_to(old_link, target) or (previous and points_to(old_link, previous))):
            old_link.unlink()
    c.windll.shell32.SHChangeNotify(0x2000, 5, c.c_wchar_p(str(link)), None)


def refresh(target, previous=None):
    desktop = Path(QStandardPaths.writableLocation(QStandardPaths.DesktopLocation))
    menu = Path(QStandardPaths.writableLocation(QStandardPaths.ApplicationsLocation))
    menu.mkdir(parents=True, exist_ok=True)
    shortcut(menu, target, previous=previous)
    shortcut(desktop, target, create=False, previous=previous)
