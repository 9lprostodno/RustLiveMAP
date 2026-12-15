"""Rust Live Map: окно «Графики» — карточки с мини-графиками состояния сервера за период."""

import time
from PySide6.QtCore import QPointF, QRectF, QTimer, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QButtonGroup, QDialog, QGridLayout, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from .uifit import fit_window
from .samples import NONZERO, PERIODS, axis_label, bucketize, fmt_gb, fmt_int, fmt_rate, hover_time, time_ticks, value_axis

LINE = QColor("#2f9bff")


class SparkCard(QWidget):
    """Карточка: подпись, текущее значение, сводка «мин/средн/макс», линия средних за период со шкалами и подсказкой."""

    LEFT, BOTTOM = 52, 18                           # поля под подписи осей

    def __init__(self, title, kind="int", floor_zero=True, parent=None):
        super().__init__(parent)
        self.title, self.kind, self.floor_zero = title, kind, floor_zero
        self.value, self.series, self.summary = "—", [], ""
        self.since = self.until = 0.0
        self.cap = None
        self.fmt = lambda v: f"{v:g}"               # полное значение для подсказки
        self.hover = None                           # индекс точки под курсором
        self.setMinimumSize(260, 190)
        self.setMouseTracking(True)

    def set_data(self, value, series, summary="", since=0.0, until=0.0, cap=None, fmt=None):
        self.value, self.series, self.summary = value, list(series), summary
        self.since, self.until, self.cap = since, until, cap
        if fmt:
            self.fmt = fmt
        self.update()

    # --- геометрия
    def _area(self):
        r = self.rect()
        return QRectF(self.LEFT, 92, r.width() - self.LEFT - 16, r.height() - 92 - self.BOTTOM)

    def _x(self, i, area):
        n = len(self.series)
        return area.left() + area.width() * i / max(1, n - 1)

    def _center(self, i):
        n = len(self.series)
        return self.since + (self.until - self.since) * (i + 0.5) / n

    def _idx_at(self, x):
        area = self._area()
        n = len(self.series)
        if n < 2 or area.width() <= 0:
            return None
        i = round((x - area.left()) / area.width() * (n - 1))
        i = max(0, min(n - 1, i))
        if self.series[i] is not None:
            return i
        for d in range(1, n):                       # ближайшая точка с данными
            for j in (i - d, i + d):
                if 0 <= j < n and self.series[j] is not None and abs(self._x(j, area) - x) < 24:
                    return j
        return None

    def mouseMoveEvent(self, e):
        i = self._idx_at(e.position().x()) if self._area().adjusted(-8, -8, 8, 8).contains(e.position()) else None
        if i != self.hover:
            self.hover = i
            self.update()

    def leaveEvent(self, _e):
        if self.hover is not None:
            self.hover = None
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
        p.drawText(QPointF(16, 26), self.title)
        f.setPointSizeF(17)
        f.setBold(True)
        p.setFont(f)
        p.setPen(QColor("#f2f2f4"))
        p.drawText(QPointF(16, 56), self.value)
        small = QFont(self.font())
        small.setPointSizeF(8)
        p.setFont(small)
        fm = QFontMetrics(small)
        p.setPen(QColor("#9a9aa0"))
        if self.summary:
            p.drawText(QPointF(16, 76), fm.elidedText(self.summary, Qt.TextElideMode.ElideRight, int(r.width() - 32)))
        area = self._area()
        vals = [v for v in self.series if v is not None]
        ticks, div, suf = value_axis(self.kind, vals, self.floor_zero, self.cap)
        lo, hi = ticks[0], ticks[-1]
        span = (hi - lo) or 1.0
        # горизонтальные направляющие и подписи значений слева
        for t in ticks:
            y = area.bottom() - area.height() * (t - lo) / span
            p.setPen(QPen(QColor("#2e2e31"), 1))
            p.drawLine(QPointF(area.left(), y), QPointF(area.right(), y))
            p.setPen(QColor("#8a8a90"))
            p.drawText(QRectF(2, y - 8, self.LEFT - 8, 16), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                       axis_label(t, div, suf))
        # время по горизонтали
        if self.until > self.since and len(self.series) >= 2:
            c0, c1 = self._center(0), self._center(len(self.series) - 1)
            for t, label in time_ticks(self.since, self.until):
                if c0 <= t <= c1:
                    x = area.left() + area.width() * (t - c0) / (c1 - c0)
                    p.setPen(QPen(QColor("#2a2a2d"), 1))
                    p.drawLine(QPointF(x, area.top()), QPointF(x, area.bottom()))
                    p.setPen(QColor("#8a8a90"))
                    w = fm.horizontalAdvance(label)
                    p.drawText(QPointF(min(max(x - w / 2, 2), r.width() - w - 2), r.height() - 5), label)
        if len(vals) < 2:
            return
        n = len(self.series)
        p.setPen(QPen(LINE, 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        path = None
        for i, v in enumerate(self.series):
            if v is None:
                if path is not None:
                    p.drawPath(path)
                    path = None
                continue
            pt = QPointF(self._x(i, area), area.bottom() - area.height() * (v - lo) / span)
            if path is None:
                path = QPainterPath(pt)
            else:
                path.lineTo(pt)
        if path is not None:
            p.drawPath(path)
        # подсказка под курсором
        i = self.hover
        if i is not None and 0 <= i < n and self.series[i] is not None:
            x = self._x(i, area)
            y = area.bottom() - area.height() * (self.series[i] - lo) / span
            p.setPen(QPen(QColor("#5a5a60"), 1, Qt.PenStyle.DashLine))
            p.drawLine(QPointF(x, area.top()), QPointF(x, area.bottom()))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(LINE)
            p.drawEllipse(QPointF(x, y), 3.5, 3.5)
            text = f"{hover_time(self._center(i), self.until - self.since)} — {self.fmt(self.series[i])}"
            w = fm.horizontalAdvance(text) + 12
            bx = min(max(x - w / 2, 2), r.width() - w - 2)
            box = QRectF(bx, area.top() - 2, w, 18)
            p.setBrush(QColor("#2b2b2e"))
            p.setPen(QPen(QColor("#4a4a50"), 1))
            p.drawRoundedRect(box, 5, 5)
            p.setPen(QColor("#f2f2f4"))
            p.drawText(box, Qt.AlignmentFlag.AlignCenter, text)


class ServerChartsDialog(QDialog):
    """Отдельное неблокирующее окно: онлайн, FPS, память, объекты, сеть IN/OUT. Данные — из замеров в базе."""

    # ключ, подпись, вид шкалы, начинать шкалу с нуля
    CARDS = (("online", "Онлайн", "int", True), ("fps", "FPS сервера", "int", False), ("mem", "Память", "mem", False),
             ("entities", "Сущности", "ent", False), ("net_in", "Сеть IN", "rate", True), ("net_out", "Сеть OUT", "rate", True))
    FMT = {"online": lambda v: f"{v:.0f}", "fps": lambda v: f"{v:.0f}", "mem": fmt_gb,
           "entities": fmt_int, "net_in": fmt_rate, "net_out": fmt_rate}

    def __init__(self, win):
        super().__init__(None)
        self.win = win
        self.setWindowTitle("Графики")
        fit_window(self, 1060, 560)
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
        for i, (key, title, kind, zero) in enumerate(self.CARDS):
            c = SparkCard(title, kind, zero)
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

    IDX = {"online": 1, "fps": 4, "entities": 5, "mem": 6, "net_in": 7, "net_out": 8}

    def _summary(self, key, rows):
        """«мин … · средн … · макс …» по всем замерам за период."""
        skip0 = key in NONZERO                    # 0 у FPS/памяти/сущностей — нет данных (сервер грузился)
        vs = [r[self.IDX[key]] for r in rows if r[self.IDX[key]] is not None and not (skip0 and not r[self.IDX[key]])]
        if not vs:
            return ""
        f = self.FMT[key]
        return f"мин {f(min(vs))} · средн {f(sum(vs) / len(vs))} · макс {f(max(vs))}"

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
            vals = {"online": f"{pl} / {mx}" if mx else str(pl), "fps": f"{fps:.0f}" if fps else "—",   # None: сервер грузился
                    "mem": fmt_gb(mem) if mem else "—", "entities": fmt_int(ent) if ent else "—",
                    "net_in": fmt_rate(nin), "net_out": fmt_rate(nout)}
        else:
            vals = dict.fromkeys(self.cards, "—")
        for k, c in self.cards.items():
            c.set_data(vals[k], series[k], self._summary(k, rows), since, until, None, self.FMT[k])
        self.note.setText("" if len(rows) >= 2 else
                          "Замеры пишутся раз в минуту, пока программа подключена к серверу: график заполнится "
                          "по мере накопления данных.")
