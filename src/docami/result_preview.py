"""Предпросмотр созданной копии. Внешние приложения для чтения не запускаются."""
import csv
from pathlib import Path
from dataclasses import dataclass
from itertools import islice
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from PySide6.QtCore import QElapsedTimer, Qt
from PySide6.QtGui import QColor, QImage, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QFileDialog, QLabel, QPlainTextEdit, QScrollArea,
                               QSpinBox, QTableWidget, QTableWidgetItem, QSizePolicy)

from . import NAME
from .pdf_runtime import pdf_lock
from .conversion import save_result
from .convert_text import text_from_word
from .document_menu import file_icon, FileName
from .files import ReportError, column_name
from .loading import Meter
from .widgets import box, row, label, button
from .xlsx import MAIN

TEXT_LIMIT = 250000
ROWS, COLS = 200, 40


@dataclass
class Page:
    content: QImage | str | list
    count: int = 1
    caption: str = ""
    headers: tuple = ()
    colors: list | None = None


def table_preview(rows):
    sample = list(islice(rows, ROWS+1))
    clipped = len(sample) > ROWS or any(len(r) > COLS for r in sample)
    cells = [r[:COLS] for r in sample[:ROWS]]
    return Page(cells, caption="Показано начало таблицы" if clipped else "Таблица")


def excel_rows(stream):
    # Результат CSV → XLSX содержит один лист и только ячейки inlineStr.
    for _, node in ET.iterparse(stream):
        if node.tag == f"{{{MAIN}}}row":
            yield ["".join(cell.itertext()) for cell in node]
            node.clear()


def read_page(path, index=0, *, max_side=2200):
    import pypdfium2 as pdf
    ext = path.suffix.lower()
    if ext == ".pdf":
        with pdf_lock, pdf.PdfDocument(path) as book:
            page = book[index]
            scale = min(3, max_side/max(page.get_size()))
            bitmap = page.render(scale=scale, rev_byteorder=True)
            try:
                image = QImage(bitmap.buffer, bitmap.width, bitmap.height, bitmap.stride, QImage.Format_RGB888).copy()
            finally:
                bitmap.close()
                page.close()
            return Page(image, len(book))
    if ext in (".docx", ".zip", ".xlsx"):
        with ZipFile(path) as book:
            if ext == ".xlsx":
                with book.open("xl/worksheets/sheet1.xml") as stream:
                    return table_preview(excel_rows(stream))
            names = [name for name in book.namelist() if name.endswith((".png", ".jpg"))]
            if names:
                return Page(QImage.fromData(book.read(names[index])), len(names),
                            names[index] if ext == ".zip" else "Страницы Word")
        text = text_from_word(path)
        caption = "Текст документа Word"
    elif ext in (".png", ".jpg", ".jpeg"):
        image = QImage(str(path))
        return Page(image, caption=f"{image.width()} × {image.height()} пикс.")
    elif ext == ".csv":
        with path.open(encoding="utf-8-sig", newline="") as stream:
            return table_preview(csv.reader(stream, delimiter=";"))
    elif ext == ".txt":
        with path.open(encoding="utf-8-sig") as stream:
            text = stream.read(TEXT_LIMIT+1)
        caption = "Текст"
    else:
        raise ReportError("Предпросмотр этого формата не поддерживается.")
    if len(text) > TEXT_LIMIT:
        caption += " · показано начало"
    return Page(text[:TEXT_LIMIT], caption=caption)


class PageArea(QScrollArea):
    """Целый лист — один шаг. При увеличении сначала читаем лист до края."""

    def __init__(self, navigate):
        super().__init__()
        self.navigate = navigate
        self.delta = 0
        self.last = QElapsedTimer()
        self.gesture_done = False

    def wheelEvent(self, event):
        pixels = event.pixelDelta().y()
        delta = pixels or event.angleDelta().y()
        if event.phase() in (Qt.ScrollBegin,Qt.ScrollEnd):
            self.delta = 0
            self.gesture_done = False
        if not delta or event.modifiers() & Qt.ShiftModifier:
            return super().wheelEvent(event)
        event.accept()
        if event.phase()==Qt.NoScrollPhase:
            self.gesture_done = False
        if self.gesture_done or event.phase()==Qt.ScrollMomentum:
            return
        bar = self.verticalScrollBar()
        if (delta>0 and bar.value()>0) or (delta<0 and bar.value()<bar.maximum()):
            self.delta = 0
            return super().wheelEvent(event)
        if not self.last.isValid() or self.last.elapsed()>300 or self.delta*delta<0:
            self.delta = 0
        self.last.start()
        self.delta += delta
        if abs(self.delta) >= (60 if pixels else 120):
            self.delta = 0
            self.gesture_done = event.phase() in (Qt.ScrollBegin,Qt.ScrollUpdate)
            self.navigate(-1 if delta>0 else 1)


class PreviewDialog(QDialog):
    def __init__(self, host, output, suggested, page, complete, *, index=0, assembly=()):
        super().__init__(host)
        self.host = host
        self.assembly = assembly
        self.count = page.count
        self.output = output
        self.suggested = suggested
        self.complete = complete
        self.setObjectName("preview")
        self.setWindowTitle(NAME + " · Предпросмотр")
        self.setProperty("dark", host.property("dark"))
        self.resize(min(960, host.width()-60), min(760, host.height()-48))
        self.setMinimumSize(540, 410)
        layout = box(self, pad=12 if assembly else 20, gap=8 if assembly else 12)
        top = row(layout)
        if assembly:
            label(top, "Новый PDF", "strong")
            self.source = FileName(top,"sub")
            self.source.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            name = top
        else:
            label(top, "Предпросмотр", "heading")
            top.addStretch()
            label(top, "Подготовлено в " + output.engine, "sub")
            name = row(layout, 6)
            label(name, "").setPixmap(file_icon(suggested.suffix.lower(), 30))
            FileName(name, "strong").set_name(suggested)
        self.info = label(name, "", "sub")
        self.loading = Meter()
        layout.addWidget(self.loading)
        self.picture = None
        if isinstance(page.content, QImage):
            self.view = PageArea(self.move) if assembly else QScrollArea()
            self.view.setObjectName("pagePreview")
            self.view.setAlignment(Qt.AlignCenter)
            self.picture = QLabel()
            self.picture.setAlignment(Qt.AlignCenter)
            self.view.setWidget(self.picture)
        elif isinstance(page.content, list):
            self.view = QTableWidget()
            self.view.setObjectName("previewTable")
            self.view.setEditTriggers(QAbstractItemView.NoEditTriggers)
            self.view.setAlternatingRowColors(True)
            self.view.setRowCount(len(page.content))
            columns = len(page.headers) or max(map(len, page.content), default=0)
            self.view.setColumnCount(columns)
            self.view.setHorizontalHeaderLabels(page.headers or [column_name(i+1) for i in range(columns)])
            for i, values in enumerate(page.content):
                for j, text in enumerate(values):
                    item = QTableWidgetItem(text)
                    if page.colors and j in page.colors[i]:
                        color = QColor(page.colors[i][j])
                        color.setAlpha(43)
                        item.setBackground(color)
                    self.view.setItem(i, j, item)
            self.view.resizeColumnsToContents()
            for j in range(columns):
                minimum = 48 if page.headers and j == 0 else 110
                self.view.setColumnWidth(j, max(minimum, min(420, self.view.columnWidth(j))))
            if page.headers:
                self.view.verticalHeader().hide()
                self.view.resizeRowsToContents()
        else:
            self.view = QPlainTextEdit()
            self.view.setReadOnly(True)
            self.view.setPlainText(page.content)
            self.view.setPlaceholderText("В файле нет текста.")
        self.view.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        layout.addWidget(self.view, 1)
        if assembly:
            self.warning = label(layout, "Подпись исходника не заверяет новый PDF. Формы, ссылки, закладки, "
                                 "аннотации и вложения могут измениться или исчезнуть.", "sub", True)
        controls = row(layout, 7)
        self.prev = button(controls, "‹", lambda: self.move(-1), "link")
        self.number = self.page_list = None
        if assembly and page.count>1:
            self.number = QSpinBox()
            self.number.setAccessibleName("Номер страницы нового PDF")
            self.number.setButtonSymbols(QSpinBox.NoButtons)
            self.number.setAlignment(Qt.AlignCenter)
            self.number.setRange(1,page.count)
            self.number.setFixedWidth(76)
            self.number.lineEdit().returnPressed.connect(lambda: self.move(self.number.value()-1-self.index))
            controls.addWidget(self.number)
        self.counter = label(controls, "", "sub")
        self.next = button(controls, "›", lambda: self.move(1), "link")
        for item in (self.prev, self.counter, self.next):
            item.setVisible(page.count > 1)
        self.prev.setAccessibleName("Предыдущая страница")
        self.next.setAccessibleName("Следующая страница")
        if not assembly and 1 < page.count <= 500:
            self.page_list = QComboBox()
            self.page_list.setAccessibleName("Номер страницы")
            self.page_list.addItems([str(n) for n in range(1, page.count+1)])
            self.page_list.currentIndexChanged.connect(lambda n: self.move(n-self.index))
            controls.addWidget(self.page_list)
        self.zoom = button(controls, "100 %", self.toggle, "link")
        self.zoom.setVisible(bool(self.picture))
        self.actual = False
        controls.addStretch()
        self.back = button(controls, "Назад", self.reject, "link")
        self.save = button(controls, "Сохранить", self.choose_destination, "primary")
        if complete is None:
            self.save.hide()
        for item in self.findChildren(type(self.save)):
            item.setAutoDefault(False)
        self.show_page(page, index)

    def choose_destination(self):
        ext = self.output.path.suffix
        name = self.suggested
        if not name.parent.is_dir():
            name = Path.home()/name.name
        target, _ = QFileDialog.getSaveFileName(self, "Сохранить как", str(name),
                                                f"{ext[1:].upper()} (*{ext})")
        if not target:
            return
        path = Path(target)
        if not path.suffix:
            path = path.with_suffix(ext)
        state = self.loading.begin("Сохранение файла…")
        self.setEnabled(False)
        result = self.output
        self.host.run(lambda: save_result(result, path), self.saved, self.finish, state)

    def saved(self, path):
        self.accept()
        self.complete(path)

    def toggle(self):
        self.actual = not self.actual
        self.zoom.setText("Вписать" if self.actual else "100 %")
        self.fit()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit()

    def fit(self):
        if self.picture:
            pix = self.pixmap
            if not self.actual:
                size = self.view.maximumViewportSize()
                if size.width() < pix.width() or size.height() < pix.height():
                    pix = pix.scaled(size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            self.picture.setPixmap(pix)
            self.picture.resize(pix.size())

    def show_page(self, page, index):
        previous = getattr(self,"index",0)
        self.index = index
        if self.assembly:
            source, page_index = self.assembly[index]
            self.source.set_value(source.path.name + ("" if source.photo else f" · стр. {page_index+1}"))
            self.source.setToolTip(str(source.path))
        if self.page_list is not None:
            self.page_list.setCurrentIndex(index)
        self.info.setText(page.caption)
        if self.number:
            self.number.setValue(index+1)
            self.counter.setText(f"из {page.count}")
        else:
            self.counter.setText(f"{index+1} из {page.count}")
        self.prev.setEnabled(index > 0)
        self.next.setEnabled(index+1 < page.count)
        if self.picture:
            self.pixmap = QPixmap.fromImage(page.content)
            self.fit()
            bar = self.view.verticalScrollBar()
            bar.setValue(bar.maximum() if self.assembly and index<previous else 0)

    def move(self, delta):
        if self.host.job or not delta or not 0 <= self.index+delta < self.count:
            return
        index = self.index + delta
        path = self.output.path
        state = self.loading.begin("Открываем страницу…")
        self.setEnabled(False)
        self.host.run(lambda: read_page(path, index),
                      lambda page: self.show_page(page, index), self.finish, state)

    def finish(self, failed):
        self.loading.hide()
        self.setEnabled(True)
        if failed and self.number:
            self.number.setValue(self.index+1)
        if failed and self.page_list is not None:
            self.page_list.setCurrentIndex(self.index)

    def reject(self):
        if not self.host.job:
            super().reject()
