"""Общие элементы навигации и пояснения к найденной правке."""
from collections import Counter
from html import escape

from PySide6.QtCore import Qt, QPoint, QSignalBlocker, QSize
from PySide6.QtGui import QShortcut, QKeySequence
from PySide6.QtWidgets import QApplication, QPushButton, QFrame, QPlainTextEdit, QToolTip, QSizePolicy

from .change_info import CATEGORIES, LEGEND, COLORS, CONTENT, STYLE, REVIEW, OLD, NEW
from dochelper.widgets import box, button, label, row, icon


class Toggle(QPushButton):
    def __init__(self, caption, checked=True):
        super().__init__(caption)
        self.setObjectName("compareToggle")
        self.setCursor(Qt.PointingHandCursor)
        self.setCheckable(True)
        self.setChecked(checked)
        self.setIconSize(QSize(14,14))
        self.toggled.connect(self.indicator)
        self.indicator(checked)

    def indicator(self, checked):
        self.setIcon(icon("check", "#405bd0" if checked else "transparent", 14))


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


class ChangeBar(QFrame):
    def __init__(self, page):
        super().__init__()
        self.setObjectName("changeBar")
        body = box(self, pad=8, gap=6)
        filters = row(body, 6)
        self.filters = {}
        for category in CATEGORIES:
            control = FilterButton(category)
            control.toggled.connect(page.filter_changes)
            filters.addWidget(control)
            self.filters[category] = control
        options = row(body, 6)
        options.addSpacing(3)
        for color, name in LEGEND:
            dot(options,color)
            item = label(options,name,"sub")
            if name == LEGEND[-1][1]:
                item.setToolTip("Слева — место вставки нового фрагмента. Справа — место удаления прежнего.")
            options.addSpacing(8)
        options.addStretch()
        self.highlight = Toggle("Подсветка")
        self.tips = Toggle("Подсказки")
        options.addWidget(self.highlight)
        options.addWidget(self.tips)
        self.highlight.toggled.connect(page.repaint_marks)
        self.tips.toggled.connect(lambda: QToolTip.hideText())

    def counts(self, infos):
        counts = Counter(info.category for info in infos)
        self.filters[REVIEW].setVisible(bool(counts[REVIEW]))
        for key, control in self.filters.items():
            control.set_count(key,counts[key],bool(counts[REVIEW]))

    def includes(self, info):
        return self.filters[info.category].isChecked()


class ChangeCard(QFrame):
    def __init__(self, page):
        super().__init__(page.canvas, Qt.Popup)
        self.page = page
        self.setObjectName("changeCard")
        self.setStyleSheet("#changeCard {background:white;border:1px solid #cbd4e4;border-radius:10px}")
        layout = box(self, pad=14, gap=8)
        head = row(layout)
        self.title = label(head, "", "strong", weight=1)
        button(head, "Закрыть", self.hide, "link")
        self.field = QPlainTextEdit()
        self.field.setReadOnly(True)
        self.field.setStyleSheet("border:0;background:#f5f7fb;padding:8px;font-size:14px")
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
