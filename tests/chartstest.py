import sys, os, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)) + "/stubs"); sys.path.insert(0, sys.argv[1])
from rustlive import samples as S
from rustlive import dialogs_charts as C
assert S.nice_ticks(0, 219) == [0, 100, 200, 300]
assert S.nice_ticks(37, 41) == [37, 38, 39, 40, 41] and len(S.nice_ticks(5, 5)) >= 2
t, d, s = S.value_axis("mem", [1000, 4400]); assert [S.axis_label(x, d, s) for x in t] == ["0 GB", "2 GB", "4 GB", "6 GB"]
t, d, s = S.value_axis("online", [3, 5], cap=200); assert t[-1] == 200 and t[0] == 0
t, d, s = S.value_axis("rate", [8200, 20400]); assert s == " KB/s" and t[-1] >= 20400
t, d, s = S.value_axis("online", []); assert t[0] == 0 and len(t) >= 2                         # пустые данные не ломают шкалу
now = time.time()
for secs, mx in ((6 * 3600, 7), (24 * 3600, 7), (7 * 86400, 7)):
    tk = S.time_ticks(now - secs, now); assert 2 <= len(tk) <= mx, (secs, tk)
    assert all(now - secs <= t <= now for t, _ in tk)
assert ":" in S.hover_time(now, 3600) and S.hover_time(now, 7 * 86400).split()[0] in S.WEEKDAYS
c = C.SparkCard("x", "int", True)
c.resize = lambda *a: None
c.set_data("3", [1, 2, None, 4, 5, 6], "мин 1", now - 600, now, None, lambda v: f"{v:.0f}")
assert c.series[2] is None
rows = [(now - 60 * i, 3 + i, 200, 0, 200.0 + i, 80000, 4400.0, 8000.0, 20000.0) for i in range(5)]
class D(C.ServerChartsDialog):
    def __init__(s): pass
d = D(); d.FMT = C.ServerChartsDialog.FMT
txt = d._summary("online", rows); assert txt.startswith("мин 3") and "макс 7" in txt, txt
assert d._summary("mem", rows).count("4.3 GB") == 3 and d._summary("net_in", []) == ""
print("CHARTS OK")
