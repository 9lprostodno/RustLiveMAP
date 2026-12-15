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
# У работающего сервера FPS, память и число сущностей не бывают нулевыми: 0 — это «нет данных» (сервер грузит мир
# после перезапуска, ответ serverinfo неполный). Раньше такие замеры писались нулями, и в «Графиках» было
# «мин 0 MB» у памяти и «мин 0» у FPS. Теперь пишется NULL, а старые нули при показе пропускаются.
NONZERO = ("fps", "entities", "mem")


def _pos(v, cast):
    return cast(v) if v else None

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
                            (int(ts), int(players), int(maxp or 0), int(queued or 0), _pos(fps, float),
                             _pos(entities, int), _pos(mem, float), float(net_in or 0), float(net_out or 0)))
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
    skip0 = field in NONZERO
    span = (until - since) / n
    sums = [0.0] * n
    cnt = [0] * n
    for r in rows:
        k = int((r[0] - since) // span)
        if 0 <= k < n and r[i] is not None and not (skip0 and not r[i]):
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


# ---------- подписи осей графиков (без Qt)
WEEKDAYS = ("пн", "вт", "ср", "чт", "пт", "сб", "вс")
_STEPS = (1, 2, 2.5, 5, 10)


def nice_ticks(lo, hi, maxn=5):
    """«Круглые» значения шкалы (шаги 1-2-2.5-5 × 10^k), покрывающие [lo, hi]. Минимум два значения."""
    import math
    if hi - lo < 1e-9:
        hi = lo + 1
    raw = (hi - lo) / max(1, maxn - 1)
    mag = 10 ** math.floor(math.log10(raw))
    step = next(m * mag for m in _STEPS if m * mag >= raw - 1e-12)
    start = math.floor(lo / step + 1e-9) * step
    end = math.ceil(hi / step - 1e-9) * step
    out, v = [], start
    while v <= end + step * 1e-6:
        out.append(round(v, 10))
        v += step
    return out


def axis_scale(kind, top):
    """(делитель, суффикс) для подписей шкалы: память в ГБ, сеть в КБ/с или МБ/с, сущности в тысячах."""
    if kind == "mem":
        return (1024.0, " GB") if top >= 1024 else (1.0, " MB")
    if kind == "rate":
        return ((1 << 20) * 1.0, " MB/s") if top >= (1 << 20) else ((1 << 10) * 1.0, " KB/s") if top >= (1 << 10) else (1.0, " B/s")
    if kind == "ent":
        return (1000.0, "k") if top >= 5000 else (1.0, "")
    return (1.0, "")


def axis_label(v, div, suffix):
    return f"{v / div:g}{suffix}"


def value_axis(kind, vals, floor_zero=True, cap=None):
    """(значения шкалы, делитель, суффикс). cap — нижний «потолок» верха (например, число слотов сервера)."""
    vals = [v for v in vals if v is not None]
    hi = max(vals) if vals else 1.0
    if cap:
        hi = max(hi, cap)
    lo = 0.0 if floor_zero or not vals else min(vals)
    div, suf = axis_scale(kind, hi)
    t = nice_ticks(lo / div, hi / div, 5)
    return [x * div for x in t], div, suf


def time_ticks(since, until, maxn=6):
    """Метки времени по горизонтали: [(время, подпись)]. До суток — ЧЧ:ММ, длиннее — день недели и число."""
    span = until - since
    step = next((s for s in (900, 1800, 3600, 7200, 14400, 21600, 43200, 86400, 172800) if span / s <= maxn), 172800)
    off = time.localtime(since).tm_gmtoff or 0
    t = -(-(since + off) // step) * step - off
    out = []
    while t <= until:
        lt = time.localtime(t)
        out.append((t, f"{WEEKDAYS[lt.tm_wday]} {lt.tm_mday}" if step >= 86400 else time.strftime("%H:%M", lt)))
        t += step
    return out


def hover_time(ts, span_secs):
    lt = time.localtime(ts)
    if span_secs > 86400:
        return f"{WEEKDAYS[lt.tm_wday]} {lt.tm_mday:02d}.{lt.tm_mon:02d} {time.strftime('%H:%M', lt)}"
    return time.strftime("%H:%M", lt)
