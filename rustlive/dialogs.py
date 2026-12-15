"""Rust Live Map: модуль dialogs."""

import datetime
import os
from pathlib import Path
import threading
import time
from PySide6.QtCore import QDate, QObject, QTimer, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QAbstractItemView, QCalendarWidget, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QGroupBox, QHBoxLayout, QHeaderView, QLabel, QFileDialog, QLineEdit, QMessageBox, QPushButton, QSpinBox, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget

from . import icons
from .updatecheck import DEFAULT_URL as DEFAULT_UPDATE_URL
from .localserver import find_exe_dir, find_steamcmd
from .fsbackend import (
    make_backend,
    proto_of,
)
from .mapsource import (
    map_entries,
    pick_map,
)
from .events import (
    first_thursday,
)
from .uifit import FRAME_H, ElideCombo, FitScrollArea, avail_rect, fit_window, keep_on_screen


_BG_JOBS = set()          # фоновые проверки, которые ещё идут: ссылка держит задачу, даже если окно уже закрыли


class _BgJob(QObject):
    """Долгая операция (подключение к FTP/SFTP) в фоновом потоке, результат — сигналами в поток окна.
    Поток — daemon: если выйти из программы, пока проверка ждёт таймаута, он просто останавливается
    (QThread в такой ситуации ронял бы программу при выходе)."""
    ok = Signal(object)
    err = Signal(str)
    finished = Signal()

    def __init__(self, fn):
        super().__init__()
        self.fn = fn

    def start(self):
        _BG_JOBS.add(self)
        self.finished.connect(self._release)
        threading.Thread(target=self._run, name="settings-test", daemon=True).start()

    def _run(self):
        try:
            self.ok.emit(self.fn())
        except Exception as e:
            self.err.emit(str(e) or e.__class__.__name__)
        finally:
            self.finished.emit()

    def _release(self):
        _BG_JOBS.discard(self)


class HistoryLineEdit(QLineEdit):
    """Строка ввода команд: ↑ / ↓ листают ранее введённые."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.hist = []
        self.pos = 0

    def push(self, text):
        if text and (not self.hist or self.hist[-1] != text):
            self.hist.append(text)
            del self.hist[:-100]
        self.pos = len(self.hist)

    def keyPressEvent(self, e):
        if e.key() == Qt.Key.Key_Up and self.hist:
            self.pos = max(0, self.pos - 1)
            self.setText(self.hist[self.pos])
            return
        if e.key() == Qt.Key.Key_Down and self.hist:
            if self.pos < len(self.hist) - 1:
                self.pos += 1
                self.setText(self.hist[self.pos])
            else:
                self.pos = len(self.hist)
                self.clear()
            return
        super().keyPressEvent(e)


class PeriodCombo(ElideCombo):
    """Список периодов: при выбранных датах стрелки ↑/↓ сдвигают период назад/вперёд."""
    step_requested = Signal(int)

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key.Key_Up, Qt.Key.Key_Down) and self.currentData() == "range":
            self.step_requested.emit(-1 if e.key() == Qt.Key.Key_Up else 1)
            e.accept()
            return
        super().keyPressEvent(e)


class DateRangeDialog(QDialog):
    """Выбор периода статистики по календарю: один день, неделя, месяц или любой диапазон."""

    def __init__(self, bounds, current=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Период статистики")
        self.bounds = bounds
        self.cal_from = QCalendarWidget()
        self.cal_to = QCalendarWidget()
        for cal in (self.cal_from, self.cal_to):
            cal.setGridVisible(True)
            cal.setVerticalHeaderFormat(QCalendarWidget.VerticalHeaderFormat.NoVerticalHeader)
            if bounds:
                cal.setMinimumDate(QDate(bounds[0].year, bounds[0].month, bounds[0].day))
                cal.setMaximumDate(QDate(bounds[1].year, bounds[1].month, bounds[1].day))
        self.hint = QLabel("")
        self.hint.setStyleSheet("color:#999")

        presets = QHBoxLayout()
        for text, fn in (("Сегодня", lambda t: (t, t)),
                         ("Вчера", lambda t: (t - datetime.timedelta(days=1),) * 2),
                         ("7 дней", lambda t: (t - datetime.timedelta(days=6), t)),
                         ("30 дней", lambda t: (t - datetime.timedelta(days=29), t)),
                         ("Этот месяц", lambda t: (t.replace(day=1), t)),
                         ("Прошлый месяц", self._prev_month)):
            b = QPushButton(text)
            b.clicked.connect(lambda _c=False, fn=fn: self._preset(fn))
            presets.addWidget(b)

        cals = QHBoxLayout()
        for title, cal in (("С даты", self.cal_from), ("По дату (включительно)", self.cal_to)):
            col = QVBoxLayout()
            col.addWidget(QLabel(title))
            col.addWidget(cal)
            cals.addLayout(col)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addLayout(presets)
        lay.addLayout(cals)
        lay.addWidget(self.hint)
        lay.addWidget(buttons)

        today = datetime.date.today()
        if current:
            d1, d2 = current
        else:
            d1, d2 = today - datetime.timedelta(days=6), today
        self._set(d1, d2)
        self.cal_from.selectionChanged.connect(self._fix_order_from)
        self.cal_to.selectionChanged.connect(self._fix_order_to)

    @staticmethod
    def _prev_month(t):
        last = t.replace(day=1) - datetime.timedelta(days=1)
        return last.replace(day=1), last

    @staticmethod
    def _qd(d):
        return QDate(d.year, d.month, d.day)

    def _set(self, d1, d2):
        if self.bounds:   # календарь не даёт выйти за границы данных
            d1 = min(max(d1, self.bounds[0]), self.bounds[1])
            d2 = min(max(d2, self.bounds[0]), self.bounds[1])
        self.cal_from.setSelectedDate(self._qd(d1))
        self.cal_to.setSelectedDate(self._qd(d2))
        self._update_hint()

    def _preset(self, fn):
        self._set(*fn(datetime.date.today()))

    def _fix_order_from(self):
        if self.cal_from.selectedDate() > self.cal_to.selectedDate():
            self.cal_to.setSelectedDate(self.cal_from.selectedDate())
        self._update_hint()

    def _fix_order_to(self):
        if self.cal_to.selectedDate() < self.cal_from.selectedDate():
            self.cal_from.setSelectedDate(self.cal_to.selectedDate())
        self._update_hint()

    def _update_hint(self):
        a, b = self.dates()
        n = (b - a).days + 1
        txt = f"Выбрано дней: {n}"
        if self.bounds:
            txt += f" · данные в базе: {self.bounds[0].strftime('%d.%m.%Y')} — {self.bounds[1].strftime('%d.%m.%Y')}"
        self.hint.setText(txt)

    def dates(self):
        a, b = self.cal_from.selectedDate(), self.cal_to.selectedDate()
        return (datetime.date(a.year(), a.month(), a.day()), datetime.date(b.year(), b.month(), b.day()))


class WipesDialog(QDialog):
    """Границы вайпов. Программа знает начало вайпа только если видела смену сида; если сиды в логах
    не встречались, весь период склеен в один вайп. Здесь границы можно расставить по календарю
    (вайп = первый четверг месяца) или вручную."""

    WIPE_HOUR = 21     # во сколько по умолчанию предлагаем вайп в первый четверг

    def __init__(self, store, parent=None, focus_wid=None):
        super().__init__(parent)
        self.store = store
        self.setWindowTitle("Границы вайпов")
        fit_window(self, 720, 420)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["Начало", "Конец", "Дней", "Сид", "Событий"])
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.setAlternatingRowColors(True)
        self.hint = QLabel("")
        self.hint.setWordWrap(True)
        self.hint.setStyleSheet("color:#999")

        b2 = icons.apply(QPushButton("➕ Граница вручную…"))
        b2.clicked.connect(self.add_manual)
        b5 = icons.apply(QPushButton("🗺 Загрузить карту…"))
        b5.setToolTip("Файл .map или PNG для выбранного вайпа (карта сохранится в архив карт)")
        b5.clicked.connect(self.assign_png)
        b4 = icons.apply(QPushButton("🗑 Удалить вайп с данными"))
        b4.setToolTip("Удалить выбранный вайп и всю его статистику (перед этим делается копия базы)")
        b4.clicked.connect(self.delete_selected)
        close = QPushButton("Закрыть")
        close.clicked.connect(self.accept)
        row = QHBoxLayout()
        for b in (b2, b5, b4):
            row.addWidget(b)
        row.addStretch(1)
        row.addWidget(close)
        lay = QVBoxLayout(self)
        lay.addWidget(self.table)
        lay.addWidget(self.hint)
        lay.addLayout(row)
        self.rows = []
        self.refill()
        if focus_wid is not None:      # открыто по предложению: сразу показать варианты
            for r, w in enumerate(self.rows):
                if w["id"] == focus_wid:
                    self.table.selectRow(r)
                    QTimer.singleShot(0, self.suggest)
                    break

    @staticmethod
    def _f(ts):
        return datetime.datetime.fromtimestamp(ts).strftime("%d.%m.%Y %H:%M")

    def refill(self):
        counts = self.store.wipe_event_counts()
        self.rows = [w for w in self.store.wipes if w["seed"] or counts.get(w["id"])]
        self.table.setRowCount(len(self.rows))
        long_wipe = False
        for r, w in enumerate(self.rows):
            start, end = self.store.wipe_span(w)
            days = ((end or time.time()) - start) / 86400 if start else 0
            long_wipe = long_wipe or days > 36
            vals = [self._f(start) if start else "?" if w["start"] <= 0 else self._f(w["start"]),
                    self._f(end) if end else "сейчас", f"{days:.0f}", str(w["seed"] or "—"),
                    str(counts.get(w["id"], (0,))[0])]
            if w["start"] <= 0:
                vals[0] += " (по данным)"
            for c, v in enumerate(vals):
                it = QTableWidgetItem(v)
                if days > 36:
                    it.setForeground(QColor("#f0a030"))
                self.table.setItem(r, c, it)
        self.hint.setText("Оранжевым выделены вайпы дольше 36 дней — так долго вайп не идёт, скорее всего в логах "
                          "не было сида. Выберите такой вайп и нажмите «Граница вручную…»."
                          if long_wipe else "Вайп длится до первого четверга следующего месяца.")

    def assign_png(self):
        w = self.current()
        if w is None:
            QMessageBox.information(self, "Границы вайпов", "Выберите вайп в списке.")
            return
        self.parent().assign_map_png(w)
        self.refill()

    def current(self):
        r = self.table.currentRow()
        return self.rows[r] if 0 <= r < len(self.rows) else None

    def suggest(self):
        w = self.current()
        if w is None:
            QMessageBox.information(self, "Границы вайпов", "Выберите вайп в списке.")
            return
        start, end = self.store.wipe_span(w)
        if end is None:
            QMessageBox.information(self, "Границы вайпов", "Текущий вайп делить нельзя: его границу задаёт сид карты.")
            return
        cands = []
        d = datetime.date.fromtimestamp(start).replace(day=1)
        while True:
            ft = first_thursday(d.year, d.month)
            ts = self.store.guess_wipe_time(ft, self.WIPE_HOUR)
            if ts >= end:
                break
            if ts > start + 3600:
                cands.append(ts)
            d = (d.replace(day=28) + datetime.timedelta(days=4)).replace(day=1)
        if not cands:
            QMessageBox.information(self, "Границы вайпов", "Внутри этого вайпа первых четвергов нет.")
            return
        pick = _PickDialog(cands, self)
        if pick.exec() != QDialog.DialogCode.Accepted:
            return
        errs = [e for e in (self.store.split_wipe(ts) for ts in pick.chosen()) if e]
        if errs:
            QMessageBox.warning(self, "Границы вайпов", "\n".join(errs))
        self.refill()

    def add_manual(self):
        w = self.current()
        d0, d1 = None, None
        if w is not None:
            st, en = self.store.wipe_span(w)
            d0, d1 = st or None, en
        fmt = "%d.%m.%Y %H:%M"
        dlg = QDialog(self)
        dlg.setWindowTitle("Граница вайпа вручную")
        e_start = QLineEdit(datetime.datetime.fromtimestamp(d0).strftime(fmt) if d0
                            else datetime.datetime.now().strftime("%d.%m.%Y 21:00"))
        e_end = QLineEdit(datetime.datetime.fromtimestamp(d1).strftime(fmt) if d1 else "")
        e_end.setPlaceholderText("пусто — до начала следующего вайпа")
        form = QFormLayout()
        form.addRow("Начало (ДД.ММ.ГГГГ ЧЧ:ММ):", e_start)
        form.addRow("Конец (ДД.ММ.ГГГГ ЧЧ:ММ):", e_end)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(dlg.accept)
        bb.rejected.connect(dlg.reject)
        lay = QVBoxLayout(dlg)
        lay.addWidget(QLabel("Вайп с этими началом и концом будет вырезан из того вайпа, внутри которого лежит.\n"
                             "События распределятся по новым границам."))
        lay.addLayout(form)
        lay.addWidget(bb)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            start = datetime.datetime.strptime(e_start.text().strip(), fmt).timestamp()
            end = datetime.datetime.strptime(e_end.text().strip(), fmt).timestamp() if e_end.text().strip() else None
        except ValueError:
            QMessageBox.warning(self, "Граница вайпа", "Не понял дату. Формат: 07.05.2026 21:00")
            return
        if end is not None and end <= start:
            QMessageBox.warning(self, "Граница вайпа", "Конец должен быть позже начала.")
            return
        with self.store.lock:
            host = self.store._wipe_at(start) or next(
                (x for x in self.store.wipes if x["seed"] is None and x["start"] <= 0), None)
        if host is None:
            QMessageBox.warning(self, "Граница вайпа", "В этот момент вайпа нет.")
            return
        h_start, h_end = self.store.wipe_span(host)
        if end is not None and h_end is not None and end > h_end + 60:
            QMessageBox.warning(self, "Граница вайпа", "Конец позже, чем кончается вайп, внутри которого лежит начало.\n"
                                f"Он заканчивается {self._f(h_end)}.")
            return
        errs = []
        if not h_start or start > h_start + 60:       # граница начала уже совпадает с началом вайпа — не делим
            errs.append(self.store.split_wipe(start))
        if end is not None and (h_end is None or end < h_end - 60):
            errs.append(self.store.split_wipe(end))
        errs = [e for e in errs if e]
        if errs:
            QMessageBox.warning(self, "Граница вайпа", "\n".join(errs))
        self.refill()

    def delete_selected(self):
        w = self.current()
        if w is None:
            QMessageBox.information(self, "Границы вайпов", "Выберите вайп в списке.")
            return
        start, end = self.store.wipe_span(w)
        n = self.store.wipe_event_counts().get(w["id"], (0,))[0]
        if QMessageBox.question(
                self, "Удалить вайп",
                f"Удалить вайп {self._f(start) if start else '?'} — {self._f(end) if end else 'сейчас'} "
                f"(сид {w['seed'] or '—'}) вместе с данными?\n\nБудет удалено событий: {n}, а также его Heatmap.\n"
                "Перед удалением сохраняется копия базы. Файл карты в архиве остаётся.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        err = self.store.delete_wipe(w["id"])
        if err:
            QMessageBox.warning(self, "Границы вайпов", err)
        self.refill()


class _PickDialog(QDialog):
    """Список предложенных границ с галочками."""

    def __init__(self, stamps, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Предложенные границы")
        self.stamps = stamps
        self.boxes = []
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("Первые четверги месяцев внутри вайпа. Снимите галочку с лишних.\n"
                             "Время — по первому запуску сервера в тот день (иначе 21:00); точнее можно поправить «Границей вручную»."))
        wd = ("пн", "вт", "ср", "чт", "пт", "сб", "вс")
        for ts in stamps:
            d = datetime.datetime.fromtimestamp(ts)
            cb = QCheckBox(f"{d.strftime('%d.%m.%Y %H:%M')} ({wd[d.weekday()]})")
            cb.setChecked(True)
            lay.addWidget(cb)
            self.boxes.append(cb)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def chosen(self):
        return [ts for ts, cb in zip(self.stamps, self.boxes, strict=True) if cb.isChecked()]


class SettingsDialog(QDialog):
    def __init__(self, cfg, parent=None, ask_folder=False, mode=None):
        super().__init__(parent)
        self.mode = mode                      # None — обычные настройки; "existing" / "install" — мастер первого запуска
        self.setWindowTitle("Настройки")
        self.setMinimumWidth(420)

        self.host = QLineEdit(str(cfg["rcon_host"]))
        self.port = QSpinBox()
        self.port.setRange(1, 65535)
        self.port.setValue(int(cfg["rcon_port"]))
        self.password = QLineEdit(str(cfg["rcon_password"]))
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        self.show_pw = QCheckBox("Показать пароль")
        self.show_pw.toggled.connect(
            lambda on: self.password.setEchoMode(QLineEdit.EchoMode.Normal if on else QLineEdit.EchoMode.Password))

        conn = QFormLayout()
        conn.addRow("Адрес (хост):", self.host)
        conn.addRow("RCON порт:", self.port)
        conn.addRow("RCON пароль:", self.password)
        conn.addRow("", self.show_pw)
        self.update_url = QLineEdit(str(cfg.get("update_api_url") or ""))
        self.update_url.setPlaceholderText(DEFAULT_UPDATE_URL)
        self.update_url.setToolTip("API проверки выхода обновлений Rust (JSON как у api.steamcmd.net).\n"
                                   "Пусто — адрес по умолчанию. Проверка идёт в минуты :00 :05 :10 :15 :45 :50 :55 каждого часа.")
        conn.addRow("API обновлений:", self.update_url)
        box_conn = QGroupBox("Подключение к серверу")
        box_conn.setLayout(conn)

        # папка сервера — необязательная: оттуда берём карту .map, а в окне «Файлы сервера» управляем файлами
        self.proto = QComboBox()
        for key, text in (("local", "Этот компьютер"), ("smb", r"Сетевая папка (\\сервер\папка)"),
                          ("ftp", "FTP / FTPS"), ("sftp", "SFTP (Linux, SSH)")):
            self.proto.addItem(text, key)
        self.proto.setCurrentIndex(max(0, self.proto.findData(proto_of(cfg))))
        self.srv_dir = QLineEdit(str(cfg.get("srv_root") or cfg.get("srv_dir") or ""))
        self.srv_dir.setPlaceholderText(r"D:\Server\rustds   |   \\server-pc\rust   |   /home/rust/server")
        self.browse = QPushButton("Обзор…")
        self.browse.clicked.connect(self._browse)
        row = QHBoxLayout()
        row.addWidget(self.srv_dir, 1)
        row.addWidget(self.browse)
        self.ftp_host = QLineEdit(str(cfg.get("ftp_host") or ""))
        self.ftp_host.setPlaceholderText("адрес сервера")
        self.ftp_port = QSpinBox()
        self.ftp_port.setRange(1, 65535)
        self.ftp_port.setValue(int(cfg.get("ftp_port") or 21))
        self.ftp_user = QLineEdit(str(cfg.get("ftp_user") or ""))
        self.ftp_user.setPlaceholderText("логин (для сетевой папки — необязательно)")
        self.ftp_pass = QLineEdit(str(cfg.get("ftp_pass") or ""))
        self.ftp_pass.setPlaceholderText("пароль")
        self.ftp_pass.setEchoMode(QLineEdit.EchoMode.Password)
        self.ssh_key = QLineEdit(str(cfg.get("ssh_key") or ""))
        self.ssh_key.setPlaceholderText("файл ключа SSH (если входите по ключу; тогда пароль — к ключу)")
        self.key_btn = QPushButton("Файл…")
        self.key_btn.clicked.connect(self._browse_key)
        self.ftp_tls = QCheckBox("FTPS (шифрование TLS)")
        self.ftp_tls.setChecked(bool(cfg.get("ftp_tls")))
        self.ftp_trust = QCheckBox("Доверять сертификату сервера (самоподписанный)")
        self.ftp_trust.setChecked(bool(cfg.get("ftp_tls_trust")))
        self.ftp_trust.setToolTip("Обычно сертификат FTPS-сервера проверяется: так пароль не уйдёт подставному серверу.\n"
                                  "Включите, только если на вашем сервере самоподписанный сертификат и проверка "
                                  "не проходит.\nШифрование останется, но подлинность сервера проверяться не будет.")
        self.ftp_test = QPushButton("Проверить")
        self.ftp_test.clicked.connect(self._test_source)
        self._test_job = None
        self.ftp_info = QLabel("")
        self.ftp_info.setWordWrap(True)
        self._hostkey = str(cfg.get("ssh_hostkey") or "")
        self._conn0 = (str(cfg.get("ftp_host") or ""), int(cfg.get("ftp_port") or 21))
        self.proto.currentIndexChanged.connect(self._proto_changed)

        # блок удалённого доступа: виден только для FTP/SFTP
        self.remote_box = QWidget()
        rl = QVBoxLayout(self.remote_box)
        rl.setContentsMargins(0, 0, 0, 0)
        self.host_row = QWidget()
        r1 = QHBoxLayout(self.host_row)
        r1.setContentsMargins(0, 0, 0, 0)
        r1.addWidget(self.ftp_host, 1)
        r1.addWidget(self.ftp_port)
        r2 = QHBoxLayout()
        r2.addWidget(self.ftp_user, 1)
        r2.addWidget(self.ftp_pass, 1)
        self.key_row = QWidget()
        r3 = QHBoxLayout(self.key_row)
        r3.setContentsMargins(0, 0, 0, 0)
        r3.addWidget(self.ssh_key, 1)
        r3.addWidget(self.key_btn)
        rl.addWidget(self.host_row)
        rl.addLayout(r2)
        rl.addWidget(self.key_row)
        rl.addWidget(self.ftp_tls)
        rl.addWidget(self.ftp_trust)
        self.ftp_warn = QLabel(icons.rich("⚠ Обычный FTP передаёт пароль и файлы открытым текстом. Лучше FTPS или SFTP.",
                                          escape=True))
        self.ftp_warn.setWordWrap(True)
        self.ftp_warn.setStyleSheet("color:#f0c040")
        rl.addWidget(self.ftp_warn)
        self.ftp_tls.toggled.connect(self._proto_changed)

        self.box_src = QGroupBox("Папка сервера (необязательно)")
        self.box_src.setCheckable(True)
        self.box_src.setChecked(bool(ask_folder or (cfg.get("srv_root") or cfg.get("srv_dir"))))
        sl = QVBoxLayout(self.box_src)
        sl.addWidget(self.proto)
        sl.addLayout(row)
        sl.addWidget(self.remote_box)
        brow = QHBoxLayout()
        brow.addWidget(self.ftp_test)
        brow.addWidget(self.ftp_info, 1)
        sl.addLayout(brow)
        self.box_src.toggled.connect(self._folder_toggled)
        self._proto_changed()
        self._folder_toggled(self.box_src.isChecked())

        # сервер на этом ПК: программа сама ставит, запускает, обновляет и перезапускает RustDedicated
        self._ls_params = dict(cfg.get("ls_params") or {})
        self._ls_extra = str(cfg.get("ls_extra") or "")
        self.box_ls = QGroupBox("Сервер на этом ПК (запускать из программы)")
        self.box_ls.setCheckable(True)
        self.box_ls.setChecked(bool(cfg.get("local_server")))
        self.ls_root = QLineEdit(str(cfg.get("ls_root") or ""))
        self.ls_root.setPlaceholderText("не указана — «Обзор…» или «Установить сервер…»")
        self.b_ls = QPushButton("Обзор…")
        self.b_ls.clicked.connect(self._browse_ls)
        self.b_inst = QPushButton("Установить сервер…")
        self.b_inst.setToolTip("Скачает steamcmd и установит Rust Dedicated Server (около 6 ГБ)")
        self.b_inst.clicked.connect(self._install_ls)
        self.ls_info = QLabel("")
        self.ls_info.setWordWrap(True)
        self.ls_root.textChanged.connect(self._ls_check)
        self.ls_steamcmd = QLineEdit(str(cfg.get("ls_steamcmd") or ""))
        self.ls_steamcmd.setPlaceholderText("steamcmd.exe не найден рядом с папкой сервера — укажите файл")
        self.ls_steamcmd.textChanged.connect(self._ls_check)
        self.sc_info = QLabel("")                   # «✓ Найден steamcmd: …» — поле с «Обзор…» только если сам не нашёлся
        self.sc_info.setWordWrap(True)
        self.b_sc = QPushButton("Обзор…")
        self.b_sc.clicked.connect(self._browse_steamcmd)
        self.ls_update = QCheckBox("Обновлять сервер через steamcmd перед каждым запуском")
        self.ls_update.setChecked(bool(cfg.get("ls_update")))
        self.ls_validate = QCheckBox("Проверять все файлы при обновлении (validate — намного дольше)")
        self.ls_validate.setChecked(bool(cfg.get("ls_validate")))
        self.ls_update.toggled.connect(self.ls_validate.setEnabled)
        self.ls_validate.setEnabled(self.ls_update.isChecked())
        self.ls_autorestart = QCheckBox("Перезапускать сервер, если он завершился (restart, падение)")
        self.ls_autorestart.setChecked(bool(cfg.get("ls_autorestart", True)))
        self.ls_autostart = QCheckBox("Запускать сервер при открытии программы")
        self.ls_autostart.setChecked(bool(cfg.get("ls_autostart")))
        self.b_par = QPushButton("Параметры запуска…")
        self.b_par.clicked.connect(self._edit_ls_params)
        lr = QHBoxLayout()
        lr.addWidget(self.ls_root, 1)
        lr.addWidget(self.b_ls)
        lr.addWidget(self.b_inst)
        self.sc_row = QWidget()
        sr = QHBoxLayout(self.sc_row)
        sr.setContentsMargins(0, 0, 0, 0)
        sr.addWidget(self.ls_steamcmd, 1)
        sr.addWidget(self.b_sc)
        self.ls_body = QWidget()                     # содержимое блока: скрыто, пока галочка не стоит
        ll = QVBoxLayout(self.ls_body)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.addLayout(lr)
        ll.addWidget(self.ls_info)
        ll.addWidget(self.sc_info)
        ll.addWidget(self.sc_row)
        for w_ in (self.ls_update, self.ls_validate, self.ls_autorestart, self.ls_autostart, self.b_par):
            ll.addWidget(w_)
        outer = QVBoxLayout(self.box_ls)
        outer.addWidget(self.ls_body)
        self.box_ls.toggled.connect(self._ls_sync)
        self._setup_mode(cfg)
        self._ls_check()
        self._ls_sync()

        # общие настройки программы
        self.tray_on_close = QCheckBox("Крестик сворачивает программу в трей (выход — из меню значка)")
        self.tray_on_close.setChecked(bool(cfg.get("tray_on_close", True)))
        self.autostart = QCheckBox("Запускать вместе с Windows (свёрнутой в трей)")
        self.autostart.setChecked(bool(cfg.get("autostart")))
        if os.name != "nt":
            self.autostart.setEnabled(False)
        box_app = QGroupBox("Программа")
        bl = QVBoxLayout(box_app)
        bl.addWidget(self.tray_on_close)
        bl.addWidget(self.autostart)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        # содержимое листается, если окно выше экрана (ноутбук, масштаб Windows 125–150 %): кнопки ОК / Отмена
        # всегда видны. На большом мониторе окно такое же, как раньше, без полосы прокрутки.
        body = QWidget()
        bl = QVBoxLayout(body)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.addWidget(box_conn)
        bl.addWidget(self.box_ls)
        bl.addWidget(self.box_src)
        bl.addWidget(box_app)
        bl.addStretch(1)
        self._scroll = FitScrollArea(body)
        lay = QVBoxLayout(self)
        lay.addWidget(self._scroll, 1)
        lay.addWidget(buttons)
        self._refit()

    def _refit(self):
        """Вместо adjustSize: размер по содержимому (блоки появляются и прячутся), но не больше экрана."""
        sc = getattr(self, "_scroll", None)
        if sc is None:                         # окно ещё собирается
            return
        sc.updateGeometry()
        hint = self.sizeHint().expandedTo(self.minimumSizeHint())
        a = avail_rect(self)
        self.resize(min(hint.width(), a.width()), min(hint.height(), a.height() - FRAME_H))
        if self.isVisible():
            keep_on_screen(self)

    def showEvent(self, e):
        super().showEvent(e)
        keep_on_screen(self)

    def _proto_key(self):
        return self.proto.currentData() or "local"

    def _browse_ls(self):
        f = QFileDialog.getExistingDirectory(self, "Папка сервера", self.ls_root.text())
        if f:
            self.ls_root.setText(f)

    def _browse_steamcmd(self):
        f, _ = QFileDialog.getOpenFileName(self, "steamcmd", self.ls_steamcmd.text(),
                                           "steamcmd (steamcmd.exe steamcmd.sh);;Все файлы (*)")
        if f:
            self.ls_steamcmd.setText(f)

    def _install_ls(self):
        from .config import BASE_DIR
        from .dialogs_install import InstallServerDialog
        cur = self.ls_root.text().strip()
        dlg = InstallServerDialog(Path(cur).parent if cur else (BASE_DIR / "Server"), self)
        dlg.exec()
        if dlg.installed_dir:
            self.ls_root.setText(str(dlg.installed_dir))
            self.ls_steamcmd.setText(str(dlg.steamcmd))
            self.ls_update.setChecked(True)
            self.box_ls.setChecked(True)

    def _ls_port(self):
        v = str(self._ls_params.get("rcon.port") or "").strip()
        return int(v) if v.isdigit() and 1 <= int(v) <= 65535 else None

    def _ls_sync(self, *_):
        """Сервер на этом ПК: адрес по умолчанию 127.0.0.1 (можно изменить), порт берётся из параметров запуска — в двух местах его не вводим.
        Карта и «Файлы сервера» при этом берутся из папки этого сервера: блок «Папка сервера» нужен только для удалённого."""
        on = self.box_ls.isChecked()
        if self.ls_body.isVisible() != on or not getattr(self, "_ls_shown_once", False):
            self._ls_shown_once = True
            self.ls_body.setVisible(on)
            if self.mode != "install":
                self.box_src.setVisible(not on)
            self._refit()
        if on and self._ls_port() is None:
            self._ls_params["rcon.port"] = str(self.port.value())
        p = self._ls_port()
        if on:
            if not self.host.text().strip():
                self.host.setText("127.0.0.1")
            if p:
                self.port.setValue(p)
        self.host.setEnabled(True)
        self.port.setEnabled(self.mode == "install" or not (on and p))

    def _setup_mode(self, cfg):
        """Мастер первого запуска: «existing» — сервер уже есть; «install» — шаг 1 из 2 установки сервера."""
        if self.mode == "existing":
            self.setWindowTitle("Подключение к существующему серверу")
            self.box_ls.setChecked(False)
            self.box_ls.setVisible(False)
            self.box_src.setChecked(True)
        elif self.mode == "install":
            from .config import BASE_DIR
            self.setWindowTitle("Установка сервера — шаг 1 из 2: подключение и папка")
            self.box_src.setChecked(False)
            self.box_src.setVisible(False)
            self.box_ls.setTitle("Куда установить сервер")
            self.box_ls.setChecked(True)
            self.box_ls.toggled.connect(lambda on: on or self.box_ls.setChecked(True))   # в мастере всегда включено
            for w_ in (self.b_inst, self.ls_steamcmd, self.b_sc, self.ls_update, self.ls_validate, self.ls_autorestart,
                       self.ls_autostart, self.b_par):
                w_.setVisible(False)
            self.ls_root.setPlaceholderText("папка, в которую будет установлен сервер")
            if not self.ls_root.text().strip():
                self.ls_root.setText(str(BASE_DIR / "Server"))
            self.port.valueChanged.connect(lambda v: self._ls_params.__setitem__("rcon.port", str(v)))
            self._ls_params["rcon.port"] = str(self.port.value())
            self._ls_sync()
            self._ls_check()

    def accept(self):
        if self.mode == "install":
            if not self.ls_root.text().strip():
                QMessageBox.warning(self, "Установка сервера", "Укажите папку, в которую установить сервер.")
                return
            if not self.password.text():
                QMessageBox.warning(self, "Установка сервера", "Задайте RCON пароль: он будет записан в параметры запуска сервера.")
                return
        super().accept()

    def _ls_check(self, *_):
        t = self.ls_root.text().strip()
        if self.mode == "install":
            self.ls_info.setText(f"Будет создано: {t}\\steam (steamcmd) и {t}\\rustds (файлы сервера)" if t else "")
            self.sc_info.setVisible(False)
            self.sc_row.setVisible(False)
            return
        d = find_exe_dir(t) if t else None
        if not t:
            self.ls_info.setText("")
        else:
            self.ls_info.setText(f"✓ Найден RustDedicated: {d}" if d else
                                 "✗ RustDedicated не найден в этой папке — выберите другую или нажмите «Установить сервер…»")
        sc = find_steamcmd(t, self.ls_steamcmd.text())
        if sc is not None:
            self.sc_info.setText(f"✓ Найден steamcmd: {sc}")
            self.sc_info.setStyleSheet("")
        else:
            self.sc_info.setText("✗ steamcmd не найден рядом с папкой сервера — без него сервер не обновляется. "
                                 "Укажите файл или нажмите «Установить сервер…»." if t else "")
            self.sc_info.setStyleSheet("color:#f0c040")
        self.sc_info.setVisible(bool(t) or sc is not None)
        self.sc_row.setVisible(sc is None)
        self._refit()

    def _edit_ls_params(self):
        from .dialogs_localserver import LocalServerParamsDialog
        dlg = LocalServerParamsDialog(self._ls_params, self._ls_extra, self.password.text(), self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self._ls_params, self._ls_extra = dlg.values()
            self._ls_sync()

    def _folder_toggled(self, on):
        for w in (self.proto, self.srv_dir, self.browse, self.remote_box, self.ftp_test, self.ftp_info):
            w.setVisible(bool(on))
        if on:
            self._proto_changed()
        self._refit()

    def _proto_changed(self, *_):
        p = self._proto_key()
        on = self.box_src.isChecked()
        self.browse.setVisible(p in ("local", "smb") and on)
        self.remote_box.setVisible(p != "local" and on)
        self.host_row.setVisible(p in ("ftp", "sftp"))
        self.key_row.setVisible(p == "sftp")
        self.ftp_tls.setVisible(p == "ftp")
        self.ftp_trust.setVisible(p == "ftp" and self.ftp_tls.isChecked())
        self.ftp_warn.setVisible(p == "ftp" and not self.ftp_tls.isChecked() and on)
        self.ftp_user.setPlaceholderText("логин (пусто — текущая учётная запись Windows)" if p == "smb" else "логин")
        if self.ftp_port.value() in (21, 22):             # стандартный порт подставляем сами
            self.ftp_port.setValue(22 if p == "sftp" else 21)
        self._refit()                                     # строки FTP/SFTP появились или пропали

    def _browse(self):
        d = QFileDialog.getExistingDirectory(self, "Папка сервера", self.srv_dir.text())
        if d:
            self.srv_dir.setText(d)

    def _browse_key(self):
        f, _ = QFileDialog.getOpenFileName(self, "Закрытый ключ SSH", self.ssh_key.text())
        if f:
            self.ssh_key.setText(f)

    def _source_cfg(self):
        on = self.box_src.isChecked()
        p = self._proto_key() if on else "local"
        conn = (self.ftp_host.text().strip(), self.ftp_port.value())
        if conn != self._conn0:                           # другой сервер — старый отпечаток ключа не годится
            self._hostkey = ""
            self._conn0 = conn
        return {"srv_proto": p, "srv_ftp": p == "ftp", "srv_dir": self.srv_dir.text().strip() if on else "",
                "srv_root": "",
                "ftp_host": conn[0], "ftp_port": conn[1], "ftp_user": self.ftp_user.text().strip(),
                "ftp_pass": self.ftp_pass.text(), "ftp_tls": self.ftp_tls.isChecked(),
                "ftp_tls_trust": self.ftp_tls.isChecked() and self.ftp_trust.isChecked(),
                "ssh_key": self.ssh_key.text().strip(), "ssh_hostkey": self._hostkey}

    def _test_source(self):
        """Быстрая проверка: подключаемся и ищем .map (без скачивания). Идёт в фоне: недоступный FTP/SFTP
        отвечает только по таймауту (до 20 с), и всё это время окно настроек раньше не отвечало."""
        if self._test_job is not None:
            return
        c = self._source_cfg()
        c["srv_proto"] = self._proto_key()

        def work():
            with make_backend(c) as fs:
                return map_entries(fs, c["srv_dir"]), fs.host_fp, (c["ftp_host"], c["ftp_port"])

        job = _BgJob(work)                     # без родителя: окно могут закрыть раньше, чем кончится проверка
        job.ok.connect(self._test_done)
        job.err.connect(self._test_failed)
        job.finished.connect(self._test_finished)
        self._test_job = job
        self.ftp_test.setEnabled(False)
        self.ftp_info.setText("Проверяю подключение…")
        job.start()

    def _test_done(self, res):
        ents, fp, conn = res
        learned = False
        if fp and not self._hostkey and conn == (self.ftp_host.text().strip(), self.ftp_port.value()):
            self._hostkey = fp
            learned = True
        e = pick_map(ents)
        text = (f"✓ Найдено карт: {len(ents)}. Свежая: {e[0]}" if e
                else "✓ Подключение есть, файлов .map не найдено")
        if learned:
            # первое подключение по SSH: ключ сервера запоминается — показываем его, чтобы можно было сверить
            text += (f"\nКлюч сервера SSH запомнен: {fp}. Сверьте с ключом на сервере "
                     "(ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub). Если ключ потом изменится, "
                     "подключение будет отклонено.")
        self.ftp_info.setText(text)

    def _test_failed(self, err):
        self.ftp_info.setText(f"✗ {err}")

    def _test_finished(self):
        self._test_job = None
        self.ftp_test.setEnabled(True)

    def apply(self, cfg):
        cfg["rcon_host"] = self.host.text().strip()
        cfg["rcon_port"] = self.port.value()
        cfg["rcon_password"] = self.password.text()
        u = self.update_url.text().strip()
        cfg["update_api_url"] = "" if u == DEFAULT_UPDATE_URL else u
        cfg.update(self._source_cfg())
        cfg["local_server"] = self.box_ls.isChecked()
        cfg["ls_root"] = self.ls_root.text().strip()
        cfg["ls_params"] = dict(self._ls_params)
        cfg["ls_extra"] = self._ls_extra
        cfg["ls_steamcmd"] = self.ls_steamcmd.text().strip()
        cfg["ls_update"] = self.ls_update.isChecked()
        cfg["ls_validate"] = self.ls_validate.isChecked()
        cfg["ls_autorestart"] = self.ls_autorestart.isChecked()
        cfg["ls_autostart"] = self.ls_autostart.isChecked()
        cfg["tray_on_close"] = self.tray_on_close.isChecked()
        cfg["autostart"] = self.autostart.isChecked()
        if cfg["local_server"]:
            cfg["rcon_host"] = (cfg.get("rcon_host") or "").strip() or "127.0.0.1"
            if self._ls_port():
                cfg["rcon_port"] = self._ls_port()
        if cfg["local_server"]:          # карту и «Файлы сервера» берём из папки этого же сервера
            exe = find_exe_dir(cfg["ls_root"])
            cfg.update({"srv_proto": "local", "srv_ftp": False, "srv_root": "",
                        "srv_dir": str(exe) if exe else cfg["ls_root"]})
            c = cfg["ls_steamcmd"]
            if c and (not Path(c).is_file() or find_steamcmd(cfg["ls_root"]) == Path(c)):
                cfg["ls_steamcmd"] = ""          # нет такого файла или лежит на своём месте — ищется сам
