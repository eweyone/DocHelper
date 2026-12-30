"""Проверка входных файлов и адресация Excel."""
from pathlib import Path
import re


class ReportError(Exception):
    """Ошибка входных данных или контрольной проверки."""


def column_name(index):
    label = ""
    while index:
        index, remainder = divmod(index - 1, 26)
        label = chr(65 + remainder) + label
    return label


def address(text):
    match = re.fullmatch(r"([A-Z]+)([1-9][0-9]*)", text)
    if match is None:
        raise ValueError(f"Некорректный адрес: {text}")
    col = 0
    for char in match[1]:
        col = col * 26 + ord(char) - 64
    return col, int(match[2])


def checked_paths(files):
    seen = set()
    for item in files:
        path = Path(item).resolve()
        if path.suffix.lower() != ".xlsx" or not path.is_file() or path.name.startswith("~$"):
            raise ReportError(f"{path.name}: требуется существующий файл XLSX.")
        stat = path.stat()
        key = (stat.st_dev, stat.st_ino) if stat.st_ino else path
        if key in seen:
            raise ReportError(f"{path.name}: файл выбран повторно.")
        seen.add(key)
        yield path


