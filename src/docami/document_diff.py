"""Текст и координаты предпросмотра. Все операции с PDFium идут в одном задании."""
from contextlib import closing
from io import BytesIO
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from itertools import zip_longest
import ctypes
import re
from PySide6.QtCore import QBuffer, QIODevice, QRectF
from PySide6.QtGui import QImage

from docami.files import ReportError
from .pdf_runtime import pdf_lock
from .convert_text import text_to_word
from .legacy_word import read_doc
from .progress import report
from .word_preview import W, word_pdf
from .change_info import Info, STRUCTURE, STYLE, combine, properties

LIMIT = 64 * 1024 * 1024


@dataclass
class Word:
    text: str
    page: int
    rect: QRectF
    style: dict = field(default_factory=dict)
    source: dict = field(default_factory=dict)


@dataclass
class Document:
    pages: list[bytes]
    sizes: list[tuple[int, int]]
    words: list[Word]
    empty: list[int]
    dimensions: list = field(default_factory=list)
    graphics: list = field(default_factory=list)
    margins: list = field(default_factory=list)
    unmatched: int = 0
    visual_only: bool = False
    headers_footers: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Change:
    kind: str
    left: tuple[int, int]
    right: tuple[int, int]
    info: Info = Info("Изменено")
    areas: tuple = ()
    missing_side: int | None = None
    captions: tuple = ()


def pdf_style(text, i):
    import pypdfium2.raw as raw
    props = {}
    flags = ctypes.c_int()
    buf = ctypes.create_string_buffer(512)
    length = raw.FPDFText_GetFontInfo(text, i, buf, len(buf), flags)
    if 0 < length <= len(buf):
        name = re.sub(r"^[A-Z]{6}\+", "", buf.value.decode("utf8","replace"))
        if name:
            props["Шрифт"] = name
            props["Полужирный"] = raw.FPDFText_GetFontWeight(text,i)>=600 or "bold" in name.lower()
            props["Курсив"] = bool(flags.value & 64 or re.search("italic|oblique",name,re.I))
    size = raw.FPDFText_GetFontSize(text,i)
    matrix = raw.FS_MATRIX()
    if raw.FPDFText_GetMatrix(text,i,matrix):
        size *= (matrix.c**2 + matrix.d**2)**0.5
    if size > 0:
        props["Размер, пт"] = round(size,2)
    channels = [ctypes.c_uint() for _ in range(4)]
    if raw.FPDFText_GetFillColor(text, i, *channels):
        props["Цвет текста"] = "#" + "".join(f"{c.value:02x}" for c in channels[:3])
    return props


def graphic_layer(page):
    """Графика без текста. Объекты отключаются только в копии PDF в памяти."""
    import pypdfium2.raw as raw
    hidden = []
    try:
        for obj in page.get_objects(filter=[raw.FPDF_PAGEOBJ_TEXT]):
            if raw.FPDFPageObj_GetIsActive(obj, active := ctypes.c_int()) and active.value:
                if raw.FPDFPageObj_SetIsActive(obj, False):
                    hidden.append(obj)
        bitmap = page.render(scale=960/max(page.get_size()),rev_byteorder=True)
        try:
            image = QImage(bitmap.buffer, bitmap.width, bitmap.height, bitmap.stride, QImage.Format_RGB888)
            buf = QBuffer()
            buf.open(QIODevice.WriteOnly)
            if not image.save(buf,"PNG"):
                raise ReportError("Не удалось подготовить графику страницы.")
            return bytes(buf.data())
        finally:
            bitmap.close()
    finally:
        for obj in hidden:
            raw.FPDFPageObj_SetIsActive(obj, True)


def attach_source(result, fragments):
    # Сопоставление по символам сохраняет локальное оформление даже внутри слова.
    runs, styles = [], []
    for value, style in fragments:
        token = "".join(value.split())
        if token:
            runs.append(token)
            styles.extend([style]*len(token))
    stream = "".join(runs)
    offset = 0
    for word in result.words:
        start = stream.find(word.text,offset,offset+len(word.text)+100)
        if start < 0:
            result.unmatched += 1
            continue
        offset = start + len(word.text)
        word.source = aggregate(styles[start:offset])


def aggregate(styles):
    if all(style == styles[0] for style in styles):
        return styles[0]
    result = dict(styles[0])
    for key in set().union(*(s.keys() for s in styles)):
        values = [s.get(key) for s in styles]
        if len(set(values)) > 1:
            result[key] = ", ".join(f"{i+1} — {v}" for i,v in enumerate(values))
    return result


def page_words(text, converter, number):
    # Индексы PDFium относятся к символам страницы, а не к строке get_text_range.
    from pypdfium2.raw import FPDFText_GetUnicode, FPDFText_GetTextObject, FPDFText_IsGenerated
    cache = {}
    chars = "".join(chr(FPDFText_GetUnicode(text, i)) for i in range(text.count_chars()))
    # PDFium иногда вставляет CRLF между соседними буквами одной строки.
    # Сохраняем исходные индексы для координат и чтения свойств шрифта.
    omitted = set()
    for gap in re.finditer(r"(?<=\w)\r\n(?=\w)", chars):
        if FPDFText_IsGenerated(text,gap.start()) != 1:
            continue
        x,y,end,top = text.get_charbox(gap.start()-1,loose=True)
        next_x,next_y,_,_ = text.get_charbox(gap.end(),loose=True)
        if abs(next_y-y)<0.5 and x<next_x and abs(next_x-end)<(top-y)*0.1:
            omitted.update(range(*gap.span()))
    indices = range(len(chars))
    if omitted:
        indices = [i for i in indices if i not in omitted]
        chars = "".join(chars[i] for i in indices)
    for match in re.finditer(r"\w+|[^\w\s\x00\u00ad]", chars):
        rect = QRectF()
        styles = []
        for i in indices[match.start():match.end()]:
            key = ctypes.cast(FPDFText_GetTextObject(text,i),ctypes.c_void_p).value or -i
            if key not in cache:
                cache[key] = pdf_style(text,i)
            styles.append(cache[key])
            x, y, x2, y2 = text.get_charbox(i)
            a, b = converter.to_bitmap(x, y)
            c, d = converter.to_bitmap(x2, y2)
            rect = rect.united(QRectF(min(a,c), min(b,d), max(1,abs(c-a)), max(1,abs(d-b))))
        yield Word(match.group(), number, rect, aggregate(styles))


def read_document(path, stage="Чтение страниц"):
    report(stage)
    import pypdfium2 as pdf
    if path.suffix.lower() not in (".pdf", ".docx", ".doc"):
        raise ReportError("Поддерживаются PDF, DOC и DOCX.")
    if path.stat().st_size > LIMIT:
        raise ReportError("Размер документа превышает 64 МБ.")
    result = Document([], [], [], [])
    docx = path.suffix.lower() != ".pdf"
    if docx:
        source = path
        if path.suffix.lower() == ".doc":
            source = BytesIO()
            text_to_word(read_doc(path), source)
        data, fragments, result.margins, result.headers_footers = word_pdf(source)
    else:
        data = path.read_bytes()
    total = 0
    with pdf_lock, pdf.PdfDocument(data) as book:
        if len(book) > 150:
            raise ReportError("Для сравнения выберите документ до 150 страниц.")
        for n in range(len(book)):
            report(stage, n, len(book), "Страниц готово")
            page = book[n]
            width, height = page.get_size()
            if min(width,height) <= 0:
                raise ReportError("Неверный размер страницы PDF.")
            # Bitmap не принадлежит документу. Освобождаем его под общей блокировкой даже при отказе.
            with closing(page.render(scale=min(2.5, 2300/max(width,height)), rev_byteorder=True)) as bitmap, \
                    closing(page.get_textpage()) as text:
                if text.count_chars() > 100000:
                    raise ReportError("Слишком много текста на одной странице.")
                start = len(result.words)
                result.words.extend(page_words(text, bitmap.get_posconv(page), n))
                if len(result.words) == start:
                    result.empty.append(n+1)
                image = QImage(bitmap.buffer, bitmap.width, bitmap.height, bitmap.stride, QImage.Format_RGB888)
                buf = QBuffer()
                buf.open(QIODevice.WriteOnly)
                if not image.save(buf, "PNG"):
                    raise ReportError("Не удалось подготовить изображение страницы.")
                total += buf.size()
                if total > LIMIT or len(result.words) > 80000:
                    raise ReportError("Большой документ. Для сравнения разделите его на части.")
                result.pages.append(bytes(buf.data()))
                result.sizes.append((bitmap.width, bitmap.height))
                result.dimensions.append((round(width,1),round(height,1)))
            layer = None
            if n+1 not in result.empty:
                layer = graphic_layer(page)
                total += len(layer)
                if total > LIMIT:
                    raise ReportError("Слишком много графики. Разделите документ на части.")
            result.graphics.append(layer)
            page.close()
    if docx:
        attach_source(result, fragments)
    if not result.pages:
        raise ReportError("В документе нет страниц.")
    return result


def differences(a, b):
    # Не даём повторяющимся фразам сдвинуть одинаковое начало и конец.
    prefix = 0
    while prefix < min(len(a),len(b)) and a[prefix] == b[prefix]:
        prefix += 1
    stop_a, stop_b = len(a), len(b)
    while min(stop_a,stop_b) > prefix and a[stop_a-1] == b[stop_b-1]:
        stop_a -= 1
        stop_b -= 1
    # Общая точка в конце двух разных предложений не должна отсечь
    # точку добавленного абзаца и перенести начало подсветки на строку выше.
    if stop_a < len(a) and not any(token[0].isalnum() for token in a[stop_a:]):
        stop_a, stop_b = len(a), len(b)
    left, right = a[prefix:stop_a], b[prefix:stop_b]
    matcher = SequenceMatcher(None, left, right, autojunk=max(len(left),len(right)) > 4000)
    return [Change(kind, (prefix+i,prefix+j), (prefix+k,prefix+l))
            for kind,i,j,k,l in matcher.get_opcodes() if kind != "equal"]


def compare_documents(first, second):
    docs = []
    for i, path in enumerate((first, second), 1):
        try:
            docs.append(read_document(path, f"Чтение документа {i} из 2"))
        except ReportError as exc:
            raise ReportError(f"Документ {i}. {exc}") from exc
        except ImportError as exc:
            raise ReportError("Не установлен модуль просмотра PDF. Повторите установку Docami.") from exc
        except Exception as exc:
            raise ReportError(f"Документ {i}. Проверьте доступ, формат, целостность и защиту паролем.") from exc
    report("Сопоставление текста и структуры…")
    a, b = ([w.text for w in doc.words] for doc in docs)
    if not a or not b:
        for doc in docs:
            doc.visual_only = True
        changes = list(page_changes(*docs,False))
    else:
        changes = annotated(docs, differences(a,b))
    if first.suffix.lower() == second.suffix.lower() == ".docx":
        changes.extend(header_footer_changes(*docs))
    for doc in docs:
        doc.graphics.clear()
    return docs, changes


def header_footer_changes(first, second):
    """Одна правка на определение колонтитула, независимо от количества страниц."""
    if first.headers_footers == second.headers_footers:
        return
    variants = {"default": "основной", "first": "первая страница", "even": "чётные страницы"}
    starts = []
    for doc in (first, second):
        pages = {1: 0}
        for word in doc.words:
            pages.setdefault(word.source.get("_section"), word.page)
        starts.append(pages)
    for key in sorted(first.headers_footers.keys() | second.headers_footers.keys()):
        texts = tuple(d.headers_footers.get(key, "") for d in (first, second))
        if texts[0] == texts[1]:
            continue
        section, kind, variant = key
        header = kind == "header"
        title = "Верхний колонтитул" if header else "Нижний колонтитул"
        captions = tuple(text or "Нет текста" for text in texts)
        short = " → ".join(" ".join(t[:80].split()) + ("…" if len(t)>80 else "") for t in captions)
        info = Info(title, f"Раздел {section} · {variants.get(variant, variant)} · {short}")
        areas = []
        for doc, pages in zip((first, second), starts):
            page = pages.get(section, 0)
            w, h = doc.sizes[page]
            margin = doc.margins[1 if header else 3]
            band = min(h/4, max(24, h*margin/doc.dimensions[page][1]))
            areas.append((page, QRectF(0, 0 if header else h-band, w, band)))
        yield Change("header_footer", (0,0), (0,0), info, tuple(areas), captions=captions)


def style_delta(a, b, mixed):
    if a.source and b.source:
        left, right = ({k:v for k,v in w.source.items() if not k.startswith("_")} for w in (a,b))
        return properties(left,right)
    common = a.style.keys() & b.style.keys()
    left, right = ({k:w.style[k] for k in sorted(common)} for w in (a,b))
    if "Шрифт" in common:
        def family(value):
            clean = re.sub(r"[\s,-]|bold|italic|regular|oblique", "", value.lower())
            return re.sub(r"(ps)?mt$", "", clean)
        if family(left["Шрифт"]) == family(right["Шрифт"]):
            left.pop("Шрифт")
            right.pop("Шрифт")
    if "Размер, пт" in common:
        x, y = left["Размер, пт"], right["Размер, пт"]
        if isinstance(x, (int,float)) and isinstance(y,(int,float)) and abs(x-y) <= (0.55 if mixed else 0.05):
            left.pop("Размер, пт")
            right.pop("Размер, пт")
    return properties(left,right)


def graphic_regions(before, after):
    """Находим границы изменённых пикселей и соединяем только соседние участки."""
    if before == after:
        return
    images = [QImage.fromData(data) for data in (before,after)]
    width, height = images[0].size().toTuple()
    ratio = min(1,960/max(width,height))
    width,height = max(1,round(width*ratio)),max(1,round(height*ratio))
    images = [img.scaled(width,height).convertToFormat(QImage.Format_RGB32) for img in images]
    a,b = [image.constBits().cast("I") for image in images]
    cells = {}
    tile = 16
    for y in range(height):
        offset = y*width
        if a[offset:offset+width] == b[offset:offset+width]:
            continue
        for x in range(0,width,tile):
            start,end = offset+x,offset+min(x+tile,width)
            if a[start:end] == b[start:end]:
                continue
            indices = [i for i in range(start,end) if a[i]!=b[i]]
            key = x//tile,y//tile
            area = QRectF(indices[0]-offset,y,indices[-1]-indices[0]+1,1)
            rect,old,new = cells.get(key,(QRectF(),False,False))
            cells[key] = (rect.united(area),old or any(a[i]!=0xffffffff for i in indices),
                          new or any(b[i]!=0xffffffff for i in indices))
    for key in list(cells):
        if key not in cells:
            continue
        pending = [key]
        bounds = QRectF()
        old = new = False
        while pending:
            x,y = pending.pop()
            item = cells.pop((x,y),None)
            if item is None:
                continue
            rect,left,right = item
            bounds = bounds.united(rect)
            old,new = old or left,new or right
            pending.extend((i,j) for i in range(x-1,x+2) for j in range(y-1,y+2) if (i,j) in cells)
        yield QRectF(bounds.x()/width,bounds.y()/height,bounds.width()/width,bounds.height()/height),old,new


def location(area):
    x,y = area.center().toTuple()
    vertical = "верхняя часть" if y<0.33 else "нижняя часть" if y>0.67 else "середина"
    horizontal = "слева" if x<0.33 else "справа" if x>0.67 else "по центру"
    if area.width()>0.8 and area.height()>0.8:
        return "по всей странице"
    return f"{vertical}, {horizontal}"


def scan_runs(doc):
    """Границы групп сканов в индексах pages. В empty хранятся номера с единицы."""
    numbers = set(doc.empty)
    for number in doc.empty:
        if number-1 not in numbers:
            start = number-1
        if number+1 not in numbers:
            yield start, number


def scan_gaps(before, after):
    """Места вставок в непрерывном блоке сканов. Порядок прежних страниц сохраняется."""
    extra = len(after) - len(before)
    # score[i][k] — максимум точных совпадений от пары (i, i+k).
    # Разные изображения остаются парой для визуальной проверки, если пропуск не улучшает результат.
    score = [[0] * (extra+1) for _ in range(len(before)+1)]
    for i in reversed(range(len(before))):
        for k in reversed(range(extra+1)):
            paired = score[i+1][k] + (before[i] == after[i+k])
            score[i][k] = max(paired, score[i][k+1]) if k < extra else paired

    k = 0
    for i, image in enumerate(before):
        while k < extra and score[i][k] > score[i+1][k] + (image == after[i+k]):
            yield i+k
            k += 1
    yield from range(len(before)+k, len(after))


def page_pairs(first, second, mixed):
    """Сохраняем исходные индексы после вставки непарной страницы без слов."""
    pages = [list(range(len(doc.pages))) for doc in (first, second)]
    if mixed and len(first.pages) != len(second.pages):
        short = int(len(first.pages) > len(second.pages))
        shorter, longer = (first, second)[short], (first, second)[1-short]
        # Из-за перевёрстки Word одно лишь изменение числа текстовых страниц не доказывает вставку.
        extra = min(len(longer.pages)-len(shorter.pages), len(longer.empty)-len(shorter.empty))
        for start, stop in scan_runs(longer):
            if extra <= 0:
                break
            # Не сопоставляем одинаковые картинки по разные стороны текстовой страницы.
            previous = []
            for i in pages[short][start:stop]:
                if i+1 not in shorter.empty:
                    break
                previous.append(shorter.pages[i])
            count = min(extra, stop-start-len(previous))
            if count:
                current = longer.pages[start:start+len(previous)+count]
                for offset in scan_gaps(previous, current):
                    pages[short].insert(start+offset, None)
                extra -= count
    return zip_longest(*pages)


def page_changes(first, second, mixed):
    count = max(len(first.pages), len(second.pages))
    for n, pair in enumerate(page_pairs(first, second, mixed)):
        report("Сравнение страниц", n, count, "Проверено")
        indices = [i if i is not None else min(n,len(d.pages)-1) for d,i in zip((first,second),pair)]
        areas = tuple((i,QRectF(0,0,*doc.sizes[i])) for doc,i in zip((first,second),indices))
        def page_info(title, details, regions=areas, category=STRUCTURE, missing=None):
            return Change("page",(0,0),(0,0),Info(title,details,category),regions,missing)
        if None in pair:
            present = second if pair[0] is None else first
            if mixed and n+1 not in present.empty:
                continue
            details = f"Страница {n+1}"
            if mixed and any(a <= n < b and present.pages[a:b].count(present.pages[n]) > 1
                             for a,b in scan_runs(present)):
                details += " · Есть одинаковые сканы. Проверьте позицию вручную."
            yield page_info("Страница добавлена" if pair[0] is None else "Страница удалена",
                            details,missing=pair.index(None))
            continue
        sides = list(zip((first,second),pair))
        dimensions = [doc.dimensions[i] for doc,i in sides]
        if dimensions[0] != dimensions[1]:
            if mixed and all(abs(x-y)<2 for x,y in zip(*dimensions)):
                continue
            sizes = [f"{w} × {h} пт" for w,h in dimensions]
            yield page_info("Размер страницы", f"Стр. {n+1} · Размер страницы изменился. " + " → ".join(sizes))
            continue
        if not mixed and n==0 and first.margins != second.margins:
            yield page_info("Изменены поля страницы",f"Слева, сверху, справа, снизу (пт)\n{first.margins} → {second.margins}")
        scan = first.visual_only or any(i+1 in doc.empty for doc,i in sides)
        left,right = [doc.pages[i] if scan else doc.graphics[i] for doc,i in sides]
        found = False
        for area,old,new in graphic_regions(left,right):
            found = True
            feature = "Графика"
            if area.height()*960 < 5 and area.width()>0.03:
                feature = "Горизонтальная линия"
            elif area.width()*960 < 5 and area.height()>0.03:
                feature = "Вертикальная линия"
            if scan:
                cause = "Различается изображение страницы. Без текстового слоя нельзя определить правку текста."
            elif old and new:
                cause = (f"{feature} изменилась." if feature != "Графика"
                         else "Различаются линии, заливка или рисунок.") + " Текст проверяется отдельно."
            else:
                cause = feature + " видна только " + ("слева." if old else "справа.")
            if mixed and not scan:
                cause += " Причиной может быть вёрстка Word."
            regions = []
            for doc,i in sides:
                w,h = doc.sizes[i]
                rect = QRectF(area.x()*w,area.y()*h,area.width()*w,area.height()*h)
                regions.append((i,rect.adjusted(-4,-5,4,5).intersected(QRectF(0,0,w,h))))
            missing = None if old == new else int(old)
            yield page_info("Визуальное отличие",f"Стр. {n+1} · {location(area)}. {cause}",
                            tuple(regions),STYLE,missing)
        if scan and not found and left!=right:
            yield page_info("Визуальное отличие","Есть различие на исходном масштабе. Проверьте страницу вручную.",category=STYLE)


def annotated(docs, edits):
    first, second = docs
    mixed = bool(first.margins) != bool(second.margins)
    a, b = first.words, second.words
    changes = []
    i = j = 0
    for edit in [*edits, Change("end",(len(a),len(a)),(len(b),len(b)))]:
        while i < edit.left[0] and j < edit.right[0]:
            lines = style_delta(a[i],b[j],mixed)
            category = STYLE
            if i and j and a[i].source and b[j].source and a[i-1].source and b[j-1].source:
                breaks = [words[k].source["_paragraph"]-words[k-1].source["_paragraph"]
                          for words,k in ((a,i),(b,j))]
                if breaks[0]!=breaks[1] and a[i-1].text==b[j-1].text:
                    lines.append(f"Разрывы абзацев  ·  {breaks[0]} → {breaks[1]}")
                    category = STRUCTURE
            if lines and all(line.startswith(("С новой страницы","Разрыв страницы","Столбцов в ячейке"))
                             for line in lines):
                category = STRUCTURE
            if not lines and not mixed and not first.margins and a[i].page == b[j].page:
                x,y = a[i].rect, b[j].rect
                if abs(x.top()-y.top())>6 or (abs(x.left()-y.left())>6 and
                        (i==0 or j==0 or abs(a[i-1].rect.top()-x.top())>6)):
                    category = STRUCTURE
                    lines = ["Изменено положение текста на странице"]
            if lines:
                info = combine(None,lines,category)
                if (changes and changes[-1].kind=="style" and changes[-1].info==info
                        and changes[-1].left[1]==i and changes[-1].right[1]==j
                        and a[i-1].page==a[i].page and b[j-1].page==b[j].page
                        and a[i-1].source.get("_paragraph")==a[i].source.get("_paragraph")):
                    previous = changes.pop()
                    changes.append(Change("style",(previous.left[0],i+1),(previous.right[0],j+1),info))
                else:
                    changes.append(Change("style",(i,i+1),(j,j+1),info))
            i += 1
            j += 1
        if edit.kind == "end":
            break
        title = {"replace":"Изменено содержимое","insert":"Добавлен текст","delete":"Удалён текст"}[edit.kind]
        lines = []
        if edit.kind=="replace":
            if a[i].text.isdecimal() and b[j].text.isdecimal():
                title = "Изменено число"
                if all(date_at(words,k) for words,k in ((a,i),(b,j))):
                    title = "Изменена дата"
            for x,y in zip(range(*edit.left),range(*edit.right)):
                lines.extend(style_delta(a[x],b[y],mixed))
        info = combine(Info(title),list(dict.fromkeys(lines)))
        changes.append(Change(edit.kind,edit.left,edit.right,info))
        i,j = edit.left[1],edit.right[1]
    changes.extend(page_changes(first,second,mixed))
    return changes


def date_at(words, index):
    for start in (index,index-2,index-4):
        if start>=0 and start+5<=len(words):
            token = "".join(w.text for w in words[start:start+5])
            if re.fullmatch(r"(?:\d{1,2}([./-])\d{1,2}\1\d{4}|\d{4}-\d{2}-\d{2})",token):
                return True
    return False
