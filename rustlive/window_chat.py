"""Rust Live Map: модуль window_chat."""

import html
import re
import time
from collections import deque

from .chat import (
    chat_file_line,
    tail_chat_lines,
)
from .config import (
    chat_dir,
)
from .workers import (
    ChatSearchWorker,
)


class ChatMixin:
    """Игровой чат (архив, поиск) и консоль сервера."""

    # ---------- чат ----------
    @staticmethod
    def format_chat(e):
        esc = html.escape
        ts = time.strftime("%H:%M", time.localtime(e["time"]))
        color = e["color"]
        if re.fullmatch(r"#[0-9a-fA-F]{3}", color):
            color = "#" + "".join(ch * 2 for ch in color[1:])
        elif not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
            color = "#e6e6e6"
        channel = {1: "[Команда] ", 2: "[Сервер] "}.get(e["channel"], "")
        name = esc(e["name"]) or "Сервер"
        return (f"<span style='color:#777'>{ts}</span> "
                f"<span style='color:#999'>{channel}</span>"
                f"<b style='color:{color}'>{name}</b>: {esc(e['text'])}")

    CHAT_SEEN_MAX = 5000            # столько последних показанных сообщений помним, чтобы не показать их снова

    def _remember_chat(self, line):
        self._chat_hist.add(line)
        self._chat_hist_q.append(line)
        while len(self._chat_hist_q) > self.CHAT_SEEN_MAX:
            self._chat_hist.discard(self._chat_hist_q.popleft())

    def load_chat_history(self):
        # хвост сегодняшнего архива — чтобы после запуска чат не был пустым
        self._chat_hist = set()
        self._chat_hist_q = deque()
        for day, line in tail_chat_lines(chat_dir(), 150):
            self._remember_chat(line)
            self.chat_view.append(f"<span style='color:#777'>{html.escape(day[8:10] + '.' + day[5:7])} "
                                  f"{html.escape(line)}</span>")

    def search_chat(self):
        q = self.chat_search.text().strip()
        self._search_token += 1
        if not q:
            self.chat_stack.setCurrentIndex(0)
            return
        self.search_view.setHtml("<i>Поиск…</i>")
        self.chat_stack.setCurrentIndex(1)
        wk = ChatSearchWorker(self._search_token, chat_dir(), q, self)
        wk.done.connect(self.on_chat_search_done)
        wk.finished.connect(lambda w=wk: self._search_workers.discard(w))
        self._search_workers.add(wk)                    # держим ссылку, пока поток работает
        wk.start()

    def on_chat_search_done(self, token, q, res, more):
        if token != self._search_token:                 # пришёл ответ на устаревший запрос
            return
        rx = re.compile("(" + "|".join(re.escape(w) for w in q.lower().split()) + ")", re.IGNORECASE)
        head = (f"<b>Найдено: {len(res)}{'+' if more else ''}</b> "
                f"<span style='color:#888'>(новые сверху{', показаны первые 500' if more else ''})</span><br>")
        rows = []
        for day, line in res:
            parts = rx.split(line)                      # нечётные элементы — совпадения; экранируем по частям
            txt = "".join(f"<span style='background:#6b5a00;color:#fff'>{html.escape(x)}</span>" if i % 2 else html.escape(x)
                          for i, x in enumerate(parts))
            rows.append(f"<span style='color:#777'>{day[8:10]}.{day[5:7]}.{day[:4]}</span> {txt}")
        self.search_view.setHtml(head + ("<br>".join(rows) if rows else "<i>Ничего не найдено</i>"))

    CONSOLE_COLORS = {"Error": "#ff6b6b", "Warning": "#f0a030", "Reply": "#7fd1ff", "Cmd": "#9be37f",
                      "Mod": "#e0a0ff", "Info": "#8a8a8a"}

    def _console_html(self, ts, typ, text):
        color = self.CONSOLE_COLORS.get(typ, "#d4d4d4")
        # ts None — строка из файла лога, записанная до открытия окна: когда она случилась, неизвестно
        # (Rust не пишет время в лог), поэтому вместо часов прочерк, а не время чтения файла
        when = time.strftime('%H:%M:%S', time.localtime(ts)) if ts is not None else "--:--:--"
        tag = "<b style='color:#c07cff'>[Mod]</b> " if typ == "Mod" else ""     # действия модерации видно сразу
        return (f"<span style='color:#666'>{when}</span> {tag}"
                f"<span style='color:{color};white-space:pre-wrap'>{html.escape(text)}</span>")

    def on_console_lines(self, items, server=False):
        """server=True — вывод консоли сервера (рассылка RCON); иначе — свои строки программы:
        команды, ответы на них, модерация, ошибки отправки."""
        for sink in list(getattr(self, "_console_sinks", ())):    # окно «Консоль» получает те же строки
            try:
                sink(items, server)
            except RuntimeError:
                self._console_sinks.remove(sink)
        for ts, typ, text in items:
            self.console_buf.append((ts, typ, text))
        feed = getattr(self, "news_feed_console", None)
        if server and feed is not None:                            # репорты, кики, баны -> «Новости сервера»
            feed(items)

    def clear_console(self):
        self.console_buf.clear()

    def run_console_command(self, cmd):
        """Отправляет команду серверу по RCON. Возвращает текст ошибки или None.
        Во время переподключения команда не принимается (не встаёт в очередь, чтобы не выполниться потом)."""
        if not self.console_ready():
            return "Нет подключения к консоли сервера — команда не отправлена"
        mod = self.console_mod_command(cmd)         # mute, kick, banid, teleport… — с записью в журнал действий
        if mod is not None:
            return None if mod else "Нет подключения к консоли сервера — команда не отправлена"
        if self.chat_worker.send_command(cmd) is False:
            return "Нет подключения к консоли сервера — команда не отправлена"
        return None

    def on_chat(self, entries):
        sb = self.chat_view.verticalScrollBar()
        at_bottom = sb.value() >= sb.maximum() - 4
        fresh = []
        for e in entries:
            if e.get("channel") == 1:                      # чат команды — в базу (привязка к команде по составу)
                self.log_store.add_team_chat(e["time"], e["user_id"], e["name"], e["text"])
            # Уже показано: из архива при запуске или раньше в этом сеансе. После переподключения новый поток
            # консоли снова получает хвост чата (chat.tail), и без этой проверки те же сообщения шли в панель повторно.
            line = chat_file_line(e)
            if line in self._chat_hist:
                continue
            self._remember_chat(line)
            self.chat_view.append(self.format_chat(e))
            fresh.append(e)
        if at_bottom:
            sb.setValue(sb.maximum())
        feed = getattr(self, "news_feed_chat", None)
        if fresh and feed is not None:                     # админ, читы, лаги в чате -> «Новости сервера»
            feed(fresh)

    def on_chat_status(self, text):
        if text != self._chat_status_last:  # не спамим одинаковыми ошибками
            self._chat_status_last = text
            color = "#7fd17f" if text.endswith("подключено") else "#f0a030"
            self.chat_view.append(f"<i style='color:{color}'>{html.escape(text)}</i>")
