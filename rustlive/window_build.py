"""Rust Live Map: модуль window_build."""

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QAction, QActionGroup, QColor, QIcon, QKeySequence, QPainter, QPixmap
from PySide6.QtWidgets import QAbstractItemView, QDockWidget, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMenu, QProgressBar, QSizePolicy, QSplitter, QStackedWidget, QTabWidget, QTableWidget, QTextBrowser, QToolBar, QToolButton, QVBoxLayout, QWidget
from collections import deque

from .dialogs import (
    PeriodCombo,
)
from .mapview import (
    HeatLegend,
    HudChip,
)
from . import __version__, icons
from .uifit import AlertLabel, ElideCombo, ElideLabel, HoverCard, LayoutWatch, StickToBottom, compact_text

PANEL_MIN_W = 300       # панель статистики уже этого не сжимается; вкладки, которым не хватило места, листаются стрелками
CHAT_MIN_W = 160


class BuildMixin:
    """Построение интерфейса: панель инструментов, панели, строка статуса."""

    # ---------- UI ----------
    def _build_toolbar(self):
        tb = QToolBar("Главная")
        tb.setObjectName("main_toolbar")             # без имени QMainWindow.saveState ругается и не сохраняет её
        tb.setMovable(False)
        # цветные значки вместо эмодзи: высотой со строку текста — кнопки не выше прежних, при 125–200 % в Windows
        # значок растёт вместе с текстом (логические пиксели Qt), растр — под плотность экрана (icons.py)
        tb.setIconSize(icons.text_size(tb.font()))
        tb.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.toolbar = tb
        self.addToolBar(tb)
        self._tb_items = []                          # (кнопка или действие, уровень сжатия) — см. adapt_toolbar
        self._tb_full = {}                           # кнопка -> полный текст
        self._tb_tips = {}                           # кнопка/действие -> подсказка без сжатия
        self._tb_tip_set = {}                        # кнопка/действие -> подсказка, которую поставили мы сами
        self._tb_btns = {}                           # действие -> своя кнопка (у «Игроки» и «События» — со стрелкой)
        self._tb_level = 0
        self._tb_busy = False
        self._tb_timer = QTimer(self)
        self._tb_timer.setSingleShot(True)
        self._tb_timer.timeout.connect(self.adapt_toolbar)
        self._tb_sig = None                          # (ширина окна, ширина панели) после последнего подбора
        self._tb_ext_icon = None
        LayoutWatch(tb, self._tb_layout_changed)     # часы, даты, «Перезапуск через N с» меняют ширину панели

        self._tb_server_lbl = tb.addWidget(QLabel(" Сервер: "))
        self.profile_cb = ElideCombo()
        self.profile_cb.setMinimumContentsLength(12)     # длинное имя сервера не раздувает панель; список — во всю ширину
        self.profile_cb.setMinimumWidth(150)
        self.profile_cb.setToolTip("Профиль сервера: у каждого своя статистика, карта и настройки RCON")
        tb.addWidget(self.profile_cb)
        pbtn = QToolButton()
        pbtn.setText("⋯")
        pbtn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        pm = QMenu(pbtn)
        pm.addAction("➕ Добавить сервер…", self.add_profile)
        pm.addAction("✏ Переименовать…", self.rename_profile)
        pm.addAction("🗄 Удалить (в архив)…", self.delete_profile)
        icons.apply_menu(pm)
        pbtn.setMenu(pm)
        tb.addWidget(pbtn)
        tb.addSeparator()
        self.fill_profiles()
        self.profile_cb.currentIndexChanged.connect(self.on_profile_selected)

        self.a_conn = icons.apply(QAction("🔌 Подключиться", self))
        self.a_conn.setToolTip("Подключиться к серверу по RCON или отключиться (Ctrl+R)")
        self.a_conn.triggered.connect(self.toggle_rcon)
        tb.addAction(self.a_conn)

        self.a_srv = icons.apply(QAction("▶ Запустить сервер", self))           # виден только у профиля «Сервер на этом ПК»
        self.a_srv.setToolTip("Запустить или остановить сервер на этом компьютере")
        self.a_srv.triggered.connect(lambda *_: self.toggle_local_server())
        tb.addAction(self.a_srv)

        a_set = icons.apply(QAction("⚙ Настройки", self))
        a_set.setToolTip("Адрес сервера, RCON-пароль, папка сервера (Ctrl+,)")
        a_set.triggered.connect(lambda *_: self.open_settings())
        tb.addAction(a_set)
        for a in (self.a_conn, self.a_srv, a_set):
            self._tb_register(a, self.TB_ALL)

        self._panels_anchor = tb.addSeparator()      # сюда встаёт «Панели» (создаётся позже, когда готовы панели)

        mbtn = QToolButton()
        mbtn.setText("🗺 Карта")
        mbtn.setToolTip("Откуда взять карту")
        mbtn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        mm = QMenu(mbtn)
        self.a_map_update = mm.addAction("🗺 Обновить карту", lambda *_: self.fetch_map_from_server())
        mm.aboutToShow.connect(self._map_menu_texts)
        mm.addAction("🗂 Файлы сервера…", self.open_server_files)
        mm.addSeparator()
        mm.addAction("📁 Открыть папку архива карт", self.open_maps_dir)
        icons.apply_menu(mm)
        mbtn.setMenu(mm)
        tb.addWidget(mbtn)
        self._tb_register(mbtn, self.TB_SECONDARY)

        a_charts = icons.apply(QAction("📈 Графики", self))
        a_charts.setToolTip("Онлайн, FPS, память, объекты и сеть сервера за период")
        a_charts.triggered.connect(lambda *_: self.open_charts())
        tb.addAction(a_charts)
        self._tb_register(a_charts, self.TB_SECONDARY)

        tbtn = QToolButton()
        tbtn.setText("⏰ Задания")
        tbtn.setToolTip("Команды в консоль сервера по расписанию")
        tbtn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        tm = QMenu(tbtn)
        tm.addAction("➕ Новое задание…", self.new_task)
        tm.addAction("📋 Список заданий…", self.open_tasks)
        icons.apply_menu(tm)
        tbtn.setMenu(tm)
        tb.addWidget(tbtn)
        self._tb_register(tbtn, self.TB_SECONDARY)

        a_con = icons.apply(QAction("⌨ Консоль", self))
        a_con.setToolTip("Окно консоли сервера: журнал, строка состояния и ввод команд.\n"
                         "Журнал действий администратора — стрелка у кнопки или Ctrl+J "
                         "(в узком окне стрелки нет: Ctrl+J или меню игрока)")
        a_con.triggered.connect(lambda *_: self.open_console())
        # «Консоль»: клик — окно консоли, стрелка — журнал действий администратора. Отдельная кнопка «Журнал»
        # не влезала: в узком окне панель уходила за «»».
        # Сжатая до значка кнопка — без стрелки и меню (журнал — Ctrl+J и меню игрока), чтобы ширина панели и пороги
        # сжатия остались прежними.
        cbtn = QToolButton()
        self._con_btn = cbtn
        cbtn.setDefaultAction(a_con)
        cbtn.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
        cm = QMenu(cbtn)
        cm.addAction("⌨ Консоль сервера", lambda *_: self.open_console())
        cm.addAction("🛡 Журнал действий администратора…", lambda *_: self.open_actions())
        icons.apply_menu(cm)
        cbtn.setMenu(cm)
        self._con_menu = cm
        tb.addWidget(cbtn)
        self._tb_register(a_con, self.TB_SECONDARY, cbtn)

        # «Новости сервера»: репорты F7, кики/баны, админ и читы в чате; число непрочитанных — на значке
        self.a_news = icons.apply(QAction("📰 Новости", self))
        self.a_news.setToolTip("Новости сервера")
        self.a_news.triggered.connect(lambda *_: self.open_news())
        tb.addAction(self.a_news)
        self._tb_register(self.a_news, self.TB_SECONDARY)

        tb.addSeparator()

        self.a_fit = icons.apply(QAction("⤢ Вся карта в окне", self))
        self.a_fit.setToolTip("Показать карту целиком (Ctrl+0)")
        self.a_fit.triggered.connect(self.view.fit)      # в меню по правому клику на карте

        self.a_players = icons.apply(QAction("👥 Игроки", self, checkable=True))
        self.a_players.setChecked(bool(self.cfg.get("show_players", True)))
        self.a_players.setToolTip("Показывать игроков на карте. Выключено — позиции всё равно копятся для Heatmap\n"
                                  "(удобно для скриншотов Heatmap без маркеров).")
        # «Имена» и «HP» живут только в меню кнопки «Игроки»: флажок во весь размер значка, как в «Событиях»
        # (обычная галочка стиля Fusion в тёмной теме почти не видна)
        self.a_names = icons.menu_check(QAction("Имена", self, checkable=True))
        self.a_names.setToolTip("Подписи с никами игроков")
        self.a_names.setChecked(bool(self.cfg["show_names"]))
        self.a_hp = icons.menu_check(QAction("HP", self, checkable=True))
        self.a_hp.setToolTip("Полоска здоровья у игрока")
        self.a_hp.setChecked(bool(self.cfg["show_hp"]))
        self.a_bases = icons.apply(QAction("🏠 Базы", self, checkable=True))
        self.a_bases.setChecked(bool(self.cfg["show_bases"]))
        self.a_grid = icons.menu_check(icons.apply(QAction("▦ Сетка", self, checkable=True)))
        self.a_grid.setToolTip("Координатная сетка карты")
        self.a_grid.setChecked(bool(self.cfg.get("show_grid")))
        self.a_marks = QAction("✕ События", self, checkable=True)
        self.a_marks.setToolTip("Места убийств и смертей на карте.\nИгрок не выбран — события всех игроков "
                                "за период (последние 400), выбран — только его события.")
        self.a_marks.setChecked(bool(self.cfg.get("show_marks", True)))
        for a in (self.a_players, self.a_names, self.a_hp, self.a_bases, self.a_grid):
            a.toggled.connect(self.on_toggle)

        # «Игроки»: клик — показать/скрыть, стрелка — подписи (имена, HP)
        pb = QToolButton()
        pb.setDefaultAction(self.a_players)
        pb.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
        pmn = QMenu(pb)
        pmn.addAction(self.a_names)
        pmn.addAction(self.a_hp)
        pb.setMenu(pmn)
        tb.addWidget(pb)
        tb.addAction(self.a_bases)
        self._tb_register(self.a_players, self.TB_LAYERS, pb)
        self._tb_register(self.a_bases, self.TB_LAYERS)

        # «События»: клик — включить/выключить, стрелка — какие виды показывать
        self.a_marks.toggled.connect(self.on_toggle)
        mb = QToolButton()
        mb.setDefaultAction(self.a_marks)
        mb.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
        mm2 = QMenu(mb)
        self.cat_actions = {}
        on = set(self.cfg.get("marks_cats") or [])
        for cat, text in (("pvp", "⚔ PvP (убийства игроков)"), ("self", "💀 Суицид и среда (голод, падение…)"),
                          ("pve", "🐺 NPC, животные, техника")):
            ca = icons.menu_check(icons.apply(QAction(text, mm2, checkable=True)))   # флажок вместо значка: видно, что включено
            ca.setChecked(cat in on)
            ca.toggled.connect(self.on_marks_cats)
            mm2.addAction(ca)
            self.cat_actions[cat] = ca
        mb.setMenu(mm2)
        tb.addWidget(mb)
        self._tb_register(self.a_marks, self.TB_LAYERS, mb)

        hbtn = QToolButton()
        hbtn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        hbtn.setToolTip("Тепловая карта по всем игрокам: где ходят чаще всего или где чаще убивают.\n"
                        "Строится за выбранный период и показанный вайп.")
        hm = QMenu(hbtn)
        grp = QActionGroup(hm)
        grp.setExclusive(True)
        self.heat_actions = {}
        for mode, text in (("off", "Выключено"), ("move", "🚶 Передвижение игроков"),
                           ("pvp", "⚔ PvP-зоны (убийства игрок→игрок)")):
            a = icons.menu_check(icons.apply(QAction(text, hm, checkable=True)), radio=True)   # один из трёх — кружок
            a.setChecked(self.cfg.get("heat_mode", "off") == mode)
            a.triggered.connect(lambda _c=False, m=mode: self.set_heat_mode(m))
            grp.addAction(a)
            hm.addAction(a)
            self.heat_actions[mode] = a
        hbtn.setMenu(hm)
        self.heat_btn = hbtn
        tb.addWidget(hbtn)
        self._tb_register(hbtn, self.TB_LAYERS)
        self._heat_btn_text()

        # горячие клавиши
        for seq, fn in (("Ctrl+F", self.focus_search), ("Ctrl+0", self.view.fit),
                        ("Ctrl+R", self.toggle_rcon), ("Ctrl+,", self.open_settings),
                        ("Ctrl+J", lambda: self.open_actions())):
            sc = QAction(self)
            sc.setShortcut(QKeySequence(seq))
            sc.triggered.connect(fn)
            self.addAction(sc)

    def focus_search(self):
        self.panel_dock.show()
        self.tabs.setCurrentWidget(self.players_tab)
        self.search.setFocus()
        self.search.selectAll()

    # ---- узкое окно: подписи кнопок панели инструментов сжимаются до значков ----
    # Выбирается самый подробный уровень, который помещается в ширину окна:
    # 0 — всё полностью; 1 — слои карты (игроки, базы, события, Heatmap) значками; 2 — значками ещё «Панели»,
    # «Карта», «Графики», «Задания», «Консоль»; 3 — значками все кнопки, без подписи «Сервер:».
    # Полное название сжатой кнопки — в её подсказке. Если окно ещё уже — Qt прячет хвост панели за кнопку «»».
    TB_LEVELS = 4
    TB_LAYERS, TB_SECONDARY, TB_ALL = 1, 2, 3

    def _tb_register(self, obj, level, btn=None):
        self._tb_items.append((obj, level))
        if btn is not None:
            self._tb_btns[obj] = btn
        btn = btn if btn is not None else obj if isinstance(obj, QToolButton) else None
        if btn is not None:                          # свои кнопки (addWidget) не следуют настройкам панели
            btn.setIconSize(self.toolbar.iconSize())
            btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self._tb_tips[obj] = obj.toolTip()
        if isinstance(obj, QAction):
            obj.changed.connect(lambda o=obj: self._tb_on_change(o))
        else:
            self._tb_full[obj] = obj.text()
            key, rest = icons.split(obj.text())
            if key:                                  # «🗺 Карта» -> значок + «Карта» (сжатие — в _tb_apply)
                obj.setIcon(icons.icon(key))
                obj.setText(rest)

    def _tb_set_text(self, btn, text):
        """Текст кнопки панели, которая умеет сжиматься (вместо btn.setText)."""
        self._tb_full[btn] = text
        self._tb_apply(self._tb_level)
        self.schedule_toolbar_adapt()

    def _tb_on_change(self, _obj):
        """Текст действия поменялся (например «Подключиться» -> «Отключиться»): пересчитать сжатие."""
        if not self._tb_busy:
            self._tb_apply(self._tb_level)
            self.schedule_toolbar_adapt()

    def _tb_apply(self, level):
        busy, self._tb_busy = self._tb_busy, True      # свои setIconText/setToolTip не должны запускать пересчёт
        try:
            for obj, lvl in self._tb_items:
                compact = level >= lvl
                if isinstance(obj, QAction):
                    full = obj.text()
                    has_icon = not obj.icon().isNull()
                    want = compact_text(full) if compact and not has_icon else full
                    if obj.iconText() != want:
                        obj.setIconText(want if compact and not has_icon else "")   # пусто — Qt берёт подпись из text()
                else:
                    key, full = icons.split(self._tb_full.get(obj, obj.text()))
                    has_icon = key is not None
                    ic = icons.icon(key) if has_icon else QIcon()
                    if obj.icon().cacheKey() != ic.cacheKey():
                        obj.setIcon(ic)
                    want = compact_text(full) if compact and not has_icon else full
                    if obj.text() != want:
                        obj.setText(want)
                btn = self._tb_btns.get(obj) or (obj if isinstance(obj, QToolButton) else self.toolbar.widgetForAction(obj))
                if btn is not None:                  # со значком сжатая кнопка — только значок, подпись — в подсказке
                    style = (Qt.ToolButtonStyle.ToolButtonIconOnly if compact and has_icon
                             else Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
                    if btn.toolButtonStyle() != style:
                        btn.setToolButtonStyle(style)
                    if btn is getattr(self, "_con_btn", None):
                        want_menu = None if compact else self._con_menu
                        if btn.menu() is not want_menu:
                            btn.setPopupMode(QToolButton.ToolButtonPopupMode.DelayedPopup if compact
                                             else QToolButton.ToolButtonPopupMode.MenuButtonPopup)
                            btn.setMenu(want_menu)
                            # правило темы QToolButton[popupMode="1"] (место под стрелку) применяется при
                            # «полировке» стиля — после смены режима пересчитать, иначе запас под стрелку остаётся
                            btn.style().unpolish(btn)
                            btn.style().polish(btn)
                cur = obj.toolTip()
                if cur != self._tb_tip_set.get(obj, cur):   # подсказку поменяли снаружи (кнопка сервера: PID и т. п.)
                    self._tb_tips[obj] = cur
                name = full if has_icon else full.partition(" ")[2] if compact_text(full) != full else full
                base = self._tb_tips.get(obj) or ""
                tip = (f"{name}\n{base}" if base else name) if compact and name not in base else base
                if cur != tip:
                    obj.setToolTip(tip)
                self._tb_tip_set[obj] = tip
            self._tb_server_lbl.setVisible(level < self.TB_ALL)
            self.profile_cb.setMinimumWidth(150 if level < self.TB_ALL else 110)
        finally:
            self._tb_busy = busy

    def schedule_toolbar_adapt(self):
        if hasattr(self, "_tb_timer"):
            self._tb_timer.start(0)

    def _tb_layout_changed(self):
        """Панель просит перестроиться: если её ширина поменялась не из-за adapt_toolbar (например, после
        подключения появились часы), подобрать сжатие заново — иначе хвост панели уходит за «»»."""
        if self._tb_busy or not self._tb_items:
            return
        if (self.width(), self.toolbar.sizeHint().width()) != self._tb_sig:
            self.schedule_toolbar_adapt()

    def _tb_fix_ext_button(self):
        """Кнопка «»» со спрятанными кнопками в тёмной теме не видна (тёмный значок на тёмном фоне) — свой значок."""
        ext = self.toolbar.findChild(QToolButton, "qt_toolbar_ext_button")
        if ext is None:
            return
        if self._tb_ext_icon is None:
            pm = QPixmap(32, 32)
            pm.setDevicePixelRatio(2.0)
            pm.fill(QColor(0, 0, 0, 0))
            p = QPainter(pm)
            f = p.font()
            f.setPixelSize(15)
            f.setBold(True)
            p.setFont(f)
            p.setPen(QColor("#e6e6e6"))
            p.drawText(0, 0, 16, 16, int(Qt.AlignmentFlag.AlignCenter), "»")
            p.end()
            self._tb_ext_icon = QIcon(pm)
        if ext.icon().cacheKey() != self._tb_ext_icon.cacheKey():
            ext.setIcon(self._tb_ext_icon)
            ext.setToolTip("Остальные кнопки (окно слишком узкое)")

    def adapt_toolbar(self):
        """Подобрать уровень сжатия под текущую ширину окна (вызывается после изменения размера окна)."""
        if self._tb_busy or not self._tb_items:
            return
        avail = self.width()
        chosen = self.TB_LEVELS - 1
        lay = self.toolbar.layout()
        for lvl in range(self.TB_LEVELS):
            self._tb_apply(lvl)
            # виджет, который панель уже спрятала за «»», не сообщает ей о новом размере — пересчитать вручную
            lay.invalidate()
            if self.toolbar.sizeHint().width() <= avail:
                chosen = lvl
                break
        self._tb_apply(chosen)
        self._tb_level = chosen
        lay.invalidate()
        self._tb_sig = (self.width(), self.toolbar.sizeHint().width())
        self._tb_fix_ext_button()

    def panel_min_width(self):
        """Минимальная ширина панели статистики: чтобы влезли все вкладки даже с самыми длинными счётчиками."""
        bar = self.tabs.tabBar()
        saved = [self.tabs.tabText(i) for i in range(self.tabs.count())]
        worst = ["Игроки (999)", "Все игроки (9999)", "Команды (999)", "Базы (9999)", "Сервер"]
        for i, t in enumerate(worst[:self.tabs.count()]):
            self.tabs.setTabText(i, t)
        w = bar.sizeHint().width()
        for i, t in enumerate(saved):
            self.tabs.setTabText(i, t)
        return max(380, w + 28)                            # + рамка и поля док-панели (удобная ширина, не минимум)

    def _build_dock(self):
        # --- игроки ---
        self.search = QLineEdit()
        self.search.setPlaceholderText("Поиск игрока...")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(lambda _t: self.refresh_table())

        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["Игрок", "HP", "Команда"])
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.table.setAlternatingRowColors(True)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(lambda pos: self.player_menu(pos, self.table))
        self.table.cellClicked.connect(lambda r, c: self.select_player(self.table.item(r, 0).data(Qt.ItemDataRole.UserRole)))
        self.table.cellDoubleClicked.connect(self.center_on_row)

        players_tab = QWidget()
        pl = QVBoxLayout(players_tab)
        pl.setContentsMargins(0, 0, 0, 0)
        pl.setSpacing(2)
        pl.addWidget(self.search)
        pl.addWidget(self.table)

        # --- карточка ---
        self.hp_bar = QProgressBar()
        self.hp_bar.setRange(0, 100)
        self.hp_bar.setTextVisible(True)
        self.hp_bar.setFormat("—")

        # Карточка: «Профиль» (live + статистика из логов) и «Убийства / смерти»
        self.details = QTextBrowser()
        self.details.setOpenLinks(False)
        self.details.anchorClicked.connect(self.on_anchor)
        self.events_view = QTextBrowser()
        self.events_view.setOpenLinks(False)
        self.events_view.anchorClicked.connect(self.on_anchor)
        self.card_tabs = QTabWidget()
        self.card_tabs.addTab(self.details, "Профиль")
        self.card_tabs.addTab(self.events_view, "Убийства / смерти")

        card = QWidget()
        cl = QVBoxLayout(card)
        cl.setContentsMargins(4, 4, 4, 4)
        cl.addWidget(self.hp_bar)
        cl.addWidget(self.card_tabs)

        # --- базы ---
        self.bases_table = QTableWidget(0, 4)
        self.bases_table.setHorizontalHeaderLabels(["Entity ID", "Квадрат", "Авториз.", "Y"])
        self.bases_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.bases_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.bases_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.bases_table.verticalHeader().setVisible(False)
        self.bases_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.bases_table.setAlternatingRowColors(True)
        self.bases_table.cellClicked.connect(
            lambda r, c: self.select_base(int(self.bases_table.item(r, 0).data(Qt.ItemDataRole.UserRole))))
        self.bases_table.cellDoubleClicked.connect(self.center_on_base_row)

        # «Все игроки»: все, кто встречался в статистике выбранного периода (в том числе офлайн)
        self.all_search = QLineEdit()
        self.all_search.setPlaceholderText("Поиск среди всех игроков вайпа...")
        self.all_search.setClearButtonEnabled(True)
        self.all_search.textChanged.connect(lambda _t: self.refresh_all_table())
        self.all_table = QTableWidget(0, 3)
        self.all_table.setHorizontalHeaderLabels(["Игрок", "Был в игре", "Online"])
        self.all_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.all_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.all_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.all_table.verticalHeader().setVisible(False)
        self.all_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.all_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.all_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.all_table.setAlternatingRowColors(True)
        self.all_table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.all_table.customContextMenuRequested.connect(lambda pos: self.player_menu(pos, self.all_table))
        self.all_table.cellClicked.connect(
            lambda r, c: self.select_player(self.all_table.item(r, 0).data(Qt.ItemDataRole.UserRole)))
        self.all_table.cellDoubleClicked.connect(lambda r, c: self.center_on_sid(
            self.all_table.item(r, 0).data(Qt.ItemDataRole.UserRole)))
        self.all_tab = QWidget()
        al = QVBoxLayout(self.all_tab)
        al.setContentsMargins(0, 0, 0, 0)
        al.setSpacing(2)
        al.addWidget(self.all_search)
        al.addWidget(self.all_table)
        self.players_tab = players_tab

        self.tabs = QTabWidget()
        self.tabs.addTab(players_tab, "Игроки")
        self.tabs.addTab(self.all_tab, "Все игроки")
        self.tabs.addTab(self.build_teams_tab(), "Команды")
        self.tabs.addTab(self.bases_table, "Базы (TC)")
        self.server_view = QTextBrowser()
        self.server_view.setOpenLinks(False)
        self.server_view.anchorClicked.connect(self.on_anchor)
        self.tabs.addTab(self.server_view, "Сервер")
        self.tabs.currentChanged.connect(self.on_tab_changed)
        self.tabs.setElideMode(Qt.TextElideMode.ElideNone)
        self.tabs.setUsesScrollButtons(True)               # узкая панель: вкладки листаются стрелками, а не раздвигают окно

        split = QSplitter(Qt.Orientation.Vertical)
        split.addWidget(self.tabs)
        split.addWidget(card)
        split.setSizes([400, 400])

        self.panel_dock = QDockWidget("Статистика", self)
        self.panel_dock.setObjectName("panel_dock")
        self.period_cb = PeriodCombo()
        self.period_cb.setIconSize(icons.text_size(self.period_cb.font()))   # 📅 и 📁 у пунктов — высотой со строку
        self.period_cb.setMinimumContentsLength(10)        # длинное название периода не раздвигает панель
        self.period_cb.setToolTip("Текущий вайп, вся статистика или выбранные даты (календарь).\n"
                                  "Для выбранных дат: стрелки ↑ / ↓ сдвигают период назад / вперёд\n"
                                  "(день, неделя или месяц целиком).\n"
                                  "Места смертей на карте показываются только для текущего вайпа\n"
                                  "(у каждого вайпа своя карта).")
        self.period_cb.currentIndexChanged.connect(self.on_period_changed)
        self.period_cb.step_requested.connect(self.step_period)
        sbtn = QToolButton()
        icons.set_text(sbtn, "🗂 Данные")
        sbtn.setToolTip("Границы вайпов, резервные копии, очистка статистики")
        sbtn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        sm = QMenu(sbtn)
        sm.addAction("🗂 Границы вайпов…", self.manage_wipes)
        sm.addSeparator()
        sm.addAction("💾 Резервная копия сейчас", self.backup_now)
        sm.addAction("🧹 Очистить текущий вайп…", lambda: self.clear_stats(False))
        sm.addAction("🗑 Очистить всю статистику сервера…", lambda: self.clear_stats(True))
        icons.apply_menu(sm)
        sbtn.setMenu(sm)
        top = QHBoxLayout()
        top.setContentsMargins(4, 4, 4, 0)
        top.addWidget(QLabel("Период:"))
        top.addWidget(self.period_cb, 1)
        top.addWidget(sbtn)
        wrap = QWidget()
        wl = QVBoxLayout(wrap)
        wl.setContentsMargins(0, 0, 0, 0)
        wl.setSpacing(2)
        wl.addLayout(top)
        wl.addWidget(split)
        self.panel_dock.setWidget(wrap)
        self._panel_pref_w = self.panel_min_width()       # ширина, при которой видны все вкладки (раскладка по умолчанию)
        self.panel_dock.setMinimumWidth(min(self._panel_pref_w, PANEL_MIN_W))
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.panel_dock)

        # --- игровой чат: живая лента + поиск по архиву (txt-файлы по дням) ---
        self.chat_view = QTextBrowser()
        self.chat_view.setOpenLinks(False)
        self.chat_view.document().setMaximumBlockCount(1000)
        self._chat_stick = StickToBottom(self.chat_view)   # сжали окно — чат остаётся у последних сообщений
        self.search_view = QTextBrowser()
        self.search_view.setOpenLinks(False)
        self.chat_stack = QStackedWidget()
        self.chat_stack.addWidget(self.chat_view)
        self.chat_stack.addWidget(self.search_view)
        self.chat_search = QLineEdit()
        self.chat_search.setPlaceholderText("Поиск по всему архиву чата — слова через пробел, Enter")
        self.chat_search.addAction(icons.icon("🔍"), QLineEdit.ActionPosition.LeadingPosition)
        self.chat_search.setClearButtonEnabled(True)
        self.chat_search.returnPressed.connect(self.search_chat)
        self.chat_search.textChanged.connect(lambda t: None if t.strip() else self.chat_stack.setCurrentIndex(0))
        chat_wrap = QWidget()
        cl = QVBoxLayout(chat_wrap)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.addWidget(self.chat_search)
        cl.addWidget(self.chat_stack)
        self.chat_dock = QDockWidget("Чат", self)
        self.chat_dock.setObjectName("chat_dock")
        self.chat_dock.setWidget(chat_wrap)
        self.chat_dock.setMinimumHeight(110)
        self.chat_dock.setMinimumWidth(CHAT_MIN_W)
        self.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, self.chat_dock)
        self._chat_hist = set()
        self._search_token = 0
        self._search_workers = set()

        # --- консоль сервера: буфер строк для отдельного окна «Консоль» (кнопка в панели инструментов) ---
        self.console_buf = deque(maxlen=5000)
        self._console_sinks = []
        # раскладка по умолчанию: чат — колонка слева, статистика — колонка справа
        self.setCorner(Qt.Corner.BottomLeftCorner, Qt.DockWidgetArea.BottomDockWidgetArea)
        self.setCorner(Qt.Corner.BottomRightCorner, Qt.DockWidgetArea.RightDockWidgetArea)

        # одно меню вместо отдельных кнопок: какие панели показывать
        pbtn = QToolButton()
        pbtn.setText("🗔 Панели")
        pbtn.setToolTip("Показать или скрыть панели: статистика и чат")
        pbtn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        pm = QMenu(pbtn)
        for dock, text in ((self.panel_dock, "📊 Статистика"), (self.chat_dock, "💬 Чат")):
            act = dock.toggleViewAction()
            icons.set_text(act, text)
            icons.menu_check(act)
            pm.addAction(act)
        pbtn.setMenu(pm)
        self.toolbar.insertWidget(self._panels_anchor, pbtn)
        self._tb_register(pbtn, self.TB_SECONDARY)
        self.load_chat_history()

    def _build_dates_label(self):
        # справа на панели — время суток на сервере; даты (начало вайпа и статистики) — справа в строке статуса,
        # чтобы панель инструментов помещалась с подписями (строку добавляет _build_statusbar)
        spacer = QWidget()
        spacer.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.toolbar.addWidget(spacer)
        self.time_label = QLabel("")
        self.time_label.setStyleSheet("color:#ddd; font-weight:bold; padding-right:14px")
        self.toolbar.addWidget(self.time_label)
        self.time_card = HoverCard(self.time_label, self)      # подсказка блока — внутри окна программы
        self.dates_label = QLabel("")
        self.dates_label.setStyleSheet("color:#999; padding: 0 6px")
        self._dates_sig = None

    def _build_statusbar(self):
        sb = self.statusBar()
        self.rcon_label = ElideLabel("RCON: отключено")     # длинный текст не делает окно шире экрана
        # онлайн и состояние сервера — плашками в правом верхнем углу карты, легенда Heatmap — в левом нижнем
        vp = self.view.viewport()
        self.hud = QWidget(vp)
        hl = QHBoxLayout(self.hud)          # в узкой карте плашки встают столбиком (reposition_hud)
        hl.setContentsMargins(0, 0, 0, 0)
        hl.setSpacing(6)
        self.count_label = HudChip("Online: 0")
        self.info_label = HudChip("")
        self.info_label.hide()
        self.upd_label = HudChip("")      # значок обновления Rust: ⬆ есть обновление, ● актуально / API не ответило
        self.upd_label.hide()
        for chip in (self.count_label, self.info_label, self.upd_label):
            hl.addWidget(chip, 0, Qt.AlignmentFlag.AlignRight)
        self.hud.show()
        self.view.resized.connect(self.reposition_hud)
        self.bases_label = QLabel("Базы (TC): —")
        self.logs_label = QLabel("Статистика: —")
        # состояние карты: видно только с предупреждением или ошибкой (в автоматическом режиме ошибки загрузки
        # карты пишутся только сюда); «Карта: имя файла» и ход загрузки не показываются
        self.map_label = AlertLabel("Карта не загружена")
        self.map_label.setStyleSheet("color:#e0b050")
        self.coord_label = QLabel("")
        self.coord_label.setStyleSheet("color:#999")
        self.coord_label.setToolTip("Координаты и квадрат под курсором")
        # постоянная ширина: иначе каждое движение мыши по карте перестраивает всю строку статуса
        self.coord_label.setFixedWidth(self.coord_label.fontMetrics().horizontalAdvance("X -00000  Z -00000  [AA00]") + 8)
        self._hp_note = ""
        self._srv_info = None
        self._mem_base = None
        self.busy = QProgressBar()
        self.busy.setRange(0, 0)
        self.busy.setMaximumWidth(120)
        self.busy.hide()
        sb.addWidget(self.rcon_label, 3)
        sb.addWidget(self.map_label, 2)
        # bases_label, logs_label и coord_label в строке статуса не показываем (создаются, чтобы остальной код
        # мог обновлять их текст, но в окно не добавляются)
        self.heat_label = HeatLegend(vp)
        sb.addPermanentWidget(self.busy)
        sb.addPermanentWidget(self.dates_label)
        # версия программы — неброско в правом углу строки состояния
        self.ver_label = QLabel(f"v{__version__}")
        self.ver_label.setStyleSheet("color:#7a7a82; padding: 0px 6px 0px 8px")
        self.ver_label.setToolTip(f"Rust Live Map, версия {__version__}")
        sb.addPermanentWidget(self.ver_label)
        self.reposition_hud()
