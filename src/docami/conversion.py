"""Локальная конвертация. Каждое задание пишет только в свой временный каталог."""
import csv
from dataclasses import dataclass
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
from xml.etree.ElementTree import ParseError
from xml.sax.saxutils import escape
from zipfile import ZipFile, BadZipFile

from PySide6.QtCore import Qt, QSizeF
from PySide6.QtGui import QImage, QImageReader, QPageLayout, QPainter, QPdfWriter, QTextDocument

from . import ROOT, NAME, office
from .pdf_runtime import pdf_lock, serialized
from .convert_text import csv_to_excel, export_sheet, sheet_names, sheets, text_from_word, text_to_word
from .document_diff import read_document
from .files import ReportError
from .grid_diff import read_lines
from .progress import report, copy_with_progress
from .legacy_word import read_doc
from .pdf_copy import pdf_to_word
from .word_preview import word_pdf

IMAGES = {".png", ".jpg", ".jpeg"}
FORMATS = {
    ".doc": ("docx", "pdf", "txt"), ".docx": ("pdf", "txt"), ".pdf": ("docx", "editable", "txt", "png", "jpg"),
    ".xlsx": ("pdf", "csv", "txt"), ".txt": ("docx", "pdf"), ".csv": ("xlsx",),
    ".png": ("pdf", "jpg"), ".jpg": ("pdf", "png"), ".jpeg": ("pdf", "png"),
}


@dataclass
class Result:
    path: Path
    engine: str


def formats(paths):
    if len(paths) == 1:
        return FORMATS.get(paths[0].suffix.lower(), ())
    if paths and all(p.suffix.lower() in IMAGES for p in paths):
        return ("pdf",)
    return ()


def load_image(path):
    reader = QImageReader(str(path))
    try:
        reader.setAutoTransform(True)
        size = reader.size()
        if not size.isValid() or size.width()*size.height() > 40000000:
            raise ReportError("Проверьте изображение. Допустимо до 40 мегапикселей.")
        image = reader.read()
    finally:
        del reader
    if image.isNull():
        raise ReportError("Не удалось прочитать изображение.")
    return image


def save_image(image, target, quality=92):
    if target.suffix == ".jpg" and image.hasAlphaChannel():
        canvas = QImage(image.size(), QImage.Format_RGB32)
        canvas.fill(Qt.white)
        with QPainter(canvas) as p:
            p.drawImage(0, 0, image)
        image = canvas
    if not image.save(str(target), None, quality if target.suffix == ".jpg" else -1):
        raise ReportError("Не удалось записать изображение.")


def images_to_pdf(paths, target):
    writer = QPdfWriter(str(target))
    writer.setResolution(150)
    with QPainter(writer) as painter:
        for index, path in enumerate(paths):
            report("Создание PDF", index, len(paths), "Изображений готово")
            image = load_image(path)
            if index and not writer.newPage():
                raise ReportError("Не удалось добавить страницу PDF.")
            size = image.size().scaled(writer.width(), writer.height(), Qt.KeepAspectRatio)
            box = image.rect()
            box.setSize(size)
            box.moveCenter(painter.viewport().center())
            painter.drawImage(box, image)
        report("Создание PDF", len(paths), len(paths), "Изображений готово")


def simple_pdf(path, target, sheet, orientation, fit):
    writer = QPdfWriter(str(target))
    writer.setResolution(96)
    if orientation == 2:
        writer.setPageOrientation(QPageLayout.Landscape)
    doc = QTextDocument()
    doc.documentLayout().setPaintDevice(writer)
    doc.setPageSize(QSizeF(writer.width(), writer.height()))
    if path.suffix == ".txt":
        doc.setPlainText("\n".join(read_lines(path)[0]))
    else:
        html = []
        total = 0
        for name, rows in sheets(path, sheet):
            total += sum(map(len, rows))
            if total > 25000 or any(len(row) > 24 for row in rows):
                raise ReportError("Для встроенного экспорта в PDF уменьшите таблицу или выберите CSV.")
            if html:
                html.append('<br style="page-break-before:always">')
            html.append(f'<h3>{escape(name)}</h3><table border="1" cellspacing="0" cellpadding="3">')
            for row in rows:
                html.append("<tr>"+"".join(f"<td>{escape(v)}</td>" for v in row)+"</tr>")
            html.append("</table>")
        doc.setHtml("".join(html))
        if fit and doc.idealWidth() > writer.width():
            # QTextDocument масштабирует заданную страницу до области печати.
            scale = doc.idealWidth()/writer.width()
            doc.setPageSize(QSizeF(doc.idealWidth(), writer.height()*scale))
        if doc.idealWidth() > doc.pageSize().width()+1:
            raise ReportError("Таблица не помещается на странице. Выберите CSV.")
    if doc.pageCount() > 500:
        raise ReportError("Более 500 страниц. Разделите документ на части.")
    doc.print_(writer)


@serialized
def pdf_text(path):
    import pypdfium2 as pdf
    lines = []
    with pdf.PdfDocument(path) as book:
        if len(book) > 500:
            raise ReportError("Для извлечения текста выберите PDF до 500 страниц.")
        for index, page in enumerate(book):
            report("Извлечение текста", index, len(book), "Страниц готово")
            text = page.get_textpage()
            if text.count_chars() > 100000:
                raise ReportError("На странице слишком много символов.")
            lines.append(text.get_text_bounded().replace("\r\n", "\n"))
            text.close()
            page.close()
            report("Извлечение текста", index+1, len(book), "Страниц готово")
    if not any(line.strip() for line in lines):
        raise ReportError("В PDF нет текстового слоя. Для скана выберите Word со страницами-картинками.")
    return "\n\n".join(lines)


def pdf_images(source, target, first, last, quality):
    doc = read_document(source)
    last = last or len(doc.pages)
    if not 1 <= first <= last <= len(doc.pages):
        raise ReportError(f"Проверьте диапазон. В PDF страниц — {len(doc.pages)}.")
    pages = []
    for n in range(first, last+1):
        report("Сохранение страниц", n-first, last-first+1, "Страниц готово")
        page = target.with_stem(f"page-{n:03}")
        if page.suffix == ".png":
            page.write_bytes(doc.pages[n-1])
        else:
            save_image(QImage.fromData(doc.pages[n-1]), page, quality)
        pages.append(page)
        report("Сохранение страниц", n-first+1, last-first+1, "Страниц готово")
    if len(pages) == 1:
        return pages[0]
    report("Упаковка изображений…")
    with ZipFile(target.with_suffix(".zip"), "w") as archive:
        for page in pages:
            archive.write(page, page.name)
    return target.with_suffix(".zip")


def copy_sources(paths, folder):
    copies = []
    total = 0
    for i, original in enumerate(paths):
        report("Подготовка файлов", i, len(paths), "Скопировано")
        total += original.stat().st_size
        if total > 64*1024**2:
            raise ReportError("Общий размер файлов превышает 64 МБ.")
        copy = folder / f"input-{i}{original.suffix.lower()}"
        shutil.copyfile(original, copy)
        report("Подготовка файлов", i+1, len(paths), "Скопировано")
        copies.append(copy)
    return copies


def export_pdf(source, copies, target, sheet, orientation, fit):
    """По возможности печатаем копию через Office. Проверяем PDF любого движка."""
    import pypdfium2 as pdf
    engine = None
    ext = source.suffix
    if ext in (".xlsx", ".docx"):
        report("Экспорт в PDF…")
        options = {}
        if ext == ".xlsx":
            if sheet and sheet not in sheet_names(source):
                raise ReportError("Лист недоступен. Выберите книгу заново.")
            options = dict(sheet=sheet, orientation=orientation, fit=fit)
        printed = target.with_name("office.pdf")
        engine = office.export_pdf(source, printed, **options)
        if engine:
            target = printed
        elif ext == ".docx":
            target.write_bytes(word_pdf(source)[0])
        else:
            simple_pdf(source, target, sheet, orientation, fit)
    elif ext in IMAGES:
        images_to_pdf(copies, target)
    else:
        simple_pdf(source, target, None, 0, False)
    with pdf_lock, pdf.PdfDocument(target) as book:
        if not len(book):
            raise ReportError("Не удалось сформировать PDF.")
    return Result(target, engine or NAME)


def convert(paths, kind, folder, *, first=1, last=0, quality=92,
            sheet=None, orientation=0, fit=False, displayed=True):
    """folder создаётся заново для каждой операции и не содержит оригиналов."""
    import pypdfium2 as pdf
    if kind not in formats(paths) or len(paths) > 150:
        raise ReportError("Выберите один документ или до 150 изображений.")
    copies = copy_sources(paths, folder)
    report("Конвертация документа…")
    source = copies[0]
    ext = source.suffix
    target = folder / ("result.docx" if kind == "editable" else "result."+kind)
    try:
        if ext == ".doc":
            text = read_doc(source)
            if kind == "txt":
                target.write_text(text, encoding="utf-8-sig")
                return Result(target, NAME)
            source = folder/"text.docx"
            text_to_word(text, source)
            if kind == "docx":
                return Result(source, NAME)
            ext = ".docx"
        if ext in (".xlsx", ".docx"):
            with ZipFile(source) as book:
                if sum(i.file_size for i in book.infolist()) > 128*1024**2:
                    raise ReportError("Распакованный документ превышает 128 МБ.")
        if kind == "pdf":
            return export_pdf(source, copies, target, sheet, orientation, fit)
        elif ext == ".pdf" and kind == "docx":
            pdf_to_word(source, target)
        elif ext == ".pdf" and kind in ("jpg", "png"):
            target = pdf_images(source, target, first, last, quality)
        elif ext in IMAGES:
            save_image(load_image(source), target, quality)
        elif ext == ".xlsx":
            export_sheet(source, target, sheet, displayed=displayed)
        elif ext == ".csv":
            csv_to_excel(source, target)
        else:
            if ext == ".docx":
                text = text_from_word(source)
            elif ext == ".pdf":
                text = pdf_text(source)
            else:
                text = "\n".join(read_lines(source)[0])
            if kind == "txt":
                target.write_text(text, encoding="utf-8-sig")
            else:
                text_to_word(text, target)
    except (BadZipFile, ParseError, csv.Error, KeyError, ValueError, pdf.PdfiumError) as exc:
        raise ReportError("Проверьте формат, целостность и защиту исходного файла.") from exc
    return Result(target, NAME)


def save_result(result, destination):
    """Копируем рядом с целью. Файл, появившийся во время сохранения, не заменяем."""
    dest = Path(destination).resolve()
    app = Path(sys.executable).parent if getattr(sys, "frozen", False) else ROOT
    if dest.is_relative_to(app):
        raise ReportError("Выберите папку вне программы.")
    if dest.suffix.lower() != result.path.suffix:
        raise ReportError("Сохраните файл с расширением " + result.path.suffix)
    if dest.exists():
        raise ReportError("Файл с таким именем уже существует. Выберите другое имя.")
    with TemporaryDirectory(dir=dest.parent) as tmp:
        staged = Path(tmp)/"copy"
        copy_with_progress(result.path, staged, "Сохраняем файл")
        try:
            staged.rename(dest)
        except FileExistsError as exc:
            raise ReportError("Имя уже занято. Выберите другое имя.") from exc
    return dest
