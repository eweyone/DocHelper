"""Импорт страниц PDF без растеризации. Результаты живут в рабочей папке вызывающего."""
from contextlib import contextmanager, ExitStack
from dataclasses import dataclass
from itertools import groupby
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory

import pypdfium2 as pdf

from . import NAME
from .conversion import IMAGES, Result, copy_sources, images_to_pdf
from .pdf_runtime import pdf_lock, serialized
from .files import ReportError
from .progress import report

MAX_PAGES = 500
MAX_BYTES = 64 * 1024**2
MAX_PHOTOS = 150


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
        copies = copy_sources(paths, Path(source))
        stack.enter_context(pdf_lock)
        books = []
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


@serialized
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


@serialized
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


@dataclass(frozen=True, eq=False)
class Source:
    """Уникальный экземпляр — идентификатор неизменной копии на время сеанса."""
    path: Path
    copy: Path
    pages: int
    size: int
    stamp: tuple = ()

    @property
    def photo(self):
        return self.path.suffix.lower() in IMAGES


def check_inputs(sizes, photos):
    if photos > MAX_PHOTOS:
        raise ReportError(f"В сборке допускается до {MAX_PHOTOS} фотографий.")
    if sum(sizes) > MAX_BYTES:
        raise ReportError("Общий размер исходников превышает 64 МиБ.")


def source_stamp(path):
    stat = path.stat()
    identity = (stat.st_dev, stat.st_ino) if stat.st_ino else path.resolve()
    return identity, stat.st_size, stat.st_mtime_ns


def prepare_collection(paths, folder, existing, cancel):
    """Один снимок на файл, в том числе при повторном входе из конвертации."""
    by_path = {s.path: s.stamp for s in existing}
    known = {s.stamp[0]: s.stamp for s in existing}
    requested = {}
    new = []
    for path in map(Path, paths):
        if cancel.is_set():
            return None
        try:
            stamp = source_stamp(path)
        except OSError as exc:
            raise ReportError(f"{path.name} — {exc}") from exc
        identity = stamp[0]
        if by_path.get(path, stamp) != stamp or known.get(identity, stamp) != stamp:
            raise ReportError(f"{path.name} — файл изменился. В сборке осталась прежняя копия.")
        if identity not in known:
            new.append(path)
            known[identity] = stamp
            by_path[path] = stamp
        requested[identity] = None
    fresh = prepare_sources(new, folder, existing, cancel, expected=by_path)
    if fresh is None:
        return None
    sources = {s.stamp[0]: s for s in (*existing, *fresh)}
    return fresh, [sources[key] for key in requested]


def prepare_sources(paths, folder, existing=(), cancel=None, *, expected=None):
    """Добавляем весь выбор или ни одного файла. Служебные PDF не входят в лимит входов."""
    paths = list(map(Path, paths))
    photos = sum(s.photo for s in existing) + sum(p.suffix.lower() in IMAGES for p in paths)
    sizes = [s.size for s in existing]
    check_inputs(sizes, photos)
    sources = []
    with ExitStack() as cleanup:
        for i, path in enumerate(paths):
            if cancel and cancel.is_set():
                return None
            try:
                photo = path.suffix.lower() in IMAGES
                if not photo and path.suffix.lower() != ".pdf":
                    raise ReportError("Нужен PDF, JPG, JPEG или PNG.")
                stamp = expected[path] if expected else source_stamp(path)
                check_inputs([*sizes, stamp[1]], photos)
                with NamedTemporaryFile(dir=folder, suffix=".pdf", delete=False) as stream:
                    copy = Path(stream.name)
                    cleanup.callback(copy.unlink, missing_ok=True)
                    with path.open("rb") as src:
                        size = 0
                        while chunk := src.read(1024**2):
                            size += len(chunk)
                            check_inputs([*sizes, size], photos)
                            stream.write(chunk)
                if photo:
                    with TemporaryDirectory(dir=folder) as tmp:
                        image = copy.rename(Path(tmp)/("photo"+path.suffix.lower()))
                        images_to_pdf([image], copy)
                try:
                    pages = page_count(copy, folder)
                except ReportError as exc:
                    raise ReportError(str(exc).removeprefix(copy.name+" — ")) from exc
                if photo and pages != 1:
                    raise ReportError("Не удалось создать страницу из фотографии.")
                if size != stamp[1] or source_stamp(path) != stamp:
                    raise ReportError("Файл изменился во время чтения.")
                sources.append(Source(path, copy, pages, size, stamp))
                sizes.append(size)
            except (OSError, ReportError) as exc:
                raise ReportError(f"{path.name} — {exc}") from exc
            report("Подготовка источников", i+1, len(paths), "Файлов")
        if cancel and cancel.is_set():
            return None
        cleanup.pop_all()
    return sources


@serialized
def compose_pages(refs, folder, cancel=None):
    """Собираем проверенные снимки, индексы с нуля. Повторы занимают отдельные страницы."""
    refs = tuple(refs)
    if not 1 <= len(refs) <= MAX_PAGES:
        raise ReportError(f"Выберите от 1 до {MAX_PAGES} страниц.")
    sources = {source for source, _ in refs}
    check_inputs([s.size for s in sources], sum(s.photo for s in sources))
    if any(type(n) is not int or not 0 <= n < source.pages for source, n in refs):
        raise ReportError("Страница отсутствует в источнике.")
    try:
        with ExitStack() as cleanup, pdf.PdfDocument.new() as out:
            for source, group in groupby(refs, key=lambda pair: pair[0]):
                with pdf.PdfDocument(source.copy) as book:
                    for _, n in group:
                        if cancel and cancel.is_set():
                            return None
                        out.import_pages(book, [n])
                        report("Сборка PDF", len(out), len(refs), "Страниц")
            result = _write(out, folder, "сборка", len(refs), cleanup)
            if cancel and cancel.is_set():
                return None
            cleanup.pop_all()
            return result
    except pdf.PdfiumError as exc:
        raise ReportError("Не удалось перенести страницы. Проверьте источники PDF.") from exc
