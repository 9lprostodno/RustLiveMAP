"""Rust Live Map: окно «Установка сервера» — steamcmd скачивает и ставит Rust Dedicated Server."""

import time
from pathlib import Path
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (
    QDialog, QFileDialog, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QProgressBar, QPushButton,
    QCheckBox, QVBoxLayout,
)

from . import icons
from . import steamsetup as SS
from .workers import SteamWorker


class InstallServerDialog(QDialog):
    """Ставит в выбранную папку: steam/ (steamcmd) и rustds/ (сервер). После успеха .installed_dir и .steamcmd заполнены."""

    def __init__(self, default_root, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Установка сервера Rust")
        self.setMinimumWidth(640)
        self.installed_dir = None
        self.steamcmd = None
        self.worker = None
        self.root = QLineEdit(str(default_root))
        b = QPushButton("Обзор…")
        b.clicked.connect(self._browse)
        row = QHBoxLayout()
        row.addWidget(self.root, 1)
        row.addWidget(b)
        self.validate = QCheckBox("Проверять файлы после установки (validate, дольше)")
        self.validate.setChecked(True)
        note = QLabel("Будет скачан steamcmd с сайта Valve и анонимно установлен Rust Dedicated Server (около 6 ГБ).\n"
                      "Внутри папки создаются «steam» (steamcmd) и «rustds» (файлы сервера).")
        note.setWordWrap(True)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.stat = QLabel("")
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(2000)
        self.log.setStyleSheet("font-family:Consolas,monospace")
        self.go = QPushButton("Установить")
        self.go.clicked.connect(self.start)
        self.cancel = QPushButton("Закрыть")
        self.cancel.clicked.connect(self.on_cancel)
        btns = QHBoxLayout()
        btns.addStretch(1)
        btns.addWidget(self.go)
        btns.addWidget(self.cancel)
        lay = QVBoxLayout(self)
        lay.addWidget(note)
        lay.addWidget(QLabel("Папка установки:"))
        lay.addLayout(row)
        lay.addWidget(self.validate)
        lay.addWidget(self.bar)
        lay.addWidget(self.stat)
        lay.addWidget(self.log, 1)
        lay.addLayout(btns)

    def _browse(self):
        f = QFileDialog.getExistingDirectory(self, "Папка установки", self.root.text())
        if f:
            self.root.setText(f)

    def _say(self, text):
        self.log.appendPlainText(text)

    def start(self):
        root = Path(self.root.text().strip())
        warns = SS.check_target(root)
        if warns and QMessageBox.question(
                self, "Установка сервера", "Замечания:\n\n• " + "\n• ".join(warns) + "\n\nПродолжить?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        steam_dir, srv_dir = root / "steam", root / "rustds"
        try:
            steam_dir.mkdir(parents=True, exist_ok=True)
            srv_dir.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            QMessageBox.warning(self, "Установка сервера", f"Не удалось создать папки:\n{e}")
            return
        exe = SS.steamcmd_exe(steam_dir)
        steps = []
        if not exe.exists():
            steps.append({"kind": "download", "dest": str(steam_dir)})
        steps.append({"kind": "cmd", "cmd": SS.cmd_selfupdate(exe), "cwd": str(steam_dir),
                      "title": "Первый запуск steamcmd: он обновляет сам себя…", "check": False})
        steps.append({"kind": "cmd", "cmd": SS.cmd_app_update(exe, srv_dir, self.validate.isChecked()), "cwd": str(steam_dir),
                      "title": "Установка Rust Dedicated Server (это займёт время)…", "check": True})
        self._target = (srv_dir, exe)
        self.go.setEnabled(False)
        self.root.setEnabled(False)
        self.cancel.setText("Отмена")
        self.bar.setRange(0, 0)                      # бегущая полоса: процент steamcmd не сообщает
        self._t_start, self._pct_txt, self._frame = time.time(), "", 0
        self._tick_timer = QTimer(self)               # «процесс идёт»: бегущая полоса и счётчик времени
        self._tick_timer.timeout.connect(self._tick)
        self._tick_timer.start(500)
        self._tick()
        self.worker = SteamWorker(steps)
        self.worker.line.connect(self._say)
        self.worker.progress.connect(self.on_progress)
        self.worker.done.connect(self.on_done)
        self.worker.start()

    def on_progress(self, p):
        if not p.get("approx"):                      # настоящий процент steamcmd, если он всё же пришёл
            self._pct_txt = SS.progress_text(p)

    def _tick(self):
        self._frame += 1
        dots = "." * (self._frame % 4)
        took = SS.fmt_elapsed(time.time() - self._t_start)
        extra = f"\n{self._pct_txt}" if self._pct_txt else ""
        dots = dots.ljust(3, "\u00a0")      # неразрывные пробелы: в разметке обычные схлопнутся и текст запрыгает
        self.stat.setText(icons.rich(f"⏳ Идёт установка{dots} прошло {took}. Не закрывайте окно — это может занять "
                                     f"несколько минут.{extra}", font=self.stat.font(), escape=True))

    def on_done(self, ok, text):
        self.worker = None
        if getattr(self, "_tick_timer", None):
            self._tick_timer.stop()
        self.cancel.setText("Закрыть")
        if ok:
            self.installed_dir, self.steamcmd = self._target
            self.bar.setRange(0, 1000)
            self.bar.setValue(1000)
            took = SS.fmt_elapsed(time.time() - getattr(self, "_t_start", time.time()))
            self.stat.setText(f"✓ Установлено за {took}: {self.installed_dir}")
            self._say("Готово. Закройте окно: папка сервера подставится в настройки.")
            QMessageBox.information(self, "Установка сервера", f"Сервер установлен:\n{self.installed_dir}")
        else:
            self.bar.setRange(0, 1000)
            self.bar.setValue(0)
            self.stat.setText("✗ " + text)
            self._say("ОШИБКА: " + text)
            self.go.setEnabled(True)
            self.root.setEnabled(True)

    def on_cancel(self):
        if self.worker is not None:
            self.worker.stop()
            self._tick_timer.stop()
            self.stat.setText("Отмена…")
            return
        self.accept() if self.installed_dir else self.reject()

    def closeEvent(self, e):
        if self.worker is not None:
            self.worker.stop()
            self.worker.wait(5000)
        super().closeEvent(e)
