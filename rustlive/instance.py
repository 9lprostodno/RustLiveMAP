"""Один экземпляр программы: второй запуск будит первый и завершается."""

import getpass
import re

from PySide6.QtCore import QObject, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket


def _user_tag():
    try:
        user = getpass.getuser()
    except Exception:
        return ""
    return "-" + re.sub(r"[^A-Za-z0-9_.-]", "_", user)[:40]


# Своё имя у каждого пользователя Windows: именованные каналы общие для всех сеансов, и на сервере, куда заходят
# по RDP под разными учётками, программа второго пользователя молча закрывалась, «будя» чужую копию.
NAME = "RustLiveMap-single-instance" + _user_tag()


def notify_running(name=NAME, timeout=300):
    """True, если уже запущена другая копия (ей отправлено «покажись»)."""
    s = QLocalSocket()
    s.connectToServer(name)
    if not s.waitForConnected(timeout):
        return False
    s.write(b"show")
    s.waitForBytesWritten(timeout)
    s.disconnectFromServer()
    return True


class InstanceServer(QObject):
    show_requested = Signal()

    def __init__(self, name=NAME, parent=None):
        super().__init__(parent)
        self.server = QLocalServer(self)
        QLocalServer.removeServer(name)        # хвост от аварийно закрытой копии
        self.ok = self.server.listen(name)
        self.server.newConnection.connect(self._conn)

    def _conn(self):
        while self.server.hasPendingConnections():
            sock = self.server.nextPendingConnection()
            sock.readyRead.connect(sock.readAll)
            sock.disconnected.connect(sock.deleteLater)
            self.show_requested.emit()
