"""Пакетная конвертация и редактор PDF. Одна очередь на запуск, выбор выходов после просмотра."""
from pathlib import Path
import re
from tempfile import TemporaryDirectory, mkdtemp

from PySide6.QtCore import Qt, QTimer, QSize
from PySide6.QtGui import QColor, QImage, QPixmap, QIcon, QShortcut, QKeySequence
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QFileDialog, QHeaderView, QLineEdit,
                               QMessageBox, QSizePolicy, QTableWidget, QTableWidgetItem, QWidget)

from .batch import Batch, blocking_rows, shared_formats
from .conversion import FORMATS, IMAGES, Result, formats
from .document_menu import FormatStrip, file_action, file_icon
from .files import ReportError
from .loading import Meter, Skeleton
from .pdf_operations import MAX_PAGES, PdfResult, Source, prepare_sources
from .page_strip import PageViewer, Renderer
from .progress import report, size_text
from .result_preview import PreviewDialog, read_page
from .widgets import Drop, box, button, icon, label, row

TITLES = {"pdf": "PDF", "docx": "Word (DOCX)", "editable": "Word · текст", "txt": "TXT",
          "csv": "CSV", "xlsx": "Excel", "png": "PNG", "jpg": "JPEG"}
EXTENSIONS = {"editable": ".docx", "jpg": ".jpeg"}
STATUS = {"pending": "В очереди", "ready": "Готово", "failed": "Ошибка", "cancelled": "Отменено",
          "running": "Обработка…"}


def table(headers):
    view = QTableWidget(0, len(headers))
    view.setObjectName("batchTable")
    view.setAccessibleName(headers[0])
    view.setHorizontalHeaderLabels(headers)
    view.verticalHeader().hide()
    view.verticalHeader().setDefaultSectionSize(42)
    view.setShowGrid(False)
    view.setEditTriggers(QAbstractItemView.NoEditTriggers)
    view.setSelectionBehavior(QAbstractItemView.SelectRows)
    view.setSelectionMode(QAbstractItemView.SingleSelection)
    view.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
    view.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
    view.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Ignored)
    view.setMinimumHeight(88)
    return view


def cell(view, i, j, text, tip=None):
    item = QTableWidgetItem(text)
    item.setToolTip(tip or text)
    view.setItem(i, j, item)
    return item


def parse_ranges(text):
    if not text.strip():
        return None
    pairs = []
    for part in text.split(","):
        match = re.fullmatch(r"\s*([0-9]{1,7})(?:\s*[-–]\s*([0-9]{1,7}))?\s*", part)
        if not match:
            raise ReportError("Укажите номера и диапазоны через запятую, например 1–3, 5.")
        first, last = int(match[1]), int(match[2] or match[1])
        if not 1 <= first <= last:
            raise ReportError("Нумерация с 1. Конец диапазона должен быть не меньше начала.")
        pairs.append((first, last))
    return pairs


def sample(output):
    """В списке остаётся только миниатюра или несколько строк, полный просмотр читается заново."""
    page = output.preview()
    content = page.content
    if isinstance(content, QImage):
        return content.scaled(112, 68, Qt.KeepAspectRatio, Qt.SmoothTransformation), page.count
    if isinstance(content, list):
        content = "\n".join("   ".join(row[:4])[:90] for row in content[:3])
    return "\n".join(content[:250].splitlines()[:3]) or "Нет текста", page.count


class BatchPanel(QWidget):
    def __init__(self, window, pdf=False):
        super().__init__()
        self.host = window
        self.pdf = pdf
        self.paths = []
        self.had_inputs = False
        self.metadata = []
        self.queue = self.preview = None
        self.outputs = []
        self.timer = QTimer(self, interval=100)
        self.timer.timeout.connect(self.poll)
        layout = box(self, gap=9)
        self.edit = Drop()
        self.edit.setObjectName("workspace")
        self.edit.files.connect(self.add)
        layout.addWidget(self.edit, 1)
        columns = box(self.edit, True, gap=10)
        body = box(gap=8)
        columns.addLayout(body, 3)
        self.drop = Drop()
        self.drop.files.connect(self.add)
        self.drop.setFixedHeight(66)
        self.drop.setAccessibleName("Добавление PDF" if pdf else "Добавление файлов в очередь")
        body.addWidget(self.drop)
        line = box(self.drop, horizontal=True, pad=12, gap=10)
        label(line, "").setPixmap(icon("folder", "#768ba2").pixmap(24, 24))
        label(line, "Перетащите PDF сюда" if pdf else "Перетащите файлы сюда", "strong", weight=1)
        self.browse = button(line, "Добавить PDF" if pdf else "Добавить файлы", self.select, "", "plus")
        tools = row(body, 8)
        if pdf:
            label(tools, "Исходные файлы", "strong", weight=1)
        self.clear = button(tools, "Очистить", self.reset, "clearComparison")
        if pdf:
            self.pages = button(tools, "Открыть крупно", self.show_input, "link")
        else:
            tools.addStretch()
            names = {k: k[1:].upper() for k in FORMATS if k not in (".jpg", ".doc")}
            self.strip = FormatStrip(names, captions=False)
            self.strip.setFixedWidth(258)
            tools.addWidget(self.strip)
            tools.addStretch()
            label(tools, "Общий формат", "strong")
            self.common = QComboBox()
            self.common.setAccessibleName("Формат для всех файлов")
            self.common.setMinimumWidth(204)
            self.common.currentIndexChanged.connect(self.validate)
            tools.addWidget(self.common)
        self.inputs = table(["Исходный файл", "Страниц" if pdf else "Доступные форматы", "Состояние", ""])
        header = self.inputs.horizontalHeader()
        header.setSectionResizeMode(3, QHeaderView.Fixed)
        self.inputs.setColumnWidth(3, 82)
        if pdf:
            header.setSectionResizeMode(1, QHeaderView.Fixed)
            self.inputs.setColumnWidth(1, 84)
        self.inputs.setIconSize(QSize(26, 26))
        self.inputs.currentCellChanged.connect(self.update_selection)
        self.delete = QShortcut(QKeySequence.Delete, self.inputs)
        self.delete.setContext(Qt.WidgetWithChildrenShortcut)
        self.delete.activated.connect(self.remove_row)
        body.addWidget(self.inputs, 1)
        if pdf:
            self.session = TemporaryDirectory(dir=window.workspace)
            self.renderer = Renderer(self)
            self.viewer = PageViewer(self.renderer, self.navigate)
            columns.addWidget(self.viewer, 2)
            label(body, "Разделить каждый PDF", "strong")
            options = row(body)
            self.method = QComboBox()
            self.method.setAccessibleName("Способ разделения")
            self.method.addItems(["По одной странице", "По диапазонам"])
            self.method.currentIndexChanged.connect(self.validate)
            options.addWidget(self.method)
            self.ranges = QLineEdit()
            self.ranges.setAccessibleName("Диапазоны страниц каждого PDF")
            self.ranges.setPlaceholderText("Например, 1–3, 5")
            self.ranges.setMaxLength(4096)
            options.addWidget(self.ranges, 1)
            self.ranges.textChanged.connect(self.validate)
            self.hint = label(body, f"До 64 МиБ и {MAX_PAGES} выходных страниц на исходник. "
                                    "Каждый диапазон станет отдельным PDF.", "sub", True)
        else:
            aside = row(body)
            self.hint = label(aside, "", "sub", True, 1)
            self.assemble = button(aside, "Собрать один PDF", lambda: self.host.conversion.open_editor(), "", "doc")
        self.skeleton = Skeleton()
        self.skeleton.setFixedHeight(12)
        body.addWidget(self.skeleton)
        self.done = QWidget()
        layout.addWidget(self.done, 1)
        result = box(self.done, gap=8)
        commands = row(result, 8)
        label(commands, "Предпросмотр результатов", "title")
        commands.addStretch()
        self.select_all = button(commands, "Выбрать все", lambda: self.check(True), "link")
        button(commands, "Снять выбор", lambda: self.check(False), "link")
        self.open_preview = button(commands, "Открыть крупно", self.open)
        self.results = table(["Сохранить", "Результат", "Предпросмотр", "Состояние"])
        self.results.horizontalHeader().setSectionResizeMode(0, QHeaderView.Fixed)
        self.results.setColumnWidth(0, 100)
        self.results.verticalHeader().setDefaultSectionSize(78)
        self.results.setIconSize(QSize(112, 68))
        self.results.itemChanged.connect(self.selection)
        self.results.currentCellChanged.connect(self.selection)
        self.results.cellActivated.connect(self.open)
        result.addWidget(self.results, 1)
        self.done.hide()
        self.warning = label(layout, PdfResult.warning if pdf else "", "sub", True)
        self.warning.setVisible(pdf)
        self.loading = Meter()
        layout.addWidget(self.loading)
        foot = row(layout)
        self.status = label(foot, "", "strong", True, 1)
        self.again = button(foot, "К исходным файлам", self.back)
        self.save = button(foot, "Сохранить", self.save_selected, "primary")
        self.cancel = button(foot, "Отменить следующие", self.stop)
        self.cancel.hide()
        self.start = button(foot, "Конвертировать", self.run, "primary")
        self.again.hide()
        self.save.hide()
        self.start.setText("Предпросмотр" if pdf else "Конвертировать")
        self.rebuild()

    def select(self):
        patterns = "*.pdf" if self.pdf else " ".join("*"+ext for ext in FORMATS)
        paths, _ = QFileDialog.getOpenFileNames(self.host, "Добавить файлы", "", f"Файлы ({patterns})")
        if paths:
            self.add(list(map(Path, paths)))

    def replace_row(self, i):
        patterns = "*.pdf" if self.pdf else " ".join("*"+ext for ext in FORMATS)
        name, _ = QFileDialog.getOpenFileName(self.host, "Заменить файл", str(self.paths[i].parent),
                                               f"Файлы ({patterns})")
        if name:
            self.add([Path(name)], replace=i)

    def add(self, paths, replace=None):
        if self.host.job:
            return
        if self.queue:
            return self.host.error("Сначала вернитесь к исходным файлам в пакетной обработке.")
        if not self.pdf:
            if replace is None:
                self.paths.extend(paths)
            else:
                self.paths[replace] = paths[0]
            self.rebuild(replace or 0)
            return
        self.start.setEnabled(False)
        self.skeleton.show()
        state = self.loading.begin("Проверка страниц PDF…")
        folder = Path(self.session.name)

        def inspect():
            data = []
            for i, path in enumerate(paths, 1):
                try:
                    if path.suffix.lower() != ".pdf":
                        raise ReportError("Для разделения нужен PDF.")
                    sub = Path(mkdtemp(dir=folder))
                    source, = prepare_sources([path], sub)
                    copy = source.copy.rename(sub/path.name)
                    data.append((Source(path, copy, source.pages, source.size), ""))
                except (ReportError, OSError) as exc:
                    cause = exc.__cause__ or exc
                    message = str(exc)
                    if isinstance(cause, OSError) and cause.filename == str(path):
                        if isinstance(cause, FileNotFoundError):
                            message = f"{path.name} — Файл не найден"
                        elif isinstance(cause, PermissionError):
                            message = f"{path.name} — Нет доступа к файлу"
                    data.append((None, message))
                report("Проверка страниц PDF", i, len(paths), "Файлов")
            return data

        def ready(data):
            if replace is None:
                self.paths.extend(paths)
                self.metadata.extend(data)
            elif data[0][1]:
                return self.host.error(data[0][1])
            else:
                self.release(self.metadata[replace][0])
                self.paths[replace] = paths[0]
                self.metadata[replace] = data[0]
            self.rebuild(replace or 0)

        self.host.run(inspect, ready, self.finish, state)

    def reset(self):
        self.paths.clear()
        if self.pdf:
            self.metadata.clear()
            self.viewer.show_page(None)
            self.renderer.reset(self.session.cleanup)
            self.session = TemporaryDirectory(dir=self.host.workspace)
            self.method.setCurrentIndex(0)
            self.ranges.clear()
        self.rebuild()

    def release(self, source):
        if source:
            self.viewer.show_page(None)
            self.renderer.reset(lambda: source.copy.unlink(missing_ok=True))

    def remove_row(self, index=None):
        i = self.inputs.currentRow() if index is None else index
        if i >= 0:
            self.paths.pop(i)
            if self.pdf:
                self.release(self.metadata.pop(i)[0])
            self.rebuild(min(i, len(self.paths)-1))

    def update_formats(self):
        common = shared_formats(self.paths)
        previous = self.common.currentData()
        reset = self.had_inputs
        self.had_inputs = bool(self.paths)
        self.common.blockSignals(True)
        self.common.clear()
        self.common.setPlaceholderText("Выберите формат")
        for kind in common:
            self.common.addItem(TITLES[kind], kind)
        if previous in common:
            self.common.setCurrentIndex(self.common.findData(previous))
        elif len(common) == 1 or not reset:
            self.common.setCurrentIndex(0)
        if not common:
            self.common.addItem("Нет общего формата" if self.paths else "Добавьте файлы")
            self.common.setCurrentIndex(0)
        self.common.blockSignals(False)
        self.common.setEnabled(bool(common))
        reasons = {}
        for ext in self.strip.icons:
            targets = [k for k in TITLES if EXTENSIONS.get(k, "."+k) == ext]
            blocked = [f"№ {i}  {p.name}" for i, p in enumerate(self.paths, 1)
                       if not any(k in formats([p]) for k in targets)]
            if blocked:
                reasons[ext] = "Не поддерживают этот результат\n" + "\n".join(blocked[:10])
                if len(blocked) > 10:
                    reasons[ext] += f"\nИ ещё {len(blocked)-10}"
        active = [EXTENSIONS.get(k, "."+k) for k in common]
        self.strip.display(active if self.paths else self.strip.icons, reasons)
        return blocking_rows(self.paths) if not common else set()

    def rebuild(self, current=0):
        conflicts = set() if self.pdf else self.update_formats()
        self.inputs.blockSignals(True)
        self.inputs.setRowCount(0)
        self.inputs.setRowCount(len(self.paths))
        for i, path in enumerate(self.paths):
            item = cell(self.inputs, i, 0, f"{i+1}.  {path.name}", str(path))
            ext = path.suffix.lower()
            if ext in FORMATS:
                item.setIcon(QIcon(file_icon(ext, 24)))
            actions = QWidget()
            line = box(actions, True, 2, 2)
            dark = self.host.property("dark")
            for key, text, callback in (("edit", "Заменить", self.replace_row), ("close", "Убрать", self.remove_row)):
                action = file_action(line, key, f"{text} файл {path.name}", lambda n=i, fn=callback: fn(n))
                action.setIcon(icon(key, "#95bfff" if dark else "#175da6", 18))
            self.inputs.setCellWidget(i, 3, actions)
            if self.pdf:
                source, error = self.metadata[i]
                cell(self.inputs, i, 1, str(source.pages) if source else "—")
                reason = error.removeprefix(path.name+" — ")
                cell(self.inputs, i, 2, reason if error else size_text(source.size), error)
                invalid = bool(error)
            else:
                kinds = formats([path])
                labels = dict.fromkeys(EXTENSIONS.get(k, "."+k)[1:].upper() for k in kinds)
                cell(self.inputs, i, 1, ", ".join(labels) or "—")
                reason = "Ожидает"
                if not kinds:
                    reason = f"Формат {ext or 'без расширения'} не поддерживается"
                elif i in conflicts:
                    reason = "Нет общего формата с остальными"
                elif conflicts:
                    reason = "Проверьте состав пакета"
                cell(self.inputs, i, 2, reason)
                invalid = i in conflicts or not kinds
            if invalid:
                for j in range(3):
                    self.inputs.item(i, j).setBackground(QColor(220, 82, 50, 42))
        self.inputs.blockSignals(False)
        if self.paths:
            self.inputs.setCurrentCell(current, 0)
        self.validate()

    def update_selection(self):
        self.clear.setEnabled(bool(self.paths))
        if self.pdf:
            i = self.inputs.currentRow()
            source = self.metadata[i][0] if 0 <= i < len(self.metadata) else None
            self.pages.setEnabled(bool(source))
            if not source:
                self.viewer.show_page(None)
            elif not self.viewer.key or self.viewer.key[0] is not source:
                self.viewer.show_page((source, 0), 0, source.pages)

    def navigate(self, delta):
        source, n = self.viewer.key
        self.viewer.show_page((source, n+delta), n+delta, source.pages)

    def validate(self):
        self.update_selection()
        count = len(self.paths)
        message = f"Файлов — {count}"
        valid = count > 0
        if self.pdf:
            custom = bool(self.method.currentIndex())
            self.ranges.setEnabled(custom)
            try:
                if any(error for _, error in self.metadata):
                    raise ReportError("Замените или уберите файлы с ошибками.")
                ranges = parse_ranges(self.ranges.text()) if custom else None
                if custom and not ranges:
                    raise ReportError("Укажите диапазоны страниц.")
                for i, (source, _) in enumerate(self.metadata):
                    if ranges and any(last > source.pages for _, last in ranges):
                        raise ReportError(f"В файле № {i+1} всего {source.pages} стр. Уточните диапазоны.")
                    if (sum(b-a+1 for a,b in ranges) if ranges else source.pages) > MAX_PAGES:
                        raise ReportError(f"Выберите до {MAX_PAGES} страниц на файл.")
                pages = sum(s.pages for s, _ in self.metadata)
                message += f"   ·   Страниц — {pages}   ·   Результатов — {count*len(ranges) if ranges else pages}"
            except ReportError as exc:
                message = str(exc)
                valid = False
        else:
            kind = self.common.currentData()
            valid = bool(kind)
            self.strip.mark(EXTENSIONS.get(kind, "."+kind) if kind else None)
            tip = "Один формат для всех файлов. У каждого будет свой результат."
            if not count:
                message = "Добавьте документы или изображения."
            elif not self.common.itemData(0):
                message = "Нет общего формата. Замените или уберите несовместимые файлы."
                names = [self.paths[i].name for i in sorted(blocking_rows(self.paths))]
                tip = "Проверьте совместимость — " + ", ".join(names[:3])
                if len(names) > 3:
                    tip += f" и ещё {len(names)-3}"
            elif not valid:
                message = "Выберите общий формат заново."
            else:
                message += f"   ·   Отдельных результатов — {count}   ·   {TITLES[kind]}"
                if all(p.suffix.lower() in IMAGES for p in self.paths):
                    tip = "Нужен один документ из фотографий? В редакторе можно изменить порядок и добавить страницы PDF."
            self.hint.setToolTip(tip)
            self.hint.setText(tip if len(tip) <= 135 else tip[:132]+"…")
        self.start.setEnabled(valid)
        self.status.setText(message)

    def modes(self):
        return self.host.pdf_editor.modes if self.pdf else self.host.conversion.modes

    def run(self):
        self.queue = Batch(self.host.workspace)
        if self.pdf:
            ranges = parse_ranges(self.ranges.text()) if self.method.currentIndex() else None
            self.queue.add_split([s.copy for s, _ in self.metadata], ranges)
        else:
            self.queue.add(self.paths, self.common.currentData())
        self.edit.setEnabled(False)
        self.modes().setEnabled(False)
        self.start.hide()
        self.cancel.setEnabled(True)
        self.cancel.setVisible(len(self.queue.jobs) > 1)
        self.skeleton.show()
        self.loading.begin("Подготовка очереди…")
        self.poll()
        self.timer.start()
        self.host.run(self.queue.run, self.prepare_previews, self.finish, lock_pages=False)

    def poll(self):
        jobs = self.queue.jobs
        # После отмены обновляем строки, но оставляем пояснение до окончания задания.
        if self.cancel.isEnabled() or not self.timer.isActive():
            self.status.setText(f"Обработано — {self.queue.completed} из {len(jobs)}")
        for i in range(len(self.paths)):
            job = jobs[i]
            text = job.error or STATUS[job.status]
            if job.status == "running" and job.progress:
                self.loading.state = job.progress
                title, done, total, _ = job.progress.value
                text = title + (f" · {100*done//total} %" if total else "")
            self.inputs.item(i, 2).setText(text)

    def stop(self):
        self.queue.cancel()
        self.cancel.setEnabled(False)
        self.status.setText("Завершаем текущее задание…")

    def finish(self, failed):
        self.timer.stop()
        self.skeleton.hide()
        self.loading.hide()
        self.cancel.hide()
        self.edit.setEnabled(True)
        self.modes().setEnabled(True)
        if self.pdf and not self.queue:
            self.validate()
        if failed and not self.edit.isHidden():
            self.back()

    def prepare_previews(self, summary):
        self.poll()
        self.skeleton.show()
        state = self.loading.begin("Подготовка предпросмотра…")
        self.outputs = [(job, out) for job in self.queue.jobs for out in job.outputs or [None]]

        def previews():
            samples = []
            for i, (_, out) in enumerate(self.outputs, 1):
                try:
                    samples.append(sample(out) if out else None)
                except ReportError:
                    samples.append(None)
                report("Предпросмотр", i, len(self.outputs), "Проверено")
            return samples

        self.host.run(previews, self.ready, self.finish, state)

    def ready(self, samples):
        self.edit.hide()
        self.done.show()
        self.again.show()
        self.save.show()
        self.results.blockSignals(True)
        self.results.setRowCount(len(samples))
        originals = {job.paths[0]: path for job, path in zip(self.queue.jobs, self.paths)}
        for i, ((job, out), data) in enumerate(zip(self.outputs, samples)):
            name = out.stem + out.result.path.suffix if out else job.paths[0].name
            cell(self.results, i, 1, name, str(originals[job.paths[0]]))
            chosen = cell(self.results, i, 0, "")
            if data:
                chosen.setCheckState(Qt.Checked)
                content, count = data
                if isinstance(content, QImage):
                    item = cell(self.results, i, 2, f"{count} стр." if count > 1 or out.result.path.suffix == ".pdf" else "")
                    pix = QPixmap.fromImage(content)
                    icon = QIcon(pix)
                    icon.addPixmap(pix, QIcon.Selected)
                    item.setIcon(icon)
                else:
                    cell(self.results, i, 2, content)
            else:
                chosen.setFlags(Qt.NoItemFlags)
                cell(self.results, i, 2, "—")
            cell(self.results, i, 3, job.error or (out.error if out else "") or STATUS[job.status])
        self.results.blockSignals(False)
        self.results.selectRow(next((i for i, data in enumerate(samples) if data), 0))
        self.selection()

    def check(self, selected):
        self.results.blockSignals(True)
        for i, (_, out) in enumerate(self.outputs):
            if out and out.viewed and not out.saved:
                self.results.item(i, 0).setCheckState(Qt.Checked if selected else Qt.Unchecked)
        self.results.blockSignals(False)
        self.selection()

    def selected(self):
        return [out for i, (_, out) in enumerate(self.outputs) if out and out.viewed and not out.saved
                and self.results.item(i, 0).checkState() == Qt.Checked]

    def selection(self):
        if not self.outputs:
            return
        i = self.results.currentRow()
        self.open_preview.setEnabled(i >= 0 and bool(self.outputs[i][1]))
        count = len(self.selected())
        self.save.setEnabled(bool(count))
        self.save.setText(f"Сохранить ({count})")
        saved = sum(bool(out and out.saved) for _, out in self.outputs)
        errors = sum(bool(job.error or (out and out.error)) for job, out in self.outputs)
        cancelled = self.queue.summary["cancelled"]
        text = f"Результатов — {sum(bool(o) for _, o in self.outputs)}   ·   Сохранено — {saved}"
        if errors:
            text += f"   ·   Ошибок — {errors}"
        if cancelled:
            text += f"   ·   Отменено — {cancelled}"
        self.status.setText(text)

    def show_input(self):
        path = self.paths[self.inputs.currentRow()]
        source, index = self.viewer.key

        def show(page):
            dialog = self.preview = PreviewDialog(self.host, Result(source.copy, "PDF"), path, page, None, index=index)
            dialog.finished.connect(dialog.deleteLater)
            dialog.open()

        self.host.run(lambda: read_page(source.copy, index), show, self.finish,
                      self.loading.begin("Открываем страницы…"))

    def open(self):
        i = self.results.currentRow()
        if i < 0 or self.host.job:
            return
        job, out = self.outputs[i]
        if not out:
            return

        def show(page):
            path = job.paths[0].with_name(out.stem + out.result.path.suffix)
            dialog = self.preview = PreviewDialog(self.host, out.result, path, page, None)
            dialog.back.setText("К результатам")
            dialog.finished.connect(dialog.deleteLater)
            dialog.open()

        def finish(failed):
            self.finish(failed)
            if not out.saved:
                choice = self.results.item(i, 0)
                if failed:
                    choice.setCheckState(Qt.Unchecked)
                    choice.setFlags(Qt.NoItemFlags)
                else:
                    choice.setFlags(Qt.ItemIsSelectable | Qt.ItemIsEnabled | Qt.ItemIsUserCheckable)
                    if not choice.data(Qt.CheckStateRole):
                        choice.setCheckState(Qt.Unchecked)
                cell(self.results, i, 3, out.error or STATUS[job.status])
            self.selection()

        self.host.run(out.preview, show, finish, self.loading.begin("Открываем результат…"))

    def save_selected(self):
        outputs = self.selected()
        folder = QFileDialog.getExistingDirectory(self.host, "Сохранить выбранные файлы", str(self.paths[0].parent))
        if not folder:
            return
        state = self.loading.begin("Сохранение файлов…")
        self.host.run(lambda: self.queue.save_selected(outputs, folder), self.saved, self.finish, state)

    def saved(self, _):
        self.results.blockSignals(True)
        for i, (_, out) in enumerate(self.outputs):
            if out and out.saved:
                cell(self.results, i, 3, "Сохранено\n" + out.saved.name, str(out.saved))
                self.results.item(i, 0).setCheckState(Qt.Unchecked)
                self.results.item(i, 0).setFlags(Qt.NoItemFlags)
            elif out and out.error:
                cell(self.results, i, 3, out.error)
        self.results.blockSignals(False)
        self.selection()

    def dispose(self):
        if self.queue:
            self.queue.close()
            self.queue = None

    def back(self):
        if self.done.isVisible() and any(o and not o.saved and o.viewed for _, o in self.outputs):
            if QMessageBox.question(self.host, "Вернуться к исходным файлам?",
                                    "Несохранённые результаты будут удалены из временной папки. Продолжить?",
                                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                return
        self.outputs.clear()
        self.results.setRowCount(0)
        self.dispose()
        self.done.hide()
        self.again.hide()
        self.save.hide()
        self.edit.show()
        self.start.show()
        self.rebuild()
