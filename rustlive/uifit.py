"""Rust Live Map: окна под размер экрана — разрешение, масштаб Windows (125–200 %), второй монитор.

Размеры в коде заданы «как на большом мониторе» (например 1060×560). На ноутбуке 1366×768 с масштабом 125 %
логический экран всего ≈1093×574, и такие окна вылезают за край вместе с кнопками. Здесь — помощники, которые
урезают размер до видимой части экрана и возвращают окно на экран, если монитор отключили."""

from PySide6.QtCore import QEvent, QObject, QPoint, QRect, QSize, Qt
from PySide6.QtGui import QFontMetrics, QGuiApplication, QPainter
from PySide6.QtWidgets import QComboBox, QLabel, QScrollArea, QSizePolicy, QStyledItemDelegate

from . import icons

SCREEN_SHARE = 0.92        # окно по умолчанию занимает не больше этой доли видимой части экрана
FRAME_H = 40               # заголовок и рамка окна Windows (их нет в размерах виджета)


def screen_of(widget=None):
    """Экран окна (или родителя), иначе — основной."""
    scr = None
    try:
        if widget is not None:
            w = widget.window() if hasattr(widget, "window") else widget
            scr = w.screen()
    except (RuntimeError, AttributeError):
        scr = None
    return scr or QGuiApplication.primaryScreen()


def avail_rect(widget=None):
    """Видимая часть экрана (без панели задач) в логических пикселях."""
    scr = screen_of(widget)
    return scr.availableGeometry() if scr is not None else QRect(0, 0, 1280, 720)


def capped_size(widget, w, h, share=SCREEN_SHARE):
    """Желаемый размер окна, урезанный до доли экрана, но не меньше минимального размера окна."""
    a = avail_rect(widget)
    mw, mh = int(a.width() * share), int(a.height() * share) - FRAME_H
    mins = widget.minimumSizeHint().expandedTo(widget.minimumSize())
    return QSize(max(min(int(w), mw), min(mins.width(), a.width())),
                 max(min(int(h), mh), min(mins.height(), a.height() - FRAME_H)))


def fit_window(widget, w, h, share=SCREEN_SHARE):
    """resize(w, h), но не больше экрана, на котором окно откроется (экран родителя)."""
    try:
        size = capped_size(widget, w, h, share)
    except (TypeError, ValueError, AttributeError):     # сведений об экране нет — как раньше, без ограничения
        widget.resize(w, h)
        return
    widget.resize(size)


class PadDelegate(QStyledItemDelegate):
    """Ячейки таблицы с запасом по ширине: колонка «по содержимому» не упирается текстом в соседнюю.
    Запас — от высоты шрифта, поэтому растёт вместе с масштабом Windows."""

    def sizeHint(self, option, index):
        s = super().sizeHint(option, index)
        return QSize(s.width() + max(10, option.fontMetrics.height()), s.height())


class StickToBottom(QObject):
    """Лента (игровой чат) остаётся у последних сообщений, когда меняется её ширина: текст переносится заново,
    высота документа меняется, а положение прокрутки — нет, и после сжатия окна лента уезжала к старым
    сообщениям. Если пользователь сам листал вверх — положение не трогаем."""

    def __init__(self, view):
        super().__init__(view)
        self.sb = view.verticalScrollBar()
        self.stick = True
        self.sb.valueChanged.connect(self._on_value)
        self.sb.rangeChanged.connect(self._on_range)

    def _on_value(self, v):
        self.stick = v >= self.sb.maximum() - 4

    def _on_range(self, _lo, hi):
        if self.stick and self.sb.value() != hi:
            self.sb.setValue(hi)


def keep_on_screen(widget):
    """Окно (вместе с заголовком) целиком на одном из экранов: монитор отключили, окно выросло за край и т. п.
    Развёрнутое и полноэкранное окно не трогаем: их рамка в Windows намеренно выходит за край экрана."""
    if widget.isMaximized() or widget.isFullScreen():
        return
    fg = widget.frameGeometry()
    screens = QGuiApplication.screens()
    if not screens:
        return
    best = max(screens, key=lambda s: _overlap(s.availableGeometry(), fg))
    if _overlap(best.availableGeometry(), fg) <= 0:
        best = screen_of(widget.parentWidget()) if widget.parentWidget() is not None else QGuiApplication.primaryScreen()
    a = best.availableGeometry()
    fw, fh = min(fg.width(), a.width()), min(fg.height(), a.height())
    if fw < fg.width() or fh < fg.height():                         # не помещается — ужать
        dw, dh = fg.width() - widget.width(), fg.height() - widget.height()
        widget.resize(max(1, fw - dw), max(1, fh - dh))
    x = min(max(fg.x(), a.left()), a.right() + 1 - fw)
    y = min(max(fg.y(), a.top()), a.bottom() + 1 - fh)               # заголовок окна никогда не уходит вверх за край
    if (x, y) != (fg.x(), fg.y()):
        widget.move(QPoint(x, y))


def center_on(widget, ref=None):
    """Поставить окно по центру родителя (или экрана) и не дать ему вылезти за край."""
    a = avail_rect(ref if ref is not None else widget)
    r = ref.frameGeometry() if ref is not None and ref.isVisible() else a
    fg = widget.frameGeometry()
    widget.move(r.center() - QPoint(fg.width() // 2, fg.height() // 2))
    keep_on_screen(widget)


def _overlap(a, b):
    r = a.intersected(b)
    return r.width() * r.height() if r.isValid() else 0


class FitScrollArea(QScrollArea):
    """Прокрутка «по необходимости»: просит у окна места по содержимому, но не больше экрана.
    На большом мониторе окно выглядит как раньше (без полос), на маленьком — содержимое листается, а кнопки
    ОК / Отмена под ним остаются видны."""

    def __init__(self, body, reserve=110, parent=None):
        super().__init__(parent)
        self.setWidget(body)
        self.setWidgetResizable(True)
        self.setFrameShape(QScrollArea.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._reserve = reserve             # место под кнопки диалога и рамку окна
        body.installEventFilter(self)

    def eventFilter(self, obj, ev):
        if obj is self.widget() and ev.type() == QEvent.Type.LayoutRequest:
            self.updateGeometry()           # содержимое выросло/уменьшилось — окно должно узнать новый размер
        return False

    def _bar_w(self):
        return self.verticalScrollBar().sizeHint().width()

    def sizeHint(self):
        body = self.widget()
        if body is None:
            return super().sizeHint()
        hint = body.sizeHint()
        maxh = max(160, avail_rect(self).height() - FRAME_H - self._reserve)
        if hint.height() <= maxh:
            return hint
        return QSize(hint.width() + self._bar_w(), maxh)

    def minimumSizeHint(self):
        body = self.widget()
        mw = body.minimumSizeHint().width() if body is not None else 0
        return QSize(mw + self._bar_w(), 120)


class ElideLabel(QLabel):
    """Надпись, которая не растягивает окно: длинный текст обрезается многоточием, целиком — в подсказке.
    Обычный QLabel без переноса требует ширину всего текста, и окно (или строка статуса) не может стать уже.
    Эмодзи в начале текста («⏳ …») рисуется цветным значком слева, высотой со строку (icons.py)."""

    def __init__(self, text="", parent=None, elide=Qt.TextElideMode.ElideRight):
        QLabel.__init__(self, parent)
        self._full = ""
        self._shown = ""                    # текст без значка
        self._icon_key = None
        self._elide = elide
        self._own_tip = False
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setMinimumWidth(40)
        self.setText(text)

    def setText(self, text):
        self._full = str(text or "")
        key, self._shown = self._split(self._full)
        if key != self._icon_key:
            self._icon_key = key
            self.setContentsMargins(icons.text_px(self.font()) + 4 if key else 0, 0, 0, 0)
            self.update()
        self._refresh()
        self.updateGeometry()

    def _split(self, text):
        """(значок, текст без него) — что рисовать."""
        return icons.split(text)

    def text(self):
        return self._full

    def paintEvent(self, e):
        QLabel.paintEvent(self, e)
        if self._icon_key:
            s = icons.text_px(self.font())
            p = QPainter(self)
            icons.icon(self._icon_key).paint(p, 0, (self.height() - s) // 2, s, s)
            p.end()

    def setToolTip(self, tip):
        self._own_tip = bool(tip)
        QLabel.setToolTip(self, tip)

    def sizeHint(self):
        fm = QFontMetrics(self.font())
        m = self.contentsMargins()
        return QSize(fm.horizontalAdvance(self._shown) + m.left() + m.right() + 4,
                     max(fm.height(), QLabel.sizeHint(self).height()))

    def minimumSizeHint(self):
        return QSize(40, QLabel.minimumSizeHint(self).height())

    def resizeEvent(self, e):
        QLabel.resizeEvent(self, e)
        self._refresh()

    def _refresh(self):
        fm = QFontMetrics(self.font())
        m = self.contentsMargins()
        shown = fm.elidedText(self._shown, self._elide, max(0, self.width() - m.left() - m.right() - 2))
        if shown != QLabel.text(self):
            QLabel.setText(self, shown)
        if not self._own_tip:               # своя подсказка у надписи важнее; иначе подсказка — полный текст
            QLabel.setToolTip(self, self._shown if shown != self._shown else "")


class AlertLabel(ElideLabel):
    """Надпись в строке состояния, которая видна только с предупреждением или ошибкой («⚠ …», «Не удалось …»).
    Обычные сообщения («Карта: имя файла», «Рисую карту…») пользователю не нужны, но текст хранится:
    его читает и дополняет остальной код."""

    def setText(self, text):
        ElideLabel.setText(self, text)
        t = self.text()
        self.setVisible("⚠" in t or t.startswith(("Не удалось", "Ошибка")))

    def _split(self, text):
        """«Карта: x ⚠ ждём карту» -> значок ⚠ слева и «Карта: x — ждём карту»."""
        if "⚠" not in text:
            return ElideLabel._split(self, text)
        t = text.replace(icons.VS16, "").strip()
        if t.startswith("⚠"):
            t = t[1:].strip()
        return "⚠", t.replace(" ⚠ ", " — ").replace("⚠", "").strip()


class LayoutWatch(QObject):
    """Зовёт callback, когда виджету нужно перестроить раскладку (QEvent.LayoutRequest) — например, в панели
    инструментов у надписи поменялся текст и она стала шире."""

    def __init__(self, widget, callback):
        super().__init__(widget)
        self._cb = callback
        widget.installEventFilter(self)

    def eventFilter(self, obj, ev):
        if ev.type() == QEvent.Type.LayoutRequest:
            self._cb()
        return False


class ElideCombo(QComboBox):
    """Выпадающий список, ширина которого не зависит от самого длинного пункта (длинные названия серверов,
    периодов): поле узкое, а раскрытый список — во всю ширину текста, но не шире экрана."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.setMinimumContentsLength(12)

    def showPopup(self):
        v = self.view()
        want = v.sizeHintForColumn(0) + v.verticalScrollBar().sizeHint().width() + 16
        v.setMinimumWidth(max(self.width(), min(want, avail_rect(self).width() - 40)))
        super().showPopup()


def compact_text(text):
    """«↻ Перезапуск…» -> «↻»: в узком окне на кнопке остаётся только символ в начале. Текст без него не меняется.
    (Кнопки с цветным значком сжимаются иначе: остаётся значок, см. window_build._tb_apply.)"""
    t = str(text or "").strip()
    head, _, rest = t.partition(" ")
    if rest and head and not any(ch.isalnum() for ch in head):
        return head
    return t


class HoverCard(QLabel):
    """Подсказка при наведении, которая никогда не выходит за окно программы.

    Обычная всплывающая подсказка Qt — отдельное окно у курсора: у правого края она вылезает за окно программы,
    а в развёрнутом окне (блок у самого края экрана) Windows сдвигает её под курсор, и она сразу закрывается.
    Здесь подсказка — дочерний виджет главного окна: открывается под виджетом, выровнена по его правому краю,
    прижата к границам окна и не перехватывает мышь (поэтому не закрывает сама себя)."""

    GAP = 4

    def __init__(self, anchor, window):
        super().__init__(window)
        self._anchor = anchor
        self._win = window
        self.setTextFormat(Qt.TextFormat.RichText)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setStyleSheet("background: #2b2b2e; color: #e6e6e6; border: 1px solid #4a4a50; padding: 4px 6px;")
        self.hide()
        anchor.installEventFilter(self)

    def set_html(self, text):
        self.setText(text or "")
        if not text:
            self.hide()
        elif self.isVisible():
            self.place()

    def place(self):
        self.adjustSize()
        a, w = self._anchor, self._win
        br = w.mapFromGlobal(a.mapToGlobal(QPoint(a.width(), a.height())))   # блок может быть и в «»»
        x = max(self.GAP, min(br.x() - self.width(), w.width() - self.width() - self.GAP))
        y = br.y() + self.GAP
        if y + self.height() > w.height() - self.GAP:                       # не помещается вниз — над блоком
            y = max(self.GAP, br.y() - a.height() - self.height() - self.GAP)
        self.move(x, y)

    def eventFilter(self, obj, ev):
        t = ev.type()
        if t == QEvent.Type.ToolTip:
            return True                                                    # обычную подсказку не показываем
        if t == QEvent.Type.Enter and self.text() and obj.isVisible():
            self.place()
            self.show()
            self.raise_()
        elif t in (QEvent.Type.Leave, QEvent.Type.Hide):
            self.hide()
        return False
