"""Локальная вёрстка DOCX и свойства исходных фрагментов до печати Qt."""
from html import escape
import re
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from PySide6.QtCore import QBuffer, QIODevice, QSizeF, QMarginsF, QUrl
from PySide6.QtGui import QPageSize, QPageLayout, QPdfWriter, QTextDocument, QImageReader

from dochelper.files import ReportError

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
ALIGN = {"both":"justify", "justify":"justify", "center":"center", "right":"right", "end":"right"}
NAMES = {"left":"слева", "center":"по центру", "right":"справа", "justify":"по ширине"}
REL = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"


def embedded_images(book, body):
    """Декодируем только встроенные PNG/JPEG из папки media внутри архива."""
    links = {e.get("Id"):e.get("Target","") for e in read_part(book,"word/_rels/document.xml.rels")
             if e.get("TargetMode","Internal")=="Internal"}
    images = {}
    remaining = 32_000_000
    for el in body.iter():
        rid = el.get(REL+"embed")
        if not rid or rid in images:
            continue
        path = links.get(rid,"")
        if not re.fullmatch(r"media/[^/\\]+[.](?:png|jpe?g)",path,re.I):
            continue
        path = "word/"+path
        if path not in book.NameToInfo or book.getinfo(path).file_size > 16*1024**2:
            continue
        source = QBuffer()
        source.setData(book.read(path))
        source.open(QIODevice.ReadOnly)
        reader = QImageReader(source)
        if bytes(reader.format()) not in (b"png",b"jpeg"):
            continue
        size = reader.size()
        if not size.isValid() or size.width()*size.height()>remaining:
            continue
        image = reader.read()
        if not image.isNull():
            images[rid] = (f"embedded:image{len(images)}",image)
            remaining -= image.width()*image.height()
    return images


def val(node, key="val", default=""):
    return node.get(W+key, default) if node is not None else default


def enabled(node):
    return node is not None and val(node) not in ("0","false","none","off")


def color(value, fallback=""):
    if re.fullmatch("[0-9a-fA-F]{6}", value):
        return "#" + value.lower()
    return fallback


def read_part(book, path):
    if path not in book.namelist():
        return ET.Element("empty")
    if book.getinfo(path).file_size > 12 * 1024 * 1024:
        raise ReportError("Слишком большой текст DOCX. Разделите документ на части.")
    return ET.fromstring(book.read(path))


class WordPreview:
    def __init__(self, book):
        self.body = read_part(book, "word/document.xml").find(W+"body")
        if self.body is None:
            raise ReportError("Не найден основной текст DOCX.")
        styles = read_part(book, "word/styles.xml")
        self.styles = {val(s,"styleId"):s for s in styles.findall(W+"style")}
        self.normal = next((k for k,s in self.styles.items() if val(s,"type")=="paragraph"
                            and val(s,"default") in ("1","true")), "Normal")
        self.defaults = styles.find(W+"docDefaults")
        numbering = read_part(book, "word/numbering.xml")
        self.numbers = {val(n,"numId"):val(n.find(W+"abstractNumId")) for n in numbering.findall(W+"num")}
        self.levels = {(val(n,"abstractNumId"), val(level,"ilvl")):level
                       for n in numbering.findall(W+"abstractNum") for level in n.findall(W+"lvl")}
        self.counters = {}
        self.fragments = []
        self.paragraphs = 0
        self.images = embedded_images(book,self.body)

    def chain(self, key):
        chain = []
        while key in self.styles and self.styles[key] not in chain and len(chain)<32:
            node = self.styles[key]
            chain.append(node)
            key = val(node.find(W+"basedOn"))
        return chain[::-1]

    def props(self, tag, sources):
        default = self.defaults.find(W+tag+"Default") if self.defaults is not None else None
        result = {}
        for node in [default, *sources]:
            props = node.find(W+tag) if node is not None else None
            if props is not None:
                result.update((el.tag[len(W):], el) for el in props)
        return result

    def marker(self, num):
        if num is None:
            return ""
        key = val(num.find(W+"numId"))
        if not key or key=="0":
            return ""
        level = val(num.find(W+"ilvl")) or "0"
        definition = self.levels.get((self.numbers.get(key),level))
        if definition is None or val(definition.find(W+"numFmt")) == "bullet":
            return "•"
        start = int(val(definition.find(W+"start")) or "1")
        self.counters[key,level] = self.counters.get((key,level), start-1)+1
        mask = val(definition.find(W+"lvlText")) or "%1."
        return re.sub(r"%([1-9])", lambda m: str(self.counters.get((key,str(int(m[1])-1)),1)), mask)

    def paragraph(self, node, table):
        self.paragraphs += 1
        key = val(node.find(f"{W}pPr/{W}pStyle")) or self.normal
        sources = self.chain(key) + [node]
        p = self.props("pPr", sources)
        align = ALIGN.get(val(p.get("jc")), "left")
        before = enabled(p.get("pageBreakBefore"))
        space, indent = p.get("spacing"), p.get("ind")
        left = int(val(indent,"left") or val(indent,"start") or 0)
        right = int(val(indent,"right") or val(indent,"end") or 0)
        first = int(val(indent,"firstLine") or 0)-int(val(indent,"hanging") or 0)
        top, bottom = (int(val(space,k) or 0) for k in ("before","after"))
        line = int(val(space,"line") or 240)
        ratio = val(space,"lineRule") not in ("exact","atLeast")
        height = f"{line/2.4:g}%" if ratio else f"{line/20:g}pt"
        css = (f"margin:{top/15:g}px {right/15:g}px {bottom/15:g}px {left/15:g}px;"
               f"text-indent:{first/15:g}px;line-height:{height};white-space:pre-wrap;")
        marker = self.marker(p.get("numPr"))
        props = {**table, "Стиль абзаца":val(self.styles[key].find(W+"name")) if key in self.styles else key,
                 "Выравнивание":NAMES[align], "Отступ слева, пт":left/20, "Справа, пт":right/20,
                 "Первая строка, пт":first/20, "Перед абзацем, пт":top/20, "После абзаца, пт":bottom/20,
                 "Межстрочный интервал":height, "С новой страницы":before, "Список":marker,
                 "_paragraph":self.paragraphs}
        parts = []
        if marker:
            parts.append(escape(marker) + "&#160;")
            self.fragments.append((marker, props))
        for run in node.iter(W+"r"):
            style = val(run.find(f"{W}rPr/{W}rStyle"))
            r = self.props("rPr", sources+self.chain(style)+[run])
            if enabled(r.get("vanish")):
                continue
            font = val(r.get("rFonts"),"ascii") or val(r.get("rFonts"),"hAnsi") or "Times New Roman"
            size = max(1,min(250,float(val(r.get("sz")) or 26)/2))
            ink = color(val(r.get("color")), "#000000")
            bg = val(r.get("highlight"))
            if not re.fullmatch("[a-zA-Z]+", bg) or bg=="none":
                bg = color(val(r.get("shd"),"fill"))
            bold, italic, under, strike = (enabled(r.get(k)) for k in ("b","i","u","strike"))
            deco = ("underline " if under else "") + ("line-through" if strike else "")
            family = re.sub(r"[^\w .-]", "", font)
            fmt = (f"font-family:'{family}';font-size:{size:g}pt;color:{ink};"
                   + (f"background-color:{bg};" if bg else "")
                   + ("font-weight:bold;" if bold else "") + ("font-style:italic;" if italic else "")
                   + (f"text-decoration:{deco};" if deco else ""))
            details = {**props,"Шрифт":font, "Размер, пт":size, "Цвет текста":ink, "Выделение":bg,
                       "Полужирный":bold, "Курсив":italic, "Подчёркивание":under, "Зачёркивание":strike}
            for el in run:
                if el.tag == W+"t":
                    text = el.text or ""
                    parts.append(f'<span style="{fmt}">{escape(text)}</span>')
                    self.fragments.append((text,details))
                elif el.tag == W+"tab":
                    parts.append("&#160;"*4)
                elif el.tag == W+"drawing":
                    blip = el.find(".//{*}blip")
                    rid = blip.get(REL+"embed") if blip is not None else None
                    if rid in self.images:
                        url,image = self.images[rid]
                        extent = el.find(".//{*}extent")
                        w,h = image.width(),image.height()
                        if extent is not None:
                            w,h = [max(1,int(extent.get(k,"0"))/9525) for k in ("cx","cy")]
                        scale = min(1,self.max_width/w,self.max_height/h)
                        parts.append(f'<img src="{url}" width="{round(w*scale)}" height="{round(h*scale)}">')
                elif el.tag in (W+"br",W+"cr"):
                    if val(el,"type")=="page":
                        props["Разрыв страницы"] = True
                        details = {**details,"Разрыв страницы":True}
                        if parts:
                            parts.append(f'</p><p style="{css}page-break-before:always">')
                        else:
                            before = True
                    else:
                        parts.append("<br>")
        if before:
            css += "page-break-before:always"
        return f'<p align="{align}" style="{css}">' + ("".join(parts) or "<br>") + "</p>"

    def blocks(self, parent, table=None):
        for item in parent:
            if item.tag == W+"p":
                yield self.paragraph(item, table or {})
            elif item.tag == W+"tbl":
                yield '<table width="100%" cellspacing="0" cellpadding="4">'
                borders = item.find(f"{W}tblPr/{W}tblBorders")
                for row in item.findall(W+"tr"):
                    yield "<tr>"
                    for cell in row.findall(W+"tc"):
                        fill = color(val(cell.find(f"{W}tcPr/{W}shd"), "fill"))
                        span = max(1,min(256,int(val(cell.find(f"{W}tcPr/{W}gridSpan")) or 1)))
                        props = {"Заливка ячейки":fill, "Столбцов в ячейке":span}
                        css = f"background-color:{fill};" if fill else ""
                        for side, name in zip(("top","right","bottom","left"),("сверху","справа","снизу","слева")):
                            edge = cell.find(f"{W}tcPr/{W}tcBorders/{W}{side}")
                            if edge is None and borders is not None:
                                edge = borders.find(W+side)
                            if edge is None or val(edge) in ("nil","none"):
                                continue
                            width = float(val(edge,"sz") or 4)/8
                            ink = color(val(edge,"color"),"#000000")
                            kind = val(edge) if val(edge) in ("double","dotted","dashed") else "solid"
                            css += f"border-{side}:{max(1,width*4/3):g}px {kind} {ink};"
                            props["Граница "+name] = f"{width:g} пт {kind} {ink}"
                        yield f'<td colspan="{span}" style="{css}">'
                        yield from self.blocks(cell, props)
                        yield "</td>"
                    yield "</tr>"
                yield "</table>"
            elif item.tag in (W+"sdt", W+"sdtContent", W+"customXml", W+"ins"):
                yield from self.blocks(item, table)


def word_pdf(path):
    with ZipFile(path) as book:
        preview = WordPreview(book)
    output = QBuffer()
    output.open(QIODevice.WriteOnly)
    writer = QPdfWriter(output)
    writer.setResolution(96)
    section = preview.body.find(W+"sectPr")
    size = section.find(W+"pgSz") if section is not None else None
    margin = section.find(W+"pgMar") if section is not None else None
    width, height = (max(72,min(1800,int(val(size,k) or d)/20)) for k,d in (("w",11906),("h",16838)))
    writer.setPageSize(QPageSize(QSizeF(width,height),QPageSize.Point))
    margins = [max(0,int(val(margin,k) or 720)/20) for k in ("left","top","right","bottom")]
    writer.setPageMargins(QMarginsF(*margins), QPageLayout.Point)
    doc = QTextDocument()
    doc.documentLayout().setPaintDevice(writer)
    doc.setPageSize(QSizeF(writer.width(), writer.height()))
    doc.setDocumentMargin(0)
    preview.max_width,preview.max_height = writer.width(),max(1,writer.height()-6)
    for url,image in preview.images.values():
        doc.addResource(QTextDocument.ImageResource,QUrl(url),image)
    doc.setHtml("<body>" + "".join(preview.blocks(preview.body)) + "</body>")
    if doc.pageCount() > 150:
        raise ReportError("Для сравнения выберите документ до 150 страниц.")
    doc.print_(writer)
    del doc, writer
    return bytes(output.data()), preview.fragments, margins
