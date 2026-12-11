"""Heatmap в окне: слой считается в фоне и обновляется на каждом замере; устаревший результат не применяется."""
import sys, os, time, tempfile, threading
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)) + "/stubs")
sys.path.insert(0, sys.argv[1])
from pathlib import Path
import rustlive.stats as S
from rustlive.window_heat import HeatMixin
from rustlive.stats import StatsDB
from rustlive.heat import heat_rgba, heat_levels, heat_dims

clock = [time.time()]
S.time.time = lambda: clock[0]
ev = threading.Event()


class View:
    pix_item = object()
    world_size = 3000.0
    def __init__(s): s.calls = []
    def set_heat(s, lv, w): s.calls.append(("clear",))
    def set_heat_rgba(s, rgba, gx, gz, w): s.calls.append((len(rgba) if rgba else 0, gx))


class Lbl:
    t = ""
    def setText(s, t): s.t = t


class W(HeatMixin):
    def __init__(s):
        s.cfg = {"heat_mode": "move", "world_size": 3000}
        s.player_heat = None; s.archive_wipe = None
        s._heat_sig = s._heat_want = s._heat_result = None
        s.view = View(); s.heat_label = Lbl()
        s.log_store = StatsDB(Path(tempfile.mkdtemp()) / "s.db")
        s.log_store.note_seed(clock[0], "1", 3000)
        s.log_store.ready_cb = lambda what: ev.set() if what == "heat" else None

    def players_update(s, pl):                     # как window_players.on_players
        if s.log_store.heat_sample(clock[0], pl, 3000) and s.heat_live():
            s.log_store.heat_flush(True)
            s.refresh_heat()
            if s._heat_want and s._heat_want != s._heat_sig:
                assert ev.wait(5), "нет результата из фона"
                ev.clear()
                s.apply_heat_result()


w = W()
x = 0.0
for sec in range(60):                               # минута бега: замер раз в 10 с
    clock[0] += 1
    x += 6
    w.players_update([{"steam_id": "76561198000000001", "x": x - 600, "z": 0.0}])
drawn = [c for c in w.view.calls if c[0]]
assert len(drawn) >= 5, f"слой должен обновляться на каждом замере: {w.view.calls}"
assert "клеток" in w.heat_label.t, w.heat_label.t
n = len(w.view.calls)
w._heat_want = ("новый",)
w._heat_result = {"sig": ("старый",)}
w.apply_heat_result()
assert len(w.view.calls) == n, "устаревший результат применился"
w.cfg["heat_mode"] = "off"
w.refresh_heat()
assert w.view.calls[-1] == ("clear",) and w._heat_want is None, "выключение слоя"
gx, gz = heat_dims(3000)
b = heat_rgba(heat_levels({(5, 5): 50}, gx, gz, 40), gx, gz)
assert len(b) == gx * gz * 4 and b[((gz - 1 - 5) * gx + 5) * 4 + 3] > 0, "пиксель клетки (5,5): север сверху"
w.log_store.close()
print("HEAT LIVE OK")
