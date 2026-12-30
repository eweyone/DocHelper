"""Рабочий поток публикует только последний полный снимок без очереди событий."""
from contextvars import ContextVar
from time import monotonic

_current = ContextVar("progress", default=None)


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
