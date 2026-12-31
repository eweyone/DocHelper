"""Описание отличий для обеих панелей, фильтров и карточки."""
from typing import NamedTuple

CONTENT, STYLE, STRUCTURE, MIXED = "Содержимое", "Оформление", "Структура", "Смешанные"
REVIEW = "Проверить"
CATEGORIES = (CONTENT, STYLE, STRUCTURE, MIXED, REVIEW)
OLD, NEW, BLUE = "#ce354a", "#148660", "#3151bf"
COLORS = {STYLE:"#edab00", STRUCTURE:"#e65c16", MIXED:"#893bcc", REVIEW:"#64748b"}
LEGEND = ((OLD, "Было"), (NEW, "Стало"), (BLUE, "Здесь фрагмента нет"))


class Info(NamedTuple):
    title: str
    details: str = ""
    category: str = CONTENT

    def color(self, side, gap=False):
        if self.category == CONTENT:
            return BLUE if gap else (NEW if side else OLD)
        return COLORS[self.category]


def describe(value):
    if isinstance(value, bool):
        return "да" if value else "нет"
    if value is None or value == "":
        return "нет"
    if isinstance(value,str):
        names = {"#000000":"чёрный", "#ffffff":"белый", "#ff0000":"красный", "#0000ff":"синий",
                 "#ffff00":"жёлтый", "#008000":"зелёный", "#00ff00":"ярко-зелёный",
                 "yellow":"жёлтый", "green":"зелёный","blue":"синий","red":"красный"}
        if value in names:
            return names[value] + (f" ({value})" if value.startswith("#") else "")
    return str(value)


def properties(before, after):
    return [f"{key}  ·  {describe(before.get(key))} → {describe(after.get(key))}"
            for key in dict.fromkeys([*before, *after]) if before.get(key) != after.get(key)]


def combine(info, lines, category=STYLE):
    if not lines:
        return info
    title = "Изменено оформление" if category == STYLE else "Изменена структура"
    if info:
        if info.category == REVIEW:
            title += " · результат требует проверки"
        elif info.category == CONTENT:
            title = "Изменены данные и оформление" if category == STYLE else "Изменены данные и структура"
            category = MIXED
        elif info.category != category and info.category != MIXED:
            title, category = "Изменены оформление и структура", MIXED
        else:
            title, category = info.title, info.category
        lines = [info.details or info.title, *lines]
    return Info(title, "\n".join(lines), category)
