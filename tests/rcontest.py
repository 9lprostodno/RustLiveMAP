"""Связь с консолью сервера без Qt: что идёт в статистику, сид вайпа, ожидание загрузки мира, дубли в логе."""
import sys, os, tempfile, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)) + "/stubs")
sys.path.insert(0, sys.argv[1])
from collections import deque
from pathlib import Path
import rustlive.events as E
import rustlive.logtail as L
import rustlive.workers as WK

SID = "76561198022352624"

# ---------- сид вайпа: только системная строка сервера целиком
NAV = "[RustNav] Loading navmesh from path: server/my_server_identity/proceduralmap.3500.1371080787.291.navmesh (synchronous: False)..."
assert E.parse_seed_line(NAV) == (3500, "1371080787")
assert E.parse_seed_line("Generating procedural map of size 3500 with seed 1371080787") == (3500, "1371080787")
for bad in ("[Rust.MapCache] Map uploaded to backend: https://files.facepunch.com/rust/maps/4a/proceduralmap.3500.1796324820647.291_4a.map",
            "[RustNav] DLL Log: LoadNavMesh: applied 1 delta segment(s) to 'server/x/proceduralmap.3500.1371080787.291.navmesh'",
            f"[CHAT] Вася[{SID}] : proceduralmap.4000.12345.1.navmesh",
            f"proceduralmap.4000.1.1.navmesh[{SID}] has spawned",
            '  "Message": "[RustNav] Loading navmesh from path: proceduralmap.4000.1.1.navmesh",'):
    assert E.parse_seed_line(bad) is None, bad
assert E.LIVE_MARKERS_RE.search("Generating procedural map of size 3500 with seed 1")

# ---------- эхо чата в консоли — не событие
assert E.is_chat_echo("[Team] rOpzicle : Дароу))") and E.is_chat_echo("[CHAT] Вася : привет")
assert E.parse_line(f"[CHAT] Вася : Петя[{SID}] was killed by Вася[{SID}]") is None
assert E.parse_line(f"Scientist[63] was killed by rOpzicle[{SID}] at (1080.50, 13.03, -1096.20)").kind == "kill"

# ---------- маршрутизация сообщений RCON в потоке консоли
class Rec:
    def __init__(s): s.got = []
    def emit(s, *a): s.got.append(a)
class Store:
    def __init__(s): s.live = []
    def apply_live(s, ts, lines): s.live += lines
w = WK.ConsoleWorker.__new__(WK.ConsoleWorker)
w.store, w.chat_on, w.live_on, w.cmds, w.chat_ids = Store(), True, True, {}, deque()
w._seen_set, w._seen_q = set(), deque()
w.clog = w.chatlog = type("DL", (), {"write": lambda *a: None})()
for n in ("chat_received", "console_lines", "server_lines"):
    setattr(w, n, Rec())
kill = f"Петя[{SID}] was killed by Вася[76561198000000001] at (1.0, 2.0, 3.0)"
chat_json = '[{"Channel":0,"Message":"' + kill + '","UserId":"1","Username":"Вася","Color":"#fff","Time":1700000000}]'
w.chat_ids.extend([9001, 9005])
w._dispatch({"Identifier": 9001, "Message": chat_json, "Type": "Generic"})        # поздний ответ на ПРЕЖНИЙ chat.tail
assert w.store.live == [] and w.chat_received.got and 9001 not in w.chat_ids
w._dispatch({"Identifier": 9003, "Message": chat_json, "Type": "Generic"})        # наш забытый запрос — не событие
assert w.store.live == [] and not w.server_lines.got
w.cmds[9010] = "status"
w._dispatch({"Identifier": 9010, "Message": "hostname: x", "Type": "Generic"})    # ответ на команду
assert w.console_lines.got[-1][0][0][1:] == ("Reply", "hostname: x") and w.store.live == []
w._dispatch({"Identifier": -1, "Message": "[Team] Вася : " + kill, "Type": "Generic"})   # эхо чата в консоли
assert w.store.live == [] and w.server_lines.got                                   # в консоль — да, в статистику — нет
w._dispatch({"Identifier": -1, "Message": kill, "Type": "Generic"})               # настоящая строка сервера
assert w.store.live == [kill]
assert WK.rcon_ident({"Identifier": "12"}) == 12 and WK.rcon_ident({"Identifier": None}) == 0 and WK.rcon_ident({}) == 0
# команды во время переподключения не копятся
w.outbox, w.connected, w._stop = deque(), False, False
assert w.send_command("say hi") is False and not w.outbox
w.connected = True; assert w.send_command("say hi") is True and list(w.outbox) == ["say hi"]
w._drop_outbox(time.time()); assert not w.outbox and "не отправлена" in w.console_lines.got[-1][0][0][2]
print("RCON ROUTING OK")

# ---------- подключение консоли: первая неудача — тихий быстрый повтор; ошибка — со второй; потом «подключено»
w2 = WK.ConsoleWorker.__new__(WK.ConsoleWorker)
w2.store, w2.chat_on, w2.live_on, w2.cmds, w2.chat_ids = Store(), False, False, {}, deque()
w2._seen_set, w2._seen_q, w2._err_shown = set(), deque(), False
w2.outbox, w2.mod_box, w2.connected, w2._stop = deque(), deque(), False, False
w2.clog = w2.chatlog = type("DL", (), {"write": lambda *a: None, "close": lambda *a: None})()
for n in ("chat_received", "console_lines", "server_lines", "status_changed", "link_changed", "mod_result", "host_seen"):
    setattr(w2, n, Rec())
sleeps, attempts = [], []
def fake_connect():
    attempts.append(1)
    if len(attempts) <= 2:
        raise ConnectionResetError("reset")
    w2._stop = True                        # подключились — и сразу выходим из цикла
    return None
w2._connect, w2._close, w2._sleep = fake_connect, (lambda ws: None), sleeps.append
w2.run()
st = [a[0] for a in w2.status_changed.got]
assert len(attempts) == 3 and sleeps == [WK.ConsoleWorker.FIRST_RETRY, WK.ConsoleWorker.RETRY], (attempts, sleeps)
assert st == [f"Консоль/чат: ошибка (reset). Повтор через {WK.ConsoleWorker.RETRY}с", "Консоль/чат: подключено"], st
print("CONSOLE RETRY OK")

# ---------- погоду не спрашиваем, пока сервер грузит мир
G = WK.BootGate
g = G(100.0)
assert not g.ready(105) and g.ready(111)                         # тишина 10 с после подключения — сервер уже работал
g = G(100.0); g.feed("Generating procedural map of size 3500 with seed 1\n[0.5s] Loading World", 101)
assert g.loading(102) and not g.ready(500) and g.ready(101 + G.CAP + 1)
g.feed("Server startup complete", 300); assert g.ready(300) and not g.loading(300)
g.feed("[Bootstrap] completed in 40.23s", 301); assert g.ready(301)               # строка после готовности — не загрузка
g = G(0.0); g.failed(50); assert not g.ready(60)                                   # NullReferenceException в weather.report
r = WK.RconWorker.__new__(WK.RconWorker); r.boot = G(0.0)
r._on_other({"Message": "NullReferenceException: Object reference not set", "Stacktrace": "at ConVar.Weather.report (x)"})
assert r.boot.state == "loading"
print("BOOT GATE OK")

# ---------- дубли строк в логе Rust (цветная копия не обязательно сразу за обычной)
C = lambda t: f"\x1b[37m{t}\x1b[0m"
lf = Path(tempfile.mkdtemp()) / "o.txt"
rows = ["[1.0s] Train Track Collation", "[2.2s] Processing World", C("[1.0s] Train Track Collation"),
        C("[2.2s] Processing World"), C("Scientist[1] died (Generic)"), "Scientist[1] died (Generic)",
        "Saving complete", "Saving complete", C("Saving complete"), C("Saving complete"), C("only colored")]
lf.write_bytes(("\n".join(rows) + "\n").encode())
got = L.LogTail(str(lf), from_start=True).read_new()
assert got == ["[1.0s] Train Track Collation", "[2.2s] Processing World", "Scientist[1] died (Generic)",
               "Saving complete", "Saving complete", "only colored"], got
print("LOG DEDUP OK")

# ---------- учёт потоков: «кладбище» держит поток, пока он работает
import rustlive.threads as T
class Th:
    def __init__(s): s.run_ = True; s.finished = type("S", (), {"connect": lambda *a: None})()
    def isRunning(s): return s.run_
    def wait(s, ms=0): return not s.run_
t = Th(); T.track(t); assert t in T.alive()
gy = T.Graveyard(); gy.add(t); assert len(gy) == 1
gy.reap(); assert len(gy) == 1                                  # ещё работает — держим
t.run_ = False; gy.reap(); assert len(gy) == 0 and t not in T.alive()
print("THREADS OK")
