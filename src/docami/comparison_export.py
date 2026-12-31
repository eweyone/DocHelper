"""Автономные HTML, XLSX и PDF с общей таблицей отличий."""
from base64 import b64encode
from html import escape
import re

from PySide6.QtGui import QColor

from . import ASSETS, NAME
from .change_info import CATEGORIES, NEW, OLD
from .comparison_data import TITLE, PALETTE, counts, rows, shade
from .comparison_pdf import write_pdf
from .convert_text import package
from .files import column_name, ReportError
from .pdf_copy import OFFICE
from .progress import report
from .xlsx import MAIN


def html_text(value):
    return escape(value).replace("\n", "<br>")


def html_table(data):
    widths = (4, 13, 12, 14, 17, 17, 23) if data.fragments else (7, 24, 25, 44)
    yield '<table width="100%" cellspacing="0" cellpadding="5"><thead><tr>'
    for text, width in zip(data.columns, widths):
        yield f'<th width="{width}%" bgcolor="#eaf0ff" align="left">{text}</th>'
    yield "</tr></thead><tbody>"
    for row in rows(data):
        yield "<tr>"
        for i, value in enumerate(row):
            color = {2: PALETTE[row[2]], 4: OLD, 5: NEW}.get(i)
            bg = shade(color) if color else "#ffffff"
            style = f'color:{QColor(color).darker(145).name()}' if color else ""
            yield f'<td bgcolor="{bg}" style="{style}">{html_text(value)}</td>'
        yield "</tr>"
    yield "</tbody></table>"


def markup(data):
    svg = b64encode((ASSETS/"app.svg").read_bytes()).decode("ascii")
    logo = f'<img width="42" height="42" alt="" src="data:image/svg+xml;base64,{svg}">'
    title = f"{NAME} · {TITLE}"
    names = " → ".join(map(escape, data.names))
    badges = "".join(f'<span style="background-color:{shade(PALETTE[k])}">{k} · {v}</span>  '
                     for k, v in counts(data))
    style = """
        body {font-family:'Segoe UI',sans-serif;color:#19243b;margin:4%;font-size:15px}
        h1 {font-size:26px;margin:0 0 8px} img {vertical-align:middle;margin-right:10px}
        h2 {font-size:19px;margin-top:30px} p {color:#52637d} strong {font-size:18px}
        span {display:inline-block;border-radius:8px;padding:7px 12px;margin:2px 6px 2px 0}
        table {border-collapse:collapse;table-layout:fixed} th,td {padding:10px;text-align:left;
            border:1px solid #dfe5f0;vertical-align:top;overflow-wrap:anywhere;white-space:pre-wrap}
        tr {break-inside:avoid} @media print {body {margin:0} * {print-color-adjust:exact}}
    """
    yield ('<!doctype html><html lang="ru"><head><meta charset="utf-8">'
           '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; img-src data:; style-src \'unsafe-inline\'">'
           f'<title>{title}</title><style>{style}</style></head><body>'
           f'<h1>{logo}{title}</h1><strong>{names}</strong><p>{data.summary}</p>{badges}'
           f'<p>{escape(data.note)}</p><h2>Найденные отличия</h2>')
    yield from html_table(data)
    yield "</body></html>"


def excel_styles():
    colors = ["#eaf0ff", shade(OLD), shade(NEW), *(shade(PALETTE[c]) for c in CATEGORIES)]
    fills = ['<fill><patternFill patternType="none"/></fill>', '<fill><patternFill patternType="gray125"/></fill>']
    fills.extend(f'<fill><patternFill patternType="solid"><fgColor rgb="FF{c[1:].upper()}"/>'
                 '<bgColor indexed="64"/></patternFill></fill>' for c in colors)
    styles = [f'<xf numFmtId="0" fontId="{int(i==1)}" fillId="{i+1 if i else 0}" borderId="0" xfId="0" '
              'applyFill="1" applyFont="1" applyAlignment="1"><alignment wrapText="1" vertical="top"/></xf>'
              for i in range(len(colors)+1)]
    return (f'<styleSheet xmlns="{MAIN}"><fonts count="2"><font><sz val="11"/><name val="Calibri"/></font>'
            f'<font><b/><sz val="11"/><name val="Calibri"/></font></fonts><fills count="{len(fills)}">'
            f'{"".join(fills)}</fills><borders count="1"><border/></borders>'
            '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
            f'<cellXfs count="{len(styles)}">{"".join(styles)}</cellXfs>'
            '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>')


def excel_row(number, values, styles):
    cells = []
    for col, value in enumerate(values, 1):
        if len(value.encode("utf-16le")) > 2*32767:
            raise ReportError("Фрагмент превышает размер ячейки Excel. Выберите HTML или отключите фрагменты.")
        address = column_name(col)+str(number)
        # Даже строки, начинающиеся со знака равенства, остаются текстом.
        text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "�", value)
        cells.append(f'<c r="{address}" s="{styles.get(col, 0)}" t="inlineStr"><is>'
                     f'<t xml:space="preserve">{escape(text)}</t></is></c>')
    return f'<row r="{number}">{"".join(cells)}</row>'


def write_excel(data, target):
    last = column_name(len(data.columns))
    widths = (8, 24, 19, 30, 36, 36, 54)[:len(data.columns)]
    columns = "".join(f'<col min="{i}" max="{i}" width="{width}" customWidth="1"/>'
                      for i, width in enumerate(widths, 1))
    summary = f"{data.summary}   " + "   ".join(f"{k} · {n}" for k, n in counts(data))
    lines = [f"{NAME} · {TITLE}", " → ".join(data.names), summary, data.note]
    content = [excel_row(i, [line], {1: int(i == 1)}) for i, line in enumerate(lines, 1)]
    content.append(excel_row(5, data.columns, dict.fromkeys(range(1, 8), 1)))
    for i, values in enumerate(rows(data), 6):
        content.append(excel_row(i, values, {3: 4+CATEGORIES.index(values[2]), 5: 2, 6: 3}))
    merges = "".join(f'<mergeCell ref="A{i}:{last}{i}"/>' for i in range(1, 5))
    sheet = (f'<worksheet xmlns="{MAIN}"><sheetViews><sheetView workbookViewId="0">'
             '<pane ySplit="5" topLeftCell="A6" activePane="bottomLeft" state="frozen"/></sheetView></sheetViews>'
             f'<cols>{columns}</cols><sheetData>{"".join(content)}</sheetData>'
             f'<autoFilter ref="A5:{last}{len(content)}"/><mergeCells count="4">{merges}</mergeCells></worksheet>')
    book = (f'<workbook xmlns="{MAIN}" xmlns:r="{OFFICE}"><sheets>'
            '<sheet name="Отличия" sheetId="1" r:id="rId1"/></sheets></workbook>')
    rels = "xl/_rels/workbook.xml.rels"
    package(target, [("xl/workbook.xml", "spreadsheetml.sheet.main", book),
                     ("xl/worksheets/sheet1.xml", "spreadsheetml.worksheet", sheet),
                     ("xl/styles.xml", "spreadsheetml.styles", excel_styles())],
            [("_rels/.rels", "officeDocument", "xl/workbook.xml"),
             (rels, "worksheet", "worksheets/sheet1.xml"), (rels, "styles", "styles.xml")])


def write_comparison(data, target):
    report("Подготовка результата…")
    if target.suffix == ".html":
        with target.open("w", encoding="utf-8") as file:
            file.writelines(markup(data))
    elif target.suffix == ".xlsx":
        write_excel(data, target)
    elif target.suffix == ".pdf":
        write_pdf(data, target)
    else:
        raise ReportError("Неизвестный формат экспорта.")
