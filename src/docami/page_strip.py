"""Виртуальные ряды страниц и ограниченный рендер снимков. В UI попадают только QImage."""
from bisect import bisect_right
from itertools import accumulate
from collections import OrderedDict
from PySide6.QtCore import (QAbstractListModel, QEvent, QMimeData, QModelIndex, QObject, QPoint, QRect,
                            QSize, Qt, QTimer, Signal)
from PySide6.QtGui import QColor, QDrag, QPainter, QPen, QPixmap, QRegion
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QLabel, QAbstractItemView, QScrollArea,
                               QSizePolicy, QStyle, QStyleOptionButton, QToolTip, QWidget)

from .document_menu import FileName, file_icon
from .widgets import box, button, label, row
from .result_preview import read_page
from .pdf_operations import MAX_PAGES
from .shell import Job


class Renderer(QObject):
    changed = Signal()
    idle = Signal()
    budget = 32 * 1024**2

    def __init__(self, parent):
        super().__init__(parent)
        self.job = None
        self.pending = OrderedDict()
        self.cache = OrderedDict()
        self.used = self.epoch = 0
        self.deferred = []
        self.stopping = False

    def reset(self, cleanup=None):
        self.epoch += 1
        self.pending.clear()
        self.cache.clear()
        self.used = 0
        if cleanup:
            if self.job:
                self.deferred.append(cleanup)
            else:
                cleanup()

    def request(self, ref, side, dpr, priority=False):
        if self.stopping:
            return None
        key = (*ref, side, dpr)
        if key in self.cache:
            self.cache.move_to_end(key)
            return self.cache[key]
        if self.job and self.running == (self.epoch, key):
            return None
        if priority:
            # При быстром листании нужен только последний крупный кадр.
            for old in list(self.pending):
                if self.pending[old]:
                    del self.pending[old]
        if len(self.pending) < 24 or priority:
            self.pending[key] = priority
            if priority:
                self.pending.move_to_end(key, last=False)
        self.advance()
        return None

    def advance(self):
        if self.job or not self.pending:
            return
        key, _ = self.pending.popitem(last=False)
        source, n, size, dpr = key
        self.running = self.epoch, key
        self.job = Job(lambda: read_page(source.copy, n, max_side=min(2200, int(size*dpr))).content)
        self.job.finished.connect(self.finished)
        self.job.start()

    def finished(self):
        job, self.job = self.job, None
        epoch, key = self.running
        for cleanup in self.deferred:
            cleanup()
        self.deferred.clear()
        if epoch == self.epoch:
            img = False if job.error else job.value
            amount = img.sizeInBytes() if img else 0
            while self.cache and (self.used+amount > self.budget or len(self.cache) >= 192):
                old = self.cache.popitem(last=False)[1]
                if old:
                    self.used -= old.sizeInBytes()
            self.cache[key] = img
            self.used += amount
            self.changed.emit()
        job.deleteLater()
        self.advance()
        if not self.job:
            self.idle.emit()


def caption(ref):
    source, n = ref
    return source.path.name if source.photo else f"{source.path.name} · стр. {n+1}"


class Pages(QAbstractListModel):
    def __init__(self, view):
        super().__init__(view)
        self.view = view
        self.items = ()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.items)

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return
        i = index.row()
        if role in (Qt.DisplayRole, Qt.AccessibleTextRole, Qt.ToolTipRole):
            state = "отмечена" if i in self.view.checked else "не отмечена"
            return f"Страница {i+1} из {len(self.items)}, источник {caption(self.items[i])}, {state}"
        if role == Qt.CheckStateRole:
            return Qt.Checked if i in self.view.checked else Qt.Unchecked

    def flags(self, index):
        return super().flags(index) | Qt.ItemIsUserCheckable | Qt.ItemIsDragEnabled


class SourcePages:
    """Снимки добавляются только в конец. Номера в модели стабильны до очистки сеанса."""

    def __init__(self, sources):
        self.sources = tuple(sources)
        self.starts = list(accumulate((s.pages for s in sources), initial=0))

    def __len__(self):
        return self.starts[-1]

    def group(self, i):
        return bisect_right(self.starts, i)-1

    def __getitem__(self, i):
        if not 0 <= i < len(self):
            raise IndexError(i)
        group = self.group(i)
        return self.sources[group], i-self.starts[group]


def check_colors(dark):
    return (QColor("#95bfff" if dark else "#175da6"),
            QColor("#b9bcbf" if dark else "#565e67"),
            QColor("#252627" if dark else "white"))


def paint_check(p, pos, checked, colors, partial=False):
    accent, sub, paper = colors
    check = QRect(pos,QSize(20,20))
    p.setPen(QPen(accent if checked else sub,1.4))
    p.setBrush(accent if checked else paper)
    p.drawRoundedRect(check,4,4)
    if checked:
        p.setPen(QPen(paper,2))
        center = check.center()
        if partial:
            p.drawLine(center+QPoint(-5,0),center+QPoint(6,0))
        else:
            p.drawPolyline([center+QPoint(-5,0),center+QPoint(-1,4),center+QPoint(6,-4)])


class AllPagesCheck(QCheckBox):
    """Те же три состояния, что у группы, с клавиатурой и доступностью QCheckBox."""

    def hitButton(self, pos):
        return self.rect().contains(pos)

    def paintEvent(self, event):
        super().paintEvent(event)
        option = QStyleOptionButton()
        self.initStyleOption(option)
        area = self.style().subElementRect(QStyle.SE_CheckBoxIndicator,option,self)
        with QPainter(self) as p:
            p.setRenderHint(QPainter.Antialiasing)
            if not self.isEnabled():
                p.setOpacity(.55)
            colors = check_colors(self.window().property("dark"))
            paint_check(p,area.topLeft(),self.isChecked(),colors,self.checkState()==Qt.PartiallyChecked)
            if self.hasFocus():
                p.fillRect(0,self.height()-2,self.width(),2,colors[0])


class PageStrip(QAbstractItemView):
    """Плоская модель для клавиатуры и диктора. Геометрия хранится только по группам."""
    focusPage = Signal(int)
    selectionEdited = Signal()
    tooMany = Signal()
    transfer = Signal(bool, list, int)
    shift = Signal(int)
    remove = Signal()
    mime = "application/x-docami-page-selection"
    header = 29

    def __init__(self, renderer, output=False):
        super().__init__()
        self.renderer = renderer
        self.output = output
        self.previewing = False
        self.checked = set()
        self.anchor = 0
        self.press = self.marker = self.hover = None
        self.tops = [0]
        self.columns = 1
        self.height_px = 100
        self.setModel(Pages(self))
        self.setObjectName("resultStrip" if output else "inputStrip")
        self.setAccessibleName("Страницы результата" if output else "Все страницы источников")
        self.setAccessibleDescription("Стрелки для просмотра, пробел для отметки, Shift для диапазона." +
                                      ("" if output else " Ctrl+пробел — весь файл, Ctrl+A — все файлы."))
        self.setMouseTracking(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.setSelectionMode(QAbstractItemView.SingleSelection)
        self.setAcceptDrops(output)
        self.setMinimumSize(50,84)
        self.renderer.changed.connect(self.viewport().update)
        self.selectionModel().currentChanged.connect(self.focused)
        self.edge = QTimer(self,interval=45)
        self.edge.timeout.connect(self.scroll_edge)

    def sizeHint(self):
        return QSize(225, 90)

    def reset_items(self, items, current=0, checked=()):
        model = self.model()
        model.beginResetModel()
        self.checked = set(checked)
        self.anchor = max(0,current)
        model.items = items
        model.endResetModel()
        self.updateGeometries()
        if items:
            self.setCurrentIndex(model.index(current))
            self.scrollTo(self.currentIndex())
        self.selectionEdited.emit()

    def append_sources(self, sources):
        model = self.model()
        items = SourcePages(sources)
        model.beginInsertRows(QModelIndex(), model.rowCount(), len(items)-1)
        model.items = items
        model.endInsertRows()
        self.updateGeometries()
        if not self.currentIndex().isValid():
            self.setCurrentIndex(model.index(0))
        self.viewport().update()

    def updateGeometries(self):
        if self.model() is None:
            return
        width, height = self.viewport().width(), self.viewport().height()
        items = self.model().items
        if self.output:
            self.height_px = max(96, min(180, height//3))
            total = len(items)*self.height_px
        else:
            # При 900 × 590 в строку помещается три листа. При увеличении растут и миниатюры.
            self.height_px = max(84, min(166, (height-3*self.header)//3))
            self.columns = max(1, width//max(92, int(self.height_px*.70)))
            self.tops = [0]
            if items:
                for s in items.sources:
                    rows = (s.pages+self.columns-1)//self.columns
                    self.tops.append(self.tops[-1]+self.header+rows*self.height_px)
            total = self.tops[-1]
        bar = self.verticalScrollBar()
        bar.setPageStep(height)
        bar.setSingleStep(self.height_px//3)
        bar.setRange(0, max(0,total-height))
        self.viewport().update()

    def resizeEvent(self, event):
        current = self.currentIndex()
        super().resizeEvent(event)
        self.updateGeometries()
        if current.isValid() and self.marker is None:
            self.scrollTo(current)

    def horizontalOffset(self):
        return 0

    def verticalOffset(self):
        return self.verticalScrollBar().value()

    def scrollContentsBy(self, dx, dy):
        self.hover = None
        self.viewport().update()

    def isIndexHidden(self, index):
        return False

    def setSelection(self, rect, flags):
        # Выбор для добавления и фокус просмотра независимы.
        pass

    def visualRegionForSelection(self, selection):
        return QRegion(self.viewport().rect())

    def visualRect(self, index):
        if not index.isValid():
            return QRect()
        i = index.row()
        width = self.viewport().width()
        offset = self.verticalOffset()
        if self.output:
            return QRect(0,i*self.height_px-offset,width,self.height_px)
        items = self.model().items
        group = items.group(i)
        r,c = divmod(i-items.starts[group],self.columns)
        y = self.tops[group]+self.header+r*self.height_px-offset
        left = c*width//self.columns
        right = (c+1)*width//self.columns
        return QRect(left,y,right-left,self.height_px)

    def header_rect(self, group):
        y = min(max(0,self.tops[group]-self.verticalOffset()),
                self.tops[group+1]-self.verticalOffset()-self.header)
        return QRect(0,y,self.viewport().width(),self.header)

    def group_at(self, pos):
        if self.output:
            return None
        group = bisect_right(self.tops,pos.y()+self.verticalOffset())-1
        if 0 <= group < len(self.tops)-1 and self.header_rect(group).contains(pos):
            return group
        return None

    def indexAt(self, pos):
        y = pos.y()+self.verticalOffset()
        if self.output:
            return self.model().index(y//self.height_px)
        g = bisect_right(self.tops,y)-1
        if not 0 <= g < len(self.tops)-1 or self.group_at(pos) is not None:
            return QModelIndex()
        items = self.model().items
        r = (y-self.tops[g]-self.header)//self.height_px
        # Обратное отображение границ visualRect, включая первый пиксель каждой ячейки.
        c = ((pos.x()+1)*self.columns-1)//max(1,self.viewport().width())
        i = items.starts[g]+r*self.columns+c
        if i < items.starts[g+1]:
            return self.model().index(i)
        return QModelIndex()

    def scrollTo(self, index, hint=QAbstractItemView.EnsureVisible):
        if not index.isValid():
            return
        rect = self.visualRect(index)
        bar = self.verticalScrollBar()
        top = 0 if self.output else self.header
        if rect.top() < top or hint == QAbstractItemView.PositionAtTop:
            bar.setValue(bar.value()+rect.top()-top)
        elif rect.bottom() >= self.viewport().height():
            bar.setValue(bar.value()+rect.bottom()-self.viewport().height()+1)

    def moveCursor(self, action, modifiers):
        i = self.currentIndex().row()
        if i < 0:
            return self.model().index(0)
        end = self.model().rowCount()-1
        jump = max(1,self.viewport().height()//self.height_px)*self.columns
        cursor = QAbstractItemView.CursorAction
        if not self.output and action in (cursor.MoveUp,cursor.MoveDown):
            items = self.model().items
            group = items.group(i)
            first,last = items.starts[group:group+2]
            row,col = divmod(i-first,self.columns)
            if action == cursor.MoveUp:
                if row:
                    return self.model().index(i-self.columns)
                if group == 0:
                    return self.currentIndex()
                last = first
                first = items.starts[group-1]
                row = (last-first-1)//self.columns
            elif first+(row+1)*self.columns < last:
                row += 1
            elif last <= end:
                first,last = items.starts[group+1:group+3]
                row = 0
            else:
                return self.currentIndex()
            return self.model().index(min(last-1,first+row*self.columns+col))
        changes = {cursor.MoveLeft:-1, cursor.MoveRight:1, cursor.MovePrevious:-1, cursor.MoveNext:1,
                   cursor.MoveUp:-1, cursor.MoveDown:1, cursor.MovePageUp:-jump, cursor.MovePageDown:jump,
                   cursor.MoveHome:-i, cursor.MoveEnd:end-i}
        return self.model().index(max(0,min(end,i+changes.get(action,0))))

    def focused(self, index):
        if index.isValid():
            self.focusPage.emit(index.row())
            self.viewport().update()

    def focusInEvent(self, event):
        super().focusInEvent(event)
        if event.reason() in (Qt.TabFocusReason,Qt.BacktabFocusReason):
            self.focused(self.currentIndex())

    def selected_rows(self):
        if self.checked or not self.output:
            return sorted(self.checked)
        return [self.currentIndex().row()] if self.currentIndex().isValid() else []

    def set_checks(self, rows):
        if len(rows) > MAX_PAGES:
            return self.tooMany.emit()
        self.checked = set(rows)
        model = self.model()
        if model.rowCount():
            model.dataChanged.emit(model.index(0),model.index(model.rowCount()-1),
                                   [Qt.CheckStateRole,Qt.AccessibleTextRole])
        self.viewport().update()
        self.selectionEdited.emit()

    def group_check(self, g):
        items = self.model().items
        rows = range(items.starts[g],items.starts[g+1])
        if len(rows) > MAX_PAGES:
            return self.tooMany.emit()
        if self.checked.issuperset(rows):
            self.set_checks(self.checked.difference(rows))
        else:
            self.set_checks(self.checked.union(rows))

    def toggle(self, i, mods):
        if mods & Qt.ShiftModifier:
            if abs(i-self.anchor) >= MAX_PAGES:
                return self.tooMany.emit()
            self.set_checks(self.checked.union(range(min(i,self.anchor),max(i,self.anchor)+1)))
        else:
            self.anchor = i
            self.set_checks(self.checked ^ {i})

    def mousePressEvent(self, e):
        self.press = None
        if e.button()!=Qt.LeftButton:
            return
        pos = e.position().toPoint()
        group = self.group_at(pos)
        if group is not None:
            if pos.x() >= self.viewport().width()-72:
                self.group_check(group)
            return
        index = self.indexAt(pos)
        if not index.isValid():
            return
        i = index.row()
        corner = pos-self.visualRect(index).topLeft()
        self.setFocus()
        if self.currentIndex() == index:
            self.focused(index)
        else:
            self.setCurrentIndex(index)
        if (corner.x()<30 and corner.y()<34) or (self.output and e.modifiers() & (Qt.ControlModifier|Qt.ShiftModifier)):
            self.toggle(i,e.modifiers())
        else:
            self.anchor = i
            self.press = pos,i
        e.accept()

    def mouseReleaseEvent(self, e):
        self.press = None
        e.accept()

    def keyPressEvent(self, e):
        i = self.currentIndex().row()
        if i < 0:
            return
        mods = e.modifiers()
        key = e.key()
        if key == Qt.Key_Space:
            if not self.output and mods & Qt.ControlModifier:
                self.group_check(self.model().items.group(i))
            else:
                self.toggle(i,mods)
        elif key == Qt.Key_A and mods & Qt.ControlModifier:
            self.set_checks(range(self.model().rowCount()))
        elif self.output and key == Qt.Key_Delete:
            self.remove.emit()
        elif self.output and mods & Qt.AltModifier and key in (Qt.Key_Left,Qt.Key_Right,Qt.Key_Up,Qt.Key_Down):
            self.shift.emit(1 if key in (Qt.Key_Right,Qt.Key_Down) else -1)
        elif key in (Qt.Key_Return,Qt.Key_Enter):
            self.focused(self.currentIndex())
        elif key in (Qt.Key_Left,Qt.Key_Right,Qt.Key_Up,Qt.Key_Down,Qt.Key_Home,Qt.Key_End,
                     Qt.Key_PageUp,Qt.Key_PageDown):
            super().keyPressEvent(e)
            current = self.currentIndex().row()
            if mods & Qt.ShiftModifier:
                self.toggle(current,mods)
            else:
                self.anchor = current
        else:
            super().keyPressEvent(e)

    def leaveEvent(self, event):
        self.hover = None
        self.viewport().update()
        super().leaveEvent(event)

    def mouseMoveEvent(self, e):
        self.hover = e.position().toPoint()
        self.viewport().update()

        if not self.press or not e.buttons() & Qt.LeftButton:
            return
        point, i = self.press
        if (point-e.position().toPoint()).manhattanLength() < QApplication.startDragDistance():
            return
        self.press = None
        self.drag_rows = sorted(self.checked) if i in self.checked else [i]
        drag = QDrag(self)
        data = QMimeData()
        data.setData(self.mime,b"pages")
        drag.setMimeData(data)
        pix = self.viewport().grab(self.visualRect(self.model().index(i)))
        pix = pix.scaledToHeight(round(100*pix.devicePixelRatio()),Qt.SmoothTransformation)
        drag.setPixmap(pix)
        drag.setHotSpot(QPoint(round(pix.deviceIndependentSize().width()/2),40))
        drag.exec(Qt.MoveAction if self.output else Qt.CopyAction)
        drag.deleteLater()

    def dragEnterEvent(self, event):
        if self.output and event.source() in (self, self.input) and event.mimeData().hasFormat(self.mime):
            self.drag_count = len(event.source().drag_rows)
            event.acceptProposedAction()
        else:
            event.ignore()

    def position(self, pos):
        idx = self.indexAt(pos)
        if not idx.isValid():
            return self.model().rowCount()
        return idx.row() + int(pos.y()>self.visualRect(idx).center().y())

    def dragMoveEvent(self, event):
        self.marker = event.position().toPoint()
        if not self.edge.isActive():
            self.edge.start()
        self.viewport().update()
        event.acceptProposedAction()

    def scroll_edge(self):
        if self.marker is None:
            return
        bar = self.verticalScrollBar()
        if self.marker.y()<30:
            bar.setValue(bar.value()-18)
        elif self.marker.y()>self.viewport().height()-30:
            bar.setValue(bar.value()+18)
        self.viewport().update()

    def dragLeaveEvent(self, event):
        self.edge.stop()
        self.marker = None
        self.viewport().update()

    def dropEvent(self, event):
        src = event.source()
        self.dragLeaveEvent(event)
        if src in (self,self.input) and event.mimeData().hasFormat(self.mime):
            self.transfer.emit(src is self, src.drag_rows, self.position(event.position().toPoint()))
            event.acceptProposedAction()

    def viewportEvent(self, e):
        if e.type() == QEvent.ToolTip:
            g = self.group_at(e.pos())
            if g is not None:
                source = self.model().items.sources[g]
                QToolTip.showText(e.globalPos(),str(source.path)+"\nCtrl+пробел — отметить весь файл",self)
                return True
        return super().viewportEvent(e)

    def paintEvent(self, e):
        dark = self.window().property("dark")
        self.check_colors = check_colors(dark)
        self.accent, self.sub, self.paper = self.check_colors
        self.ink = QColor("#f1f1f1" if dark else "#202328")
        self.stroke = QColor("#414446" if dark else "#dcdde0")
        self.tint = QColor("#233c5e" if dark else "#e4f0ff")
        rect = self.viewport().rect()
        items = self.model().items
        offset = self.verticalOffset()
        rows = rect.height()//self.height_px+2
        with QPainter(self.viewport()) as p:
            p.setRenderHint(QPainter.SmoothPixmapTransform)
            p.setRenderHint(QPainter.Antialiasing)
            if not items:
                p.setPen(self.ink)
                if self.output:
                    area = rect.adjusted(10,10,-10,-10)
                    p.setPen(QPen(self.sub,1,Qt.DashLine))
                    p.setBrush(self.paper)
                    p.drawRoundedRect(area,4,4)
                    p.setPen(self.ink)
                    p.drawText(area,Qt.AlignCenter,"Новый PDF\n\nПеретащите страницы\nили добавьте их\nкнопкой внизу")
                else:
                    p.drawText(rect,Qt.AlignCenter,"Перетащите сюда PDF или фото\nJPG, JPEG, PNG")
            elif self.output:
                start = offset//self.height_px
                for i in range(start,min(len(items),start+rows)):
                    self.paint_page(p,i)
            else:
                g = bisect_right(self.tops,offset)-1
                while g < len(items.sources) and self.tops[g] < offset+rect.height():
                    row = max(0,(offset-self.tops[g]-self.header)//self.height_px)
                    start = items.starts[g]+row*self.columns
                    for i in range(start,min(items.starts[g+1],start+rows*self.columns)):
                        self.paint_page(p,i)
                    self.paint_header(p,g)
                    g += 1
            if self.marker is not None:
                i = self.position(self.marker)
                y = max(3,min(i*self.height_px-offset,rect.height()-4))
                p.setPen(QPen(self.accent,3))
                p.drawLine(4,y,rect.width()-4,y)
                badge = QRect(rect.right()-100, y+1 if y < 28 else y-26, 96, 25)
                p.fillRect(badge,self.accent)
                p.setPen(self.paper)
                p.drawText(badge,Qt.AlignCenter,f"Листов {self.drag_count}")

    def paint_header(self, p, g):
        rect = self.header_rect(g)
        items = self.model().items
        s = items.sources[g]
        k = sum(items.starts[g] <= i < items.starts[g+1] for i in self.checked)
        p.fillRect(rect,self.paper)
        p.setPen(self.stroke)
        p.drawLine(rect.topLeft(),rect.topRight())
        p.drawPixmap(rect.topLeft()+QPoint(10,4),file_icon(s.path.suffix.lower(),21))
        text = f"{k} из {s.pages}"
        left = rect.width()-82-p.fontMetrics().horizontalAdvance(text)
        name = p.fontMetrics().elidedText(s.path.name,Qt.ElideMiddle,max(0,left-44))
        p.setPen(self.ink)
        p.drawText(rect.adjusted(37,0,0,0),Qt.AlignVCenter,name)
        p.setPen(self.accent if k else self.sub)
        p.drawText(rect.adjusted(left,0,0,0),Qt.AlignVCenter,text)
        if self.hover and rect.contains(self.hover) and self.hover.x()>=rect.width()-72:
            p.fillRect(rect.adjusted(rect.width()-72,0,0,0),self.tint)
        paint_check(p,rect.topRight()+QPoint(-65,4),k,self.check_colors,0<k<s.pages)
        p.setPen(self.ink)
        p.drawText(rect.adjusted(rect.width()-38,0,0,0),Qt.AlignVCenter,"Все")

    def paint_page(self,p,i):
        rect = self.visualRect(self.model().index(i))
        if not self.viewport().rect().intersects(rect):
            return
        ref = self.model().items[i]
        checked = i in self.checked
        focused = i == self.currentIndex().row()
        current = focused and self.previewing
        hovered = self.hover is not None and rect.contains(self.hover)
        if self.output or checked or hovered:
            p.fillRect(rect.adjusted(2,2,-2,-2),self.tint if checked or hovered else self.paper)
        area = rect.adjusted(30,5,-7,-22)
        if self.output:
            area.setLeft(9)
            area.setWidth(min(106,int(rect.width()*.38)))
            area.setBottom(rect.bottom()-7)
        image = self.renderer.request(ref,230,self.devicePixelRatioF())
        if image:
            photo = QRect(QPoint(),image.size().scaled(area.size(),Qt.KeepAspectRatio))
            photo.moveCenter(QPoint(area.center().x() if self.output else rect.center().x(),area.center().y()))
            if photo.left() < area.left():
                photo.moveLeft(area.left())
            p.drawImage(photo,image)
        else:
            p.fillRect(area,self.stroke)
            if image is False:
                p.setPen(self.ink)
                p.drawText(area,Qt.AlignCenter,"Ошибка")
        if checked or current:
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(self.accent,2,Qt.SolidLine if checked else Qt.DashLine))
            p.drawRoundedRect(rect.adjusted(3,3,-3,-3),4,4)
        if current:
            p.fillRect(rect.x()+2,rect.y()+5,4,rect.height()-10,self.accent)
        if focused and self.hasFocus():
            p.fillRect(rect.x()+6,rect.bottom()-3,rect.width()-12,2,self.accent)
        paint_check(p,rect.topLeft()+QPoint(7,7),checked,self.check_colors)
        p.setPen(self.accent if current else self.ink)
        if self.output:
            line = QRect(area.right()+10,rect.center().y()-23,rect.width()-area.right()-17,22)
            p.drawText(line,Qt.AlignVCenter,f"Страница {i+1}")
            p.setPen(self.sub)
            p.drawText(line.translated(0,23),Qt.AlignVCenter,
                       p.fontMetrics().elidedText(caption(ref),Qt.ElideMiddle,line.width()))
        else:
            p.drawText(QRect(rect.x(),area.bottom()+1,rect.width(),17),Qt.AlignCenter,str(ref[1]+1))


class PageViewer(QWidget):
    """Перелистывание исходника или будущего результата без создания итогового файла."""
    def __init__(self, renderer, navigate):
        super().__init__()
        self.renderer = renderer
        self.key = None
        self.setObjectName("pageViewer")
        self.setMinimumWidth(310)
        self.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Expanding)
        body = box(self,gap=0)
        head = row(body,6)
        head.setContentsMargins(12,9,12,9)
        self.title = label(head,"","strong")
        self.name = FileName(head,"sub")
        self.name.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.area = QScrollArea()
        self.area.setAlignment(Qt.AlignCenter)
        self.area.setObjectName("pagePreview")
        self.picture = QLabel()
        self.picture.setAlignment(Qt.AlignCenter)
        self.area.setWidget(self.picture)
        body.addWidget(self.area,1)
        controls = row(body,3)
        controls.setContentsMargins(3,5,3,5)
        self.prev = button(controls,"‹",lambda: navigate(-1),"link")
        self.counter = label(controls,"","strong")
        self.next = button(controls,"›",lambda: navigate(1),"link")
        controls.addStretch()
        self.minus = button(controls,"−",lambda: self.step(-1),"link")
        self.zoom = QComboBox()
        self.zoom.setAccessibleName("Масштаб страницы")
        self.zoom.addItems(["Целиком","50 %","75 %","100 %","150 %","200 %"])
        self.zoom.setFixedWidth(100)
        controls.addWidget(self.zoom)
        self.plus = button(controls,"+",lambda: self.step(1),"link")
        for b,name in ((self.minus,"Уменьшить"),(self.plus,"Увеличить"),(self.prev,"Предыдущая страница"),
                       (self.next,"Следующая страница")):
            b.setAccessibleName(name)
            b.setToolTip(name)
            b.setFixedWidth(27)
        self.zoom.currentIndexChanged.connect(self.render)
        renderer.changed.connect(self.render)
        self.show_page(None)

    def step(self, delta):
        index = self.zoom.currentIndex()
        self.zoom.setCurrentIndex(max(0,min(self.zoom.count()-1,index+delta)))

    def show_page(self, ref, index=0, count=0, output=False):
        self.key = ref
        self.prev.setEnabled(index>0)
        self.next.setEnabled(index+1<count)
        self.counter.setText(f"{index+1} из {count}" if count else "")
        self.name.set_value(caption(ref) if ref else "")
        self.name.setToolTip(str(ref[0].path) if ref else "")
        self.title.setText(f"Страница {index+1} из {count}" if output else
                           "Страница из фото" if ref and ref[0].photo else "Страница источника")
        self.rendered = None
        self.picture.clear()
        self.render()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.render()

    def render(self):
        self.zoom.setEnabled(bool(self.key))
        self.minus.setEnabled(bool(self.key) and self.zoom.currentIndex()>0)
        self.plus.setEnabled(bool(self.key) and self.zoom.currentIndex()<self.zoom.count()-1)
        if not self.key:
            self.picture.setText("Здесь появится страница")
            self.picture.adjustSize()
            return
        image = self.renderer.request(self.key,1500,self.devicePixelRatioF(),True)
        if not image:
            self.picture.setText("Загрузка…" if image is None else "Не удалось открыть страницу")
            self.picture.adjustSize()
            return
        size = self.area.maximumViewportSize()-QSize(24,24)
        if size.isEmpty():
            return
        if self.zoom.currentIndex():
            # Дополнительные пиксели рендера на HiDPI повышают резкость, а не размер листа.
            side = min(1500,max(image.width(),image.height()))
            size = QSize(side,side) * (int(self.zoom.currentText().split()[0])/100)
        dpr = self.devicePixelRatioF()
        key = image.cacheKey(), size, dpr
        if key == self.rendered:
            return
        self.rendered = key
        pix = QPixmap.fromImage(image.scaled(size*dpr, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        pix.setDevicePixelRatio(dpr)
        self.picture.setPixmap(pix)
        self.picture.resize(pix.deviceIndependentSize().toSize())
