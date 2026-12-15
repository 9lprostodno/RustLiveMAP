"""Rust Live Map: окно «Консоль» — журнал сервера, строка состояния и ввод команд.

Сервер запущен программой (есть файл лога) — журнал читается из файла: в нём весь вывод, включая загрузку.
Иначе строки приходят по RCON, как в панели «Консоль». Команды всегда уходят по RCON."""

import os
import re
import time
from collections import deque
from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QHBoxLayout, QLineEdit, QPushButton, QTextBrowser, QVBoxLayout,
)

from . import localserver as LS
from .dialogs import HistoryLineEdit
from .logtail import LogTail, classify, latest_log
from .uifit import ElideLabel, fit_window

MAXLINES = 5000
RE_LOG_NAME = re.compile(r"output-(\d{8}-\d{6})\.txt$")


def log_started(path):
    """Время запуска сервера из имени файла лога output-YYYYMMDD-HHMMSS.txt (так его называет программа) или None."""
    m = RE_LOG_NAME.search(os.path.basename(str(path or "")))
    if not m:
        return None
    try:
        return time.mktime(time.strptime(m.group(1), "%Y%m%d-%H%M%S"))
    except (ValueError, OverflowError):
        return None


def backlog_note(path):
    t = log_started(path)
    when = f"сервер запущен {time.strftime('%d.%m %H:%M:%S', time.localtime(t))}; " if t else ""
    return (f"── Выше — строки, записанные в лог до открытия окна ({when}время каждой строки "
            "Rust в лог не пишет). Дальше — новые строки со временем их появления ──")


def fmt_up(sec):
    try:
        s = int(float(sec))
    except (TypeError, ValueError):
        return "—"
    h, r = divmod(s, 3600)
    return f"{h}ч{r // 60:02d}м" if h else f"{r // 60}м{r % 60:02d}с"


def fmt_rate(b):
    try:
        v = float(b)
    except (TypeError, ValueError):
        return "—"
    return f"{v / 1024:.0f} КБ/с" if v >= 1024 else f"{v:.0f} Б/с"


def status_text(info, now=None):
    """Строка состояния в духе окна Rust: [время] [онлайн/слоты] имя  fps  аптайм  объекты  сеть."""
    if not info:
        return "Нет данных от сервера (serverinfo ещё не пришёл)"
    t = time.strftime("%H:%M", time.localtime(now or time.time()))
    pl, mx = info.get("Players", "?"), info.get("MaxPlayers", "?")
    q = info.get("Joining", 0) or 0
    extra = f"+{q}" if q else ""
    return (f"[{t}] [{pl}{extra}/{mx}] {info.get('Hostname', '')} · {info.get('Framerate', '?')} fps · "
            f"{fmt_up(info.get('Uptime'))} · {info.get('EntityCount', '?')} ents · "
            f"↓{fmt_rate(info.get('NetworkIn'))} ↑{fmt_rate(info.get('NetworkOut'))}")


class ServerConsoleDialog(QDialog):
    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.setWindowTitle("Консоль сервера")
        # закрытое окно удаляется: иначе после Esc оно оставалось жить скрытым, и его таймер продолжал читать лог
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        fit_window(self, 980, 560)
        self.buf = deque(maxlen=MAXLINES)
        self.pending = []
        self.tail = LogTail()
        self._mode = None                     # "file" | "rcon"
        self._first_open = True

        self.view = QTextBrowser()
        self.view.setOpenLinks(False)
        self.view.document().setMaximumBlockCount(MAXLINES)
        mono = QFont("Consolas", 9)
        mono.setStyleHint(QFont.StyleHint.Monospace)
        self.view.setFont(mono)
        self.flt = QLineEdit()
        self.flt.setPlaceholderText("Фильтр по тексту…")
        self.flt.setClearButtonEnabled(True)
        self.scroll = QCheckBox("Автопрокрутка")
        self.scroll.setChecked(True)
        b_clear = QPushButton("Очистить окно")
        # В QDialog Enter в поле ввода нажимает первую кнопку с autoDefault: команда уходила, а окно очищалось
        b_clear.setAutoDefault(False)
        b_clear.setDefault(False)
        b_clear.clicked.connect(self.clear)
        self.src = ElideLabel("", elide=Qt.TextElideMode.ElideMiddle)   # длинный путь к логу не раздвигает окно
        self.src.setStyleSheet("color:#9a9aa0")
        self.status = ElideLabel("")
        mono2 = QFont("Consolas", 9)
        self.status.setFont(mono2)
        self.status.setStyleSheet("color:#9be37f")
        self.inp = HistoryLineEdit()
        self.inp.setPlaceholderText("Команда серверу (Enter — отправить, ↑/↓ — история)")
        self.inp.returnPressed.connect(self.send)
        top = QHBoxLayout()
        top.addWidget(self.flt, 1)
        top.addWidget(self.scroll)
        top.addWidget(b_clear)
        lay = QVBoxLayout(self)
        lay.addLayout(top)
        lay.addWidget(self.view, 1)
        lay.addWidget(self.status)
        lay.addWidget(self.inp)
        lay.addWidget(self.src)

        self._ft = QTimer(self)
        self._ft.setSingleShot(True)
        self._ft.setInterval(250)
        self._ft.timeout.connect(self.render)
        self.flt.textChanged.connect(lambda _t: self._ft.start())
        self._flush_t = QTimer(self)
        self._flush_t.setSingleShot(True)
        self._flush_t.timeout.connect(self.flush)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.poll)
        self.timer.start(400)

        win._console_sinks.append(self.on_rcon_lines)
        for it in list(win.console_buf):               # уже накопленное по RCON — показываем сразу (режим RCON)
            self.buf.append(it)
        self.render()
        self.poll()
        self.inp.setFocus()

    # --- источник строк
    def _log_path(self):
        w = self.win
        if not w.ls_enabled():
            return None
        st = w.ls_state()
        if st and st.get("log"):
            return st["log"]
        return latest_log(LS.log_dir(w.ls_data_dir()))

    def poll(self):
        path = self._log_path()
        mode = "file" if path else "rcon"
        if mode != self._mode:
            self._mode = mode
            self.buf.clear()
            self.pending = []
            if mode == "rcon":
                for it in list(self.win.console_buf):
                    self.buf.append(it)
            self.render()
        if mode == "file":
            backlog = False
            if path != self.tail.path:
                # Первое открытие окна: в файле уже лежит вывод с запуска сервера. Когда случилась каждая
                # строка, неизвестно, поэтому время у них не ставим (раньше все получали время чтения файла).
                # Новый файл лога (сервер перезапущен, окно открыто) читаем с начала: он только что записан.
                backlog = self._first_open
                self.tail.open(path, from_start=not self._first_open, tail_bytes=262144)
                self._first_open = False
                self.src.setText(f"Источник: файл лога {path}")
            lines = [x for x in self.tail.read_new() if x.strip()]    # пустые строки лога — без строк «--:--:--»
            if lines:
                now = None if backlog else time.time()
                items = [(now, classify(x), x) for x in lines]
                if backlog:
                    items.append((None, "Info", backlog_note(path)))
                self.add(items)
        else:
            self.src.setText("Источник: RCON" + ("" if self.win.console_ready() else " — нет подключения"))
        self.status.setText(status_text(self.win._srv_info))

    def on_rcon_lines(self, items, server=False):
        if self._mode == "rcon":
            self.add(items)
        elif not server:
            # вывод сервера уже есть в файле; свои строки программы (команды, ответы, [Mod], ошибки отправки)
            # в нём не появятся — показываем их
            self.add(items)

    # --- вывод
    def add(self, items):
        flt = self.flt.text().strip().lower()
        for it in items:
            self.buf.append(it)
            if not flt or flt in it[2].lower():
                self.pending.append(it)
        if self.pending and not self._flush_t.isActive():
            self._flush_t.start(150)

    def flush(self):
        items, self.pending = self.pending, []
        if not items:
            return
        self.view.setUpdatesEnabled(False)
        for ts, typ, text in items:
            self.view.append(self.win._console_html(ts, typ, text))
        self.view.setUpdatesEnabled(True)
        if self.scroll.isChecked():
            sb = self.view.verticalScrollBar()
            sb.setValue(sb.maximum())

    def render(self, *_):
        flt = self.flt.text().strip().lower()
        self.pending = []
        self.view.clear()
        self.view.setHtml("<br>".join(self.win._console_html(ts, typ, text) for ts, typ, text in self.buf
                                      if not flt or flt in text.lower()))
        if self.scroll.isChecked():
            sb = self.view.verticalScrollBar()
            sb.setValue(sb.maximum())

    def clear(self):
        self.buf.clear()
        self.pending = []
        self.view.clear()

    def send(self):
        cmd = self.inp.text().strip()
        if not cmd:
            return
        self.inp.push(cmd)
        self.inp.clear()
        err = self.win.run_console_command(cmd)     # отправленная команда сама придёт строкой «> команда»
        if err:
            self.add([(time.time(), "Error", f"{err}: {cmd}")])

    def _detach(self):
        self.timer.stop()
        try:
            self.win._console_sinks.remove(self.on_rcon_lines)
        except ValueError:
            pass

    def done(self, r):
        # Esc закрывает QDialog через reject() -> done() без closeEvent: отключаемся и здесь
        self._detach()
        super().done(r)

    def closeEvent(self, e):
        self._detach()
        super().closeEvent(e)
