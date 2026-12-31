"""Рабочий поток публикует только последний полный снимок без очереди событий."""
from contextvars import ContextVar
from time import monotonic

_current = ContextVar("progress", default=None)


def size_text(total, done=None):
    for divisor, unit in ((1024**2, "МБ"), (1024, "КБ"), (1, "Б")):
        if total >= divisor or divisor == 1:
            values = (total,) if done is None else (done, total)
            numbers = (f"{value/divisor:.1f}" if divisor > 1 else str(value) for value in values)
            return " из ".join(numbers).replace(".", ",") + " " + unit


class Progress:
    def __init__(self, title):
        self.started = monotonic()
        self.value = (title, 0, 0, "")

    def track(self, work):
        token = _current.set(self)
        try:
            return work()
        finally:
            _current.reset(token)


def report(title, done=0, total=0, unit=""):
    state = _current.get()
    if state is not None:
        state.value = (title, done, total, unit)


def copy_with_progress(source, target, title):
    total = source.stat().st_size
    with source.open("rb") as src, target.open("xb") as dst:
        while chunk := src.read(1024**2):
            dst.write(chunk)
            report(title, dst.tell(), total, "МБ")
