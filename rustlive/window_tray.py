"""Rust Live Map: значок в трее, закрытие окна и выход с вопросом про сервер."""

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QApplication, QMenu, QMessageBox, QSystemTrayIcon

from .branding import app_icon


class TrayMixin:
    def setup_tray(self):
        self._really_quit = False
        self.tray = None
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        t = QSystemTrayIcon(app_icon(), self)
        t.setToolTip("Rust Live Map")
        m = QMenu()
        a = QAction("Открыть", self)
        a.triggered.connect(lambda *_: self.show_from_tray())
        m.addAction(a)
        self.tray_srv = QAction("", self)
        self.tray_srv.triggered.connect(lambda *_: self.toggle_local_server())
        m.addAction(self.tray_srv)
        m.addSeparator()
        q = QAction("Выход", self)
        q.triggered.connect(lambda *_: self.request_exit())
        m.addAction(q)
        m.aboutToShow.connect(self._tray_menu_refresh)
        t.setContextMenu(m)
        t.activated.connect(self._tray_activated)
        t.show()
        self.tray, self._tray_menu = t, m

    def _tray_menu_refresh(self):
        on = self.ls_enabled()
        self.tray_srv.setVisible(on)
        if on:
            self.tray_srv.setText(self.a_srv.text())

    def _tray_activated(self, reason):
        if reason in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick):
            self.show_from_tray()

    def tray_enabled(self):
        return self.tray is not None and bool(self.cfg.get("tray_on_close", True))

    def show_from_tray(self):
        # showNormal() раньше сбрасывал «развёрнуто на весь экран»: окно, спрятанное в трей развёрнутым,
        # возвращалось маленьким. Снимаем только «свёрнуто», остальное состояние окна сохраняется.
        st = self.windowState()
        if st & Qt.WindowState.WindowMinimized:
            self.setWindowState(st & ~Qt.WindowState.WindowMinimized)
        self.show()
        self.raise_()
        self.activateWindow()

    def start_minimized(self):
        """Запуск с Windows (--minimized): сразу в трей, если он есть."""
        if self.tray is not None:
            self.hide()
        else:
            self.showMinimized()

    def request_exit(self):
        """Настоящий выход: если сервер запущен из программы — спрашиваем, что с ним делать."""
        if self.ls_enabled() and self.ls_state() and self._ls_stop is None:
            box = QMessageBox(self)
            box.setWindowTitle("Выход")
            box.setText("Сервер Rust сейчас работает.\n\nЧто сделать с ним при выходе из программы?\n\n"
                        "• Сервер оставить — программа закроется, а сервер и игроки продолжат работать.\n"
                        "• Сервер остановить — мир сохранится, игроки будут отключены, сервер выключится.")
            stop = box.addButton("Выйти и ОСТАНОВИТЬ сервер", QMessageBox.ButtonRole.DestructiveRole)
            keep = box.addButton("Выйти, сервер ОСТАВИТЬ работать", QMessageBox.ButtonRole.AcceptRole)
            box.addButton("Не выходить", QMessageBox.ButtonRole.RejectRole)
            box.exec()
            clicked = box.clickedButton()
            if clicked is stop:
                self.stop_local_server(exit_after=True)
                return
            if clicked is not keep:
                return
        elif self._ls_stop is not None:
            self._ls_exit_after = True       # уже останавливается — выйдем по окончании
            return
        self.finish_exit()

    def finish_exit(self):
        self._really_quit = True
        if self.tray is not None:
            self.tray.hide()
        self.close()                   # closeEvent останавливает потоки и сам выходит, когда они закончатся
        if not getattr(self, "_exit_started", False):
            QApplication.quit()

    def handle_close(self, e):
        """True — окно только прячем (в трей), событие проигнорировано."""
        if not self._really_quit and self.tray_enabled():
            e.ignore()
            self.hide()
            if not getattr(self, "_tray_hint", False):
                self._tray_hint = True
                self.tray.showMessage("Rust Live Map", "Программа работает в трее. «Выход» — в меню значка.",
                                      QSystemTrayIcon.MessageIcon.Information, 4000)
            return True
        if not self._really_quit:
            # трей выключен или недоступен: обычное закрытие, но спрашиваем про сервер
            if self.ls_enabled() and self.ls_state() and self._ls_stop is None:
                e.ignore()
                self.request_exit()
                return True
        return False
