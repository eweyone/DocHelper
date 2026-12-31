"""Точечная работа с XLSX без пересохранения оформления через другую библиотеку."""

from pathlib import Path
import posixpath
import re
from xml.dom import Node, minidom
from xml.parsers.expat import ExpatError
from zipfile import BadZipFile, ZipFile

from .files import ReportError, address, column_name


MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
OFFICE_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
CELL_TOKEN = re.compile(r'"(?:[^"]|"")*"|\'(?:[^\']|\'\')*\'|(?<![\w.])(\$?)([A-Z]{1,3})(\$?)([1-9][0-9]*)(?![\w.(])')
DATE_NUMFMT = 199


def elements(parent, name=None):
    if parent is None:
        return []
    return [node for node in parent.childNodes
            if node.nodeType == Node.ELEMENT_NODE and (name is None or node.localName == name)]


def child(parent, name):
    return next(iter(elements(parent, name)), None)


def content(node):
    if node is None:
        return ""
    return "".join(n.data for n in node.childNodes if n.nodeType in (Node.TEXT_NODE, Node.CDATA_SECTION_NODE))


def add(parent, name, text=None, **attrs):
    owner = parent.ownerDocument
    new = owner.createElementNS(MAIN, name)
    for k, v in attrs.items():
        new.setAttribute(k, str(v))
    if text is not None:
        new.appendChild(owner.createTextNode(str(text)))
    parent.appendChild(new)
    return new


def insert_ordered(parent, node, key):
    value = key(node)
    after = next((other for other in elements(parent, node.localName)
                  if other is not node and key(other) > value), None)
    if after is not None:
        parent.insertBefore(node, after)


class SheetXML:
    def __init__(self, doc, name, strings, state="visible"):
        self.doc = doc
        self.name = name
        self.state = state
        self.rows = {int(row.getAttribute("r")): row for row in elements(child(doc.documentElement, "sheetData"), "row")}
        self.cells = {c.getAttribute("r"): c for row in self.rows.values() for c in elements(row, "c")}
        self.strings = strings

    def cell(self, ref):
        if ref not in self.cells:
            col, row = address(ref)
            data = child(self.doc.documentElement, "sheetData")
            if row not in self.rows:
                self.rows[row] = add(data, "row", r=row)
                insert_ordered(data, self.rows[row], lambda node: int(node.getAttribute("r")))
            el = add(self.rows[row], "c", r=ref)
            insert_ordered(self.rows[row], el, lambda node: address(node.getAttribute("r"))[0])
            self.cells[ref] = el
        return self.cells[ref]

    def value(self, ref):
        cell = self.cells.get(ref)
        if cell is None:
            return ""
        value = content(child(cell, "v"))
        kind = cell.getAttribute("t")
        if kind == "s" and value:
            return self.strings[int(value)]
        if kind == "inlineStr":
            return content(child(child(cell, "is"), "t"))
        return value

    def formula(self, ref):
        return content(child(self.cells.get(ref), "f"))

    def column_hidden(self, index):
        columns = child(self.doc.documentElement, "cols")
        return any(
            int(node.getAttribute("min")) <= index <= int(node.getAttribute("max"))
            and node.getAttribute("hidden") in {"1", "true"}
            for node in elements(columns, "col")
        )

    def set_column_hidden(self, index, hidden):
        columns = child(self.doc.documentElement, "cols")
        if columns is None:
            return
        for node in elements(columns, "col"):
            first, last = int(node.getAttribute("min")), int(node.getAttribute("max"))
            if first <= index <= last:
                segments = []
                if first < index:
                    left = node.cloneNode(deep=True)
                    left.setAttribute("max", str(index - 1))
                    segments.append(left)
                target = node.cloneNode(deep=True)
                target.setAttribute("min", str(index))
                target.setAttribute("max", str(index))
                if hidden:
                    target.setAttribute("hidden", "1")
                elif target.hasAttribute("hidden"):
                    target.removeAttribute("hidden")
                segments.append(target)
                if index < last:
                    right = node.cloneNode(deep=True)
                    right.setAttribute("min", str(index + 1))
                    segments.append(right)
                for segment in segments:
                    columns.insertBefore(segment, node)
                columns.removeChild(node)
                return

    def set(self, ref, value=None, *, formula=None, style=None):
        cell = self.cell(ref)
        for node in elements(cell):
            if node.localName in {"f", "v", "is"}:
                cell.removeChild(node)
        if cell.hasAttribute("t"):
            cell.removeAttribute("t")
        if style is not None:
            cell.setAttribute("s", str(style))
        if formula is not None:
            add(cell, "f", formula)
        elif isinstance(value, str):
            cell.setAttribute("t", "inlineStr")
            add(add(cell, "is"), "t", value)
        elif value is not None:
            add(cell, "v", value)

def translate_formula(expression, origin, destination):
    old_col, old_row = address(origin)
    new_col, new_row = address(destination)

    def shift(match):
        if match[1] is None:
            return match[0]
        col, row = address(match[2] + match[4])
        col += 0 if match[1] else new_col - old_col
        row += 0 if match[3] else new_row - old_row
        if not (1 <= col <= 16384 and 1 <= row <= 1048576):
            raise ReportError(f"Недопустимый сдвиг формулы {origin} → {destination}.")
        return f"{match[1]}{column_name(col)}{match[3]}{row}"

    return CELL_TOKEN.sub(shift, expression)


def expanded_formulas(sheet):
    formulas = {ref: f for ref, cell in sheet.cells.items() if (f := child(cell, "f")) is not None}
    masters = {f.getAttribute("si"): (ref, content(f)) for ref, f in formulas.items()
               if f.getAttribute("t") == "shared" and content(f)}
    result = {}
    for ref, f in formulas.items():
        if expression := content(f):
            result[ref] = expression
        elif f.getAttribute("t") == "shared" and f.getAttribute("si") in masters:
            master, expression = masters[f.getAttribute("si")]
            result[ref] = translate_formula(expression, master, ref)
        else:
            raise ReportError(f"{sheet.name}!{ref}: неизвестный формат общей формулы.")
    return result


class Workbook:
    def __init__(self, path):
        self.path = Path(path)
        try:
            with ZipFile(self.path) as package:
                self.parts = {n: package.read(n) for n in package.namelist()}
            self.docs = {}
            w = self.xml("xl/workbook.xml")
            rel = self.xml("xl/_rels/workbook.xml.rels")
            links = {node.getAttribute("Id"): node.getAttribute("Target") for node in elements(rel.documentElement)}
            string_table = (self.xml("xl/sharedStrings.xml").documentElement
                            if "xl/sharedStrings.xml" in self.parts else None)
            strings = ["".join(content(t) for t in s.getElementsByTagNameNS(MAIN, "t"))
                       for s in elements(string_table, "si")]
            self.sheets = {}
            self.sheet_parts = {}
            for entry in elements(child(w.documentElement, "sheets"), "sheet"):
                name = entry.getAttribute("name")
                part = links[entry.getAttribute("r:id")]
                part = part.lstrip("/") if part.startswith("/") else posixpath.normpath(f"xl/{part}")
                self.sheets[name] = SheetXML(self.xml(part), name, strings, entry.getAttribute("state") or "visible")
                self.sheet_parts[name] = part
        except (OSError, KeyError, BadZipFile, ExpatError, IndexError, ValueError) as error:
            raise ReportError(f"Не удалось открыть книгу XLSX {self.path.name}.") from error

    def xml(self, name):
        if name not in self.docs:
            self.docs[name] = minidom.parseString(self.parts[name])
        return self.docs[name]

