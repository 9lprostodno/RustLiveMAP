"""Rust Live Map: проверка выхода обновления Rust.

Берём время последнего обновления ветки public (JSON вида api.steamcmd.net) и сравниваем со временем старта
сервера (сейчас минус аптайм из serverinfo). Игра обновлена позже старта — запущенная версия устарела.
Модуль без Qt: логика проверяется тестами отдельно."""

import json
import time
import urllib.request
from urllib.parse import urlparse

DEFAULT_URL = "https://api.steamcmd.net/v1/info/258550"
SLOT_MINUTES = (0, 5, 10, 15, 45, 50, 55)   # проверяем в первые и последние 15 минут каждого часа, шаг 5 минут
MAX_BODY = 4 * 1024 * 1024


def effective_url(cfg):
    u = str((cfg or {}).get("update_api_url") or "").strip()
    return u if urlparse(u).scheme in ("http", "https") and urlparse(u).netloc else DEFAULT_URL


def slot_key(t):
    """Ключ слота проверки для момента t (по местному времени) или None, если сейчас проверять не время."""
    lt = time.localtime(t)
    if lt.tm_min in SLOT_MINUTES:
        return (lt.tm_year, lt.tm_yday, lt.tm_hour, lt.tm_min)
    return None


def next_slot(t):
    """Время ближайшей плановой проверки строго после t (секунды, местное время)."""
    base = int(t // 60) * 60
    for k in range(1, 61):
        c = base + k * 60
        if time.localtime(c).tm_min in SLOT_MINUTES:
            return c
    return base + 3600


def parse_public(data):
    """{"build": str, "updated": int} из ответа вида {"data": {"<appid>": {"depots": {"branches": {"public": {...}}}}}}."""
    apps = (data or {}).get("data")
    if not isinstance(apps, dict):
        raise ValueError("в ответе нет раздела data")
    for app in apps.values():
        try:
            pub = app["depots"]["branches"]["public"]
            return {"build": str(pub.get("buildid") or ""), "updated": int(pub["timeupdated"])}
        except (KeyError, TypeError, ValueError):
            continue
    raise ValueError("в ответе нет ветки public с timeupdated")


def fetch_public(url, timeout=10):
    if urlparse(url).scheme not in ("http", "https"):
        raise ValueError("ссылка должна начинаться с http:// или https://")
    req = urllib.request.Request(url, headers={"User-Agent": "RustLiveMap", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        body = r.read(MAX_BODY + 1)
    if len(body) > MAX_BODY:
        raise ValueError("слишком большой ответ")
    return parse_public(json.loads(body.decode("utf-8", "replace")))


def server_start(info, now=None):
    """Время старта сервера по serverinfo (аптайм); None, если аптайма нет."""
    try:
        up = float((info or {}).get("Uptime"))
    except (TypeError, ValueError):
        return None
    if up <= 0:
        return None
    return (now if now is not None else time.time()) - up


def verdict(api, start):
    """'fail' — API не ответило; 'new' — вышло обновление; 'ok' — версия актуальна; None — данных не хватает."""
    if api is None:
        return None
    if not api.get("ok"):
        return "fail"
    if start is None:
        return None
    return "new" if api["updated"] > start else "ok"
