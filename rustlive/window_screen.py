"""Rust Live Map: раскладка панелей и вывод карты на весь экран / в отдельное окно / на другой монитор."""

import base64

from PySide6.QtCore import QPoint, QSize, QTimer, Qt, Signal
from PySide6.QtGui import QGuiApplication, QKeySequence, QShortcut
from PySide6.QtWidgets import QLabel, QMenu, QSizePolicy, QToolButton, QVBoxLayout, QWidget

from . import icons
from .config import save_config
from .uifit import FRAME_H, avail_rect, keep_on_screen

MAP_MIN_W, MAP_MIN_H = 300, 220      # карта не сжимается в полоску: в узком окне сначала уступают панели
DEFAULT_W, DEFAULT_H = 1900, 1000    # окно при первом запуске на мониторе больше Full HD (2560×1440 и т. п.)


class MapFloatWindow(QWidget):
    """Отдельное окно, в которое переезжает карта. Esc или закрытие окна возвращает её на место, F11 — весь экран."""
    closed = Signal()

    def __init__(self, view):
        super().__init__()
        self.setWindowTitle("Rust Live Map — карта")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(view)
        QShortcut(QKeySequence("Esc"), self, activated=self.close)
        QShortcut(QKeySequence("F11"), self, activated=self.toggle_full)

    def toggle_full(self):
        if self.isFullScreen():
            self.showNormal()
        else:
            self.showFullScreen()

    def closeEvent(self, e):
        super().closeEvent(e)
        self.closed.emit()


class ScreenMixin:
    """Раскладка панелей (запоминается между запусками) и кнопка «⛶» в правом нижнем углу карты."""

    # ---- раскладка панелей ----
    def restore_layout(self):
        """Размер и положение окна, раскладка панелей — из конфига (как было при выходе). Если их нет или они
        не читаются — окно по размеру экрана и раскладка по умолчанию."""
        ok_geo = False
        geo = self.cfg.get("win_geometry")
        if geo:
            try:
                ok_geo = bool(self.restoreGeometry(base64.b64decode(geo)))   # Qt сам возвращает окно на экран
            except Exception:
                ok_geo = False
        if not ok_geo:
            self.default_geometry()
        ok = False
        st = self.cfg.get("dock_state")
        if st:
            try:
                ok = bool(self.restoreState(base64.b64decode(st)))
            except Exception:
                ok = False
        if not ok:
            self.default_layout()

    def default_geometry(self):
        """Первый запуск: окно под экран. До Full HD включительно (и ноутбуки с масштабом Windows 125–150 %) —
        сразу развёрнуто: в окне меньше экрана панель инструментов уже не влезает с подписями. На большом
        мониторе — окно 1900×1000 по центру."""
        a = avail_rect(self)
        if a.width() < DEFAULT_W + 300 or a.height() < DEFAULT_H + FRAME_H + 60:
            self.resize(int(a.width() * 0.9), int(a.height() * 0.9) - FRAME_H)
            self.move(a.center() - QPoint(self.width() // 2, (self.height() + FRAME_H) // 2))
            self.setWindowState(self.windowState() | Qt.WindowState.WindowMaximized)
        else:
            self.resize(DEFAULT_W, DEFAULT_H)
            self.move(a.center() - QPoint(DEFAULT_W // 2, (DEFAULT_H + FRAME_H) // 2))

    def default_layout(self):
        self.chat_dock.show()
        self.panel_dock.show()
        QTimer.singleShot(0, self._default_sizes)

    def _default_sizes(self):
        """Ширина панелей — от ширины окна: на большом мониторе как раньше (чат 270, статистика — все вкладки
        целиком), в узком окне панели уже, и карте остаётся место."""
        w = max(800, self.width())
        chat = max(180, min(270, int(w * 0.19)))
        panel = max(self.panel_dock.minimumWidth(), min(getattr(self, "_panel_pref_w", 400), int(w * 0.32)))
        self.resizeDocks([self.chat_dock, self.panel_dock], [chat, panel], Qt.Orientation.Horizontal)

    def reset_layout(self):
        self.cfg.pop("dock_state", None)
        for d, area in ((self.chat_dock, Qt.DockWidgetArea.LeftDockWidgetArea),
                        (self.panel_dock, Qt.DockWidgetArea.RightDockWidgetArea)):
            d.setFloating(False)
            self.addDockWidget(area, d)
        self.default_layout()

    def save_layout(self):
        try:
            self.cfg["win_geometry"] = base64.b64encode(bytes(self.saveGeometry())).decode("ascii")
            self.cfg["dock_state"] = base64.b64encode(bytes(self.saveState())).decode("ascii")
            save_config(self.cfg)
        except Exception:
            pass

    def ensure_on_screen(self):
        """Окно, отдельные панели и окно карты — на видимых экранах. Нужно после отключения монитора или смены
        разрешения: панель, сохранённая на втором мониторе, иначе открылась бы за краем экрана."""
        if self.isVisible():
            keep_on_screen(self)
        for d in (self.chat_dock, self.panel_dock):
            if d.isFloating() and d.isVisible():
                keep_on_screen(d)
        w = getattr(self, "map_win", None)
        if w is not None and w.isVisible():
            keep_on_screen(w)

    def _screens_changed(self, *_):
        QTimer.singleShot(400, self.ensure_on_screen)       # Windows сам переносит окна — проверяем после него

    # ---- карта на весь экран / на другой монитор ----
    def setup_map_screen(self):
        self.map_win = None
        # карта лежит в контейнере, который остаётся центральным виджетом всегда: размеры панелей не прыгают,
        # когда карта уезжает в отдельное окно и возвращается
        self.takeCentralWidget()
        self.map_box = QWidget()
        self.map_lay = QVBoxLayout(self.map_box)
        self.map_lay.setContentsMargins(0, 0, 0, 0)
        self.map_lay.addWidget(self.view)
        self.map_box.setMinimumSize(MAP_MIN_W, MAP_MIN_H)
        self.setCentralWidget(self.map_box)
        self.map_ph = QLabel(icons.rich("Карта открыта в отдельном окне.\nВернуть: Esc в том окне или кнопка ⛶ на карте.",
                                         px=18, escape=True))
        self.map_ph.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.map_ph.setStyleSheet("color:#888;font-size:14px")
        self.map_ph.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        self.map_ph.setMinimumSize(0, 0)
        self.map_ph.hide()
        self.map_lay.addWidget(self.map_ph)
        vp = self.view.viewport()
        self.fs_btn = QToolButton(vp)
        self.fs_btn.setIcon(icons.icon("⛶"))
        self.fs_btn.setIconSize(QSize(18, 18))        # логические пиксели: при 150 % растр 27 px, без размытия
        self.fs_btn.setToolTip("Карта на весь экран, в отдельное окно или на другой монитор")
        self.fs_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.fs_btn.setFixedSize(34, 34)
        self.fs_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.fs_btn.setStyleSheet(
            "QToolButton{background:rgba(18,18,20,205);color:#e6e6e6;border:1px solid rgba(255,255,255,40);"
            "border-radius:9px;font-size:17px;padding:0}"
            "QToolButton:hover{background:rgba(60,60,66,230)}QToolButton::menu-indicator{image:none}")
        self.fs_menu = QMenu(self.fs_btn)
        self.fs_menu.aboutToShow.connect(self._fill_screen_menu)
        self.fs_btn.setMenu(self.fs_menu)
        self.fs_btn.show()
        self.view.resized.connect(self._place_fs_btn)
        self._place_fs_btn()
        app = QGuiApplication.instance()
        if app is not None:
            app.screenAdded.connect(self._screens_changed)
            app.screenRemoved.connect(self._screens_changed)

    def _place_fs_btn(self):
        vp = self.view.viewport()
        x, y = max(8, vp.width() - self.fs_btn.width() - 12), max(8, vp.height() - self.fs_btn.height() - 12)
        if self.fs_btn.x() != x or self.fs_btn.y() != y:      # зовётся и на каждый шаг прокрутки карты
            self.fs_btn.move(x, y)
            self.fs_btn.raise_()

    def _fill_screen_menu(self):
        m = self.fs_menu
        m.clear()
        if self.map_win is not None:
            m.addAction("↩ Вернуть карту в главное окно (Esc)", self.return_map)
            m.addSeparator()
            m.addAction("Весь экран / обычное окно (F11)", self.map_win.toggle_full)
            m.addSeparator()
        else:
            m.addAction("⛶ На весь экран", lambda: self.detach_map(True, self.screen()))
            m.addAction("🗗 В отдельное окно", lambda: self.detach_map(False, self.screen()))
            m.addSeparator()
        scr = QGuiApplication.screens()
        if len(scr) > 1:
            for i, s in enumerate(scr, 1):
                g = s.geometry()
                name = f"Монитор {i} ({g.width()}×{g.height()})"
                m.addAction(f"⛶ Весь экран: {name}", lambda s=s: self.detach_map(True, s))
            m.addSeparator()
            for i, s in enumerate(scr, 1):
                g = s.geometry()
                m.addAction(f"🗗 Окно на мониторе {i}", lambda s=s: self.detach_map(False, s))
        icons.apply_menu(m)

    def detach_map(self, full, screen):
        """Переносит карту в отдельное окно (на весь экран выбранного монитора или обычным окном)."""
        if self.map_win is None:
            self.map_lay.removeWidget(self.view)
            self.map_ph.show()
            self.map_win = MapFloatWindow(self.view)
            self.map_win.closed.connect(self.return_map)
        w = self.map_win
        if w.isFullScreen():
            # сначала выйти из полноэкранного режима: иначе Windows при showNormal вернёт окно на прежний монитор
            w.showNormal()
        if screen is not None:
            try:
                w.setScreen(screen)
            except Exception:
                pass
            g = screen.availableGeometry()                  # без панели задач
            w.resize(max(320, min(1280, g.width() - 120)), max(240, min(860, g.height() - 120 - FRAME_H)))
            w.move(g.topLeft() + QPoint(min(60, max(0, g.width() - w.width()) // 2),
                                        min(60, max(0, g.height() - w.height() - FRAME_H) // 2)))
        w.show()
        if full:
            w.showFullScreen()
        w.raise_()
        w.activateWindow()
        self.view.setFocus()
        QTimer.singleShot(0, self._place_fs_btn)

    def return_map(self):
        w = self.map_win
        if w is None:
            return
        self.map_win = None
        try:
            w.closed.disconnect()
        except Exception:
            pass
        self.map_ph.hide()
        self.map_lay.insertWidget(0, self.view)
        self.view.show()
        w.close()
        w.deleteLater()
        QTimer.singleShot(0, self._place_fs_btn)
