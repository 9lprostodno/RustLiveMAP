"""Rust Live Map: модуль heat."""

import math
import time



# ============================================================
# HEATMAP: клетки, цвета
# ============================================================

HEAT_CELL = 25.0          # размер клетки, м (укрупнять можно целым числом клеток)
HEAT_INTERVAL = 10.0      # как часто снимаем позиции игроков, сек
HEAT_FLUSH = 60.0         # как часто сбрасываем накопленное в БД, сек
HEAT_LIVE_FLUSH = 10.0    # ... а пока Heatmap передвижений показан на карте — так часто (следы видны сразу)
HEAT_MOVE_EPS = 3.0       # сдвиг больше этого за интервал = «в движении», м
HEAT_MAX_SPEED = 60.0     # быстрее, м/с — это телепорт/респаун: путь между замерами не достраиваем
HEAT_MAX_GAP = 3 * HEAT_INTERVAL   # замеры дальше друг от друга по времени не соединяем (лаг, переподключение)


def heat_cell(x, z, world):
    # индексы клетки: начало отсчёта — юго-западный угол карты, z растёт на север
    return int((x + world / 2) // HEAT_CELL), int((z + world / 2) // HEAT_CELL)


def heat_path(x0, z0, x1, z1, world):
    """Клетки, которые пересекает отрезок (x0, z0) -> (x1, z1), по порядку: без начальной, с конечной.
    Обход сетки по лучу (Amanatides–Woo): ни одна пересечённая клетка не пропускается при любой скорости.
    Нужен потому, что позиции снимаются раз в HEAT_INTERVAL: бегущий игрок за это время проходит несколько клеток."""
    half = world / 2
    fx0, fz0 = (x0 + half) / HEAT_CELL, (z0 + half) / HEAT_CELL
    fx1, fz1 = (x1 + half) / HEAT_CELL, (z1 + half) / HEAT_CELL
    cx, cz = math.floor(fx0), math.floor(fz0)
    ex, ez = math.floor(fx1), math.floor(fz1)
    dx, dz = fx1 - fx0, fz1 - fz0
    sx, sz = (1 if dx > 0 else -1), (1 if dz > 0 else -1)
    tdx = abs(1.0 / dx) if dx else math.inf
    tdz = abs(1.0 / dz) if dz else math.inf
    tmx = ((cx + 1 - fx0) if dx > 0 else (fx0 - cx)) * tdx if dx else math.inf
    tmz = ((cz + 1 - fz0) if dz > 0 else (fz0 - cz)) * tdz if dz else math.inf
    out = []
    limit = abs(ex - cx) + abs(ez - cz)
    while (cx, cz) != (ex, ez) and len(out) < limit:
        if tmx < tmz:
            cx += sx
            tmx += tdx
        else:
            cz += sz
            tmz += tdz
        out.append((cx, cz))
    return out


def heat_dims(world):
    n = int(-(-float(world) // HEAT_CELL))
    return n, n


HEAT_FLOOR_MOVE = 40.0    # «красное» = не меньше стольких (сглаженных) отсчётов: мало данных — карта не краснеет
HEAT_FLOOR_PVP = 1.5      # ... и не меньше стольких убийств в одном месте
HEAT_FLOOR_PLAYER = 12.0  # карта одного игрока: красный — от стольких отсчётов в клетке
HEAT_MIN_LEVEL = 0.06     # слабее — не рисуем
HEAT_CELL_CAP = 20        # один игрок за день в одной клетке даёт не больше стольких отсчётов (~3 мин)

# Готовые суммы по клеткам (с учётом HEAT_CELL_CAP): heat_wipe — за весь вайп, heat_day — по дням.
# Их ведут триггеры на таблице heat, поэтому любая запись в heat (сброс буфера, upsert) сразу учитывается.
# Общий Heatmap читается отсюда: десятки тысяч клеток вместо миллионов строк «вайп × день × игрок × клетка».
HEAT_TABLES = ("heat", "heat_cover", "heat_wipe", "heat_day")
HEAT_AGG_SQL = f"""
    CREATE TABLE IF NOT EXISTS heat_wipe(
        wipe_id INTEGER NOT NULL, cx INTEGER NOT NULL, cz INTEGER NOT NULL,
        n INTEGER NOT NULL, mv INTEGER NOT NULL, PRIMARY KEY (wipe_id, cx, cz)) WITHOUT ROWID;
    CREATE TABLE IF NOT EXISTS heat_day(
        wipe_id INTEGER NOT NULL, day INTEGER NOT NULL, cx INTEGER NOT NULL, cz INTEGER NOT NULL,
        n INTEGER NOT NULL, mv INTEGER NOT NULL, PRIMARY KEY (wipe_id, day, cx, cz)) WITHOUT ROWID;
    CREATE TRIGGER IF NOT EXISTS heat_agg_ins AFTER INSERT ON heat BEGIN
        INSERT INTO heat_wipe(wipe_id, cx, cz, n, mv)
            VALUES(NEW.wipe_id, NEW.cx, NEW.cz, MIN(NEW.n, {HEAT_CELL_CAP}), MIN(NEW.mv, {HEAT_CELL_CAP}))
            ON CONFLICT(wipe_id, cx, cz) DO UPDATE SET n=n+excluded.n, mv=mv+excluded.mv;
        INSERT INTO heat_day(wipe_id, day, cx, cz, n, mv)
            VALUES(NEW.wipe_id, NEW.day, NEW.cx, NEW.cz, MIN(NEW.n, {HEAT_CELL_CAP}), MIN(NEW.mv, {HEAT_CELL_CAP}))
            ON CONFLICT(wipe_id, day, cx, cz) DO UPDATE SET n=n+excluded.n, mv=mv+excluded.mv;
    END;
    CREATE TRIGGER IF NOT EXISTS heat_agg_upd AFTER UPDATE OF n, mv ON heat BEGIN
        UPDATE heat_wipe SET n=n+MIN(NEW.n, {HEAT_CELL_CAP})-MIN(OLD.n, {HEAT_CELL_CAP}),
                             mv=mv+MIN(NEW.mv, {HEAT_CELL_CAP})-MIN(OLD.mv, {HEAT_CELL_CAP})
            WHERE wipe_id=NEW.wipe_id AND cx=NEW.cx AND cz=NEW.cz;
        UPDATE heat_day SET n=n+MIN(NEW.n, {HEAT_CELL_CAP})-MIN(OLD.n, {HEAT_CELL_CAP}),
                            mv=mv+MIN(NEW.mv, {HEAT_CELL_CAP})-MIN(OLD.mv, {HEAT_CELL_CAP})
            WHERE wipe_id=NEW.wipe_id AND day=NEW.day AND cx=NEW.cx AND cz=NEW.cz;
    END;
"""
HEAT_AGG_REBUILD = f"""
    DELETE FROM heat_wipe;
    DELETE FROM heat_day;
    INSERT INTO heat_wipe(wipe_id, cx, cz, n, mv)
        SELECT wipe_id, cx, cz, SUM(MIN(n, {HEAT_CELL_CAP})), SUM(MIN(mv, {HEAT_CELL_CAP})) FROM heat
        GROUP BY wipe_id, cx, cz;
    INSERT INTO heat_day(wipe_id, day, cx, cz, n, mv)
        SELECT wipe_id, day, cx, cz, SUM(MIN(n, {HEAT_CELL_CAP})), SUM(MIN(mv, {HEAT_CELL_CAP})) FROM heat
        GROUP BY wipe_id, day, cx, cz;
"""


def heat_levels(cells, gx, gz, floor=HEAT_FLOOR_MOVE):
    """{(cx, cz): значение} -> {(cx, cz): уровень 0..1}. Сглаживание 3×3 и логарифмическая шкала
    от нуля до max(самая горячая клетка, floor): красный — только по-настоящему популярное место,
    а редкие клетки остаются синими и не становятся красными просто как «лучшие из слабых»."""
    if not cells:
        return {}
    w = {(-1, -1): 1, (0, -1): 2, (1, -1): 1, (-1, 0): 2, (0, 0): 4, (1, 0): 2, (-1, 1): 1, (0, 1): 2, (1, 1): 1}
    out = {}
    for (cx, cz), v in cells.items():
        if not (0 <= cx < gx and 0 <= cz < gz):
            continue
        for (dx, dz), k in w.items():
            key = (cx + dx, cz + dz)
            if 0 <= key[0] < gx and 0 <= key[1] < gz:
                out[key] = out.get(key, 0.0) + v * k / 16.0
    if not out:
        return {}
    ref = math.log1p(max(*out.values(), float(floor)))
    res = {}
    for k, v in out.items():
        t = math.log1p(v) / ref
        if t >= HEAT_MIN_LEVEL:
            res[k] = min(1.0, t)
    return res


_HEAT_STOPS = ((0.0, (40, 80, 255)), (0.25, (0, 200, 255)), (0.5, (60, 220, 80)),
               (0.75, (255, 220, 0)), (1.0, (255, 40, 20)))


def heat_color(t):
    """уровень 0..1 -> (r, g, b, a): синий (мало) -> зелёный -> жёлтый -> красный (много)."""
    t = max(0.0, min(1.0, t))
    for (t0, c0), (t1, c1) in zip(_HEAT_STOPS, _HEAT_STOPS[1:]):
        if t <= t1:
            k = (t - t0) / (t1 - t0) if t1 > t0 else 0.0
            r, g, b = (int(c0[i] + (c1[i] - c0[i]) * k) for i in range(3))
            return r, g, b, int(70 + 150 * t)
    return 255, 40, 20, 220


def day_int(ts):
    return int(time.strftime("%Y%m%d", time.localtime(ts)))


_HEAT_LUT = [bytes(heat_color(i / 255.0)) for i in range(256)]   # уровень 0..255 -> RGBA


def heat_rgba(levels, gx, gz):
    """{(cx, cz): уровень 0..1} -> байты картинки gx×gz в формате RGBA8888 (строка 0 — север).
    Собирается одним массивом: попиксельный setPixel через Qt на десятках тысяч клеток заметно тормозил интерфейс."""
    lut = _HEAT_LUT
    buf = bytearray(gx * gz * 4)
    for (cx, cz), t in levels.items():
        if 0 <= cx < gx and 0 <= cz < gz:
            i = ((gz - 1 - cz) * gx + cx) * 4
            buf[i:i + 4] = lut[min(255, max(0, int(t * 255 + 0.5)))]
    return bytes(buf)
