"""Строки экспорта из готового сравнения. Повторно открывать исходники не нужно."""
from collections import Counter
from dataclasses import dataclass
from datetime import date
import re

from PySide6.QtGui import QColor

from .change_info import CATEGORIES, STRUCTURE, NEW, CONTENT, COLORS
from .files import column_name
from .progress import report

TITLE = "Результаты сравнения"
PALETTE = {CONTENT: NEW, **COLORS}


def shade(color):
    channels = QColor(color).getRgb()[:3]
    return "#" + "".join(f"{round(255*.88 + c*.12):02x}" for c in channels)


def counts(data):
    totals = Counter(item.category for item in data.entries)
    return [(name, totals[name]) for name in CATEGORIES if totals[name]]


def rows(data):
    total = len(data.entries)
    for i, entry in enumerate(data.entries, 1):
        yield entry.values(i, data.fragments)
        if i % 128 == 0 or i == total:
            report("Запись отличий", i, total, "Записано")


@dataclass(frozen=True, slots=True)
class Entry:
    place: str
    category: str
    title: str
    before: str = ""
    after: str = ""
    details: str = ""

    def values(self, index, fragments):
        prefix = (str(index), self.place, self.category, self.title)
        if not fragments:
            return prefix
        return (*prefix, self.before or "—", self.after or "—", self.details)


@dataclass(frozen=True)
class ComparisonData:
    names: tuple
    total: int
    entries: list[Entry]
    fragments: bool
    note: str

    @property
    def columns(self):
        columns = ("№", "Место", "Категория", "Тип")
        return columns + ("Было", "Стало", "Подробности") if self.fragments else columns

    @property
    def summary(self):
        return f"Показано отличий — {len(self.entries)} из {self.total}   ·   {date.today():%d.%m.%Y}"


def transition(values):
    return " → ".join(dict.fromkeys(str(v) for v in values))


def fragment(words, start, end):
    """Короткий контекст на той же строке помогает прочитать суммы и даты."""
    if start == end:
        return ""

    def same_line(a, b):
        return a.page == b.page and abs(a.rect.center().y()-b.rect.center().y()) < max(a.rect.height(), b.rect.height())*.6

    left, right = start, end
    while left > max(0, start-4) and same_line(words[left-1], words[start]):
        left -= 1
    while right < min(len(words), end+4) and same_line(words[right], words[end-1]):
        right += 1
    pieces = []
    for i in range(left, right):
        if i > left:
            a, b = words[i-1], words[i]
            pieces.append("\n" if not same_line(a, b) else " ")
        pieces.append(words[i].text)
    text = re.sub(r" +([.,:!?;%])", r"\1", "".join(pieces))
    return re.sub(r"(?<=\d)([.,:]) (?=\d)", r"\1", text)


def document_entry(change, docs, fragments):
    info = change.info
    positions, values = [], []
    for side, doc in enumerate(docs):
        if change.areas:
            n, _ = change.areas[side]
            if change.missing_side != side or info.category != STRUCTURE:
                positions.append(n+1)
            if change.captions:
                value = change.captions[side]
            else:
                value = "" if change.missing_side == side else f"Страница {n+1}"
        else:
            start, end = (change.left, change.right)[side]
            positions.append(doc.words[min(start, len(doc.words)-1)].page+1)
            value = fragment(doc.words, start, end) if fragments else ""
        values.append(value if fragments else "")
    return Entry("Стр. "+transition(positions), info.category, info.title,
                 *values, info.details if fragments else "")


def grid_entry(tab, sheet, pos, fragments):
    info = sheet.changes[pos]
    values = ["", ""]
    if sheet.line_numbers is None:
        place = sheet.name if fragments else f"Лист {tab+1}"
        if pos is not None:
            place += f" · {column_name(pos[1]+1)}{pos[0]+1}"
    else:
        numbers = (lines[pos[0]] for lines in sheet.line_numbers)
        place = "Строка "+transition(n for n in numbers if n is not None)
    if fragments:
        if pos is None:
            values = sheet.visibility or tuple("Нет листа" if sheet.missing == i else "Есть лист" for i in range(2))
        else:
            for side, cells in enumerate(sheet.cells):
                cell = cells.get(pos)
                if cell:
                    values[side] = cell.text + ("\n"+cell.formula if cell.formula else "")
    return Entry(place, info.category, info.title, *values, info.details if fragments else "")


def collect(names, docs, changes, sheets, *, categories=CATEGORIES, fragments=True):
    """categories — снимок фильтров до запуска фонового задания."""
    entries = []
    if sheets:
        total = sum(len(sheet.changes) for sheet in sheets)
        note = "Для Excel учитываются доступные результаты формул." if sheets[0].line_numbers is None else ""
        checked = 0
        for tab, sheet in enumerate(sheets):
            for pos, info in sheet.changes.items():
                if info.category in categories:
                    entries.append(grid_entry(tab, sheet, pos, fragments))
                checked += 1
                if checked % 128 == 0:
                    report("Отбор отличий", checked, total, "Проверено")
    else:
        total = len(changes)
        note = "Распознавание текста не выполнялось."
        if any(d.margins for d in docs):
            note += " Разметка Word приблизительная."
        for i, change in enumerate(changes, 1):
            if change.info.category in categories:
                entries.append(document_entry(change, docs, fragments))
            if i % 128 == 0:
                report("Отбор отличий", i, total, "Проверено")
    if not fragments:
        note = ("Фрагменты и подробности исключены. " + note).strip()
    return ComparisonData(names, total, entries, fragments, note)
