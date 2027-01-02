"""Визуальное сравнение документов, таблиц и текста."""
from pathlib import Path
from tempfile import TemporaryDirectory

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import QComboBox, QFileDialog, QSizePolicy, QToolTip

from .change_view import ChangeBar, ChangeCard, Toggle, description, tooltip
from .change_info import STRUCTURE
from .page_view import Preview
from .document_diff import compare_documents
from .document_menu import EXCEL, TEXT, XML, GRID_PAIRS, FORMATS, DocumentDrop, compatible, family, format_list, pair_title
from .grid_diff import compare_sheets, compare_lines
from .grid_view import ParallelView
from .export_view import ExportDialog
from .xml_diff import compare_xml
from .loading import ComparisonSkeleton, Meter
from .pdf_copy import prepare_copy
from .result_preview import PreviewDialog, read_page
from .conversion import Result
from . import NAME
from docami.widgets import box, button, label, row


class DocumentComparison:
    def __init__(self, window, layout):
        self.window = window
        self.paths = [None, None]
        self.views = []
        self.drops = []
        self.syncing = False
        self.canvas = layout.parentWidget()
        layout.setSpacing(6)
        heading = row(layout)
        self.title = label(heading, "", "title", weight=1)
        self.show_list = button(heading, "Список отличий", self.toggle_list, "panelToggle")
        self.show_list.setCheckable(True)
        self.show_list.setChecked(True)
        self.show_list.setToolTip("Показать или скрыть панель отличий")
        self.export_dialog = None
        self.export = button(heading, "PDF в Word", self.export_pdf, "link")
        self.pdf_preview = self.pdf_temp = None
        self.saving = Meter()
        self.export.setToolTip("Сохранить страницы PDF как изображения в новом DOCX без подсветки. Текст внутри изображений не редактируется.")
        self.reset = button(heading, "Очистить", self.clear, "clearComparison")
        self.start = button(heading, "Сравнить", self.run, "primary")
        self.start.setMinimumWidth(118)
        self.results = button(heading, "Экспорт", self.export_results, "primary", "download")
        self.results.setToolTip("Сохранить результаты сравнения в HTML, Excel или PDF")
        self.intro = label(layout, "Перетащите файлы по одному или сразу оба.", "dropStatus")
        self.intro.setContentsMargins(0, 0, 0, 18)
        body = row(layout, 10)
        layout.setStretchFactor(body, 1)
        self.content = box(gap=6)
        body.addLayout(self.content, 1)
        self.files = row(self.content, 18)
        for side in range(2):
            drop = DocumentDrop(side, self)
            self.drops.append(drop)
            self.files.addWidget(drop, 1)
        self.tools = tools = row(layout, 6)
        self.prev = button(tools, "↑", lambda: self.step(-1))
        self.prev.setToolTip("Предыдущее отличие  ·  Shift+F3")
        self.counter = label(tools, "", "strong")
        self.next = button(tools, "↓", lambda: self.step(1))
        self.next.setToolTip("Следующее отличие  ·  F3 или Enter")
        self.kind = label(tools, "", "accent", weight=1)
        self.kind.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.sync = Toggle("Связать прокрутку")
        self.sync.toggled.connect(self.link_pages)
        self.resize_timer = QTimer(window, singleShot=True)
        self.resize_timer.timeout.connect(self.rescale)
        tools.addWidget(self.sync)
        self.scale = QComboBox()
        for percent in (50, 67, 75, 90, 100, 125, 150, 175, 200, 250):
            self.scale.addItem("По ширине" if percent == 100 else f"{percent} %", percent/100)
        self.scale.setCurrentIndex(self.scale.findData(1.0))
        self.scale.setAccessibleName("Масштаб сравнения")
        self.scale.setMinimumWidth(128)
        tools.addWidget(self.scale)
        self.scale.currentIndexChanged.connect(self.rescale)
        self.bar = ChangeBar(self)
        body.addWidget(self.bar)
        self.card = ChangeCard(self)
        self.hint = label(layout, "", "sub", True)
        layout.addWidget(self.saving)
        details = row(self.content)
        self.details = []
        for _ in range(2):
            item = label(details, "", "strong", weight=1)
            item.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            item.setObjectName("detail")
            item.setCursor(Qt.PointingHandCursor)
            item.mousePressEvent = self.inspect_caption
            self.details.append(item)
        self.panes = panes = row(self.content)
        for side in range(2):
            view = Preview(side, self)
            panes.addWidget(view, 1)
            self.views.append(view)
            view.verticalScrollBar().valueChanged.connect(lambda value, i=side: self.scroll(i))
        self.parallel = ParallelView(self, self.content, panes)
        self.loading = ComparisonSkeleton(self)
        for keys, delta in (("F3",1), ("Shift+F3",-1), ("Return",1), ("Shift+Return",-1),
                            ("Enter",1), ("Shift+Enter",-1), ("Ctrl+F",1)):
            shortcut = QShortcut(QKeySequence(keys), self.canvas)
            shortcut.setContext(Qt.WindowShortcut)
            shortcut.activated.connect(lambda d=delta: self.step(d))
        self.clear()

    @property
    def pair(self):
        return tuple(family(path.suffix.lower()) for path in self.paths if path)

    @property
    def legacy(self):
        return any(p and p.suffix.lower() == ".doc" for p in self.paths)

    def expected(self, side):
        other = self.paths[1-side]
        return compatible(family(other.suffix.lower()) if other else None)

    def remove(self, side):
        self.paths[side] = None
        self.invalidate()

    def clear(self):
        self.paths = [None, None]
        self.invalidate()

    def invalidate(self):
        self.clear_export()
        self.card.hide()
        self.all_changes = []
        self.parallel.clear()
        self.show_results(False)
        self.changes = []
        self.bar.counts(())
        self.bar.refresh()
        self.index = -1
        self.reset.setEnabled(any(self.paths))
        self.start.setEnabled(all(self.paths))
        self.hint.setVisible(all(self.paths))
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
        if self.pair == XML:
            note = "Сравниваются элементы, атрибуты и текст. Отступы между элементами игнорируются."
        if ".docx" in self.pair:
            note = "В DOC сравнивается только основной текст." if self.legacy else note + " DOCX показан упрощённо."
        if ".pdf" in self.pair:
            note += " Для сканов доступна только визуальная сверка."
        self.hint.setText(note)
        for item in self.details:
            item.clear()
            item.setToolTip("")
            item.hide()
        for view in self.views:
            view.clear()

    def toggle_list(self):
        self.bar.setVisible(self.show_list.isChecked())
        self.queue_rescale()

    def show_results(self, ready):
        layout = self.canvas.layout()
        layout.setContentsMargins(14, 8, 14, 10)
        self.files.setSpacing(12 if ready else 18)
        self.title.setText(pair_title(self.pair) if ready else "Сравнение документов")
        self.export.setVisible(ready and len(set(self.pair)) == 2)
        self.results.setVisible(ready)
        self.start.setText("Сравнить снова" if ready else "Сравнить")
        self.start.setObjectName("repeatComparison" if ready else "primary")
        self.start.style().unpolish(self.start)
        self.start.style().polish(self.start)
        self.show_list.setVisible(ready)
        self.bar.setVisible(ready and self.show_list.isChecked())
        self.intro.setVisible(not ready)
        for i in range(self.tools.count()):
            self.tools.itemAt(i).widget().setVisible(ready)
        for side, drop in enumerate(self.drops):
            drop.display(self.paths[side], self.expected(side), ready)
            self.views[side].setVisible(ready and self.pair not in GRID_PAIRS)
        self.content.setStretchFactor(self.files, int(not ready))
        self.content.setStretchFactor(self.panes, int(ready))

    def export_results(self):
        if self.window.job:
            return
        self.export_dialog = ExportDialog(self)
        self.export_dialog.setAttribute(Qt.WA_DeleteOnClose)
        self.export_dialog.open()

    def clear_export(self):
        if self.pdf_preview:
            self.pdf_preview.close()
            self.pdf_preview.deleteLater()
            self.pdf_preview = None
        if self.pdf_temp:
            self.pdf_temp.cleanup()
            self.pdf_temp = None

    def export_pdf(self):
        if self.pdf_preview:
            self.pdf_preview.open()
            return
        side = self.pair.index(".pdf")
        source = self.paths[side]
        suggested = source.with_name(source.stem + " — страницы.docx")
        doc = self.views[side].document
        self.pdf_temp = TemporaryDirectory(dir=self.window.workspace)
        target = Path(self.pdf_temp.name)/"result.docx"
        state = self.saving.begin("Подготовка страниц Word…")

        def prepare():
            prepare_copy(doc, target)
            return read_page(target)

        def finish(failed):
            self.saving.hide()
            if failed:
                self.clear_export()

        def complete(path):
            self.hint.setText("Сохранены изображения страниц · " + path.name)
            self.clear_export()

        def ready(page):
            self.pdf_preview = PreviewDialog(self.window, Result(target, NAME), suggested, page, complete)
            self.pdf_preview.open()

        self.window.run(prepare, ready, finish, state)

    def browse(self, i):
        kinds = " ".join("*"+ext for ext in self.expected(i))
        if ".docx" in self.expected(i):
            kinds += " *.doc"
        path, _ = QFileDialog.getOpenFileName(self.window, "Выберите документ", "",
                                               f"Документы ({kinds})")
        if path:
            self.pick(i, [Path(path)])

    def pick(self, i, paths):
        if len(paths) not in (1, 2):
            return self.window.error("Выберите один или два документа.")
        if any(family(p.suffix.lower()) not in FORMATS or not p.is_file() for p in paths):
            return self.window.error("Проверьте файлы. Поддерживаются PDF, DOC, DOCX, XLSX, TXT и XML. Старый XLS сохраните в XLSX.")
        if len(paths) == 2:
            other, added = paths
        else:
            other, added = self.paths[1-i], paths[0]
        if other:
            ext = family(other.suffix.lower())
            options = compatible(ext)
            if family(added.suffix.lower()) not in options:
                return self.window.error(f"С файлом {FORMATS[ext]} можно сравнить {format_list(options)}.")
        if len(paths) == 2:
            self.paths = list(paths)
        else:
            self.paths[i] = added
        self.invalidate()

    def run(self):
        if self.window.job or not all(self.paths):
            return
        self.invalidate()
        a, b = self.paths
        if self.pair == EXCEL:
            compare, message = compare_sheets, "Сопоставляю листы и ячейки…"
        elif self.pair == XML:
            compare, message = compare_xml, "Сопоставляю элементы и атрибуты XML…"
        elif self.pair == TEXT:
            compare, message = compare_lines, "Сравниваю и выравниваю строки…"
        else:
            compare, message = compare_documents, "Сравниваю текст и готовлю страницы…"
        self.show_results(True)
        self.hint.hide()
        for detail, view in zip(self.details, self.views):
            detail.show()
            view.show()
        self.tools.setContentsMargins(0, 0, 0, 26)
        self.loading.begin(message)
        done = self.grid_ready if self.pair in GRID_PAIRS else self.ready
        self.window.run(lambda: compare(a, b), done, self.finish_loading, self.loading.meter.state)

    def finish_loading(self, failed):
        self.loading.hide()
        self.tools.setContentsMargins(0, 0, 0, 0)
        self.hint.show()
        if failed:
            self.invalidate()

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
        for side, view in enumerate(self.views):
            view.load(docs[side], self.changes, docs[1-side])
        self.syncing = False
        empty = sum(len(doc.empty) for doc in docs)
        hint = "F3 / Shift+F3 — переход. Щелчок — подробности."
        if ".docx" in self.pair:
            hint += " DOC — только основной текст." if self.legacy else " Вёрстка DOCX приблизительная."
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
        self.bar.refresh()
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
        if change.captions:
            return change.captions[side]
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
        self.go_to_change(index)
        self.card.open_at(point)

    def go_to_change(self, index):
        self.card.hide()
        if self.parallel.result:
            self.parallel.move(index)
        else:
            self.index = index
            self.step(0)

    def step(self, delta):
        if not self.changes:
            return
        if self.parallel.result:
            self.parallel.step(delta)
            return
        self.index = (self.index + delta) % len(self.changes)
        self.bar.select(self.index)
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
        self.align_targets()
        self.syncing = False

    def queue_rescale(self):
        self.resize_timer.start(0)

    def align_targets(self):
        if not self.sync.isChecked() or self.index < 0:
            return
        left, right = self.views
        bars = [v.verticalScrollBar() for v in self.views]
        change = self.changes[self.index]
        if change.areas and change.info.category == STRUCTURE:
            # Для изменения целого листа его верх важнее центра разновысоких страниц.
            n = max(page for page, _ in change.areas)
            top = round(left.slots[n].top()*left.transform().m22())
            for bar in bars:
                bar.setValue(top)
            return
        # При переходе к далёким фрагментам оставляем обе отметки в поле зрения.
        if abs(bars[0].value()-bars[1].value()) < min(left.viewport().height(), right.viewport().height())*0.8:
            middle = round((bars[0].value()+bars[1].value())/2)
            for bar in bars:
                bar.setValue(middle)

    def link_pages(self, enabled):
        if not all(view.document for view in self.views):
            return
        self.syncing = True
        for i, view in enumerate(self.views):
            top = view.mapToScene(0, 0).y()
            n = next((k for k, slot in enumerate(view.slots) if slot.bottom() >= top), len(view.pages)-1)
            n = min(n, len(view.pages)-1)
            offset = top-view.pages[n].top()-view.page_offset(n).y()
            view.arrange(self.views[1-i].document, self.changes)
            view.active = self.index
            view.verticalScrollBar().setValue(round((view.pages[n].top()+offset)*view.transform().m22()))
        self.syncing = False
        if enabled:
            self.scroll(0)

    def rescale(self):
        if self.parallel.result:
            self.parallel.resize()
            return
        self.syncing = True
        for view in self.views:
            view.zoom = self.scale.currentData()
            view.rescale()
        self.align_targets()
        self.syncing = False

    def scroll(self, i):
        if self.syncing or not self.sync.isChecked():
            return
        source = self.views[i].verticalScrollBar()
        target = self.views[1-i].verticalScrollBar()
        self.syncing = True
        target.setValue(source.value())
        self.syncing = False
