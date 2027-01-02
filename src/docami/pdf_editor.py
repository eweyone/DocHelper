"""Единая сборка страниц PDF и фото. Изменяем только ссылки на снимки сеанса."""
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QComboBox, QDialog, QFileDialog, QMessageBox, QPushButton,
                               QSizePolicy, QSpinBox, QSplitter, QWidget)

from .batch_view import BatchPanel
from .loading import Meter
from .page_strip import PageStrip, PageViewer, Renderer
from .pdf_operations import MAX_PAGES, MAX_PHOTOS, compose_pages, prepare_collection
from .result_preview import PreviewDialog, read_page
from .widgets import Drop, box, button, label, row


class Composer(Drop):
    hint = "Нажмите на лист для просмотра"

    def __init__(self, host, line):
        super().__init__()
        self.setObjectName("workspace")
        self.host = host
        self.renderer = Renderer(self)
        self.files.connect(self.add)
        self.session = TemporaryDirectory(dir=host.workspace)
        self.sources = []
        self.refs = []
        self.revision = 0
        self.result = self.preview = None
        self.saved = False
        self.active = None
        self.stop = Event()
        body = box(self,gap=0)
        line.addStretch()
        self.jump_file = QComboBox()
        self.jump_file.setFixedWidth(184)
        self.jump_file.setAccessibleName("Перейти к файлу")
        self.jump_file.setPlaceholderText("Перейти к файлу")
        self.jump_file.activated.connect(self.go_file)
        line.addWidget(self.jump_file)
        self.browse = button(line,"Добавить файлы",self.select,"","plus")
        self.clear = button(line,"Очистить",self.reset,"clearComparison")
        self.work = QSplitter(Qt.Horizontal)
        self.work.setObjectName("composition")
        self.work.setChildrenCollapsible(False)
        self.work.setHandleWidth(5)
        self.work.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Expanding)
        body.addWidget(self.work,1)
        sources = QWidget()
        sources.setMinimumWidth(420)
        self.work.addWidget(sources)
        left = box(sources,gap=0)
        head = row(left,5)
        head.setContentsMargins(12,7,10,7)
        titles = box(gap=1)
        head.addLayout(titles)
        self.files_count = label(titles,"Исходные файлы","strong")
        self.tip = label(titles,self.hint,"sub")
        head.addStretch()
        self.add_all = button(head,"Добавить все",self.insert_all)
        self.input = PageStrip(self.renderer)
        left.addWidget(self.input,1)

        result = QWidget()
        result.setMinimumWidth(330)
        self.work.addWidget(result)
        middle = box(result,gap=0)
        header = row(middle,6)
        header.setContentsMargins(12,7,10,7)
        titles = box(gap=1)
        header.addLayout(titles)
        self.count = label(titles,"Новый PDF","strong")
        label(titles,"Перетащите лист, чтобы изменить порядок","sub")
        header.addStretch()
        self.jump_result = QSpinBox()
        self.jump_result.setButtonSymbols(QSpinBox.NoButtons)
        self.jump_result.setAccessibleName("К странице нового PDF")
        self.jump_result.setToolTip("Введите номер и нажмите Enter")
        self.jump_result.setFixedWidth(58)
        self.jump_result.lineEdit().returnPressed.connect(self.go_result)
        header.addWidget(self.jump_result)
        self.output = PageStrip(self.renderer,True)
        self.output.input = self.input
        middle.addWidget(self.output,1)
        self.work.setSizes([530,470])
        for strip in (self.input,self.output):
            strip.inspect.connect(lambda i,v=strip:self.view(v,i))
        self.input.include.connect(self.include_page)
        self.input.includeFile.connect(lambda g:self.add_sources([self.sources[g]]))
        self.input.includeAll.connect(self.insert_all)
        self.output.transfer.connect(self.transfer)
        self.output.shift.connect(self.shift)
        self.output.remove.connect(self.remove_page)
        self.output.selectionModel().currentChanged.connect(lambda idx:self.jump_result.setValue(idx.row()+1))

        self.dialog = QDialog(host)
        self.dialog.setWindowTitle("Docami · Просмотр страницы")
        self.dialog.setObjectName("preview")
        self.dialog.setModal(True)
        self.dialog.finished.connect(self.leave_view)
        self.viewer = PageViewer(self.renderer,self.navigate,fullscreen=True)
        box(self.dialog,gap=0).addWidget(self.viewer)
        self.back = button(self.viewer.head,"Назад",self.dialog.reject)
        self.viewer.head.insertWidget(0,self.back)
        self.viewer.controls.addStretch()
        self.include = button(self.viewer.controls,"Включить в PDF",self.include_current,"primary")
        self.viewer.controls.setContentsMargins(12,7,12,8)
        for action in self.dialog.findChildren(QPushButton):
            action.setAutoDefault(False)

        line = row(body,8)
        line.setContentsMargins(12,7,12,8)
        self.status = label(line,"","sub",True,1)
        self.loading = Meter()
        line.addWidget(self.loading,1)
        self.cancel = button(line,"Отменить",self.cancel_job)
        self.cancel.hide()
        self.start = button(line,"Проверить и сохранить",self.prepare,"primary","eye")
        self.controls()

    def controls(self):
        n = len(self.refs)
        total = self.input.model().rowCount()
        remaining = total-n
        self.files_count.setText(f"Исходные файлы ({len(self.sources)})" if total else "Исходные файлы")
        self.clear.setEnabled(bool(total))
        self.jump_file.setVisible(len(self.sources)>1 and total>12)
        self.add_all.setVisible(bool(total))
        self.add_all.setText((f"Добавить остальные ({remaining})" if n else f"Добавить все ({total})")
                             if remaining else "Все в PDF")
        self.add_all.setEnabled(bool(remaining) and total<=MAX_PAGES)
        self.add_all.setToolTip(f"В PDF до {MAX_PAGES} страниц. Добавляйте по одной." if total>MAX_PAGES else "")
        self.count.setText(f"Новый PDF   ·   {n} стр." if n else "Новый PDF")
        self.jump_result.setVisible(n>12)
        self.jump_result.setRange(1,max(1,n))
        self.jump_result.setValue(self.output.currentIndex().row()+1)
        self.start.setEnabled(bool(n))
        photos = sum(s.photo for s in self.sources)
        size = sum(s.size for s in self.sources)/1024**2
        if not self.saved:
            self.status.setToolTip("")
        amount = "< 0,1" if 0 < size < .1 else f"{size:.1f}".replace(".", ",")
        message = f"{n} из {MAX_PAGES} стр.    ·    {amount} из 64 МиБ    ·    {photos} из {MAX_PHOTOS} фото"
        if n == MAX_PAGES:
            message = f"В PDF уже {MAX_PAGES} страниц. Уберите лист, чтобы добавить другой."
        elif total > MAX_PAGES:
            message = f"Можно добавить ещё {MAX_PAGES-n} стр.    ·    "+message
        self.status.setText(("Сохранено   ·   " if self.saved else "")+message)

    def go_file(self, index):
        self.input.jump(index)
        self.jump_file.setCurrentIndex(-1)

    def go_result(self):
        index = self.output.model().index(self.jump_result.value()-1)
        self.output.setCurrentIndex(index)
        self.output.scrollTo(index)
        self.output.setFocus()

    def select(self):
        names,_ = QFileDialog.getOpenFileNames(self.host,"Добавить PDF или фотографии","",
                                                "Документы и фото (*.pdf *.jpg *.jpeg *.png)")
        if names:
            self.add(list(map(Path,names)))

    def busy(self, title):
        self.stop.clear()
        self.work.setEnabled(False)
        self.parentWidget().modes.setEnabled(False)
        self.start.hide()
        self.cancel.setEnabled(True)
        self.cancel.show()
        self.status.hide()
        return self.loading.begin(title)

    def cancel_job(self):
        self.stop.set()
        self.cancel.setEnabled(False)

    def finish(self, failed):
        self.work.setEnabled(True)
        self.parentWidget().modes.setEnabled(True)
        self.loading.hide()
        self.start.show()
        self.cancel.hide()
        self.status.show()
        self.controls()

    def add(self, paths, include=False):
        if not paths or self.host.job:
            return
        existing = tuple(self.sources)
        folder = Path(self.session.name)
        state = self.busy("Подготовка источников…")

        def ready(data):
            if not data:
                return
            fresh, requested = data
            if self.stop.is_set():
                for source in fresh:
                    source.copy.unlink(missing_ok=True)
                return
            if fresh:
                self.sources.extend(fresh)
                self.input.append_sources(self.sources)
                for source in fresh:
                    self.jump_file.addItem(source.path.name)
                    self.jump_file.setItemData(self.jump_file.count()-1,str(source.path),Qt.ToolTipRole)
            if include:
                self.add_sources(requested)
            elif requested and not fresh:
                self.input.jump(self.sources.index(requested[0]))
            self.controls()

        self.host.run(lambda:prepare_collection(paths,folder,existing,self.stop),ready,self.finish,state,lock_pages=False)

    def view(self, strip, i):
        if self.host.job:
            return
        self.active = strip
        self.viewer.zoom.setCurrentIndex(0)
        self.dialog.setProperty("dark",self.host.property("dark"))
        self.display(i)
        self.dialog.setScreen(self.host.screen())
        self.dialog.showFullScreen()
        self.back.setFocus()

    def display(self, i, bottom=False):
        strip = self.active
        items = strip.model().items
        if not 0 <= i < len(items):
            return
        strip.setCurrentIndex(strip.model().index(i))
        source,page = items[i]
        output = strip is self.output
        index,count = (i,len(items)) if output else (page,source.pages)
        self.viewer.show_page(items[i],index,count,output,bottom)
        self.viewer.prev.setEnabled(i>0)
        self.viewer.next.setEnabled(i+1<len(items))
        self.viewer.title.setText("Новый PDF" if output else "Исходный файл")
        self.include.setVisible(not output)
        if not output:
            self.update_include()

    def update_include(self):
        pos = self.input.positions.get(self.viewer.key)
        full = len(self.refs)>=MAX_PAGES
        self.include.setText(f"В PDF · {pos}" if pos else "Лимит 500 страниц" if full else "+ Включить в PDF")
        self.include.setEnabled(bool(pos) or not full)
        self.include.setToolTip("Показать в новом PDF" if pos else "")

    def include_current(self):
        i = self.input.currentIndex().row()
        if self.viewer.key in self.input.positions:
            self.dialog.reject()
        self.include_page(i)
        if self.dialog.isVisible():
            self.update_include()

    def navigate(self, delta):
        if self.active is not None and delta:
            self.display(self.active.currentIndex().row()+delta,delta<0)

    def leave_view(self):
        strip, self.active = self.active, None
        self.viewer.show_page(None)
        if strip is not None:
            strip.scrollTo(strip.currentIndex())
            strip.setFocus()

    def invalidate(self):
        self.revision += 1
        self.saved = False
        if self.result:
            if self.preview:
                self.preview.reject()
            self.result.path.unlink(missing_ok=True)
            self.result = None

    def insert_all(self):
        self.add_sources(self.sources)

    def add_sources(self, sources):
        if not sources:
            return
        selected = set(sources)
        others = sum(s not in selected for s,page in self.refs)
        if others+sum(s.pages for s in sources)>MAX_PAGES:
            return self.host.error(f"В PDF можно добавить ещё {MAX_PAGES-len(self.refs)} страниц. Выберите отдельные листы.")
        refs = [(s,n) for s in sources for n in range(s.pages)]
        self.insert_refs(refs,len(self.refs))

    def include_page(self, i):
        self.insert_refs([self.input.model().items[i]],len(self.refs))

    def insert_refs(self, refs, pos):
        missing = [ref for ref in dict.fromkeys(refs) if ref not in self.input.positions]
        if not missing:
            if refs:
                index = self.output.model().index(self.input.positions[refs[0]]-1)
                self.output.setCurrentIndex(index)
                self.output.scrollTo(index)
                self.output.setFocus()
            return
        if len(self.refs)+len(missing)>MAX_PAGES:
            return self.host.error(f"В результате допускается не более {MAX_PAGES} страниц.")
        self.refs = self.refs[:pos]+missing+self.refs[pos:]
        self.rebuild(pos)

    def transfer(self, moving, indices, pos):
        if moving:
            i = indices[0]
            self.reorder(i,pos-int(i<pos))
        else:
            self.insert_refs([self.input.model().items[i] for i in indices],pos)

    def reorder(self, i, pos):
        if i==pos or not 0 <= pos < len(self.refs) or i<0:
            return
        self.refs = self.refs.copy()
        self.refs.insert(pos,self.refs.pop(i))
        self.rebuild(pos)

    def shift(self, step):
        i = self.output.currentIndex().row()
        self.reorder(i,i+step)

    def remove_page(self):
        i = self.output.currentIndex().row()
        if i>=0:
            self.refs = self.refs[:i]+self.refs[i+1:]
            self.rebuild(min(i,len(self.refs)-1))

    def rebuild(self, pos):
        self.invalidate()
        self.input.positions = {ref:i+1 for i,ref in enumerate(self.refs)}
        self.input.viewport().update()
        self.output.reset_items(self.refs,pos)
        self.controls()

    def prepare(self):
        if self.host.job or not self.refs:
            return
        revision = self.revision
        refs = tuple(self.refs)
        folder = Path(self.session.name)
        result = self.result
        state = self.busy("Сборка PDF…")

        def create():
            out = result or compose_pages(refs,folder,self.stop)
            if out:
                try:
                    return out, read_page(out.path)
                except Exception:
                    if not result:
                        out.path.unlink(missing_ok=True)
                    raise

        def ready(data):
            if not data:
                return
            out, page = data
            if self.stop.is_set() or revision != self.revision:
                if out is not self.result:
                    out.path.unlink(missing_ok=True)
                return
            self.result = out
            source = refs[0][0].path
            name = source.with_name(source.stem[:100]+"-сборка.pdf")
            dialog = self.preview = PreviewDialog(self.host,out,name,page,self.complete,assembly=refs)
            dialog.finished.connect(lambda: setattr(self, "preview", None))
            dialog.finished.connect(dialog.deleteLater)
            dialog.finished.connect(lambda: self.start.setFocus())
            dialog.setModal(True)
            dialog.setScreen(self.host.screen())
            dialog.showFullScreen()
            dialog.back.setFocus()

        self.host.run(create,ready,self.finish,state,lock_pages=False)

    def complete(self, path):
        self.saved = True
        self.controls()
        self.status.setToolTip(str(path))

    def reset(self):
        if self.refs and not self.saved and QMessageBox.question(self.host,"Очистить сборку?",
                "Несохранённая сборка будет удалена. Исходные файлы останутся на диске.",
                QMessageBox.Yes | QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:
            return
        self.invalidate()
        self.viewer.show_page(None)
        self.renderer.reset(self.session.cleanup)
        self.session = TemporaryDirectory(dir=self.host.workspace)
        self.sources.clear()
        self.refs = []
        self.jump_file.clear()
        self.input.positions.clear()
        self.input.reset_items(())
        self.output.reset_items(())
        self.controls()


class PdfEditor(QWidget):
    def __init__(self, host):
        super().__init__()
        layout = box(self,gap=0)
        self.modes = QWidget()
        layout.addWidget(self.modes)
        line = box(self.modes,True,pad=5,gap=7)
        self.merge = button(line,"Собрать PDF",lambda:self.mode(False),"tab")
        self.split = button(line,"Разделить",lambda:self.mode(True),"tab")
        self.composer = Composer(host,line)
        self.parts = BatchPanel(host,pdf=True)
        layout.addWidget(self.composer,1)
        layout.addWidget(self.parts,1)
        self.mode(False)

    def mode(self, split):
        self.merge.setChecked(not split)
        self.split.setChecked(split)
        for widget in (self.composer.browse,self.composer.clear):
            widget.setVisible(not split)
        self.composer.controls()
        if split:
            self.composer.jump_file.hide()
        self.composer.setVisible(not split)
        self.parts.setVisible(split)

    def dispose(self):
        self.parts.dispose()
        self.parts.renderer.reset(self.parts.session.cleanup)
        self.composer.renderer.reset(self.composer.session.cleanup)
