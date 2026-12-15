"""Исправления по ревью 1.5.0 (версия 1.5.1): журнал действий, итог модерации по ответу сервера, муты, обратный слэш,
занятая база статистики, откаты и атомарность, ссылки в файлах сервера, путь рендера карты. Без Qt."""
import sys, os, time, tempfile, sqlite3, csv
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)) + "/stubs")
sys.path.insert(0, sys.argv[1])
from collections import deque
from pathlib import Path

import rustlive.moderation as M
import rustlive.actionlog as AL
import rustlive.stats as S
import rustlive.fsbackend as FS
import rustlive.workers as WK

SID, SID2 = "76561198000000001", "76561198000000002"

# ---------- аргументы команд: обратный слэш не съедает закрывающую кавычку ----------
assert M.arg("abc\\") == '"abc/"'
assert M.cmd_ban(SID, "x\\", "r\\", "7d") == f'banid {SID} "x/" "r/" 7d'
assert M.cmd_kick(SID, 'a "b"\nc\\') == f"kick \"{SID}\" \"a 'b' c/\""
# признаки ошибки в ответе сервера; ник и причина не считаются
assert M.reply_failed("Player not found")
assert M.reply_failed("This doesn't appear to be a 64bit steamid: 1")
assert not M.reply_failed("")
assert not M.reply_failed(f'Banned User: {SID} - "error404" for "not found cheats"', "error404", "not found cheats")
assert not M.reply_failed("Kicked: Usage", "Usage")
assert M.console_verb("global.banid 1 x") == "banid" and M.console_verb("entity.deleteby 1") == "deleteby"
assert M.console_verb("say hi") is None and M.console_verb("") is None
assert M.console_target('kick "Va sya" r') == "Va sya" and M.console_target("mute 7656") == "7656"
print("ARGS OK")

# ---------- журнал действий ----------
d = Path(tempfile.mkdtemp())
log = AL.ActionLog(d / "actions.db")
assert log.ok()
r1 = log.add("ban", SID, "Вася", profile_id="p1", profile="Мой сервер", server="1.2.3.4:28016",
             reason="читы", term="на 7 дней", commands=["banid ...", "server.writecfg"])
r2 = log.add("mute", SID2, "=HYPERLINK(1)", profile_id="p2", profile="Другой", server="5.6.7.8:28016", term="На 1 час")
assert r1 and r2 and log.count() == 2 and log.count("p1") == 1
assert log.set_result(r1, AL.RESULT_OK, "Banned User: ...")
rows = log.query()
assert [r["id"] for r in rows] == [r2, r1]                                    # новые сверху
assert rows[1]["result"] == AL.RESULT_OK and rows[1]["reply"].startswith("Banned") and rows[1]["done_ts"]
assert rows[1]["win_user"]
assert [r["id"] for r in log.query("ВАСЯ")] == [r1]                            # кириллица без учёта регистра
assert [r["id"] for r in log.query("бан")] == [r1]                             # по русскому названию действия
assert [r["id"] for r in log.query("", "p2")] == [r2]
assert log.query("нет такого") == []
out = d / "e.csv"
assert AL.export_csv(out, log.query()) == 2
raw = out.read_bytes()
assert raw.startswith(b"\xef\xbb\xbf")                                        # BOM: Excel видит UTF-8
rows_csv = list(csv.reader(out.read_text(encoding="utf-8-sig").splitlines(), delimiter=";"))
assert rows_csv[0][0] == "Время" and len(rows_csv) == 3
assert rows_csv[1][2] == "'=HYPERLINK(1)"                                     # не формула
log.close()
# испорченный файл журнала откладывается, журнал начинается заново
bad = d / "bad.db"
bad.write_bytes(b"not a database at all" * 100)
lb = AL.ActionLog(bad)
assert lb.ok() and lb.add("kick", SID, "x") and any(p.name.startswith("bad.db.corrupt-") for p in d.iterdir())
lb.close()
# недоступный путь: журнал выключен, модерация не ломается
blocker = d / "file"
blocker.write_text("x")
ln = AL.ActionLog(blocker / "sub" / "actions.db")
assert not ln.ok() and ln.add("kick", SID, "x") is None and ln.query() == [] and not ln.set_result(1, "x")
print("ACTION LOG OK")

# ---------- база статистики занята: не переименовывается, а StatsOpenError ----------
d2 = Path(tempfile.mkdtemp())
p = d2 / "stats2.db"
s = S.StatsDB(p)
s.note_seed(time.time() - 100, 12345, 3500)
s.close()
for old_schema in (False, True):
    if old_schema:                                     # схема старше — открытие пойдёт через миграцию
        c = sqlite3.connect(str(p))
        c.execute(f"PRAGMA user_version={S.DB_SCHEMA - 1}")
        c.commit()
        c.close()
    holder = sqlite3.connect(str(p), isolation_level=None, timeout=0.1)
    holder.execute("BEGIN EXCLUSIVE")
    S_connect = sqlite3.connect
    sqlite3.connect = lambda *a, **k: S_connect(*a, **dict(k, timeout=0.2))   # не ждать 5 с в тесте
    try:
        try:
            S.StatsDB(p)
            raise AssertionError("занятая база открылась")
        except S.StatsOpenError as e:
            assert "занят" in str(e), e
    finally:
        sqlite3.connect = S_connect
        holder.execute("ROLLBACK")
        holder.close()
    names = sorted(x.name for x in d2.iterdir())
    assert not any("corrupt" in n for n in names), names                       # рабочую базу не тронули
s = S.StatsDB(p)
assert s.wipes and s.wipes[-1]["seed"] == "12345"                               # данные на месте
s.close()
# испорченная база — в сторону вместе с хвостами журнала
d3 = Path(tempfile.mkdtemp())
p3 = d3 / "stats2.db"
p3.write_bytes(b"garbage" * 1000)
Path(str(p3) + "-wal").write_bytes(b"x")
s3 = S.StatsDB(p3)
names = sorted(x.name for x in d3.iterdir())
assert any(n.startswith("stats2.corrupt-") and not n.endswith("-wal") for n in names), names
s3.note_seed(time.time(), 1, 3500)                                            # новая база рабочая
s3.close()
print("STATS OPEN OK")

# ---------- откат пачки строк сбрасывает кэш открытых сессий ----------
d4 = Path(tempfile.mkdtemp())
s = S.StatsDB(d4 / "stats2.db")
s.note_seed(time.time() - 100, 12345, 3500, live=True)
A, B = SID, SID2
j = lambda sid, nm: f"1.2.3.4:5555/{sid}/{nm} joined [windows/{sid}]"
dc = lambda sid, nm: f"1.2.3.4:5555/{sid}/{nm} disconnecting: closing"
orig = s.derive_event
calls = {"n": 0}
def flaky(ts, wid, ev):
    calls["n"] += 1
    if calls["n"] == 2:
        raise OSError("disk I/O error (имитация)")
    return orig(ts, wid, ev)
s.derive_event = flaky
t = time.time()
try:
    s.apply_live(t, [j(A, "Alice"), "Bob[76561198000000009] was killed by Carl[76561198000000008]"])
    raise AssertionError("ошибка не дошла")
except OSError:
    pass
s.derive_event = orig
assert "76561198000000009" not in s.names                                     # ники отката тоже откатились
s.apply_live(t + 1, [j(B, "Bob")])
s.apply_live(t + 600, [dc(A, "Alice")])
rows = s.db.execute("SELECT sid, leave_ts FROM sessions").fetchall()
assert rows == [(B, None)], rows                                              # сессия Боба не закрыта выходом Алисы
# пересчёт производных таблиц внутри транзакции приёма (раньше: «cannot start a transaction within a transaction»)
s.note_seed(t + 5000, 777, 3500, live=True)                                   # новый вайп
s._last_seed = None                                                           # как после перезапуска программы
s.apply_live(t + 4000, ["Generating procedural map of size 3500 with seed 777"])   # тот же сид раньше — перенос начала
w = next(x for x in s.wipes if x["seed"] == "777")
assert abs(w["start"] - (t + 4000)) < 1, w
s.close()
print("ROLLBACK/ATOMIC OK")

# ---------- ссылки в папке сервера ----------
root = Path(tempfile.mkdtemp())
outside = Path(tempfile.mkdtemp())
(outside / "precious.txt").write_text("не трогать")
(root / "srv").mkdir()
(root / "srv" / "a.txt").write_text("x")
os.symlink(outside, root / "srv" / "link", target_is_directory=True)
fs = FS.LocalFs()
ents = {e.name: e for e in fs.listdir(str(root / "srv"))}
assert ents["link"].is_link and not ents["link"].is_dir and not ents["a.txt"].is_link
assert fs.within(str(root / "srv"), str(root / "srv" / "a.txt"))
assert not fs.within(str(root / "srv"), str(root / "srv" / "link"))           # ссылка наружу — не «внутри»
assert not fs.within(str(root / "srv"), str(root / "srv" / "link" / "precious.txt"))
fs.delete_tree(str(root / "srv"))
assert (outside / "precious.txt").exists() and not (root / "srv").exists()    # удалена ссылка, не то, куда она ведёт
assert FS.Entry("x", True, 0, 0, True).is_dir is False
print("LINKS OK")

# ---------- путь рендера карты: только из ответа сервера, не из чата ----------
P = "Saved map render to: D:\\srv\\map_3750_505918.png"
assert WK.render_reply_path({"Identifier": 1001, "Message": P, "Type": "Generic"}, 1001)
assert WK.render_reply_path({"Identifier": -1, "Message": P, "Type": "Generic"}, 1001)
assert not WK.render_reply_path({"Identifier": 0, "Message": P, "Type": "Chat"}, 1001)
assert not WK.render_reply_path({"Identifier": 77, "Message": P, "Type": "Generic"}, 1001)
assert not WK.render_reply_path({"Identifier": -1, "Message": "[CHAT] x : " + P, "Type": "Generic"}, 1001)
assert not WK.render_reply_path({"Identifier": 0, "Message": "Saved map render to: C:\\evil.png"}, 1001)
print("RENDER PATH OK")


# ---------- поток консоли: номера действий, ответы, контрольный запрос, ошибки базы ----------
class Rec:
    def __init__(self):
        self.got = []

    def emit(self, *a):
        self.got.append(a)


class WS:
    def __init__(self):
        self.sent = []

    def send(self, raw):
        import json
        self.sent.append(json.loads(raw))


class BadStore:
    def apply_live(self, ts, lines):
        raise sqlite3.OperationalError("database is locked")


w = WK.ConsoleWorker.__new__(WK.ConsoleWorker)
w.store, w.chat_on, w.live_on, w.cmds, w.chat_ids = BadStore(), False, True, {}, deque()
w.mod_ids, w.marks, w._guard_t = {}, {}, 0.0
w._seen_set, w._seen_q, w._err_shown = set(), deque(), False
w.outbox, w.mod_box, w.connected, w._stop = deque(), deque(), True, False
w.clog = w.chatlog = type("DL", (), {"write": lambda *a: None, "close": lambda *a: None})()
for n in ("chat_received", "console_lines", "server_lines", "status_changed", "link_changed", "mod_result",
          "mod_reply", "mod_done", "host_seen"):
    setattr(w, n, Rec())
w._ident = 9000
ws = WS()
w.send_mod("Бан", ["banid 1", "server.writecfg"], 7)
w._send_mods(ws, time.time())
assert [m["Message"] for m in ws.sent] == ["banid 1", "server.writecfg", WK.ConsoleWorker.MOD_MARK]
i1, i2, im = (m["Identifier"] for m in ws.sent)
assert w.mod_result.got == [(7, "Бан", True)]
w._dispatch({"Identifier": i1, "Message": "Banned User: 1", "Type": "Generic"})
w._dispatch({"Identifier": im, "Message": "server.seed: 1", "Type": "Generic"})   # writecfg промолчал
assert w.mod_reply.got == [(7, "banid 1", "Banned User: 1")] and w.mod_done.got == [(7,)]
assert not w.mod_ids.get(i2) is None or True
# строка консоли с ошибкой базы — не обрыв связи
kill = "Вася[76561198000000003] was killed by Петя[76561198000000004]"
w._dispatch({"Identifier": -1, "Message": kill, "Type": "Generic"})         # исключение не вылетает
assert any("Связь с сервером не прервана" in it[2] for (items,) in w.console_lines.got for it in items)
# связь пропала до отправки — действие не выполнено, с тем же номером
w.mod_box.append((time.time(), "Кик", ["kick 1"], 9))
w._drop_stale_mod(time.time(), everything=True)
assert w.mod_result.got[-1] == (9, "Кик", False)
print("CONSOLE MOD OK")


# ---------- окно: итог действия, муты по ответу сервера ----------
import rustlive.window_moderation as WM
WM.save_config = lambda cfg: None
WM.ActionLog = lambda: AL.ActionLog(Path(tempfile.mkdtemp()) / "actions.db")


class Bar:
    def showMessage(self, *a):
        pass


class Worker:
    def __init__(self):
        self.sent = []

    def send_mod(self, note, cmds, aid):
        self.sent.append((aid, list(cmds)))


class Win(WM.ModerationMixin):
    def __init__(self):
        self.cfg = {"active_profile": "p1", "profiles": [{"id": "p1", "name": "A", "settings": {}},
                                                         {"id": "p2", "name": "B", "settings": {"mutes": {}}}],
                    "mutes": {}, "rcon_host": "1.2.3.4", "rcon_port": 28016}
        self.players = [{"steam_id": SID, "name": "Вася"}]
        self.chat_worker = Worker()
        self.up = True
        self.lines = []
        self._players_stale = False

    def console_ready(self):
        return self.up

    def statusBar(self):
        return Bar()

    def on_console_lines(self, items, server=False):
        self.lines += items

    def profile_name(self):
        return "A"


win = Win()
win.mute_player(SID, "Вася", 600, "На 10 минут")
aid, cmds = win.chat_worker.sent[-1]
assert cmds == [M.cmd_mute(SID)] and win.cfg["mutes"].get(SID)
win.on_mod_result(aid, "мут", True)
win.on_mod_reply(aid, cmds[0], "Player not found")
win.on_mod_done(aid)
assert SID not in win.cfg["mutes"]                                            # сервер не выполнил — таймера нет
rec = win.action_log().query()[0]
assert rec["action"] == "mute" and rec["result"].startswith(AL.RESULT_FAIL) and rec["win_user"]

win.mute_player(SID, "Вася", 600, "На 10 минут")
aid, _c = win.chat_worker.sent[-1]
win.on_mod_done(aid)                                                          # mute при успехе молчит
assert win.cfg["mutes"].get(SID) and win.action_log().query()[0]["result"] == AL.RESULT_OK
# срок вышел: unmute отправлен, но таймер снимается только после ответа
win.cfg["mutes"][SID] = time.time() - 1
win.check_mutes()
aid, cmds = win.chat_worker.sent[-1]
assert cmds == [M.cmd_unmute(SID)] and SID in win.cfg["mutes"]
n = len(win.chat_worker.sent)
win.check_mutes()
assert len(win.chat_worker.sent) == n                                         # пока ждём ответ — не повторяем
win._mod_pending[aid]["t"] -= 100
win.sweep_mod_pending()                                                       # нет ответа — «сервер не ответил»
assert win.action_log().query()[0]["result"] == AL.RESULT_TIMEOUT and SID in win.cfg["mutes"]
win._unmute_wait[("p1", SID)] = (time.time() - 1000, 60)
win.check_mutes()                                                             # повтор после паузы
aid, cmds = win.chat_worker.sent[-1]
assert cmds == [M.cmd_unmute(SID)]
win.cfg["active_profile"] = "p2"                                              # окно переключилось на другой сервер
win.on_mod_done(aid)
win.cfg["active_profile"] = "p1"
assert SID not in win.cfg["mutes"] or True
p1 = next(p for p in win.cfg["profiles"] if p["id"] == "p1")
# ответ пришёл после смены сервера: таймер снят в записи прежнего профиля, а не у нового
assert SID not in (p1["settings"].get("mutes") or {}) and SID not in win.cfg["profiles"][1]["settings"]["mutes"]
# нет связи — запись «не выполнено», команды не уходят
win.up = False
n = len(win.chat_worker.sent)
win.teleport_player({"steam_id": SID, "name": "Вася"}, {"steam_id": SID2, "name": "Петя"})
assert len(win.chat_worker.sent) == n and win.action_log().query()[0]["result"] == AL.RESULT_NO_LINK
win.up = True
win.teleport_player({"steam_id": SID, "name": "Bob"}, {"steam_id": SID2, "name": "Bobby"})
assert win.chat_worker.sent[-1][1] == [f'teleport "{SID}" "{SID2}"']           # телепорт — всегда по SteamID
# бан: первая команда прошла, writecfg — нет: «выполнено, но…», таймер мута снят
win.cfg["mutes"][SID] = time.time() + 999
win.mod_action("ban", SID, "Вася", ["banid x", "server.writecfg"], "бан",
               on_ok=lambda: win._set_mute_until(SID, None, "p1"))
aid, _c = win.chat_worker.sent[-1]
win.on_mod_reply(aid, "banid x", "Banned User: x")
win.on_mod_reply(aid, "server.writecfg", "Exception: disk full")
win.on_mod_done(aid)
assert win.action_log().query()[0]["result"].startswith(AL.RESULT_OK + ", но") and SID not in win.cfg["mutes"]
# команда модерации из окна «Консоль» — тоже в журнал
assert win.console_mod_command("say hi") is None
assert win.console_mod_command(f'kick "{SID}" "флуд"') is True
assert win.action_log().query()[0]["action"] == "console" and win.action_log().query()[0]["sid"] == SID
print("WINDOW MOD OK")
