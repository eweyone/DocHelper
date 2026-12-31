"""Выбор и предпросмотр экспорта сравнения без повторного чтения документов."""
from pathlib import Path
from tempfile import TemporaryDirectory

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog

from . import NAME
from .appearance import Switch
from .change_info import CATEGORIES, NEW, OLD
from .comparison_data import PALETTE, collect
from .comparison_export import write_comparison
from .conversion import Result
from .document_menu import FormatStrip
from .loading import Meter
from .progress import report
from .result_preview import Page, PreviewDialog, ROWS, read_page
from .widgets import box, button, label, panel, row


def build_preview(target, names, docs, changes, sheets, categories, fragments):
    data = collect(names, docs, changes, sheets, categories=categories, fragments=fragments)
    write_comparison(data, target)
    report("Подготовка предпросмотра…")
    if target.suffix == ".pdf":
        return read_page(target)
    rows = [item.values(i, fragments) for i, item in enumerate(data.entries[:ROWS], 1)]
    colors = [{2: PALETTE[r[2]], 4: OLD, 5: NEW} for r in rows]
    return Page(rows, caption=f"В предпросмотре — {len(rows)} из {len(data.entries)}",
                headers=data.columns, colors=colors)


class ExportDialog(QDialog):
    def __init__(self, page):
        super().__init__(page.window)
        self.page = page
        self.host = page.window
        self.temp = self.preview = None
        self.setWindowTitle(NAME + " · Экспорт")
        self.setObjectName("preview")
        self.setProperty("dark", self.host.property("dark"))
        self.resize(540, 500)
        root = box(self, pad=20, gap=12)
        label(root, "Экспорт результатов", "title")
        result = page.parallel.result
        self.sheets = result.sheets if result else []
        total = sum(len(s.changes) for s in self.sheets) if result else len(page.all_changes)
        label(root, f"Найдено отличий — {total}", "sub")
        self.formats = FormatStrip({".html": "HTML", ".xlsx": "Excel", ".pdf": "PDF"}, selectable=True)
        root.addWidget(self.formats)
        self.formats.buttons[".html"].setChecked(True)
        self.formats.group.buttonToggled.connect(self.describe)
        self.caption = label(root, "", "sub")
        self.describe()
        settings = panel(root, pad=14, gap=2)
        self.visible = Switch(settings, f"Только видимые ({len(page.changes)} из {total})", False, self.dispose)
        self.visible.setEnabled(total != len(page.changes))
        self.fragments = Switch(settings, "Включить фрагменты текста", True, self.dispose)
        label(settings, "В файле останутся имена документов. Фрагменты могут содержать личные данные.",
              "sub", True)
        root.addStretch()
        self.loading = Meter()
        root.addWidget(self.loading)
        controls = row(root)
        self.cancel = button(controls, "Отмена", self.reject, "link")
        controls.addStretch()
        self.action = button(controls, "Предпросмотр", self.prepare, "primary")
        self.action.setDefault(True)
        self.finished.connect(self.dispose)

    @property
    def extension(self):
        return next(key for key, option in self.formats.buttons.items() if option.isChecked())

    def describe(self):
        self.dispose()
        self.caption.setText({".html": "Для просмотра в браузере без интернета.",
                              ".xlsx": "Таблица с фильтрами по столбцам.",
                              ".pdf": "Для печати на листах A4."}[self.extension])

    def dispose(self):
        if self.preview:
            self.preview.deleteLater()
            self.preview = None
        if self.temp:
            self.temp.cleanup()
            self.temp = None

    def prepare(self):
        if self.host.job:
            return
        self.dispose()
        self.temp = TemporaryDirectory(dir=self.host.workspace, ignore_cleanup_errors=True)
        target = Path(self.temp.name)/("result"+self.extension)
        p = self.page
        names = tuple(path.name for path in p.paths)
        docs = tuple(view.document for view in p.views)
        categories = tuple(c for c in CATEGORIES if p.bar.filters[c].isChecked()) if self.visible.isChecked() else CATEGORIES
        args = (target, names, docs, p.all_changes, self.sheets, categories, self.fragments.isChecked())
        self.setEnabled(False)
        state = self.loading.begin("Готовим экспорт…")

        def ready(first):
            suggested = p.paths[0].with_name("Docami — сравнение"+target.suffix)
            self.preview = PreviewDialog(self.host, Result(target, NAME), suggested, first, self.saved)
            self.preview.setParent(self, Qt.Dialog)
            self.preview.open()

        self.host.run(lambda: build_preview(*args), ready, self.finish, state)

    def finish(self, failed):
        self.loading.hide()
        self.setEnabled(True)
        if failed:
            self.dispose()

    def saved(self, path):
        self.page.hint.setText("Результаты сохранены · "+path.name)
        self.accept()

    def reject(self):
        if not self.host.job:
            super().reject()
