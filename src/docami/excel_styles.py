"""Оформление XLSX для просмотра. Значения и формулы читает прежний Reader."""
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal
import re
from xml.etree import ElementTree as ET

from PySide6.QtGui import QColor
from docami.xlsx import child, elements
from docami.compare import show

BUILTIN = {0:"General", 1:"0", 2:"0.00", 3:"#,##0", 4:"#,##0.00", 9:"0%", 10:"0.00%",
           11:"0.00E+00", 14:"dd.mm.yyyy", 15:"d-mmm-yy", 16:"d-mmm", 17:"mmm-yy",
           18:"h:mm AM/PM", 19:"h:mm:ss AM/PM", 20:"h:mm", 21:"h:mm:ss", 22:"dd.mm.yyyy h:mm",
           45:"mm:ss", 49:"@"}
for number in range(5, 9):
    BUILTIN[number] = '"$"#,##0' + ('.00' if number > 6 else '')
for number in range(37, 41):
    BUILTIN[number] = '#,##0' + ('.00' if number > 38 else '')
ALIGN = {"general":"по значению", "center":"по центру", "left":"слева", "right":"справа",
         "bottom":"снизу", "top":"сверху", "justify":"по ширине"}
EDGES = ("left", "right", "top", "bottom")
LINE = {"thin":"тонкая", "medium":"средняя", "thick":"толстая", "dashed":"штриховая",
        "dotted":"точечная", "double":"двойная"}
INDEXED = ("000000 FFFFFF FF0000 00FF00 0000FF FFFF00 FF00FF 00FFFF " * 2 +
           "800000 008000 000080 808000 800080 008080 C0C0C0 808080 "
           "9999FF 993366 FFFFCC CCFFFF 660066 FF8080 0066CC CCCCFF "
           "000080 FF00FF FFFF00 00FFFF 800080 800000 008080 0000FF "
           "00CCFF CCFFFF CCFFCC FFFF99 99CCFF FF99CC CC99FF FFCC99 "
           "3366FF 33CCCC 99CC00 FFCC00 FF9900 FF6600 666699 969696 "
           "003366 339966 003300 333300 993300 993366 333399 333333").split()


def xml(book, part):
    root = ET.fromstring(book.parts.get(part, b"<empty/>"))
    for item in root.iter():
        item.tag = item.tag.split("}")[-1]
    return root


def flag(value):
    return value in ("1", "true", "on")


def attr(node, key, default=""):
    return node.get(key, default) if node is not None else default


@dataclass(frozen=True, slots=True)
class Style:
    font: str = "Calibri"
    size: float = 11
    bold: bool = False
    italic: bool = False
    underline: bool = False
    strike: bool = False
    color: str = "#000000"
    background: str = ""
    pattern: str = "none"
    borders: tuple = (None,) * 4
    horizontal: str = "general"
    vertical: str = "bottom"
    wrap: bool = False
    number: str = "General"

    def properties(self):
        values = {"Шрифт": self.font, "Размер, пт": self.size, "Полужирный": self.bold,
                  "Курсив": self.italic, "Подчёркивание": self.underline, "Зачёркивание": self.strike,
                  "Цвет текста": self.color, "Заливка": self.background, "Узор": self.pattern,
                  "По горизонтали": ALIGN.get(self.horizontal, self.horizontal),
                  "По вертикали": ALIGN.get(self.vertical, self.vertical), "Перенос": self.wrap,
                  "Числовой формат": self.number}
        for name, edge in zip(("слева","справа","сверху","снизу"), self.borders):
            if edge:
                values["Граница " + name] = LINE.get(edge[0], edge[0]) + " " + edge[1]
        return values


class Styles:
    def __init__(self, book):
        self.date1904 = flag(attr(xml(book, "xl/workbook.xml").find("workbookPr"), "date1904"))
        theme = xml(book, "xl/theme/theme1.xml")
        self.colors = []
        for name in "lt1 dk1 lt2 dk2 accent1 accent2 accent3 accent4 accent5 accent6 hlink folHlink".split():
            color = theme.find(".//clrScheme/" + name + "/*")
            self.colors.append(attr(color, "lastClr") or attr(color, "val"))
        root = xml(book, "xl/styles.xml")
        formats = BUILTIN | {int(f.get("numFmtId")): f.get("formatCode", "General")
                             for f in root.findall("numFmts/numFmt")}
        self.styles = []
        fonts, fills, borders = (root.findall(path) for path in ("fonts/font","fills/fill","borders/border"))
        for xf in root.findall("cellXfs/xf"):
            def entry(group, key):
                return group[int(xf.get(key, "0"))] if group else ET.Element("empty")
            font = entry(fonts, "fontId")
            fill = entry(fills, "fillId").find("patternFill")
            border = entry(borders, "borderId")
            edges = []
            for side in EDGES:
                edge = border.find(side)
                line = attr(edge, "style")
                edges.append((line, self.color(edge.find("color"), "#000000")) if line else None)
            align = xf.find("alignment")
            number = int(xf.get("numFmtId", "0"))
            pattern = attr(fill, "patternType", "none")
            self.styles.append(Style(
                attr(font.find("name"), "val", "Calibri"), float(attr(font.find("sz"), "val", "11")),
                *(font.find(k) is not None and attr(font.find(k), "val") not in ("0","false","none")
                  for k in ("b","i","u","strike")), self.color(font.find("color"), "#000000"),
                self.color(fill.find("fgColor"), "") if pattern != "none" else "", pattern,
                tuple(edges), attr(align, "horizontal", "general"), attr(align, "vertical", "bottom"),
                flag(attr(align, "wrapText")), formats.get(number, f"№ {number}")))
        if not self.styles:
            self.styles.append(Style())
        self.dxfs = [ET.tostring(d, encoding="unicode") for d in root.findall("dxfs/dxf")]

    def color(self, node, default):
        if node is None:
            return default
        raw = node.get("rgb", "")
        for key, palette in (("theme", self.colors), ("indexed", INDEXED)):
            if key in node.attrib:
                index = int(node.get(key))
                raw = palette[index] if 0 <= index < len(palette) else ""
        if not re.fullmatch("[0-9a-fA-F]{6,8}", raw):
            return default
        color = QColor("#" + raw[-6:])
        tint = float(node.get("tint", "0"))
        if tint:
            h, s, light, _ = color.getHslF()
            color.setHslF(h, s, max(0, min(1, light * (1-abs(tint)) + max(0,tint))))
        return color.name()


@dataclass
class Layout:
    default: Style = Style()
    rows: dict = field(default_factory=dict)
    columns: dict = field(default_factory=dict)
    spans: dict = field(default_factory=dict)
    properties: dict = field(default_factory=dict)
    date1904: bool = False
    row_styles: dict = field(default_factory=dict)
    col_styles: dict = field(default_factory=dict)

    def style_at(self, pos):
        return self.row_styles.get(pos[0],self.col_styles.get(pos[1],self.default))

    def cell_style(self, node, pos, styles):
        if node.hasAttribute("s"):
            return styles.styles[int(node.getAttribute("s"))]
        return self.style_at(pos)

    def add(self, pos, name, value):
        self.properties.setdefault(pos, {})[name] = value

    def read(self, sheet, styles, position):
        self.default = styles.styles[0]
        self.date1904 = styles.date1904
        root = sheet.doc.documentElement
        for row, node in sheet.rows.items():
            if not 1 <= row <= 1048576:
                raise ValueError
            if node.hasAttribute("s"):
                self.row_styles[row-1] = styles.styles[int(node.getAttribute("s"))]
            height = node.getAttribute("ht")
            hidden = flag(node.getAttribute("hidden"))
            if height or hidden:
                self.rows[row-1] = (float(height or 15), hidden)
                if height:
                    self.add((row-1,0), "Высота строки, пт", float(height))
                if hidden:
                    self.add((row-1,0), "Строка скрыта", True)
        for col in elements(child(root, "cols"), "col"):
            start, end = int(col.getAttribute("min"))-1, int(col.getAttribute("max"))
            if not 0 <= start < end <= 16384:
                raise ValueError
            if col.hasAttribute("style"):
                style = styles.styles[int(col.getAttribute("style"))]
                self.col_styles.update(dict.fromkeys(range(start,end),style))
            width = col.getAttribute("width")
            hidden = flag(col.getAttribute("hidden"))
            if width or hidden:
                for index in range(start, end):
                    self.columns[index] = (float(width or 8.43), hidden)
                label = "" if end == start+1 else f" ({start+1}–{end})"
                if width:
                    self.add((0,start), "Ширина столбца"+label, float(width))
                if hidden:
                    self.add((0,start), "Столбец скрыт"+label, True)
        for span in elements(child(root, "mergeCells"), "mergeCell"):
            ref = span.getAttribute("ref")
            start, end = map(position, ref.split(":"))
            if start[0]>end[0] or start[1]>end[1]:
                raise ValueError
            self.spans[start] = tuple(b-a+1 for a,b in zip(start,end))
            self.add(start, "Объединение", ref)
        for node in elements(root, "conditionalFormatting"):
            ref = node.getAttribute("sqref")
            if not ref:
                continue
            start = position(ref.split()[0].split(":")[0].replace("$",""))
            rules = []
            for rule in elements(node, "cfRule"):
                idx = rule.getAttribute("dxfId")
                rules.append(rule.toxml() + (styles.dxfs[int(idx)] if idx else ""))
            key = "Условное форматирование " + ref
            self.add(start,key,self.properties.get(start,{}).get(key,()) + tuple(rules))


def formatted(number, code, date1904=False):
    """Только отображение. Для неизвестных масок показываем исходное число."""
    if not isinstance(number, Decimal) or code in ("General","@"):
        return show(number)
    mask = code.split(";")[0]
    if not mask or any(c in mask for c in ("[<","[>","[=")):
        return show(number)
    currency = re.search(r"\[\$([^-\]]+)", mask)
    if re.search(r"\[[hms]+\]", mask, re.I):
        if not re.fullmatch(r"\[h\]:mm:ss", mask, re.I) or number < 0:
            return show(number)
        hours, remainder = divmod(round(number * 86400), 3600)
        return f"{hours}:{remainder//60:02}:{remainder%60:02}"
    mask = re.sub(r"\[[^]]*\]|[_*].", "", mask).replace("\\","")
    pattern = re.sub('"[^"]*"', "", mask).lower()
    if re.search(r"[dyhs]", pattern):
        # Нули после секунд задают точность времени, а не отдельную числовую маску.
        fractions = re.findall(r"(?<=s)\.(0+)", pattern)
        if (len(fractions) > 1 or not re.fullmatch(r"(?:am/pm|[dymhs .:/\-]|(?<=s)\.0{1,3})+", pattern)
                or mask.count('"') % 2):
            return show(number)
        precision = len(fractions[0]) if fractions else 0
        try:
            if number == 60 and not date1904 and ("d" in pattern or "y" in pattern):
                return "29.02.1900"
            epoch = datetime(1904,1,1) if date1904 else datetime(1899,12,30 if number >= 60 else 31)
            scale = 10**precision
            ticks = round(number * (86400 * scale))
            date = epoch + timedelta(microseconds=ticks * (1000000 // scale))
            previous = ""

            def replace(match):
                nonlocal previous
                if match[0].startswith('"'):
                    return match[0][1:-1]
                token = match[0].lower()
                if token == "am/pm":
                    return "AM" if date.hour < 12 else "PM"
                if token.startswith("."):
                    return "," + f"{date.microsecond:06}"[:precision]
                key = token[0]
                if (key == "m" and len(token) <= 2
                        and (previous == "h" or mask[match.end():match.end()+2].lower() == ":s")):
                    key = "min"
                previous = key
                value = {"y":date.year, "d":date.day, "m":date.month,
                         "min":date.minute, "h":date.hour, "s":date.second}[key]
                if key=="h" and "am/pm" in pattern:
                    value = value%12 or 12
                if key == "m" and len(token) >= 3:
                    return "янв фев мар апр май июн июл авг сен окт ноя дек".split()[value-1]
                return str(value)[-2:] if token=="yy" else str(value).zfill(len(token))
            return re.sub(r'"[^"]*"|am/pm|y+|m+|d+|h+|s+|\.0+', replace, mask, flags=re.I)
        except (OverflowError, ValueError):
            return show(number)
    match = re.search(r"[#,0]+(?:\.[0#]+)?", mask)
    if not match or "E+" in mask.upper() or "/" in pattern:
        return show(number)
    places = min(30, len(match[0].partition(".")[2]))
    group = "," if "," in match[0] else ""
    value = number * 100 if "%" in pattern else number
    text = format(value, f"{group}.{places}f").replace(","," ").replace(".",",")
    if "." in match[0] and match[0].endswith("#"):
        optional = len(match[0])-len(match[0].rstrip("#"))
        for _ in range(optional):
            if not text.endswith("0"):
                break
            text = text[:-1]
        text = text.rstrip(",")
    if match[0].strip("0")=="" and len(match[0])<64:
        text = text.zfill(len(match[0])+int(value<0))
    if currency:
        text += " " + currency[1]
    return (mask[:match.start()] + text + mask[match.end():]).replace('"',"").strip()
