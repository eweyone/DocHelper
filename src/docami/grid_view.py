"""Параллельный просмотр ячеек XLSX и выровненных строк TXT."""
from html import escape

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt, QSignalBlocker
from PySide6.QtGui import QColor, QFont, QPen
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QHeaderView, QLabel, QPlainTextEdit,
                               QStackedWidget, QTabBar, QTableView, QStyledItemDelegate)
from docami.files import column_name
from . import NAME
from .change_view import Toggle, description, tooltip
from docami.widgets import box, button, row


class GridModel(QAbstractTableModel):
    def __init__(self, side, parent, grid):
        super().__init__(parent)
        self.side = side
        self.grid = grid
        self.sheet = self.active = None

    def load(self, sheet):
        self.beginResetModel()
        self.sheet, self.active = sheet, None
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return self.sheet.rows if self.sheet and not parent.isValid() else 0

    def columnCount(self, parent=QModelIndex()):
        return self.sheet.columns if self.sheet and not parent.isValid() else 0

    def headerData(self, section, orientation, role):
        if role != Qt.DisplayRole or not self.sheet:
            return None
        if orientation == Qt.Horizontal:
            return column_name(section + 1)
        if self.sheet.line_numbers is None:
            return str(section + 1)
        lines = self.sheet.line_numbers[self.side]
        return str(lines[section]) if section < len(lines) and lines[section] else "·"

    def data(self, index, role):
        if not index.isValid() or not self.sheet:
            return None
        pos = index.row(), index.column()
        cell = self.sheet.cells[self.side].get(pos)
        if role == Qt.ToolTipRole:
            key = None if self.sheet.missing is not None else pos
            return tooltip(self.grid.page,self.grid.lookup.get((self.grid.tab,key)))
        if role == Qt.DisplayRole and cell:
            return cell.text.expandtabs(4)

    def focus(self, pos):
        old, self.active = self.active, pos
        for item in (old, pos):
            if item is not None:
                index = self.index(*item)
                self.dataChanged.emit(index, index, [Qt.BackgroundRole])


class GridDelegate(QStyledItemDelegate):
    def paint(self, painter, option, index):
        model = index.model()
        grid, sheet, side = model.grid, model.sheet, model.side
        pos = index.row(),index.column()
        cell = sheet.cells[side].get(pos)
        rect = option.rect
        painter.save()
        painter.setClipRect(rect)
        dark = sheet.line_numbers is not None and option.widget.window().property("dark")
        painter.fillRect(rect, QColor("#252525" if dark else "white"))
        factor = grid.tables[side].factor
        align = Qt.AlignLeft | Qt.AlignVCenter
        if sheet.line_numbers is None:
            style = cell.style if cell else sheet.layouts[side].style_at(pos)
            if style.background:
                painter.fillRect(rect,QColor(style.background))
            font = QFont(style.font)
            font.setPointSizeF(max(1,min(250,style.size*factor)))
            font.setBold(style.bold)
            font.setItalic(style.italic)
            font.setUnderline(style.underline)
            font.setStrikeOut(style.strike)
            painter.setFont(font)
            painter.setPen(QColor(style.color))
            default = Qt.AlignRight if cell and cell.numeric else Qt.AlignLeft
            align = {"left":Qt.AlignLeft,"center":Qt.AlignHCenter,"right":Qt.AlignRight,
                     "justify":Qt.AlignJustify}.get(style.horizontal,default)
            align |= {"center":Qt.AlignVCenter,"top":Qt.AlignTop}.get(style.vertical,Qt.AlignBottom)
            if style.wrap:
                align = int(align) | int(Qt.TextWordWrap)
        else:
            font = QFont("Consolas")
            font.setPixelSize(round(14*factor))
            painter.setFont(font)
            painter.setPen(QColor("#f0f0f0" if dark else "#19243b"))
        if cell:
            painter.drawText(rect.adjusted(4,0,-4,0),int(align),cell.text.expandtabs(4))
        if sheet.line_numbers is None:
            tl,tr,bl,br = rect.topLeft(),rect.topRight(),rect.bottomLeft(),rect.bottomRight()
            for edge,(start,end) in zip(style.borders,((tl,bl),(tr,br),(tl,tr),(bl,br))):
                if edge:
                    kind, color = edge
                    pen = QPen(QColor(color), {"medium":2,"thick":3,"double":3}.get(kind,1))
                    pen.setStyle({"dotted":Qt.DotLine,"dashed":Qt.DashLine}.get(kind,Qt.SolidLine))
                    painter.setPen(pen)
                    painter.drawLine(start,end)
        anchor = None if sheet.missing is not None else pos
        if grid.page.bar.highlight.isChecked() and (grid.tab,anchor) in grid.lookup:
            info = sheet.changes[anchor]
            color = QColor(info.color(side,not cell))
            if dark:
                color = color.lighter(155)
            active = model.active == pos
            outline = color.darker(110)
            outline.setAlpha(195 if active else 100)
            pen = QPen(outline, 1)
            pen.setCosmetic(True)
            painter.setPen(pen)
            color.setAlpha(58 if active else 32)
            painter.fillRect(rect,color)
            painter.drawRect(rect.adjusted(1,1,-1,-1))
        painter.restore()


class GridTable(QTableView):
    def __init__(self):
        super().__init__()
        self.factor = 1
        self.text_width = 0

    def fit_columns(self):
        if not self.model() or not self.model().sheet:
            return
        width = self.viewport().width()
        if self.model().sheet.line_numbers is not None:
            self.setColumnWidth(0, max(width, self.text_width))
        else:
            count = self.model().columnCount()
            base = max(73, width // count) if self.factor <= 1 else 112
            size = round(base * self.factor)
            self.horizontalHeader().setDefaultSectionSize(size)

    def apply_layout(self, reveal):
        model = self.model()
        layout = model.sheet.layouts[model.side]
        for row,(height,hidden) in layout.rows.items():
            if row < model.sheet.rows:
                self.setRowHidden(row, hidden and not reveal)
                self.setRowHeight(row,max(12,min(2000,round(height*4/3*self.factor))))
        for col,(width,hidden) in layout.columns.items():
            if col < model.sheet.columns:
                self.setColumnHidden(col,hidden and not reveal)
                self.setColumnWidth(col,max(16,min(3000,round((width*7+5)*self.factor))))

    def reset_layout(self):
        self.clearSpans()
        model = self.model()
        if model.sheet is None:
            return
        layout = model.sheet.layouts[model.side]
        for header, sizes in ((self.verticalHeader(),layout.rows),(self.horizontalHeader(),layout.columns)):
            for index in sizes:
                if 0 <= index < header.count():
                    header.showSection(index)
                    header.resizeSection(index, header.defaultSectionSize())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit_columns()


class ParallelView:
    def __init__(self, page, layout, panes):
        self.page = page
        self.tabs = QTabBar()
        self.tabs.setObjectName("sheets")
        self.tabs.setAccessibleName("Общий лист двух книг")
        self.tabs.setExpanding(False)
        self.tabs.setUsesScrollButtons(True)
        self.tabs.setElideMode(Qt.ElideNone)
        self.tabs.currentChanged.connect(self.switch)
        footer = row(layout,5)
        footer.addWidget(self.tabs,1)
        self.reveal = Toggle("Показать скрытые",False)
        self.reveal.toggled.connect(self.resize)
        footer.addWidget(self.reveal)
        self.tables, self.stacks = [], []
        for side in range(2):
            stack = QStackedWidget()
            panes.addWidget(stack, 1)
            table = GridTable()
            table.setMinimumSize(160, 150)
            table.setModel(GridModel(side, table, self))
            table.setItemDelegate(GridDelegate(table))
            table.setWordWrap(False)
            table.setEditTriggers(QAbstractItemView.NoEditTriggers)
            table.setSelectionMode(QAbstractItemView.NoSelection)
            for header in (table.verticalHeader(), table.horizontalHeader()):
                header.setSectionResizeMode(QHeaderView.Fixed)
                header.setSectionsClickable(False)
            table.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
            table.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
            for bar in (table.horizontalScrollBar(), table.verticalScrollBar()):
                bar.valueChanged.connect(lambda value, s=side, b=bar: self.scroll(s, b, value))
            table.selectionModel().currentChanged.connect(self.selected)
            table.clicked.connect(lambda index,t=table: self.clicked(t,index))
            table.doubleClicked.connect(self.inspect)
            stack.addWidget(table)
            missing = QLabel("В этой книге листа нет")
            missing.setObjectName("sub")
            missing.setAlignment(Qt.AlignCenter)
            stack.addWidget(missing)
            self.tables.append(table)
            self.stacks.append(stack)
        self.clear()

    def clear(self):
        self.result = None
        self.tab = -1
        self.first = []
        self.lookup = {}
        self.tabs.hide()
        self.reveal.hide()
        with QSignalBlocker(self.tabs):
            while self.tabs.count():
                self.tabs.removeTab(0)
        for table, stack in zip(self.tables, self.stacks):
            table.reset_layout()
            table.model().load(None)
            stack.hide()

    def load(self, result):
        self.result = result
        self.page.bar.counts(info for sheet in result.sheets for info in sheet.changes.values())
        with QSignalBlocker(self.tabs):
            for sheet in result.sheets:
                self.tabs.addTab(sheet.name)
        self.tabs.setVisible(result.sheets[0].line_numbers is None)
        self.page.hint.setText(result.summary + "    ·    F3 / Shift+F3 — переход")
        for stack in self.stacks:
            stack.show()
        self.filter_changes()
        # При получении фокуса Qt выбирает A1. Сохраняем выбранное отличие уровня листа.
        table = self.tables[1 if result.sheets[self.tab].missing == 0 else 0]
        with QSignalBlocker(table.selectionModel()):
            table.setFocus()

    def filter_changes(self):
        p = self.page
        self.first, self.lookup, p.changes = [], {}, []
        for i,sheet in enumerate(self.result.sheets):
            self.first.append(len(p.changes))
            for pos,info in sheet.changes.items():
                if p.bar.includes(info):
                    self.lookup[i,pos] = len(p.changes)
                    p.changes.append((i,pos))
            count = len(p.changes)-self.first[-1]
            suffix = ("  +","  −")[sheet.missing] if sheet.missing is not None else f"  ·  {count}"
            self.tabs.setTabText(i,sheet.name.replace("&","&&")+suffix)
            self.tabs.setTabToolTip(i,f"{sheet.name} · показано {count} из {len(sheet.changes)}")
        p.bar.refresh()
        p.prev.setEnabled(bool(p.changes))
        p.next.setEnabled(bool(p.changes))
        if p.changes:
            self.move(0)
        else:
            self.switch(max(0,self.tab))

    def has_changes(self, tab):
        return self.first[tab] < len(self.page.changes) and self.page.changes[self.first[tab]][0] == tab

    def switch(self, tab):
        if tab < 0 or self.result is None:
            return
        if self.has_changes(tab):
            self.move(self.first[tab])
            return
        self.display(tab)
        p = self.page
        p.bar.select(-1)
        p.index = self.first[tab] - 1
        p.counter.setText(f"Всего: {len(p.changes)}")
        sheet = self.result.sheets[tab]
        match = "Лист совпадает" if sheet.line_numbers is None else "Текст совпадает"
        p.kind.setText("XML совпадают" if sheet.name == "XML" and sheet.line_numbers else match)
        if self.result.sheets[tab].changes:
            p.kind.setText("Скрыто фильтрами")
        p.kind.setToolTip("")
        for label in p.details:
            label.hide()

    def display(self, tab):
        self.tab = tab
        with QSignalBlocker(self.tabs):
            self.tabs.setCurrentIndex(tab)
        sheet = self.result.sheets[tab]
        self.page.syncing = True
        for side, (stack, table) in enumerate(zip(self.stacks, self.tables)):
            stack.setCurrentIndex(int(sheet.missing == side))
            table.reset_layout()
            table.model().load(sheet)
            for (r,c),(h,w) in sheet.layouts[side].spans.items():
                if h>1 or w>1:
                    table.setSpan(r,c,h,w)
            table.horizontalHeader().setVisible(sheet.line_numbers is None)
            table.verticalHeader().setFixedWidth(max(42, 18 + len(str(sheet.rows)) * 10))
            table.scrollToTop()
            table.horizontalScrollBar().setValue(0)
        self.reveal.setVisible(any(hidden for layout in sheet.layouts for group in (layout.rows,layout.columns)
                                   for _,hidden in group.values()))
        self.page.syncing = False
        self.resize()

    def resize(self):
        if not self.result or self.tab<0:
            return
        sheet = self.result.sheets[self.tab]
        factor = self.page.scale.currentData()
        text_width = 0
        if sheet.line_numbers is not None:
            text_width = max((len(cell.text.expandtabs(4)) for cells in sheet.cells
                              for cell in cells.values()), default=0)
        for table in self.tables:
            table.factor = factor
            size = round(14 * factor)
            table.text_width = min(500000, (text_width + 1) * size)
            table.setStyleSheet(f"QTableView {{font-size:{size}px; padding:0}}")
            table.verticalHeader().setDefaultSectionSize(round(33 * factor))
            table.fit_columns()
            table.apply_layout(self.reveal.isChecked())
        if self.tables[0].model().active is not None:
            self.focus(self.tables[0].model().active)

    @staticmethod
    def sheet_caption(sheet, side):
        if sheet.visibility:
            return f"{sheet.name} · {sheet.visibility[side]}"
        return "Листа нет" if side == sheet.missing else sheet.name

    def move(self, index):
        p = self.page
        tab, pos = p.changes[index]
        if tab != self.tab:
            self.display(tab)
        p.index = index
        p.bar.select(index)
        p.counter.setText(f"{index+1} из {len(p.changes)}")
        sheet = self.result.sheets[tab]
        kind, details, _ = sheet.changes[pos]
        p.kind.setText(kind)
        p.kind.setToolTip("<div>" + escape(details or kind).replace("\n", "<br>") + "</div>")
        if pos is None:
            for side, label in enumerate(p.details):
                self.tables[side].model().focus(None)
                caption = self.sheet_caption(sheet, side)
                label.setText(caption)
                label.setToolTip(caption)
                label.show()
        else:
            self.focus(pos)

    def step(self, delta):
        if not self.page.changes:
            return
        sheet = self.result.sheets[self.tab]
        if not self.has_changes(self.tab):
            index = self.first[self.tab] - int(delta < 0)
        else:
            index = self.page.index + delta
        self.move(index % len(self.page.changes))

    def focus(self, pos):
        self.page.syncing = True
        for table, label in zip(self.tables, self.page.details):
            model = table.model()
            model.focus(pos)
            index = model.index(*pos)
            table.setCurrentIndex(index)
            table.scrollTo(index, QAbstractItemView.EnsureVisible)
            caption = self.describe(model, pos)
            number = self.lookup.get((self.tab,pos))
            label.setToolTip(tooltip(self.page,number))
            label.setText(label.fontMetrics().elidedText(caption, Qt.ElideRight, max(140, table.width()-32)))
            label.show()
        self.page.syncing = False

    def describe(self, model, pos):
        sheet = model.sheet
        if sheet.missing == model.side:
            return "Листа нет"
        cell = sheet.cells[model.side].get(pos)
        if sheet.line_numbers is not None:
            if not cell:
                return "Нет строки"
            number = sheet.line_numbers[model.side][pos[0]]
            return f"Строка {number}   ·   " + (cell.text or "Пустая строка")
        ref = column_name(pos[1]+1) + str(pos[0]+1)
        value = cell.text if cell else "Пусто"
        if cell and cell.raw and cell.text != cell.raw:
            value += "   ·   Исходное значение " + cell.raw
        if cell and cell.formula:
            value += "   ·   " + cell.formula
        return f"{ref}   ·   {value}"

    def selected(self, current, previous):
        if not current.isValid() or self.page.syncing or not self.result:
            return
        pos = current.row(), current.column()
        index = self.lookup.get((self.tab, pos))
        if index is not None:
            self.move(index)
        else:
            self.page.bar.select(-1)
            self.focus(pos)
            if self.result.sheets[self.tab].changes:
                self.page.kind.setText("Просмотр")
                self.page.kind.setToolTip("")

    def description(self, index):
        tab,pos = self.page.changes[index]
        sheet = self.result.sheets[tab]
        info = sheet.changes[pos]
        if pos is None:
            return description(info, *(self.sheet_caption(sheet, side) for side in range(2)))
        return description(info,*(sheet.name+" · "+self.describe(table.model(),pos) for table in self.tables))

    def clicked(self, table, index):
        pos = index.row(),index.column()
        if self.result.sheets[self.tab].missing is not None:
            pos = None
        number = self.lookup.get((self.tab,pos))
        if number is not None:
            point = table.viewport().mapToGlobal(table.visualRect(index).center())
            self.page.inspect(number,point)

    def inspect(self, index):
        pos = index.row(), index.column()
        sheet = self.result.sheets[self.tab]
        dialog = QDialog(self.page.window)
        dialog.setWindowTitle(NAME + " · " + sheet.name)
        dialog.resize(720, 340)
        layout = box(dialog, pad=18)
        fields = row(layout)
        for side, table in enumerate(self.tables):
            pane = QPlainTextEdit()
            pane.setReadOnly(True)
            pane.setPlainText(("Было" if side == 0 else "Стало") + "\n\n" + self.describe(table.model(), pos))
            fields.addWidget(pane)
        if pos in sheet.changes and sheet.changes[pos][1]:
            detail = QPlainTextEdit()
            detail.setReadOnly(True)
            detail.setPlainText(sheet.changes[pos][1])
            layout.addWidget(detail)
        button(layout, "Закрыть", dialog.accept)
        dialog.exec()
        dialog.deleteLater()

    def scroll(self, side, bar, value):
        if self.page.syncing or not self.page.sync.isChecked():
            return
        other = self.tables[1-side]
        target = other.verticalScrollBar() if bar.orientation() == Qt.Vertical else other.horizontalScrollBar()
        self.page.syncing = True
        target.setValue(value)
        self.page.syncing = False
