"""Rust Live Map: окно «Журнал действий» — кто, когда и что сделал с игроками (мут, кик, бан, удаление
имущества, телепорт) и что ответил сервер. Поиск, фильтр по серверу, экспорт в CSV."""

import time
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QBrush, QColor, QGuiApplication
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QDialog, QFileDialog, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMenu,
    QMessageBox, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout,
)

from . import icons
from .actionlog import (
    LIMIT, RESULT_FAIL, RESULT_NO_LINK, RESULT_OK, RESULT_SENT, RESULT_TIMEOUT, action_title, export_csv, fmt_time,
)
from .uifit import PadDelegate, fit_window

COLUMNS = ("Время", "Действие", "Игрок", "SteamID", "Причина", "Срок", "Результат", "Пользователь", "Сервер")
C_REASON = 4
C_RESULT = 6


def result_color(res):
    r = str(res or "")
    if r.startswith(RESULT_OK + ","):
        return "#f0c040"                # выполнено, но вторая команда (server.writecfg) — с ошибкой
    if r.startswith(RESULT_OK):
        return "#39d353"
    if r.startswith(RESULT_FAIL):
        return "#ff6b6b"
    if r.startswith(RESULT_NO_LINK) or r.startswith(RESULT_TIMEOUT):
        return "#f0a030"
    return "#9a9aa0"                    # отправлено, ждём ответ


class ActionsWindow(QDialog):
    def __init__(self, win, query=""):
        super().__init__(None)
        self.win = win
        self.setWindowTitle("Журнал действий администратора")
        self.setModal(False)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self._rows = []
        self._sig = None
        self._brushes = {}

        self.search = QLineEdit(str(query or ""))
        self.search.setPlaceholderText("Поиск: ник, SteamID, причина, действие, результат…")
        self.search.setClearButtonEnabled(True)
        self.search.setMinimumWidth(8 * self.fontMetrics().averageCharWidth())
        self.only_srv = QCheckBox("Только этот сервер")
        self.only_srv.setToolTip("Показывать действия только на текущем сервере (профиле)")
        self.only_srv.setChecked(True)
        b_csv = icons.apply(QPushButton("💾 Экспорт CSV…"))
        b_csv.setToolTip("Сохранить записи (с учётом поиска и фильтра) в CSV для Excel")
        b_csv.clicked.connect(self.export)
        top = QHBoxLayout()
        top.addWidget(self.search, 1)
        top.addWidget(self.only_srv)
        top.addWidget(b_csv)

        self._timer = QTimer(self)                  # ввод в поиске и записи от модерации — одна перерисовка
        self._timer.setSingleShot(True)
        self._timer.setInterval(250)
        self._timer.timeout.connect(self.reload)
        self.search.textChanged.connect(lambda *_: self._timer.start())
        self.only_srv.toggled.connect(lambda *_: self.reload())

        t = self.table = QTableWidget(0, len(COLUMNS))
        t.setHorizontalHeaderLabels(list(COLUMNS))
        t.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        t.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        t.verticalHeader().setVisible(False)
        t.setWordWrap(False)
        t.setTextElideMode(Qt.TextElideMode.ElideRight)
        t.setAlternatingRowColors(True)
        t.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        h = t.horizontalHeader()
        h.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)    # ширины считаем сами, один раз за заполнение
        h.setStretchLastSection(True)
        h.setMinimumSectionSize(3 * self.fontMetrics().averageCharWidth())
        self._pad = PadDelegate(t)
        t.setItemDelegate(self._pad)
        t.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        t.customContextMenuRequested.connect(self._menu)

        self.note = QLabel()
        self.note.setWordWrap(True)
        self.note.setStyleSheet("color:#999")
        b_close = QPushButton("Закрыть")
        b_close.clicked.connect(self.close)
        bottom = QHBoxLayout()
        bottom.addWidget(self.note, 1)
        bottom.addWidget(b_close, 0, Qt.AlignmentFlag.AlignBottom)

        lay = QVBoxLayout(self)
        lay.addLayout(top)
        lay.addWidget(t, 1)
        lay.addLayout(bottom)
        fit_window(self, 1100, 540)
        self.reload()

    # --- данные ---
    def log(self):
        return self.win.action_log()

    def _profile(self):
        return (self.win.cfg.get("active_profile") or None) if self.only_srv.isChecked() else None

    def schedule_reload(self):
        self._timer.start()

    def reload(self):
        log = self.log()
        q = self.search.text()
        rows = log.query(q, self._profile(), LIMIT)
        sig = (log.version, q, self._profile(), len(rows))
        if sig == self._sig:
            return
        self._sig = sig
        self._rows = rows
        self._fill(rows)
        total = log.count(self._profile())
        where = f"сервер «{self.win.profile_name()}»" if self._profile() else "все серверы"
        if not log.ok():
            text = f"Журнал недоступен: {log.error or 'файл не открыт'}. Модерация работает, но не записывается."
        elif not rows:
            text = f"Записей нет ({where})." if not q.strip() else f"Ничего не найдено ({where})."
        else:
            shown = f"Показано {len(rows)}" + (f" из {total}" if len(rows) < total else "")
            text = (f"{shown} · {where}. Новые сверху. Подробности — в подсказке строки. Журнал ведёт программа: "
                    "действия из меню игрока и такие же команды, набранные в окне «Консоль».")
        self.note.setText(text)
        n = log.count()
        self.setWindowTitle(f"Журнал действий администратора — {n}" if n else "Журнал действий администратора")

    def _brush(self, color):
        b = self._brushes.get(color)
        if b is None:
            b = self._brushes[color] = QBrush(QColor(color))
        return b

    def _fill(self, rows):
        t = self.table
        sb = t.verticalScrollBar()
        scroll = sb.value()
        t.setUpdatesEnabled(False)
        t.blockSignals(True)
        try:
            t.setRowCount(len(rows))
            for r, d in enumerate(rows):
                vals = (fmt_time(d["ts"]), action_title(d["action"]), d["name"] or "", d["sid"] or "",
                        d["reason"] or (d["details"] if d["action"] in ("teleport", "console") else "") or "",
                        d["term"] or "", d["result"] or RESULT_SENT, d["win_user"] or "",
                        d["profile"] or d["server"] or "")
                tip = self._tip(d)
                for c, v in enumerate(vals):
                    item = t.item(r, c)
                    if item is None:
                        item = QTableWidgetItem(v)
                        t.setItem(r, c, item)
                    else:
                        item.setText(v)
                    item.setToolTip(tip)
                    if c == C_RESULT:
                        item.setForeground(self._brush(result_color(v)))
                    if c == 0:
                        item.setData(Qt.ItemDataRole.UserRole, d["id"])
            # ширина колонок по содержимому — один проход после заполнения, а не на каждую ячейку
            em = self.fontMetrics().averageCharWidth()
            t.resizeColumnsToContents()
            for c, cap in ((2, 28), (C_REASON, 40), (C_RESULT, 36), (8, 24)):
                if t.columnWidth(c) > cap * em:
                    t.setColumnWidth(c, cap * em)
        finally:
            t.blockSignals(False)
            t.setUpdatesEnabled(True)
        sb.setValue(scroll)

    @staticmethod
    def _tip(d):
        parts = [f"{action_title(d['action'])} · {fmt_time(d['ts'])}"]
        if d["name"] or d["sid"]:
            parts.append(f"Игрок: {d['name'] or '—'} ({d['sid'] or '—'})")
        for key, title in (("reason", "Причина"), ("term", "Срок"), ("details", "Подробности")):
            if d.get(key):
                parts.append(f"{title}: {d[key]}")
        parts.append(f"Результат: {d['result'] or RESULT_SENT}"
                     + (f" ({fmt_time(d['done_ts'])})" if d.get("done_ts") else ""))
        if d.get("commands"):
            parts.append("Команды:\n" + d["commands"])
        if d.get("reply"):
            rep = d["reply"] if len(d["reply"]) < 600 else d["reply"][:600] + "…"
            parts.append("Ответ сервера:\n" + rep)
        parts.append(f"Пользователь Windows: {d['win_user'] or '—'}")
        parts.append(f"Сервер: {d['profile'] or '—'} · {d['server'] or '—'}")
        return "\n".join(parts)

    # --- действия ---
    def _menu(self, pos):
        rows = sorted({i.row() for i in self.table.selectedIndexes()})
        if not rows:
            return
        m = QMenu(self)
        m.addAction("📋 Копировать", lambda: self._copy(rows))
        icons.apply_menu(m)
        m.exec(self.table.viewport().mapToGlobal(pos))
        m.deleteLater()

    def _copy(self, rows):
        lines = []
        for r in rows:
            cells = [self.table.item(r, c).text() if self.table.item(r, c) else "" for c in range(len(COLUMNS))]
            lines.append("\t".join(cells))
        QGuiApplication.clipboard().setText("\n".join(lines))

    def export(self):
        rows = self.log().query(self.search.text(), self._profile(), limit=10 ** 9)
        if not rows:
            QMessageBox.information(self, "Экспорт CSV", "Нет записей для экспорта.")
            return
        safe = "".join(ch for ch in self.win.profile_name() if ch.isalnum() or ch in " -_").strip() or "server"
        name = f"Журнал действий {safe if self._profile() else 'все серверы'} {time.strftime('%Y-%m-%d')}.csv"
        start = str(Path(self.win.cfg.get("actions_csv_dir") or Path.home()) / name)
        path, _f = QFileDialog.getSaveFileName(self, "Экспорт журнала действий", start, "CSV (*.csv)")
        if not path:
            return
        if not path.lower().endswith(".csv"):
            path += ".csv"
        try:
            n = export_csv(path, rows)
        except OSError as e:
            QMessageBox.warning(self, "Экспорт CSV", f"Не удалось сохранить файл:\n{e}")
            return
        self.win.cfg["actions_csv_dir"] = str(Path(path).parent)
        self.win.statusBar().showMessage(f"Журнал действий: сохранено {n} записей в {path}", 10000)
