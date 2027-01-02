"""Последовательная очередь одного сеанса. run, preview и save_selected вызываются в рабочем потоке."""
from collections import Counter
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from itertools import count
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event

from . import conversion
from .files import ReportError
from .pdf_operations import PdfResult, merge_pdf, pdf_inputs, split_pdf
from .progress import Progress, report


def shared_formats(paths):
    """Запрашиваем матрицу для каждого файла отдельно, включая наборы изображений."""
    if not paths:
        return ()
    variants = [conversion.formats([p]) for p in paths]
    return tuple(k for k in variants[0] if all(k in options for options in variants))


def blocking_rows(paths):
    """Группы с наименьшим числом исключений для доступных направлений. Ничего не удаляем."""
    variants = [conversion.formats([p]) for p in paths]
    targets = set().union(*variants)
    if not targets:
        return set(range(len(paths)))
    missing = [{i for i, row in enumerate(variants) if kind not in row} for kind in targets]
    smallest = min(map(len, missing))
    return set().union(*(group for group in missing if len(group) == smallest))


@dataclass(eq=False)
class Output:
    result: conversion.Result
    stem: str
    viewed: bool = False
    saved: Path | None = None
    error: str = ""

    def preview(self, index=0):
        from .result_preview import read_page
        try:
            page = read_page(self.result.path, index)
            if hasattr(page.content, "isNull") and page.content.isNull():
                raise ReportError("Пустое изображение.")
        except Exception as exc:
            self.viewed = False
            self.error = "Не удалось открыть предпросмотр. Проверьте результат."
            raise ReportError(self.error) from exc
        self.viewed = True
        self.error = ""
        return page

    def _save(self, folder):
        if self.saved:
            return
        for n in count(1):
            suffix = "" if n == 1 else f" ({n})"
            path = folder / (self.stem + suffix + self.result.path.suffix)
            if path.exists() or path.is_symlink():
                continue
            try:
                self.saved = conversion.save_result(self.result, path)
            except ReportError as exc:
                if isinstance(exc.__cause__, FileExistsError) or path.exists():
                    continue
                self.error = str(exc)
            except OSError:
                self.error = "Не удалось сохранить файл. Проверьте папку, доступ и свободное место."
            else:
                self.error = ""
            return


@dataclass(eq=False)
class Job:
    paths: tuple[Path, ...]
    kind: str | None
    options: dict = field(default_factory=dict)
    operation: str = "convert"
    status: str = "pending"
    error: str = ""
    outputs: list[Output] = field(default_factory=list)
    progress: Progress | None = None

    @property
    def formats(self):
        return conversion.formats(self.paths) if self.operation == "convert" else ("pdf",)

    @property
    def problem(self):
        if self.operation == "merge" and len(self.paths) < 2:
            return "Для объединения выберите хотя бы два PDF."
        if self.operation != "convert" and any(p.suffix.lower() != ".pdf" for p in self.paths):
            return "Для этой операции нужны файлы PDF."
        if not self.formats:
            return f"Формат {self.paths[0].suffix or 'без расширения'} не поддерживается."
        if not self.kind:
            return "Выберите формат результата."
        if self.kind not in self.formats:
            return f"Для {self.paths[0].name} недоступен формат {self.kind}."
        return ""

    def _convert(self, folder):
        # После конвертации нужны только сами результаты, включая ZIP без промежуточных PNG.
        with TemporaryDirectory(dir=folder) as temp:
            if self.paths[0].suffix.lower() == ".pdf":
                with pdf_inputs(self.paths, folder) as (_, copies):
                    result = conversion.convert(copies, self.kind, Path(temp), **self.options)
            else:
                result = conversion.convert(self.paths, self.kind, Path(temp), **self.options)
            result.path = result.path.rename(folder/result.path.name)
            return result

    def prepare(self, folder):
        if self.problem:
            raise ReportError(self.problem)
        if self.operation == "merge":
            results = [merge_pdf(self.paths, folder)]
        elif self.operation == "split":
            results = split_pdf(self.paths[0], folder, **self.options)
        else:
            results = [self._convert(folder)]
        stem = self.paths[0].stem[:100].rstrip(" .") or "Документ"
        for result in results:
            label = "-" + result.label if isinstance(result, PdfResult) else ""
            self.outputs.append(Output(result, stem + label))
        report("Готово", len(results), len(results), "Результатов")


class Batch(AbstractContextManager):
    def __init__(self, workspace=None):
        self._temp = TemporaryDirectory(dir=workspace)
        self._jobs = []
        self._cancel = Event()
        self._started = False
        self._closed = False

    def close(self):
        self._temp.cleanup()
        self._closed = True

    def __exit__(self, *exc):
        self.close()

    @property
    def jobs(self):
        return tuple(self._jobs)

    @property
    def common_formats(self):
        return shared_formats([job.paths[0] for job in self._jobs if job.operation == "convert"])

    def _editing(self):
        if self._started or self._closed:
            raise ReportError("Очередь уже запущена.")

    def add(self, paths, kind=None):
        self._editing()
        previous = next((job.kind for job in self._jobs if job.operation == "convert"), None)
        rows = [Job((Path(path),), None) for path in paths]
        options = shared_formats([j.paths[0] for j in self._jobs + rows if j.operation == "convert"])
        if kind is not None and kind not in options:
            raise ReportError("Этот формат недоступен для всего пакета.")
        self._jobs.extend(rows)
        selected = kind or (previous if previous in options else None)
        for job in self._jobs:
            if job.operation == "convert":
                job.kind = selected
        return rows

    def add_merge(self, paths):
        self._editing()
        row = Job(tuple(map(Path, paths)), "pdf", operation="merge")
        self._jobs.append(row)
        return row

    def add_split(self, paths, ranges=None):
        self._editing()
        if ranges is not None:
            ranges = tuple(ranges)
        rows = [Job((Path(p),), "pdf", {"ranges": ranges}, "split") for p in paths]
        self._jobs.extend(rows)
        return rows

    def remove(self, row):
        self._editing()
        self._jobs.remove(row)

    def move(self, old, new):
        self._editing()
        self._jobs.insert(new, self._jobs.pop(old))

    def move_input(self, row, old, new):
        self._editing()
        if row not in self._jobs or row.operation != "merge":
            raise ReportError("Выберите задание объединения PDF.")
        paths = list(row.paths)
        paths.insert(new, paths.pop(old))
        row.paths = tuple(paths)

    def choose(self, kind):
        self._editing()
        if kind not in self.common_formats:
            raise ReportError("Выберите формат, доступный для всех выбранных файлов.")
        for job in self._jobs:
            if job.operation == "convert":
                job.kind = kind

    def cancel(self):
        self._cancel.set()

    @property
    def summary(self):
        return Counter(job.status for job in self._jobs)

    @property
    def completed(self):
        return sum(job.status in ("ready", "failed") for job in self._jobs)

    def run(self):
        self._editing()
        kinds = {job.kind for job in self._jobs if job.operation == "convert"}
        if kinds and (len(kinds) != 1 or not kinds.issubset(self.common_formats)):
            raise ReportError("Для запуска нужен один общий формат всех файлов.")
        self._started = True
        for index, job in enumerate(self._jobs):
            if self._cancel.is_set():
                job.status = "cancelled"
                continue
            job.progress = Progress("Подготовка файла")
            job.status = "running"
            folder = Path(self._temp.name)/str(index)
            try:
                folder.mkdir()
                job.progress.track(lambda: job.prepare(folder))
            except ReportError as exc:
                job.error = str(exc)
            except OSError:
                job.error = "Проверьте исходный файл, права доступа и свободное место."
            except Exception as exc:
                job.error = f"Ошибка обработки ({type(exc).__name__}). Проверьте формат файла."
            job.status = "failed" if job.error else "ready"
        return self.summary

    def save_selected(self, outputs, folder):
        if self._closed:
            raise ReportError("Рабочая папка очереди уже закрыта.")
        if not folder:
            raise ReportError("Выберите папку для сохранения.")
        selected = tuple(outputs)
        known = {out for job in self._jobs for out in job.outputs}
        if any(out not in known or not out.viewed for out in selected):
            raise ReportError("Откройте предпросмотр каждого выбранного результата этой очереди.")
        folder = Path(folder).resolve()
        temporary = folder.is_relative_to(Path(self._temp.name).resolve())
        for out in selected:
            if temporary:
                out.error = "Выберите папку вне временного каталога задания."
            else:
                out._save(folder)
