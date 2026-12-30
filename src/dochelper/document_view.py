"""Визуальное сравнение документов, таблиц и текста."""
from functools import lru_cache
from pathlib import Path

from PySide6.QtCore import Qt, QRectF, QTimer, QEvent
from PySide6.QtGui import QColor, QImage, QKeySequence, QPainter, QPen, QShortcut
from PySide6.QtWidgets import (QComboBox, QFileDialog, QGraphicsScene,
                               QGraphicsView, QSizePolicy, QToolTip)

from .change_view import ChangeBar, ChangeCard, Toggle, description, tooltip
from .change_info import BLUE, STRUCTURE
from .document_diff import compare_documents
from .document_menu import PAIRS, EXCEL, TEXT, FORMATS, file_icon, pair_title
from .grid_diff import compare_sheets, compare_lines
from .grid_view import ParallelView
from .pdf_copy import write_copy
from dochelper.widgets import Drop, box, button, icon, label, row


class Preview(QGraphicsView):
    def __init__(self, side, owner):
        super().__init__()
        self.setScene(QGraphicsScene(self))
        self.setAlignment(Qt.AlignHCenter | Qt.AlignTop)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOn)
        self.setStyleSheet("QGraphicsView { border:0; background:#e4e9f2 }")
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
        self.marks = []
        self.targets = []
        self.active = -1
        self.setSceneRect(0,0,1,1)
        self.viewport().update()

    def decode(self, page, width):
        image = QImage.fromData(self.document.pages[page])
        return image.scaledToWidth(width, Qt.SmoothTransformation) if width < image.width() else image

    def load(self, doc, changes):
        self.clear()
        self.document = doc
        y = 0
        for width, height in doc.sizes:
            self.pages.append(QRectF(0, y, width, height))
            self.marks.append([])
            y += height + 32
        self.setSceneRect(0, 0, max(p.width() for p in self.pages), y-32)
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
                if page.contains(pos):
                    hits = [(rect.width()*rect.height(),index) for index,rect,_ in self.marks[n]
                            if rect.adjusted(-2,-2,2,2).contains(pos)]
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
            scale = self.viewport().width() * self.zoom / self.sceneRect().width()
            self.resetTransform()
            self.scale(scale, scale)
            self.focus_change(self.active)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.rescale()

    def drawBackground(self, painter, region):
        painter.fillRect(region, QColor("#e4e9f2"))
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        for n, page in enumerate(self.pages):
            if not page.intersects(region):
                continue
            width = max(1, round(page.width()*self.transform().m11()*self.devicePixelRatioF()))
            painter.drawImage(page, self.image(n, width))
            if not self.owner.bar.highlight.isChecked():
                continue
            for index, rect, caret in self.marks[n]:
                active = index == self.active
                change = self.changes[index]
                missing = change.missing_side == self.side
                color = QColor(BLUE if missing else change.info.color(self.side, caret))
                pen = QPen(color.darker(115), 2 if active else 1)
                if missing:
                    pen.setStyle(Qt.DashLine)
                pen.setCosmetic(True)
                painter.setPen(pen)
                if not change.areas or rect.width()*rect.height() < page.width()*page.height()*0.10:
                    color.setAlpha(220 if caret else 24 if change.areas else 77 if active else 42)
                    painter.fillRect(rect, color)
                painter.drawRect(rect.adjusted(1,1,-1,-1))


class DocumentComparison:
    def __init__(self, window, layout):
        self.window = window
        self.paths = [None, None]
        self.views = []
        self.names = []
        self.drops = []
        self.prompts = []
        self.attachments = []
        self.pair = PAIRS[0]
        self.syncing = False
        self.canvas = layout.parentWidget()
        layout.setSpacing(6)
        heading = row(layout)
        self.back = button(heading, "Форматы", lambda: window.go(1), "link", "back")
        self.title = label(heading, pair_title(self.pair), "title", weight=1)
        self.export = button(heading, "PDF в Word", self.export_pdf, "link")
        self.export.setToolTip("Сохранить страницы PDF как изображения в новом DOCX без подсветки. Текст внутри изображений не редактируется.")
        button(heading, "Очистить", self.clear, "clearComparison")
        self.start = button(heading, "Сравнить", self.run, "primary")
        self.intro = label(layout, "Выберите две версии или перетащите сразу два файла.", "sub", True)
        self.files = files = row(layout)
        for side, title in enumerate(("Было", "Стало")):
            drop = Drop()
            self.drops.append(drop)
            files.addWidget(drop, 1)
            drop.files.connect(lambda paths, i=side: self.pick(i, paths))
            body = box(drop, pad=12, gap=6)
            prompt = box(gap=8)
            body.addLayout(prompt)
            self.prompts.append(prompt)
            prompt.addStretch()
            art = label(prompt, "")
            art.setAlignment(Qt.AlignCenter)
            title_text = ("Исходный документ", "Новая версия")[side]
            label(prompt, title_text, "heading").setAlignment(Qt.AlignCenter)
            status = label(prompt, "", "sub")
            status.setAlignment(Qt.AlignCenter)
            prompt.addStretch()
            line = row(body, 6)
            small = label(line, "")
            self.attachments.append((art,status,small))
            tag = label(line, title, "strong")
            tag.setStyleSheet("color:" + ("#117651" if side else "#ac1c32"))
            name = label(line, "", "sub", weight=1)
            name.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            self.names.append(name)
            button(line, "Обзор…", lambda i=side: self.browse(i), "link", "folder")
        self.tools = tools = row(layout, 6)
        self.prev = button(tools, "↑", lambda: self.step(-1))
        self.prev.setToolTip("Предыдущее отличие  ·  Shift+F3")
        self.counter = label(tools, "", "strong")
        self.next = button(tools, "↓", lambda: self.step(1))
        self.next.setToolTip("Следующее отличие  ·  F3 или Enter")
        self.kind = label(tools, "", "accent", weight=1)
        self.kind.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.sync = Toggle("Связать прокрутку")
        tools.addWidget(self.sync)
        self.scale = QComboBox()
        self.scale.addItems(["По ширине", "125 %", "150 %", "175 %", "200 %", "250 %"])
        self.scale.setMinimumWidth(128)
        tools.addWidget(self.scale)
        self.scale.currentIndexChanged.connect(self.rescale)
        self.bar = ChangeBar(self)
        layout.addWidget(self.bar)
        self.card = ChangeCard(self)
        self.hint = label(layout, "", "sub", True)
        details = row(layout)
        self.details = []
        for _ in range(2):
            item = label(details, "", "strong", weight=1)
            item.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            item.setStyleSheet("background:#edf1fa;color:#23345d;padding:5px 9px;border-radius:6px")
            item.setCursor(Qt.PointingHandCursor)
            item.mousePressEvent = self.inspect_caption
            self.details.append(item)
        self.panes = panes = row(layout)
        for side in range(2):
            view = Preview(side, self)
            panes.addWidget(view, 1)
            self.views.append(view)
            view.verticalScrollBar().valueChanged.connect(lambda value, i=side: self.scroll(i))
        self.parallel = ParallelView(self, layout, panes)
        for keys, delta in (("F3",1), ("Shift+F3",-1), ("Return",1), ("Shift+Return",-1),
                            ("Enter",1), ("Shift+Enter",-1), ("Ctrl+F",1)):
            shortcut = QShortcut(QKeySequence(keys), self.canvas)
            shortcut.setContext(Qt.WindowShortcut)
            shortcut.activated.connect(lambda d=delta: self.step(d))
        self.clear()

    def select_pair(self, pair):
        if pair != self.pair:
            self.pair = pair
            self.title.setText(pair_title(pair))
            self.clear()

    def expected(self, side):
        options = list(self.pair)
        other = self.paths[1-side]
        if other:
            options.remove(other.suffix.lower())
        return list(dict.fromkeys(options))

    def update_files(self):
        for side, path in enumerate(self.paths):
            art, status, small = self.attachments[side]
            drop = self.drops[side]
            drop.setProperty("attached", bool(path))
            drop.highlight(False)
            if path:
                ext = path.suffix.lower()
                art.setPixmap(file_icon(ext, 74))
                small.setPixmap(file_icon(ext, 26))
                status.setText("Файл прикреплён")
                status.setStyleSheet("color:#117651;font-weight:600")
            else:
                art.setPixmap(icon("doc", "#405bd0", 52).pixmap(52,52))
                small.clear()
                status.setText(" или ".join(ext[1:].upper() for ext in self.expected(side)))
                status.setStyleSheet("")
            self.names[side].setText(path.name if path else "Перетащите файл")
            self.names[side].setToolTip(str(path) if path else "")

    def clear(self):
        self.paths = [None, None]
        self.update_files()
        self.invalidate()

    def invalidate(self):
        self.card.hide()
        self.all_changes = []
        self.parallel.clear()
        self.show_results(False)
        self.changes = []
        self.index = -1
        self.start.setEnabled(all(self.paths))
        self.prev.setEnabled(False)
        self.next.setEnabled(False)
        self.counter.setText("0 из 0")
        self.kind.clear()
        self.kind.setToolTip("")
        note = "Сравниваются текст и доступное оформление."
        if self.pair == EXCEL:
            note = "Листы сопоставляются по имени. Проверяются данные, формулы, стили и структура листа."
        if self.pair == TEXT:
            note = "Сравнение по строкам с учётом пробелов и регистра. UTF-8, UTF-16 с BOM или Windows-1251."
        if ".docx" in self.pair:
            note += " DOCX показан упрощённо."
        if ".pdf" in self.pair:
            note += " Для сканов доступна только визуальная сверка."
        self.hint.setText(note)
        for item in self.details:
            item.clear()
            item.setToolTip("")
            item.hide()
        for view in self.views:
            view.clear()

    def show_results(self, ready):
        self.export.setVisible(ready and len(set(self.pair)) == 2)
        self.bar.setVisible(ready)
        self.intro.setVisible(not ready)
        for i in range(self.tools.count()):
            self.tools.itemAt(i).widget().setVisible(ready)
        for side, (prompt, view) in enumerate(zip(self.prompts, self.views)):
            self.attachments[side][2].setVisible(ready)
            view.setVisible(ready and self.pair not in (EXCEL, TEXT))
            for i in range(prompt.count()):
                widget = prompt.itemAt(i).widget()
                if widget:
                    widget.setVisible(not ready)
        layout = self.canvas.layout()
        layout.setStretchFactor(self.files, int(not ready))
        layout.setStretchFactor(self.panes, int(ready))

    def export_pdf(self):
        side = next(i for i,path in enumerate(self.paths) if path.suffix.lower()==".pdf")
        name = self.paths[side].stem + " — страницы.docx"
        path,_ = QFileDialog.getSaveFileName(self.window,"Страницы PDF в Word · только изображения",name,
                                               "Word (*.docx)",options=QFileDialog.DontConfirmOverwrite)
        if path:
            doc = self.views[side].document
            self.window.run("Сохраняю страницы без подсветки…", lambda: write_copy(doc,Path(path)),
                            lambda target: self.hint.setText("Сохранены изображения страниц · " + target.name))

    def browse(self, i):
        kinds = " ".join("*"+ext for ext in self.expected(i))
        path, _ = QFileDialog.getOpenFileName(self.window, "Выберите документ", "",
                                               f"Документы ({kinds})")
        if path:
            self.pick(i, [Path(path)])

    def pick(self, i, paths):
        if len(paths) == 2:
            slots = [0,1]
        elif len(paths) == 1:
            slots = [i]
        else:
            return self.window.error("Выберите один или два документа.")
        if any(p.suffix.lower() not in FORMATS or not p.is_file() for p in paths):
            return self.window.error("Проверьте файлы. Поддерживаются PDF, DOCX, XLSX и TXT. Старый DOC или XLS сначала сохраните в новом формате.")
        if len(paths) == 2:
            valid = sorted(p.suffix.lower() for p in paths) == sorted(self.pair)
        else:
            valid = paths[0].suffix.lower() in self.expected(i)
        if not valid:
            return self.window.error(f"Выбрана пара «{pair_title(self.pair)}». Проверьте форматы файлов.")
        for slot, path in zip(slots, paths):
            self.paths[slot] = path
        self.update_files()
        self.invalidate()

    def run(self):
        self.invalidate()
        if all(self.paths):
            a, b = self.paths
            if self.pair in (EXCEL, TEXT):
                compare, message = ((compare_sheets, "Сопоставляю листы и ячейки…") if self.pair == EXCEL
                                    else (compare_lines, "Сравниваю и выравниваю строки…"))
                self.window.run(message, lambda: compare(a, b), self.grid_ready)
                return
            self.window.run("Сравниваю текст и готовлю страницы…",
                            lambda: compare_documents(a,b), self.ready)

    def grid_ready(self, result):
        self.show_results(True)
        self.parallel.load(result)
        QTimer.singleShot(0, self.rescale)

    def ready(self, result):
        docs, self.all_changes = result
        self.changes = self.all_changes
        self.bar.counts(c.info for c in self.changes)
        self.show_results(True)
        self.syncing = True
        for view, doc in zip(self.views, docs):
            view.load(doc, self.changes)
        self.syncing = False
        empty = sum(len(doc.empty) for doc in docs)
        hint = "F3 / Shift+F3 — переход. Щелчок — подробности."
        if ".docx" in self.pair:
            hint += " Вёрстка DOCX приблизительная."
        if ".pdf" in self.pair:
            hint += " В PDF проверяются доступные свойства текста."
        if any(doc.unmatched for doc in docs):
            hint += " Часть стилей DOCX не удалось привязать к тексту."
        if empty:
            hint = f"Без текста — {empty} стр. Проверьте вручную, OCR нет. " + hint
        if docs[0].visual_only:
            hint = "Только визуальная сверка страниц. Нет текстового слоя хотя бы в одном документе. Проверьте вручную."
        self.document_hint = hint
        self.hint.setText(hint)
        self.update_navigation()
        self.views[0].setFocus()
        QTimer.singleShot(0, self.rescale)

    def update_navigation(self):
        self.prev.setEnabled(bool(self.changes))
        self.next.setEnabled(bool(self.changes))
        self.index = -1
        if self.changes:
            self.step(1)
        else:
            self.counter.setText("0 из 0")
            self.hint.setText(self.document_hint)
            self.kind.setText("Скрыто фильтрами" if self.all_changes else "Отличий не найдено")
            self.kind.setToolTip("")
            for item in self.details:
                item.hide()

    def filter_changes(self):
        self.card.hide()
        if self.parallel.result:
            self.parallel.filter_changes()
        else:
            self.changes = [c for c in self.all_changes if self.bar.includes(c.info)]
            for view in self.views:
                view.set_marks(self.changes)
            self.update_navigation()
        self.repaint_marks()

    def repaint_marks(self):
        for view in self.views + self.parallel.tables:
            view.viewport().update()

    def excerpt(self, change, side):
        doc = self.views[side].document
        if change.areas:
            if change.missing_side == side:
                return "Страницы нет" if change.info.category==STRUCTURE else "Здесь фрагмента нет"
            return f"Страница {change.areas[side][0]+1}"
        if not doc.words:
            return "Нет текстового слоя"
        start,end = (change.left,change.right)[side]
        word = doc.words[min(start,len(doc.words)-1)]
        where = f"Стр. {word.page+1}"
        if word.source:
            where += f" · Абз. {word.source['_paragraph']}"
        gap = "Сюда добавили текст" if not side else "Отсюда удалили текст"
        return where + "   ·   " + (" ".join(w.text for w in doc.words[start:end]) or gap)

    def description(self, index):
        if self.parallel.result:
            return self.parallel.description(index)
        change = self.changes[index]
        return description(change.info,self.excerpt(change,0),self.excerpt(change,1))

    def inspect_caption(self, event):
        if self.parallel.result:
            tab = self.parallel.tab
            sheet = self.parallel.result.sheets[tab]
            pos = None if sheet.missing is not None else self.parallel.tables[0].model().active
            if (tab,pos) not in self.parallel.lookup:
                if pos is not None:
                    self.parallel.inspect(self.parallel.tables[0].model().index(*pos))
                return
        self.inspect(self.index, event.globalPosition().toPoint())

    def inspect(self, index, point):
        if not 0 <= index < len(self.changes):
            return
        QToolTip.hideText()
        if self.parallel.result:
            self.parallel.move(index)
        else:
            self.index = index
            self.step(0)
        self.card.open_at(point)

    def step(self, delta):
        if not self.changes:
            return
        if self.parallel.result:
            self.parallel.step(delta)
            return
        self.index = (self.index + delta) % len(self.changes)
        self.counter.setText(f"{self.index+1} из {len(self.changes)}")
        self.syncing = True
        change = self.changes[self.index]
        self.kind.setText(change.info.title)
        self.kind.setToolTip(change.info.details)
        self.hint.setText(change.info.details if change.areas else self.document_hint)
        for side, (view,item) in enumerate(zip(self.views,self.details)):
            caption = self.excerpt(change,side)
            item.setToolTip(tooltip(self,self.index))
            item.setText(item.fontMetrics().elidedText(caption, Qt.ElideRight, max(160, view.width()-32)))
            item.show()
            view.focus_change(self.index)
        self.syncing = False

    def rescale(self):
        if self.parallel.result:
            self.parallel.resize()
            return
        self.syncing = True
        for view in self.views:
            view.zoom = (1,1.25,1.5,1.75,2,2.5)[self.scale.currentIndex()]
            view.rescale()
        self.syncing = False

    def scroll(self, i):
        if self.syncing or not self.sync.isChecked():
            return
        source = self.views[i].verticalScrollBar()
        target = self.views[1-i].verticalScrollBar()
        if source.maximum():
            self.syncing = True
            target.setValue(round(source.value()*target.maximum()/source.maximum()))
            self.syncing = False
