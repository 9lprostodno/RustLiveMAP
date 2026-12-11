"""Карта (заглушки Qt): фон с уровнями детализации, Heatmap в фоне, быстрый режим на время зума."""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)) + "/stubs")
sys.path.insert(0, sys.argv[1])
import rustlive.mapview as mv


class R:                                   # минимальный QRectF
    def __init__(self, *a):
        if len(a) == 1 and isinstance(a[0], R):
            a = (a[0].x, a[0].y, a[0].w, a[0].h)
        self.x, self.y, self.w, self.h = (list(a) + [0, 0, 0, 0])[:4]
    def width(self): return self.w
    def height(self): return self.h
    def adjusted(self, *a): return R(self.x + a[0], self.y + a[1], self.w + a[2] - a[0], self.h + a[3] - a[1])


class P:                                   # минимальный QPixmap
    def __init__(self, w=4500): self.w = w
    def width(self): return self.w
    def height(self): return self.w
    def rect(self): return R(0, 0, self.w, self.w)
    def scaled(self, w, h, *a): return P(w)


class Painter:
    """worldTransform — масштаб карты в логических пикселях, deviceTransform — с учётом масштаба экрана (dpr)."""
    def __init__(self, s, dpr=1.0): self.s, self.dpr = s, dpr
    def __getattr__(self, n):
        if n in ("worldTransform", "deviceTransform"):
            s = self.s * (self.dpr if n == "deviceTransform" else 1.0)
            class T:
                def m11(self): return s
            return lambda: T()
        return lambda *a, **k: None


mv.QRectF = R
mv.MapPixmapItem.pixmap = lambda self: self._levels[0]
v = mv.MapView()
v._set_pixmap(P())
v.set_heat({(10, 10): 0.5, (11, 10): 1.0}, 4500)
assert v._heat_pix is not None and abs(v._heat_rect.w - 4500) < 30, "Heatmap: прямоугольник слоя"
v.drawBackground(Painter(0.3), None)
assert [p.w for p in v.pix_item._levels] == [4500, 2250], "уровень /2 при масштабе 0.3"
v.drawBackground(Painter(0.01), None)
assert v.pix_item._levels[-1].w >= 256 and v.pix_item._levels[-1].w // 2 < 256, "уровни до 256 px"
mv.MapView.world_to_scene = lambda self, x, z: (x, z)
class _Txt:
    def __init__(self, *a): pass
    def __getattr__(self, n): return lambda *a, **k: R(0, 0, 10, 10) if n == "boundingRect" else None
mv.QGraphicsSimpleTextItem = _Txt
mv.cache_item = lambda it: it
m1 = [(1, 1, "☠", "#f00", "a", 0), (2, 2, "☠", "#f00", "b", 1)]
v.set_event_marks(m1)
first = list(v.event_items)
v.set_event_marks([(3, 3, "⚔", "#0f0", "new", 0)] + [(x, z, g, c, t, i + 1) for x, z, g, c, t, i in m1])
assert len(v.event_items) == 3 and v.event_items[1] is first[0] and v.event_items[2] is first[1], "значки не переиспользованы"
assert v.event_items[1].event_idx == 1 and v.event_items[2].event_idx == 2, "номера событий не обновлены"
v.set_event_marks(m1[:1])
assert len(v.event_items) == 1 and v.event_items[0] is first[0], "лишние значки не убраны"
v._begin_fast(); assert v._fast
v._end_fast(); assert not v._fast
v.fit()
v.set_heat(None, 4500); assert v._heat_pix is None
v.clear_map(); v.drawBackground(Painter(1), None)
# экран 200 %: уровень детализации — по физическим пикселям (иначе карта вдвое мельче нужного и размыта)
v2 = mv.MapView(); v2._set_pixmap(P())
v2.drawBackground(Painter(0.24, 2.0), None)
assert [p.w for p in v2.pix_item._levels] == [4500, 2250], [p.w for p in v2.pix_item._levels]
v2.drawBackground(Painter(0.24, 1.0), None)
assert [p.w for p in v2.pix_item._levels] == [4500, 2250, 1125], "100 %: уровень /4"
# вписанная карта вписывается заново при изменении размера окна; зум и перетаскивание это отключают
v2.fit(); assert v2._fitted
v2.center_on_world(0, 0); assert not v2._fitted
v2.fit(); assert v2._fitted
lv = mv.MapPixmapItem.level_for
assert [lv(x) for x in (4.0, 1.0, 0.6, 0.5, 0.3, 0.25, 0.2, 0.05)] == [0, 0, 0, 1, 1, 2, 2, 4]
# замер кадров при движении карты -> строки для stalls.log
fm = mv.FrameMeter()
assert fm.report() == []
for i in range(10):
    fm.move()
    fm.frame(1.0 + i * 0.02, 1.0 + i * 0.02 + 0.005, 0.001)
rep = fm.report()
assert len(rep) == 3 and "кадров 10" in rep[0] and "≈50 к/с" in rep[0] and "событий мыши 10" in rep[0], rep
assert "макс 5 мс" in rep[1] and "макс 1 мс" in rep[1] and "сред 20" in rep[2], rep
assert fm.report() == [], "после сводки — сброс"
print("MAP OK")
