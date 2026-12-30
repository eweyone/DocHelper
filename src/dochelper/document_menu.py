"""Каталог документов и доступные пары форматов."""
from functools import partial

from PySide6.QtCore import Qt, QRectF
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import QPushButton

from dochelper.widgets import box, button, icon, label, row

FORMATS = {".docx": "Word", ".pdf": "PDF", ".xlsx": "Excel", ".txt": "TXT"}
EXCEL = (".xlsx", ".xlsx")
TEXT = (".txt", ".txt")
PAIRS = ((".docx", ".docx"), (".pdf", ".pdf"), (".docx", ".pdf"), EXCEL, TEXT)


def pair_title(pair):
    return " и ".join(FORMATS[ext] for ext in pair)


def file_icon(ext, size, enabled=True):
    """Формат читается по надписи даже без цвета."""
    color = {".docx":"#285bc6", ".pdf":"#ca3544", ".xlsx":"#158057", ".txt":"#62728a"}[ext]
    color = QColor(color if enabled else "#8995ab")
    image = QPixmap(size*2, size*2)
    image.setDevicePixelRatio(2)
    image.fill(Qt.transparent)
    with QPainter(image) as painter:
        painter.setRenderHint(QPainter.Antialiasing)
        painter.scale(size/64, size/64)
        painter.setPen(Qt.NoPen)
        sheet = QPainterPath()
        sheet.moveTo(12, 3)
        sheet.lineTo(39, 3)
        sheet.lineTo(54, 18)
        sheet.lineTo(54, 61)
        sheet.lineTo(10, 61)
        sheet.lineTo(10, 3)
        painter.fillPath(sheet, color.lighter(180))
        fold = QPainterPath()
        fold.moveTo(39, 3)
        fold.lineTo(54, 18)
        fold.lineTo(39, 18)
        painter.fillPath(fold, color.lighter(135))
        painter.setBrush(color)
        painter.drawRoundedRect(QRectF(5, 23, 54, 31), 5, 5)
        text = {".docx":"W", ".xlsx":"X"}.get(ext, FORMATS[ext])
        font = QFont("Segoe UI")
        font.setBold(True)
        font.setPixelSize(22 if len(text)==1 else 17)
        painter.setFont(font)
        painter.setPen(Qt.white)
        painter.drawText(QRectF(5, 22, 54, 31), Qt.AlignCenter, text)
    return image


def choice(layout, title, caption, pictures, action):
    item = QPushButton()
    item.setObjectName("documentChoice")
    item.setProperty("hasCaption", bool(caption))
    item.setAccessibleName(title)
    item.setAccessibleDescription(caption)
    item.setEnabled(action is not None)
    if action:
        item.setCursor(Qt.PointingHandCursor)
        item.clicked.connect(lambda: action())
    line = box(item, True, 14, 12)
    for picture in pictures:
        label(line, "").setPixmap(picture)
    words = box(gap=3)
    line.addLayout(words, 1)
    label(words, title, "heading")
    if caption:
        label(words, caption, "sub", True)
    label(line, "Открыть   →" if action else "В планах", "accent" if action else "sub")
    layout.addWidget(item)
    return item


def documents(layout, open_formats):
    label(layout, "Документы", "title")
    label(layout, "Что нужно сделать с документами?", "sub")
    compare = choice(layout, "Сравнение", "Найти различия в двух версиях документа.",
                     [icon("sheet", size=36).pixmap(36,36)], open_formats)
    choice(layout, "Конвертация", "Сохранить документ в другом формате.",
           [icon("folder", "#8995ab", 36).pixmap(36,36)], None)
    layout.addStretch()
    return compare


def formats(layout, back, open_pair):
    layout.setSpacing(10)
    header = row(layout)
    button(header, "Документы", back, "link", "back")
    header.addStretch()
    label(layout, "Сравнение", "title")
    label(layout, "Выберите форматы двух документов", "sub")
    choices = {}
    for pair in PAIRS:
        action = partial(open_pair, pair)
        pictures = [file_icon(ext, 34) for ext in pair]
        choices[pair] = choice(layout, pair_title(pair), "", pictures, action)
    layout.addStretch()
    return choices
