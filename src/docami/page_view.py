"""Постраничный просмотр и привязка подсветки к координатам документа."""
from functools import lru_cache
from itertools import zip_longest

from PySide6.QtCore import Qt, QPointF, QRectF, QEvent
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QTransform
from PySide6.QtWidgets import QGraphicsScene, QGraphicsView, QToolTip

from .change_info import BLUE, STRUCTURE
from .change_view import tooltip


def page_layout(sizes, other=()):
    """Высоты в долях ширины панели. В паре обе страницы начинаются на одной линии."""
    width = max(w for w, h in sizes)
    other_width = max((w for w, h in other), default=width)
    pages, slots = [], []
    y = 0
    for own, peer in zip_longest(sizes, other, fillvalue=(0, 0)):
        height = max(own[1], peer[1]*width/other_width)
        slots.append(QRectF(0, y, width, height))
        if own[0]:
            pages.append(QRectF(0, y, *own))
        y += height + width*0.025
    return pages, slots


class Preview(QGraphicsView):
    def __init__(self, side, owner):
        super().__init__()
        self.setScene(QGraphicsScene(self))
        self.setAlignment(Qt.AlignHCenter | Qt.AlignTop)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOn)
        self.setViewportUpdateMode(QGraphicsView.FullViewportUpdate)
        self.setObjectName("preview")
        self.setMinimumSize(180, 160)
        self.owner = owner
        self.side = side
        self.zoom = 1
        self.image = lru_cache(maxsize=3)(self.decode)
        self.clear()

    def clear(self):
        self.image.cache_clear()
        self.document = None
        self.changes = []
        self.pages = []
        self.slots = []
        self.marks = []
        self.targets = []
        self.active = -1
        self.setSceneRect(0,0,1,1)
        self.viewport().update()

    def decode(self, page, width):
        image = QImage.fromData(self.document.pages[page])
        return image.scaledToWidth(width, Qt.SmoothTransformation) if width < image.width() else image

    def load(self, doc, changes, peer):
        self.clear()
        self.document = doc
        self.arrange(peer, changes)

    def arrange(self, peer, changes):
        sizes = peer.sizes if self.owner.sync.isChecked() else ()
        self.pages, self.slots = page_layout(self.document.sizes, sizes)
        self.setSceneRect(0, 0, self.slots[-1].width(), self.slots[-1].bottom())
        self.set_marks(changes)

    def set_marks(self, changes):
        self.changes = changes
        self.targets = []
        self.marks = [[] for _ in self.pages]
        self.active = -1
        for index, change in enumerate(changes):
            if change.areas or not self.document.words:
                page, area = change.areas[self.side] if change.areas else (0, self.pages[0])
                if change.missing_side==self.side and change.info.category==STRUCTURE:
                    area = QRectF(8,area.height()-10,area.width()-16,6)
                self.mark(index, page, area, False)
                continue
            doc = self.document
            start, end = (change.left, change.right)[self.side]
            # Пустая сторона вставки или удаления указывает на границу соседнего слова.
            if start == end:
                word = doc.words[min(start,len(doc.words)-1)]
                x = word.rect.left()-6 if start < len(doc.words) else word.rect.right()+3
                area = QRectF(x, word.rect.top()-5, 4, word.rect.height()+10)
                self.mark(index, word.page, area, True)
            else:
                for word in doc.words[start:end]:
                    self.mark(index, word.page, word.rect.adjusted(-2,-5,2,5), False)
        self.rescale()
        self.verticalScrollBar().setValue(0)

    def mark(self, index, page, area, caret):
        rect = area.translated(0, self.pages[page].top())
        if index == len(self.targets):
            self.targets.append(rect.center())
        elif self.marks[page]:
            last, previous, _ = self.marks[page][-1]
            gap = rect.left() - previous.right()
            if (last == index and abs(gap) < rect.height() and
                    abs(previous.center().y() - rect.center().y()) < rect.height()/2):
                self.marks[page][-1] = (index, previous.united(rect), False)
                return
        self.marks[page].append((index, rect, caret))

    def hit(self, point):
        pos = self.mapToScene(point)
        if self.owner.bar.highlight.isChecked():
            for n,page in enumerate(self.pages):
                local = pos - self.page_offset(n)
                if page.contains(local):
                    hits = [(rect.width()*rect.height(),index) for index,rect,_ in self.marks[n]
                            if rect.adjusted(-2,-2,2,2).contains(local)]
                    if hits:
                        return min(hits)[1]

    def viewportEvent(self, event):
        if event.type() == QEvent.ToolTip:
            tip = tooltip(self.owner, self.hit(event.pos()))
            if tip:
                QToolTip.showText(event.globalPos(), tip, self.viewport())
            else:
                QToolTip.hideText()
            return True
        return super().viewportEvent(event)

    def mousePressEvent(self, event):
        if event.button()==Qt.LeftButton:
            index = self.hit(event.position().toPoint())
            if index is not None:
                self.owner.inspect(index,event.globalPosition().toPoint())
                event.accept()
                return
        super().mousePressEvent(event)

    def focus_change(self, index):
        self.active = index
        if index >= 0:
            self.centerOn(self.targets[index])
        self.viewport().update()

    def rescale(self):
        if self.document:
            width = min(view.viewport().width() for view in self.owner.views)
            scale = width * self.zoom / self.sceneRect().width()
            self.setTransform(QTransform.fromScale(scale, scale))
            self.focus_change(self.active)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.document:
            self.owner.queue_rescale()

    def page_offset(self, n):
        # Удерживаем нижний край короткой страницы до конца парной страницы.
        page = self.pages[n]
        scale = self.transform().m22()
        top = self.verticalScrollBar().value()/scale
        visible = (self.viewport().height()-28)/scale
        travel = self.slots[n].height()-page.height()-28/scale
        shift = top - page.top() + min(0, visible-page.height())
        return QPointF(0, max(0, min(shift, travel)))

    def draw_note(self, painter, slot, top, caption):
        painter.save()
        painter.resetTransform()
        y = self.mapFromScene(0, top).y()
        end = self.mapFromScene(slot.bottomLeft()).y()
        if end-max(y, 0) >= 27:
            painter.setPen(QColor("#d0d0d0" if self.window().property("dark") else "#44536e"))
            painter.drawText(0, max(y, 0), self.viewport().width(), 27, Qt.AlignCenter, caption)
        painter.restore()

    def drawBackground(self, painter, region):
        painter.fillRect(region, QColor("#303030" if self.window().property("dark") else "#e4e9f2"))
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        for n, slot in enumerate(self.slots):
            if not slot.intersects(region):
                continue
            if n >= len(self.pages):
                self.draw_note(painter, slot, slot.top(), f"В документе нет страницы {n+1}")
                continue
            page = self.pages[n]
            offset = self.page_offset(n)
            if slot.height() > page.height()+1:
                other = "Слева" if self.side else "Справа"
                self.draw_note(painter, slot, page.bottom()+offset.y(),
                               f"Конец стр. {n+1}  ·  {other} лист длиннее")
            painter.save()
            painter.translate(offset)
            width = max(1, round(page.width()*self.transform().m11()*self.devicePixelRatioF()))
            painter.drawImage(page, self.image(n, width))
            if self.owner.bar.highlight.isChecked():
                self.draw_marks(painter, n, page)
            painter.restore()

    def draw_marks(self, painter, n, page):
        bands = {}
        for index, rect, caret in self.marks[n]:
            active = index == self.active
            change = self.changes[index]
            if change.captions:
                # Несколько вариантов колонтитула могут занимать одно и то же поле.
                key = rect.getRect()
                if key not in bands or active:
                    bands[key] = (rect, change.captions[self.side])
            missing = change.missing_side == self.side
            color = QColor(BLUE if missing else change.info.color(self.side, caret))
            outline = color.darker(110)
            outline.setAlpha(190 if active else 96)
            pen = QPen(outline, 1)
            if missing:
                pen.setStyle(Qt.DashLine)
            pen.setCosmetic(True)
            painter.setPen(pen)
            if not change.areas or rect.width()*rect.height() < page.width()*page.height()*0.10:
                color.setAlpha(210 if caret else 24 if change.areas else 62 if active else 36)
                painter.fillRect(rect, color)
            if not caret:
                # На мелком тексте рамка съедает верх и низ букв.
                if not change.areas and rect.height()*self.transform().m22() < 14:
                    if active:
                        painter.drawLine(rect.bottomLeft(), rect.bottomRight())
                else:
                    painter.drawRect(rect)
        for rect, caption in bands.values():
            painter.save()
            painter.setPen(QColor("#303030"))
            font = painter.font()
            font.setPixelSize(max(1, round(min(rect.height()*.64, 13/self.transform().m22()))))
            painter.setFont(font)
            text = " ".join(caption.split())
            text = painter.fontMetrics().elidedText(text, Qt.ElideRight, int(rect.width()*.94))
            painter.drawText(rect, Qt.AlignCenter, text)
            painter.restore()
