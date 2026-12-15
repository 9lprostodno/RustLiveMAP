"""Rust Live Map: окна модерации — кик, бан, удаление имущества игрока."""

import html

from PySide6.QtWidgets import (
    QButtonGroup, QCheckBox, QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QLineEdit, QPushButton,
    QRadioButton, QVBoxLayout,
)

from . import icons
from .moderation import BAN_TERMS, DELETE_WORD
from .uifit import fit_window

DANGER_QSS = ("QPushButton { background: #9c2b20; border: 1px solid #c8412f; color: #ffffff; font-weight: bold; }"
              "QPushButton:hover { background: #b3352a; }"
              "QPushButton:disabled { background: #3a2a28; border-color: #4a3431; color: #8a7a78; }")


class _ModDialog(QDialog):
    """Общее: заголовок с ником, кнопки «действие / Отмена», ширина по шрифту (масштаб Windows учтён сам)."""

    def __init__(self, title, name, sid, ok_text, danger, parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.lay = QVBoxLayout(self)
        who = QLabel(f"<b>{html.escape(str(name or sid))}</b> <span style='color:#999'>· {html.escape(str(sid))}</span>")
        who.setWordWrap(True)
        self.lay.addWidget(who)
        self.buttons = QDialogButtonBox()
        self.ok = icons.apply(QPushButton(ok_text))       # цветной значок вместо эмодзи в тексте
        self.buttons.addButton(self.ok, QDialogButtonBox.ButtonRole.AcceptRole)
        self.buttons.addButton("Отмена", QDialogButtonBox.ButtonRole.RejectRole)
        self.ok.setDefault(not danger)
        self.ok.setAutoDefault(not danger)       # Enter в поле причины не должен банить/удалять
        if danger:
            self.ok.setStyleSheet(DANGER_QSS)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)

    def text_label(self, text, color=None):
        lb = QLabel(text)
        lb.setWordWrap(True)
        if color:
            lb.setStyleSheet(f"color:{color}")
        self.lay.addWidget(lb)
        return lb

    def finish(self):
        self.lay.addSpacing(6)
        self.lay.addWidget(self.buttons)
        em = self.fontMetrics().averageCharWidth()          # ширина в «символах»: масштаб Windows учтён сам
        self.setMinimumWidth(min(40 * em, 520))
        w = 52 * em
        h = self.lay.totalHeightForWidth(w)                 # высота под перенесённый текст, без пустоты
        fit_window(self, w, h if h > 0 else self.sizeHint().height())    # не шире и не выше экрана


class KickDialog(_ModDialog):
    def __init__(self, name, sid, parent=None):
        super().__init__("Кик игрока", name, sid, "🚪 Кикнуть", False, parent)
        self.text_label("Игрок будет отключён от сервера и сможет зайти снова.", "#bbb")
        self.reason = QLineEdit()
        self.reason.setPlaceholderText("Причина (её увидят все в чате)")
        self.reason.setMaxLength(120)
        self.lay.addWidget(self.reason)
        self.finish()


class BanDialog(_ModDialog):
    def __init__(self, name, sid, parent=None):
        super().__init__("Бан игрока", name, sid, "🚫 Забанить", True, parent)
        self.reason = QLineEdit()
        self.reason.setPlaceholderText("Причина (её увидят все в чате и сам игрок)")
        self.reason.setMaxLength(120)
        self.lay.addWidget(self.reason)
        row = QHBoxLayout()
        row.addWidget(QLabel("Срок:"))
        self.terms = QButtonGroup(self)
        for i, (label, _t, _l) in enumerate(BAN_TERMS):
            rb = QRadioButton(label)
            self.terms.addButton(rb, i)
            row.addWidget(rb)
        row.addStretch(1)
        self.terms.button(0).setChecked(True)
        self.lay.addLayout(row)
        self.text_label("Бан сразу сохраняется в bans.cfg сервера (server.writecfg). "
                        "Если игрок в сети, его выкинет с сервера.", "#bbb")
        self.confirm = QCheckBox("Да, забанить этого игрока")
        self.lay.addWidget(self.confirm)
        self.ok.setEnabled(False)
        self.confirm.toggled.connect(self.ok.setEnabled)
        self.finish()

    def term(self):
        """(аргумент banid, подпись для журнала)."""
        _label, t, log = BAN_TERMS[max(0, self.terms.checkedId())]
        return t, log


class DeleteDialog(_ModDialog):
    MATES_SHOWN = 8

    def __init__(self, name, sid, parent=None, teammates=None):
        super().__init__("Удаление имущества игрока", name, sid, "💣 Удалить всё", True, parent)
        self.text_label(
            "С карты будет удалено <b>всё, что поставил этот игрок</b>: постройки, двери, шкафы, ящики и печи "
            "вместе с содержимым, турели, ловушки, спальники и прочие предметы на земле.", "#ddd")
        # entity.deleteby удаляет по тому, кто поставил объект, а не по тому, чья база
        self.text_label(
            "Удаление идёт по тому, <b>кто поставил</b> объект, а не по тому, чья база. Стены, фундаменты и двери, "
            "которые игрок ставил в базе команды или помогал строить другим, тоже исчезнут — чужая база может "
            "остаться с дырами или развалиться.", "#f0a030")
        mates = dict(teammates or {})
        if mates:
            names = [html.escape(str(n or s)) for s, n in sorted(mates.items(), key=lambda kv: str(kv[1]).casefold())]
            more = len(names) - self.MATES_SHOWN
            shown = ", ".join(names[:self.MATES_SHOWN]) + (f" и ещё {more}" if more > 0 else "")
            self.text_label(f"Сейчас в команде с ним: <b>{shown}</b>. Их базы могут пострадать.", "#f0a030")
        self.text_label("Отменить это нельзя.", "#ff6b6b")
        self.text_label(f"Чтобы подтвердить, введите слово <b>{DELETE_WORD}</b>:")
        self.word = QLineEdit()
        self.word.setPlaceholderText(DELETE_WORD)
        self.lay.addWidget(self.word)
        self.ok.setEnabled(False)
        self.word.textChanged.connect(lambda t: self.ok.setEnabled(t.strip() == DELETE_WORD))
        self.finish()
