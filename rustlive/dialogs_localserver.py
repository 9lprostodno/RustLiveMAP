"""Rust Live Map: окно «Параметры запуска» локального сервера."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit,
    QMessageBox, QPlainTextEdit, QPushButton, QScrollArea, QSizePolicy, QVBoxLayout, QWidget,
)

from .serverparams import (
    EXTRA, FLAGS, MAIN, MANDATORY, NEW_DEFAULTS, auto_ports, flag_on, legacy_to_extra, parse_bat, preview, validate,
)


class _FlagNote(QLabel):
    """Описание флага рядом с галочкой: переносится по словам, щелчок по нему ставит или снимает галочку."""

    def __init__(self, text, box):
        super().__init__(text)
        self.box = box
        self.setWordWrap(True)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)   # не раздвигает окно вширь
        self.setMinimumWidth(120)

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton and self.box.isEnabled():
            self.box.toggle()
        super().mousePressEvent(e)


class LocalServerParamsDialog(QDialog):
    """Все параметры запуска RustDedicated. Заполнено — параметр попадёт в команду, пусто — его не будет.
    Порт сервера и порт запросов подставляются от RCON порта (−1 / +1), пока их не поменяли руками.
    new_server=True (мастер установки) — пустые поля получают значения нового сервера (NEW_DEFAULTS)."""

    def __init__(self, params, extra, password, parent=None, new_server=False):
        super().__init__(parent)
        self.setWindowTitle("Параметры запуска сервера")
        self.setMinimumWidth(560)
        self.setMinimumHeight(320)
        self.password = password or ""
        self.fields = {}
        params, extra = legacy_to_extra(params, extra)       # identity / IP убраны из окна — не теряем их
        if new_server:
            params = dict(params)
            for k, v in NEW_DEFAULTS.items():
                if not str(params.get(k) or "").strip():
                    params[k] = v
        self._auto = {}                                       # поле -> значение, подставленное автоматически
        form = QFormLayout()
        for key, label, kind, hint, rng in MAIN:
            form.addRow(label + ":", self._edit(key, kind, hint, rng, params))
        box_main = QGroupBox("Основные")
        box_main.setLayout(form)

        form2 = QFormLayout()
        for key, label, kind, hint, rng in EXTRA:
            form2.addRow(label + ":", self._edit(key, kind, hint, rng, params))
        box_extra = QGroupBox("Дополнительные")
        box_extra.setLayout(form2)

        self.flags = {}
        fl = QVBoxLayout()
        for key, text, tip in FLAGS:
            # флаг — галочкой, описание — переносимой строкой рядом: длинное описание (-autoupdate) больше не
            # уходит за правый край окна
            cb = QCheckBox(text)
            cb.setChecked(flag_on(params, key))
            desc = _FlagNote(f"— {tip}", cb)
            if key in MANDATORY:
                cb.setEnabled(False)
                cb.setToolTip("Обязательный параметр: отключить нельзя")
                desc.setToolTip(cb.toolTip())
            cb.toggled.connect(self.refresh)
            self.flags[key] = cb
            row = QHBoxLayout()
            row.setSpacing(6)
            row.addWidget(cb, 0, Qt.AlignmentFlag.AlignTop)
            row.addWidget(desc, 1)
            fl.addLayout(row)
        pw = QLabel("+rcon.password — берётся из поля «RCON пароль» в настройках (хранится зашифрованным)")
        pw.setWordWrap(True)
        pw.setStyleSheet("color:#9a9aa0")
        fl.addWidget(pw)
        box_flags = QGroupBox("Флаги запуска")
        box_flags.setLayout(fl)

        self.extra = QLineEdit(extra or "")
        self.extra.setPlaceholderText('любые другие аргументы, например: +server.saveinterval 300 -nographics')
        self.extra.textChanged.connect(self.refresh)

        self.prev = QPlainTextEdit()
        self.prev.setReadOnly(True)
        self.prev.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)   # команда видна целиком, без прокрутки вбок
        self.prev.setMaximumHeight(110)
        self.prev.setStyleSheet("font-family:Consolas,monospace")
        self.err = QLabel("")
        self.err.setWordWrap(True)
        self.err.setStyleSheet("color:#f0c040")

        b_imp = QPushButton("Импорт из RUN.bat…")
        b_imp.setToolTip("Разово заполняет поля из строки запуска в вашем .bat. Сам файл программа не использует.")
        b_imp.clicked.connect(self.import_bat)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.try_accept)
        bb.rejected.connect(self.reject)
        row = QHBoxLayout()
        row.addWidget(b_imp)
        row.addStretch(1)
        row.addWidget(bb)

        body = QWidget()                       # содержимое прокручивается, кнопки внизу всегда видны
        bl = QVBoxLayout(body)
        bl.setContentsMargins(0, 0, 8, 0)
        bl.addWidget(box_main)
        bl.addWidget(box_extra)
        bl.addWidget(box_flags)
        bl.addWidget(QLabel("Прочие аргументы:"))
        bl.addWidget(self.extra)
        bl.addWidget(QLabel("Итоговая команда (пароль скрыт):"))
        bl.addWidget(self.prev)
        bl.addWidget(self.err)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setWidget(body)
        lay = QVBoxLayout(self)
        lay.addWidget(scroll, 1)
        lay.addLayout(row)
        scr = self.screen().availableGeometry() if self.screen() else None
        h = min(780, int(scr.height() * 0.85)) if scr else 700
        self.resize(680, h)
        rc = self.fields["rcon.port"]
        ap = auto_ports(rc.text())
        if ap:                                    # что уже совпадает с RCON ±1 — считаем подставленным, оно следует за RCON
            for k, v in zip(("server.port", "server.queryport"), ap, strict=True):
                if self.fields[k].text().strip() == v:
                    self._auto[k] = v
        if new_server:
            self.on_rcon_port()                   # новый сервер: пустые порты сразу от RCON
        rc.textEdited.connect(self.on_rcon_port)
        self.refresh()

    def on_rcon_port(self, *_):
        """Порт сервера = RCON − 1, порт запросов = RCON + 1. Поле, изменённое руками, не трогаем."""
        ap = auto_ports(self.fields["rcon.port"].text())
        if not ap:
            return
        for k, v in zip(("server.port", "server.queryport"), ap, strict=True):
            e = self.fields[k]
            cur = e.text().strip()
            if not cur or cur == self._auto.get(k):
                e.setText(v)
                self._auto[k] = v

    def _edit(self, key, kind, hint, rng, params):
        e = QLineEdit(str(params.get(key, "") or ""))
        e.setPlaceholderText(hint if hint.startswith("не ") else ("по умолчанию: " + hint) if hint else "не задавать")
        if rng:
            e.setToolTip(f"от {rng[0]} до {rng[1]}")
        e.textChanged.connect(self.refresh)
        self.fields[key] = e
        return e

    def values(self):
        p = {k: e.text().strip() for k, e in self.fields.items() if e.text().strip()}
        for k, cb in self.flags.items():
            p[k] = "1" if cb.isChecked() else "0"
        return p, self.extra.text().strip()

    def refresh(self, *_):
        p, extra = self.values()
        self.prev.setPlainText(preview(p, self.password or "x", "serverlogs\\output-….txt", extra))
        errs = validate(p, self.password, extra)
        self.err.setText("• " + "\n• ".join(errs) if errs else "")

    def import_bat(self):
        f, _ = QFileDialog.getOpenFileName(self, "Файл запуска сервера", "", "Командные файлы (*.bat *.cmd);;Все файлы (*)")
        if not f:
            return
        try:
            with open(f, "rb") as fh:
                raw = fh.read()
            try:
                text = raw.decode("utf-8-sig")
            except UnicodeDecodeError:
                text = raw.decode("cp1251", "replace")
        except OSError as e:
            QMessageBox.warning(self, "Импорт", f"Не удалось прочитать файл:\n{e}")
            return
        params, pw, extra, warns = parse_bat(text)
        params, extra = legacy_to_extra(params, extra)     # identity / IP из .bat -> в «прочие аргументы»
        if not params and not extra and not pw:
            QMessageBox.warning(self, "Импорт", "\n".join(warns) or "Параметры не найдены")
            return
        for k, e in self.fields.items():
            e.setText(str(params.get(k, "")))
        for fk in ("rcon.web", "-autoupdate"):
            if fk in params:
                self.flags[fk].setChecked(params[fk] == "1")
        self.extra.setText(extra)
        if pw and not self.password:
            self.password = pw
        msg = "Параметры из файла перенесены."
        if pw:
            msg += ("\n\nВ файле найден RCON-пароль. Он не сохранён здесь: впишите его в поле «RCON пароль» "
                    "в настройках." if pw != self.password else "\n\nRCON-пароль совпадает с указанным в настройках.")
        if warns:
            msg += "\n\n" + "\n".join("• " + w for w in warns)
        QMessageBox.information(self, "Импорт", msg)
        self.refresh()

    def try_accept(self):
        p, extra = self.values()
        errs = validate(p, self.password, extra)
        if errs and QMessageBox.question(
                self, "Параметры запуска", "Есть замечания:\n\n• " + "\n• ".join(errs) +
                "\n\nСохранить всё равно? Запустить сервер можно будет, только когда они исправлены.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        self.accept()
