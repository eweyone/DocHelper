"""Виртуальные ряды страниц и ограниченный рендер снимков. В UI попадают только QImage."""
from collections import OrderedDict
from PySide6.QtCore import (QAbstractListModel, QMimeData, QModelIndex, QObject, QPoint, QRect,
                            QSize, Qt, QTimer, Signal)
from PySide6.QtGui import QColor, QDrag, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (QApplication, QComboBox, QLabel, QListView, QScrollArea,
                               QSizePolicy, QStyledItemDelegate, QWidget)

from .document_menu import FileName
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
            return f"Страница {i+1} из {len(self.items)}, источник {caption(self.items[i])}"
        if role == Qt.CheckStateRole:
            return Qt.Checked if i in self.view.checked else Qt.Unchecked

    def flags(self, index):
        return super().flags(index) | Qt.ItemIsUserCheckable | Qt.ItemIsDragEnabled


class Tile(QStyledItemDelegate):
    def sizeHint(self, option, index):
        return self.parent().tile_size()

    def paint(self, p, option, index):
        view = self.parent()
        i = index.row()
        ref = view.model().items[i]
        dark = view.window().property("dark")
        accent = QColor("#95bfff" if dark else "#175da6")
        ink = QColor("#f1f1f1" if dark else "#202328")
        sub = QColor("#b9bcbf" if dark else "#565e67")
        checked = i in view.checked
        current = i == view.currentIndex().row()
        rect = option.rect.adjusted(6,4,-6,-5)
        image = view.renderer.request(ref, 230, view.devicePixelRatioF())
        p.save()
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        area = rect.adjusted(2,2,-2,-(45 if view.output else 24))
        if image:
            photo = QRect(QPoint(), image.size().scaled(area.size(), Qt.KeepAspectRatio))
            photo.moveCenter(area.center())
            p.drawImage(photo, image)
        else:
            p.fillRect(area,QColor("#3b3d40" if dark else "#dcdde0"))
            if image is False:
                p.setPen(ink)
                p.drawText(area,Qt.AlignCenter,"Ошибка")
        if current or checked:
            p.setPen(QPen(accent,2,Qt.SolidLine if checked or view.hasFocus() else Qt.DashLine))
            p.setBrush(Qt.NoBrush)
            frame = photo if image else area
            p.drawRoundedRect(frame.adjusted(-1,-1,1,1),3,3)
        check = QRect(rect.topLeft(),QSize(17,17))
        p.setPen(accent if checked else sub)
        p.setBrush(accent if checked else QColor("#252627" if dark else "white"))
        p.drawRoundedRect(check,3,3)
        if checked:
            p.setRenderHint(QPainter.Antialiasing)
            p.setPen(QPen(QColor("#142139" if dark else "#ffffff"),2))
            center = check.center()
            p.drawPolyline([center+QPoint(-4,0),center+QPoint(-1,3),center+QPoint(5,-4)])
        if current and view.hasFocus():
            p.fillRect(rect.x(),rect.bottom()-1,rect.width(),2,accent)
        p.setPen(accent if current or checked else ink)
        line = QRect(rect.x(), area.bottom()+3, rect.width(), 20)
        p.drawText(line,Qt.AlignCenter, f"Страница {i+1}" if view.output else str(i+1))
        if view.output:
            p.setPen(sub)
            p.drawText(line.translated(0,19), Qt.AlignCenter,
                       p.fontMetrics().elidedText(caption(ref),Qt.ElideMiddle,line.width()))
        p.restore()


class PageStrip(QListView):
    focusPage = Signal(int)
    selectionEdited = Signal()
    tooMany = Signal()
    transfer = Signal(bool, list, int)
    shift = Signal(int)
    remove = Signal()
    mime = "application/x-docami-page-selection"

    def __init__(self, renderer, output=False):
        super().__init__()
        self.renderer = renderer
        self.output = output
        self.checked = set()
        self.anchor = 0
        self.press = self.marker = None
        self.setModel(Pages(self))
        self.setObjectName("resultStrip" if output else "inputStrip")
        self.setAccessibleName("Страницы результата" if output else "Страницы источника")
        self.setItemDelegate(Tile(self))
        self.setFlow(QListView.LeftToRight)
        self.setWrapping(False)
        self.setUniformItemSizes(True)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setHorizontalScrollMode(QListView.ScrollPerPixel)
        self.setSelectionMode(QListView.SingleSelection)
        self.setAcceptDrops(output)
        self.setResizeMode(QListView.Adjust)
        self.setMinimumSize(50,84)
        self.renderer.changed.connect(self.viewport().update)
        self.selectionModel().currentChanged.connect(self.focused)
        self.edge = QTimer(self,interval=45)
        self.edge.timeout.connect(self.scroll_edge)
        self.reveal = QTimer(self,singleShot=True)
        self.reveal.timeout.connect(self.reveal_current)

    def sizeHint(self):
        return QSize(225, 90)

    def tile_size(self):
        height = max(80,self.viewport().height())
        width = min(158,max(78,int((height-25)*.72)+14))
        if self.output:
            width = max(114, min(230, max(width, self.viewport().width()//max(1,self.model().rowCount()))))
        return QSize(width,height)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.scheduleDelayedItemsLayout()
        self.reveal.start(0)

    def reveal_current(self):
        if self.currentIndex().isValid() and self.marker is None:
            self.scrollTo(self.currentIndex())

    def reset_items(self, items, current=0, checked=()):
        model = self.model()
        model.beginResetModel()
        self.checked = set(checked)
        self.anchor = max(0,current)
        model.items = items
        model.endResetModel()
        if items:
            self.setCurrentIndex(model.index(current))
            self.scrollTo(self.currentIndex())
        self.selectionEdited.emit()

    def focused(self, index):
        if index.isValid():
            self.focusPage.emit(index.row())

    def selected_rows(self):
        return sorted(self.checked) or ([self.currentIndex().row()] if self.currentIndex().isValid() else [])

    def toggle(self, i, mods):
        if mods & Qt.ShiftModifier:
            if abs(i - self.anchor) >= MAX_PAGES:
                return self.tooMany.emit()
            group = self.checked.union(range(min(i,self.anchor),max(i,self.anchor)+1))
            if len(group) > MAX_PAGES:
                return self.tooMany.emit()
            self.checked = group
        else:
            if i not in self.checked and len(self.checked) == MAX_PAGES:
                return self.tooMany.emit()
            self.checked.symmetric_difference_update([i])
            self.anchor = i
        self.viewport().update()
        self.model().dataChanged.emit(self.model().index(i), self.model().index(i), [Qt.CheckStateRole])
        self.selectionEdited.emit()

    def mousePressEvent(self, e):
        self.press = None
        index = self.indexAt(e.position().toPoint())
        if not index.isValid() or e.button()!=Qt.LeftButton:
            return
        i = index.row()
        pos = e.position().toPoint()
        corner = pos - self.visualRect(index).topLeft()
        self.setFocus()
        if self.currentIndex() == index:
            self.focused(index)
        else:
            self.setCurrentIndex(index)
        if (corner.x()<28 and corner.y()<27) or e.modifiers() & (Qt.ControlModifier|Qt.ShiftModifier):
            self.toggle(i,e.modifiers())
        else:
            self.anchor = i
            self.press = pos, i
        e.accept()

    def keyPressEvent(self, e):
        i = self.currentIndex().row()
        if i >= 0 and e.key()==Qt.Key_Space:
            self.toggle(i,e.modifiers())
        elif self.output and e.key()==Qt.Key_Delete:
            self.remove.emit()
        elif self.output and e.modifiers() & Qt.AltModifier and e.key() in (Qt.Key_Left,Qt.Key_Right):
            self.shift.emit(1 if e.key()==Qt.Key_Right else -1)
        elif e.key() in (Qt.Key_Return,Qt.Key_Enter):
            self.focused(self.currentIndex())
        elif i >= 0 and e.key() in (Qt.Key_Left,Qt.Key_Right):
            super().keyPressEvent(e)
            current = self.currentIndex().row()
            if e.modifiers() & Qt.ShiftModifier:
                self.toggle(current, e.modifiers())
            else:
                self.anchor = current
        else:
            super().keyPressEvent(e)

    def mouseMoveEvent(self, e):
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
            event.acceptProposedAction()
        else:
            event.ignore()

    def position(self, pos):
        idx = self.indexAt(pos)
        if not idx.isValid():
            return self.model().rowCount()
        return idx.row() + int(pos.x()>self.visualRect(idx).center().x())

    def dragMoveEvent(self, event):
        self.marker = event.position().toPoint()
        if not self.edge.isActive():
            self.edge.start()
        self.viewport().update()
        event.acceptProposedAction()

    def scroll_edge(self):
        if self.marker is None:
            return
        bar = self.horizontalScrollBar()
        if self.marker.x()<30:
            bar.setValue(bar.value()-18)
        elif self.marker.x()>self.viewport().width()-30:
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

    def paintEvent(self, e):
        super().paintEvent(e)
        if not self.model().rowCount() or self.marker is not None:
            with QPainter(self.viewport()) as p:
                if not self.model().rowCount():
                    dark = self.window().property("dark")
                    if self.output:
                        area = self.viewport().rect().adjusted(12,10,-12,-10)
                        p.setPen(QPen(QColor("#5c5c5c" if dark else "#bfc2c7"),1,Qt.DashLine))
                        p.setBrush(QColor("#252627" if dark else "#ffffff"))
                        p.drawRoundedRect(area,4,4)
                    p.setPen(QColor("#f1f1f1" if dark else "#202328"))
                    p.drawText(self.viewport().rect(),Qt.AlignCenter,
                               "Перетащите страницы сюда\nили нажмите «Вставить»" if self.output else "Добавьте файлы")
                if self.marker is not None:
                    i = self.position(self.marker)
                    x = self.visualRect(self.model().index(i-1)).right() if i else 3
                    x = max(3,min(x,self.viewport().width()-4))
                    p.setPen(QPen(QColor("#95bfff" if self.window().property("dark") else "#175da6"),3))
                    p.drawLine(x,6,x,self.viewport().height()-6)


class PageViewer(QWidget):
    """Перелистывание исходника или будущего результата без создания итогового файла."""
    def __init__(self, renderer, navigate):
        super().__init__()
        self.renderer = renderer
        self.key = None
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
        controls = row(body,4)
        controls.setContentsMargins(6,5,6,5)
        self.prev = button(controls,"‹",lambda: navigate(-1),"link")
        self.counter = label(controls,"","strong")
        self.next = button(controls,"›",lambda: navigate(1),"link")
        controls.addStretch()
        self.minus = button(controls,"−",lambda: self.step(-1),"link")
        self.zoom = QComboBox()
        self.zoom.setAccessibleName("Масштаб страницы")
        self.zoom.addItems(["Целиком","50 %","75 %","100 %","150 %","200 %"])
        self.zoom.setFixedWidth(105)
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
