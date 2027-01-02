"""Поля для документов и совместимые форматы."""

from PySide6.QtCore import Qt, QRectF
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import QButtonGroup, QLabel, QPushButton, QSizePolicy, QWidget

from docami.widgets import Drop, box, button, icon, label, row

FORMATS = {".docx": "Word", ".pdf": "PDF", ".xlsx": "Excel", ".txt": "TXT", ".xml": "XML"}
EXCEL = (".xlsx", ".xlsx")
TEXT = (".txt", ".txt")
XML = (".xml", ".xml")
GRID_PAIRS = (EXCEL, TEXT, XML)
PAIRS = ((".docx", ".docx"), (".pdf", ".pdf"), (".docx", ".pdf"), *GRID_PAIRS)


def family(ext):
    return ".docx" if ext == ".doc" else ext


def pair_title(pair):
    return " и ".join(FORMATS[ext] for ext in pair)


def file_icon(ext, size, enabled=True):
    """Формат читается по надписи даже без цвета."""
    ext = family(ext)
    color = {".docx":"#285bc6", ".pdf":"#ca3544", ".xlsx":"#158057", ".txt":"#62728a",
             ".png":"#7653b6", ".jpg":"#bb5330", ".jpeg":"#bb5330", ".csv":"#087a76", ".xml":"#9751aa",
             ".html":"#405bd0", ".zip":"#986525"}[ext]
    color = QColor(color if enabled else "#8995ab")
    image = QPixmap(size*2, size*2)
    image.setDevicePixelRatio(2)
    image.fill(Qt.transparent)
    with QPainter(image) as painter:
        painter.setRenderHint(QPainter.Antialiasing)
        if not enabled:
            painter.setOpacity(0.36)
        painter.scale(size/64, size/64)
        painter.setPen(Qt.NoPen)
        sheet = QPainterPath()
        sheet.moveTo(12, 3)
        sheet.lineTo(39, 3)
        sheet.lineTo(54, 18)
        sheet.lineTo(54, 61)
        sheet.lineTo(10, 61)
        sheet.lineTo(10, 3)
        painter.fillPath(sheet, color.lighter(180) if enabled else QColor("#c7d2e6"))
        fold = QPainterPath()
        fold.moveTo(39, 3)
        fold.lineTo(54, 18)
        fold.lineTo(39, 18)
        painter.fillPath(fold, color.lighter(135))
        painter.setBrush(color)
        painter.drawRoundedRect(QRectF(5, 23, 54, 31), 5, 5)
        text = {".docx":"W", ".xlsx":"X", ".jpg":"JPEG"}.get(ext, ext[1:].upper())
        font = QFont("Segoe UI")
        font.setBold(True)
        font.setPixelSize({1:22, 4:15}.get(len(text), 17))
        painter.setFont(font)
        painter.setOpacity(1)
        painter.setPen(Qt.white)
        painter.drawText(QRectF(5, 22, 54, 31), Qt.AlignCenter, text)
    return image


def compatible(ext):
    return [other for other in FORMATS
            if ext is None or (ext, other) in PAIRS or (other, ext) in PAIRS]


def format_list(options):
    names = [FORMATS[ext] for ext in options]
    return " или ".join([", ".join(names[:-1]), names[-1]]) if len(names) > 1 else names[0]


class FormatStrip(QWidget):
    """Все значки остаются на месте. Активные форматы задаёт текущий сценарий."""

    def __init__(self, names, captions=True, *, selectable=False):
        super().__init__()
        self.icons = {}
        self.buttons = {}
        self.active = set(names)
        self.reasons = {}
        if selectable:
            self.group = QButtonGroup(self)
            self.setFixedHeight(100)
        else:
            self.setMaximumWidth(len(names)*76)
        strip = box(self, True, gap=10 if selectable else 0)
        for ext, name in names.items():
            if selectable:
                choice = QPushButton()
                choice.setObjectName("choice")
                choice.setAccessibleName(name)
                choice.setCursor(Qt.PointingHandCursor)
                choice.setCheckable(True)
                choice.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
                choice.setAutoDefault(False)
                self.group.addButton(choice)
                self.buttons[ext] = choice
                strip.addWidget(choice, 1)
                column = box(choice, pad=8, gap=4)
            else:
                column = box(gap=5)
                strip.addLayout(column, 1)
            art = label(column, "")
            art.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
            art.setFixedHeight(52)
            art.setAlignment(Qt.AlignCenter)
            art.setAccessibleName(name)
            caption = label(column, name, "formatName")
            caption.setAlignment(Qt.AlignCenter)
            caption.setProperty("format", name)
            caption.setVisible(captions)
            if selectable:
                for item in (art, caption):
                    item.setAttribute(Qt.WA_TransparentForMouseEvents)
            self.icons[ext] = art, caption

    def display(self, options, reasons=None):
        self.active = set(options)
        self.reasons = reasons or {}
        self.refresh()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.refresh()

    def refresh(self):
        size = min(52, max(22, self.width()//len(self.icons)-2))
        for ext, (art, caption) in self.icons.items():
            enabled = ext in self.active
            if ext in self.buttons:
                self.buttons[ext].setEnabled(enabled)
            art.setPixmap(file_icon(ext, size, enabled))
            tip = caption.text() + ("" if enabled else " · недоступно")
            if not enabled and ext in self.reasons:
                tip += "\n" + self.reasons[ext]
            art.setToolTip(tip)
            art.setAccessibleDescription(tip)
            caption.setEnabled(enabled)


class FileName(QLabel):
    """Сохраняем расширение видимым даже у длинных имён."""

    def __init__(self, layout, kind):
        super().__init__()
        self.setObjectName(kind)
        self.setTextFormat(Qt.PlainText)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.full_name = ""
        layout.addWidget(self, 1)

    def set_name(self, path):
        self.setToolTip(str(path) if path else "")
        self.set_value(path.name if path else "Перетащите файл сюда")

    def set_value(self, text):
        self.full_name = text
        self.fit_text()

    def fit_text(self):
        self.setText(self.fontMetrics().elidedText(self.full_name, Qt.ElideMiddle, self.width()))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit_text()


class DocumentDrop(Drop):
    def __init__(self, side, page):
        super().__init__()
        title = ("Исходный документ", "Новая версия")[side]
        self.setAccessibleName(title)
        self.files.connect(lambda paths: page.pick(side, paths))
        self.body = box(self, gap=0)
        header = row(self.body, 4)
        status_text = ("Было", "Стало")[side]
        self.tag = tag = label(header, status_text, ("beforeTag", "afterTag")[side])
        tag.setAlignment(Qt.AlignCenter)
        tag.setFixedSize(60, 26)
        self.heading = label(header, title, "dropHeading", weight=1)
        self.small = label(header, "")
        caption = box(gap=1)
        header.addLayout(caption, 1)
        self.role = label(caption, status_text, "sub")
        self.summary = FileName(caption, "strong")
        self.compact_strip = FormatStrip(FORMATS, captions=False)
        self.compact_strip.setFixedWidth(120)
        self.compact_strip.setFixedHeight(28)
        for art, _ in self.compact_strip.icons.values():
            art.setFixedHeight(28)
        header.addWidget(self.compact_strip)
        self.replace = button(header, "", lambda: page.browse(side), "link", "folder")
        self.replace.setAccessibleName("Заменить файл. " + title)
        self.replace.setToolTip("Заменить файл")
        self.remove = button(header, "×", lambda: page.remove(side), "removeFile")
        self.remove.setToolTip("Убрать файл из сравнения")
        self.remove.setAccessibleName("Убрать файл из сравнения. " + title)

        self.prompt = QWidget()
        self.body.addWidget(self.prompt, 1)
        layout = box(self.prompt, gap=0)
        layout.addStretch(3)
        self.strip = FormatStrip(FORMATS)
        self.icons = self.strip.icons
        formats = row(layout, 0)
        formats.addStretch()
        formats.addWidget(self.strip, 100)
        formats.addStretch()

        layout.addStretch(2)
        self.name = FileName(layout, "dropName")
        self.name.setAlignment(Qt.AlignCenter)
        self.name.setFixedHeight(34)
        layout.addSpacing(5)
        status = row(layout, 7)
        status.addStretch()
        self.check = label(status, "")
        self.check.setPixmap(icon("check", "#117651", 18).pixmap(18,18))
        self.status = label(status, "", "dropStatus")
        status.addStretch()
        layout.addStretch(2)
        self.browse = button(layout, "", lambda: page.browse(side), "browseFile", "folder")
        layout.setAlignment(self.browse, Qt.AlignHCenter)
        layout.addStretch(2)

    def display(self, path, options, compact):
        attached = bool(path)
        self.setProperty("attached", attached)
        self.setProperty("compact", compact)
        self.highlight(False)
        margins = (3, 6, 3, 6) if compact else (19, 18, 19, 10)
        self.body.setContentsMargins(*margins)
        self.prompt.setVisible(not compact)
        self.heading.setVisible(not compact)
        self.tag.setVisible(not compact)
        self.remove.setVisible(attached)
        for widget in (self.small, self.role, self.summary, self.replace, self.compact_strip):
            widget.setVisible(compact)
        if compact:
            self.small.setPixmap(file_icon(path.suffix.lower(), 26))
            self.compact_strip.display([family(path.suffix.lower())])
            self.summary.set_name(path)
            return
        self.small.clear()
        self.summary.set_name(None)
        self.name.set_name(path)
        self.check.setVisible(attached)
        self.status.setObjectName("attachedStatus" if attached else "dropStatus")
        self.status.style().unpolish(self.status)
        self.status.style().polish(self.status)
        self.browse.setText("Заменить файл" if path else "Выбрать файл")
        if path:
            self.status.setText("Файл добавлен")
        elif len(options) == len(FORMATS):
            self.status.setText(format_list(options))
        else:
            prefix = "Подойдут " if len(options) > 1 else "Подойдёт только "
            self.status.setText(prefix + format_list(options))
        self.strip.display([family(path.suffix.lower())] if path else options)
