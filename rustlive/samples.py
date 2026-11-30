"""Rust Live Map: замеры состояния сервера раз в минуту (онлайн, FPS, память, объекты, сеть) для графиков."""

import time

SAMPLES_SQL = """
    CREATE TABLE IF NOT EXISTS server_samples(
        ts INTEGER PRIMARY KEY, players INTEGER, maxp INTEGER, queued INTEGER,
        fps REAL, entities INTEGER, mem REAL, net_in REAL, net_out REAL);
"""

SAMPLE_EVERY = 60          # сек между записями
KEEP_DAYS = 120            # старше — удаляется
FIELDS = ("players", "maxp", "queued", "fps", "entities", "mem", "net_in", "net_out")

# период окна графиков: (подпись, длина окна в секундах, число точек на графике)
PERIODS = {"6h": ("6 часов", 6 * 3600, 24), "24h": ("24 часа", 24 * 3600, 24), "7d": ("7 дней", 7 * 86400, 28)}


class SamplesStore:
    """Методы StatsDB для замеров сервера (примесь: нужны self.db и self.lock)."""

    _last_sample = 0.0

    def add_sample(self, ts, players, maxp, queued, fps, entities, mem, net_in, net_out):
        """Пишет замер не чаще раза в SAMPLE_EVERY секунд. Возвращает True, если записал."""
        if ts - self._last_sample < SAMPLE_EVERY - 1:
            return False
        self._last_sample = ts
        with self.lock:
            self.db.execute("INSERT OR REPLACE INTO server_samples VALUES(?,?,?,?,?,?,?,?,?)",
                            (int(ts), int(players), int(maxp or 0), int(queued or 0), float(fps or 0),
                             int(entities or 0), float(mem or 0), float(net_in or 0), float(net_out or 0)))
            if int(ts) % 3600 < SAMPLE_EVERY:        # раз в час подчищаем старое
                self.db.execute("DELETE FROM server_samples WHERE ts < ?", (int(ts) - KEEP_DAYS * 86400,))
        return True

    def samples(self, since, until=None):
        with self.lock:
            return self.db.execute(
                "SELECT ts, players, maxp, queued, fps, entities, mem, net_in, net_out FROM server_samples "
                "WHERE ts >= ? AND ts <= ? ORDER BY ts", (int(since), int(until or time.time() + 60))).fetchall()


def bucketize(rows, field, since, until, n):
    """Средние значения поля по n равным отрезкам окна [since, until]; отрезок без замеров — None (разрыв линии)."""
    i = 1 + FIELDS.index(field)
    span = (until - since) / n
    sums = [0.0] * n
    cnt = [0] * n
    for r in rows:
        k = int((r[0] - since) // span)
        if 0 <= k < n and r[i] is not None:
            sums[k] += r[i]
            cnt[k] += 1
    return [sums[k] / cnt[k] if cnt[k] else None for k in range(n)]


def fmt_rate(bps):
    bps = float(bps or 0)
    for unit, d in (("GB/s", 1 << 30), ("MB/s", 1 << 20), ("KB/s", 1 << 10)):
        if bps >= d:
            return f"{bps / d:.1f} {unit}"
    return f"{bps:.0f} B/s"


def fmt_int(n):
    return f"{int(n or 0):,}".replace(",", " ")


def fmt_gb(mb):
    mb = float(mb or 0)
    return f"{mb / 1024:.1f} GB" if mb >= 1024 else f"{mb:.0f} MB"
