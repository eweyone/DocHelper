"""Скелетоны повторяют расположение элементов, ожидающих данные."""
from PySide6.QtCore import QElapsedTimer, QEvent, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QLinearGradient, QPainter
from PySide6.QtWidgets import QWidget

from .document_menu import EXCEL, GRID_PAIRS


def block(p, x, y, width, height, radius=5):
    p.drawRoundedRect(QRectF(x, y, width, height), radius, radius)


class Skeleton(QWidget):
    """Единый блик для заглушек. Скрытые элементы не запускают таймер."""

    def __init__(self, parent=None, *, notes=False):
        super().__init__(parent)
        self.notes = notes
        self.clock = QElapsedTimer()
        self.timer = QTimer(self, interval=33)
        self.timer.timeout.connect(self.update)
        self.setAccessibleName("Загрузка")
        self.hide()

    def showEvent(self, event):
        self.clock.start()
        self.timer.start()
        super().showEvent(event)

    def hideEvent(self, event):
        self.timer.stop()
        super().hideEvent(event)

    def paintEvent(self, event):
        with QPainter(self) as p:
            p.setRenderHint(QPainter.Antialiasing)
            p.setPen(Qt.NoPen)
            span = max(90, self.width() * .42)
            x = self.clock.elapsed() % 1600 / 1600 * (self.width() + span) - span
            brush = QLinearGradient(x, 0, x + span, span * .12)
            self.dark = self.window().property("dark")
            base, shine = ("#303e56", "#485a78") if self.dark else ("#dce4f4", "#f1f5ff")
            for pos, color in ((0, base), (.5, shine), (1, base)):
                brush.setColorAt(pos, QColor(color))
            p.setBrush(brush)
            self.draw(p)

    def draw(self, p):
        if self.notes:
            for i, fraction in enumerate((.68, .94, .81, .53)):
                block(p, 8, 8 + i*19, (self.width()-16)*fraction, 10)
        else:
            block(p, 0, 0, self.width(), self.height(), 8)


class ComparisonSkeleton(Skeleton):
    """Блоки привязаны к реальным панелям, включая изменение размера окна."""

    def __init__(self, page):
        super().__init__(page.canvas)
        self.page = page
        page.canvas.installEventFilter(self)

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Resize:
            self.resize(event.size())
        return super().eventFilter(obj, event)

    def begin(self, message):
        self.setAccessibleName(message)
        self.resize(self.parentWidget().size())
        self.raise_()
        self.show()

    def draw(self, p):
        page = self.page
        background = QColor("#101622" if self.dark else "#f4f6fb")
        for button in (page.export, page.reset, page.start):
            if button.isVisible():
                rect = button.geometry()
                p.fillRect(rect, background)
                block(p, rect.x(), rect.y(), rect.width(), rect.height(), 8)

        # Оставляем на виду имена документов и пояснение к текущей операции.
        p.fillRect(page.tools.geometry(), background)
        for widget in (page.prev, page.counter, page.next, page.kind, page.sync, page.scale):
            rect = widget.geometry()
            if widget in (page.counter, page.kind):
                block(p, rect.x(), rect.center().y()-5, min(rect.width(), 160), 11)
            else:
                block(p, rect.x(), rect.y(), rect.width(), rect.height(), 7)

        bar = page.bar
        p.save()
        p.setBrush(QColor("#1c2535" if self.dark else "white"))
        block(p, bar.x()+2, bar.y()+2, bar.width()-4, bar.height()-4, 10)
        p.restore()
        for item in (*bar.filters.values(), bar.highlight, bar.tips):
            if item.isVisible():
                block(p, bar.x()+item.x(), bar.y()+item.y(), item.width(), item.height(), 7)
        x = bar.x()+12
        y = bar.y()+bar.highlight.geometry().center().y()
        for width in (50, 55, 134):
            block(p, x, y-5, 10, 10)
            block(p, x+16, y-5, width, 10)
            x += width+35

        for side, (detail, view) in enumerate(zip(page.details, page.views)):
            block(p, detail.x()+10, detail.geometry().center().y()-5, detail.width()*.56, 10)
            p.save()
            p.translate(view.pos())
            p.setClipRect(view.rect())
            w, h = view.width(), view.height()
            p.fillRect(view.rect(), background)
            if page.pair in GRID_PAIRS:
                self.grid(p, w, h, side)
            else:
                self.document(p, w, h, side)
            p.restore()

    def document(self, p, w, h, side):
        p.fillRect(0, 0, w, h, QColor("#263349" if self.dark else "#e4e9f2"))
        p.fillRect(1, 1, w-10, h, QColor("#1c2535" if self.dark else "white"))
        margin = round(w*.09)
        width = w-2*margin-10
        block(p, margin, 32, width*.52, 18)
        block(p, margin, 63, width*.32, 9)
        y = 100
        while y < h:
            for fraction in (.97, .87, .92, .58 + side*.11):
                block(p, margin, y, width*fraction, 9)
                y += 20
            y += 24

    def grid(self, p, w, h, side):
        sheet = self.page.pair == EXCEL
        if sheet:
            h -= 36
            if not side:
                for i in range(3):
                    block(p, i*93, h+6, 87, 30)
        p.setClipRect(0, 0, w, h)
        p.fillRect(0, 0, w, h, QColor("#1c2535" if self.dark else "white"))
        p.fillRect(0, 0, 42, h, QColor("#263349" if self.dark else "#edf1fa"))
        header = 28 if sheet else 0
        columns = max(3, (w-42)//104) if sheet else 1
        width = (w-42)/columns
        line = QColor("#334055" if self.dark else "#e7ebf3")
        if sheet:
            p.fillRect(0, 0, w, header, QColor("#263349" if self.dark else "#edf1fa"))
            for col in range(columns):
                block(p, 42+(col+.5)*width-10, 9, 20, 10)
                p.fillRect(round(42+col*width), 0, 1, h, line)
        lengths = (.65, .42, .78, .54, .86, .32)
        for i, y in enumerate(range(header, h, 33)):
            p.fillRect(0, y, w, 1, line)
            block(p, 13, y+12, 16, 9)
            for col in range(columns):
                fraction = lengths[(i+2*col+(side if i%4 == 2 else 0)) % len(lengths)]
                block(p, 53+col*width, y+11, (width-22)*fraction, 11)
