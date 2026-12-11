"""Rust Live Map: сервер на этом ПК — установка уже сделана; здесь запуск, обновление, остановка, автоперезапуск."""

import time
from pathlib import Path
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QMessageBox

from . import icons
from . import localserver as LS
from . import steamsetup as SS
from .config import map_output, pdir, save_config
from .dialogs_console import ServerConsoleDialog
from .serverparams import build_args, resolve_seed, validate
from .workers import SteamWorker

STOP_TIMEOUT = 90          # секунд на корректную остановку (save + quit), потом завершаем принудительно
RESTART_DELAY = 15         # пауза перед автоперезапуском
CRASH_WINDOW = 600         # окно, в котором считаем неожиданные завершения
MAP_POLL = 15              # секунд между проверками, не появилась ли карта нового запуска
MAP_WAIT_OLD = 240         # сколько ждать новый .map, если в папке пока лежит только прежний
MAP_WAIT_MAX = 1200        # общий предел ожидания карты
CRASH_LIMIT = 3            # больше стольких за окно — автоперезапуск отключается


class LocalServerMixin:
    def setup_localserver(self):
        self.console_win = None
        self._ls_stop = None            # {"deadline": t} пока идёт остановка
        self._ls_was_alive = None
        self._ls_restart_at = None      # когда автоперезапуск запустит сервер
        self._ls_crashes = []           # времена неожиданных завершений
        self._ls_phase = None           # "update" пока идёт обновление через steamcmd
        self._ls_worker = None
        self._ls_cancel = False
        self._ls_prog = ""
        self._ls_exit_after = False     # после остановки сервера закрыть программу
        self.ls_timer = QTimer(self)
        self.ls_timer.timeout.connect(self.tick_localserver)
        self.ls_timer.start(1000)
        self.refresh_ls_action()
        QTimer.singleShot(4000, self.ls_autostart_run)

    def ls_profile_changed(self):
        """Переключили профиль: ожидания прежнего сервера сбрасываем."""
        self._ls_restart_at = None
        self._ls_crashes = []
        self._ls_was_alive = None
        self._ls_stop = None

    # --- состояние
    def ls_enabled(self):
        return bool(self.cfg.get("local_server"))

    def ls_data_dir(self):
        return pdir()

    def ls_state(self):
        return LS.running(self.ls_data_dir()) if self.ls_enabled() else None

    def ls_steamcmd_path(self, exe_dir=None):
        return LS.find_steamcmd(exe_dir or self.cfg.get("ls_root"), self.cfg.get("ls_steamcmd"))

    def refresh_ls_action(self):
        on = self.ls_enabled()
        self.a_srv.setVisible(on)
        if not on:
            return
        st = self.ls_state()
        self.a_srv.setEnabled(True)
        if self._ls_stop is not None:
            icons.set_text(self.a_srv, "⏳ Останавливается…")
            self.a_srv.setEnabled(False)
        elif self._ls_phase == "update":
            icons.set_text(self.a_srv, "⏳ Обновление… " + (self._ls_prog or "") + " (отмена)")
            self.a_srv.setToolTip("Идёт обновление через steamcmd. Нажмите, чтобы отменить запуск.")
        elif self._ls_restart_at is not None:
            icons.set_text(self.a_srv, "↻ Перезапуск через %d с (отмена)" % max(0, int(self._ls_restart_at - time.time())))
            self.a_srv.setToolTip("Сервер завершился. Нажмите, чтобы отменить автоперезапуск.")
        elif st:
            icons.set_text(self.a_srv, "⏹ Остановить сервер")
            self.a_srv.setToolTip(f"Сервер запущен (PID {st['pid']}). Остановка: save и quit по RCON.")
        else:
            icons.set_text(self.a_srv, "▶ Запустить сервер")
            self.a_srv.setToolTip("Запустить сервер на этом компьютере (параметры — в «Настройках»)")

    def _ls_say(self, text, typ="Cmd"):
        self.on_console_lines([(time.time(), typ, text)])

    def _ls_rcon_off(self, text):
        """Сервер остановлен и сам не поднимется: не стучимся в закрытый порт."""
        if self.rcon:
            self.stop_rcon()
        self.rcon_label.setText(text)

    def tick_localserver(self):
        if not self.ls_enabled():
            self._ls_was_alive = None
            self.refresh_ls_action()
            return
        st0 = self.ls_state()
        alive = st0 is not None
        if alive and self._ls_was_alive is None:
            # программа открылась (или сменили профиль), а наш сервер уже работает: после падения программы
            # или выхода с «оставить сервер» — подхватываем его, не перезапуская
            self._ls_say(f"Сервер уже работает (PID {st0['pid']}, запущен программой ранее) — программа снова "
                         "следит за ним: консоль, автоперезапуск, остановка")
        stop = self._ls_stop
        if stop is not None:
            if not alive:
                self._ls_stop = None
                self._ls_say("Сервер остановлен")
                self._ls_rcon_off("Сервер остановлен")
                if self._ls_exit_after:
                    self._ls_exit_after = False
                    self.finish_exit()
            elif time.time() > stop["deadline"]:
                st = LS.read_state(self.ls_data_dir())
                if st:
                    LS.kill_tree(st["pid"])
                self._ls_say("Сервер не завершился сам за %d с — остановлен принудительно" % STOP_TIMEOUT, "Warning")
                stop["deadline"] = time.time() + 30            # не повторять сообщение, пока процесс исчезает
        elif self._ls_was_alive and not alive:
            self._ls_on_exit()
        elif self._ls_restart_at is not None and time.time() >= self._ls_restart_at and self._ls_phase is None:
            self._ls_restart_at = None
            self.start_local_server(auto=True)
            alive = self.ls_state() is not None      # мог только что стартовать
        self._ls_was_alive = alive
        self.refresh_ls_action()

    def _ls_on_exit(self):
        """Процесс сервера завершился сам (restart, quit, падение)."""
        now = time.time()
        self._ls_crashes = [t for t in self._ls_crashes if now - t < CRASH_WINDOW] + [now]
        if not self.cfg.get("ls_autorestart", True):
            self._ls_say("Процесс сервера завершился", "Warning")
            self._ls_rcon_off("Сервер не запущен")
        elif len(self._ls_crashes) > CRASH_LIMIT:
            self._ls_say("Сервер завершился %d раза за %d минут — автоперезапуск остановлен. "
                         "Посмотрите лог и запустите вручную." % (len(self._ls_crashes), CRASH_WINDOW // 60), "Error")
            self._ls_rcon_off("Сервер не запущен (слишком частые падения)")
        else:
            self._ls_restart_at = now + RESTART_DELAY
            self._ls_say(f"Процесс сервера завершился. Автоперезапуск через {RESTART_DELAY} с "
                         "(кнопка в панели отменяет).", "Warning")

    # --- запуск
    def toggle_local_server(self):
        if self._ls_phase == "update":
            self._ls_cancel = True
            if self._ls_worker:
                self._ls_worker.stop()
            self._ls_say("Отмена обновления…")
            return
        if self._ls_restart_at is not None:
            self._ls_restart_at = None
            self._ls_say("Автоперезапуск отменён")
            self._ls_rcon_off("Сервер не запущен")
            self.refresh_ls_action()
            return
        if self.ls_state():
            self.stop_local_server()
        else:
            self.start_local_server()

    def _ls_problem(self, text, auto, title="Запуск сервера"):
        if auto:
            self._ls_say(text, "Error")
        else:
            QMessageBox.warning(self, title, text)

    def ls_autostart_run(self):
        if self.ls_enabled() and self.cfg.get("ls_autostart") and not self.ls_state() and self._ls_phase is None:
            self._ls_say("Автозапуск сервера при открытии программы")
            self.start_local_server(auto=True)

    def start_local_server(self, auto=False):
        cfg = self.cfg
        if self._ls_phase is not None:
            return
        root = str(cfg.get("ls_root") or "").strip()
        exe_dir = LS.find_exe_dir(root)
        if exe_dir is None:
            self._ls_problem("Папка сервера не указана. Укажите её в «Настройках» → «Сервер на этом ПК» "
                             "или нажмите там «Установить сервер…»." if not root else
                             f"В папке «{root}» не найден {LS.EXE_NAME}.\nПроверьте путь в «Настройках» → «Сервер на этом ПК» "
                             "или установите сервер кнопкой «Установить сервер…».", auto)
            return
        params = cfg.get("ls_params") or {}
        errs = validate(params, cfg.get("rcon_password"), cfg.get("ls_extra"))
        if errs:
            self._ls_problem("Проверьте параметры запуска:\n\n• " + "\n• ".join(errs), auto)
            return
        if self.ls_state():
            self._ls_problem("Сервер уже запущен.", auto)
            return
        if not auto:
            self._ls_crashes = []          # ручной запуск — счёт падений начинаем заново
        self._ls_restart_at = None
        sc = self.ls_steamcmd_path(exe_dir) if cfg.get("ls_update") else None
        if cfg.get("ls_update") and sc is None:
            self._ls_say("steamcmd не найден — обновление пропущено (укажите путь в «Настройках»)", "Warning")
        if sc is not None:
            self._ls_begin_update(sc, exe_dir)
        else:
            self._ls_launch(exe_dir, auto)

    def _ls_begin_update(self, sc, exe_dir):
        self._ls_phase, self._ls_cancel, self._ls_prog = "update", False, ""
        steps = [{"kind": "cmd", "cmd": SS.cmd_app_update(sc, exe_dir, bool(self.cfg.get("ls_validate"))),
                  "cwd": str(sc.parent), "title": "Обновление сервера через steamcmd…", "check": True}]
        w = SteamWorker(steps)
        w.line.connect(self._ls_say)
        w.progress.connect(self._ls_on_progress)
        w.done.connect(lambda ok, text, d=exe_dir: self._ls_after_update(ok, text, d))
        self._ls_worker = w
        self._ls_say("Перед запуском: обновление сервера (отмена — кнопкой в панели)")
        self.refresh_ls_action()
        w.start()

    def _ls_on_progress(self, p):
        self._ls_prog = "%.0f%%" % p["pct"]
        if p["state"] != getattr(self, "_ls_last_state", None) or int(p["pct"]) % 10 == 0:
            self._ls_last_state = p["state"]
            self._ls_say(SS.progress_text(p))

    def _ls_after_update(self, ok, text, exe_dir):
        self._ls_phase, self._ls_worker, cancel = None, None, self._ls_cancel
        self._ls_cancel = False
        if cancel:
            self._ls_say("Обновление отменено, сервер не запущен", "Warning")
            self.refresh_ls_action()
            return
        if ok:
            self._ls_say("Сервер обновлён: " + text)
        else:
            self._ls_say("Обновить не удалось (" + text + ") — запускаю как есть", "Warning")
        self._ls_launch(exe_dir, True)

    def _ls_launch(self, exe_dir, auto):
        cfg = self.cfg
        params = cfg.get("ls_params") or {}
        rport = int(str(params.get("rcon.port") or cfg.get("rcon_port") or 0) or 0)
        if self.ls_state() or (rport and LS.port_in_use(rport)):
            self._ls_problem(f"Порт RCON {rport} уже занят: сервер, видимо, уже запущен (возможно, вне программы) "
                             "или порт использует другая программа.", auto)
            return
        params, seed = resolve_seed(params)
        if seed:                                   # сид 0 -> случайный; сохраняем, чтобы рестарты не меняли карту
            cfg["ls_params"] = params
            save_config(cfg)
            self._ls_say(f"Сид 0: выбран случайный сид {seed} (сохранён в параметрах запуска — "
                         "следующие перезапуски поднимут ту же карту)")
        data = self.ls_data_dir()
        log = LS.new_log_path(data)
        LS.prune_logs(data)
        args = build_args(params, cfg.get("rcon_password"), log, cfg.get("ls_extra"))
        try:
            pid = LS.start(data, exe_dir, args, log)
        except OSError as e:
            self._ls_problem(f"Не удалось запустить сервер:\n{e}", auto)
            return
        self._ls_was_alive = True
        self._ls_say(f"Сервер запущен (PID {pid}). Лог: {log.name}")
        self.refresh_ls_action()
        self._ls_map_watch(exe_dir)
        if not self.rcon:
            QTimer.singleShot(3000, lambda: None if self.rcon else self.start_rcon())

    # --- карта: после запуска ждём файл .map и подтягиваем его сами
    def _ls_newest_map(self, exe_dir):
        """Самый свежий .map в папке сервера: …/server/<identity>/ и корень. (путь, время) или None."""
        found = []
        base = Path(exe_dir)
        for pat in ("server/*/*.map", "*.map"):
            for f in base.glob(pat):
                try:
                    found.append((f, f.stat().st_mtime))
                except OSError:
                    pass
        return max(found, key=lambda x: x[1]) if found else None

    def _ls_map_watch(self, exe_dir):
        self._ls_map_gen = getattr(self, "_ls_map_gen", 0) + 1       # новый запуск отменяет прежнее ожидание
        t0 = time.time()
        if str(self.cfg.get("srv_proto") or "local") != "local" and self.cfg.get("srv_dir"):
            return                                                    # карта лежит на другой машине — её ищет обычный механизм
        QTimer.singleShot(MAP_POLL * 1000, lambda g=self._ls_map_gen: self._ls_map_poll(g, exe_dir, t0))

    def _ls_map_poll(self, gen, exe_dir, t0):
        if gen != self._ls_map_gen or not self.ls_state() or self.archive_wipe is not None:
            return
        now = time.time()
        if now - t0 > MAP_WAIT_MAX:
            return
        cur = self.cfg.get("map_path")
        newest = self._ls_newest_map(exe_dir)
        if newest:
            path, mt = newest
            fresh = mt >= t0 - 5
            loaded = str(path) == str(cur) and map_output().exists()
            if not loaded or fresh and str(path) != str(cur):
                self._ls_say(f"Карта сервера готова: {path.name} — загружаю в программу")
                self.fetch_map_from_server(auto=True)
                return
            if loaded and now - t0 > MAP_WAIT_OLD:
                return                                                # тот же вайп, карта уже в программе
        QTimer.singleShot(MAP_POLL * 1000, lambda: self._ls_map_poll(gen, exe_dir, t0))

    # --- остановка
    def stop_local_server(self, exit_after=False):
        st = self.ls_state()
        if not st:
            self.refresh_ls_action()
            return
        online = len(getattr(self, "players", None) or [])
        if not exit_after and QMessageBox.question(
                self, "Остановка сервера",
                "Остановить сервер?" + (f"\nСейчас онлайн: {online}." if online else "") +
                "\n\nСначала выполнится сохранение (server.save), затем quit.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        self._ls_restart_at = None
        self._ls_crashes = []
        if self.chat_worker and self.chat_worker.isRunning():
            self.chat_worker.send_command("server.save")
            QTimer.singleShot(2500, lambda: self.run_console_command("quit"))
            self._ls_stop = {"deadline": time.time() + STOP_TIMEOUT}
            self._ls_exit_after = exit_after
            self._ls_say("Остановка сервера: сохранение и выход…")
        else:
            if QMessageBox.question(
                    self, "Остановка сервера",
                    "Нет подключения по RCON, корректно остановить не получится.\n"
                    "Завершить процесс принудительно? Несохранённые данные будут потеряны.",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
                return
            LS.kill_tree(st["pid"])
            self._ls_stop = {"deadline": time.time() + 10}
            self._ls_exit_after = exit_after
        self.refresh_ls_action()

    # --- окно консоли
    def open_console(self):
        win = self.console_win
        if win is not None:
            try:
                if win.isVisible():
                    win.raise_()
                    win.activateWindow()
                    return
            except RuntimeError:
                pass
        win = ServerConsoleDialog(self)
        self.console_win = win
        win.show()
