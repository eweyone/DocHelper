"""PDFium не допускает параллельных вызовов даже для разных документов."""
from functools import wraps
from threading import RLock

# Вложенные вызовы (проверка результата, конвертация копии) идут в том же потоке.
pdf_lock = RLock()


def serialized(function):
    @wraps(function)
    def call(*args, **kwargs):
        with pdf_lock:
            return function(*args, **kwargs)
    return call
