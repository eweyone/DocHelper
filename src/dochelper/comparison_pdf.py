"""Печать таблицы по строкам. На новой странице повторяются заголовки."""
from PySide6.QtCore import Qt, QPointF, QRectF
from PySide6.QtGui import (QColor, QFont, QPageLayout, QPageSize, QPainter, QPdfWriter,
                           QTextLayout, QTextOption)
from PySide6.QtSvg import QSvgRenderer

from . import ASSETS, NAME
from .change_info import OLD, NEW
from .comparison_data import TITLE, PALETTE, counts, rows, shade
from .files import ReportError

INK = "#19243b"
MUTED = "#52637d"
PAD, LINE = 10, 26


def font(size, bold=False):
    result = QFont("Segoe UI")
    result.setPixelSize(size)
    result.setBold(bold)
    return result


def wrap(value, width, device):
    layout = QTextLayout(value.replace("\n", "\u2028"), font(18), device)
    option = QTextOption()
    option.setWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
    layout.setTextOption(option)
    layout.beginLayout()
    while (line := layout.createLine()).isValid():
        line.setLineWidth(width-2*PAD)
    layout.endLayout()
    return layout


class Table:
    def __init__(self, painter, data):
        self.p = painter
        self.data = data
        self.width = painter.device().width()-60
        self.bottom = painter.device().height()-34
        self.page = 0
        fractions = (5, 13, 12, 14, 17, 17, 22) if data.fragments else (7, 24, 25, 44)
        self.widths = [self.width*f/100 for f in fractions]

    def heading(self):
        if self.page:
            if self.page == 500:
                raise ReportError("Более 500 страниц. Выберите HTML или сократите выборку фильтрами.")
            if not self.p.device().newPage():
                raise ReportError("Не удалось добавить страницу PDF.")
        self.page += 1
        self.has_rows = False
        p = self.p
        p.setPen(QColor(INK))
        p.setFont(font(32 if self.page == 1 else 22, True))
        QSvgRenderer(str(ASSETS/"app.svg")).render(p, QRectF(30, 18, 54, 54))
        p.drawText(98, 56, f"{NAME}   ·   {TITLE}")
        p.setFont(font(18))
        p.setPen(QColor(MUTED))
        p.drawText(QRectF(30, 25, self.width, 32), Qt.AlignRight | Qt.AlignVCenter, f"Страница {self.page}")
        self.y = 90
        if self.page == 1:
            names = " → ".join(self.data.names)
            p.drawText(30, self.y+16, p.fontMetrics().elidedText(names, Qt.ElideMiddle, self.width))
            summary = "     ".join(f"{key} · {value}" for key, value in counts(self.data))
            p.setFont(font(18, True))
            p.setPen(QColor(INK))
            p.drawText(30, self.y+54, self.data.summary+"      "+summary)
            if self.data.note:
                p.setPen(QColor(MUTED))
                p.setFont(font(18))
                p.drawText(30, self.y+90, self.data.note)
                self.y += 36
            self.y += 82
        x = 30
        p.setFont(font(18, True))
        p.setPen(QColor(INK))
        p.fillRect(QRectF(x, self.y, self.width, 48), QColor("#eaf0ff"))
        for width, title in zip(self.widths, self.data.columns):
            p.drawText(QPointF(x+PAD, self.y+31), title)
            x += width
        self.y += 48

    def add(self, values):
        cells = [wrap(v, width, self.p.device()) for v, width in zip(values, self.widths)]
        colors = {2: PALETTE[values[2]], 4: OLD, 5: NEW}
        lines = max(cell.lineCount() for cell in cells)
        if lines > self.capacity() and self.has_rows:
            self.heading()
        start = 0
        while start < lines:
            # Только строку выше целой страницы делим по границам строк текста.
            stop = min(lines, start+self.capacity())
            height = (stop-start)*LINE + 2*PAD
            x = 30
            for col, (width, cell) in enumerate(zip(self.widths, cells)):
                rect = QRectF(x, self.y, width, height)
                if col in colors:
                    self.p.fillRect(rect, QColor(shade(colors[col])))
                self.p.setPen(QColor("#dce3ee"))
                self.p.drawRect(rect)
                self.p.setPen(QColor(INK))
                for n in range(start, min(stop, cell.lineCount())):
                    cell.lineAt(n).draw(self.p, QPointF(x+PAD, self.y+PAD+(n-start)*LINE))
                x += width
            self.y += height
            self.has_rows = True
            start = stop
            if start < lines:
                self.heading()

    def capacity(self):
        return (self.bottom-self.y-2*PAD)//LINE


def write_pdf(data, target):
    writer = QPdfWriter(str(target))
    writer.setTitle(TITLE)
    writer.setCreator(NAME)
    writer.setResolution(144)
    writer.setPageSize(QPageSize(QPageSize.A4))
    writer.setPageOrientation(QPageLayout.Landscape)
    with QPainter(writer) as painter:
        table = Table(painter, data)
        table.heading()
        for values in rows(data):
            table.add(values)
