"""Текстовые и табличные форматы. При импорте CSV все поля остаются текстом."""
import csv
from io import StringIO
import re
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape
from zipfile import ZipFile, ZIP_DEFLATED

from .compare import show
from .progress import report
from .files import column_name, ReportError
from .grid_diff import position, read_lines, workbook
from .pdf_copy import OFFICE, PACKAGE
from .word_preview import W
from .xlsx import MAIN


def text_from_word(path):
    with ZipFile(path) as book:
        body = ET.fromstring(book.read("word/document.xml")).find(W+"body")
        if body is None:
            raise ReportError("В документе Word нет основного текста.")
        tokens = {W+"tab": "\t", W+"br": "\n", W+"cr": "\n"}
        return "\n".join("".join((n.text or "") if n.tag == W+"t" else tokens.get(n.tag, "")
                                 for n in p.iter()) for p in body.iter(W+"p"))


def package(target, parts, links):
    types = ['<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">',
             '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>',
             '<Default Extension="xml" ContentType="application/xml"/>']
    with ZipFile(target, "w", ZIP_DEFLATED) as book:
        for name, kind, xml in parts:
            book.writestr(name, xml)
            types.append(f'<Override PartName="/{name}" ContentType="application/vnd.openxmlformats-officedocument.{kind}+xml"/>')
        book.writestr("[Content_Types].xml", "".join(types)+"</Types>")
        for name, kind, dest in links:
            book.writestr(name, f'<Relationships xmlns="{PACKAGE}"><Relationship Id="rId1" '
                          f'Type="{OFFICE}/{kind}" Target="{dest}"/></Relationships>')


def text_to_word(text, target):
    paragraphs = []
    lines = text.split("\n")
    for i, line in enumerate(lines):
        if i % 128 == 0:
            report("Создание документа Word", i, len(lines), "Строк готово")
        spans = '</w:t><w:tab/><w:t xml:space="preserve">'.join(map(escape, line.split("\t")))
        paragraphs.append(f'<w:p><w:r><w:t xml:space="preserve">{spans}</w:t></w:r></w:p>')
    doc = f'<w:document xmlns:w="{W[1:-1]}"><w:body>{"".join(paragraphs)}</w:body></w:document>'
    package(target, [("word/document.xml", "wordprocessingml.document.main", doc)],
            [("_rels/.rels", "officeDocument", "word/document.xml")])


def csv_to_excel(path, target):
    text = "\n".join(read_lines(path)[0])
    try:
        dialect = csv.Sniffer().sniff(text[:8192], delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    rows = []
    total = 0
    source = StringIO(text)
    for i, row in enumerate(csv.reader(source, dialect, strict=True), 1):
        if i % 128 == 0:
            report("Чтение CSV", source.tell(), len(text), "Символов")
        total += len(row)
        if len(row) > 16384 or total > 500000:
            raise ReportError("Слишком большая таблица CSV.")
        cells = []
        for j, value in enumerate(row, 1):
            if len(value) > 32767:
                raise ReportError("Текст ячейки превышает предел Excel.")
            ref = column_name(j) + str(i)
            cells.append(f'<c r="{ref}" t="inlineStr"><is><t xml:space="preserve">{escape(value)}</t></is></c>')
        rows.append(f'<row r="{i}">{"".join(cells)}</row>')
    data = f'<worksheet xmlns="{MAIN}"><sheetData>{"".join(rows)}</sheetData></worksheet>'
    book = (f'<workbook xmlns="{MAIN}" xmlns:r="{OFFICE}"><sheets>'
            '<sheet name="Лист1" sheetId="1" r:id="rId1"/></sheets></workbook>')
    package(target, [("xl/workbook.xml", "spreadsheetml.sheet.main", book),
                     ("xl/worksheets/sheet1.xml", "spreadsheetml.worksheet", data)],
            [("_rels/.rels", "officeDocument", "xl/workbook.xml"),
             ("xl/_rels/workbook.xml.rels", "worksheet", "worksheets/sheet1.xml")])


def sheet_names(source):
    try:
        with ZipFile(source) as book:
            if book.getinfo("xl/workbook.xml").file_size > 8 * 1024**2:
                raise ReportError("Слишком большой список листов.")
            root = ET.fromstring(book.read("xl/workbook.xml"))
        names = [e.get("name") for e in root.findall(f"{{{MAIN}}}sheets/{{{MAIN}}}sheet")
                 if e.get("state", "visible") == "visible" and e.get("name")]
    except (KeyError, ET.ParseError) as exc:
        raise ReportError("Не удалось прочитать список листов.") from exc
    if not names:
        raise ReportError("В книге нет видимых листов.")
    return names


def sheets(source, selected=None):
    names = sheet_names(source)
    if selected and selected not in names:
        raise ReportError("Лист недоступен. Выберите книгу заново.")
    reader = workbook(source)
    try:
        for name in ([selected] if selected else names):
            sheet = reader.book.sheets[name]
            cells = {}
            rows = cols = 0
            for ref in sheet.cells:
                value = reader.value(name, ref)
                if value is None:
                    continue
                i, j = position(ref)
                rows, cols = max(rows, i+1), max(cols, j+1)
                if rows*cols > 500000:
                    raise ReportError("Диапазон листа слишком велик для конвертации.")
                cells[i, j] = value if isinstance(value, str) else show(value)
            yield name, [[cells.get((i, j), "") for j in range(cols)] for i in range(rows)]
    finally:
        reader.value.cache_clear()


def export_sheet(path, target, selected):
    _, rows = next(sheets(path, selected))
    csv_mode = target.suffix == ".csv"
    with target.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream, delimiter=";" if csv_mode else "\t")
        for index, row in enumerate(rows):
            if index % 128 == 0:
                report("Экспорт таблицы", index, len(rows), "Строк готово")
            # Excel при открытии CSV не должен выполнять текстовые значения как формулы.
            if csv_mode:
                row = ["'"+v if v.lstrip().startswith(("=", "+", "-", "@"))
                       and not re.fullmatch(r"[+-]?\d+([.,]\d+)?", v) else v for v in row]
            writer.writerow(row)
