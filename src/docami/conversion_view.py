"""Выбор формата, подготовка в рабочем каталоге и системный диалог сохранения."""
from pathlib import Path
from tempfile import TemporaryDirectory

from PySide6.QtCore import Qt, QObject
from PySide6.QtWidgets import QComboBox, QFileDialog, QMessageBox, QSizePolicy, QSpinBox, QWidget

from .appearance import Switch
from .batch_view import BatchPanel
from .convert_text import sheet_names
from .conversion import FORMATS, IMAGES, convert, formats
from .document_menu import FileRow, FormatStrip
from .loading import Meter
from .progress import report
from .result_preview import PreviewDialog, read_page
from .widgets import Drop, box, button, label, row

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
        self.modes = QWidget()
        layout.addWidget(self.modes)
        heading = box(self.modes, True)
        self.single_mode = button(heading, "Один файл", lambda: self.mode(False), "tab")
        self.batch_mode = button(heading, "Несколько файлов", lambda: self.mode(True), "tab")
        heading.addStretch()
        self.editor = button(heading, "Собрать один PDF", self.open_editor, "link", "doc")
        self.batch = BatchPanel(window)
        layout.addWidget(self.batch, 1)
        self.single = Drop()
        self.single.setObjectName("workspace")
        self.single.files.connect(self.pick)
        layout.addWidget(self.single, 1)
        layout = box(self.single, gap=9)
        self.mode(False)
        self.drop = FileRow("Исходный файл", self.select, self.clear)
        self.drop.files.connect(self.pick)
        layout.addWidget(self.drop)
        line = row(layout)
        label(line, "Формат результата", "strong", weight=1)
        self.target = QComboBox()
        self.target.setAccessibleName("Формат результата")
        self.target.setFixedWidth(212)
        self.target.activated.connect(lambda i: self.choose(self.target.itemData(i)))
        line.addWidget(self.target)
        names = {".docx":"Word", ".pdf":"PDF", ".xlsx":"Excel", ".txt":"TXT",
                 ".csv":"CSV", ".png":"PNG", ".jpeg":"JPEG"}
        self.examples = FormatStrip(names, selectable=True)
        self.examples.setFixedWidth(548)
        for kind in TITLES:
            self.examples.buttons[self.extension(kind)].clicked.connect(lambda checked=False, k=kind: self.choose(k))
        layout.addWidget(self.examples, 0, Qt.AlignCenter)
        self.empty = label(layout, "", "sub", True)
        right = row(layout, 12)
        self.range = QWidget()
        span = box(self.range, horizontal=True, gap=5)
        self.first = self.number(span, "Со страницы", 1, 150, 1)
        self.last = self.number(span, "по", 0, 150, 0)
        self.last.setSpecialValueText("конец")
        right.addWidget(self.range)
        self.quality_box = QWidget()
        self.quality = self.number(box(self.quality_box, horizontal=True), "Качество JPEG", 1, 100, 92)
        right.addWidget(self.quality_box)
        self.sheet = QComboBox()
        self.sheet.setAccessibleName("Лист Excel")
        self.sheet.currentIndexChanged.connect(self.invalidate)
        self.sheet.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        self.sheet.setMaximumWidth(420)
        self.sheet.currentTextChanged.connect(self.sheet.setToolTip)
        right.addWidget(self.sheet)
        self.orientation = QComboBox()
        self.orientation.addItems(["Ориентация из книги", "Книжная", "Альбомная"])
        self.orientation.currentIndexChanged.connect(self.invalidate)
        self.orientation.setAccessibleName("Ориентация страницы")
        right.addWidget(self.orientation)
        self.fit = Switch(right, "Уместить по ширине", False, lambda _: self.invalidate())
        self.displayed = Switch(right, "Как в Excel", True, self.mode_changed)
        self.keep_layout = Switch(right, "Сохранить вид страниц", True, self.mode_changed)
        right.addStretch()
        self.output = label(layout, "", "strong", True)
        self.hint = label(layout, "", "sub", True)
        self.status = label(layout, "", "sub", True)
        self.preview = self.page = None
        self.loading = Meter()
        layout.addWidget(self.loading)
        layout.addStretch()
        foot = row(layout)
        self.intro = label(foot, INTRO, "sub", True, 1)
        self.action = button(foot, "Конвертировать", self.run, "primary")
        self.clear()

    @staticmethod
    def extension(kind):
        return ".jpeg" if kind == "jpg" else "." + kind

    def mode(self, batch):
        self.single_mode.setChecked(not batch)
        self.batch_mode.setChecked(batch)
        self.single.setVisible(not batch)
        self.batch.setVisible(batch)
        self.editor.setVisible(not batch)

    def open_editor(self, paths=None):
        if paths is None:
            paths = self.paths if self.single_mode.isChecked() else self.batch.paths
        unsupported = [p for p in paths if p.suffix.lower() not in IMAGES | {".pdf"}]
        if unsupported:
            return self.window.error(f"{unsupported[0].name} — для сборки подходят PDF, JPEG и PNG. "
                                     "Сначала конвертируйте документ в PDF.")
        panel = self.window.pdf_editor
        if paths and panel.composer.sources:
            if QMessageBox.question(self.window, "Добавить в открытую сборку?",
                                    "В конец документа добавятся только те страницы, которых в нём ещё нет.",
                                    QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel) != QMessageBox.Yes:
                return
        self.window.pdf_link.click()
        panel.mode(False)
        panel.composer.add(list(paths), include=True)

    def number(self, line, caption, low, high, value):
        label(line, caption, "sub")
        field = QSpinBox()
        field.setAccessibleName(caption)
        field.setRange(low, high)
        field.setValue(value)
        field.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        line.addWidget(field)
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
        if len(paths) > 1:
            if all(p.suffix.lower() in IMAGES for p in paths):
                dialog = QMessageBox(self.window)
                dialog.setWindowTitle("Как обработать фотографии?")
                dialog.setText("Можно собрать один PDF или конвертировать каждое фото отдельно.")
                combine = dialog.addButton("Собрать один PDF", QMessageBox.AcceptRole)
                separate = dialog.addButton("Отдельные файлы", QMessageBox.ActionRole)
                dialog.addButton("Отмена", QMessageBox.RejectRole)
                dialog.exec()
                if dialog.clickedButton() == combine:
                    return self.open_editor(paths)
                if dialog.clickedButton() != separate:
                    return
            self.mode(True)
            self.batch.add(paths)
            return
        options = formats(paths)
        if paths and (not options or not paths[0].is_file()):
            return self.window.error("Выберите DOC, DOCX, PDF, XLSX, CSV, TXT, PNG или JPEG.")
        self.paths = paths
        self.orientation.setCurrentIndex(0)
        self.fit.setChecked(False)
        self.displayed.setChecked(True)
        self.keep_layout.setChecked(True)
        self.drop.display(paths[0] if paths else None)
        self.target.clear()
        for kind in options:
            if kind in TITLES:
                self.target.addItem(TITLES[kind], kind)
        if not paths:
            self.target.addItem("Добавьте файл")
        self.target.setEnabled(bool(paths))
        self.examples.setEnabled(bool(paths))
        self.examples.display([self.extension(k) for k in options if k in TITLES] if paths else self.examples.icons)
        self.empty.setVisible(not paths)
        self.first.setValue(1)
        self.last.setValue(0)
        self.sheet.clear()
        if paths and paths[0].suffix.lower() == ".xlsx":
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
        self.examples.group.setExclusive(False)
        for ext, option in self.examples.buttons.items():
            option.setChecked(bool(kind and ext == self.extension(kind)))
        self.examples.group.setExclusive(True)
        self.target.setCurrentIndex(self.target.findData(kind))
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
