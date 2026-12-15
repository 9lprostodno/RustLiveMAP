"""Rust Live Map: модуль mapview."""

import time

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QFontMetrics, QImage, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import QGraphicsEllipseItem, QGraphicsItem, QGraphicsLineItem, QGraphicsPathItem, QGraphicsPixmapItem, QGraphicsPolygonItem, QGraphicsRectItem, QGraphicsScene, QGraphicsSimpleTextItem, QGraphicsView, QLabel, QWidget

from . import icons
from .gamedata import (
    GRID_CELL,
    col_letters,
    team_color,
)
from .heat import (
    HEAT_CELL,
    _HEAT_STOPS,
    heat_dims,
    heat_rgba,
)


# ============================================================
# КАРТА
# ============================================================

class FrameMeter:
    """Замер кадров карты, пока её двигают или масштабируют (диагностика плавности -> stalls.log).
    Кадр: сколько шла перерисовка целиком и сколько из неё — фон (карта + Heatmap, drawBackground).
    Пауза: время между началами соседних кадров. Если кадры короткие, а паузы длинные — время уходит не на
    отрисовку, а на что-то ещё в потоке окна."""

    def __init__(self):
        self._d = self._new()
        self._last = None

    @staticmethod
    def _new():
        return {"paint": [], "bg": [], "gap": [], "moves": 0}

    def frame(self, t0, t1, bg):
        d = self._d
        d["paint"].append((t1 - t0) * 1000)
        d["bg"].append(bg * 1000)
        if self._last is not None and t0 - self._last < 0.5:
            d["gap"].append((t0 - self._last) * 1000)
        self._last = t0

    def move(self):
        self._d["moves"] += 1

    def idle(self):
        self._last = None

    def report(self):
        """Сводка за прошедшее время и сброс; [] — карту не двигали. Вызывается из сторожевого потока."""
        d, self._d = self._d, self._new()
        if not d["paint"]:
            return []

        def st(v):
            v = sorted(v)
            if not v:
                return "—"
            return f"сред {sum(v) / len(v):.0f} / 90% {v[int(len(v) * 0.9)]:.0f} / макс {v[-1]:.0f} мс"
        fps = (1000 / (sum(d["gap"]) / len(d["gap"]))) if d["gap"] else 0
        return [f"  карта при движении: кадров {len(d['paint'])}, ≈{fps:.0f} к/с, событий мыши {d['moves']}",
                f"    кадр: {st(d['paint'])}; из него фон: {st(d['bg'])}",
                f"    паузы между кадрами: {st(d['gap'])}"]


def cache_item(item):
    """Значок постоянного размера (ItemIgnoresTransformations) рисуется один раз в картинку, дальше Qt её только
    переносит. Карта перерисовывается целиком на каждом кадре движения (FullViewportUpdate) — без кэша сотни
    значков смертей с эмодзи, подписи монументов и домики баз рисовались бы заново каждый кадр."""
    item.setCacheMode(QGraphicsItem.CacheMode.DeviceCoordinateCache)
    for ch in item.childItems():
        cache_item(ch)
    return item


class PlayerMarker(QGraphicsEllipseItem):
    R = 7

    def __init__(self, steam_id):
        r = self.R
        super().__init__(-r, -r, 2 * r, 2 * r)
        self.steam_id = steam_id
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIgnoresTransformations, True)

        self.arrow = QGraphicsLineItem(0, 0, 0, -(r + 9), self)
        self.arrow.setPen(QPen(QColor("white"), 2))

        self.label_bg = QGraphicsRectItem(self)
        self.label_bg.setPen(QPen(Qt.PenStyle.NoPen))
        self.label_bg.setBrush(QBrush(QColor(0, 0, 0, 175)))

        self.label = QGraphicsSimpleTextItem(self.label_bg)
        self.label.setBrush(QBrush(QColor("white")))
        font = QFont("Arial", 8)
        font.setBold(True)
        self.label.setFont(font)

        self.hp_bg = QGraphicsRectItem(self.label_bg)
        self.hp_bg.setPen(QPen(Qt.PenStyle.NoPen))
        self.hp_bg.setBrush(QBrush(QColor("#444")))
        self.hp_fill = QGraphicsRectItem(self.label_bg)
        self.hp_fill.setPen(QPen(Qt.PenStyle.NoPen))

    def update_data(self, p, show_name, show_hp, selected):
        self.setBrush(QBrush(QColor(team_color(p.get("team")))))
        self.setPen(QPen(QColor("#ffd400" if selected else "#ffffff"), 2))
        self.setZValue(30 if selected else 10)

        rot = p.get("rotation")
        self.arrow.setVisible(rot is not None)
        if rot is not None:
            self.arrow.setRotation(rot)

        # Имя и HP включаются независимо друг от друга
        hp = p.get("health")
        has_bar = bool(show_hp) and hp is not None
        lines = []
        if show_name:
            lines.append(p["name"])
        if has_bar:
            lines.append(f"HP {hp:.0f}")

        self.label_bg.setVisible(bool(lines))
        if not lines:
            return
        self.label.setText("\n".join(lines))

        br = self.label.boundingRect()
        # Наименьшая ширина — только под полоску HP. Без неё фон по тексту: у короткого ника (f0Nat1k) справа
        # торчал тёмный хвост. Текст — по центру плашки.
        width = (max(br.width(), 54) if has_bar else br.width()) + 8
        height = br.height() + 4 + (5 if has_bar else 0)
        top = self.R + 4
        self.label_bg.setRect(-width / 2, top, width, height)
        self.label.setPos(-br.width() / 2, top + 2)

        self.hp_bg.setVisible(has_bar)
        self.hp_fill.setVisible(has_bar)
        if has_bar:
            frac = max(0.0, min(1.0, hp / (p.get("max_health") or 100.0)))
            bar_y = top + 2 + br.height() + 1
            bar_w = width - 8
            self.hp_bg.setRect(-width / 2 + 4, bar_y, bar_w, 3)
            self.hp_fill.setRect(-width / 2 + 4, bar_y, bar_w * frac, 3)
            color = "#39d353" if frac > 0.6 else ("#e3b341" if frac > 0.3 else "#f85149")
            self.hp_fill.setBrush(QBrush(QColor(color)))


class BaseMarker(QGraphicsPathItem):
    """Иконка дома: стены + крыша + дверь. Серый дом — шкаф без авторизованных."""

    def __init__(self, entity_id):
        super().__init__()
        self.entity_id = entity_id
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIgnoresTransformations, True)
        self.setZValue(4)

        # стены
        body = QPainterPath()
        body.addRect(-9, -1, 18, 10)
        self.setPath(body)

        # крыша
        self.roof = QGraphicsPolygonItem(
            QPolygonF([QPointF(-13, -1), QPointF(0, -13), QPointF(13, -1)]), self)

        # дверь
        self.door = QGraphicsRectItem(-2.5, 3, 5, 6, self)
        self.door.setPen(QPen(Qt.PenStyle.NoPen))
        self.door.setBrush(QBrush(QColor(45, 28, 12, 230)))

    def update_data(self, b, selected):
        empty = b["authed"] == 0
        underground = b["y"] < -5  # ниже уровня моря: подземная/подводная постройка
        self.setBrush(QBrush(QColor("#8c8c8c" if empty else "#e8a548")))
        self.roof.setBrush(QBrush(QColor("#5c5c5c" if empty else "#b0412a")))
        if selected:
            pen = QPen(QColor("#ffd400"), 2)
        elif underground:
            pen = QPen(QColor("#9b6bff"), 2)
        else:
            pen = QPen(QColor("#222222"), 1)
        self.setPen(pen)
        self.roof.setPen(pen)
        self.setZValue(25 if selected else 4)


class EventBadge(QGraphicsEllipseItem):
    """Значок убийства/смерти на карте; event_idx — номер события в списке игрока."""
    ICON = 14                                   # размер цветного значка внутри кружка, логические пиксели

    def __init__(self, event_idx):
        super().__init__(-11, -11, 22, 22)
        self.event_idx = event_idx


class MonumentLabel(QGraphicsItem):
    """Подпись монумента: плашка с названием, размер не зависит от масштаба карты."""
    FONT_PT = 8

    def __init__(self, text):
        super().__init__()
        self.text = text
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIgnoresTransformations, True)
        self.setCacheMode(QGraphicsItem.CacheMode.DeviceCoordinateCache)   # paint() на Python — не каждый кадр
        self.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
        self.setZValue(3.5)
        self.font = QFont()
        self.font.setPointSize(self.FONT_PT)
        self.font.setBold(True)
        fm = QFontMetrics(self.font)
        self.w = fm.horizontalAdvance(text) + 12
        self.h = fm.height() + 2

    def boundingRect(self):
        return QRectF(-self.w / 2, -self.h / 2, self.w, self.h)

    def paint(self, p, _opt, _w=None):
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setPen(QPen(QColor(255, 255, 255, 40), 1))
        p.setBrush(QBrush(QColor(14, 14, 16, 175)))
        p.drawRoundedRect(self.boundingRect().adjusted(0.5, 0.5, -0.5, -0.5), 5, 5)
        p.setFont(self.font)
        p.setPen(QColor("#f3e3a1"))
        p.drawText(self.boundingRect(), Qt.AlignmentFlag.AlignCenter, self.text)


class HudChip(QLabel):
    """Плашка поверх карты: полупрозрачная, со скруглёнными углами."""

    def __init__(self, text="", parent=None):
        super().__init__(text, parent)
        self.setTextFormat(Qt.TextFormat.RichText)
        self.setStyleSheet("background: rgba(18,18,20,205); color: #e6e6e6; border: 1px solid rgba(255,255,255,30);"
                           "border-radius: 9px; padding: 3px 10px;")


class HeatLegend(QWidget):
    """Легенда Heatmap в углу карты: подпись режима и шкала «мало → много». Появляется, когда есть что показать."""
    MAX_TEXT = 460
    MIN_W = 150

    def __init__(self, parent=None):
        super().__init__(parent)
        self._text = ""
        self._room = 10 ** 6                      # сколько места на карте (узкое окно — легенда уже, текст с «…»)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setFixedHeight(54)
        self.hide()

    def setText(self, t):
        self._text = str(t).strip()
        self._apply_width()
        self.setVisible(bool(self._text))
        self.update()

    def set_room(self, w):
        """Ширина, которую легенда может занять (зовётся при изменении размера карты)."""
        if w != self._room:
            self._room = w
            self._apply_width()

    def _apply_width(self):
        fm = QFontMetrics(self.font())
        want = max(200, min(self.MAX_TEXT, fm.horizontalAdvance(self._text)) + 26)
        w = max(self.MIN_W, min(want, self._room))
        if w != self.width():
            self.setFixedWidth(w)

    def text(self):
        return self._text

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        r = self.rect().adjusted(0, 0, -1, -1)
        p.setPen(QPen(QColor(255, 255, 255, 30)))
        p.setBrush(QBrush(QColor(18, 18, 20, 205)))
        p.drawRoundedRect(r, 9, 9)
        p.setPen(QColor("#e6e6e6"))
        fm = QFontMetrics(p.font())
        p.drawText(13, 19, fm.elidedText(self._text, Qt.TextElideMode.ElideRight, self.width() - 26))
        bar = QRectF(13, 28, self.width() - 26, 7)
        g = QLinearGradient(bar.left(), 0, bar.right(), 0)
        for t, (cr, cg, cb) in _HEAT_STOPS:
            g.setColorAt(t, QColor(cr, cg, cb))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(g))
        p.drawRoundedRect(bar, 3.5, 3.5)
        f = QFont(p.font())
        f.setPointSizeF(max(7.0, f.pointSizeF() - 1.5))
        p.setFont(f)
        p.setPen(QColor("#9a9a9a"))
        p.drawText(13, 49, "мало")
        p.drawText(self.width() - 13 - QFontMetrics(f).horizontalAdvance("много"), 49, "много")
        p.end()


class MapPixmapItem(QGraphicsPixmapItem):
    """Держатель картинки карты: её размер (pixmap().rect()) — система координат сцены для всего остального.
    Сам на сцене не рисуется (невидим): карту и Heatmap рисует MapView.drawBackground в кэшируемый фон,
    поэтому при перетаскивании Qt дорисовывает только открывшуюся полоску, а не весь экран.

    Уровни детализации (как mipmap в играх): при отдалении берётся заранее уменьшенная вдвое/вчетверо/… копия
    (строится один раз, при первой надобности) — уменьшать картинку ≈4500×4500 на лету каждый кадр дорого."""

    MIN_LEVEL = 256          # меньше этой ширины уровни не строим

    def __init__(self, pix):
        super().__init__(pix)
        self._levels = [pix]   # 0 — оригинал, k — в 2^k раз меньше
        self.setVisible(False)

    @staticmethod
    def level_for(scale):
        """scale — экранных пикселей на пиксель карты -> номер уровня: самый маленький, ещё не мельче экрана."""
        k = 0
        while scale * (2 ** (k + 1)) <= 1.0:
            k += 1
        return k

    def level(self, k):
        while len(self._levels) <= k:
            prev = self._levels[-1]
            if prev.width() // 2 < self.MIN_LEVEL:
                break
            self._levels.append(prev.scaled(prev.width() // 2, prev.height() // 2,
                                            Qt.AspectRatioMode.IgnoreAspectRatio,
                                            Qt.TransformationMode.SmoothTransformation))
        return self._levels[min(k, len(self._levels) - 1)]

    def draw(self, painter, smooth=True):
        """Рисует карту в координатах сцены (картинка лежит в (0, 0)). Отсечение по видимой области делает painter.
        Уровень детализации — по физическим пикселям экрана (deviceTransform учитывает масштаб Windows 125–200 %):
        по логическим на экране 200 % карта бралась вдвое мельче нужного и выглядела размытой."""
        dt = painter.deviceTransform()
        scale = abs(dt.m11()) if dt is not None else 0.0
        pix = self.level(self.level_for(scale or abs(painter.worldTransform().m11()) or 1.0))
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, smooth)
        painter.drawPixmap(QRectF(self.pixmap().rect()), pix, QRectF(pix.rect()))


class MapView(QGraphicsView):
    resized = Signal()
    player_clicked = Signal(str)
    base_clicked = Signal(object)
    empty_clicked = Signal()
    event_clicked = Signal(int)
    cursor_world = Signal(float, float)

    def __init__(self):
        super().__init__()
        self._scene = QGraphicsScene(self)
        self.setScene(self._scene)
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        # карта двигается мышью; полосы прокрутки видны всегда (сцена вдвое больше карты) и только отнимают место
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        self.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self.setBackgroundBrush(QBrush(QColor("#111111")))
        self.setMouseTracking(True)
        # Карта + Heatmap — это фон (drawBackground), и он кэшируется в экранных координатах: при перетаскивании
        # Qt сдвигает готовую картинку и дорисовывает только открывшуюся полоску; при зуме — рисует фон один раз.
        # Поверх фона каждый кадр рисуются только маркеры, подписи и сетка.
        # FullViewportUpdate: поверх карты лежат полупрозрачные плашки (дочерние виджеты viewport) — при «умной»
        # прокрутке Qt сдвигал их вместе с картинкой и всё равно перерисовывал всё.
        self.setCacheMode(QGraphicsView.CacheModeFlag.CacheBackground)
        self.setViewportUpdateMode(QGraphicsView.ViewportUpdateMode.FullViewportUpdate)
        self.setOptimizationFlag(QGraphicsView.OptimizationFlag.DontAdjustForAntialiasing, True)
        self._heat_pix = None                     # Heatmap: маленькая картинка (клетка = пиксель) ...
        self._heat_rect = None                    # ... и прямоугольник в координатах сцены, куда её растянуть
        self._fast = False                        # идёт движение/зум: фон без сглаживания
        self._idle = QTimer(self)                 # конец движения/масштабирования -> чистый (сглаженный) кадр
        self._idle.setSingleShot(True)
        self._idle.setInterval(160)
        self._idle.timeout.connect(self._end_fast)
        self.meter = FrameMeter()                 # диагностика плавности (stalls.log)
        self._drag = False
        self._zoom_until = 0.0
        self._bg_time = 0.0
        self._fitted = False                      # карта вписана в окно и пользователь её не двигал/не масштабировал:
                                                  # при изменении размера окна она вписывается заново
        self._dpr = None                          # масштаб экрана, с которым нарисован кэш фона

        self.world_size = 3750.0
        self.pix_item = None
        self.markers = {}
        self.base_markers = {}
        self.grid_items = []
        self.grid_visible = False
        self.event_items = []
        self.monument_items = []
        self._monuments = []
        self._marks_key = None
        self._press_pos = None
        self.note = None             # подпись поверх карты (например, «карта этого вайпа не сохранена»)

    def scrollContentsBy(self, dx, dy):
        """Прокрутка сдвигает и дочерние виджеты viewport (плашки, кнопку «⛶», легенду): возвращаем их на места."""
        super().scrollContentsBy(dx, dy)
        self.resized.emit()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if self._fitted:
            self._refit()              # окно развернули, панель скрыли, карту вынесли на другой монитор — карта целиком
        self.resized.emit()            # плашки поверх карты переставляются в углы

    def showEvent(self, e):
        super().showEvent(e)
        if self._fitted:
            self._refit()              # карта загружена до показа окна: вписываем по настоящему размеру

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Up, Qt.Key.Key_Down,
                       Qt.Key.Key_PageUp, Qt.Key.Key_PageDown, Qt.Key.Key_Home, Qt.Key.Key_End):
            self._fitted = False       # пользователь сам двигает карту клавишами
        super().keyPressEvent(e)

    def _refit(self):
        if self.pix_item is not None and self.viewport().width() > 1 and self.viewport().height() > 1:
            self.fitInView(QRectF(self.pix_item.pixmap().rect()), Qt.AspectRatioMode.KeepAspectRatio)

    # ---- карта ----
    def load_map(self, path):
        pix = QPixmap(str(path))
        if pix.isNull():
            return False
        self._set_pixmap(pix)
        return True

    def load_blank(self, note=None):
        """Пустое тёмное поле вместо карты: события и heatmap всё равно можно показать."""
        pix = QPixmap(1024, 1024)
        pix.fill(QColor("#1c1c1c"))
        self._set_pixmap(pix)
        self.note = note

    def _set_pixmap(self, pix):
        self._scene.clear()
        self.markers.clear()
        self.base_markers.clear()
        self.grid_items = []
        self.event_items = []
        self.monument_items = []
        self._marks_key = None
        self._heat_pix = self._heat_rect = None
        self.note = None
        self.pix_item = MapPixmapItem(pix)
        self.pix_item.setZValue(0)
        self._scene.addItem(self.pix_item)
        self._redraw_background()
        r = QRectF(pix.rect())
        self._scene.setSceneRect(r.adjusted(-r.width() / 2, -r.height() / 2, r.width() / 2, r.height() / 2))
        self.rebuild_grid()
        self._draw_monuments()
        self.fit()

    def clear_map(self):
        self._scene.clear()
        self.markers.clear()
        self.base_markers.clear()
        self.grid_items = []
        self.event_items = []
        self.monument_items = []
        self._marks_key = None
        self.pix_item = None
        self._heat_pix = self._heat_rect = None
        self.note = None
        self._redraw_background()

    def set_heat(self, levels, world):
        """levels: {(cx, cz): 0..1} или None/пусто — убрать слой. Клетки HEAT_CELL м, юго-запад — начало."""
        if not levels or self.pix_item is None:
            self.set_heat_rgba(None, 0, 0, world)
            return
        gx, gz = heat_dims(world)
        self.set_heat_rgba(heat_rgba(levels, gx, gz), gx, gz, world)

    def set_heat_rgba(self, rgba, gx, gz, world):
        """Готовая картинка слоя (heat.heat_rgba, считается в фоне) или None — убрать слой.
        Слой рисуется в фоне вместе с картой (drawBackground): маленькая картинка, растянутая сглаживанием."""
        self._heat_pix = self._heat_rect = None
        if rgba and self.pix_item is not None:
            img = QImage(rgba, gx, gz, gx * 4, QImage.Format.Format_RGBA8888).copy()   # copy: свои байты у Qt
            pr = self.pix_item.pixmap().rect()
            w = float(world)
            sx, sy = HEAT_CELL / w * pr.width(), HEAT_CELL / w * pr.height()
            self._heat_pix = QPixmap.fromImage(img)
            self._heat_rect = QRectF(0, -(gz * HEAT_CELL - w) / w * pr.height(), gx * sx, gz * sy)
        self._redraw_background()

    def _redraw_background(self):
        self.resetCachedContent()
        self.viewport().update()

    def _check_dpr(self):
        """Окно переехало на монитор с другим масштабом (100 % <-> 150 %): кэш фона и значков нарисован под старый
        масштаб и выглядел бы размытым — рисуем заново."""
        dpr = self.viewport().devicePixelRatioF()
        if dpr == self._dpr:
            return
        first, self._dpr = self._dpr is None, dpr
        if first:
            return
        self.resetCachedContent()
        for it in self._scene.items():
            if it.cacheMode() == QGraphicsItem.CacheMode.DeviceCoordinateCache:
                it.setCacheMode(QGraphicsItem.CacheMode.NoCache)
                it.setCacheMode(QGraphicsItem.CacheMode.DeviceCoordinateCache)

    def paintEvent(self, e):
        self._check_dpr()
        moving = self._drag or time.perf_counter() < self._zoom_until
        if not moving:
            self.meter.idle()
            super().paintEvent(e)
            return
        self._bg_time = 0.0
        t0 = time.perf_counter()
        super().paintEvent(e)
        self.meter.frame(t0, time.perf_counter(), self._bg_time)

    def drawBackground(self, painter, rect):
        t0 = time.perf_counter()
        painter.fillRect(rect, self.backgroundBrush())
        if self.pix_item is None:
            return
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        self.pix_item.draw(painter, smooth=not self._fast)
        if self._heat_pix is not None:
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
            painter.drawPixmap(self._heat_rect, self._heat_pix, QRectF(self._heat_pix.rect()))
        painter.restore()
        self._bg_time += time.perf_counter() - t0

    def set_monuments(self, items):
        """items: [{"n": имя, "x": X, "z": Z}] в мировых координатах; пусто — убрать подписи."""
        self._monuments = list(items or [])
        self._draw_monuments()

    def _draw_monuments(self):
        for it in self.monument_items:
            if it.scene() is not None:
                self._scene.removeItem(it)
        self.monument_items = []
        if self.pix_item is None or not self._monuments:
            return
        for m in self._monuments:
            lab = MonumentLabel(m["n"])
            lab.setPos(self.world_to_scene(m["x"], m["z"]))
            self._scene.addItem(lab)
            self.monument_items.append(lab)

    def fit(self):
        if self.pix_item is not None:
            self._fitted = True
            self._refit()
            self._redraw_background()

    def set_world_size(self, size):
        self.world_size = float(size)
        self.rebuild_grid()

    # ---- сетка квадратов ----
    def rebuild_grid(self):
        for it in self.grid_items:
            self._scene.removeItem(it)
        self.grid_items = []
        if self.pix_item is None or not self.grid_visible:
            return

        pr = self.pix_item.pixmap().rect()
        pw, ph = float(pr.width()), float(pr.height())
        sx = GRID_CELL / self.world_size * pw
        sy = GRID_CELL / self.world_size * ph

        pen = QPen(QColor(255, 255, 255, 80), 1)
        pen.setCosmetic(True)
        font = QFont("Arial", 8)
        font.setBold(True)

        def add_line(x1, y1, x2, y2):
            line = QGraphicsLineItem(x1, y1, x2, y2)
            line.setPen(pen)
            line.setZValue(2)
            self._scene.addItem(line)
            self.grid_items.append(line)

        def add_label(text, x, y):
            t = QGraphicsSimpleTextItem(text)
            t.setBrush(QBrush(QColor("#fff3b0")))
            t.setFont(font)
            t.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIgnoresTransformations, True)
            t.setCacheMode(QGraphicsItem.CacheMode.DeviceCoordinateCache)
            t.setZValue(3)
            t.setPos(x, y)
            self._scene.addItem(t)
            self.grid_items.append(t)

        i = 0
        while i * sx < pw:
            add_line(i * sx, 0, i * sx, ph)
            add_label(f" {col_letters(i)}", i * sx, 0)          # буквы — столбцы
            i += 1
        j = 0
        while j * sy < ph:
            add_line(0, j * sy, pw, j * sy)
            # у первой строки номер уходит на строку ниже, чтобы не слипаться с буквой «A»
            add_label(f"\n{j}" if j == 0 else f" {j}", 0, j * sy)
            j += 1

    # ---- координаты ----
    def world_to_scene(self, x, z):
        if self.pix_item is None:
            return QPointF(0, 0)
        pr = self.pix_item.pixmap().rect()
        w = self.world_size
        return QPointF((x + w / 2) / w * pr.width(), (w / 2 - z) / w * pr.height())

    def scene_to_world(self, pt):
        pr = self.pix_item.pixmap().rect()
        w = self.world_size
        return pt.x() / pr.width() * w - w / 2, w / 2 - pt.y() / pr.height() * w

    # ---- игроки ----
    def set_players(self, players, show_names, show_hp, selected):
        if self.pix_item is None:
            return
        seen = set()
        for p in players:
            if p["x"] is None or p["z"] is None:
                continue
            sid = p["steam_id"]
            seen.add(sid)
            marker = self.markers.get(sid)
            if marker is None:
                marker = cache_item(PlayerMarker(sid))
                self._scene.addItem(marker)
                self.markers[sid] = marker
            marker.setPos(self.world_to_scene(p["x"], p["z"]))
            marker.update_data(p, show_names, show_hp, sid == selected)
        for sid in list(self.markers):
            if sid not in seen:
                self._scene.removeItem(self.markers.pop(sid))

    def set_bases(self, bases, visible, selected):
        if self.pix_item is None:
            return
        seen = set()
        if visible:
            for b in bases:
                eid = b["entity_id"]
                seen.add(eid)
                marker = self.base_markers.get(eid)
                if marker is None:
                    marker = cache_item(BaseMarker(eid))
                    self._scene.addItem(marker)
                    self.base_markers[eid] = marker
                marker.setPos(self.world_to_scene(b["x"], b["z"]))
                marker.update_data(b, eid == selected)   # у шкафов только значок; название — в панели
        for eid in list(self.base_markers):
            if eid not in seen:
                self._scene.removeItem(self.base_markers.pop(eid))

    def set_event_marks(self, marks):
        # marks: [(x, z, глиф, цвет, подсказка, номер события)] — места убийств/смертей.
        # Значки переиспользуются: новая смерть сдвигает номера у всех, но пересоздаётся только новый значок.
        key = tuple(marks)
        if key == self._marks_key:
            return
        self._marks_key = key
        if self.pix_item is None:
            for it in self.event_items:
                self._scene.removeItem(it)
            self.event_items = []
            return
        old = {}
        for it in self.event_items:
            old.setdefault(it.mark_key, []).append(it)
        items = []
        dpr = self.viewport().devicePixelRatioF()     # значок не масштабируется с картой: растр сразу под экран
        for x, z, glyph, color, tip, idx in marks:
            mk = (x, z, glyph, color, tip)
            same = old.get(mk)
            if same:
                badge = same.pop()
                badge.event_idx = idx
                items.append(badge)
                continue
            badge = EventBadge(idx)
            badge.mark_key = mk
            badge.setBrush(QBrush(QColor(20, 20, 24, 230)))
            badge.setPen(QPen(QColor(color), 2))
            badge.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIgnoresTransformations, True)
            badge.setZValue(20)
            badge.setToolTip(tip)
            badge.setPos(self.world_to_scene(x, z))
            pm = icons.pixmap(glyph, EventBadge.ICON, dpr)
            if not pm.isNull():                       # цветной значок (цвет события — у обводки)
                pic = QGraphicsPixmapItem(pm, badge)
                pic.setTransformationMode(Qt.TransformationMode.SmoothTransformation)
                pic.setPos(-EventBadge.ICON / 2, -EventBadge.ICON / 2)
            else:
                txt = QGraphicsSimpleTextItem(glyph, badge)
                txt.setFont(QFont("Arial", 10))
                txt.setBrush(QBrush(QColor(color)))
                br = txt.boundingRect()
                txt.setPos(-br.width() / 2, -br.height() / 2)
            cache_item(badge)
            self._scene.addItem(badge)
            items.append(badge)
        for rest in old.values():
            for it in rest:
                self._scene.removeItem(it)
        self.event_items = items

    def center_on_world(self, x, z):
        self._fitted = False
        self.centerOn(self.world_to_scene(x, z))

    EMPTY_TEXT = ("Карта не загружена\n\n"
                  "Нажмите «Карта» → «Обновить карту»\n"
                  "или загрузите файл .map / png")

    def drawForeground(self, painter, rect):
        super().drawForeground(painter, rect)
        text = self.EMPTY_TEXT if self.pix_item is None else self.note
        if text:
            painter.save()
            painter.resetTransform()
            painter.setPen(QColor("#8a8a8a"))
            f = painter.font()
            f.setPointSize(13)
            painter.setFont(f)
            # с переносом по словам: в узком окне текст не обрезается по краям
            painter.drawText(self.viewport().rect().adjusted(16, 16, -16, -16),
                             int(Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap), text)
            painter.restore()

    # ---- быстрый режим на время движения ----
    def _begin_fast(self):
        self._fast = True
        self._idle.start()

    def _end_fast(self):
        if self._fast:
            self._fast = False
            self._redraw_background()             # чистый сглаженный кадр

    # ---- события мыши ----
    def wheelEvent(self, e):
        dy = e.angleDelta().y()
        if dy == 0:  # горизонтальная прокрутка тачпада — игнорируем
            return
        self._begin_fast()
        self._fitted = False
        self._zoom_until = time.perf_counter() + 0.5
        factor = 1.2 if dy > 0 else 1 / 1.2
        cur = self.transform().m11()
        new = max(0.02, min(10.0, cur * factor))
        self.scale(new / cur, new / cur)
        self.resetCachedContent()                 # масштаб другой — фон рисуется заново

    def mousePressEvent(self, e):
        self._press_pos = e.position().toPoint()
        self._drag = e.button() == Qt.MouseButton.LeftButton
        super().mousePressEvent(e)

    def mouseReleaseEvent(self, e):
        self._drag = False
        super().mouseReleaseEvent(e)
        if e.button() == Qt.MouseButton.LeftButton and self._press_pos is not None:
            pos = e.position().toPoint()
            if (pos - self._press_pos).manhattanLength() < 5:
                item = self.itemAt(pos)
                while item is not None and not isinstance(item, (PlayerMarker, BaseMarker, EventBadge)):
                    item = item.parentItem()
                if isinstance(item, EventBadge):
                    self.event_clicked.emit(item.event_idx)
                elif isinstance(item, PlayerMarker):
                    self.player_clicked.emit(item.steam_id)
                elif isinstance(item, BaseMarker):
                    self.base_clicked.emit(item.entity_id)
                else:
                    self.empty_clicked.emit()      # клик по пустому месту карты — снять выбор

    def mouseMoveEvent(self, e):
        if self._drag:
            self.meter.move()
            if self._fitted and self._press_pos is not None and \
                    (e.position().toPoint() - self._press_pos).manhattanLength() >= 5:
                self._fitted = False           # карту потащили — дальше не вписываем её сами
        if self.pix_item is not None:
            x, z = self.scene_to_world(self.mapToScene(e.position().toPoint()))
            self.cursor_world.emit(x, z)
        super().mouseMoveEvent(e)
