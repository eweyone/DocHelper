"""Чтение двух XLSX без пересохранения и без запуска кода Excel."""
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from functools import lru_cache

from dochelper.files import ReportError
from dochelper.files import checked_paths
from dochelper.xlsx import Workbook, child, expanded_formulas
from dochelper.files import address
from .formula import evaluate, Unsupported


@dataclass(frozen=True)
class Difference:
    sheet: str
    left: str
    right: str
    first: str
    second: str
    delta: str
    kind: str
    details: str


@dataclass
class Comparison:
    rows: list[Difference]
    checked: int = 0
    calculated: int = 0
    unresolved: int = 0


MISSING = object()
SMALL = "Разница менее 0,000001"
VISIBILITY = "Видимость листа"
SHEET_STATES = {"visible": "виден", "hidden": "скрыт", "veryHidden": "глубоко скрыт (veryHidden)"}


def show(v):
    if v is MISSING:
        return "Нет результата"
    if v is None:
        return "Пусто"
    if isinstance(v, Decimal):
        return format(v,"f").replace(".",",")
    if isinstance(v, bool):
        return "ИСТИНА" if v else "ЛОЖЬ"
    if isinstance(v, tuple):
        return v[1]
    return v or '""'


def compact(value):
    """Малые хвосты округляем только для показа. Полная запись есть под таблицей."""
    if not isinstance(value, Decimal):
        return show(value)
    if not value:
        return "0"
    if abs(value)<Decimal("0.000001") or abs(value)>=Decimal("1e13"):
        return f"{value:.4E}".replace(".",",")
    digits=2 if abs(value-value.quantize(Decimal("0.01")))<Decimal("0.000001") else 8
    return f"{value:,.{digits}f}".replace(","," ").replace(".",",")


class Reader:
    def __init__(self,path):
        try:
            self.book = Workbook(path)
        except ReportError as exc:
            raise ReportError(f"Не удалось прочитать книгу {path.name}. Проверьте формат и целостность XLSX.") from exc
        if not self.book.sheets:
            raise ReportError(f"{path.name}: в книге нет листов.")
        self.formulas = {name:expanded_formulas(s) for name,s in self.book.sheets.items()}
        self.active = set()
        self.calculated = set()
        self.value = lru_cache(maxsize=100000)(self._value)

    def _value(self, name, ref):
        sheet = self.book.sheets[name]
        cell = sheet.cells.get(ref)
        if cell is None:
            return None
        kind = cell.getAttribute("t")
        raw = sheet.value(ref)
        key = name, ref
        formula = self.formulas[name].get(ref)
        if formula and not raw and not (kind=="str" and child(cell,"v") is not None):
            if key in self.active or len(self.active)>40:
                return MISSING
            self.active.add(key)
            try:
                def resolve(tab, addr):
                    if tab not in self.book.sheets:
                        raise Unsupported
                    v = self.value(tab, addr)
                    if v is MISSING or isinstance(v,tuple):
                        raise Unsupported
                    return v
                result = evaluate(formula,name,resolve)
                self.calculated.add(key)
                return result
            except (Unsupported, ArithmeticError, RecursionError, ValueError):
                return MISSING
            finally:
                self.active.remove(key)
        if kind=="inlineStr":
            return "".join(t.firstChild.data for t in cell.getElementsByTagNameNS("*","t") if t.firstChild)
        if kind=="e":
            # Пустая ячейка с оформлением может иметь t="e" без значения.
            return ("Ошибка",raw) if raw else None
        if kind=="b":
            return raw=="1" if raw else None
        if kind in ("n",""):
            if not raw:
                return None
            try:
                value=Decimal(raw)
                if not value.is_finite() or not -324<=value.adjusted()<=308:
                    raise InvalidOperation
                return value
            except InvalidOperation as exc:
                raise ReportError(f"{name}!{ref}: некорректное число в XLSX.") from exc
        return raw


def compare(first, second):
    left, right = checked_paths([first, second])
    return compare_readers(Reader(left), Reader(right))


def compare_readers(a, b):
    result = Comparison([])
    for name in dict.fromkeys([*a.book.sheets,*b.book.sheets]):
        x,y = a.book.sheets.get(name),b.book.sheets.get(name)
        if x is None or y is None:
            result.rows.append(Difference(name,"—","—","Есть" if x else "Нет","Есть" if y else "Нет",
                                          "","Нет листа","Лист есть только в одной книге."))
            continue
        if x.state != y.state:
            before, after = (SHEET_STATES.get(s.state, s.state) for s in (x, y))
            result.rows.append(Difference(name, "—", "—", before, after, "", VISIBILITY,
                                          f"{name} · {before} → {after}"))
        refs = sorted(x.cells.keys() | y.cells.keys(),key=lambda k:address(k)[::-1])
        pairs = ((ref,ref) for ref in refs)
        for l,r in pairs:
            v,w = a.value(name,l),b.value(name,r)
            f,g = a.formulas[name].get(l,""),b.formulas[name].get(r,"")
            if v is None and w is None and not (f or g):
                continue
            result.checked += 1
            delta = ""
            if v is MISSING or w is MISSING:
                kind = "Нет результата формулы"
                result.unresolved += 1
            elif isinstance(v,tuple) or isinstance(w,tuple):
                kind = "Ошибка Excel"
                result.unresolved += 1
            elif type(v)==type(w) and v==w:
                if f==g:
                    continue
                kind = "Разные формулы"
            elif isinstance(v,Decimal) and isinstance(w,Decimal):
                delta = compact(w-v)
                if abs(w-v)<Decimal("0.000001"):
                    kind = SMALL
                else:
                    kind = "Разные числа"
            elif v is None or w is None:
                kind = "Пустая ячейка"
            else:
                kind = "Текст или тип"
            lines = [f"{name} · {kind}"]
            expressions=[]
            for reader,ref,val,formula,tag in [(a,l,v,f,"1"),(b,r,w,g,"2")]:
                source = ""
                if formula:
                    source = (" · вычислено локально" if (name,ref) in reader.calculated else
                              " · нет сохранённого значения" if val is MISSING else " · значение из книги")
                lines.append(f"{tag} · {ref} = {show(val)}{source}")
                if formula:
                    expressions.append(f"{tag} · {ref}   ={formula}")
            if delta:
                lines.insert(1,"Точная разница (2 − 1)  " + show(w-v))
            result.rows.append(Difference(name,l,r,compact(v),compact(w),delta,kind,"\n".join(lines+expressions)))
    result.calculated = len(a.calculated)+len(b.calculated)
    return result
