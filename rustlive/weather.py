"""Rust Live Map: погода на сервере (RCON weather.report) — разбор ответа, значок и подсказка словами.

Ответ ванильного сервера (ConVar.Weather.report):

    Clear            | Overcast        | RainMild
    previous         | current         | up next          (или «fading out (40%) | fading in (60%) | up next»)
    Wind 0.12
    Rain 0
    Thunder 0
    ...
    Fogginess 0.1
    ...
    Coverage 0.35

Только текущее состояние: историю погоды не храним."""

import re
import time

# названия пресетов погоды (weather.load) по-русски
PRESET_RU = {
    "clear": "ясно",
    "dust": "дымка",
    "fog": "туман",
    "overcast": "пасмурно",
    "rainmild": "дождь",
    "rainheavy": "ливень",
    "storm": "гроза",
}

_NUM_RE = re.compile(r"^\s*([A-Za-z]+)\s+(-?\d+(?:[.,]\d+)?(?:[eE][-+]?\d+)?)\s*$")
_FADE_RE = re.compile(r"fading in \((\d+)%\)", re.IGNORECASE)
_KEYS = {"Wind": "wind", "Rain": "rain", "Thunder": "thunder", "Fogginess": "fog", "Coverage": "clouds"}


def preset_ru(name):
    name = str(name or "").strip()
    return PRESET_RU.get(name.replace(" ", "").casefold(), name)


def _cols(line):
    return [c.strip() for c in line.split("|")]


def parse_weather_report(res):
    """Ответ weather.report -> dict или None.
    Ключи: wind, rain, thunder, fog, clouds (0..1), prev, cur, next (имена пресетов), blend (0..100, % перехода)."""
    text = str(res or "")
    if not text.strip():
        return None
    lines = [ln for ln in text.splitlines() if ln.strip()]
    out = {}
    for i, ln in enumerate(lines):
        if "up next" in ln.casefold() and "|" in ln:
            head = next((lines[j] for j in range(i - 1, -1, -1)
                         if "|" in lines[j] and re.search(r"[A-Za-z]", lines[j])), None)
            if head is not None:
                names = _cols(head)
                if len(names) >= 3:
                    out["prev"], out["cur"], out["next"] = names[0], names[1], names[2]
            m = _FADE_RE.search(ln)
            out["blend"] = int(m.group(1)) if m else 100
            break
    for ln in lines:
        m = _NUM_RE.match(ln)
        if not m:
            continue
        key = _KEYS.get(m.group(1))
        if key and key not in out:            # «Brightness» встречается дважды — берём только нужные ключи, первый раз
            try:
                out[key] = max(0.0, float(m.group(2).replace(",", ".")))
            except ValueError:
                pass
    if not any(k in out for k in _KEYS.values()):
        return None
    for k in _KEYS.values():
        out.setdefault(k, 0.0)
    return out


def is_night(hours):
    return hours is not None and not (6 <= hours < 19)


def weather_icon(w, hours=None):
    """Один значок по приоритету: гроза > дождь > морось > туман > сильный ветер > облачно > переменно > ясно.
    Ночью вместо солнца — луна или облако."""
    night = is_night(hours)
    if not w:
        return "🌙" if night else "☀"
    if w["thunder"] > 0.2:
        return "⛈"
    if w["rain"] > 0.5:
        return "🌧"
    if w["rain"] > 0.1:
        return "🌧" if night else "🌦"
    if w["fog"] > 0.5:
        return "🌫"
    if w["wind"] > 0.7 and w["clouds"] <= 0.5:
        return "🌬"
    if w["clouds"] > 0.5:
        return "☁"
    if w["clouds"] > 0.2:
        return "☁" if night else "🌤"
    return "🌙" if night else "☀"


def _level(v, words):
    """0 — «нет», дальше слабый / средний / сильный (пороги 0.3 и 0.7)."""
    if v < 0.05:
        return words[0]
    if v < 0.3:
        return words[1]
    if v < 0.7:
        return words[2]
    return words[3]


def weather_words(w):
    """Строки подсказки: состояние словами, без чисел."""
    rows = [
        ("Ветер", _level(w["wind"], ("нет", "слабый", "умеренный", "сильный"))),
        ("Туман", _level(w["fog"], ("нет", "лёгкий", "средний", "густой"))),
        ("Облачность", _level(w["clouds"], ("нет", "небольшая", "средняя", "сплошная"))),
        ("Дождь", _level(w["rain"], ("нет", "лёгкий", "умеренный", "ливень"))),
    ]
    if w["thunder"] > 0.2:
        rows.append(("Гроза", "есть"))
    return rows


def weather_tooltip(w, updated=None):
    if not w:
        return ""
    lines = []
    cur = preset_ru(w.get("cur"))
    if cur:
        if w.get("blend", 100) < 100 and w.get("prev"):
            lines.append(f"Погода: {preset_ru(w['prev'])} → {cur}")
        else:
            lines.append(f"Погода: {cur}")
    lines += [f"{k}: {v}" for k, v in weather_words(w)]
    nxt = preset_ru(w.get("next"))
    if nxt:
        lines.append(f"Дальше: {nxt}")
    lines.append(f"Обновлено {time.strftime('%H:%M', time.localtime(updated or time.time()))}")
    return "\n".join(lines)
