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

# панель «Чат»: после переподключения новый поток снова присылает хвост чата — показываем каждое сообщение один раз
from collections import deque
import rustlive.window_chat as WC


class View:
    def __init__(self): self.lines = []
    def append(self, t): self.lines.append(t)
    def verticalScrollBar(self):
        return type("SB", (), {"value": lambda *a: 0, "maximum": lambda *a: 0, "setValue": lambda *a: None})()


m = WC.ChatMixin()
m.chat_view, m._chat_hist, m._chat_hist_q, m._chat_status_last = View(), set(), deque(), ""
e1 = {"time": 1700000000, "channel": 0, "name": "Вася", "text": "привет", "color": "#fff", "user_id": "1"}
e2 = dict(e1, text="пока", time=1700000005)
m.on_chat([e1]); m.on_chat([e1, e2]); m.on_chat([e1, e2])          # как после двух переподключений
assert len(m.chat_view.lines) == 2, m.chat_view.lines
m.CHAT_SEEN_MAX = 3
for i in range(10):
    m.on_chat([dict(e1, text=f"m{i}", time=1700000100 + i)])
assert len(m._chat_hist) == len(m._chat_hist_q) == 3                 # память о показанных ограничена
m.on_chat_status("Консоль/чат: ошибка (x). Повтор через 5с"); m.on_chat_status("Консоль/чат: ошибка (x). Повтор через 5с")
m.on_chat_status("Консоль/чат: подключено")
assert len(m.chat_view.lines) == 12 + 2 and "#7fd17f" in m.chat_view.lines[-1]
print("CHAT DEDUP OK")

# Enter в поле ввода окна «Консоль» и «Файлы сервера» не должен нажимать кнопку диалога (autoDefault)
_src = Path(sys.argv[1]) / "rustlive"
assert "b_clear.setAutoDefault(False)" in (_src / "dialogs_console.py").read_text(encoding="utf-8")
assert "b.setAutoDefault(False)" in (_src / "dialogs_files.py").read_text(encoding="utf-8")
# «Отключиться» и «Остановить сервер» стоят рядом — значки у них разные
assert '"🔌 Отключиться"' in (_src / "window_status.py").read_text(encoding="utf-8")
print("BUTTONS OK")

# «Все игроки»: у игрока онлайн «Был в игре» — «сейчас», вышел — снова время из логов
import rustlive.window_players as WP


class Cell:
    def __init__(self, t=""): self.t = t
    def text(self): return self.t
    def setText(self, t): self.t = t


class Tbl:
    def __init__(self, cells): self.cells = cells
    def item(self, r, c): return self.cells[r][c]
    def blockSignals(self, _b): pass


m = WP.PlayersMixin()
m.all_table = Tbl([[Cell("A"), Cell("14.12 10:00"), Cell("")], [Cell("B"), Cell("—"), Cell("")]])
m._all_sids, m._all_last = ["1", "2"], ["14.12 10:00", "—"]
m._all_online_only({"1"})
assert [c.t for c in m.all_table.cells[0]] == ["A", "сейчас", "●"] and m.all_table.cells[1][1].t == "—"
m._all_online_only(set())
assert [c.t for c in m.all_table.cells[0]] == ["A", "14.12 10:00", ""]
print("ALL PLAYERS OK")
