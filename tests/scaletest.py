"""Масштабирование БД (схема 6): счётчики pstat/wipe_stats, суммы Heatmap, дочитываемые карточки,
summary в фоне, бэкапы VACUUM INTO с ротацией. Везде сверка «новое == старый способ по events/heat»."""
import sys, os, random, tempfile, datetime, sqlite3, glob, time, threading
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)) + "/stubs")
sys.path.insert(0, sys.argv[1])
from pathlib import Path
from rustlive.stats import StatsDB, Replay, rotate_backups
from rustlive.heat import HEAT_CELL_CAP, day_int

rnd = random.Random(11)
T0 = datetime.datetime(2026, 9, 3, 19, 0).timestamp()
players = [(f"7656119800000{i:04d}", f"Игрок{i}") for i in range(25)]


def line(ts):
    sid, name = rnd.choice(players)
    sid2, name2 = rnd.choice(players)
    ip = f"10.0.{rnd.randint(0, 3)}.{rnd.randint(1, 9)}"
    pos = f"({rnd.randint(-900, 900)}, 3, {rnd.randint(-900, 900)})"
    r = rnd.random()
    if r < .18: return f"{ip}:5{rnd.randint(1000, 9999)}/{sid}/{name} joined [windows/{sid}]"
    if r < .34: return f"{ip}:5{rnd.randint(1000, 9999)}/{sid}/{name} disconnecting: disconnect"
    if r < .40: return f"{name}[{sid}] has spawned"
    if r < .58: return f"{name}[{sid}] was killed by {name2}[{sid2}] at {pos}"          # PvP (или суицид при sid==sid2)
    if r < .64: return f"Scientist[1234567] was killed by {name}[{sid}] at {pos}"        # игрок убил NPC
    if r < .70: return f"{name}[{sid}] was killed by Scientist[7654321] at {pos}"        # NPC убил игрока
    if r < .76: return f"{name}[{sid}] died (Hunger)"
    if r < .82 and sid != sid2: return f'[PlayerReport] {name}[{sid}] reported {name2}[{sid2}] - "[cheat] x"'
    if r < .86: return f"Saved {rnd.randint(10000, 99999):,} ents, cache(1), serialization(2), write(3), disk(4)."
    if r < .90: return "[event] assets/prefabs/npc/cargo plane/cargo_plane.prefab"
    if r < .93: return "Server startup complete"
    return f"Kicking {ip}:5{rnd.randint(1000, 9999)}/{sid}/{name} (Kicked: AFK)"


def feed(db, ts, n, seed_at=None, seed="222"):
    for step in range(n):
        ts += rnd.randint(20, 2000)
        if seed_at is not None and step == seed_at:
            db.note_seed(ts, seed, 3750)
            ts += 5
        db.apply_live(ts, [line(ts) for _ in range(rnd.randint(1, 3))])
    return ts


# ---------- старая (схема 5) сводка: прямо по events — эталон ----------
def old_summary(db, sc, sp, names):
    def q(sql, extra=()):
        return db.execute(sql.replace("{sc}", sc), list(extra) + sp).fetchall()
    pvp = "kind='kill' AND a IS NOT NULL AND b IS NOT NULL AND a!=b AND {sc}"
    kills_by = dict(q(f"SELECT b, COUNT(*) FROM events WHERE {pvp} GROUP BY b"))
    pdeaths_by = dict(q(f"SELECT a, COUNT(*) FROM events WHERE {pvp} GROUP BY a"))
    deaths_by = dict(q("SELECT a, COUNT(*) FROM events WHERE kind IN ('kill','died') AND a IS NOT NULL AND {sc} GROUP BY a"))
    npc = q("SELECT COUNT(*) FROM events WHERE kind='kill' AND a IS NULL AND b IS NOT NULL AND {sc}")[0][0]
    n_players = db.execute("SELECT COUNT(*) FROM (SELECT a AS s FROM events WHERE a IS NOT NULL AND " + sc +
                           " UNION SELECT b FROM events WHERE b IS NOT NULL AND " + sc + ")", sp + sp).fetchone()[0]
    return {"kills": sum(kills_by.values()), "deaths": sum(deaths_by.values()), "npc": npc, "n_players": n_players,
            "kills_by": kills_by, "pdeaths_by": pdeaths_by, "deaths_by": deaths_by}


def check_summary(db, label):
    with db.lock:
        sc, sp = db._scope()
        old = old_summary(db.db, sc, sp, db.names)
    new = db.summary_now()
    for k in ("kills", "deaths", "npc", "n_players"):
        assert new[k] == old[k], f"{label}: {k} {new[k]} != {old[k]}"
    exp_top = sorted(((s, n) for s, n in old["kills_by"].items()), key=lambda r: (-r[1], r[0]))[:10]
    assert [(r[0], r[2]) for r in new["top_kills"]] == exp_top, f"{label}: top_kills"
    exp_d = sorted(((s, n) for s, n in old["deaths_by"].items()), key=lambda r: (-r[1], r[0]))[:10]
    assert [(r[0], r[2]) for r in new["top_deaths"]] == exp_d, f"{label}: top_deaths"
    return new


def derived_dump(db):
    with db.lock:
        return (db.db.execute("SELECT * FROM pstat ORDER BY 1, 2").fetchall(),
                db.db.execute("SELECT * FROM wipe_stats ORDER BY 1").fetchall())


def fresh_card(db, sid):
    """Карточка полным проходом (как до схемы 6)."""
    with db.lock:
        sc, sp = db._scope()
        cur = db.current_wipe()
        coord = db.view_wipe if db.view_wipe is not None else (cur["id"] if cur else None)
        rows = db.db.execute(f"{Replay.SELECT} WHERE (a=? OR b=?) AND {sc} ORDER BY ts, id", [sid, sid] + sp).fetchall()
    rep = Replay(coord)
    for r in rows:
        rep.apply(r)
    return rep.players.get(sid)


work = Path(tempfile.mkdtemp())
db = StatsDB(work / "s.db")
db.note_seed(T0 - 60, "111", 3750)
last = feed(db, T0, 700, seed_at=350)

# ---------- 1. счётчики: инкрементально == пересчёт ----------
inc = derived_dump(db)
db.rebuild_derived()
assert derived_dump(db) == inc and inc[0] and inc[1], "pstat/wipe_stats: инкрементально != пересчёт"
with db.lock:
    old_counts = {w: (n, lo, hi) for w, n, lo, hi in db.db.execute(
        "SELECT wipe_id, COUNT(*), MIN(ts), MAX(ts) FROM events WHERE ts > 0 GROUP BY wipe_id")}
    old_bounds = db.db.execute("SELECT MIN(ts), MAX(ts) FROM events WHERE ts > 0").fetchone()
assert db.wipe_event_counts() == old_counts, "wipe_event_counts"
assert db.date_bounds() == (datetime.date.fromtimestamp(old_bounds[0]), datetime.date.fromtimestamp(old_bounds[1]))
print("COUNTERS OK;", len(inc[0]), "pstat")

# ---------- 2. сводка по всем видам периода ----------
wid1, wid2 = db.wipes[0]["id"], db.wipes[-1]["id"]
for per in ("current", None, ("wipe", wid1), ("range", T0 + 3600 * 10, T0 + 3600 * 200)):
    db.set_period(per)
    check_summary(db, f"period={per}")
print("SUMMARY OK")

# ---------- 3. summary() в фоне: None -> ready_cb -> результат ----------
got = threading.Event()
db.ready_cb = lambda what: got.set() if what == "summary" else None
db.set_period(None)
db._sum_cache = None
first = db.summary()
assert first is None, "новый период: сразу результата нет (считается в фоне)"
assert got.wait(10), "ready_cb не пришёл"
bg = db.summary()
assert bg is not None and bg["kills"] == db.summary_now()["kills"], "фоновая сводка != прямой"
got.clear()
feed(db, last, 5)                                        # данные меняются: пока не прошёл TTL — прежний результат
assert db.summary() is bg, "в пределах SUMMARY_TTL отдаётся прошлый результат"
db._sum_cache = (db._sum_cache[0], bg, -1, 0.0)          # TTL истёк
assert db.summary() is bg and got.wait(10), "по истечении TTL — прошлый результат и пересчёт в фоне"
assert db.summary()["kills"] == db.summary_now()["kills"]
db.ready_cb = None
print("SUMMARY BG OK")

# ---------- 4. карточки: дочитывание == полный проход ----------
ts = last + 100
for per in ("current", None, ("range", T0, T0 + 3600 * 300)):
    db.set_period(per)
    for sid, _n in players[:8]:
        db.get(sid)                                       # кэш заполнен
    ts = feed(db, ts + 10, 60)                            # новые события
    for sid, _n in players[:8]:
        a, b = db.get(sid), fresh_card(db, sid)
        assert a == b, f"карточка {sid} period={per}: дочитывание != полный проход"
# «событие из прошлого» (ts меньше прочитанного) -> карточка пересчитывается заново
db.set_period(None)
sid0 = players[0][0]
db.get(sid0)
db.apply_live(ts - 5000, [f"{players[0][1]}[{sid0}] died (Cold)"])
assert db.get(sid0) == fresh_card(db, sid0), "событие из прошлого"
# перестройка данных (граница вайпа) -> epoch, карточка заново
db.get(sid0)
assert db.split_wipe(T0 + 3600 * 30) is None or True
assert db.get(sid0) == fresh_card(db, sid0), "после split_wipe"
print("CARDS OK")

# ---------- 5. Heatmap: суммы == старый запрос по heat ----------
def old_heat(dbx, wipe_id, t1=None, t2=None, idle=False, sid=None):
    col = "n" if idle else "mv"
    sql = f"SELECT cx, cz, SUM(MIN({col}, {HEAT_CELL_CAP})) FROM heat WHERE wipe_id=?"
    args = [wipe_id]
    if sid:
        sql += " AND sid=?"
        args.append(sid)
    if t1 is not None:
        sql += " AND day BETWEEN ? AND ?"
        args += [day_int(t1), day_int(t2 - 1)]
    sql += f" GROUP BY cx, cz HAVING SUM({col}) > 0"
    with dbx.lock:
        return {(cx, cz): v for cx, cz, v in dbx.db.execute(sql, args)}

h = StatsDB(work / "h.db")
h.note_seed(T0, "333", 3000)
pos = {s: [rnd.uniform(-300, 300), rnd.uniform(-300, 300)] for s, _ in players}
t = T0 + 10
for step in range(3000):                                   # ~3,5 суток по 100 с; клетки многократно upsert-ятся
    t += 100
    pl = []
    for s, _ in players[:15]:
        p = pos[s]
        if rnd.random() < .6:
            p[0] += rnd.uniform(-20, 20); p[1] += rnd.uniform(-20, 20)
        pl.append({"steam_id": s, "x": p[0], "z": p[1]})
    h.heat_sample(t, pl, 3000)
    if step % 37 == 0:
        h.heat_flush(True)
h.heat_flush(True)
# сброс позиций: обычно раз в HEAT_FLUSH, пока Heatmap на экране — раз в HEAT_LIVE_FLUSH
from rustlive.heat import HEAT_FLUSH, HEAT_LIVE_FLUSH
h._heat_t = 0
assert h.heat_sample(t + 100, [{"steam_id": players[0][0], "x": 1.0, "z": 2.0}], 3000) is True, "замер снят -> True"
assert h.heat_sample(t + 101, [{"steam_id": players[0][0], "x": 9.0, "z": 2.0}], 3000) is False, "чаще HEAT_INTERVAL -> False"
h._heat_flushed = time.time() - HEAT_LIVE_FLUSH - 1
v0 = h.heat_version
h.heat_flush()
assert h.heat_version == v0, "обычный режим: рано сбрасывать"
h.heat_flush(every=HEAT_LIVE_FLUSH)
assert h.heat_version == v0 + 1, "Heatmap на экране: сброс через HEAT_LIVE_FLUSH"
assert HEAT_LIVE_FLUSH < HEAT_FLUSH
w = h.current_wipe()["id"]
# путь между замерами: быстрый игрок не оставляет дыр, телепорт не рисует линию
from rustlive.heat import heat_path, heat_cell, HEAT_INTERVAL
import math as _m
for (x0, z0, x1, z1) in ((0, 0, 200, 0), (-300, -40, 120, 260), (500, 500, 380, 310), (10, 10, 12, 11), (0, 0, 75, 75)):
    pth = heat_path(x0, z0, x1, z1, 3000)
    c0 = heat_cell(x0, z0, 3000)
    assert (not pth and heat_cell(x1, z1, 3000) == c0) or pth[-1] == heat_cell(x1, z1, 3000), "конец пути"
    prev = c0
    for c in pth:
        assert abs(c[0] - prev[0]) + abs(c[1] - prev[1]) == 1, "соседние клетки без пропусков"
        prev = c
    for k in range(1, 200):                                # все точки отрезка лежат в клетках пути
        q = heat_cell(x0 + (x1 - x0) * k / 200, z0 + (z1 - z0) * k / 200, 3000)
        assert q == c0 or q in pth, ("пропущена клетка", (x0, z0, x1, z1), q)
f = StatsDB(work / "f.db")
f.note_seed(T0, "444", 3000)
fast, tp = players[0][0], players[1][0]
tt = T0 + 50
for i in range(6):                                         # бег: 55 м за замер (> 2 клеток)
    f._heat_t = 0
    f.heat_sample(tt + i * HEAT_INTERVAL, [{"steam_id": fast, "x": -200 + 55.0 * i, "z": 7.0},
                                           {"steam_id": tp, "x": -900.0 if i < 3 else 900.0, "z": 400.0}], 3000)
f.heat_flush(True)
fw = f.current_wipe()["id"]
cells = f.heat_move(fw, sid=fast)
row = sorted(cx for cx, _cz in cells)
assert row == list(range(row[0], row[-1] + 1)) and len(row) >= 11, f"дыры в пути бегущего: {row}"
tpc = f.heat_move(fw, sid=tp)
assert len(tpc) <= 2, f"телепорт нарисовал линию: {len(tpc)} клеток"
assert f.heat_move(fw) == old_heat(f, fw), "суммы с достроенным путём"
f.close()
print("HEAT PATH OK")
for idle in (False, True):
    assert h.heat_move(w, idle=idle) == old_heat(h, w, idle=idle), f"heat_wipe idle={idle}"
    d1, d2 = T0 + 86400, T0 + 86400 * 2.5
    assert h.heat_move(w, d1, d2, idle) == old_heat(h, w, d1, d2, idle), f"heat_day idle={idle}"
    s1 = players[3][0]
    assert h.heat_move(w, idle=idle, sid=s1) == old_heat(h, w, idle=idle, sid=s1), "heat игрока"
with h.lock:
    capped = h.db.execute(f"SELECT COUNT(*) FROM heat WHERE n > {HEAT_CELL_CAP}").fetchone()[0]
assert capped > 0, "в тесте должны быть клетки сверх HEAT_CELL_CAP (проверка ограничения в суммах)"
# миграция 5 -> 6: суммы восстанавливаются из heat, pstat/wipe_stats — из events
ref_h = h.heat_move(w)
h.close()
c = sqlite3.connect(str(work / "h.db"), isolation_level=None)
for tr in ("heat_agg_ins", "heat_agg_upd"):
    c.execute(f"DROP TRIGGER {tr}")
for tb in ("heat_wipe", "heat_day", "pstat", "wipe_stats"):
    c.execute(f"DROP TABLE {tb}")
c.execute("PRAGMA user_version=5")
c.close()
h = StatsDB(work / "h.db")
assert h.heat_move(w) == ref_h, "миграция: heat_wipe не восстановлен"
assert glob.glob(str(work / "backups" / "pre-schema-v5-*.db")), "нет копии перед миграцией 5 -> 6"
# удаление: суммы чистятся вместе с heat
h.clear(w)
with h.lock:
    for tb in ("heat", "heat_wipe", "heat_day"):
        assert h.db.execute(f"SELECT COUNT(*) FROM {tb}").fetchone()[0] == 0, f"clear: {tb} не пуст"
h.close()
print("HEAT OK; клеток", len(ref_h))

# ---------- 6. бэкапы: VACUUM INTO, .part, ротация ----------
bdir = work / "backups"
for f in bdir.glob("*"):
    f.unlink()
for i in range(12):
    (bdir / f"stats2-20260101-0000{i:02d}-auto.db").write_bytes(b"x")
    (bdir / f"stats2-20260101-0000{i:02d}-before-clear.db").write_bytes(b"x")
    (bdir / f"stats2-20260101-0000{i:02d}-manual.db").write_bytes(b"x")
    (bdir / f"pre-schema-v5-20260101-0000{i:02d}.db").write_bytes(b"x")
(bdir / "stats2-20260101-000000-auto.db.part").write_bytes(b"x")
dst = db.backup("before-clear")
chk = sqlite3.connect(str(dst))
assert chk.execute("SELECT COUNT(*) FROM events").fetchone()[0] > 0, "копия пустая"
chk.close()
names = sorted(p.name for p in bdir.iterdir())
assert len([n for n in names if n.endswith("-before-clear.db")]) == 5, "before-clear: ротация"
assert dst.name in names, "свежая копия удалена ротацией"
assert len([n for n in names if n.endswith("-auto.db")]) == 7, "auto: ротация"
assert len([n for n in names if n.endswith("-manual.db")]) == 12, "ручные копии не трогаем"
assert len([n for n in names if n.startswith("pre-schema-")]) == 3, "pre-schema: ротация"
assert "pre-schema-v5-20260101-000011.db" in names, "pre-schema: оставлены не самые свежие"
db.close()
# автобэкап при открытии: в фоне, остатки .part удаляются
for f in bdir.glob("*-auto.db"):
    f.unlink()
db2 = StatsDB(work / "s.db")
assert db2._bk_thread is not None, "автобэкап не запущен"
db2._bk_thread.join(30)
assert not list(bdir.glob("*.part")), "остался .part"
today = time.strftime("%Y%m%d")
assert glob.glob(str(bdir / f"stats2-{today}-*-auto.db")), "нет автобэкапа за сегодня"
db2.close()
db3 = StatsDB(work / "s.db")                         # второй раз за день — без копии
assert db3._bk_thread is None
db3.close()
print("BACKUP OK")

print("SCALE TEST OK")
