"""Общий просмотр табличных журналов."""
from collections import Counter
from PySide6.QtCore import Qt, QAbstractTableModel, QModelIndex
from PySide6.QtWidgets import (QTableView, QHeaderView, QDialog, QComboBox,
                               QLineEdit, QFrame, QPlainTextEdit)
from .widgets import box, row, label, button


class Rows(QAbstractTableModel):
    def __init__(self, headers, parent):
        super().__init__(parent)
        self.headers=headers
        self.visible=[]

    def rowCount(self,parent=QModelIndex()):
        return len(self.visible)

    def columnCount(self,parent=QModelIndex()):
        return len(self.headers)

    def headerData(self,index,orientation,role):
        if role==Qt.DisplayRole and orientation==Qt.Horizontal:
            return self.headers[index]

    def data(self,index,role):
        if not index.isValid():
            return
        cells,detail=self.visible[index.row()]
        if role==Qt.DisplayRole:
            return cells[index.column()]
        if role==Qt.ToolTipRole:
            return cells[index.column()][:500]


class Grid(QFrame):
    def __init__(self, layout, headers, sizes, filters):
        super().__init__()
        self.setObjectName("panel")
        layout.addWidget(self,1)
        body=box(self,pad=14)
        line=row(body)
        self.filters={}
        for column,caption in filters:
            picker=QComboBox()
            picker.setMinimumWidth(146)
            picker.setMaximumWidth(228)
            picker.currentIndexChanged.connect(self.refresh)
            self.filters[column]=(caption,picker)
            line.addWidget(picker)
        self.search=QLineEdit()
        self.search.setPlaceholderText("Поиск по таблице")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.refresh)
        line.addWidget(self.search,1)
        self.count=label(line,"","sub")
        self.table=QTableView()
        self.model=Rows(headers,self)
        self.table.setModel(self.model)
        self.table.setWordWrap(False)
        self.table.setSelectionMode(QTableView.SingleSelection)
        self.table.setSelectionBehavior(QTableView.SelectRows)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(34)
        self.table.horizontalHeader().setMinimumSectionSize(65)
        for i,width in enumerate(sizes):
            if width:
                self.table.setColumnWidth(i,width)
            else:
                self.table.horizontalHeader().setSectionResizeMode(i,QHeaderView.Stretch)
        self.table.setMinimumHeight(155)
        body.addWidget(self.table,1)
        self.detail=QPlainTextEdit()
        self.detail.setReadOnly(True)
        self.detail.setFixedHeight(120)
        body.addWidget(self.detail)
        self.table.selectionModel().currentRowChanged.connect(self.selected)
        self.load([])

    def load(self, records):
        self.records=list(records)
        for col,(caption,picker) in self.filters.items():
            picker.blockSignals(True)
            picker.clear()
            picker.addItem(caption,None)
            for value,n in Counter(r[0][col] for r in self.records).most_common():
                picker.addItem(f"{value} ({n})",value)
            picker.blockSignals(False)
        self.search.clear()
        self.refresh()

    def refresh(self):
        query=self.search.text().strip().casefold()
        filters={i:p.currentData() for i,(_,p) in self.filters.items() if p.currentData() is not None}
        self.model.beginResetModel()
        self.model.visible=[(cells,details) for cells,details in self.records
                            if all(cells[i]==v for i,v in filters.items())
                            and (not query or query in " ".join(cells).casefold())]
        self.model.endResetModel()
        n=len(self.model.visible)
        self.count.setText(f"{n} из {len(self.records)}")
        self.detail.clear()
        if n:
            self.table.selectRow(0)
        elif self.records:
            self.detail.setPlainText("Нет строк по выбранным условиям.")

    def selected(self,index):
        if index.isValid():
            self.detail.setPlainText(self.model.visible[index.row()][1])


def journal(parent, title, records):
    dialog=QDialog(parent)
    dialog.setWindowTitle(title)
    dialog.resize(1040,615)
    body=box(dialog,pad=20)
    label(body,title,"heading")
    grid=Grid(body,["Когда","Этап","Причина"],[166,210,0],[(1,"Все этапы")])
    grid.load(records)
    footer=row(body)
    label(footer,"Выберите строку, чтобы увидеть подробности." if grid.records else "Записей пока нет.","sub",True,1)
    button(footer,"Закрыть",dialog.accept)
    dialog.exec()


