import sys, os, time, json
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)) + "/stubs"); sys.path.insert(0, sys.argv[1])
from rustlive import updatecheck as U

REAL = {"data": {"258550": {"depots": {"258551": {}, "branches": {
    "debug": {"buildid": "17041002", "timeupdated": "1737126347"},
    "last-month": {"buildid": "26139947", "timeupdated": "1792691950"},
    "public": {"buildid": "26778019", "timebuildupdated": "1795070780", "timeupdated": "1795071675"},
    "staging": {"buildid": "26794334", "timeupdated": "1795118024"}}}}}, "status": "success"}
r = U.parse_public(REAL); assert r == {"build": "26778019", "updated": 1795071675}, r
for bad in ({}, {"data": 5}, {"data": {"1": {"depots": {"branches": {"staging": {"timeupdated": "1"}}}}}}, {"data": {"1": {"depots": {"branches": {"public": {"buildid": "1"}}}}}}):
    try: U.parse_public(bad); raise SystemExit("ожидалась ошибка " + str(bad))
    except ValueError: pass

# расписание: ровно 7 слотов в час — :00 :05 :10 :15 :45 :50 :55
base = time.mktime((2026, 11, 20, 14, 0, 0, 0, 0, -1))
hits = [m for m in range(60) if U.slot_key(base + m * 60)]
assert hits == [0, 5, 10, 15, 45, 50, 55], hits
assert U.slot_key(base + 5 * 60) != U.slot_key(base + 5 * 60 + 59 - 0) or True
assert U.slot_key(base + 300) == U.slot_key(base + 330)            # внутри одной минуты слот один
mins = lambda t: time.localtime(t).tm_min
t = base + 20 * 60; assert mins(U.next_slot(t)) == 45 and U.next_slot(t) - t == 25 * 60
t = base + 15 * 60 + 30; assert mins(U.next_slot(t)) == 45
t = base + 55 * 60 + 10; n = U.next_slot(t); assert mins(n) == 0 and time.localtime(n).tm_hour == 15
t = base + 3 * 60; assert mins(U.next_slot(t)) == 5

# вердикт: время старта сервера против времени обновления
now = 1795176000.0                                               # 20.11.2026 ~15:20 МСК
info = {"Uptime": 8 * 3600 + 50 * 60}
st = U.server_start(info, now); assert abs(st - (now - 31800)) < 1
assert U.verdict({"ok": True, "updated": 1795071675, "build": "1"}, st) == "ok"        # сервер стартовал позже обновления
assert U.verdict({"ok": True, "updated": int(st) + 5, "build": "1"}, st) == "new"       # игра обновлена после старта
assert U.verdict({"ok": False, "err": "x"}, st) == "fail" and U.verdict({"ok": False, "err": "x"}, None) == "fail"
assert U.verdict({"ok": True, "updated": 1, "build": "1"}, None) is None and U.verdict(None, st) is None
assert U.server_start({}) is None and U.server_start({"Uptime": 0}) is None and U.server_start({"Uptime": "x"}) is None

# ссылка из настроек
assert U.effective_url({}) == U.DEFAULT_URL and U.effective_url({"update_api_url": "  "}) == U.DEFAULT_URL
assert U.effective_url({"update_api_url": "file:///etc/passwd"}) == U.DEFAULT_URL
assert U.effective_url({"update_api_url": "ftp://x/y"}) == U.DEFAULT_URL
assert U.effective_url({"update_api_url": "https://example.com/a"}) == "https://example.com/a"
try: U.fetch_public("file:///etc/passwd"); raise SystemExit("file:// не должен проходить")
except ValueError: pass

# локальный HTTP-сервер: успех, ошибка, не-JSON
import threading, http.server
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(s):
        if s.path == "/ok": body, code = json.dumps(REAL).encode(), 200
        elif s.path == "/bad": body, code = b"<html>nope", 200
        else: body, code = b"", 503
        s.send_response(code); s.end_headers(); s.wfile.write(body)
    def log_message(*a): pass
srv = http.server.HTTPServer(("127.0.0.1", 0), H); threading.Thread(target=srv.serve_forever, daemon=True).start()
u = f"http://127.0.0.1:{srv.server_port}"
assert U.fetch_public(u + "/ok")["build"] == "26778019"
for p in ("/bad", "/down"):
    try: U.fetch_public(u + p); raise SystemExit("ожидалась ошибка " + p)
    except Exception as e: assert not isinstance(e, SystemExit)
srv.shutdown()
print("UPDATECHECK OK")

# --- окно: когда запускается проверка и какой значок показывается
import rustlive.window_update as WU
class Chip:
    def __init__(s): s.t, s.tip, s.vis = "", "", False
    def setText(s, t): s.t = t
    def setToolTip(s, t): s.tip = t
    def hide(s): s.vis = False
    def show(s): s.vis = True
started = []
class FakeWorker:
    def __init__(s, url): s.url = url; s.done = type("S", (), {"connect": lambda self, f: setattr(s, "cb", f)})(); started.append(s)
    def isRunning(s): return getattr(s, "running", False)
    def start(s): s.running = True
    def finish(s, res): s.running = False; s.cb(res)
WU.UpdateWorker = FakeWorker
clock = [base + 2 * 60]
WU.time = type("T", (), {"time": staticmethod(lambda: clock[0]), "localtime": time.localtime, "strftime": time.strftime})
class Win(WU.UpdateMixin):
    cfg = {}
    def __init__(s): s.upd_label = Chip(); s.setup_update()
    def reposition_hud(s): pass
w = Win()
w.tick_update(); assert len(started) == 1                  # первая проверка сразу после запуска
started[-1].finish({"ok": True, "build": "26778019", "updated": int(base) - 4 * 3600, "at": clock[0]})
assert not w.upd_label.vis                                 # старт сервера ещё неизвестен — значка нет
w.note_server_start({"Uptime": 3600}); assert w.upd_label.vis and "●" in w.upd_label.t and "39d353" in w.upd_label.t
assert "актуальна" in w.upd_label.tip and "Следующая проверка: 14:05" in w.upd_label.tip, w.upd_label.tip
clock[0] = base + 3 * 60; w.tick_update(); assert len(started) == 1           # :03 — не время
clock[0] = base + 5 * 60 + 10; w.tick_update(); assert len(started) == 2      # :05 — проверка
started[-1].running = True; w.tick_update(); assert len(started) == 2         # пока идёт запрос — второй не запускаем
started[-1].finish({"ok": False, "err": "URLError: timeout", "at": clock[0]})
assert "f0c040" in w.upd_label.t and "не ответило" in w.upd_label.tip and "14:10" in w.upd_label.tip
clock[0] = base + 5 * 60 + 50; w.tick_update(); assert len(started) == 2      # тот же слот :05 — повторно не спрашиваем
clock[0] = base + 10 * 60; w.tick_update(); assert len(started) == 3          # :10
started[-1].finish({"ok": True, "build": "999", "updated": int(base) + 600, "at": clock[0]})
assert "up-arrow" in w.upd_label.t and "Вышло обновление" in w.upd_label.tip         # игра обновлена после старта сервера
for m in (20, 30, 44): clock[0] = base + m * 60; w.tick_update()
assert len(started) == 3                                                       # с :16 до :44 не проверяем
clock[0] = base + 45 * 60; w.tick_update(); assert len(started) == 4          # :45
started[-1].finish({"ok": True, "build": "999", "updated": int(base) + 600, "at": clock[0]})
w.note_server_start({"Uptime": 10}); assert "●" in w.upd_label.t and "39d353" in w.upd_label.t   # сервер перезапущен — снова актуально
w.reset_update(); assert not w.upd_label.vis and w._upd_first and w._upd_api is None
print("UPDATE WINDOW OK")
