"""Локальный запрос обычного закрытия окна перед удалением."""
from uuid import NAMESPACE_URL, uuid5

from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication

from . import installer
from .updates import UpdateError


def channel(home):
    return "Docami-" + uuid5(NAMESPACE_URL, str(home).casefold()).hex


def listen(window):
    server = QLocalServer(window)
    server.setSocketOptions(QLocalServer.UserAccessOption)

    def connected():
        socket = server.nextPendingConnection()
        socket.disconnected.connect(socket.deleteLater)

        def receive():
            if not socket.canReadLine():
                return
            request = socket.readLine(64).data()
            socket.disconnectFromServer()
            if request != b"uninstall\n" or not (window.data / "install.lock").is_file():
                return
            if (window.active_work() or window.updates.installing or window.updates.busy
                    or QApplication.activeModalWidget()):
                return
            window.updates.later = True  # Не запускать подготовленное обновление при закрытии.
            window.settings.sync()
            window.close()

        socket.readyRead.connect(receive)
        receive()

    server.newConnection.connect(connected)
    server.listen(channel(window.data))
    return server


def close_and_lock(home):
    lock = installer.file_lock(home, "app.lock")
    if lock:
        return lock
    socket = QLocalSocket()
    socket.connectToServer(channel(home))
    if socket.waitForConnected(1000):
        socket.write(b"uninstall\n")
        socket.waitForBytesWritten(1000)
        socket.disconnectFromServer()
        lock = installer.file_lock(home, "app.lock", 5000)
    if not lock:
        raise UpdateError("Сохраните результаты, закройте Docami и повторите удаление.")
    return lock
