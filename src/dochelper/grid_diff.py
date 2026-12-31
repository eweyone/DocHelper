"""Данные для двух синхронных таблиц. Читаются в фоновом задании."""
from dataclasses import dataclass, field
from decimal import Decimal
from difflib import SequenceMatcher
from itertools import zip_longest
import re
from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile, ZipFile

from dochelper.files import ReportError
from dochelper.files import checked_paths
from dochelper.files import address
from dochelper.compare import Reader, compare_readers, show, MISSING, VISIBILITY
from .progress import report
from .change_info import Info, STYLE, STRUCTURE, MIXED, REVIEW, CONTENT, combine, properties
from .excel_styles import Layout, Style, Styles, formatted


@dataclass(frozen=True, slots=True)
class Cell:
    text: str
    formula: str = ""
    numeric: bool = False
    style: Style | None = None
    raw: str = ""


@dataclass
class SheetPair:
    name: str
    cells: tuple[dict, dict] = field(default_factory=lambda: ({}, {}))
    changes: dict = field(default_factory=dict)
    line_numbers: tuple[list, list] | None = None
    missing: int | None = None
    visibility: tuple[str, str] | None = None
    rows: int = 1
    columns: int = 1
    layouts: tuple = field(default_factory=lambda: (Layout(), Layout()))

    def put(self, side, pos, cell):
        self.cells[side][pos] = cell
        self.rows = max(self.rows, pos[0] + 1)
        self.columns = max(self.columns, pos[1] + 1)


@dataclass
class ParallelResult:
    sheets: list[SheetPair]
    summary: str


def position(ref):
    col, row = address(ref)
    if col > 16384 or row > 1048576:
        raise ReportError("Адрес ячейки за пределами листа XLSX.")
    return row - 1, col - 1


def workbook(path):
    try:
        # TrendPackage читает XML книги в память целиком.
        with ZipFile(path) as archive:
            if sum(item.file_size for item in archive.infolist()) > 128 * 1024**2:
                raise ReportError("Слишком большая книга XLSX. Разделите её на части.")
        return Reader(path)
    except (OSError, BadZipFile, RuntimeError) as exc:
        raise ReportError(f"Не удалось открыть {path.name}. Проверьте формат XLSX и защиту паролем.") from exc


def compare_sheets(first, second):
    readers = [workbook(path) for path in checked_paths([first, second])]
    try:
        report("Сопоставление ячеек и формул…")
        result = compare_readers(*readers)
        total = sum(len(r.book.sheets) for r in readers)
        done = 0
        tabs = {}
        for side, reader in enumerate(readers):
            styles = Styles(reader.book)
            for name, sheet in reader.book.sheets.items():
                report("Проверка оформления", done, total, "Обработано листов")
                done += 1
                pair = tabs.setdefault(name, SheetPair(name))
                layout = pair.layouts[side]
                layout.read(sheet, styles, position)
                for (row, col), (height, width) in layout.spans.items():
                    pair.rows = max(pair.rows, row+height)
                    pair.columns = max(pair.columns, col+width)
                for row, col in layout.properties:
                    pair.rows = max(pair.rows, row+1)
                    pair.columns = max(pair.columns, col+1)
                if name not in readers[1-side].book.sheets:
                    pair.missing = 1-side
                    pair.changes[None] = Info("Лист добавлен" if side else "Лист удалён", name, STRUCTURE)
                for ref, node in sheet.cells.items():
                    pos = position(ref)
                    style = layout.cell_style(node, pos, styles)
                    value = reader.value(name, ref)
                    formula = reader.formulas[name].get(ref, "")
                    if value is None and not formula and style == layout.default:
                        continue
                    if formula:
                        source = ("нет результата" if value is MISSING else
                                  "вычислено локально" if (name, ref) in reader.calculated else
                                  "результат из книги")
                        formula = f"={formula}  ·  {source}"
                    text = formatted(value, style.number, styles.date1904) if value is not None else ""
                    pair.put(side, pos, Cell(text, formula, isinstance(value, Decimal), style, show(value)))
        for diff in result.rows:
            if diff.kind == VISIBILITY:
                pair = tabs[diff.sheet]
                pair.visibility = diff.first, diff.second
                pair.changes[None] = Info(diff.kind, diff.details, STRUCTURE)
            elif diff.kind != "Нет листа":
                details = diff.details
                if diff.kind == "Разные формулы":
                    details = "Формула изменена, результат совпадает.\n" + details
                category = CONTENT
                if diff.kind in ("Ошибка Excel","Нет результата формулы"):
                    a,b = readers
                    if (a.value(diff.sheet,diff.left) == b.value(diff.sheet,diff.right) and
                            a.formulas[diff.sheet].get(diff.left) == b.formulas[diff.sheet].get(diff.right)):
                        category = REVIEW
                        details = "Различие не подтверждено. Проверьте результат в Excel.\n"+details
                tabs[diff.sheet].changes[position(diff.left)] = Info(diff.kind, details, category)
        report("Сравнение структуры листов…")
        for pair in tabs.values():
            if pair.missing is None:
                compare_styles(pair)
        summary = f"Листов: {len(tabs)}   ·   Сверено ячеек: {result.checked}"
        if result.unresolved:
            summary += f"   ·   Требуют проверки: {result.unresolved}"
        if any("Условное" in key for pair in tabs.values() for layout in pair.layouts
               for items in layout.properties.values() for key in items):
            summary += "   ·   Условные правила проверены без вычисления."
        return ParallelResult(list(tabs.values()), summary)
    except (ValueError, KeyError, IndexError, ArithmeticError, ParseError) as exc:
        raise ReportError("Не удалось прочитать ячейки. Проверьте структуру XLSX.") from exc
    finally:
        for reader in readers:
            reader.value.cache_clear()


def compare_styles(pair):
    a, b = pair.layouts
    for pos in sorted(pair.cells[0].keys() | pair.cells[1].keys() | a.properties.keys() | b.properties.keys()):
        info = pair.changes.get(pos)
        first, second = (values.get(pos) for values in pair.cells)
        left, right = first.style if first else a.style_at(pos), second.style if second else b.style_at(pos)
        if left != right and (not info or (first and second)):
            info = combine(info, properties(left.properties(), right.properties()))
        if (first and second and first.numeric and first.text != second.text and a.date1904 != b.date1904
                and re.search("[dy]",left.number,re.I)):
            info = combine(info, [f"Система дат  ·  {1904 if a.date1904 else 1900} → {1904 if b.date1904 else 1900}"])
        x, y = a.properties.get(pos, {}), b.properties.get(pos, {})
        if x != y:
            rules = [key for key in x.keys() | y.keys() if key.startswith("Условное") and x.get(key) != y.get(key)]
            for key in rules:
                status = "добавлено" if key not in x else "удалено" if key not in y else "изменено"
                info = combine(info, [key + "  ·  " + status])
            info = combine(info, properties(*({k:v for k,v in obj.items() if not k.startswith("Условное")}
                                              for obj in (x,y))), STRUCTURE)
        if info:
            pair.changes[pos] = info
    pair.changes = dict(sorted(pair.changes.items(), key=lambda item: item[0] or (-1, -1)))


def read_lines(path):
    with path.open("rb") as stream:
        raw = stream.read(8 * 1024**2 + 1)
    if len(raw) > 8 * 1024**2:
        raise ReportError("Для сравнения разделите TXT на части до 8 МБ.")
    encoding = "utf-16" if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
    try:
        try:
            text = raw.decode(encoding)
        except UnicodeDecodeError:
            if encoding == "utf-16" or raw.startswith(b"\xef\xbb\xbf"):
                raise
            encoding = "cp1251"
            text = raw.decode(encoding)
    except UnicodeDecodeError as exc:
        raise ReportError(f"Не удалось прочитать {path.name}. Сохраните TXT в UTF-8.") from exc
    if any(ord(c) < 32 and c not in "\r\n\t" for c in text):
        raise ReportError(f"{path.name} содержит двоичные данные. Выберите текстовый файл.")
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n") if text else []
    if len(lines) > 100000:
        raise ReportError("В TXT более 100 000 строк. Разделите его на части.")
    return lines, {"utf-8-sig":"UTF-8", "utf-16":"UTF-16", "cp1251":"Windows-1251"}[encoding]


def compare_lines(first, second):
    a, left = read_lines(first)
    b, right = read_lines(second)
    sheet = SheetPair("Текст", line_numbers=([], []))
    report("Сопоставление строк…")
    matcher = SequenceMatcher(None, a, b, autojunk=max(len(a), len(b)) > 4000)
    for kind, i, j, k, l in matcher.get_opcodes():
        reflow = (kind != "equal" and j-i != l-k and
                  "".join("".join(a[i:j]).split()) == "".join("".join(b[k:l]).split()))
        for x, y in zip_longest(range(i, j), range(k, l)):
            if x is not None and x % 256 == 0:
                report("Выравнивание строк", x, len(a), "Строк исходника")
            pos = len(sheet.line_numbers[0]), 0
            for side, (number, lines) in enumerate(((x, a), (y, b))):
                sheet.line_numbers[side].append(None if number is None else number + 1)
                if number is not None:
                    sheet.put(side, pos, Cell(lines[number]))
            if kind != "equal" and (x is None or y is None or a[x] != b[y]):
                caption = "Добавлено" if x is None else "Удалено" if y is None else "Изменено"
                old, new = a[x] if x is not None else "", b[y] if y is not None else ""
                changes = []
                if reflow:
                    changes.append("Изменены переносы или пустые строки")
                if old.count("\t") != new.count("\t"):
                    changes.append(f"Табуляции  ·  {old.count(chr(9))} → {new.count(chr(9))}")
                if old[:len(old)-len(old.lstrip())] != new[:len(new)-len(new.lstrip())]:
                    changes.append("Изменён отступ")
                if (old.count(" ") != new.count(" ") or
                        re.findall(r"\s+", old) != re.findall(r"\s+", new)):
                    changes.append("Изменены интервалы или пробелы")
                if reflow or "".join(old.split()) == "".join(new.split()):
                    info = Info("Изменено оформление", "\n".join(changes) or "Изменено положение пробелов", STYLE)
                elif x is not None and y is not None and changes and (len(old.split()) == len(new.split()) or
                        any("\t" in t or "  " in t or t.strip() != t for t in (old,new))):
                    info = Info("Изменены текст и оформление", "\n".join(changes), MIXED)
                else:
                    info = Info(caption, caption + " · текст строки")
                sheet.changes[pos] = info
    return ParallelResult([sheet], f"Было: {len(a)} строк · {left}     Стало: {len(b)} строк · {right}")
