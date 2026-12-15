"""Rust Live Map: модуль window."""

import sys
import time

from PySide6.QtCore import QTimer, Qt, Signal
from PySide6.QtWidgets import QApplication, QMainWindow

from .config import (
    load_config,
)
from .mapview import (
    MapView,
)
from .window_build import (
    BuildMixin,
)
from .window_cards import (
    CardsMixin,
)
from .window_chat import (
    ChatMixin,
)
from .window_heat import (
    HeatMixin,
)
from .window_map import (
    MapMixin,
)
from .window_monuments import (
    MonumentsMixin,
)
from .window_players import (
    PlayersMixin,
)
from .window_profiles import (
    ProfilesMixin,
)
from .window_screen import (
    ScreenMixin,
)
from .window_charts import (
    ChartsMixin,
)
from .window_tasks import (
    TasksMixin,
)
from .window_update import (
    UpdateMixin,
)
from .window_localserver import (
    LocalServerMixin,
)
from .window_firstrun import FirstRunMixin
from .window_tray import TrayMixin
from .window_teams import (
    TeamsMixin,
)
from .window_moderation import ModerationMixin
from .window_news import NewsMixin
from .window_status import (
    StatusMixin,
)
from . import threads
from .threads import Graveyard


class MainWindow(MapMixin, HeatMixin, StatusMixin, PlayersMixin, ModerationMixin, ProfilesMixin, CardsMixin, ChatMixin, BuildMixin, ScreenMixin, MonumentsMixin, TeamsMixin, TasksMixin, NewsMixin, UpdateMixin, LocalServerMixin, TrayMixin, FirstRunMixin, ChartsMixin, QMainWindow):
    wipe_changed = Signal(int, str, int)   # из потока консоли -> в UI
    db_ready = Signal(str)                 # фоновое чтение статистики готово ("summary" | "all") -> в UI

    def __init__(self):
        super().__init__()
        self.setWindowTitle("Rust Live Map")

        self.cfg = load_config()
        self.players = []
        self.selected = None
        self.bases = []
        self.selected_base = None
        self.rcon = None
        self._graveyard = Graveyard(self)     # остановленные потоки живут здесь, пока не закончатся сами
        self._console_up = False              # консоль сервера подключена (см. StatusMixin.console_ready)
        self._players_stale = False           # сервер не ответил на запрос игроков — список прежний
        self.bases_worker = None
        self.teams_worker = None
        self.team_dialogs = {}
        self._teams_sig = None
        self.chat_worker = None
        self.player_heat = None        # SteamID игрока, чьи передвижения показаны на карте
        self._all_sig = None
        self._chat_status_last = ""
        self.log_store = self.open_store_or_ask()     # занята другой программой — «Повторить / Выход»
        if self.log_store is None:
            sys.exit(0)                               # потоки ещё не запущены, сохранять нечего
        self.attach_store()
        self.wipe_changed.connect(self.on_new_wipe)
        self.db_ready.connect(self.on_db_ready)
        self.map_stale = False
        self._map_prompted = False
        self._host_warned = False
        self._period_sig = None
        self._hl_event = None
        self._table_sig = None
        self._memo_cache = {}
        self._html_cache = {}
        self._tick = 0
        self.render_worker = None
        self.fetch_worker = None
        self.src_worker = None
        self.archive_wipe = None     # вайп, чья архивная карта сейчас на экране (None — текущий, «живая» карта)
        self._arch_seed = None
        self._arch_prev = None
        self._heat_sig = None          # слой Heatmap на экране посчитан для этой подписи
        self._heat_want = None         # ... а в фоне считается для этой (последний запрос)
        self._heat_result = None       # готовый результат из фона (window_heat.apply_heat_result)
        self._all_marks_sig = None
        self._all_marks_cache = []
        self._all_owners = {}

        self.view = MapView()
        self.view.world_size = float(self.cfg["world_size"])
        self.view.grid_visible = bool(self.cfg.get("show_grid"))
        self.view.player_clicked.connect(self.select_player)
        self.view.base_clicked.connect(self.select_base)
        self.view.empty_clicked.connect(self.clear_selection)
        self.view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.view.customContextMenuRequested.connect(self.map_menu)
        self.view.event_clicked.connect(self.on_event_clicked)
        self.view.cursor_world.connect(self.on_cursor)
        self.setCentralWidget(self.view)

        self._build_toolbar()
        self._build_dock()
        self._build_dates_label()
        self._build_statusbar()
        self.setup_map_screen()
        self.setup_monuments()
        self.setup_tasks()
        self.setup_news()
        self.setup_update()
        self.setup_localserver()
        self.setup_tray()
        self.charts_win = None
        self.restore_layout()

        self.load_profile_map()
        self.fill_periods(True)
        self.sync_map_to_period()

        self.start_rcon()
        QTimer.singleShot(700, self.auto_load_map)
        if not self.rcon_configured():      # первый запуск — сразу предлагаем настроить сервер
            QTimer.singleShot(400, self.run_first_setup)

        self.stats_timer = QTimer(self)
        self.stats_timer.timeout.connect(self.on_stats_tick)
        self.stats_timer.start(5000)
        QTimer.singleShot(2500, self.check_long_wipes)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.schedule_toolbar_adapt()        # узкое окно — подписи кнопок сжимаются до значков
        keeper = getattr(self, "dock_keeper", None)
        if keeper is not None:               # окно стало шире — панели возвращаются к прежней ширине
            keeper.window_resized()

    def showEvent(self, e):
        super().showEvent(e)
        if not getattr(self, "_shown_once", False):
            self._shown_once = True
            QTimer.singleShot(0, self.adapt_toolbar)
            QTimer.singleShot(0, self.ensure_on_screen)     # панели, сохранённые на отключённом мониторе
            keeper = getattr(self, "dock_keeper", None)
            if keeper is not None:           # ширина панелей при первом запуске v8 (раньше её не запоминали)
                QTimer.singleShot(800, keeper.remember_current)
        else:
            self.schedule_toolbar_adapt()

    def attach_store(self):
        """Колбэки базы статистики (вызываются из фоновых потоков) -> сигналы в UI-поток."""
        self.log_store.wipe_cb = lambda wid, seed, world: self.wipe_changed.emit(int(wid), str(seed), int(world or 0))
        self.log_store.ready_cb = self.db_ready.emit

    def on_db_ready(self, what):
        if what == "heat":
            self.apply_heat_result()
        elif what == "summary" and self.tabs.currentWidget() is self.server_view:
            self.refresh_server_tab()
        elif what == "all" and self.tabs.currentWidget() is self.all_tab:
            self.refresh_all_table()

    EXIT_WAIT = 8.0          # сек: столько после закрытия окна ждём, пока потоки остановятся сами

    def closeEvent(self, e):
        if self.handle_close(e):
            return
        if getattr(self, "_exit_started", False):         # повторное закрытие, пока ждём потоки
            e.accept()
            return
        self._exit_started = True
        self.save_layout()
        self.return_map()
        for attr in ("files_win", "charts_win", "console_win", "tasks_win", "news_win", "actions_win"):
            win = getattr(self, attr, None)
            if win is not None:
                try:
                    win.close()
                except RuntimeError:                    # окно уже закрыто и удалено
                    pass
        for t in (self.stats_timer, self.task_timer, self.ls_timer):    # во время выхода ничего не запускаем
            t.stop()
        if getattr(self, "_ls_worker", None) is not None:          # идёт обновление сервера — прерываем
            self._ls_worker.stop()
        self.stop_rcon()
        if self.fetch_worker and self.fetch_worker.isRunning():
            self.fetch_worker.stop()
        self.stop_update()
        for d in list(self.team_dialogs.values()):
            try:
                d.close()
            except RuntimeError:
                pass
        if self.tray is not None:
            self.tray.hide()
        super().closeEvent(e)
        self.hide()
        # Потоки получили stop(). Обычно все выходят за доли секунды; зависшее подключение к серверу или рендер
        # карты — дольше. Окно уже скрыто, программа ждёт их до EXIT_WAIT секунд и только потом выходит.
        # Если поток так и не остановился, app.main завершает процесс без аварии (см. threads.alive).
        self._exit_deadline = time.time() + self.EXIT_WAIT
        self._exit_when_idle()

    def _exit_when_idle(self):
        if threads.alive() and time.time() < self._exit_deadline:
            QTimer.singleShot(100, self._exit_when_idle)
            return
        self._graveyard.reap()
        try:
            self.log_store.close(wait=5.0)              # после потока консоли: он пишет в эту базу
        except Exception as ex:
            print(f"Закрытие базы статистики: {ex}")
        try:                                            # действия без ответа сервера — так и отметить в журнале
            self.sweep_mod_pending(time.time() + 10 ** 6)
            self.action_log().close()
        except Exception as ex:
            print(f"Закрытие журнала действий: {ex}")
        QApplication.quit()
