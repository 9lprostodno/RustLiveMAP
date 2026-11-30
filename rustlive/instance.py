"""Один экземпляр программы: второй запуск будит первый и завершается."""

from PySide6.QtCore import QObject, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket

NAME = "RustLiveMap-single-instance"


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
