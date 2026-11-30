"""Rust Live Map: окно «Графики» — карточки с мини-графиками состояния сервера за период."""

import time
from PySide6.QtCore import QPointF, QRectF, QTimer, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QButtonGroup, QDialog, QGridLayout, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from .samples import PERIODS, bucketize, fmt_gb, fmt_int, fmt_rate

LINE = QColor("#2f9bff")


class SparkCard(QWidget):
    """Карточка: подпись, крупное текущее значение и линия средних значений за период."""

    def __init__(self, title, parent=None):
        super().__init__(parent)
        self.title, self.value, self.series = title, "—", []
        self.setMinimumSize(260, 150)

    def set_data(self, value, series):
        self.value, self.series = value, list(series)
        self.update()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#1f1f21"))
        p.drawRoundedRect(r, 12, 12)
        f = QFont(self.font())
        f.setPointSizeF(9)
        p.setFont(f)
        p.setPen(QColor("#9a9aa0"))
        p.drawText(QPointF(16, 28), self.title)
        f.setPointSizeF(17)
        f.setBold(True)
        p.setFont(f)
        p.setPen(QColor("#f2f2f4"))
        p.drawText(QPointF(16, 62), self.value)
        # область графика
        area = QRectF(16, 78, r.width() - 32, r.height() - 78 - 16)
        p.setPen(QPen(QColor("#2e2e31"), 1))
        for k in (0.0, 0.5, 1.0):                                   # направляющие
            y = area.top() + area.height() * k
            p.drawLine(QPointF(area.left(), y), QPointF(area.right(), y))
        vals = [v for v in self.series if v is not None]
        if len(vals) < 2:
            return
        lo, hi = min(vals), max(vals)
        if hi - lo < 1e-9:
            lo, hi = lo - 1, hi + 1
        pad = (hi - lo) * 0.12
        lo, hi = lo - pad, hi + pad
        n = len(self.series)
        p.setPen(QPen(LINE, 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        path = None
        for i, v in enumerate(self.series):
            if v is None:
                if path is not None:
                    p.drawPath(path)
                    path = None
                continue
            pt = QPointF(area.left() + area.width() * i / max(1, n - 1),
                         area.bottom() - area.height() * (v - lo) / (hi - lo))
            if path is None:
                path = QPainterPath(pt)
            else:
                path.lineTo(pt)
        if path is not None:
            p.drawPath(path)


class ServerChartsDialog(QDialog):
    """Отдельное неблокирующее окно: онлайн, FPS, память, объекты, сеть IN/OUT. Данные — из замеров в базе."""

    CARDS = (("online", "Онлайн"), ("fps", "FPS сервера"), ("mem", "Память"),
             ("entities", "Сущности"), ("net_in", "Сеть IN"), ("net_out", "Сеть OUT"))

    def __init__(self, win):
        super().__init__(None)
        self.win = win
        self.setWindowTitle("Графики")
        self.resize(1000, 460)
        self.setModal(False)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self.period = win.cfg.get("charts_period") if win.cfg.get("charts_period") in PERIODS else "6h"

        self.head = QLabel()
        self.head.setStyleSheet("color:#9a9aa0")
        self.note = QLabel("")
        self.note.setStyleSheet("color:#9a9aa0")
        self.note.setWordWrap(True)
        bar = QHBoxLayout()
        bar.addWidget(self.head)
        bar.addStretch(1)
        self.group = QButtonGroup(self)
        self.btns = {}
        for key, (label, _s, _n) in PERIODS.items():
            b = QPushButton(label)
            b.setCheckable(True)
            b.setFlat(True)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setStyleSheet("QPushButton{border:none;padding:8px 14px;border-radius:8px;color:#e6e6e8;font-weight:bold}"
                            "QPushButton:checked{background:#12334f;color:#2f9bff}")
            b.clicked.connect(lambda _c=False, k=key: self.set_period(k))
            self.group.addButton(b)
            self.btns[key] = b
            bar.addWidget(b)
        self.btns[self.period].setChecked(True)

        grid = QGridLayout()
        grid.setSpacing(12)
        self.cards = {}
        for i, (key, title) in enumerate(self.CARDS):
            c = SparkCard(title)
            self.cards[key] = c
            grid.addWidget(c, i // 3, i % 3)
        lay = QVBoxLayout(self)
        lay.addLayout(bar)
        lay.addLayout(grid, 1)
        lay.addWidget(self.note)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(10000)
        self.refresh()

    def set_period(self, key):
        self.period = key
        self.win.cfg["charts_period"] = key
        self.win.save_tasks()                      # то же сохранение настроек
        self.refresh()

    def refresh(self):
        _label, secs, n = PERIODS[self.period]
        until = time.time()
        since = until - secs
        rows = self.win.log_store.samples(since, until)
        name = self.win.profile_cb.currentText() or "Сервер"
        self.head.setText(f"{name} · Средние за период")
        series = {k: bucketize(rows, f, since, until, n) for k, f in
                  (("online", "players"), ("fps", "fps"), ("mem", "mem"), ("entities", "entities"),
                   ("net_in", "net_in"), ("net_out", "net_out"))}
        last = rows[-1] if rows else None
        if last:
            _ts, pl, mx, _q, fps, ent, mem, nin, nout = last
            vals = {"online": f"{pl} / {mx}" if mx else str(pl), "fps": f"{fps:.0f}", "mem": fmt_gb(mem),
                    "entities": fmt_int(ent), "net_in": fmt_rate(nin), "net_out": fmt_rate(nout)}
        else:
            vals = {k: "—" for k in self.cards}
        for k, c in self.cards.items():
            c.set_data(vals[k], series[k])
        self.note.setText("" if len(rows) >= 2 else
                          "Замеры пишутся раз в минуту, пока программа подключена к серверу: график заполнится "
                          "по мере накопления данных.")
