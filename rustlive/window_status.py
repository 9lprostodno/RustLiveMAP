"""Rust Live Map: модуль window_status."""

import html
import time
from PySide6.QtCore import QThread
from PySide6.QtWidgets import QBoxLayout, QDialog, QMessageBox

from . import icons
from .config import (
    save_config,
)
from .dialogs import (
    SettingsDialog,
)
from .weather import block_icons, block_lines, day_phase
from .workers import (
    BasesWorker,
    ConsoleWorker,
    RconWorker,
    TeamsWorker,
    fmt_mem,
    fmt_uptime,
)



def _move_if(w, x, y):
    if w.x() != x or w.y() != y:
        w.move(x, y)

class StatusMixin:
    """Подключение к серверу, плашки состояния, настройки."""

    WEATHER_STALE = 20 * 60

    def on_server_time(self, hours):
        self._srv_hours = hours
        self.render_time_label()

    def on_weather(self, w):
        """weather.report раз в 5 минут."""
        self._weather = w
        self._weather_at = time.time()
        self.render_time_label()

    def render_time_label(self):
        """Единый блок: [рассвет/день/закат/ночь] 14:55 [погода, если не ясно] [💨 сильный ветер].
        Одна подсказка на весь блок — по строке на каждый значок, только то, что есть."""
        hours = getattr(self, "_srv_hours", None)
        w = getattr(self, "_weather", None)
        if w is not None and time.time() - (getattr(self, "_weather_at", None) or 0) > self.WEATHER_STALE:
            w = self._weather = None        # сервер давно не отвечает на weather.report — не показываем старое «ясно»
        font = self.time_label.font()
        parts = []
        if hours is not None:
            icon, _name = day_phase(hours)
            h = int(hours) % 24
            m = int((hours - int(hours)) * 60)
            parts.append(f"{icons.img(icon, font=font)} {h:02d}:{m:02d}")
        parts += [icons.img(k, font=font) for k in block_icons(w, hours)]
        self.time_label.setText("&nbsp;".join(parts))
        tip = "<br>".join((f"{icons.img(k, font=font)}&nbsp;" if k else "") + html.escape(t)
                          for k, t in block_lines(w, hours))
        self.time_card.set_html(f"<div style='white-space:pre'>{tip}</div>" if tip else "")

    def clear_time_label(self):
        self._srv_hours = None
        self._weather = None
        self.render_time_label()

    # ---------- RCON ----------
    def open_settings(self, ask_folder=False, mode=None):
        """True, если настройки приняты. mode — шаг мастера первого запуска (см. window_firstrun)."""
        dlg = SettingsDialog(self.cfg, self, ask_folder, mode)
        accepted = dlg.exec() == QDialog.DialogCode.Accepted
        if accepted:
            dlg.apply(self.cfg)
        dlg.deleteLater()            # иначе каждое открытие оставляло скрытое окно настроек в памяти
        if accepted:
            save_config(self.cfg)
            self.apply_autostart()
            self.view.set_world_size(self.cfg["world_size"])
            self.refresh_markers()
            if self.rcon:
                self.stop_rcon()
            self.start_rcon()
            self.auto_load_map()
            self.reset_update()          # возможно, поменялась ссылка API
            self.refresh_ls_action()     # включили или выключили «сервер на этом ПК»
            return True
        return False

    def apply_autostart(self):
        from . import autostart
        want = bool(self.cfg.get("autostart"))
        if want == autostart.is_enabled():
            return
        if not autostart.set_enabled(want) and want:
            QMessageBox.warning(self, "Автозапуск", "Не удалось записать автозапуск в реестр Windows "
                                "(работает только в собранной программе .exe).")

    def toggle_rcon(self):
        if self.rcon:
            self.stop_rcon()
        else:
            self.start_rcon()

    def rcon_configured(self):
        return bool(str(self.cfg.get("rcon_host") or "").strip() and self.cfg.get("rcon_password"))

    def start_rcon(self):
        self.stop_rcon()
        if not self.rcon_configured():      # чистый запуск: не долбим сеть без настроек
            self.rcon_label.setText("RCON: не настроен — откройте «Настройки» и укажите адрес и пароль")
            self.rcon_label.setStyleSheet("color: #f0a030;")
            return
        if self.ls_enabled() and not self.ls_state():     # сервер на этом ПК не запущен — не стучимся в закрытый порт
            self.rcon_label.setText("Сервер не запущен — нажмите «Запустить сервер»")
            self.rcon_label.setStyleSheet("color: #f0a030;")
            return

        self._world_synced = False
        self._console_up = False
        # Сигналы потоков идут через обёртки _w_*: если поток уже остановлен (переподключение, смена сервера),
        # его запоздавшие сигналы отбрасываются и не рисуют на карте игроков прежнего сервера.
        self.rcon = RconWorker(self.cfg)
        self.rcon.players_updated.connect(self._w_players)
        self.rcon.players_stale.connect(self._w_players_stale)
        self.rcon.time_updated.connect(self._w_time)
        self.rcon.weather_updated.connect(self._w_weather)
        self.rcon.info_updated.connect(self._w_info)
        self.rcon.status_changed.connect(self._w_rcon_status)
        self.rcon.start()

        if float(self.cfg.get("bases_interval") or 0) > 0:
            self.bases_worker = BasesWorker(self.cfg)
            self.bases_worker.bases_updated.connect(self._w_bases)
            self.bases_worker.status_changed.connect(self._w_bases_status)
            self.bases_worker.start()
        else:
            self.on_bases([])
            self.bases_label.setText("Базы (TC): выкл.")

        if float(self.cfg.get("teams_interval") or 0) > 0:
            self.teams_worker = TeamsWorker(self.cfg)
            self.teams_worker.team_info.connect(self._w_team_info)
            self.teams_worker.start()

        if self.cfg.get("chat_enabled", True) or self.cfg.get("live_stats", True):
            self.chat_worker = ConsoleWorker(self.cfg, self.log_store)
            self.chat_worker.chat_received.connect(self._w_chat)
            self.chat_worker.console_lines.connect(self._w_console)
            self.chat_worker.server_lines.connect(self._w_server_lines)
            self.chat_worker.status_changed.connect(self._w_chat_status)
            self.chat_worker.link_changed.connect(self._w_link)
            self.chat_worker.host_seen.connect(self._w_host)
            self.chat_worker.mod_result.connect(self._w_mod_result)
            self.chat_worker.mod_reply.connect(self._w_mod_reply)
            self.chat_worker.mod_done.connect(self._w_mod_done)
            self.chat_worker.start()

        # значок вилки, а не ⏹: квадрат стоит у «Остановить сервер» рядом, и в узком окне, где остаются одни значки,
        # две кнопки выглядели одинаково
        icons.set_text(self.a_conn, "🔌 Отключиться")

    def stop_rcon(self):
        """Остановить связь с сервером, не дожидаясь потоков: каждый получает stop() (флаг + обрыв сокета),
        а ссылка на него хранится в «кладбище» до его сигнала finished. Раньше окно ждало 4 с и бросало
        поток, который ещё ждал ответа зависшего сервера (таймаут подключения 5 с), — программа падала."""
        workers = [w for w in (self.rcon, self.bases_worker, self.teams_worker, self.chat_worker) if w]
        for w in workers:
            w.stop()
        until = time.time() + 0.15     # обычно потоки выходят сразу; зависший — не держит окно
        for w in workers:
            w.wait(max(0, int((until - time.time()) * 1000)))
            self._graveyard.add(w)
        self.rcon = None
        self.bases_worker = None
        self.teams_worker = None
        self.chat_worker = None
        self._console_up = False
        icons.set_text(self.a_conn, "🔌 Подключиться")
        if workers:                            # последнее «отключено» от самого потока теперь не придёт (он отпущен)
            self.on_rcon_status("RCON: отключено", False)

    # ---------- сигналы потоков связи ----------
    def _stale_signal(self):
        """Сигнал от потока связи, который окно уже остановило (сам поток ещё доживает)."""
        try:
            snd = self.sender()
        except (RuntimeError, AttributeError, TypeError):
            return False
        if snd is None or not isinstance(snd, QThread):
            return False
        return not any(snd is w for w in (self.rcon, self.bases_worker, self.teams_worker, self.chat_worker))

    def _w_players(self, players):
        if not self._stale_signal():
            self.set_players_stale(False)
            self.on_players(players)

    def _w_players_stale(self):
        if not self._stale_signal():
            self.set_players_stale(True)

    def _w_time(self, hours):
        if not self._stale_signal():
            self.on_server_time(hours)

    def _w_weather(self, w):
        if not self._stale_signal():
            self.on_weather(w)

    def _w_info(self, info):
        if not self._stale_signal():
            self.on_server_info(info)

    def _w_rcon_status(self, text, ok):
        if not self._stale_signal():
            self.on_rcon_status(text, ok)

    def _w_bases(self, bases):
        if not self._stale_signal():
            self.on_bases(bases)

    def _w_bases_status(self, text):
        if not self._stale_signal():
            self.bases_label.setText(text)

    def _w_team_info(self, info):
        if not self._stale_signal():
            self.on_team_info(info)

    def _w_chat(self, entries):
        if not self._stale_signal():
            self.on_chat(entries)

    def _w_console(self, items):
        self.on_console_lines(items)           # свои строки (ответы, ошибки модерации) показываем и от старого потока

    def _w_server_lines(self, items):
        if not self._stale_signal():
            self.on_console_lines(items, server=True)

    def _w_chat_status(self, text):
        if not self._stale_signal():
            self.on_chat_status(text)

    def _w_link(self, up):
        if not self._stale_signal():
            self._console_up = bool(up)

    def _w_host(self, host):
        if not self._stale_signal():
            self.on_host_seen(host)

    # итог модерации принимаем и от уже остановленного потока: номер действия уникален, а журнал должен
    # узнать, что действие не выполнено или выполнено, даже если окно успело переподключиться
    def _w_mod_result(self, aid, note, ok):
        self.on_mod_result(aid, note, ok)

    def _w_mod_reply(self, aid, cmd, text):
        self.on_mod_reply(aid, cmd, text)

    def _w_mod_done(self, aid):
        self.on_mod_done(aid)

    def console_ready(self):
        """Консоль сервера подключена прямо сейчас: флаг ставит удачное подключение (RCON принял пароль),
        снимает разрыв. Пока поток переподключается, команды не принимаются и не копятся."""
        return bool(self.chat_worker) and bool(getattr(self, "_console_up", False))

    def set_players_stale(self, stale):
        """Сервер не ответил на запрос игроков: список не стираем, а помечаем «устарело»."""
        stale = bool(stale)
        if stale == getattr(self, "_players_stale", False):
            return
        self._players_stale = stale
        self.update_online_label()

    def reposition_hud(self):
        # Зовётся и на каждый шаг прокрутки карты: ничего не делаем, если плашки уже на месте.
        vp = self.view.viewport()
        self._fit_count_label(vp.width() - 24)
        self._fit_info_label(vp.width() - 24)
        lay = self.hud.layout()
        chips = [c for c in (self.count_label, self.info_label, self.upd_label) if not c.isHidden()]
        row = sum(c.sizeHint().width() for c in chips) + lay.spacing() * max(0, len(chips) - 1)
        D = QBoxLayout.Direction
        want = D.LeftToRight if row <= vp.width() - 24 else D.TopToBottom    # узкая карта — плашки столбиком
        if lay.direction() != want:
            lay.setDirection(want)
            lay.activate()
        if self.hud.size() != self.hud.sizeHint():
            self.hud.adjustSize()
        _move_if(self.hud, max(8, vp.width() - self.hud.width() - 12), 10)
        fs = getattr(self, "fs_btn", None)                 # легенда Heatmap не залезает под кнопку «⛶»
        self.heat_label.set_room(vp.width() - 12 - ((fs.width() + 20) if fs is not None else 12))
        _move_if(self.heat_label, 12, max(8, vp.height() - self.heat_label.height() - 12))

    def on_server_info(self, info):
        """serverinfo раз в ~12 с: FPS, аптайм, память справа в строке статуса, остальное — в подсказке."""
        prev = self._srv_info
        self._srv_info = dict(info, _at=time.time())
        self.note_server_start(info)
        # MemoryUsageSystem — память процесса по данным ОС (как в диспетчере задач); Memory — только куча игры (GC)
        mem_sys = float(info.get("MemoryUsageSystem") or 0)
        mem_gc = float(info.get("Memory") or 0)
        mem = mem_sys or mem_gc
        up = int(info.get("Uptime") or 0)
        if self._mem_base is None or (prev and up < int(prev.get("Uptime") or 0)):
            self._mem_base = mem or None             # первый замер или рестарт сервера — точка отсчёта
        fps = float(info.get("Framerate") or 0)
        fc = "#ff6b6b" if fps < 30 else "#f0c040" if fps < 60 else "#39d353"
        grown = bool(self._mem_base) and mem > self._mem_base * 1.3 and mem - self._mem_base > 300
        mc = "#ff6b6b" if grown else "#cccccc"
        mem_line = f"Память: {fmt_mem(mem)}" + ("" if mem_sys else " (сервер не отдаёт память процесса, показана память игры)")
        self._info_view = {"fps": fps, "fc": fc, "up": up, "mem": mem, "mc": mc, "mem_line": mem_line,
                           "head": f"{info.get('Hostname') or ''} · версия {info.get('Version', '?')}",
                           "tail": (f"Объектов на карте: {int(info.get('EntityCount') or 0):,}".replace(",", " ") + "\n"
                                    f"Сеть: ↓ {float(info.get('NetworkIn') or 0) / 1024:.1f} КБ/с · "
                                    f"↑ {float(info.get('NetworkOut') or 0) / 1024:.1f} КБ/с\n"
                                    f"Сохранение создано: {info.get('SaveCreatedTime', '—')}")}
        self.render_info_label()
        try:                                   # замер раз в минуту — для окна «Графики»
            self.log_store.add_sample(
                time.time(), len(self.players), info.get("MaxPlayers"), info.get("Queued"), fps,
                info.get("EntityCount"), mem, info.get("NetworkIn"), info.get("NetworkOut"))
        except Exception as e:
            print(f"Замер сервера: {e}")
        self.update_online_label()

    def perf_stats(self):
        """Нагрузка от самой программы: среднее время обработки списка игроков и размеры/время ответов сервера."""
        r, b = self.rcon, self.bases_worker
        return {"proc": getattr(self, "_perf_proc", 0.0),
                "pl_kb": (r.last_bytes / 1024) if r else 0.0, "pl_ms": r.last_ms if r else 0.0,
                "tc_kb": (b.last_bytes / 1024) if b else 0.0, "tc_ms": b.last_ms if b else 0.0}

    def render_info_label(self):
        v = getattr(self, "_info_view", None)
        if not v:
            return
        pf = self.perf_stats()
        pc = "#39d353" if pf["proc"] < 60 else "#f0c040" if pf["proc"] < 200 else "#ff6b6b"
        fps = f"<span style='color:{v['fc']}'>🖥 {v['fps']:.0f} FPS</span>"
        up = f"⏱ {fmt_uptime(v['up'])}"
        mem = f"<span style='color:{v['mc']}'>🧠 {fmt_mem(v['mem'])}</span>"
        ms = f"<span style='color:{pc}'>⚡ {pf['proc']:.0f} мс</span>" if self.players else ""
        kb = f" <span style='color:#999'>↓{pf['pl_kb']:.0f} КБ</span>" if self.players else ""
        # от подробной плашки к короткой: в узкой карте (минимальная ширина окна, крупный масштаб Windows)
        # берётся первая, что помещается целиком, — плашки больше не обрезаются краем карты. Всё — в подсказке.
        variants = []
        for parts in ((fps, up, mem, ms + kb), (fps, up, mem, ms), (fps, up, mem), (fps, mem), (fps,)):
            t = icons.rich(" &nbsp;·&nbsp; ".join(p for p in parts if p) + "&nbsp;", font=self.info_label.font())
            if t not in variants:
                variants.append(t)
        self._info_variants = variants
        self._info_fit_key = None
        self.info_label.setText(variants[0])
        self.info_label.show()
        self.info_label.setToolTip(
            f"{v['head']}\n{v['mem_line']}\n{v['tail']}\n"
            f"Программа: обработка списка игроков {pf['proc']:.0f} мс (среднее); ответ playerlist "
            f"{pf['pl_kb']:.0f} КБ за {pf['pl_ms']:.0f} мс; опрос шкафов {pf['tc_kb']:.0f} КБ за {pf['tc_ms']:.0f} мс\n"
            f"Обновлено {time.strftime('%H:%M:%S')}")
        self._perf_t = time.time()
        self.reposition_hud()

    def _fit_info_label(self, room):
        """Плашка FPS / аптайм / память: самый подробный вариант, который помещается в ширину карты."""
        vs = getattr(self, "_info_variants", None)
        if not vs or self.info_label.isHidden():
            return
        key = (len(vs), vs[0], room)
        if key == getattr(self, "_info_fit_key", None):
            return
        self._info_fit_key = key
        lab = self.info_label
        for t in vs:
            if lab.text() != t:
                lab.setText(t)
            if lab.sizeHint().width() <= room:
                break

    def clear_server_info(self):
        self._info_variants = None
        self._info_view = None
        self._srv_info = None
        self._mem_base = None
        self.info_label.setText("")
        self.info_label.setToolTip("")
        self.info_label.hide()
        self.reposition_hud()

    def update_online_label(self):
        n = len(self.players)
        info = self._srv_info
        mx = f"/{int(info['MaxPlayers'])}" if info and info.get("MaxPlayers") else ""
        extra = ""
        if info:
            q, j = int(info.get("Queued") or 0), int(info.get("Joining") or 0)
            if q:
                extra += f" (+{q} в очереди)"
            if j:
                extra += f" (+{j} входят)"
        stale = bool(getattr(self, "_players_stale", False) and self.players)
        self._count_text = (f"Online: {n}{mx}{extra}{self._hp_note}", stale)
        self.count_label.setToolTip("Сервер не ответил на запрос списка игроков — показан прежний список"
                                    if stale else "")
        self.reposition_hud()

    def _fit_count_label(self, room):
        """Пометка «устарело» у плашки Online: словом, если хватает ширины карты, иначе значком ⚠
        (узкое окно, крупный масштаб Windows) — плашка не вылезает за край карты."""
        base, stale = getattr(self, "_count_text", (self.count_label.text(), False))
        text = base
        if stale:
            text = f"{html.escape(base)} <span style='color:#f0a030'>· устарело</span>"
            fm = self.count_label.fontMetrics()
            if fm.horizontalAdvance(base + " · устарело") + 26 > room:
                text = f"{html.escape(base)} " + icons.img("⚠", font=self.count_label.font())
        if text != self.count_label.text():
            self.count_label.setText(text)

    def on_rcon_status(self, text, ok):
        self.rcon_label.setText(text)
        if not ok:
            self.clear_time_label()
            self.clear_server_info()
            self.set_players_stale(True)       # связи нет — список игроков на карте прежний
        self.rcon_label.setStyleSheet("color: #39d353;" if ok else "color: #f0a030;")

    def on_host_seen(self, host):
        # отпечаток сервера: если hostname изменился, возможно, подключились не к тому серверу
        old = self.log_store.get_meta("hostname")
        if not old:
            self.log_store.set_meta("hostname", host)
            return
        if old == host or self._host_warned:
            return
        self._host_warned = True
        box = QMessageBox(QMessageBox.Icon.Warning, "Другой сервер?",
                          f"Имя сервера изменилось:\n  было: {old}\n  стало: {host}\n\n"
                          "Если это другой сервер, отключитесь и создайте для него отдельный профиль, "
                          "иначе статистика смешается.", parent=self)
        same = box.addButton("Это тот же сервер", QMessageBox.ButtonRole.AcceptRole)
        stop = box.addButton("Отключиться", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is stop:
            self.stop_rcon()
        elif box.clickedButton() is same:
            self.log_store.set_meta("hostname", host)
