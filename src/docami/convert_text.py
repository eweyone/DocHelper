"""Текстовые и табличные форматы. При импорте CSV все поля остаются текстом."""
from collections import Counter
import csv
from io import StringIO
from itertools import islice
import re
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape
from zipfile import ZipFile, ZIP_DEFLATED

from .compare import show
from .excel_styles import Layout, Styles, formatted
from .progress import report
from .files import column_name, ReportError
from .grid_diff import position, read_lines, workbook
from .pdf_copy import OFFICE, PACKAGE
from .word_parts import W, paragraph_text
from .xlsx import MAIN


def text_from_word(path):
    with ZipFile(path) as book:
        body = ET.fromstring(book.read("word/document.xml")).find(W+"body")
        if body is None:
            raise ReportError("В документе Word нет основного текста.")
        return paragraph_text(body)


def package(target, parts, links):
    types = ['<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">',
             '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>',
             '<Default Extension="xml" ContentType="application/xml"/>']
    with ZipFile(target, "w", ZIP_DEFLATED) as book:
        for name, kind, xml in parts:
            book.writestr(name, xml)
            types.append(f'<Override PartName="/{name}" ContentType="application/vnd.openxmlformats-officedocument.{kind}+xml"/>')
        book.writestr("[Content_Types].xml", "".join(types)+"</Types>")
        relationships = {}
        for name, kind, dest in links:
            items = relationships.setdefault(name, [])
            items.append(f'<Relationship Id="rId{len(items)+1}" Type="{OFFICE}/{kind}" Target="{dest}"/>')
        for name, items in relationships.items():
            book.writestr(name, f'<Relationships xmlns="{PACKAGE}">{"".join(items)}</Relationships>')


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
    report("Создание документа Word", len(lines), len(lines), "Строк готово")


def csv_delimiter(text):
    """Сравниваем целые записи, включая переводы строк и разделители в кавычках."""
    def score(delimiter):
        reader = csv.reader(StringIO(text), delimiter=delimiter, strict=True)
        widths = []
        decimals = 0
        try:
            for row in islice(reader, 100):
                if row:
                    widths.append(len(row))
                if delimiter != "," and len(row) > 1:
                    decimals += any(re.fullmatch(r"[+-]?\d+,\d+", v.strip()) for v in row)
        except csv.Error:
            # Учитываем уже прочитанные записи. Полный разбор покажет ошибку кавычек.
            pass
        # Короткая строка допустима. Запятая в дробях обычно отсутствует в заголовке.
        counts = Counter(w for w in widths if w > 1)
        return (bool(widths and widths[0] > 1), sum(counts.values()), max(counts.values(), default=0),
                decimals, sum(counts.elements()))

    return max(",;\t", key=score)


def csv_to_excel(path, target):
    text = "\n".join(read_lines(path)[0])
    delimiter = csv_delimiter(text)
    rows = []
    total = 0
    source = StringIO(text)
    for i, row in enumerate(csv.reader(source, delimiter=delimiter, strict=True), 1):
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
    report("Чтение CSV", len(text), len(text), "Символов")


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


def sheets(source, selected=None, *, displayed=True):
    names = sheet_names(source)
    if selected and selected not in names:
        raise ReportError("Лист недоступен. Выберите книгу заново.")
    reader = workbook(source)
    try:
        styles = Styles(reader.book) if displayed else None
        for name in ([selected] if selected else names):
            sheet = reader.book.sheets[name]
            layout = Layout()
            if styles:
                layout.read(sheet, styles, position)
            cells = {}
            rows = cols = 0
            for ref, node in sheet.cells.items():
                value = reader.value(name, ref)
                if value is None:
                    continue
                i, j = position(ref)
                rows, cols = max(rows, i+1), max(cols, j+1)
                if rows*cols > 500000:
                    raise ReportError("Диапазон листа слишком велик для конвертации.")
                if isinstance(value, str):
                    cells[i, j] = value
                elif styles:
                    style = layout.cell_style(node, (i, j), styles)
                    cells[i, j] = formatted(value, style.number, styles.date1904)
                else:
                    cells[i, j] = show(value)
            yield name, [[cells.get((i, j), "") for j in range(cols)] for i in range(rows)]
    except (ValueError, KeyError, IndexError, ArithmeticError, ET.ParseError) as exc:
        raise ReportError("Не удалось прочитать данные и оформление листа XLSX.") from exc
    finally:
        reader.value.cache_clear()


def export_sheet(path, target, selected, *, displayed=True):
    _, rows = next(sheets(path, selected, displayed=displayed))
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
    report("Экспорт таблицы", len(rows), len(rows), "Строк готово")
