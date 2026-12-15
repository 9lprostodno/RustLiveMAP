"""Rust Live Map: журнал действий администратора — кто, когда, что сделал с каким игроком и что ответил сервер.

Журнал ведёт сама программа (у ванильного сервера своего журнала нет): мут, снятие мута, кик, бан, удаление
имущества, телепорт из меню игрока и такие же команды, набранные в окне «Консоль». Один файл data/actions.db
на все профили: в каждой записи — профиль и адрес сервера. Пишет только окно (поток интерфейса).

Ошибка журнала (диск, права, файл занят) никогда не мешает самой модерации: запись просто не делается,
причина — в error.log."""

import csv
import getpass
import os
import sqlite3
import time
from pathlib import Path

from .config import DATA_DIR, log_error

RESULT_SENT = "отправлено"
RESULT_OK = "выполнено"
RESULT_NO_LINK = "не выполнено: нет связи"
RESULT_TIMEOUT = "сервер не ответил"
RESULT_FAIL = "ошибка"                     # «ошибка: <ответ сервера>»

ACTIONS = {
    "mute": "Мут чата",
    "unmute": "Снятие мута",
    "kick": "Кик",
    "ban": "Бан",
    "deleteby": "Удаление имущества",
    "teleport": "Телепорт",
    "console": "Команда в консоли",
}

# колонки CSV: (поле, заголовок)
CSV_COLUMNS = (
    ("ts", "Время"), ("action", "Действие"), ("name", "Ник"), ("sid", "SteamID"), ("reason", "Причина"),
    ("term", "Срок"), ("result", "Результат"), ("reply", "Ответ сервера"), ("commands", "Команды"),
    ("details", "Подробности"), ("win_user", "Пользователь Windows"), ("profile", "Профиль"),
    ("server", "Сервер"), ("done_ts", "Ответ получен"),
)

_FIELDS = ("ts", "profile_id", "profile", "server", "win_user", "action", "sid", "name", "reason", "term",
           "details", "commands", "result", "reply", "done_ts")

SCHEMA = """
CREATE TABLE IF NOT EXISTS actions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    profile_id TEXT, profile TEXT, server TEXT, win_user TEXT,
    action TEXT NOT NULL, sid TEXT, name TEXT, reason TEXT, term TEXT, details TEXT, commands TEXT,
    result TEXT, reply TEXT, done_ts REAL
);
CREATE INDEX IF NOT EXISTS actions_ts ON actions(ts);
CREATE INDEX IF NOT EXISTS actions_sid ON actions(sid);
"""

LIMIT = 2000


def win_user():
    """Имя пользователя Windows, под которым запущена программа (с доменом, если он есть)."""
    user = os.environ.get("USERNAME") or os.environ.get("USER") or ""
    if not user:
        try:
            user = getpass.getuser()
        except Exception:
            user = ""
    dom = os.environ.get("USERDOMAIN") or ""
    host = os.environ.get("COMPUTERNAME") or ""
    if user and dom and dom.upper() != host.upper():       # доменная учётная запись — с доменом
        return f"{dom}\\{user}"
    return user or "?"


def action_title(action):
    return ACTIONS.get(action, action or "")


def fmt_time(ts):
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(float(ts))) if ts else ""


class ActionLog:
    """Журнал в SQLite. Все методы безопасны: при ошибке возвращают None / пустой список."""

    def __init__(self, path=None):
        self.path = Path(path) if path else DATA_DIR / "actions.db"
        self.db = None
        self.error = None
        self.version = 0                       # растёт при каждой записи — окно журнала обновляется по нему
        self._err_t = 0.0
        self._open()

    def _fail(self, what, e):
        self.error = f"{what}: {e}"
        now = time.time()
        if now - self._err_t > 60:
            self._err_t = now
            log_error(f"Журнал действий: {what}: {type(e).__name__}: {e}")

    def _open(self):
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            db = sqlite3.connect(str(self.path), timeout=1.0, isolation_level=None)
            try:
                db.executescript(SCHEMA)
            except sqlite3.DatabaseError as e:
                db.close()
                msg = str(e).lower()
                if "not a database" not in msg and "malformed" not in msg:
                    raise
                # файл испорчен: откладываем его в сторону (не удаляем) и начинаем новый журнал
                bad = self.path.with_name(f"{self.path.name}.corrupt-{time.strftime('%Y%m%d-%H%M%S')}")
                os.replace(self.path, bad)
                log_error(f"Журнал действий: файл повреждён, сохранён как {bad.name}, начат новый")
                db = sqlite3.connect(str(self.path), timeout=1.0, isolation_level=None)
                db.executescript(SCHEMA)
            self.db = db
            self.error = None
        except Exception as e:
            self.db = None
            self._fail("не открыт", e)

    def ok(self):
        return self.db is not None

    def add(self, action, sid="", name="", *, profile_id="", profile="", server="", reason="", term="",
            details="", commands=(), result=RESULT_SENT, ts=None):
        """Новая запись. Возвращает её номер или None (журнал недоступен)."""
        if self.db is None:
            return None
        vals = dict(ts=float(ts or time.time()), profile_id=str(profile_id or ""), profile=str(profile or ""),
                    server=str(server or ""), win_user=win_user(), action=str(action or ""), sid=str(sid or ""),
                    name=str(name or ""), reason=str(reason or ""), term=str(term or ""), details=str(details or ""),
                    commands="\n".join(str(c) for c in (commands or ())), result=str(result or ""),
                    reply="", done_ts=None)
        try:
            cur = self.db.execute(f"INSERT INTO actions ({', '.join(_FIELDS)}) VALUES "
                                  f"({', '.join('?' * len(_FIELDS))})", [vals[f] for f in _FIELDS])
            self.version += 1
            return cur.lastrowid
        except Exception as e:
            self._fail("запись не добавлена", e)
            return None

    def set_result(self, rid, result, reply=None):
        if self.db is None or not rid:
            return False
        try:
            if reply is None:
                self.db.execute("UPDATE actions SET result=?, done_ts=? WHERE id=?", (str(result), time.time(), rid))
            else:
                self.db.execute("UPDATE actions SET result=?, reply=?, done_ts=? WHERE id=?",
                                (str(result), str(reply)[:4000], time.time(), rid))
            self.version += 1
            return True
        except Exception as e:
            self._fail("результат не записан", e)
            return False

    SCAN = 50000                         # столько последних записей просматривает поиск

    def query(self, text="", profile_id=None, limit=LIMIT):
        """Последние записи (новые сверху) как список словарей. text — поиск без учёта регистра по нику,
        SteamID, причине, действию, результату, пользователю, командам; profile_id — только этот сервер.
        Ищем в Python: LIKE/LOWER в SQLite не понимают регистр кириллицы."""
        if self.db is None:
            return []
        sql = f"SELECT id, {', '.join(_FIELDS)} FROM actions"
        args = []
        if profile_id:
            sql += " WHERE profile_id = ?"
            args.append(str(profile_id))
        q = " ".join(str(text or "").split()).casefold().replace("ё", "е")
        sql += " ORDER BY ts DESC, id DESC LIMIT ?"
        args.append(int(self.SCAN if q else limit))
        try:
            rows = self.db.execute(sql, args).fetchall()
        except Exception as e:
            self._fail("не прочитан", e)
            return []
        out = []
        for r in rows:
            d = dict(zip(("id",) + _FIELDS, r))
            if q:
                hay = " ".join(str(d.get(k) or "") for k in (
                    "name", "sid", "reason", "term", "result", "reply", "win_user", "details", "commands",
                    "profile", "server"))
                hay = (hay + " " + action_title(d.get("action"))).casefold().replace("ё", "е")
                if q not in hay:
                    continue
            out.append(d)
            if len(out) >= limit:
                break
        return out

    def count(self, profile_id=None):
        if self.db is None:
            return 0
        try:
            if profile_id:
                return self.db.execute("SELECT COUNT(*) FROM actions WHERE profile_id=?", (str(profile_id),)).fetchone()[0]
            return self.db.execute("SELECT COUNT(*) FROM actions").fetchone()[0]
        except Exception:
            return 0

    def close(self):
        db, self.db = self.db, None
        if db is not None:
            try:
                db.close()
            except Exception:
                pass


def export_csv(path, rows):
    """Записи журнала -> CSV для Excel (UTF-8 с BOM, разделитель «;»). Возвращает число строк."""
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f, delimiter=";", quoting=csv.QUOTE_MINIMAL)
        w.writerow([title for _k, title in CSV_COLUMNS])
        for r in rows:
            out = []
            for k, _t in CSV_COLUMNS:
                v = r.get(k)
                if k in ("ts", "done_ts"):
                    v = fmt_time(v)
                elif k == "action":
                    v = action_title(v)
                v = "" if v is None else str(v)
                if v[:1] in ("=", "+", "-", "@") and k not in ("ts", "done_ts"):
                    v = "'" + v                  # ник «=HYPERLINK(…)» не станет формулой в Excel
                out.append(v)
            w.writerow(out)
    return len(rows)
