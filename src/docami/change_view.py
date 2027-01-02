"""Общие элементы навигации и пояснения к найденной правке."""
from collections import Counter
from html import escape

from PySide6.QtCore import QAbstractListModel, QModelIndex, Qt, QPoint, QSignalBlocker, QSize
from PySide6.QtGui import QColor, QPainter, QShortcut, QKeySequence
from PySide6.QtWidgets import (QApplication, QListView, QPushButton, QFrame, QPlainTextEdit,
                               QToolTip, QSizePolicy, QStyledItemDelegate, QStyle)
from .files import column_name

from .change_info import CATEGORIES, LEGEND, COLORS, CONTENT, STYLE, OLD, NEW
from docami.widgets import box, button, label, row


class Toggle(QPushButton):
    def __init__(self, caption, checked=True):
        super().__init__(caption)
        self.setObjectName("compareToggle")
        self.setCursor(Qt.PointingHandCursor)
        self.setCheckable(True)
        self.setChecked(checked)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)

    def sizeHint(self):
        return QSize(self.fontMetrics().horizontalAdvance(self.text()) + 54, 30)

    def paintEvent(self, event):
        dark = self.window().property("dark")
        accent = QColor("#95bfff" if dark else "#175da6")
        with QPainter(self) as p:
            p.setRenderHint(QPainter.Antialiasing)
            p.setPen(self.palette().buttonText().color())
            p.drawText(self.rect().adjusted(4, 0, -42, 0), Qt.AlignLeft | Qt.AlignVCenter, self.text())
            x, y = self.width()-36, (self.height()-18)//2
            p.setPen(Qt.NoPen)
            p.setBrush(accent if self.isChecked() else QColor("#717981"))
            p.drawRoundedRect(x, y, 32, 18, 9, 9)
            p.setBrush(QColor("#142139") if dark and self.isChecked() else Qt.white)
            p.drawEllipse(x+(16 if self.isChecked() else 2), y+2, 14, 14)
            if self.hasFocus() or self.underMouse():
                p.setPen(accent)
                p.setBrush(Qt.NoBrush)
                p.drawRoundedRect(x-2, y-2, 36, 22, 11, 11)


def dot(line, color, size=9):
    mark = label(line, "")
    mark.setFixedSize(size,size)
    mark.setStyleSheet(f"background:{color};border-radius:{size//2}px")
    return mark


class FilterButton(QPushButton):
    def __init__(self, category):
        super().__init__()
        self.setObjectName("changeFilter")
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        line = box(self, horizontal=True, gap=5)
        line.setContentsMargins(7,3,7,3)
        if category == CONTENT:
            pair = box(horizontal=True, gap=1)
            line.addLayout(pair)
            for color in (OLD,NEW):
                dot(pair,color,7)
        else:
            dot(line,COLORS[category])
        self.name = label(line,category,"filterName")
        line.addStretch()
        self.badge = label(line,"0","filterCount")
        self.badge.setAlignment(Qt.AlignCenter)
        self.badge.setFixedHeight(20)
        self.badge.setMinimumWidth(20)
        self.toggled.connect(self.update_state)
        for child in self.findChildren(QFrame):
            child.setAttribute(Qt.WA_TransparentForMouseEvents)

    def sizeHint(self):
        return QSize(self.layout().sizeHint().width()+2,34)

    def update_state(self):
        for item in (self.name,self.badge):
            item.setProperty("active",self.isChecked())
            item.style().unpolish(item)
            item.style().polish(item)
            item.updateGeometry()
            item.update()

    def set_count(self, category, count, compact):
        with QSignalBlocker(self):
            self.setChecked(bool(count))
        self.setEnabled(bool(count))
        self.layout().setContentsMargins(4 if compact else 8,3,4 if compact else 8,3)
        self.layout().setSpacing(3 if compact else 5)
        self.name.setProperty("compact",compact)
        self.badge.setText(str(count))
        self.update_state()
        self.setAccessibleName(f"{category} · {count}")
        self.setToolTip(f"{category} · {count}. Нажмите, чтобы скрыть или показать эту категорию."
                        if count else f"{category} · отличий нет")
        self.updateGeometry()


class ChangeList(QAbstractListModel):
    """Только видимые строки получают подписи. Индексы совпадают с навигацией F3."""

    def __init__(self, page, parent):
        super().__init__(parent)
        self.page = page
        self.count = 0

    def refresh(self):
        self.beginResetModel()
        self.count = len(self.page.changes)
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else self.count

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid() or role not in (Qt.DisplayRole, Qt.AccessibleTextRole):
            return None
        page = self.page
        change = page.changes[index.row()]
        if page.parallel.result:
            tab, pos = change
            sheet = page.parallel.result.sheets[tab]
            info = sheet.changes[pos]
            where = sheet.name
            if pos is not None:
                if sheet.line_numbers is None:
                    where += " · " + column_name(pos[1]+1) + str(pos[0]+1)
                else:
                    numbers = [side[pos[0]] for side in sheet.line_numbers]
                    where = "Строка " + " → ".join(str(n) for n in numbers if n is not None)
            title = info.title
            if pos is not None and info.category == CONTENT:
                cells = [side.get(pos) for side in sheet.cells]
                if all(cells) and cells[0].text != cells[1].text:
                    title = " → ".join(cell.text[:80] or "Пусто" for cell in cells)
        else:
            info = change.info
            title = info.title
            if change.areas:
                side = int(change.missing_side == 0)
                where = f"Стр. {change.areas[side][0]+1}"
            else:
                where = ""
                parts = []
                for view, (start, end) in zip(page.views, (change.left, change.right)):
                    words = view.document.words
                    if start < end and not where:
                        where = f"Стр. {words[start].page+1}"
                    parts.append(" ".join(w.text[:80] for w in words[start:min(end,start+8)]))
                if info.category == CONTENT and all(parts):
                    title = " → ".join(parts)
        context = " · ".join(filter(None, (where, info.category)))
        return context + "\n" + " ".join(title.splitlines())


class ChangeRow(QStyledItemDelegate):
    def sizeHint(self, option, index):
        return QSize(100, 58)

    def paint(self, painter, option, index):
        context, title = index.data().split("\n", 1)
        dark = option.widget.window().property("dark")
        accent = QColor("#95bfff" if dark else "#175da6")
        painter.save()
        rect = option.rect
        if option.state & QStyle.State_Selected:
            painter.fillRect(rect, QColor("#233c5e" if dark else "#e4f0ff"))
            painter.fillRect(rect.left(), rect.top(), 3, rect.height(), accent)
        elif option.state & QStyle.State_MouseOver:
            painter.fillRect(rect, QColor("#303030" if dark else "#f6f6f6"))
        if option.state & QStyle.State_HasFocus:
            painter.setPen(accent)
            painter.drawRect(rect.adjusted(0, 0, -1, -1))
        font = option.font
        for line, text in enumerate((context, title)):
            font.setPixelSize(13 if line else 12)
            font.setWeight(font.Weight.DemiBold if line else font.Weight.Normal)
            painter.setFont(font)
            painter.setPen(option.palette.text().color() if line else QColor("#b9bcbf" if dark else "#565e67"))
            area = rect.adjusted(12, 8+21*line, -10, -29+21*line)
            painter.drawText(area, Qt.AlignVCenter, painter.fontMetrics().elidedText(text, Qt.ElideRight, area.width()))
        painter.restore()


class ChangeBar(QFrame):
    def __init__(self, page):
        super().__init__()
        self.page = page
        self.setObjectName("changeBar")
        self.setFixedWidth(228)
        body = box(self, pad=8, gap=4)
        label(body, "Отличия", "heading")
        self.categories = button(body, "Категории", self.expand_filters, "categories", "down")
        self.categories.setCheckable(True)
        self.total = 0
        self.filters = {}
        for category in CATEGORIES:
            control = FilterButton(category)
            control.toggled.connect(page.filter_changes)
            body.addWidget(control)
            self.filters[category] = control
        self.list = QListView()
        self.list.setAccessibleName("Отличия в порядке сравнения")
        self.list.setObjectName("differences")
        self.list.setUniformItemSizes(True)
        self.list.setMouseTracking(True)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.setMinimumHeight(58)
        self.list.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Ignored)
        self.list.setModel(ChangeList(page, self.list))
        self.list.setItemDelegate(ChangeRow(self.list))
        self.list.selectionModel().currentChanged.connect(self.navigate)
        self.list.clicked.connect(lambda index: self.page.go_to_change(index.row()))
        body.addWidget(self.list, 1)
        self.empty = label(body, "", "sub", True, 1)
        self.legend = QFrame()
        legend = box(self.legend, gap=3)
        for color, name in LEGEND:
            line = row(legend, 6)
            dot(line, color)
            label(line, name, "sub", weight=1)
        body.addWidget(self.legend)
        self.highlight = Toggle("Подсветка")
        self.tips = Toggle("Подсказки")
        body.addWidget(self.highlight)
        body.addWidget(self.tips)
        self.highlight.toggled.connect(page.repaint_marks)
        self.tips.toggled.connect(lambda: QToolTip.hideText())

    def navigate(self, current, previous):
        if current.isValid():
            self.page.go_to_change(current.row())

    def select(self, row):
        index = self.list.model().index(row)
        with QSignalBlocker(self.list.selectionModel()):
            self.list.setCurrentIndex(index)
        if index.isValid():
            self.list.scrollTo(index)

    def refresh(self):
        self.list.model().refresh()
        count = len(self.page.changes)
        all_visible = count == self.total
        self.categories.setText(f"Все категории  ({count})" if all_visible else f"Показано {count} из {self.total}")
        self.categories.setEnabled(bool(self.total))
        self.empty.setText("Скрыто фильтрами" if self.total else "Отличий не найдено")
        self.empty.setVisible(not count)
        self.list.setVisible(bool(count))

    def expand_filters(self):
        self.legend.setVisible(self.categories.isChecked() and bool(self.total))
        for control in self.filters.values():
            control.setVisible(self.categories.isChecked() and int(control.badge.text()) > 0)

    def counts(self, infos):
        counts = Counter(info.category for info in infos)
        self.total = sum(counts.values())
        for key, control in self.filters.items():
            control.set_count(key, counts[key], False)
        self.expand_filters()

    def includes(self, info):
        return self.filters[info.category].isChecked()


class ChangeCard(QFrame):
    def __init__(self, page):
        super().__init__(page.canvas, Qt.Popup)
        self.page = page
        self.setObjectName("changeCard")

        layout = box(self, pad=14, gap=8)
        head = row(layout)
        self.title = label(head, "", "strong", weight=1)
        button(head, "Закрыть", self.hide, "link")
        self.field = QPlainTextEdit()
        self.field.setReadOnly(True)
        self.field.setObjectName("changeField")
        layout.addWidget(self.field)
        actions = row(layout)
        button(actions, "← Назад", lambda: self.step(-1))
        button(actions, "Далее →", lambda: self.step(1))
        actions.addStretch()
        button(actions, "Копировать", self.copy, "primary")
        for key, fn in (("Escape",self.hide),("F3",lambda:self.step(1)),("Shift+F3",lambda:self.step(-1))):
            shortcut = QShortcut(QKeySequence(key),self)
            shortcut.activated.connect(fn)

    def copy(self):
        QApplication.clipboard().setText(self.title.text()+"\n\n"+self.field.toPlainText())

    def step(self, delta):
        self.page.step(delta)
        self.refresh()

    def refresh(self):
        p = self.page
        info, text = p.description(p.index)
        self.title.setText(f"Изменение {p.index+1} из {len(p.changes)}   ·   {info.category}")
        self.title.setStyleSheet(f"border-left:4px solid {info.color(1)};padding-left:6px")
        self.field.setPlainText(text)

    def open_at(self, point):
        self.refresh()
        screen = QApplication.screenAt(point) or self.page.canvas.screen()
        bounds = screen.availableGeometry().adjusted(8,8,-8,-8)
        self.resize(min(510,bounds.width()),min(315,bounds.height()))
        x = max(bounds.left(),min(point.x()+10,bounds.right()-self.width()))
        y = point.y()+12 if point.y()+self.height()+12 < bounds.bottom() else point.y()-self.height()-12
        self.move(QPoint(x,max(bounds.top(), y)))
        self.show()
        self.field.setFocus()


def description(info, before, after):
    parts = [info.title]
    if info.details:
        parts.append(info.details)
    if info.category == STYLE and info.title == "Изменено оформление":
        parts.append("Содержимое совпадает.")
    parts.extend(["", "Было   ·   "+before, "Стало   ·   "+after])
    return info, "\n".join(parts)


def tooltip(page, index):
    if not page.bar.tips.isChecked() or index is None:
        return ""
    _, body = page.description(index)
    lines = body.splitlines()
    short = "\n".join(line[:115] + ("…" if len(line)>115 else "") for line in lines[:9])
    return "<div>" + escape(short).replace("\n","<br>") + "</div><br>Щелчок — подробности"
