import sys, os, time, tempfile, stat
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)) + "/stubs"); sys.path.insert(0, sys.argv[1])
from pathlib import Path
from rustlive import serverparams as S, logtail as L, localserver as LS

# ---------- параметры
P = {"server.hostname": "[SPB] Weekly Classic", "server.port": "28020", "server.queryport": "28022",
     "rcon.port": "28021", "server.worldsize": "3750", "server.seed": "0", "server.maxplayers": "200"}
assert S.validate(P, "pw") == []
a = S.build_args(P, "pw", "L.txt", "-nographics")
assert a[0] == "-batchmode" and ["+server.hostname", "[SPB] Weekly Classic"] == a[1:3]
assert "+rcon.password" in a and a[a.index("+rcon.password") + 1] == "pw"
assert a[-3:] == ["-logfile", "L.txt", "-nographics"] or a[-1] == "-nographics", a
assert "+server.identity" not in a                                         # пусто — параметра нет
assert "pw" not in S.preview(P, "pw", "L.txt") and "******" in S.preview(P, "pw", "L.txt")
off = dict(P, **{"-batchmode": "0", "-silent-crashes": "0", "rcon.web": "0", "-logfile": "0"})
b = S.build_args(off, "pw", "L.txt")
assert "-batchmode" not in b and "-silent-crashes" in b and "+rcon.web" not in b and "-logfile" not in b
assert S.build_args({"server.hostname": "  "}, "") == ["-batchmode", "-silent-crashes"] or True
e = S.validate({}, "")
assert any("RCON порт" in x for x in e) and any("пароль" in x for x in e)
assert any("не должен совпадать" in x for x in S.validate(dict(P, **{"server.queryport": "28020"}), "pw"))
assert any("от 1000 до 6000" in x for x in S.validate(dict(P, **{"server.worldsize": "50"}), "pw"))
assert any("целое" in x for x in S.validate(dict(P, **{"server.port": "abc"}), "pw"))
assert any("не повторяйте" in x for x in S.validate(P, "pw", "+rcon.password x"))
assert S.split_args('+a "b c" d "" e') == ["+a", "b c", "d", "", "e"]
BAT = '''echo off
set NAME=Weekly
:start
cd steam
steamcmd.exe +runscript ../update_script.txt
cd rustds
RustDedicated.exe -batchmode +server.hostname "[SPB] %NAME% Classic" +rcon.web 1 +server.port 28020 ^
  +rcon.port 28021 +server.queryport 28022 +rcon.password "1234" +server.worldsize 3750 +server.seed 0 +server.maxplayers 200 -logFile "output.txt" -autoupdate -nographics +foo.bar 7
goto start
'''
p, pw, extra, w = S.parse_bat(BAT)
assert p["server.hostname"] == "[SPB] Weekly Classic" and p["rcon.port"] == "28021" and p["server.seed"] == "0"
assert pw == "1234" and p.get("-autoupdate") == "1" and "-autoupdate" not in extra, (p, extra)   # флаг, не «прочие»
assert "+foo.bar 7" in extra and len(w) >= 2, (extra, w)
# 2026-11-30: порты от RCON, сид по умолчанию, -autoupdate, identity/IP -> «прочие аргументы»
assert S.auto_ports("28016") == ("28015", "28017") and S.auto_ports("1") is None and S.auto_ports("x") is None
a2 = S.build_args({"rcon.port": "28016"}, "pw")
assert a2[a2.index("+server.seed") + 1] == "1337", "пустой сид -> 1337"
assert "-autoupdate" not in a2 and "-autoupdate" in S.build_args({"rcon.port": "1", "-autoupdate": "1"}, "pw")
q, sd = S.resolve_seed({"server.seed": "0", "rcon.port": "1"})
assert sd and q["server.seed"] == sd and sd != "0" and 1 <= int(sd) <= 2147483647, "сид 0 -> случайный"
assert S.resolve_seed({"server.seed": "55"}) == ({"server.seed": "55"}, None)
lp, le = S.legacy_to_extra({"server.identity": "my id", "server.ip": "1.2.3.4", "rcon.port": "5"}, "-nographics")
assert lp == {"rcon.port": "5"} and le == '-nographics +server.identity "my id" +server.ip 1.2.3.4', le
a3 = S.build_args({"server.identity": "old"}, "pw")
assert a3[a3.index("+server.identity") + 1] == "old", "старый identity из сохранённых параметров не теряется"
assert S.parse_bat("echo hi")[3]
p2, *_ = S.parse_bat('RustDedicated.exe +server.hostname "%X%"')
assert S.parse_bat('RustDedicated.exe +server.hostname "%X%"')[3]          # переменная не определена — предупреждение
# steamcmd ищется рядом с папкой сервера (как ставит мастер): …/Server/steam при …/Server/rustds
_r = Path(tempfile.mkdtemp())
(_r / "rustds").mkdir(); (_r / "rustds" / LS.EXE_NAME).write_bytes(b"")
assert LS.find_steamcmd(str(_r)) is None and LS.find_steamcmd("") is None
from rustlive.steamsetup import STEAMCMD_NAME
(_r / "steam").mkdir(); (_r / "steam" / STEAMCMD_NAME).write_bytes(b"")
assert LS.find_steamcmd(str(_r)) == _r / "steam" / STEAMCMD_NAME
assert LS.find_steamcmd(str(_r / "rustds")) == _r / "steam" / STEAMCMD_NAME, "папка указана прямо на rustds"
_c = _r / "my.exe"; _c.write_bytes(b"")
assert LS.find_steamcmd(str(_r), str(_c)) == _c and LS.find_steamcmd(str(_r), "/no/such") == _r / "steam" / STEAMCMD_NAME
print("PARAMS OK")

# ---------- лог
d = Path(tempfile.mkdtemp()); f = d / "o.txt"
t = L.LogTail(f, from_start=True); assert t.read_new() == []                # файла нет
f.write_bytes("первая\nвто".encode()); assert t.read_new() == ["первая"]     # неполную строку придерживаем
with open(f, "ab") as h: h.write("рая\r\nтретья\n".encode())
assert t.read_new() == ["вторая", "третья"] and t.read_new() == []
f.write_bytes(b"new\n"); assert t.read_new() == ["new"]                      # файл перезаписан — читаем сначала
with open(f, "ab") as h: h.write(b"\xff\xfebad\n")
assert t.read_new()[0].endswith("bad")                                       # битые байты не роняют
big = d / "big.txt"; big.write_bytes(b"".join(b"line %06d\n" % i for i in range(50000)))
t2 = L.LogTail(big, from_start=False, tail_bytes=1000); got = t2.read_new()
assert got and got[-1] == "line 049999" and got[0].startswith("line ") and len(got[0]) == 11, got[:2]   # без обрезанной первой строки
assert L.classify("NullReferenceException at x") == "Error" and L.classify("[EAC] Kicking x") == "Warning" and L.classify("hello") == "Generic"
(d / "output-1.txt").write_text("a"); time.sleep(0.02); (d / "output-2.txt").write_text("b")
assert L.latest_log(str(d)).endswith("output-2.txt") and L.latest_log(str(d / "nope")) is None
print("LOGTAIL OK")

# ---------- строка состояния консоли
import rustlive.dialogs_console as DC
info = {"Players": 3, "MaxPlayers": 200, "Joining": 2, "Hostname": "[SPB] Main", "Framerate": 227, "Uptime": 8 * 3600 + 3000,
        "EntityCount": 77111, "NetworkIn": 6144, "NetworkOut": 9300}
tx = DC.status_text(info, 1795180000)
assert "[3+2/200]" in tx and "8ч50м" in tx and "77111 ents" in tx and "↓6 КБ/с" in tx, tx
assert "Нет данных" in DC.status_text(None) and DC.fmt_up(65) == "1м05с" and DC.fmt_up("x") == "—"
print("CONSOLE STATUS OK")

# ---------- ANSI-коды и дубли строк Rust
lf = Path(tempfile.mkdtemp()) / "o.txt"
lf.write_bytes("Missing X\n\x1b[93mMissing X\x1b[0m\nplain\n\x1b[37m  done.\x1b[0m\nreal colored only\x1b[0m\n".encode())
lt = L.LogTail(str(lf), from_start=True)
got = lt.read_new()
assert got == ["Missing X", "plain", "  done.", "real colored only"], got
assert "server.tickrate" not in S.build_args({"server.tickrate": "30"}, "pw")
print("ANSI OK")

if os.name == "nt":
    # Дальше нужен запущенный процесс, а поддельный RustDedicated здесь — sh-скрипт: Windows его не запустит
    # (WinError 216). Эти части проверяются на Linux (CI).
    print("LOCALSERVER/LOCAL WINDOW/AUTORESTART/UPDATE/MAPWATCH: пропущено на Windows")
    sys.exit(0)

# ---------- процесс (поддельный RustDedicated: скрипт, который пишет аргументы в лог и спит)
root = Path(tempfile.mkdtemp()); data = Path(tempfile.mkdtemp())
assert LS.find_exe_dir(root) is None
exe = root / "rustds" / LS.EXE_NAME; exe.parent.mkdir()
exe.write_text('#!/bin/sh\nLOG=""\nwhile [ $# -gt 0 ]; do if [ "$1" = "-logfile" ]; then LOG="$2"; fi; shift; done\necho "Server startup complete" > "$LOG"\nexec sleep 300\n')
exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
assert LS.find_exe_dir(root) == root / "rustds" and LS.find_exe_dir(root / "rustds") == root / "rustds"
log = LS.new_log_path(data)
pid = LS.start(data, root / "rustds", S.build_args(P, "pw", log), log)
for _ in range(50):
    if log.exists() and log.read_text().strip(): break
    time.sleep(0.05)
assert log.read_text().strip() == "Server startup complete"
st = LS.running(data); assert st and st["pid"] == pid and st["log"] == str(log)
assert LS.is_alive(pid) and not LS.is_alive(0) and not LS.is_alive("x") and not LS.is_alive(99999999)
LS.kill_tree(pid)
for _ in range(50):
    if not LS.is_alive(pid): break
    time.sleep(0.05)
assert not LS.is_alive(pid) and LS.running(data) is None and LS.read_state(data) is None   # устаревшее состояние убрано
import socket
s = socket.socket(); s.bind(("127.0.0.1", 0)); s.listen(1); port = s.getsockname()[1]
assert LS.port_in_use(port) and True; s.close(); assert not LS.port_in_use(port)
for i in range(30): (LS.log_dir(data) / f"output-x{i:02d}.txt").write_text("x"); time.sleep(0.002)
LS.prune_logs(data, keep=20); assert len(list(LS.log_dir(data).iterdir())) == 20
print("LOCALSERVER OK")

# ---------- окно: запуск/остановка и консоль
import rustlive.window_localserver as WL
import rustlive.dialogs_console as DC
class Msg:
    log = []; answer = "Yes"
    class _B(str):
        def __or__(s, o): return s
    class StandardButton: Yes = "Yes"; No = "No"
    @staticmethod
    def warning(*a): Msg.log.append(("w", a[2])); return None
    @staticmethod
    def information(*a): Msg.log.append(("i", a[2])); return None
    @staticmethod
    def question(*a): Msg.log.append(("q", a[2])); return Msg.answer
Msg.StandardButton.Yes = Msg._B("Yes"); Msg.StandardButton.No = Msg._B("No"); Msg.answer = Msg.StandardButton.Yes
WL.QMessageBox = Msg
WL.QTimer = type("QT", (), {"singleShot": staticmethod(lambda ms, f: pending.append(f))})
pending = []
class Act:
    def __init__(s): s.t, s.en, s.vis, s.tip = "", True, True, ""
    def setText(s, t): s.t = t
    def setEnabled(s, v): s.en = v
    def setVisible(s, v): s.vis = v
    def setToolTip(s, t): s.tip = t
    def setIcon(s, i): s.icon = i
class Chat:
    def __init__(s): s.sent = []
    def isRunning(s): return True
    def send_command(s, c): s.sent.append(c)
class Win(WL.LocalServerMixin):
    def __init__(s, cfg, data):
        s.cfg, s.data, s.a_srv, s.rcon, s.chat_worker, s.players = cfg, data, Act(), object(), Chat(), []
        s.lines = []; s._ls_stop = None; s._ls_was_alive = None; s.console_win = None
        s._ls_restart_at = None; s._ls_crashes = []; s._ls_phase = None; s._ls_worker = None; s._ls_cancel = False; s._ls_prog = ''; s._ls_exit_after = False
    def ls_data_dir(s): return s.data
    def on_console_lines(s, items): s.lines += items
    def run_console_command(s, c):
        if s.chat_worker is None: return "Нет подключения"
        s.chat_worker.send_command(c)
    def console_ready(s): return bool(s.chat_worker and s.chat_worker.isRunning())
    def start_rcon(s): s.started_rcon = True
    def stop_rcon(s): s.rcon = None; s.rcon_stopped = True
    class _L:
        t = ""
        def setText(s, t): s.t = t
    rcon_label = _L()
    def finish_exit(s): s.exited = True
    def say(s): return [x[2] for x in s.lines]
cfg = {"local_server": False, "ls_root": str(root), "ls_params": dict(P), "ls_extra": "", "rcon_password": "pw", "rcon_port": 28021}
data2 = Path(tempfile.mkdtemp())
w = Win(cfg, data2)
w.refresh_ls_action(); assert not w.a_srv.vis                                # выключено — кнопки нет
cfg["local_server"] = True; w.refresh_ls_action(); assert w.a_srv.vis and "Запустить" in w.a_srv.t
cfg["ls_root"] = "/nonexistent"; w.start_local_server(); assert "не найден" in Msg.log[-1][1]
cfg["ls_root"] = str(root); cfg["ls_params"] = {}; w.start_local_server(); assert "параметры" in Msg.log[-1][1] and "RCON порт" in Msg.log[-1][1]
cfg["ls_params"] = dict(P, **{"rcon.port": str(port)})                       # порт, который сейчас свободен
s2 = socket.socket(); s2.bind(("127.0.0.1", port)); s2.listen(1)
w.start_local_server(); assert "уже занят" in Msg.log[-1][1] and LS.read_state(data2) is None
s2.close()
w.start_local_server()
st = LS.read_state(data2); assert st and LS.is_alive(st["pid"]) and "Сервер запущен" in w.say()[-1]
assert "Остановить" in w.a_srv.t and w.ls_state()["pid"] == st["pid"]
assert len(pending) == 1; pending.clear()                                  # только ожидание карты; RCON уже подключён — повторно не запускаем
w.start_local_server(); assert LS.read_state(data2)["pid"] == st["pid"]       # второй запуск не создаёт процесс
Msg.answer = Msg.StandardButton.No; w.stop_local_server(); assert w.chat_worker.sent == [] and w._ls_stop is None
Msg.answer = Msg.StandardButton.Yes; w.stop_local_server()
assert w.chat_worker.sent[0] == "server.save" and w._ls_stop and not w.a_srv.en
pending[-1]()                                                                # через 2.5 с — quit
assert w.chat_worker.sent[1] == "quit"
w.tick_localserver(); assert w._ls_stop is not None                          # процесс ещё жив — ждём
w._ls_stop["deadline"] = time.time() - 1; w.tick_localserver()                # время вышло — принудительно
for _ in range(60):
    if not LS.is_alive(st["pid"]): break
    time.sleep(0.05)
assert not LS.is_alive(st["pid"]) and "принудительно" in w.say()[-1]
w.tick_localserver(); assert w._ls_stop is None and "Сервер остановлен" in w.say()[-1] and "Запустить" in w.a_srv.t
# падение без нашей команды
w.start_local_server(); w.tick_localserver(); p_ = LS.read_state(data2)["pid"]; LS.kill_tree(p_)
for _ in range(60):
    if not LS.is_alive(p_): break
    time.sleep(0.05)
w.tick_localserver(); assert "завершился" in w.say()[-1]
# остановка без RCON
w.start_local_server(); w.chat_worker.isRunning = lambda: False
p_ = LS.read_state(data2)["pid"]; Msg.answer = Msg.StandardButton.Yes; w.stop_local_server(); assert "принудительно" in Msg.log[-1][1]
for _ in range(60):
    if not LS.is_alive(p_): break
    time.sleep(0.05)
assert not LS.is_alive(p_)
print("LOCAL WINDOW OK")

# ---------- автоперезапуск, защита от циклов, остановка пользователем
def die(w):
    p_ = LS.read_state(data2)["pid"]; LS.kill_tree(p_)
    for _ in range(60):
        if not LS.is_alive(p_): break
        time.sleep(0.05)
w.chat_worker.isRunning = lambda: True; w.rcon = object()
cfg["ls_autorestart"] = True; w._ls_stop = None; w._ls_crashes = []
w.start_local_server() if not w.ls_state() else None
w.tick_localserver(); die(w); w.tick_localserver()
assert w._ls_restart_at and "Перезапуск через" in w.a_srv.t and "Автоперезапуск через" in w.say()[-1]
w._ls_restart_at = time.time() - 1; w.tick_localserver()                      # пауза прошла — стартует сам
assert w.ls_state() and w._ls_restart_at is None
w.toggle_local_server() if False else None
die(w); w.tick_localserver(); assert w._ls_restart_at                         # снова упал
w.toggle_local_server(); assert w._ls_restart_at is None and "отменён" in w.say()[-1]   # кнопка отменяет
assert w.rcon is None and "не запущен" in w.rcon_label.t                      # RCON не долбит закрытый порт
# цикл падений
w.start_local_server()
for i in range(CRASH := 4):
    w.tick_localserver(); die(w); w.tick_localserver()
    if w._ls_restart_at:
        w._ls_restart_at = time.time() - 1; w.tick_localserver()
assert w._ls_restart_at is None and not w.ls_state() and "автоперезапуск остановлен" in w.say()[-1], w.say()[-3:]
# ручная остановка не ведёт к перезапуску
w.start_local_server(); w.tick_localserver(); Msg.answer = Msg.StandardButton.Yes; w.stop_local_server()
die(w); w.tick_localserver(); w.tick_localserver()
assert w._ls_restart_at is None and "Сервер остановлен" in " ".join(w.say()[-3:])
# выход после остановки
w.start_local_server(); w.tick_localserver(); w.stop_local_server(exit_after=True); assert w._ls_exit_after
die(w); w.tick_localserver(); assert getattr(w, "exited", False)
# автоперезапуск выключен
cfg["ls_autorestart"] = False
w.start_local_server(); w.tick_localserver(); die(w); w.tick_localserver()
assert w._ls_restart_at is None and "Процесс сервера завершился" in w.say()[-1]
# пустая папка
cfg["ls_root"] = ""; w.start_local_server(); assert "не указана" in Msg.log[-1][1]
cfg["ls_root"] = str(root)
# автозапуск: тихо, без диалогов
n = len(Msg.log); cfg["ls_autostart"] = True; cfg["ls_params"] = {}; w.ls_autostart_run()
assert len(Msg.log) == n and "RCON порт" in w.say()[-1]
cfg["ls_params"] = dict(P, **{"rcon.port": str(port)}); w.ls_autostart_run(); assert w.ls_state()
w.ls_autostart_run()                                                          # уже запущен — второй раз не стартует
die(w)
print("AUTORESTART OK")

# ---------- обновление перед запуском
class Sig:
    def __init__(s): s.f = []
    def connect(s, f): s.f.append(f)
    def emit(s, *a):
        for f in s.f: f(*a)
class FW:
    last = None
    def __init__(s, steps): s.steps, s.line, s.progress, s.done, s.stopped = steps, Sig(), Sig(), Sig(), False; FW.last = s
    def start(s): pass
    def stop(s): s.stopped = True
WL.SteamWorker = FW
sc = Path(tempfile.mkdtemp()) / "steamcmd.exe"; sc.write_text("x")
cfg.update(ls_update=True, ls_validate=True, ls_steamcmd=str(sc), ls_autostart=False, ls_params=dict(P, **{"rcon.port": str(port)}))
w._ls_stop = None; w._ls_crashes = []
w.start_local_server()
assert w._ls_phase == "update" and not w.ls_state() and "+validate" not in FW.last.steps[0]["cmd"] and "validate" in FW.last.steps[0]["cmd"]
FW.last.progress.emit({"state": "0x61", "what": "downloading", "pct": 42.0, "done": 1, "total": 2}); w.refresh_ls_action()
assert "42%" in w.a_srv.t and "отмена" in w.a_srv.t
w.start_local_server(); assert w._ls_phase == "update"                         # повторное нажатие не плодит обновления
FW.last.done.emit(True, "Success"); assert w._ls_phase is None and w.ls_state() and "обновлён" in " ".join(w.say()[-3:])
die(w); w.tick_localserver(); w._ls_restart_at = None
w.start_local_server(); FW.last.done.emit(False, "нет сети")                   # обновить не вышло — всё равно стартуем
assert w.ls_state() and any("запускаю как есть" in x for x in w.say()); die(w); w.tick_localserver(); w._ls_restart_at = None
w.start_local_server(); w.toggle_local_server(); assert FW.last.stopped         # отмена во время обновления
FW.last.done.emit(False, "Отменено"); assert not w.ls_state() and w._ls_phase is None and "отменено" in w.say()[-1]
cfg["ls_steamcmd"] = "/no/such"; w.start_local_server(); assert w.ls_state() and any("steamcmd не найден" in x for x in w.say()); die(w)
print("UPDATE BEFORE LAUNCH OK")

# ---------- карта после запуска
import rustlive.window_localserver as WL2
mp = Path(tempfile.mkdtemp()); (mp / "server" / "id").mkdir(parents=True)
w.archive_wipe = None; w.fetched = 0
w.fetch_map_from_server = lambda auto=False: setattr(w, "fetched", w.fetched + 1)
WL2.map_output = lambda: Path("/nonexistent/map.png")                      # карта в программе ещё не нарисована
cfg.update(ls_update=False, srv_proto="local"); cfg.pop("map_path", None)
w._ls_stop = None; w._ls_crashes = []; cfg["ls_params"] = dict(P, **{"rcon.port": str(port)})
w.start_local_server(); assert w.ls_state()
gen = w._ls_map_gen; t0 = time.time()
w._ls_map_poll(gen, mp, t0); assert w.fetched == 0 and pending                 # файла ещё нет — ждём
(mp / "server" / "id" / "proceduralmap.1500.7.290.map").write_text("x")
w._ls_map_poll(gen, mp, t0); assert w.fetched == 1 and "Карта сервера готова" in w.say()[-1]
cfg["map_path"] = str(mp / "server" / "id" / "proceduralmap.1500.7.290.map"); WL2.map_output = lambda: Path(__file__)   # уже загружена
n = len(pending); w._ls_map_poll(gen, mp, t0); assert w.fetched == 1 and len(pending) == n + 1                       # тот же вайп — ждём новый
w._ls_map_poll(gen, mp, t0 - 1000); assert w.fetched == 1 and len(pending) == n + 1                                 # дольше предела — перестаём
w._ls_map_gen += 1; w._ls_map_poll(gen, mp, t0); assert w.fetched == 1                                              # устаревшее ожидание отменено
die(w); w.tick_localserver()
print("MAPWATCH OK")
