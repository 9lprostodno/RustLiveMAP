"""Подгонка интерфейса под экран (заглушки Qt): сжатые подписи кнопок, окна не больше экрана."""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)) + "/stubs")
sys.path.insert(0, sys.argv[1])
import rustlive.uifit as U

# в узком окне на кнопке остаётся значок; текст без значка не трогаем
assert U.compact_text("🔌 Подключиться") == "🔌"
assert U.compact_text("🔥 Heatmap: PvP") == "🔥"
assert U.compact_text("⏹ Отключиться") == "⏹"
assert U.compact_text("Имена") == "Имена"
assert U.compact_text("HP (нет данных)") == "HP (нет данных)"
assert U.compact_text("⋯") == "⋯"
assert U.compact_text("") == ""

# цветные значки: эмодзи в начале текста -> значок + подпись; у каждого эмодзи есть SVG в assets/fluent-emoji
import rustlive.icons as I
from pathlib import Path
assert I.split("🔌 Подключиться") == ("🔌", "Подключиться")
assert I.split("🗺\ufe0f Карта") == ("🗺", "Карта")
assert I.split("⬆") == ("⬆", "")
assert I.split("↻ Перезапуск через 5 с") == (None, "↻ Перезапуск через 5 с")     # символ без значка — как был
assert I.split("Имена") == (None, "Имена")
assert I.split("🔥Heatmap") == (None, "🔥Heatmap")                               # значок только отдельным словом
assert I.name_of("✎") == I.name_of("✏") == "pencil" and I.name_of("fire") == "fire" and I.name_of("x") is None
_assets = Path(sys.argv[1]) / "assets" / "fluent-emoji"
_missing = [n for n in set(I.EMOJI.values()) if not (_assets / f"{n}.svg").is_file()]
assert not _missing, _missing
assert (_assets / "LICENSE").is_file()


class Size:
    def __init__(self, w, h): self.w, self.h = w, h
    def width(self): return self.w
    def height(self): return self.h
    def expandedTo(self, o): return Size(max(self.w, o.w), max(self.h, o.h))


class Rect(Size):
    pass


class Win:
    def __init__(self, mw=0, mh=0): self.mins = Size(mw, mh); self.got = None
    def minimumSizeHint(self): return self.mins
    def minimumSize(self): return Size(0, 0)
    def resize(self, s, h=None): self.got = (s.w, s.h) if h is None else (s, h)


U.QSize = Size
U.avail_rect = lambda w=None: Rect(1093, 574)        # 1366×768 при масштабе 125 %
w = Win(); U.fit_window(w, 1060, 560)
assert w.got[0] <= 1093 and w.got[1] + U.FRAME_H <= 574, w.got        # окно не больше экрана
w = Win(); U.fit_window(w, 600, 300)
assert w.got == (600, 300), w.got                                      # маленькое окно — как задано
w = Win(826, 468); U.fit_window(w, 1060, 560)
assert w.got[0] >= 826 and w.got[1] >= 468, w.got                      # но не меньше минимального размера
U.avail_rect = lambda w=None: (_ for _ in ()).throw(AttributeError("нет экрана"))
w = Win(); U.fit_window(w, 980, 560); assert w.got == (980, 560)       # нет сведений об экране — как раньше
print("UI OK")
