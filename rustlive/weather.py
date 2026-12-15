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

Только текущее состояние: историю погоды не храним. На экране — единый блок у времени:
[время суток] 14:55 [погода, если не ясно] [💨, если сильный ветер], подсказка на весь блок."""

import re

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


# время суток по env.time: (с какого часа, значок, название)
PHASES = (
    (5.0, "🌅", "Рассвет"),
    (7.5, "☀", "День"),
    (18.5, "🌇", "Закат"),
    (20.5, "🌙", "Ночь"),
)

FOG_SHOW = 0.5            # туман ниже этого есть почти всегда (в том числе в ясную погоду) — не упоминаем
WIND_STRONG = 0.7


def day_phase(hours):
    """env.time (0..24) -> (значок, название): рассвет, день, закат, ночь."""
    h = float(hours) % 24
    cur = PHASES[-1]                       # до рассвета — ночь
    for ph in PHASES:
        if h >= ph[0]:
            cur = ph
    return cur[1], cur[2]


def is_night(hours):
    return hours is not None and day_phase(hours)[1] == "Ночь"


# пресет погоды на сервере -> (значок днём, значок ночью, название); «Clear» — по числам (облака, туман)
PRESET_SKY = {
    "storm": ("⛈", "⛈", "Гроза"),
    "rainheavy": ("🌧", "🌧", "Дождь"),
    "rainmild": ("🌦", "🌧", "Небольшой дождь"),
    "fog": ("🌫", "🌫", "Туман"),
    "dust": ("🌫", "🌫", "Дымка"),
    "overcast": ("☁", "☁", "Облачно"),
}


def current_preset(w):
    """Какой пресет сейчас преобладает: при переходе до середины — прежний, после — новый."""
    name = w.get("cur") if w.get("blend", 100) >= 50 or not w.get("prev") else w.get("prev")
    return str(name or "").replace(" ", "").casefold()


def sky(w, hours=None):
    """Главное состояние неба: (значок, название) или (None, "Ясно").
    Сначала то, что видно по числам (гроза, дождь), потом пресет сервера (Overcast, Fog, RainMild…), потом
    облака и туман по числам. По пресету — потому что у «мягких» пресетов числа бывают ниже наших порогов, и без
    него программа показывала «ясно», когда на сервере пасмурно или моросит."""
    night = is_night(hours)
    if w["thunder"] > 0.2:
        return "⛈", "Гроза"
    if w["rain"] > 0.5:
        return "🌧", "Дождь"
    if w["rain"] > 0.1:
        return ("🌧" if night else "🌦"), "Небольшой дождь"
    ps = PRESET_SKY.get(current_preset(w))
    if ps:
        return (ps[1] if night else ps[0]), ps[2]
    if w["fog"] > FOG_SHOW:
        return "🌫", "Густой туман" if w["fog"] > 0.8 else "Туман"
    if w["clouds"] > 0.5:
        return "☁", "Облачно"
    if w["clouds"] > 0.2:
        return ("☁" if night else "🌤"), "Переменная облачность"
    return None, "Ясно"


def windy(w):
    return bool(w) and w["wind"] > WIND_STRONG


def block_icons(w, hours=None):
    """Значки блока после времени: погода (только если не ясно) и ветер (только сильный)."""
    if not w:
        return []
    out = []
    icon, _name = sky(w, hours)
    if icon:
        out.append(icon)
    if windy(w):
        out.append("💨")
    return out


def block_lines(w, hours=None):
    """Строки подсказки блока: [(значок или None, текст)] — только то, что есть, без нулей и чисел."""
    lines = []
    if hours is not None:
        icon, name = day_phase(hours)
        h = int(hours) % 24
        m = int((hours - int(hours)) * 60)
        lines.append((icon, f"{name}, {h:02d}:{m:02d}"))
    if not w:
        return lines
    icon, name = sky(w, hours)
    extra = []
    if icon != "🌫" and w["fog"] > FOG_SHOW and name != "Дымка":
        extra.append("туман")
    lines.append((icon, ", ".join([name] + extra)))
    if windy(w):
        lines.append(("💨", "Сильный ветер"))
    cur, nxt = str(w.get("cur") or ""), str(w.get("next") or "")
    if nxt and nxt.casefold() != cur.casefold():
        lines.append(("⏭", f"Скоро {preset_ru(nxt)}"))
    return lines
