"""Rust Live Map: окно «Новости сервера» и настройка слов-триггеров (см. news.py)."""

import time
from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QColor, QGuiApplication
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QDialog, QDialogButtonBox, QHBoxLayout, QHeaderView, QLabel, QMenu, QMessageBox,
    QPlainTextEdit, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout,
)

from . import icons
from .config import save_config
from .news import CHAT_KINDS, DEFAULT_WORDS, KIND_ORDER, KINDS, compile_words, describe, words_from_cfg
from .uifit import PadDelegate, fit_window

KIND_COLORS = {"report": "#ff8a65", "feedback": "#c9a0ff", "anticheat": "#ff6b6b",
               "cheat": "#f0c040", "admin": "#64b5f6", "server": "#9ccc65"}
WORD_TITLES = {"cheat": "Читы", "admin": "Зовут админа", "server": "Жалобы на сервер"}


class NewsWordsDialog(QDialog):
    """Слова-триггеры для чата: по группе на строку ввода, через запятую. «слово*» — с любым окончанием."""

    def __init__(self, cfg, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        self.setWindowTitle("Слова-триггеры для «Новостей»")
        fit_window(self, 640, 460)
        lay = QVBoxLayout(self)
        note = QLabel("Сообщение игрока в чате попадает в «Новости», если в нём есть слово из списка. Слова — через "
                      "запятую. «слово*» — слово с любым окончанием (админ* — админ, админа, админы…), без звёздочки — "
                      "только слово целиком. Регистр и ё/е не важны. Пустой список выключает группу.")
        note.setWordWrap(True)
        note.setStyleSheet("color:#9a9aa0")
        lay.addWidget(note)
        words = words_from_cfg(cfg)
        self.edits = {}
        for kind in CHAT_KINDS:
            lab = QLabel(f"{KINDS[kind][1]}:")
            lab.setStyleSheet(f"color:{KIND_COLORS[kind]}; font-weight:bold")
            ed = QPlainTextEdit(", ".join(words[kind]))
            ed.setTabChangesFocus(True)
            ed.setMinimumHeight(56)
            lay.addWidget(lab)
            lay.addWidget(ed, 1)
            self.edits[kind] = ed
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        b_def = bb.addButton("По умолчанию", QDialogButtonBox.ButtonRole.ResetRole)
        b_def.clicked.connect(self.defaults)
        bb.accepted.connect(self.save)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def defaults(self):
        for kind, ed in self.edits.items():
            ed.setPlainText(", ".join(DEFAULT_WORDS[kind]))

    @staticmethod
    def _parse(text):
        out = []
        for w in text.replace("\n", ",").replace(";", ",").split(","):
            w = " ".join(w.split())
            if w and w not in out:
                out.append(w)
        return out

    def save(self):
        self.cfg["news_words"] = {kind: self._parse(ed.toPlainText()) for kind, ed in self.edits.items()}
        save_config(self.cfg)
        self.accept()


class NewsWindow(QDialog):
    """Лента «Новости сервера»: новые сверху, непрочитанные — жирным."""

    def __init__(self, win):
        super().__init__(None)
        self.win = win
        self.setWindowTitle("Новости сервера")
        self.setModal(False)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        fit_window(self, 900, 480)

        self.kind_cb = QComboBox()
        self.kind_cb.addItem("Все события", "")
        for k in KIND_ORDER:
            self.kind_cb.addItem(icons.icon(KINDS[k][0]), KINDS[k][1], k)
        self.kind_cb.currentIndexChanged.connect(lambda *_: self.refresh())
        b_words = QPushButton("Слова-триггеры…")
        b_words.setToolTip("Какие слова в чате игроков попадают в «Новости»")
        b_words.clicked.connect(self.edit_words)
        b_clear = icons.apply(QPushButton("🗑 Очистить"))
        b_clear.setToolTip("Удалить все новости этого сервера")
        b_clear.clicked.connect(self.clear)
        top = QHBoxLayout()
        top.addWidget(QLabel("Показать:"))
        top.addWidget(self.kind_cb, 1)
        top.addStretch(2)
        top.addWidget(b_words)
        top.addWidget(b_clear)

        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Время", "Событие", "Кто", "Что"])
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.verticalHeader().setVisible(False)
        self.table.setWordWrap(False)
        self.table.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.table.setAlternatingRowColors(True)
        h = self.table.horizontalHeader()
        for c in range(3):
            h.setSectionResizeMode(c, QHeaderView.ResizeMode.ResizeToContents)
        h.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self._pad = PadDelegate(self.table)
        for c in range(3):
            self.table.setItemDelegateForColumn(c, self._pad)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._menu)

        self.note = QLabel("Репорты и отзывы F7, кики и баны (античит) сервер присылает сам — ванильный RCON, плагины "
                           "не нужны. Сообщения игроков в чате попадают сюда по словам-триггерам. Полный текст — "
                           "в подсказке строки.")
        self.note.setWordWrap(True)
        self.note.setStyleSheet("color:#999")
        b_close = QPushButton("Закрыть")
        b_close.clicked.connect(self.close)
        bottom = QHBoxLayout()
        bottom.addWidget(self.note, 1)
        bottom.addWidget(b_close, 0, Qt.AlignmentFlag.AlignBottom)

        lay = QVBoxLayout(self)
        lay.addLayout(top)
        lay.addWidget(self.table, 1)
        lay.addLayout(bottom)
        self.refresh()

    # --- данные ---
    def store(self):
        return self.win.news_store

    def refresh(self):
        st = self.store()
        want = self.kind_cb.currentData() or ""
        rows = [it for it in reversed(st.items) if not want or it.get("kind") == want]
        t = self.table
        t.setUpdatesEnabled(False)
        t.setRowCount(len(rows))
        for r, it in enumerate(rows):
            kind = it.get("kind", "")
            emoji, title = KINDS.get(kind, ("", kind))
            who, text = describe(it)
            new = st.is_new(it)
            when = QTableWidgetItem(time.strftime("%d.%m %H:%M:%S", time.localtime(float(it["t"]))))
            ev = QTableWidgetItem(icons.icon(emoji), title)
            ev.setForeground(QBrush(QColor(KIND_COLORS.get(kind, "#cccccc"))))
            w = QTableWidgetItem(who)
            tx = QTableWidgetItem(text)
            head = [f"{title} · {when.text()}"]
            if who:
                head.append(f"Кто: {who}" + (f" ({it['sid']})" if it.get("sid") and it["sid"] != "0" else ""))
            if it.get("target"):
                head.append(f"На кого: {it['target']}" + (f" ({it['tid']})" if it.get("tid") else ""))
            if it.get("word"):
                head.append(f"Слово: {it['word']}")
            tip = "\n".join(head) + ("\n\n" + text if text else "")
            for c, item in enumerate((when, ev, w, tx)):
                if new:
                    f = item.font()
                    f.setBold(True)
                    item.setFont(f)
                item.setToolTip(tip)
                t.setItem(r, c, item)
        t.setUpdatesEnabled(True)
        n = len(st.items)
        self.setWindowTitle(f"Новости сервера — {n}" if n else "Новости сервера — пока пусто")
        if self.isActiveWindow():
            self.win.news_mark_read()

    def changeEvent(self, e):
        super().changeEvent(e)
        if e.type() == e.Type.ActivationChange and self.isActiveWindow():
            self.win.news_mark_read()

    # --- действия ---
    def _menu(self, pos):
        rows = sorted({i.row() for i in self.table.selectedIndexes()})
        if not rows:
            return
        m = QMenu(self)
        m.addAction("📋 Копировать", lambda: self._copy(rows))
        icons.apply_menu(m)
        m.exec(self.table.viewport().mapToGlobal(pos))

    def _copy(self, rows):
        lines = []
        for r in rows:
            cells = [self.table.item(r, c).text() if self.table.item(r, c) else "" for c in range(4)]
            lines.append("\t".join(cells))
        QGuiApplication.clipboard().setText("\n".join(lines))

    def edit_words(self):
        d = NewsWordsDialog(self.win.cfg, self)
        if d.exec() == QDialog.DialogCode.Accepted:
            self.win.news_rx = compile_words(words_from_cfg(self.win.cfg))

    def clear(self):
        if not self.store().items:
            return
        ok = QMessageBox.question(self, "Очистить новости",
                                  "Удалить все новости этого сервера? Статистику и чат это не затрагивает.")
        if ok == QMessageBox.StandardButton.Yes:
            self.store().clear()
            self.win.update_news_action()
            self.refresh()
