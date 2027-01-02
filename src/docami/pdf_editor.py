"""Единая сборка страниц PDF и фото. Изменяем только ссылки на снимки сеанса."""
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QFileDialog, QInputDialog, QMessageBox,
                               QSizePolicy, QSpinBox, QSplitter, QWidget)

from .batch_view import BatchPanel
from .loading import Meter
from .page_strip import AllPagesCheck, PageStrip, PageViewer, Renderer
from .pdf_operations import MAX_PAGES, MAX_PHOTOS, compose_pages, prepare_sources
from .result_preview import PreviewDialog, read_page
from .widgets import Drop, box, button, label, row


class Composer(Drop):
    hint = "Нажмите на лист для просмотра. Для выбора поставьте галочку."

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
        self.browse = button(line,"Добавить файлы",self.select,"","plus")
        self.tip = label(line,self.hint,"sub",True,1)
        self.clear = button(line,"Очистить",self.reset,"clearComparison")
        self.work = QSplitter(Qt.Horizontal)
        self.work.setObjectName("composition")
        self.work.setChildrenCollapsible(False)
        self.work.setHandleWidth(5)
        self.work.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Expanding)
        body.addWidget(self.work,1)
        sources = QWidget()
        sources.setMinimumWidth(282)
        self.work.addWidget(sources)
        left = box(sources,gap=0)
        head = row(left,8)
        head.setContentsMargins(12,4,10,4)
        label(head,"Источники","strong")
        self.files_count = label(head,"","sub",weight=1)
        self.all = AllPagesCheck("Все страницы")
        self.all.setObjectName("allPages")
        self.all.setMinimumHeight(31)
        self.all.setMinimumWidth(self.all.sizeHint().width())
        self.all.setToolTip("Ctrl+A — отметить все страницы. Ctrl+пробел — весь текущий файл.")
        self.all.clicked.connect(self.check_all)
        head.addWidget(self.all)
        self.input = PageStrip(self.renderer)
        left.addWidget(self.input,1)

        result = QWidget()
        result.setMinimumWidth(222)
        self.work.addWidget(result)
        middle = box(result,gap=0)
        header = row(middle,6)
        header.setContentsMargins(10,4,10,4)
        label(header,"Результат","strong",weight=1).setMinimumHeight(31)
        self.count = label(header,"","sub")
        self.output = PageStrip(self.renderer,True)
        self.output.input = self.input
        middle.addWidget(self.output,1)
        commands = row(middle,4)
        self.move = button(commands,"Переместить",self.move_to)
        self.move.setToolTip("Переместить выбранные страницы на указанную позицию")
        self.remove = button(commands,"Убрать",self.remove_checked)
        self.remove.setToolTip("Убрать из результата. Исходные файлы останутся на диске.")
        self.viewer = PageViewer(self.renderer,self.navigate)
        self.work.addWidget(self.viewer)
        self.work.setSizes([320,235,335])
        for strip in (self.input,self.output):
            strip.focusPage.connect(lambda i,v=strip:self.view(v,i))
            strip.selectionEdited.connect(self.controls)
        self.input.tooMany.connect(self.limit)
        self.output.transfer.connect(self.transfer)
        self.output.shift.connect(self.shift)
        self.output.remove.connect(self.remove_checked)
        info = row(body,12)
        info.setContentsMargins(14,5,14,5)
        self.warning = label(info,"Формы, ссылки, закладки, аннотации и вложения могут измениться или исчезнуть.\n"
                                  "Подпись исходного документа не заверяет новый PDF.","sub",True,1)
        self.status = label(info,"","sub")
        self.status.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        line = row(body,6)
        line.setContentsMargins(12,7,12,8)
        self.actions = QWidget()
        line.addWidget(self.actions,1)
        actions = box(self.actions,True,gap=7)
        self.insert = button(actions,"",self.insert_checked,"primary","plus")
        self.add_all = button(actions,"",self.insert_all)
        self.uncheck = button(actions,"Снять выбор",lambda:self.input.set_checks(()),"link")
        actions.addStretch()
        self.at = QSpinBox()
        self.at.setAccessibleName("Позиция вставки")
        self.at.setToolTip("Место в результате. Ноль — в конец.")
        self.at.setRange(0,0)
        self.at.setSpecialValueText("В конец")
        self.at.setFixedWidth(96)
        actions.addWidget(self.at)
        self.loading = Meter()
        line.addWidget(self.loading,1)
        self.cancel = button(line,"Отменить",self.cancel_job)
        self.cancel.hide()
        self.start = button(line,"Предпросмотр",self.prepare,"primary","eye")
        self.controls()

    def controls(self):
        n = len(self.refs)
        k = len(self.input.checked)
        total = self.input.model().rowCount()
        self.files_count.setText(f"({len(self.sources)})" if total else "")
        self.clear.setEnabled(bool(total))
        self.all.setEnabled(bool(total))
        self.all.setCheckState(Qt.Unchecked if not k else Qt.Checked if k==total else Qt.PartiallyChecked)
        self.insert.setText(f"Добавить выбранные ({k})")
        self.add_all.setText(f"Добавить все ({total})")
        self.add_all.setVisible(k != total or not k)
        self.uncheck.setVisible(bool(k))
        for action,amount in ((self.insert,k),(self.add_all,total)):
            action.setEnabled(0 < amount <= MAX_PAGES-n)
            action.setToolTip(f"В результате до {MAX_PAGES} страниц. Можно добавить ещё {MAX_PAGES-n}."
                              if n+amount > MAX_PAGES else "")
        if n == MAX_PAGES:
            self.tip.setText(f"В результате уже {MAX_PAGES} страниц. Уберите лишние, чтобы добавить другие.")
        elif n+k > MAX_PAGES:
            self.tip.setText(f"Предел — {MAX_PAGES} страниц. Можно добавить ещё {MAX_PAGES-n}. Выбрано {k}.")
        elif total+n > MAX_PAGES:
            self.tip.setText(f"Предел — {MAX_PAGES} страниц. Отметьте галочками до {MAX_PAGES-n} страниц.")
        else:
            self.tip.setText(self.hint)
        selected = len(self.output.checked)
        self.count.setText(f"Выбрано {selected}" if selected else f"{n} из {MAX_PAGES}")
        self.remove.setText(f"Убрать ({selected})" if selected > 1 else "Убрать")
        self.move.setVisible(n>1)
        self.remove.setVisible(bool(n))
        self.at.setMaximum(n+1 if n else 0)
        self.at.setVisible(bool(n))
        self.start.setEnabled(bool(n))
        photos = sum(s.photo for s in self.sources)
        size = sum(s.size for s in self.sources)/1024**2
        if not self.saved:
            self.status.setToolTip("")
        amount = "< 0,1" if 0 < size < .1 else f"{size:.1f}".replace(".", ",")
        self.status.setText(("Сохранено   ·   " if self.saved else "") + f"{n} из {MAX_PAGES} страниц\n"
                            f"{amount} из 64 МиБ   ·   {photos} из {MAX_PHOTOS} фото")

    def select(self):
        names,_ = QFileDialog.getOpenFileNames(self.host,"Добавить PDF или фотографии","",
                                                "Документы и фото (*.pdf *.jpg *.jpeg *.png)")
        if names:
            self.add(list(map(Path,names)))

    def busy(self, title):
        self.stop.clear()
        self.work.setEnabled(False)
        self.parentWidget().modes.setEnabled(False)
        self.actions.hide()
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
        self.actions.show()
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
            self.sources.extend(sources)
            self.input.append_sources(self.sources)
            if include:
                if len(self.refs)+sum(s.pages for s in sources)>MAX_PAGES:
                    self.host.error("Источники добавлены. Вставьте вручную до 500 страниц в результат.")
                else:
                    self.insert_refs([(s,n) for s in sources for n in range(s.pages)],len(self.refs),clear=False)
            self.controls()

        self.host.run(lambda:prepare_sources(paths,folder,existing,self.stop),ready,self.finish,state,lock_pages=False)

    def limit(self):
        self.controls()
        self.host.error(f"Выберите до {MAX_PAGES} страниц. Текущий выбор сохранён.")

    def check_all(self):
        n = self.input.model().rowCount()
        self.input.set_checks(() if len(self.input.checked)==n else range(n))

    def view(self, strip, i):
        items = strip.model().items
        if 0 <= i < len(items):
            if self.active is not None and self.active is not strip:
                self.active.previewing = False
                self.active.viewport().update()
            self.active = strip
            strip.previewing = True
            strip.viewport().update()
            source, page = items[i]
            if strip is self.output:
                self.viewer.show_page(items[i],i,len(items),True)
                self.viewer.title.setText("В результате")
            else:
                self.viewer.show_page(items[i],page,source.pages)
                self.viewer.title.setText("В источнике")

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
        self.transfer(False,self.input.selected_rows(),self.position())

    def insert_all(self):
        self.transfer(False,range(self.input.model().rowCount()),self.position())

    def position(self):
        return self.at.value()-1 if self.at.value() else len(self.refs)

    def insert_refs(self, refs, pos, clear=True):
        if not refs:
            return
        if len(self.refs)+len(refs)>MAX_PAGES:
            return self.host.error(f"Допустимо до {MAX_PAGES} страниц вместе с повторами.")
        self.refs[pos:pos] = refs
        if clear:
            self.input.set_checks(())
        self.at.setValue(0)
        self.rebuild(pos, len(refs))

    def transfer(self, moving, indices, pos):
        if not indices:
            return
        if not moving:
            if len(self.refs)+len(indices)>MAX_PAGES:
                return self.host.error("В результате допускается не более 500 страниц.")
            return self.insert_refs([self.input.model().items[i] for i in indices],pos,clear=self.input.checked.issubset(indices))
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
        if self.active is not None:
            self.active.previewing = False
        self.active = None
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
        for widget in (self.composer.browse,self.composer.tip,self.composer.clear):
            widget.setVisible(not split)
        self.composer.setVisible(not split)
        self.parts.setVisible(split)

    def dispose(self):
        self.parts.dispose()
        self.parts.renderer.reset(self.parts.session.cleanup)
        self.composer.renderer.reset(self.composer.session.cleanup)
