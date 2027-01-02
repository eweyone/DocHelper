"""Виртуальные ряды страниц и ограниченный рендер снимков. В UI попадают только QImage."""
from bisect import bisect_right
from itertools import accumulate
from collections import OrderedDict
from PySide6.QtCore import (QAbstractListModel, QEvent, QMimeData, QModelIndex, QObject, QPoint, QRect,
                            QSize, Qt, QTimer, Signal)
from PySide6.QtGui import QColor, QDrag, QPainter, QPen, QPixmap, QRegion
from PySide6.QtWidgets import (QApplication, QLineEdit, QComboBox, QLabel, QAbstractItemView, QScrollArea,
                               QSizePolicy, QSpinBox, QToolTip, QWidget)

from .document_menu import FileName
from .widgets import box, button, label, row
from .result_preview import PageArea, read_page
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
            ref = self.items[i]
            if self.view.output:
                return f"Новый PDF, страница {i+1} из {len(self.items)}, {caption(ref)}"
            n = self.view.positions.get(ref)
            state = f"В PDF, позиция {n}" if n else "Пробел — добавить в PDF"
            return f"{caption(ref)}, {state}"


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


class PageStrip(QAbstractItemView):
    """Плоская модель для клавиатуры и диктора. Геометрия хранится только по группам."""
    inspect = Signal(int)
    include = Signal(int)
    includeFile = Signal(int)
    includeAll = Signal()
    transfer = Signal(bool, list, int)
    shift = Signal(int)
    remove = Signal()
    mime = "application/x-docami-page-selection"
    header = 42

    def __init__(self, renderer, output=False):
        super().__init__()
        self.renderer = renderer
        self.output = output
        self.positions = {}
        self.collapsed = set()
        self.jumps = {}
        self.press = self.marker = self.hover = None
        self.tops = [0]
        self.columns = 1
        self.height_px = 100
        self.setModel(Pages(self))
        self.setObjectName("resultStrip" if output else "inputStrip")
        self.setAccessibleName("Страницы результата" if output else "Все страницы источников")
        self.setAccessibleDescription("Enter — просмотр. " + (
            "Alt со стрелками — переместить, Delete — убрать." if output else
            "Пробел — в PDF, Ctrl+пробел — весь файл, Ctrl+A — все файлы."))
        self.setMouseTracking(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.setSelectionMode(QAbstractItemView.SingleSelection)
        self.setAcceptDrops(output)
        self.setMinimumSize(50,84)
        self.renderer.changed.connect(self.viewport().update)
        self.edge = QTimer(self,interval=45)
        self.edge.timeout.connect(self.scroll_edge)

    def sizeHint(self):
        return QSize(225, 90)

    def reset_items(self, items, current=0):
        model = self.model()
        model.beginResetModel()
        self.collapsed.clear()
        model.items = items
        model.endResetModel()
        self.updateGeometries()
        if items:
            self.setCurrentIndex(model.index(current))
            self.scrollTo(self.currentIndex())
        self.viewport().update()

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
            self.height_px = max(98, min(138, height//4))
            total = len(items)*self.height_px
        else:
            # При 900 × 590 в строку помещается три листа. При увеличении растут и миниатюры.
            self.height_px = max(142, min(210, (height-2*self.header)//2))
            self.columns = max(1, width//146)
            self.tops = [0]
            if items:
                for g,s in enumerate(items.sources):
                    rows = 0 if g in self.collapsed else (s.pages+self.columns-1)//self.columns
                    self.tops.append(self.tops[-1]+self.header+rows*self.height_px)
            total = self.tops[-1]
        bar = self.verticalScrollBar()
        bar.setPageStep(height)
        bar.setSingleStep(self.height_px//3)
        bar.setRange(0, max(0,total-height))
        self.place_jumps()
        self.viewport().update()

    def resizeEvent(self, event):
        current = self.currentIndex()
        super().resizeEvent(event)
        self.updateGeometries()
        if current.isValid() and not self.isIndexHidden(current) and self.marker is None:
            self.scrollTo(current)

    def horizontalOffset(self):
        return 0

    def verticalOffset(self):
        return self.verticalScrollBar().value()

    def scrollContentsBy(self, dx, dy):
        self.hover = None
        self.place_jumps()
        self.viewport().update()

    def isIndexHidden(self, index):
        return bool(not self.output and index.isValid() and self.model().items.group(index.row()) in self.collapsed)

    def setSelection(self, rect, flags):
        # Включение в новый PDF выполняется отдельной командой.
        pass

    def visualRegionForSelection(self, selection):
        return QRegion(self.viewport().rect())

    def visualRect(self, index):
        if not index.isValid() or self.isIndexHidden(index):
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
        if self.isIndexHidden(index):
            self.collapsed.remove(self.model().items.group(index.row()))
            self.updateGeometries()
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

    def jump(self, g, page=1):
        items = self.model().items
        index = self.model().index(items.starts[g]+page-1)
        self.setCurrentIndex(index)
        self.scrollTo(index, QAbstractItemView.PositionAtTop)
        self.setFocus()

    def place_jumps(self):
        # Только видимые заголовки длинных файлов получают поле ввода.
        if self.output:
            return
        items = self.model().items
        offset = self.verticalOffset()
        g = max(0,bisect_right(self.tops,offset)-1)
        visible = set()
        while g < len(self.tops)-1 and self.tops[g] < offset+self.viewport().height():
            rect = self.header_rect(g)
            if items.sources[g].pages > 12 and rect.top() >= 0:
                visible.add(g)
                if g not in self.jumps:
                    field = QLineEdit(self.viewport())
                    field.setAlignment(Qt.AlignCenter)
                    field.setPlaceholderText("№")
                    field.setMaxLength(7)
                    field.setAccessibleName("К странице · "+items.sources[g].path.name)
                    field.setToolTip("Введите номер страницы и нажмите Enter")
                    field.returnPressed.connect(lambda group=g: self.jump_number(group))
                    self.jumps[g] = field
                field = self.jumps[g]
                field.setGeometry(rect.width()-191,rect.y()+5,64,32)
                field.show()
            g += 1
        for g in self.jumps.keys()-visible:
            field = self.jumps.pop(g)
            field.hide()
            field.deleteLater()

    def jump_number(self, group):
        field = self.jumps[group]
        text = field.text().strip()
        n = self.model().items.sources[group].pages
        if not text.isdecimal() or not 1 <= int(text) <= n:
            field.selectAll()
            QToolTip.showText(field.mapToGlobal(QPoint(0,32)),f"Введите номер от 1 до {n}",field)
            return
        field.clear()
        self.jump(group,int(text))

    def action_rect(self, rect):
        if self.output:
            return QRect(rect.right()-44,rect.center().y()-19,38,38)
        return QRect(rect.right()-96,rect.bottom()-37,91,32)

    def mousePressEvent(self, e):
        self.press = None
        if e.button()!=Qt.LeftButton:
            return
        pos = e.position().toPoint()
        group = self.group_at(pos)
        if group is not None:
            if pos.x() >= self.viewport().width()-120:
                self.includeFile.emit(group)
            else:
                anchor = self.header_rect(group).top()
                self.collapsed.symmetric_difference_update({group})
                self.updateGeometries()
                self.verticalScrollBar().setValue(self.tops[group]-anchor)
            return
        index = self.indexAt(pos)
        if not index.isValid():
            return
        self.setFocus()
        self.press = pos,index.row()
        e.accept()

    def mouseReleaseEvent(self, e):
        press, self.press = self.press, None
        if not press or e.button()!=Qt.LeftButton:
            return
        pos = e.position().toPoint()
        index = self.indexAt(pos)
        if index.row()!=press[1]:
            return
        action = self.action_rect(self.visualRect(index))
        self.setCurrentIndex(index)
        if action.contains(press[0]) and action.contains(pos):
            if self.output:
                self.remove.emit()
            else:
                self.include.emit(index.row())
        elif not action.contains(press[0]) and not action.contains(pos):
            self.inspect.emit(index.row())
        e.accept()

    def keyPressEvent(self, e):
        i = self.currentIndex().row()
        if i < 0:
            return super().keyPressEvent(e)
        mods, key = e.modifiers(), e.key()
        if self.isIndexHidden(self.currentIndex()) and key in (Qt.Key_Return,Qt.Key_Enter,Qt.Key_Space):
            self.scrollTo(self.currentIndex())
            return
        if key in (Qt.Key_Return,Qt.Key_Enter):
            self.inspect.emit(i)
        elif not self.output and key == Qt.Key_Space:
            if mods & Qt.ControlModifier:
                self.includeFile.emit(self.model().items.group(i))
            else:
                self.include.emit(i)
        elif not self.output and key == Qt.Key_A and mods & Qt.ControlModifier:
            self.includeAll.emit()
        elif self.output and key == Qt.Key_Delete:
            self.remove.emit()
        elif self.output and mods & Qt.AltModifier and key in (Qt.Key_Left,Qt.Key_Right,Qt.Key_Up,Qt.Key_Down):
            self.shift.emit(1 if key in (Qt.Key_Right,Qt.Key_Down) else -1)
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
        if self.action_rect(self.visualRect(self.model().index(i))).contains(point):
            return
        self.drag_rows = [i]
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
            self.moving = event.source().drag_rows[0] if event.source() is self else None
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
                QToolTip.showText(e.globalPos(),str(source.path)+"\nCtrl+пробел — добавить весь файл",self)
                return True
            index = self.indexAt(e.pos())
            if index.isValid():
                ref = self.model().items[index.row()]
                tip = str(ref[0].path)+"\nОткрыть на весь экран"
                if self.action_rect(self.visualRect(index)).contains(e.pos()):
                    tip = "Убрать из нового PDF" if self.output else (
                        "Показать в новом PDF" if ref in self.positions else "Добавить в конец нового PDF")
                QToolTip.showText(e.globalPos(),tip,self)
                return True
        return super().viewportEvent(e)

    def paintEvent(self, e):
        dark = self.window().property("dark")
        self.accent = QColor("#95bfff" if dark else "#175da6")
        self.sub = QColor("#b9bcbf" if dark else "#565e67")
        self.paper = QColor("#252627" if dark else "white")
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
                    p.drawText(area,Qt.AlignCenter,"Здесь будут страницы нового PDF\n\nНажмите «+ В PDF» под листом\nили перетащите его сюда")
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
                    if g not in self.collapsed:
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
                position = i+1-int(self.moving is not None and self.moving<i)
                p.drawText(badge,Qt.AlignCenter,f"Место {position}")

    def paint_header(self, p, g):
        rect = self.header_rect(g)
        items = self.model().items
        s = items.sources[g]
        remaining = s.pages-sum(source is s for source,n in self.positions)
        p.fillRect(rect,self.paper)
        p.setPen(self.stroke)
        p.drawLine(rect.topLeft(),rect.topRight())
        p.drawLine(rect.bottomLeft(),rect.bottomRight())
        p.setPen(self.ink)
        mid = rect.topLeft()+QPoint(17,rect.height()//2)
        points = [(-3,-5),(2,0),(-3,5)] if g in self.collapsed else [(-5,-3),(0,2),(5,-3)]
        p.drawPolyline([mid+QPoint(x,y) for x,y in points])
        text = f"{s.pages} стр."
        left = rect.width()-(200 if s.pages>12 else 128)-p.fontMetrics().horizontalAdvance(text)
        name = p.fontMetrics().elidedText(s.path.name,Qt.ElideMiddle,max(0,left-40))
        p.drawText(rect.adjusted(32,0,0,0),Qt.AlignVCenter,name)
        p.setPen(self.sub)
        p.drawText(rect.adjusted(left,0,0,0),Qt.AlignVCenter,text)
        area = rect.adjusted(rect.width()-120,2,-3,-2)
        if self.hover and area.contains(self.hover):
            p.fillRect(area,self.tint)
        p.setPen(self.accent if remaining else self.sub)
        title = "Весь файл" if remaining==s.pages else f"Ещё {remaining}" if remaining else "В PDF"
        p.drawText(area,Qt.AlignCenter,("+ "+title) if remaining else "Все в PDF")

    def paint_page(self,p,i):
        rect = self.visualRect(self.model().index(i))
        if not self.viewport().rect().intersects(rect):
            return
        ref = self.model().items[i]
        position = self.positions.get(ref)
        current = i == self.currentIndex().row()
        hovered = self.hover is not None and rect.contains(self.hover)
        if self.output or hovered:
            p.fillRect(rect.adjusted(0,0,0,-1),self.tint if hovered else self.paper)
        area = rect.adjusted(9,7,-9,-44)
        if self.output:
            area = QRect(43,rect.y()+7,78,rect.height()-14)
        image = self.renderer.request(ref,230,self.devicePixelRatioF())
        if image:
            photo = QRect(QPoint(),image.size().scaled(area.size(),Qt.KeepAspectRatio))
            photo.moveCenter(area.center())
            p.drawImage(photo,image)
            p.setPen(self.stroke)
            p.setBrush(Qt.NoBrush)
            p.drawRect(photo)
        else:
            p.fillRect(area,self.stroke)
            if image is False:
                p.setPen(self.ink)
                p.drawText(area,Qt.AlignCenter,"Ошибка")
        if current and (self.hasFocus() or self.output):
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(self.accent,2,Qt.DashLine if self.hasFocus() else Qt.SolidLine))
            p.drawRoundedRect(rect.adjusted(2,2,-2,-2),4,4)
        action = self.action_rect(rect)
        over = self.hover and action.contains(self.hover)
        if self.output:
            p.setPen(self.accent)
            p.drawText(QRect(3,rect.y(),40,rect.height()),Qt.AlignCenter,str(i+1))
            line = QRect(131,rect.center().y()-23,rect.width()-182,22)
            p.setPen(self.ink)
            p.drawText(line,Qt.AlignVCenter,p.fontMetrics().elidedText(ref[0].path.name,Qt.ElideMiddle,line.width()))
            p.setPen(self.sub)
            p.drawText(line.translated(0,23),Qt.AlignVCenter,"Фото" if ref[0].photo else f"Стр. {ref[1]+1}")
            p.setPen(QPen(self.accent if over else self.sub,1.8))
            for sign in (-1,1):
                d = QPoint(6,sign*6)
                p.drawLine(action.center()-d,action.center()+d)
        else:
            p.setPen(self.ink)
            number = QRect(rect.x()+3,action.y(),rect.width()-101,action.height())
            text = f"Стр. {ref[1]+1}"
            if p.fontMetrics().horizontalAdvance(text)>number.width():
                text = str(ref[1]+1)
            p.drawText(number,Qt.AlignCenter,text)
            p.setPen(self.accent if over else self.tint if position else self.stroke)
            p.setBrush(self.tint if position else self.paper)
            p.drawRoundedRect(action,4,4)
            p.setPen(self.accent)
            if position:
                center = action.center()+QPoint(-35,0)
                p.setPen(QPen(self.accent,1.6))
                p.drawPolyline([center+QPoint(-4,0),center+QPoint(-1,3),center+QPoint(5,-4)])
                p.drawText(action.adjusted(14,0,0,0),Qt.AlignCenter,f"В PDF · {position}")
            else:
                p.drawText(action,Qt.AlignCenter,"+ В PDF")


class PageViewer(QWidget):
    """Перелистывание исходника или будущего результата без создания итогового файла."""
    def __init__(self, renderer, navigate, *, fullscreen=False):
        super().__init__()
        self.renderer = renderer
        self.key = None
        self.setObjectName("pageViewer")
        self.setMinimumWidth(310)
        self.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Expanding)
        body = box(self,gap=0)
        self.head = head = row(body,6)
        head.setContentsMargins(12,9,12,9)
        self.title = label(head,"","strong")
        self.name = FileName(head,"sub")
        self.name.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.area = PageArea(navigate) if fullscreen else QScrollArea()
        self.area.setAlignment(Qt.AlignCenter)
        self.area.setObjectName("pagePreview")
        self.picture = QLabel()
        self.picture.setAlignment(Qt.AlignCenter)
        self.area.setWidget(self.picture)
        body.addWidget(self.area,1)
        self.controls = controls = row(body,6 if fullscreen else 3)
        controls.setContentsMargins(3,5,3,5)
        self.prev = button(controls,"‹",lambda: navigate(-1),"link")
        self.number = None
        if fullscreen:
            self.number = QSpinBox()
            self.number.setButtonSymbols(QSpinBox.NoButtons)
            self.number.setFixedWidth(76)
            self.number.setAlignment(Qt.AlignCenter)
            self.number.setAccessibleName("Номер страницы")
            self.number.lineEdit().returnPressed.connect(lambda: navigate(self.number.value()-self.local))
            controls.addWidget(self.number)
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
            b.setFixedWidth(39 if fullscreen else 27)
        self.zoom.currentIndexChanged.connect(self.render)
        renderer.changed.connect(self.render)
        self.show_page(None)

    def step(self, delta):
        index = self.zoom.currentIndex()
        self.zoom.setCurrentIndex(max(0,min(self.zoom.count()-1,index+delta)))

    def show_page(self, ref, index=0, count=0, output=False, bottom=False):
        self.key = ref
        self.prev.setEnabled(index>0)
        self.next.setEnabled(index+1<count)
        self.local = index+1
        self.land_bottom = bottom
        if self.number:
            self.number.setRange(1,max(1,count))
            self.number.setValue(self.local)
            self.counter.setText(f"из {count}")
        else:
            self.counter.setText(f"{index+1} из {count}" if count else "")
        self.name.set_value(caption(ref) if ref else "")
        self.name.setToolTip(str(ref[0].path) if ref else "")
        self.title.setText(f"Страница {index+1} из {count}" if output else
                           "Страница из фото" if ref and ref[0].photo else "Страница источника")
        self.rendered = None
        self.picture.clear()
        self.area.verticalScrollBar().setValue(0)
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
        if self.land_bottom:
            bar = self.area.verticalScrollBar()
            bar.setValue(bar.maximum())
            self.land_bottom = False
