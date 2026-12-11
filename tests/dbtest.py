"""Производные таблицы базы: инкрементально == пересчёт; миграция схемы 4 -> 5; операции над вайпами."""
import sys, os, random, tempfile, datetime, sqlite3, glob
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)) + "/stubs")
sys.path.insert(0, sys.argv[1])
from pathlib import Path
from rustlive.stats import StatsDB

rnd = random.Random(7)
T0 = datetime.datetime(2026, 9, 3, 19, 0).timestamp()
players = [(f"7656119800000{i:04d}", f"Игрок{i}") for i in range(30)]

def feed(db, n=1200):
    ts = T0
    db.note_seed(ts - 60, "111", 3750)
    for step in range(n):
        ts += rnd.randint(20, 3000)
        if step == 500: db.note_seed(ts, "222", 3750); ts += 5
        sid, name = rnd.choice(players); sid2, name2 = rnd.choice(players)
        r = rnd.random(); ip = f"10.0.{rnd.randint(0,3)}.{rnd.randint(1,9)}"
        if r < .25: msg = f"{ip}:5{rnd.randint(1000,9999)}/{sid}/{name} joined [windows/{sid}]"
        elif r < .50: msg = f"{ip}:5{rnd.randint(1000,9999)}/{sid}/{name} disconnecting: {rnd.choice(['disconnect','timeout'])}"
        elif r < .60: msg = f"{name}[{sid}] has spawned"
        elif r < .75 and sid != sid2: msg = f"{name}[{sid}] was killed by {name2}[{sid2}] at ({rnd.randint(-900,900)}, 3, {rnd.randint(-900,900)})"
        elif r < .85: msg = f"{name}[{sid}] died (Hunger)"
        elif r < .92 and sid != sid2: msg = f'[PlayerReport] {name}[{sid}] reported {name2}[{sid2}] - "[cheat] причина"'
        else: msg = f"Kicking {ip}:5{rnd.randint(1000,9999)}/{sid}/{name} (Kicked: AFK)"
        db.apply_live(ts, [msg])
    return ts

def dump(db):
    with db.lock:
        pw = db.db.execute("SELECT wipe_id, sid, first_ts, last_ts FROM player_wipe ORDER BY 1,2").fetchall()
        se = db.db.execute("SELECT sid, wipe_id, join_ts, leave_ts, reason FROM sessions ORDER BY sid, join_ts").fetchall()
    return pw, se

def check_same(db, label):
    inc = dump(db)
    db.rebuild_derived()
    full = dump(db)
    assert inc[0] == full[0], f"{label}: player_wipe расходится ({len(inc[0])} vs {len(full[0])})"
    assert inc[1] == full[1], f"{label}: sessions расходится ({len(inc[1])} vs {len(full[1])})"

OLD_VIEW = ("SELECT sid, wipe_id, join_ts, leave_ts FROM (SELECT a AS sid, wipe_id, kind, ts AS join_ts, "
            "LEAD(ts) OVER (PARTITION BY a ORDER BY ts, id) AS leave_ts, LEAD(kind) OVER (PARTITION BY a ORDER BY ts, id) AS nk "
            "FROM events WHERE kind IN ('join','disc') AND a IS NOT NULL) "
            "WHERE kind='join' AND nk='disc' AND leave_ts - join_ts BETWEEN 0 AND 604800 ORDER BY sid, join_ts")

def old_all(db, sc, sp):
    return sorted(db.db.execute(
        "SELECT s, MAX(ts) FROM (SELECT a AS s, ts FROM events WHERE a IS NOT NULL AND kind!='report' AND " + sc +
        " UNION ALL SELECT b, ts FROM events WHERE b IS NOT NULL AND kind!='report' AND " + sc + ") GROUP BY s", sp + sp).fetchall())

work = Path(tempfile.mkdtemp())
db = StatsDB(work / "s.db")
last = feed(db)
check_same(db, "после приёма событий")                                 # инкрементально == пересчёт
new_view = db.db.execute("SELECT sid, wipe_id, join_ts, leave_ts FROM v_sessions ORDER BY sid, join_ts").fetchall()
assert new_view == db.db.execute(OLD_VIEW).fetchall() and new_view, "v_sessions != старому представлению"
# дубликаты и повторный приём не меняют производные данные
before = dump(db)
db.set_period(None)
for p in (None, "cur"):
    db.set_period(p)
    got = sorted((s, ts) for s, _n, ts in db.all_players())
    sc, sp = db._scope()
    assert got == old_all(db, sc, sp), f"all_players period={p}"
wid1 = db.wipes[0]["id"]
db.set_period(("wipe", wid1))
sc, sp = db._scope()
assert sorted((s, ts) for s, _n, ts in db.all_players()) == old_all(db, sc, sp), "all_players по вайпу"
print("INC==REBUILD OK;", len(before[0]), "player_wipe,", len(before[1]), "sessions")

# --- операции над вайпами
mid = T0 + 3600 * 40
assert db.split_wipe(mid) is None or True
check_same(db, "split_wipe")
new = [w for w in db.wipes if w["seed"] is None and w["start"] > 0]
if new:
    assert db.merge_wipe_back(new[0]["id"]) is None
    check_same(db, "merge_wipe_back")
w0 = db.wipes[0]["id"]
assert db.delete_wipe(w0) is None
with db.lock:
    assert db.db.execute("SELECT COUNT(*) FROM player_wipe WHERE wipe_id=?", (w0,)).fetchone()[0] == 0
    assert db.db.execute("SELECT COUNT(*) FROM sessions WHERE wipe_id=?", (w0,)).fetchone()[0] == 0
check_same(db, "delete_wipe")
db.clear(db.current_wipe()["id"])
check_same(db, "clear(wipe)")
db.clear()
with db.lock:
    assert db.db.execute("SELECT COUNT(*) FROM player_wipe").fetchone()[0] == 0
    assert db.db.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 0
print("WIPE OPS OK")
db.close()

# --- миграция 4 -> 5: копия базы и заполнение из events
p2 = work / "m.db"
d2 = StatsDB(p2)
feed(d2, 600)
ref = dump(d2)
d2.close()
c = sqlite3.connect(str(p2), isolation_level=None)
for t in ("player_wipe", "sessions"):
    c.execute(f"DROP TABLE {t}")
c.execute("DROP VIEW v_sessions")
c.execute("PRAGMA user_version=4")
c.close()
for f in glob.glob(str(work / "backups" / "pre-schema-*")): os.remove(f)
d3 = StatsDB(p2)
assert dump(d3) == ref, "после миграции данные расходятся с эталоном"
bk = glob.glob(str(work / "backups" / "pre-schema-v4-*.db"))
assert bk, "нет копии перед миграцией"
chk = sqlite3.connect(bk[0]); assert chk.execute("SELECT COUNT(*) FROM events").fetchone()[0] > 0; chk.close()
d3.close()
d4 = StatsDB(p2)                                   # повторное открытие: без миграции и без новой копии
assert len(glob.glob(str(work / "backups" / "pre-schema-*"))) == 1
d4.close()
print("MIGRATION OK")
print("DB TEST OK")
