"""Rust Live Map: производные таблицы базы статистики — игроки по вайпам и готовые сессии.

Источник истины — таблица events. Эти таблицы её копии для быстрых запросов: при приёме события они обновляются
в той же транзакции, а после операций над вайпами (граница, слияние, смена начала) пересчитываются заново."""

import contextlib

DERIVED_SQL = """
    -- кто и когда встречался в событиях вайпа (первое и последнее событие игрока в вайпе)
    CREATE TABLE IF NOT EXISTS player_wipe(
        wipe_id INTEGER NOT NULL, sid TEXT NOT NULL, first_ts REAL NOT NULL, last_ts REAL NOT NULL,
        PRIMARY KEY (wipe_id, sid)) WITHOUT ROWID;
    CREATE INDEX IF NOT EXISTS ix_pw_sid ON player_wipe(sid);
    -- сессии: заход -> выход (leave_ts пуст, пока игрок в игре или выход не зафиксирован)
    CREATE TABLE IF NOT EXISTS sessions(
        id INTEGER PRIMARY KEY, sid TEXT NOT NULL, wipe_id INTEGER NOT NULL,
        join_ts REAL NOT NULL, leave_ts REAL, reason TEXT);
    CREATE INDEX IF NOT EXISTS ix_sess_sid ON sessions(sid, join_ts);
    CREATE INDEX IF NOT EXISTS ix_sess_w ON sessions(wipe_id, join_ts);
    CREATE INDEX IF NOT EXISTS ix_sess_open ON sessions(sid) WHERE leave_ts IS NULL;
    DROP VIEW IF EXISTS v_sessions;
    CREATE VIEW v_sessions AS
        SELECT sid, wipe_id, join_ts, leave_ts, leave_ts - join_ts AS secs, reason FROM sessions
        WHERE leave_ts IS NOT NULL AND leave_ts - join_ts BETWEEN 0 AND 604800;   -- сессия длиннее недели — это потерянный выход, не считаем
    -- счётчики игрока по вайпу для «Статистики сервера»: PvP-убийства/смерти, все смерти, убитые NPC
    CREATE TABLE IF NOT EXISTS pstat(
        wipe_id INTEGER NOT NULL, sid TEXT NOT NULL,
        kills INTEGER NOT NULL DEFAULT 0, pdeaths INTEGER NOT NULL DEFAULT 0,
        deaths INTEGER NOT NULL DEFAULT 0, npc INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (wipe_id, sid)) WITHOUT ROWID;
    -- сколько событий в вайпе и их границы по времени (ts > 0) — для списка периодов и дат
    CREATE TABLE IF NOT EXISTS wipe_stats(
        wipe_id INTEGER PRIMARY KEY, n INTEGER NOT NULL, lo REAL NOT NULL, hi REAL NOT NULL);
    -- выборки по типу события и датам («всё время», «выбрать даты», жалобы, сохранения)
    CREATE INDEX IF NOT EXISTS ix_ev_kind ON events(kind, ts);
    CREATE INDEX IF NOT EXISTS ix_ev_ts ON events(ts);
"""
DERIVED_TABLES = ("player_wipe", "sessions", "pstat", "wipe_stats")

# PvP — как в старом summary(): убийство, где известны оба игрока и это не одно лицо
_PVP = "kind='kill' AND a IS NOT NULL AND b IS NOT NULL AND a!=b"
PSTAT_REBUILD = f"""
    INSERT INTO pstat(wipe_id, sid, kills, pdeaths, deaths, npc)
    SELECT wipe_id, s, SUM(k), SUM(pd), SUM(d), SUM(np) FROM (
        SELECT wipe_id, b AS s, 1 AS k, 0 AS pd, 0 AS d, 0 AS np FROM events WHERE {_PVP}
        UNION ALL SELECT wipe_id, a, 0, 1, 0, 0 FROM events WHERE {_PVP}
        UNION ALL SELECT wipe_id, a, 0, 0, 1, 0 FROM events WHERE kind IN ('kill','died') AND a IS NOT NULL
        UNION ALL SELECT wipe_id, b, 0, 0, 0, 1 FROM events WHERE kind='kill' AND a IS NULL AND b IS NOT NULL)
    GROUP BY wipe_id, s
"""

class DerivedStore:
    """Методы StatsDB: пересчёт и обновление производных таблиц (примесь: нужны self.db, self.lock)."""

    _open_sessions = None        # sid -> id открытой сессии (заход без выхода)

    @contextlib.contextmanager
    def _atomic(self, name="sp_main"):
        """Всё внутри — одной транзакцией (SAVEPOINT: можно вкладывать, в том числе в открытую транзакцию
        приёма строк консоли). Ошибка — откат и сброс кэшей в памяти, которые успели поменяться
        (открытые сессии, ники, список вайпов): иначе они расходились бы с базой."""
        with self.lock:
            db = self.db
            db.execute(f"SAVEPOINT {name}")
            try:
                yield db
            except BaseException:
                try:
                    db.execute(f"ROLLBACK TO {name}")
                    db.execute(f"RELEASE {name}")
                except Exception:
                    pass
                self._after_rollback()
                raise
            try:
                db.execute(f"RELEASE {name}")
            except BaseException:
                try:                               # COMMIT не прошёл (диск, блокировка) — транзакцию не оставляем открытой
                    db.execute(f"ROLLBACK TO {name}")
                    db.execute(f"RELEASE {name}")
                except Exception:
                    pass
                self._after_rollback()
                raise

    def _after_rollback(self):
        """Кэши в памяти — заново из базы после отката."""
        self._open_sessions = None
        self.epoch = getattr(self, "epoch", 0) + 1
        try:
            self.names = dict(self.db.execute("SELECT sid, name FROM names"))
            reload = getattr(self, "_reload_wipes", None)
            if reload is not None:
                reload()
                cur = self.current_wipe()
                self._last_seed = cur["seed"] if cur else None
        except Exception:
            pass

    def rebuild_derived(self):
        """Полный пересчёт player_wipe и sessions из events (одной транзакцией; внутри чужой — её частью)."""
        with self.lock, self._atomic("sp_derive") as db:
            db.execute("DELETE FROM player_wipe")
            db.execute(
                "INSERT INTO player_wipe(wipe_id, sid, first_ts, last_ts) "
                "SELECT wipe_id, s, MIN(ts), MAX(ts) FROM ("
                " SELECT wipe_id, a AS s, ts FROM events WHERE a IS NOT NULL AND kind!='report'"
                " UNION ALL SELECT wipe_id, b, ts FROM events WHERE b IS NOT NULL AND kind!='report')"
                " GROUP BY wipe_id, s")
            db.execute("DELETE FROM pstat")
            db.execute(PSTAT_REBUILD)
            db.execute("DELETE FROM wipe_stats")
            db.execute("INSERT INTO wipe_stats(wipe_id, n, lo, hi) "
                       "SELECT wipe_id, COUNT(*), MIN(ts), MAX(ts) FROM events WHERE ts > 0 GROUP BY wipe_id")
            db.execute("DELETE FROM sessions")
            db.execute(
                "INSERT INTO sessions(sid, wipe_id, join_ts, leave_ts, reason) "
                "SELECT sid, wipe_id, join_ts, CASE WHEN nk='disc' THEN leave_ts END, "
                "       CASE WHEN nk='disc' THEN reason END FROM ("
                " SELECT a AS sid, wipe_id, kind, ts AS join_ts,"
                "        LEAD(ts) OVER (PARTITION BY a ORDER BY ts, id) AS leave_ts,"
                "        LEAD(kind) OVER (PARTITION BY a ORDER BY ts, id) AS nk,"
                "        LEAD(cause) OVER (PARTITION BY a ORDER BY ts, id) AS reason"
                " FROM events WHERE kind IN ('join','disc') AND a IS NOT NULL)"
                " WHERE kind='join' AND (nk='disc' OR nk IS NULL)")
            self._open_sessions = None
            self.version += 1
            self.epoch = getattr(self, "epoch", 0) + 1

    def drop_derived(self, wipe_id=None):
        """Убрать производные строки вайпа (или все) — когда удалены сами события."""
        with self._atomic("sp_drop"):
            for t in DERIVED_TABLES:
                if wipe_id is None:
                    self.db.execute(f"DELETE FROM {t}")
                else:
                    self.db.execute(f"DELETE FROM {t} WHERE wipe_id=?", (wipe_id,))
            self._open_sessions = None

    def _open_map(self):
        if self._open_sessions is None:
            self._open_sessions = dict(self.db.execute(
                "SELECT sid, MAX(id) FROM sessions WHERE leave_ts IS NULL GROUP BY sid"))
        return self._open_sessions

    def _pstat_add(self, wid, sid, col):
        self.db.execute(f"INSERT INTO pstat(wipe_id, sid, {col}) VALUES(?,?,1) "
                        f"ON CONFLICT(wipe_id, sid) DO UPDATE SET {col}={col}+1", (wid, sid))

    def derive_event(self, ts, wid, ev):
        """Обновить производные таблицы по только что записанному новому событию."""
        db = self.db
        if ts > 0:
            db.execute("INSERT INTO wipe_stats(wipe_id, n, lo, hi) VALUES(?,1,?,?) ON CONFLICT(wipe_id) DO UPDATE "
                       "SET n=n+1, lo=min(lo, excluded.lo), hi=max(hi, excluded.hi)", (wid, ts, ts))
        if ev.kind == "kill":
            if ev.a and ev.b and ev.a != ev.b:
                self._pstat_add(wid, ev.b, "kills")
                self._pstat_add(wid, ev.a, "pdeaths")
            if ev.a:
                self._pstat_add(wid, ev.a, "deaths")
            elif ev.b:
                self._pstat_add(wid, ev.b, "npc")
        elif ev.kind == "died" and ev.a:
            self._pstat_add(wid, ev.a, "deaths")
        if ev.kind != "report":
            for sid in (ev.a, ev.b):
                if sid:
                    db.execute(
                        "INSERT INTO player_wipe(wipe_id, sid, first_ts, last_ts) VALUES(?,?,?,?) "
                        "ON CONFLICT(wipe_id, sid) DO UPDATE SET first_ts=min(first_ts, excluded.first_ts), "
                        "last_ts=max(last_ts, excluded.last_ts)", (wid, sid, ts, ts))
        if ev.kind == "join" and ev.a:
            opn = self._open_map()
            old = opn.pop(ev.a, None)
            if old is not None:            # новый заход без выхода между ними: прошлый заход сессией не считается
                db.execute("DELETE FROM sessions WHERE id=?", (old,))
            opn[ev.a] = db.execute("INSERT INTO sessions(sid, wipe_id, join_ts) VALUES(?,?,?)",
                                   (ev.a, wid, ts)).lastrowid
        elif ev.kind == "disc" and ev.a:
            sid_row = self._open_map().pop(ev.a, None)
            if sid_row is not None:
                db.execute("UPDATE sessions SET leave_ts=?, reason=? WHERE id=?", (ts, ev.cause, sid_row))
