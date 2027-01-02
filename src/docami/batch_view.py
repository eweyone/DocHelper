"""Пакетная конвертация и редактор PDF. Одна очередь на запуск, выбор выходов после просмотра."""
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from PySide6.QtCore import Qt, QTimer, QSize
from PySide6.QtGui import QColor, QImage, QPixmap, QIcon, QShortcut, QKeySequence
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QFileDialog, QHeaderView, QLineEdit,
                               QMessageBox, QSizePolicy, QTableWidget, QTableWidgetItem, QWidget)

from .batch import Batch, blocking_rows, shared_formats
from .conversion import FORMATS, Result, copy_sources, formats
from .document_menu import FormatStrip, file_icon
from .files import ReportError
from .loading import Meter, Skeleton
from .pdf_operations import MAX_PAGES, PdfResult, page_count
from .progress import report, size_text
from .result_preview import PreviewDialog, read_page
from .widgets import Drop, box, button, label, row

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
        self.metadata = []
        self.queue = self.preview = None
        self.outputs = []
        self.timer = QTimer(self, interval=100)
        self.timer.timeout.connect(self.poll)
        layout = box(self, gap=9)
        self.edit = QWidget()
        layout.addWidget(self.edit, 1)
        body = box(self.edit, gap=9)
        if pdf:
            top = row(body)
            label(top, "Редактор PDF", "title")
            top.addStretch()
            self.merge = button(top, "Объединить", lambda: self.mode(False), "tab")
            self.split = button(top, "Разделить", lambda: self.mode(True), "tab")
            self.merge.setChecked(True)
        self.hint = label(body, "", "sub", True)
        self.drop = Drop()
        self.drop.files.connect(self.add)
        self.drop.setAccessibleName("Добавление PDF" if pdf else "Добавление файлов в очередь")
        body.addWidget(self.drop)
        line = box(self.drop, horizontal=True, pad=10, gap=12)
        names = {".pdf": "PDF"} if pdf else {k: k[1:].upper() for k in FORMATS if k not in (".jpg", ".doc")}
        self.strip = FormatStrip(names, captions=False)
        self.strip.setFixedWidth(54 if pdf else 245)
        line.addWidget(self.strip)
        self.prompt = label(line, "", "strong", True, 1)
        self.browse = button(line, "Добавить файлы", self.select, "browseFile", "folder")
        tools = row(body, 6)
        self.up = button(tools, "↑", lambda: self.move(-1))
        self.down = button(tools, "↓", lambda: self.move(1))
        for item, caption in ((self.up, "Переместить выше"), (self.down, "Переместить ниже")):
            item.setAccessibleName(caption)
            item.setToolTip(caption)
        self.remove = button(tools, "Убрать", self.remove_row)
        self.clear = button(tools, "Очистить", self.reset, "clearComparison")
        if pdf:
            self.pages = button(tools, "Страницы", self.show_input)
        tools.addStretch()
        if pdf:
            self.range_label = label(tools, "Страницы каждого PDF", "sub")
            self.ranges = QLineEdit()
            self.ranges.setAccessibleName("Диапазоны страниц каждого PDF")
            self.ranges.setPlaceholderText("По одной странице")
            self.ranges.setMaxLength(4096)
            self.ranges.setFixedWidth(210)
            tools.addWidget(self.ranges)
            self.ranges.textChanged.connect(self.validate)
        else:
            label(tools, "Общий формат", "sub")
            self.common = QComboBox()
            self.common.setAccessibleName("Формат для всех файлов")
            self.common.setMinimumWidth(178)
            tools.addWidget(self.common)
        self.inputs = table(["Исходный файл", "Страниц" if pdf else "Доступные форматы", "Состояние"])
        self.inputs.currentCellChanged.connect(self.update_selection)
        self.delete = QShortcut(QKeySequence.Delete, self.inputs)
        self.delete.setContext(Qt.WidgetWithChildrenShortcut)
        self.delete.activated.connect(self.remove_row)
        body.addWidget(self.inputs, 1)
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
        if not pdf:
            self.rebuild()
        self.mode(False)

    def mode(self, split):
        if self.pdf:
            self.split.setChecked(split)
            self.merge.setChecked(not split)
            self.ranges.setVisible(split)
            self.range_label.setVisible(split)
            self.start.setText("Разделить" if split else "Объединить")
            self.hint.setText((f"До 64 МиБ на файл и {MAX_PAGES} выходных страниц на исходник. "
                               "Оставьте поле пустым или задайте части через запятую, например 1–3, 5."
                               if split else f"Файлы объединяются сверху вниз. Всего до 64 МиБ и {MAX_PAGES} страниц."))
        else:
            self.hint.setText("Один формат для всех файлов. У каждого будет свой результат. "
                              "Индивидуальные настройки доступны в режиме «Один файл».")
        self.validate()

    def select(self):
        patterns = "*.pdf" if self.pdf else " ".join("*"+ext for ext in FORMATS)
        paths, _ = QFileDialog.getOpenFileNames(self.host, "Добавить файлы", "", f"Файлы ({patterns})")
        if paths:
            self.add(list(map(Path, paths)))

    def add(self, paths):
        if self.host.job:
            return
        if self.queue:
            return self.host.error("Сначала вернитесь к исходным файлам в пакетной обработке.")
        self.paths.extend(paths)
        self.rebuild()
        if self.pdf:
            self.start.setEnabled(False)
            self.skeleton.show()
            state = self.loading.begin("Проверка страниц PDF…")

            def inspect():
                data = []
                for i, path in enumerate(paths, 1):
                    try:
                        data.append((page_count(path, self.host.workspace), path.stat().st_size, ""))
                    except (ReportError, OSError) as exc:
                        data.append((0, 0, str(exc)))
                    report("Проверка страниц PDF", i, len(paths), "Файлов")
                return data

            def ready(data):
                self.metadata.extend(data)
                self.rebuild()

            def finish(failed):
                if failed:
                    del self.paths[len(self.metadata):]
                self.finish(failed)

            self.host.run(inspect, ready, finish, state)

    def reset(self):
        self.paths.clear()
        self.metadata.clear()
        if self.pdf:
            self.ranges.clear()
        self.rebuild()

    def remove_row(self):
        i = self.inputs.currentRow()
        if i >= 0:
            self.paths.pop(i)
            if self.pdf:
                self.metadata.pop(i)
            self.rebuild(min(i, len(self.paths)-1))

    def move(self, delta):
        i = self.inputs.currentRow()
        j = i + delta
        if i >= 0 and 0 <= j < len(self.paths):
            self.paths.insert(j, self.paths.pop(i))
            if self.pdf:
                self.metadata.insert(j, self.metadata.pop(i))
            self.rebuild(j)

    def update_formats(self):
        common = shared_formats(self.paths)
        previous = self.common.currentData()
        self.common.clear()
        for kind in common:
            self.common.addItem(TITLES[kind], kind)
        if previous in common:
            self.common.setCurrentIndex(self.common.findData(previous))
        if not common:
            self.common.addItem("Нет общего формата" if self.paths else "Добавьте файлы")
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
            if self.pdf:
                pages, size, error = self.metadata[i] if i < len(self.metadata) else (0, 0, "Проверка…")
                cell(self.inputs, i, 1, str(pages) if pages else "—")
                cell(self.inputs, i, 2, error or size_text(size))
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
                if i in conflicts or not kinds:
                    for j in range(3):
                        self.inputs.item(i, j).setBackground(QColor(220, 82, 50, 42))
        self.inputs.blockSignals(False)
        if self.paths:
            self.inputs.selectRow(current)
        self.validate()

    def update_selection(self):
        i = self.inputs.currentRow()
        self.up.setEnabled(i > 0)
        self.down.setEnabled(0 <= i < len(self.paths)-1)
        self.remove.setEnabled(i >= 0)
        self.clear.setEnabled(bool(self.paths))
        if self.pdf:
            self.pages.setEnabled(0 <= i < len(self.metadata) and not self.metadata[i][2])
        self.prompt.setText("Перетащите PDF сюда" if self.pdf else
                            "Общие форматы результата" if self.paths else "Перетащите файлы сюда")

    def validate(self):
        self.update_selection()
        count = len(self.paths)
        message = f"Файлов — {count}"
        valid = count > 0
        if self.pdf:
            split = self.split.isChecked()
            pages = sum(x[0] for x in self.metadata)
            total = sum(x[1] for x in self.metadata)
            try:
                if len(self.metadata) < count:
                    raise ReportError("Проверяем файлы…")
                if any(x[2] for x in self.metadata):
                    raise ReportError("Уберите файлы с ошибками и повторите выбор.")
                if not split and count < 2:
                    raise ReportError("Добавьте не менее двух PDF.")
                if not split and (pages > MAX_PAGES or total > 64*1024**2):
                    raise ReportError(f"Превышен предел объединения — {MAX_PAGES} страниц или 64 МиБ.")
                if split:
                    ranges = parse_ranges(self.ranges.text())
                    for i, (n, _, _) in enumerate(self.metadata):
                        if ranges and any(last > n for _, last in ranges):
                            raise ReportError(f"В файле № {i+1} всего {n} стр. Уточните диапазоны.")
                        if (sum(b-a+1 for a,b in ranges) if ranges else n) > MAX_PAGES:
                            raise ReportError(f"Выберите до {MAX_PAGES} страниц на файл.")
                message += f"   ·   Страниц — {pages}   ·   {size_text(total)}"
            except ReportError as exc:
                message = str(exc)
                valid = False
        elif not count:
            message = "Добавьте документы или изображения."
        else:
            valid = bool(self.common.currentData())
            if not valid:
                message = "Нет общего формата. Уберите несовместимые файлы или разделите пакет."
        self.start.setEnabled(valid)
        self.status.setText(message)

    def run(self):
        self.queue = Batch(self.host.workspace)
        if self.pdf:
            if self.merge.isChecked():
                self.queue.add_merge(self.paths)
            else:
                self.queue.add_split(self.paths, parse_ranges(self.ranges.text()))
        else:
            self.queue.add(self.paths, self.common.currentData())
        self.edit.setEnabled(False)
        if not self.pdf:
            self.host.conversion.single_mode.setEnabled(False)
            self.host.conversion.batch_mode.setEnabled(False)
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
            job = jobs[0] if self.pdf and self.merge.isChecked() else jobs[i]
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
        if not self.pdf:
            self.host.conversion.single_mode.setEnabled(True)
            self.host.conversion.batch_mode.setEnabled(True)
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
        for i, ((job, out), data) in enumerate(zip(self.outputs, samples)):
            name = out.stem + out.result.path.suffix if out else job.paths[0].name
            cell(self.results, i, 1, name, str(job.paths[0]))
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
        temp = TemporaryDirectory(dir=self.host.workspace)

        def prepare():
            copy, = copy_sources([path], Path(temp.name))
            page_count(copy, self.host.workspace)
            return Result(copy, "PDF"), read_page(copy)

        def show(data):
            output, page = data
            dialog = self.preview = PreviewDialog(self.host, output, path, page, None)
            dialog.finished.connect(lambda: temp.cleanup())
            dialog.finished.connect(dialog.deleteLater)
            dialog.open()

        def finish(failed):
            if failed:
                temp.cleanup()
            self.finish(failed)

        self.host.run(prepare, show, finish, self.loading.begin("Открываем страницы…"))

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
