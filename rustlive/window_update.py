"""Rust Live Map: значок «вышло обновление Rust» на карте."""

import time
from PySide6.QtCore import QTimer

from . import icons
from .updatecheck import effective_url, next_slot, server_start, slot_key, verdict
from .workers import UpdateWorker

GREEN, YELLOW = "#39d353", "#f0c040"


def _fmt(t):
    return time.strftime("%d.%m %H:%M", time.localtime(t))


class UpdateMixin:
    """Раз в 15 секунд смотрит на часы: в минуты :00 :05 :10 :15 :45 :50 :55 запрашивает API (один раз за слот), плюс одна
    проверка сразу после запуска/смены сервера/смены ссылки. Результат сравнивается с временем старта сервера."""

    def setup_update(self):
        self._upd_api = None          # последний ответ API: {"ok", "build", "updated", "at"} или {"ok": False, "err"}
        self._upd_start = None        # время старта сервера (по аптайму из serverinfo)
        self._upd_slot = None
        self._upd_first = True
        self._upd_worker = None
        self.upd_timer = QTimer(self)
        self.upd_timer.timeout.connect(self.tick_update)
        self.upd_timer.start(15000)
        QTimer.singleShot(1500, self.tick_update)

    def reset_update(self):
        """Другой сервер или новая ссылка: старый результат не годится, проверяем заново."""
        self._upd_api = None
        self._upd_start = None
        self._upd_slot = None
        self._upd_first = True
        self.render_update()
        QTimer.singleShot(1500, self.tick_update)

    def note_server_start(self, info):
        st = server_start(info, time.time())
        if st is not None:
            self._upd_start = st
            self.render_update()

    def tick_update(self):
        if self._upd_worker is not None and self._upd_worker.isRunning():
            return
        key = slot_key(time.time())
        if not (self._upd_first or (key is not None and key != self._upd_slot)):
            return
        self._upd_first = False
        self._upd_slot = key
        w = UpdateWorker(effective_url(self.cfg))
        w.done.connect(self.on_update_result)
        self._upd_worker = w
        w.start()

    def on_update_result(self, res):
        self._upd_api = res
        self.render_update()

    def render_update(self):
        chip = self.upd_label
        api = self._upd_api
        v = verdict(api, self._upd_start)
        if v is None:
            chip.setText("")
            chip.setToolTip("")
            chip.hide()
            self.reposition_hud()
            return
        nxt = "Следующая проверка: " + time.strftime("%H:%M", time.localtime(next_slot(time.time())))
        if v == "fail":
            chip.setText(f"<span style='color:{YELLOW}'>●</span>")
            chip.setToolTip(f"API обновлений не ответило\n{api.get('err', '')}\n{effective_url(self.cfg)}\n{nxt}")
        else:
            rel = f"Игра обновлена: {_fmt(api['updated'])} (билд {api['build']})\nСервер запущен: {_fmt(self._upd_start)}"
            if v == "new":
                chip.setText(icons.img("⬆"))
                chip.setToolTip(f"Вышло обновление Rust — сервер запущен на старой версии\n{rel}\n{nxt}")
            else:
                chip.setText(f"<span style='color:{GREEN}'>●</span>")
                chip.setToolTip(f"Версия сервера актуальна\n{rel}\n{nxt}")
        chip.show()
        self.reposition_hud()

    def stop_update(self):
        """При выходе: запрос версии не ждём (раньше до 12 с) — поток учтён и доработает сам, пока окно закрывается."""
        w = self._upd_worker
        if w is not None and w.isRunning():
            w.wait(300)
