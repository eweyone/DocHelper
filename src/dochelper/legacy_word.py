"""Основной текст бинарного Word 97–2003. Поля и макросы не выполняются."""
from io import BytesIO
from struct import error, unpack_from

import olefile

from .files import ReportError

INVALID = "Не удалось прочитать DOC. Сохраните документ Word 97–2003 без защиты или выберите DOCX."


def main_text(word, table):
    # MS-DOC: FibRgLw97.ccpText и FibRgFcLcb97.fcClx/lcbClx.
    length, = unpack_from("<I", word, 76)
    start, size = unpack_from("<II", word, 418)
    if not length or length > 8*1024**2 or start+size > len(table):
        raise ReportError("Проверьте текст DOC. Поддерживается до 8 млн символов.")
    clx = table[start:start+size]
    offset = 0
    while clx[offset] == 1:  # Пропустить группы свойств Prc перед Pcdt.
        offset += 3 + unpack_from("<H", clx, offset+1)[0]
    size, = unpack_from("<I", clx, offset+1)
    if clx[offset] != 2 or size < 16 or (size-4) % 12 or offset+5+size > len(clx):
        raise ReportError(INVALID)
    count = (size-4)//12
    if count > 500000:
        raise ReportError("Слишком много фрагментов в DOC. Сохраните документ в DOCX.")
    pieces = clx[offset+5:]
    parts = []
    end = 0
    for i in range(count):
        first, stop = unpack_from("<II", pieces, i*4)
        if first != end or stop <= first:
            raise ReportError(INVALID)
        end = min(length, stop)
        fc, = unpack_from("<I", pieces, (count+1)*4 + i*8 + 2)
        compressed = bool(fc & 0x40000000)
        pos = (fc & 0x3fffffff) // (2 if compressed else 1)
        limit = pos + (end-first)*(1 if compressed else 2)
        if limit > len(word):
            raise ReportError(INVALID)
        data = word[pos:limit]
        parts.append(data.decode("cp1252", "replace").encode("utf-16le") if compressed else data)
        if end == length:
            break
    if end != length:
        raise ReportError(INVALID)
    # Отображаем сохранённые результаты полей, а не их инструкции.
    result, fields = [], []
    controls = {"\x1e": "‑", "\x1f": "\xad"}
    for char in b"".join(parts).decode("utf-16le"):
        if char == "\x13":
            fields.append(True)
        elif char == "\x14" and fields:
            fields[-1] = False
        elif char == "\x15" and fields:
            fields.pop()
        elif not any(fields):
            if char in "\r\v\f":
                result.append("\n")
            elif char in "\t\x07":
                result.append("\t")
            elif char in controls:
                result.append(controls[char])
            elif char >= " ":
                result.append(char)
        if len(fields) > 64:
            raise ReportError(INVALID)
    text = "".join(result).removesuffix("\n")
    if not text.strip():
        raise ReportError("В DOC нет доступного основного текста.")
    return text


def read_doc(path):
    if path.stat().st_size > 64*1024**2:
        raise ReportError("Размер документа превышает 64 МБ.")
    try:
        # olefile при работе с байтами не открывает оригинал для записи.
        with olefile.OleFileIO(BytesIO(path.read_bytes())) as book:
            word = book.openstream("WordDocument").read()
            magic, version = unpack_from("<HH", word)
            flags, = unpack_from("<H", word, 10)
            if magic != 0xa5ec or version < 0xc1:
                raise ReportError(INVALID)
            if flags & 0x8100:
                raise ReportError("Защищённые DOC не поддерживаются.")
            table = book.openstream("1Table" if flags & 0x200 else "0Table").read()
            return main_text(word, table)
    except (OSError, KeyError, ValueError, IndexError, error, OverflowError, TypeError) as exc:
        raise ReportError(INVALID) from exc
