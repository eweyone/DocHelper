"""Импорт страниц PDF без растеризации. Результаты живут в рабочей папке вызывающего."""
from contextlib import contextmanager, ExitStack
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory

import pypdfium2 as pdf

from . import NAME
from .conversion import Result, copy_sources
from .files import ReportError
from .progress import report

MAX_PAGES = 500


@dataclass
class PdfResult(Result):
    pages: int
    label: str
    warning: str = ("Проверьте страницы перед сохранением. Формы, закладки, ссылки, аннотации "
                    "и вложения могут измениться или исчезнуть. Исходные подписи не заверяют новый PDF.")


@contextmanager
def pdf_inputs(paths, folder):
    """Проверяем именно те копии, которые далее идут в обработку."""
    if not paths or any(p.suffix.lower() != ".pdf" or not p.is_file() for p in paths):
        raise ReportError("Выберите существующие файлы PDF.")
    with TemporaryDirectory(dir=folder) as source, ExitStack() as stack:
        books = []
        copies = copy_sources(paths, Path(source))
        for original, copy in zip(paths, copies, strict=True):
            if not copy.stat().st_size:
                raise ReportError(f"{original.name} — пустой файл PDF.")
            # Обёртка PdfDocument(path) не закрывает дескриптор при нуле страниц.
            handle = pdf.raw.FPDF_LoadDocument(str(copy).encode("utf-8"), None)
            if not handle:
                if pdf.raw.FPDF_GetLastError() in (pdf.raw.FPDF_ERR_PASSWORD, pdf.raw.FPDF_ERR_SECURITY):
                    raise ReportError(f"{original.name} — защищённый PDF не поддерживается.")
                raise ReportError(f"{original.name} — PDF повреждён или имеет неверный формат.")
            book = stack.enter_context(pdf.PdfDocument(handle))
            if pdf.raw.FPDF_GetSecurityHandlerRevision(book) >= 0:
                raise ReportError(f"{original.name} — защищённый PDF не поддерживается.")
            if not len(book):
                raise ReportError(f"{original.name} — в PDF нет страниц.")
            books.append(book)
        try:
            yield books, copies
        except pdf.PdfiumError as exc:
            raise ReportError("Не удалось перенести страницы. Проверьте целостность PDF.") from exc


def page_count(path, folder=None):
    """Число страниц до выбора диапазонов. При обработке проверяем вход заново."""
    with pdf_inputs([path], folder) as (books, _):
        return len(books[0])


def _write(book, folder, label, expected, cleanup):
    with NamedTemporaryFile(dir=folder, suffix=".pdf", delete=False) as stream:
        path = Path(stream.name)
        cleanup.callback(path.unlink, missing_ok=True)
        book.save(stream)
    with pdf.PdfDocument(path) as check:
        if len(check) != expected:
            raise ReportError("Число страниц в созданном PDF не совпадает с заданием.")
    return PdfResult(path, NAME, expected, label)


def merge_pdf(paths, folder):
    """Порядок путей задаёт порядок блоков страниц."""
    if len(paths) < 2:
        raise ReportError("Для объединения выберите хотя бы два PDF.")
    if len(paths) > MAX_PAGES:
        raise ReportError(f"За одно задание можно объединить до {MAX_PAGES} страниц.")
    with ExitStack() as cleanup, pdf_inputs(paths, folder) as (books, _), pdf.PdfDocument.new() as out:
        total = sum(map(len, books))
        if total > MAX_PAGES:
            raise ReportError(f"За одно задание можно объединить до {MAX_PAGES} страниц.")
        report("Объединение PDF", 0, total, "Страниц готово")
        for book in books:
            out.import_pages(book)
            report("Объединение PDF", len(out), total, "Страниц готово")
        result = _write(out, folder, "объединено", total, cleanup)
        cleanup.pop_all()
        return result


def split_pdf(path, folder, ranges=None):
    """Каждый диапазон (начало, конец) включителен. None означает по одной странице."""
    with ExitStack() as cleanup, pdf_inputs([path], folder) as (books, _):
        book = books[0]
        count = len(book)
        if ranges is None:
            if count > MAX_PAGES:
                raise ReportError(f"Выберите диапазоны суммарно до {MAX_PAGES} страниц.")
            ranges = [(n, n) for n in range(1, count+1)]
        else:
            ranges = list(ranges)
        if not ranges or any(not isinstance(pair, (tuple, list)) or len(pair) != 2
                             or any(type(n) is not int for n in pair)
                             or not 1 <= pair[0] <= pair[1] <= count for pair in ranges):
            raise ReportError(f"Проверьте диапазоны страниц от 1 до {count}.")
        total = sum(last-first+1 for first, last in ranges)
        if total > MAX_PAGES:
            raise ReportError(f"Выберите диапазоны суммарно до {MAX_PAGES} страниц.")
        results = []
        done = 0
        report("Разделение PDF", done, total, "Страниц готово")
        for first, last in ranges:
            label = f"{first:03}" if first == last else f"{first:03}-{last:03}"
            with pdf.PdfDocument.new() as out:
                out.import_pages(book, list(range(first-1, last)))
                results.append(_write(out, folder, label, last-first+1, cleanup))
            done += last-first+1
            report("Разделение PDF", done, total, "Страниц готово")
        cleanup.pop_all()
        return results
