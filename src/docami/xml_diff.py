"""Структурное сравнение XML без схемы и обращения к внешним ресурсам."""
from collections import Counter, defaultdict, deque
from dataclasses import dataclass, field
from json import dumps
from xml.parsers import expat

from .change_info import CONTENT, MIXED, STRUCTURE, Info
from .files import ReportError
from .progress import report
from .grid_diff import Cell, ParallelResult, SheetPair

MAX_BYTES = 16 * 1024**2
MAX_NODES = 100_000
MAX_DEPTH = 128
SPACE = "{http://www.w3.org/XML/1998/namespace}space"


@dataclass(slots=True)
class Node:
    name: str
    line: int
    attrs: dict = field(default_factory=dict)
    children: list = field(default_factory=list)
    text: str = ""
    preserve: bool = False
    signature: int = 0


def expanded(name):
    return "{" + name.replace("\x1f", "}") if "\x1f" in name else name


def read_xml(path, signatures):
    with path.open("rb") as stream:
        raw = stream.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ReportError("Размер каждого XML не должен превышать 16 МБ.")
    parser = expat.ParserCreate(namespace_separator="\x1f")
    stack = [Node("", 0)]
    chunks = []
    count = length = 0

    def reject(*args):
        raise ReportError("XML с DTD и внешними сущностями не поддерживается.")

    def flush(ending=False):
        if not chunks:
            return
        text = "".join(chunks)
        chunks.clear()
        parent = stack[-1]
        if ending and not parent.children:
            parent.text = text
        elif parent.preserve or text.strip(" \t\r\n"):
            # В смешанном содержимом положение текста относительно дочерних тегов важно.
            parent.children.append(Node("#текст", text_line, text=text))

    def content(text):
        nonlocal text_line
        if not chunks:
            text_line = parser.CurrentLineNumber
        chunks.append(text)

    def start(name, attrs):
        nonlocal count, length
        flush()
        count += 1 + len(attrs)
        length += len(name) + sum(map(len, attrs))
        if len(stack) > MAX_DEPTH or count > MAX_NODES or length > MAX_BYTES:
            raise ReportError("Слишком сложная структура XML. Разделите документ на части.")
        node = Node(expanded(name), parser.CurrentLineNumber, {expanded(k): v for k, v in attrs.items()})
        node.preserve = node.attrs.get(SPACE) == "preserve" if SPACE in node.attrs else stack[-1].preserve
        stack[-1].children.append(node)
        stack.append(node)

    def end(name):
        flush(ending=True)
        node = stack.pop()
        # Одинаковые поддеревья двух документов получают общий номер.
        key = (node.name, tuple(sorted(node.attrs.items())), node.text,
               tuple((child.signature, child.text) for child in node.children))
        node.signature = signatures.setdefault(key, len(signatures) + 1)

    text_line = 1
    parser.StartDoctypeDeclHandler = parser.ExternalEntityRefHandler = reject
    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.CharacterDataHandler = content
    try:
        for start_at in range(0, len(raw), 65536):
            report("Чтение XML", start_at, len(raw), "МБ")
            parser.Parse(raw[start_at:start_at+65536], False)
        parser.Parse(b"", True)
    except expat.ExpatError as exc:
        raise ReportError(f"Некорректный XML в {path.name}. Строка {exc.lineno}, столбец {exc.offset+1}.") from exc
    except (LookupError, ValueError) as exc:
        raise ReportError(f"Не удалось прочитать кодировку XML в {path.name}.") from exc
    return stack[0].children[0]


def identity(node):
    keys = {"id", "uid", "uuid", "key", "code"}
    for name in sorted(node.attrs):
        if name.split("}")[-1].lower() in keys:
            return node.name, name, node.attrs[name]


def aligned(left, right):
    """Точные совпадения приоритетны даже при повторении ключа у нескольких записей."""
    pairs, used = {}, set()
    for key in (lambda n: (n.name, n.signature, n.text), identity, lambda n: n.name):
        available = defaultdict(deque)
        for j, node in enumerate(right):
            if j not in used:
                available[key(node)].append(j)
        for i, node in enumerate(left):
            value = key(node)
            if i not in pairs and value is not None and available[value]:
                pairs[i] = j = available[value].popleft()
                used.add(j)
    cursor = 0
    for i in range(len(left)):
        if i not in pairs:
            yield i, None, False
            continue
        j = pairs[i]
        while cursor < j:
            if cursor not in used:
                yield None, cursor, False
            cursor += 1
        yield i, j, j < cursor
        cursor = max(cursor, j+1)
    for j in range(cursor, len(right)):
        if j not in used:
            yield None, j, False


def segments(children):
    total = Counter(node.name for node in children)
    seen = Counter()
    for node in children:
        seen[node.name] += 1
        yield node.name + (f"[{seen[node.name]}]" if total[node.name] > 1 else "")


def compare_xml(first, second):
    signatures = {}
    roots = [read_xml(path, signatures) for path in (first, second)]
    sheet = SheetPair("XML", line_numbers=([], []))
    budget = 32 * 1024**2

    def emit(nodes, paths, depth, moved=None):
        nonlocal budget
        pos = len(sheet.line_numbers[0]), 0
        a, b = nodes
        node = a or b
        attr = node.name.startswith("@")
        for side, item in enumerate(nodes):
            sheet.line_numbers[side].append(item.line if item else None)
            if item:
                value = " = " + dumps(item.text, ensure_ascii=False) if item.text or attr else ""
                sheet.put(side, pos, Cell("  " * depth + item.name + value))
        details = " → ".join(dict.fromkeys(p for p in paths if p))
        budget -= len(details)
        if budget < 0:
            raise ReportError("Пути элементов XML слишком длинные. Разделите документ на части.")
        if not a or not b:
            kind = "атрибут" if attr else "текст" if node.name == "#текст" else "элемент"
            sheet.changes[pos] = Info(("Добавлен " if b else "Удалён ") + kind, details, STRUCTURE)
        elif moved or a.name != b.name:
            title = "Изменён порядок" if moved else "Изменено имя элемента"
            if moved:
                details += f"\nПозиция в группе — {moved[0]} → {moved[1]}"
            sheet.changes[pos] = Info(title, details, MIXED if a.text != b.text else STRUCTURE)
        elif a.text != b.text:
            sheet.changes[pos] = Info("Изменён атрибут" if attr else "Изменён текст", details, CONTENT)

        keys = sorted({key for item in nodes if item for key in item.attrs})
        for key in keys:
            attrs = [Node("@"+key, item.line, text=item.attrs[key]) if item and key in item.attrs else None
                     for item in nodes]
            emit(attrs, [p+"/@"+key if item else "" for p, item in zip(paths, attrs)], depth+1)
        children = [item.children if item else [] for item in nodes]
        if any(children):
            names = [list(segments(group)) for group in children]
            for i, j, reordered in aligned(*children):
                pair = [group[k] if k is not None else None for group, k in zip(children, (i, j))]
                subpaths = [p+"/"+group[k] if k is not None else ""
                            for p, group, k in zip(paths, names, (i, j))]
                emit(pair, subpaths, depth+1, (i+1, j+1) if reordered else None)

    report("Сравнение элементов и атрибутов…")
    emit(roots, ["/"+root.name for root in roots], 0)
    return ParallelResult([sheet], f"XML   ·   Отличий — {len(sheet.changes)}")
