"""Единая сборка страниц PDF и фото. Изменяем только ссылки на снимки сеанса."""
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event

from PySide6.QtCore import Qt, QSize
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (QComboBox, QFileDialog, QInputDialog, QMessageBox,
                               QSizePolicy, QSpinBox, QStackedWidget, QStyle, QTabBar, QWidget)

from .batch_view import BatchPanel
from .document_menu import file_icon
from .loading import Meter
from .page_strip import PageStrip, PageViewer, Renderer
from .pdf_operations import MAX_PAGES, MAX_PHOTOS, PdfResult, compose_pages, prepare_sources
from .result_preview import PreviewDialog, read_page
from .widgets import Drop, box, button, label, row


class SourceList(QComboBox):
    def initStyleOption(self, option):
        super().initStyleOption(option)
        field = self.style().subControlRect(QStyle.CC_ComboBox,option,QStyle.SC_ComboBoxEditField,self)
        width = max(0,field.width()-option.iconSize.width()-10)
        option.currentText = option.fontMetrics.elidedText(option.currentText,Qt.ElideMiddle,width)


class Composer(Drop):
    def __init__(self, host):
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
        self.work = QWidget()
        body.addWidget(self.work,1)
        columns = box(self.work,True,gap=0)
        left = box(gap=0)
        columns.addLayout(left,3)
        head = row(left,10)
        head.setContentsMargins(14,6,6,6)
        self.browse = button(head,"Добавить файлы",self.select,"","plus")
        label(head,"PDF, JPG, JPEG, PNG","sub",weight=1)
        self.clear = button(head,"Очистить",self.reset,"clearComparison")
        tabs = row(left,5)
        tabs.setContentsMargins(14,3,7,3)
        label(tabs,"Источники","strong")
        self.tabs = QTabBar()
        self.tabs.setObjectName("sources")
        self.tabs.setDrawBase(False)
        self.tabs.setIconSize(QSize(16, 16))
        self.tabs.setAccessibleName("Источники страниц")
        self.tabs.setExpanding(False)
        self.tabs.setUsesScrollButtons(True)
        self.tabs.setElideMode(Qt.ElideNone)
        self.tabs.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Fixed)
        self.tabs.currentChanged.connect(self.switch)
        self.source_list = SourceList()
        self.source_list.setAccessibleName("Все источники страниц")
        self.source_list.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.source_list.activated.connect(self.tabs.setCurrentIndex)
        self.selector = QStackedWidget()
        self.selector.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.selector.addWidget(self.tabs)
        self.selector.addWidget(self.source_list)
        tabs.addWidget(self.selector, 1)
        self.all = button(tabs,"Снять выбор", self.check_all,"link")
        # Резервируем более длинную подпись, чтобы выбор не перекрывал вкладки.
        self.all.setMinimumWidth(self.all.sizeHint().width())
        block = row(left,6)
        left.setStretchFactor(block,4)
        self.input = PageStrip(self.renderer)
        block.addWidget(self.input,1)
        self.actions = QWidget()
        self.actions.setFixedWidth(214)
        actions = box(self.actions, gap=4)
        actions.setContentsMargins(0,2,10,2)
        actions.addStretch()
        self.selection = label(actions,"","strong")
        line = row(actions,4)
        self.insert = button(line,"Вставить",self.insert_checked,"","plus")
        self.at = QSpinBox()
        self.at.setAccessibleName("Позиция вставки")
        self.at.setToolTip("Место в результате. Ноль — в конец.")
        self.at.setRange(0,0)
        self.at.setSpecialValueText("В конец")
        self.at.setFixedWidth(92)
        line.addWidget(self.at)
        help_button = button(actions,"Как выделять?",self.help,"link")
        actions.setAlignment(help_button,Qt.AlignLeft)
        actions.addStretch()
        block.addWidget(self.actions)
        commands = row(left,5)
        commands.setContentsMargins(14,4,10,4)
        self.count = label(commands,"Результат","strong",weight=1)
        self.move = button(commands,"Переместить",self.move_to)
        self.move.setToolTip("Переместить выбранные страницы на указанную позицию")
        self.remove = button(commands,"Убрать",self.remove_checked,"","close")
        self.output = PageStrip(self.renderer,True)
        self.output.input = self.input
        left.addWidget(self.output,5)
        self.viewer = PageViewer(self.renderer,self.navigate)
        columns.addWidget(self.viewer,2)
        for strip in (self.input,self.output):
            strip.focusPage.connect(lambda i,v=strip:self.view(v,i))
            strip.selectionEdited.connect(self.controls)
        self.input.tooMany.connect(lambda: host.error(f"Выберите до {MAX_PAGES} страниц."))
        self.output.transfer.connect(self.transfer)
        self.output.shift.connect(self.shift)
        self.output.remove.connect(self.remove_checked)
        self.warning = note = label(body,PdfResult.warning,"sub",True)
        note.setContentsMargins(16,6,16,6)
        line = row(body,6)
        line.setContentsMargins(14,7,14,8)
        self.status = label(line,"","strong",True,1)
        self.loading = Meter()
        line.addWidget(self.loading,1)
        self.cancel = button(line,"Отменить",self.cancel_job)
        self.cancel.hide()
        self.start = button(line,"Предпросмотр",self.prepare,"primary","eye")
        self.controls()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit_sources()

    def fit_sources(self):
        overflow = self.tabs.sizeHint().width() > self.selector.width()
        self.selector.setCurrentIndex(int(overflow))

    def help(self):
        QMessageBox.information(self,"Как выделять?",
            "Отметьте страницы флажками или пробелом. Чтобы выбрать несколько отдельных страниц, "
            "удерживайте Ctrl. Для диапазона используйте Shift с щелчком или стрелками.\n\n"
            "Перетащите миниатюры в результат или выберите позицию рядом с кнопкой «Вставить». "
            "В результате Alt+← и Alt+→ сдвигают страницы, Delete убирает их из сборки.")

    def controls(self):
        n = len(self.refs)
        k = len(self.input.checked)
        self.clear.setEnabled(bool(self.sources))
        self.all.setEnabled(bool(self.sources))
        self.insert.setEnabled(bool(self.sources))
        self.all.setText("Снять выбор" if k and k==self.input.model().rowCount() else "Выбрать все")
        self.selection.setText(f"Выбрано — {k}" if k else "Текущая страница" if self.sources else "Выберите файл")
        selected = len(self.output.checked)
        self.count.setText(f"Результат   ·   Выбрано {selected} из {n}" if selected else
                           f"Результат   ·   {n} стр." if n else "Результат")
        self.move.setVisible(n>1)
        self.remove.setVisible(bool(n))
        self.at.setMaximum(n+1 if n else 0)
        self.at.setEnabled(bool(n))
        self.start.setEnabled(bool(n))
        photos = sum(s.photo for s in self.sources)
        size = sum(s.size for s in self.sources)/1024**2
        if not self.saved:
            self.status.setToolTip("")
        amount = "< 0,1" if 0 < size < .1 else f"{size:.1f}".replace(".", ",")
        self.status.setText(f"{n} из {MAX_PAGES} страниц   ·   Фото — {photos} из {MAX_PHOTOS}   ·   {amount} из 64 МиБ"
                            + ("   ·   Сохранено" if self.saved else ""))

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

        def ready(sources):
            if not sources:
                return
            if self.stop.is_set():
                for source in sources:
                    source.copy.unlink(missing_ok=True)
                return
            self.invalidate()
            self.tabs.blockSignals(True)
            for s in sources:
                self.sources.append(s)
                title = s.path.name + ("" if s.photo else f" ({s.pages})")
                i = self.tabs.addTab(QIcon(file_icon(s.path.suffix.lower(),21)),title.replace("&","&&"))
                self.tabs.setTabToolTip(i,str(s.path))
                self.source_list.addItem(self.tabs.tabIcon(i), title)
                self.source_list.setItemData(i, str(s.path), Qt.ToolTipRole)
            self.tabs.setCurrentIndex(len(existing))
            self.tabs.blockSignals(False)
            self.fit_sources()
            self.switch(len(existing))
            if include:
                if len(self.refs)+sum(s.pages for s in sources)>MAX_PAGES:
                    self.host.error("Источники добавлены. Вставьте вручную до 500 страниц в результат.")
                else:
                    self.insert_refs([(s,n) for s in sources for n in range(s.pages)],len(self.refs))
            self.controls()

        self.host.run(lambda:prepare_sources(paths,folder,existing,self.stop),ready,self.finish,state,lock_pages=False)

    def switch(self, i):
        if i >= 0:
            self.source_list.setCurrentIndex(i)
            s = self.sources[i]
            self.source_list.setToolTip(str(s.path))
            self.input.reset_items(SourcePages(s),checked=[0] if s.photo else [])
            self.view(self.input,0)
            self.controls()

    def check_all(self):
        n = self.input.model().rowCount()
        if n > MAX_PAGES:
            return self.host.error(f"Выберите до {MAX_PAGES} страниц.")
        self.input.checked = set() if len(self.input.checked)==n else set(range(n))
        self.input.viewport().update()
        self.controls()

    def view(self, strip, i):
        items = strip.model().items
        if 0 <= i < len(items):
            self.active = strip
            self.viewer.show_page(items[i],i,len(items),strip is self.output)

    def navigate(self, delta):
        strip = self.active
        strip.setCurrentIndex(strip.model().index(strip.currentIndex().row()+delta))

    def invalidate(self):
        self.revision += 1
        self.saved = False
        if self.result:
            if self.preview:
                self.preview.reject()
            self.result.path.unlink(missing_ok=True)
            self.result = None

    def insert_checked(self):
        self.transfer(False,self.input.selected_rows(),self.at.value()-1 if self.at.value() else len(self.refs))

    def insert_refs(self, refs, pos):
        if not refs:
            return
        if len(self.refs)+len(refs)>MAX_PAGES:
            return self.host.error(f"Допустимо до {MAX_PAGES} страниц вместе с повторами.")
        self.refs[pos:pos] = refs
        self.input.checked.clear()
        self.input.viewport().update()
        self.at.setValue(0)
        self.rebuild(pos, len(refs))

    def transfer(self, moving, indices, pos):
        if not indices:
            return
        if not moving:
            if len(self.refs)+len(indices)>MAX_PAGES:
                return self.host.error("В результате допускается не более 500 страниц.")
            return self.insert_refs([self.input.model().items[i] for i in indices],pos)
        self.reorder(indices,pos-sum(i<pos for i in indices))

    def reorder(self, indices, pos):
        if not indices:
            return
        selected = set(indices)
        rest = [ref for i,ref in enumerate(self.refs) if i not in selected]
        pos = max(0,min(pos,len(rest)))
        rest[pos:pos] = [self.refs[i] for i in indices]
        if rest == self.refs:
            return
        self.refs = rest
        self.rebuild(pos,len(indices))

    def shift(self, step):
        indices = self.output.selected_rows()
        if indices:
            self.reorder(indices, indices[0]+step)

    def move_to(self):
        indices = self.output.selected_rows()
        if indices:
            pos,ok = QInputDialog.getInt(self,"Переместить","Первая позиция группы",
                                         indices[0]+1,1,len(self.refs)-len(indices)+1)
            if ok:
                self.reorder(indices,pos-1)

    def remove_checked(self):
        selected = set(self.output.selected_rows())
        if selected:
            self.refs = [ref for i,ref in enumerate(self.refs) if i not in selected]
            self.rebuild(min(min(selected),len(self.refs)-1),0)

    def rebuild(self, pos, count):
        self.invalidate()
        self.output.reset_items(self.refs,pos,range(pos,pos+count) if count>1 else ())
        if self.refs:
            self.view(self.output,pos)
        else:
            self.view(self.input,self.input.currentIndex().row())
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
            dialog = self.preview = PreviewDialog(self.host,out,name,page,self.complete)
            dialog.finished.connect(lambda: setattr(self, "preview", None))
            dialog.finished.connect(dialog.deleteLater)
            dialog.open()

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
        self.tabs.blockSignals(True)
        while self.tabs.count():
            self.tabs.removeTab(0)
        self.tabs.blockSignals(False)
        self.source_list.clear()
        self.source_list.setToolTip("")
        self.fit_sources()
        self.input.reset_items(())
        self.output.reset_items(())
        self.controls()


class SourcePages:
    """Индексы считаются по запросу, в том числе у длинных PDF."""
    def __init__(self, source):
        self.source = source

    def __len__(self):
        return self.source.pages

    def __getitem__(self, index):
        if not 0 <= index < len(self):
            raise IndexError(index)
        return self.source, index


class PdfEditor(QWidget):
    def __init__(self, host):
        super().__init__()
        layout = box(self,gap=0)
        self.modes = QWidget()
        layout.addWidget(self.modes)
        line = box(self.modes,True,pad=5,gap=7)
        self.merge = button(line,"Собрать PDF",lambda:self.mode(False),"tab")
        self.split = button(line,"Разделить",lambda:self.mode(True),"tab")
        self.tip = label(line,"","sub",True,1)
        self.tip.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.composer = Composer(host)
        self.parts = BatchPanel(host,pdf=True)
        layout.addWidget(self.composer,1)
        layout.addWidget(self.parts,1)
        self.mode(False)

    def mode(self, split):
        self.merge.setChecked(not split)
        self.split.setChecked(split)
        self.tip.setText("" if split else "Перетащите нужные страницы в результат. Меняйте порядок, перетаскивая листы.")
        self.composer.setVisible(not split)
        self.parts.setVisible(split)

    def dispose(self):
        self.parts.dispose()
        self.parts.renderer.reset(self.parts.session.cleanup)
        self.composer.renderer.reset(self.composer.session.cleanup)
