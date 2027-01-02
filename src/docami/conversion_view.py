"""Выбор формата, подготовка в рабочем каталоге и системный диалог сохранения."""
from pathlib import Path
from tempfile import TemporaryDirectory

from PySide6.QtCore import Qt, QEvent, QObject
from PySide6.QtWidgets import QComboBox, QFileDialog, QListWidget, QSpinBox, QWidget

from .appearance import Switch
from .batch_view import BatchPanel
from .convert_text import sheet_names
from .conversion import FORMATS, convert, formats
from .document_menu import file_icon, FileName, FormatStrip
from .loading import Meter
from .progress import report
from .result_preview import PreviewDialog, read_page
from .widgets import Drop, box, button, label, panel, row

TITLES = {"pdf": "PDF", "docx": "Word (DOCX)", "txt": "Текст (TXT)",
          "csv": "CSV", "xlsx": "Excel", "png": "PNG", "jpg": "JPEG"}


def beta_badge(layout, button=None):
    badge = label(layout, "Beta", "betaBadge")
    badge.setAlignment(Qt.AlignCenter)
    badge.setFixedSize(29, 14)
    badge.setToolTip("Возможна нестабильная работа")
    if button is not None:
        badge.setAttribute(Qt.WA_TransparentForMouseEvents)
        button.setToolTip(badge.toolTip())
        button.setAccessibleDescription("Beta. " + badge.toolTip())


INTRO = "После конвертации проверьте результат в окне предпросмотра и нажмите «Сохранить»."


class Conversion(QObject):
    def __init__(self, window, layout):
        super().__init__(window)
        self.window = window
        layout.setSpacing(10)
        self.paths = []
        self.temp = self.result = self.kind = None
        self.saved = False
        heading = row(layout, 12)
        label(heading, "Конвертация документов", "title")
        beta_badge(heading)
        heading.addStretch()
        self.single_mode = button(heading, "Один файл / фото в PDF", lambda: self.mode(False), "tab")
        self.batch_mode = button(heading, "Пакетная обработка", lambda: self.mode(True), "tab")
        self.batch = BatchPanel(window)
        layout.addWidget(self.batch, 1)
        self.single = QWidget()
        layout.addWidget(self.single, 1)
        layout = box(self.single)
        self.mode(False)
        self.intro = label(layout, INTRO, "dropStatus", True)
        columns = row(layout, 18)
        layout.setStretchFactor(columns, 1)
        self.drop = Drop()
        self.drop.files.connect(self.pick)
        columns.addWidget(self.drop, 1)
        left = box(self.drop, pad=20, gap=12)
        top = row(left)
        label(top, "Исходный файл", "heading", weight=1)
        self.remove = button(top, "×", self.clear, "removeFile")
        self.remove.setAccessibleName("Убрать файлы")
        left.addStretch()
        self.art = label(left, "")
        names = {ext: ext[1:].upper() for ext in FORMATS if ext not in (".jpg", ".doc")}
        self.examples = FormatStrip(names, captions=False)
        self.format_title = label(left, "Доступные форматы результата", "sub")
        self.format_title.setAlignment(Qt.AlignCenter)
        strip = row(left, 0)
        strip.addStretch()
        strip.addWidget(self.examples, 100)
        strip.addStretch()
        self.name = FileName(left, "dropName")
        self.name.setFixedHeight(34)
        self.details = FileName(left, "sub")
        left.setStretchFactor(self.details, 0)
        for item in (self.name, self.art, self.details):
            item.setAlignment(Qt.AlignCenter)
        self.order = QListWidget()
        self.order.setDragDropMode(QListWidget.InternalMove)
        self.order.model().rowsMoved.connect(self.invalidate)
        self.order.setMaximumHeight(178)
        self.order.setAccessibleName("Порядок изображений в PDF")
        left.addWidget(self.order)
        left.addSpacing(16)
        self.browse = button(left, "", self.select, "browseFile", "folder")
        left.setAlignment(self.browse, Qt.AlignCenter)
        left.addStretch()
        right = self.right = panel(columns, weight=1, pad=18, gap=8)
        label(right, "Формат нового файла", "heading")
        self.empty = label(right, "Добавьте файл, чтобы увидеть доступные форматы.", "dropStatus", True, 1)
        self.empty.setAlignment(Qt.AlignCenter)
        self.choices = {}
        for kind, title in TITLES.items():
            item = button(right, "", lambda k=kind: self.choose(k), "choice")
            item.setAccessibleName(title)
            item.setCheckable(True)
            item.setFixedHeight(44)
            line = box(item, horizontal=True, pad=5)
            label(line, "").setPixmap(file_icon("."+kind, 29))
            label(line, title, "strong", weight=1)
            mark = label(line, "", "accent")
            self.choices[kind] = item, mark
        self.range = QWidget()
        span = box(self.range, horizontal=True, gap=5)
        self.first = self.number(span, "С", 1, 150, 1)
        self.last = self.number(span, "по", 0, 150, 0)
        self.last.setSpecialValueText("конец")
        right.addWidget(self.range)
        self.quality_box = QWidget()
        self.quality = self.number(box(self.quality_box, horizontal=True), "Качество JPEG", 1, 100, 92)
        right.addWidget(self.quality_box)
        self.sheet = QComboBox()
        self.sheet.setAccessibleName("Лист Excel")
        self.sheet.currentIndexChanged.connect(self.invalidate)
        right.addWidget(self.sheet)
        self.orientation = QComboBox()
        self.orientation.addItems(["Ориентация из книги", "Книжная", "Альбомная"])
        self.orientation.currentIndexChanged.connect(self.invalidate)
        self.orientation.setAccessibleName("Ориентация страницы")
        right.addWidget(self.orientation)
        self.fit = Switch(right, "Уместить по ширине", False, lambda _: self.invalidate())
        self.displayed = Switch(right, "Как в Excel", True, self.mode_changed)
        self.keep_layout = Switch(right, "Сохранить вид страниц", True, self.mode_changed)
        self.hint = label(right, "", "sub", True)
        right.addStretch()
        self.output = label(right, "", "strong", True)
        self.output.setTextFormat(Qt.PlainText)
        self.status = label(right, "", "sub", True)
        self.status.setTextFormat(Qt.PlainText)
        self.preview = self.page = None
        self.loading = Meter()
        right.addWidget(self.loading)
        self.action = button(right, "Конвертировать", self.run, "primary")
        self.clear()
        window.installEventFilter(self)
        self.resize_options()

    def mode(self, batch):
        self.single_mode.setChecked(not batch)
        self.batch_mode.setChecked(batch)
        self.single.setVisible(not batch)
        self.batch.setVisible(batch)

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Resize:
            self.resize_options()
        return False

    def resize_options(self):
        compact = self.window.height() < 710
        pad = 11 if compact else 18
        self.right.setContentsMargins(pad, pad, pad, pad)
        self.right.setSpacing(4 if compact else 8)
        for option, _ in self.choices.values():
            option.setFixedHeight(35 if compact else 44)
            option.layout().setContentsMargins(3, 0, 3, 0)

    def number(self, line, caption, low, high, value):
        label(line, caption, "sub")
        field = QSpinBox()
        field.setAccessibleName(caption)
        field.setRange(low, high)
        field.setValue(value)
        line.addWidget(field, 1)
        field.valueChanged.connect(self.invalidate)
        return field

    def invalidate(self):
        self.close_preview()
        self.page = None
        if self.temp:
            self.temp.cleanup()
        self.temp = self.result = None
        self.saved = False
        self.status.clear()
        self.hint.show()
        self.status.hide()
        self.action.setText("Конвертировать")
        self.intro.setText(INTRO)

    def clear(self):
        self.pick([])

    def select(self):
        patterns = " ".join("*"+ext for ext in FORMATS)
        files, _ = QFileDialog.getOpenFileNames(self.window, "Выберите документ или изображения",
                                                "", f"Поддерживаемые файлы ({patterns})")
        if files:
            self.pick([Path(p) for p in files])

    def pick(self, paths):
        options = formats(paths)
        if len(paths) > 1 and not options:
            self.mode(True)
            self.batch.add(paths)
            return
        if paths and (not options or len(paths)>150 or any(not p.is_file() for p in paths)):
            return self.window.error("Выберите DOC, DOCX, PDF, XLSX, CSV, TXT или до 150 изображений PNG и JPEG.")
        self.paths = paths
        self.order.clear()
        self.orientation.setCurrentIndex(0)
        self.fit.setChecked(False)
        self.displayed.setChecked(True)
        self.keep_layout.setChecked(True)
        single = len(paths)==1
        self.order.setVisible(len(paths)>1)
        self.name.setVisible(len(paths)<=1)
        self.remove.setVisible(bool(paths))
        self.drop.setProperty("attached", bool(paths))
        self.drop.highlight(False)
        self.art.setVisible(single)
        self.format_title.setVisible(bool(paths))
        targets = {".editable": ".docx", ".jpg": ".jpeg"}
        self.examples.display([targets.get("."+k, "."+k) for k in options] if paths else self.examples.icons)
        self.empty.setVisible(not paths)
        self.name.set_name(paths[0] if single else None)
        self.details.setToolTip("")
        self.details.set_value("DOC / DOCX, PDF, XLSX, CSV, TXT, PNG, JPEG")
        if single:
            self.art.setPixmap(file_icon(paths[0].suffix.lower(), 86))
            self.details.set_value(str(paths[0].parent))
            self.details.setToolTip(str(paths[0]))
        elif paths:
            self.details.set_value(f"Файлов — {len(paths)}. Перетащите для сортировки")
            for path in paths:
                self.order.addItem(path.name)
                item = self.order.item(self.order.count()-1)
                item.setData(Qt.UserRole, str(path))
                item.setToolTip(str(path))
        self.browse.setText("Заменить файл" if paths else "Выбрать файл")
        self.first.setValue(1)
        self.last.setValue(0)
        for key, (option, _) in self.choices.items():
            option.setVisible(key in options)
        self.sheet.clear()
        if single and paths[0].suffix.lower() == ".xlsx":
            self.choose(None)
            self.empty.setText("Читаем список листов…")
            self.empty.show()
            self.loading.begin("Читаем список листов…")
            self.window.run(lambda: sheet_names(paths[0]), self.show_sheets, self.finish)
        else:
            self.empty.setText("Добавьте файл, чтобы увидеть доступные форматы.")
            self.choose(options[0] if options else None)

    def show_sheets(self, names):
        self.empty.hide()
        self.sheet.addItem("Все видимые листы", None)
        for name in names:
            self.sheet.addItem(name, name)
        self.choose("pdf")

    def choose(self, kind):
        self.invalidate()
        self.kind = kind
        for key, (option, mark) in self.choices.items():
            option.setChecked(key == kind)
            mark.setText("●" if key == kind else "○")
        self.action.setEnabled(bool(kind))
        source = self.paths[0].suffix.lower() if kind else ""
        excel = source == ".xlsx"
        self.sheet.setVisible(excel)
        self.orientation.setVisible(excel and kind == "pdf")
        self.fit.setVisible(excel and kind == "pdf")
        self.displayed.setVisible(excel and kind in ("csv", "txt"))
        self.keep_layout.setVisible(source == ".pdf" and kind == "docx")
        if excel and self.sheet.count():
            self.sheet.model().item(0).setEnabled(kind == "pdf")
            if kind != "pdf" and self.sheet.currentIndex() == 0:
                self.sheet.setCurrentIndex(1)
        self.range.setVisible(source == ".pdf" and kind in ("jpg", "png"))
        self.quality_box.setVisible(kind == "jpg")
        self.update_hint()
        self.output.setText(self.paths[0].with_suffix("."+kind).name if kind else "")

    def mode_changed(self, checked):
        self.invalidate()
        self.update_hint()

    def update_hint(self):
        kind = self.kind
        source = self.paths[0].suffix.lower() if kind and self.paths else ""
        hint = ""
        if source == ".pdf":
            if kind == "docx":
                hint = ("Каждая страница станет изображением в Word. Текст нельзя редактировать."
                        if self.keep_layout.isChecked() else
                        "Только редактируемый текст. Оформление, рисунки и сканы не переносятся.")
            elif kind == "txt":
                hint = "Только текстовый слой. Сканированные фрагменты и оформление не переносятся."
            else:
                hint = "Одна страница — изображение, несколько — ZIP."
        elif kind == "pdf" and source in (".docx", ".xlsx"):
            hint = "При наличии Office используем его. Встроенный экспорт может изменить вёрстку."
        elif source == ".xlsx":
            hint = ("Даты и проценты сохранят вид из книги. Неподдерживаемые форматы заменятся числами."
                    if self.displayed.isChecked() else
                    "Исходные значения. Даты станут числами, проценты — долями единицы.")
        elif kind == "txt":
            hint = "Только текст без оформления."
        elif kind == "xlsx":
            hint = "Поля CSV будут сохранены как текст."
        if source == ".doc":
            hint = "Из DOC переносится основной текст без исходной вёрстки, рисунков и колонтитулов."
        self.hint.setText(hint)

    def run(self):
        if self.saved:
            self.clear()
            return
        if self.result:
            self.open_preview()
            return
        paths = self.paths
        if len(paths)>1:
            paths = [Path(self.order.item(i).data(Qt.UserRole)) for i in range(self.order.count())]
        self.temp = TemporaryDirectory(dir=self.window.workspace, ignore_cleanup_errors=True)
        folder = Path(self.temp.name)
        kind = self.kind
        if paths[0].suffix.lower() == ".pdf" and kind == "docx" and not self.keep_layout.isChecked():
            kind = "editable"
        params = dict(first=self.first.value(), last=self.last.value(), quality=self.quality.value(),
                      sheet=self.sheet.currentData(), orientation=self.orientation.currentIndex(),
                      fit=self.fit.isChecked(), displayed=self.displayed.isChecked())
        self.status.hide()
        self.action.setText("Конвертация…")
        self.suggested = paths[0]
        self.hint.hide()
        self.output.hide()
        self.action.hide()
        state = self.loading.begin("Подготовка файла…")

        def prepare():
            result = convert(paths, kind, folder, **params)
            report("Подготовка предпросмотра…")
            return result, read_page(result.path)

        self.window.run(prepare, self.ready, self.finish, state)

    def finish(self, failed):
        self.loading.hide()
        self.action.show()
        self.hint.show()
        self.output.show()
        if failed:
            if self.kind is None:
                self.clear()
            self.invalidate()
            self.status.show()
            self.status.setText("Не удалось выполнить операцию. Проверьте файл и повторите попытку.")

    def ready(self, prepared):
        self.result, self.page = prepared
        self.suggested = self.suggested.with_suffix(self.result.path.suffix)
        self.output.setText(self.suggested.name)
        self.intro.setText("Результат готов. Откройте предпросмотр, чтобы сохранить файл.")
        self.status.hide()
        self.action.setText("Открыть предпросмотр")
        self.open_preview()

    def close_preview(self):
        if self.preview:
            self.preview.close()
            self.preview.deleteLater()
            self.preview = None

    def open_preview(self):
        if not self.preview:
            self.preview = PreviewDialog(self.window, self.result, self.suggested, self.page, self.complete)
        self.preview.open()

    def complete(self, path):
        self.intro.setText("Файл сохранён. Оригинал не изменён.")
        self.hint.hide()
        self.output.setText(path.name)
        self.status.show()
        self.status.setText(f"{self.result.engine}  ·  {path.parent}")
        self.close_preview()
        self.page = None
        self.saved = True
        self.result = None
        self.temp.cleanup()
        self.temp = None
        self.action.setText("Конвертировать другой файл")
