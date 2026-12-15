"""Rust Live Map: команды модерации ванильного сервера (только RCON, без плагинов).

Проверено по ConVar.Admin / ConVar.Entity ванильного Rust:
  mute <игрок> / unmute <игрок>       — флаг ChatMute, без срока (срок отсчитывает программа);
                                         игрок должен быть в сети
  kick <игрок> "<причина>"             — причина видна всем в чате («Kicking … (причина)»)
  banid <SteamID> "<ник>" "<причина>" [срок]  — срок вида 1d, 7d; без срока — навсегда; игрок может быть не в сети
  server.writecfg                      — записывает списки (bans.cfg / users.cfg) на диск
  entity.deleteby <SteamID>            — удаляет все объекты, которые поставил игрок, по всей карте
"""

MUTE_TERMS = (            # (подпись, секунд; None — без таймера)
    ("На 10 минут", 600),
    ("На 1 час", 3600),
    ("До рестарта сервера", None),
)

BAN_TERMS = (             # (подпись, аргумент banid, для журнала)
    ("1 день", "1d", "на 1 день"),
    ("7 дней", "7d", "на 7 дней"),
    ("Навсегда", "", "навсегда"),
)

DELETE_WORD = "УДАЛИТЬ"


def clean(text):
    """Текст аргумента без того, что ломает разбор строки консолью сервера: кавычки -> ', обратный слэш -> /
    (консоль Rust понимает \\" как кавычку внутри строки, и ник «abc\\» съедал закрывающую кавычку —
    причина бана уезжала в срок), переводы строк и лишние пробелы -> один пробел."""
    return " ".join(str(text or "").replace('"', "'").replace("\\", "/").split())


def arg(text):
    """Строка в кавычках для консоли сервера."""
    return f'"{clean(text)}"'


def sid_ok(sid):
    s = str(sid or "")
    return s.isdigit() and len(s) == 17


def cmd_mute(sid):
    return f"mute {arg(sid)}"


def cmd_unmute(sid):
    return f"unmute {arg(sid)}"


def cmd_kick(sid, reason):
    return f"kick {arg(sid)} {arg(reason or 'Кик администратором')}"


def cmd_ban(sid, name, reason, term=""):
    tail = f" {term}" if term else ""
    return f"banid {sid} {arg(name or 'unnamed')} {arg(reason or 'Бан администратором')}{tail}"


def cmd_writecfg():
    return "server.writecfg"


def cmd_deleteby(sid):
    return f"entity.deleteby {sid}"


def due_unmutes(mutes, now, online):
    """SteamID, у которых срок мута вышел и которые сейчас в сети (команда unmute работает только для них)."""
    return [sid for sid, until in (mutes or {}).items() if float(until or 0) <= now and sid in online]


# Ответ сервера, по которому видно, что команда не выполнена. Ванильные mute/unmute при успехе молчат,
# kick отвечает «Kicked: <ник>», banid — «Banned User: <SteamID> - "<ник>" for "<причина>"»,
# entity.deleteby — «Deleted N entities»; при ошибке — «Player not found», «This doesn't appear to be
# a 64bit steamid», «Command not found», текст исключения.
FAIL_MARKERS = (
    "not found", "no player", "can't find", "cannot find", "couldn't find", "could not", "unknown", "usage",
    "invalid", "exception", "error", "failed", "doesn't appear", "not a valid", "permission", "denied",
)


def reply_failed(text, *known):
    """True — в ответе сервера есть признак ошибки. known — ник, причина и т. п.: их текст не проверяется
    (причина «not found in base» не должна выглядеть как ошибка)."""
    t = str(text or "")
    for k in sorted((str(x) for x in known if x), key=len, reverse=True):
        t = t.replace(k, " ").replace(clean(k), " ")
    t = t.casefold()
    return any(m in t for m in FAIL_MARKERS)


# Команды модерации, набранные вручную в окне «Консоль», тоже пишутся в журнал действий.
CONSOLE_VERBS = {
    "mute", "unmute", "kick", "kickall", "ban", "banid", "unban", "removeid", "teleport", "teleport2me",
    "teleportany", "teleportpos", "teleport2marker", "teleport2owneditem", "teleport2autheditem",
    "deleteby", "moderatorid", "ownerid", "removemoderator", "removeowner", "giveto",
}
_PREFIXES = ("global.", "entity.", "inventory.")


def console_verb(cmd):
    """Команда из окна «Консоль» -> её имя, если это действие над игроком (mute, kick, banid…), иначе None."""
    parts = str(cmd or "").strip().split(None, 1)
    if not parts:
        return None
    verb = parts[0].casefold()
    for p in _PREFIXES:
        if verb.startswith(p):
            verb = verb[len(p):]
            break
    return verb if verb in CONSOLE_VERBS else None


def console_target(cmd):
    """Первый аргумент команды (обычно ник или SteamID игрока) — для журнала."""
    parts = str(cmd or "").strip().split(None, 1)
    if len(parts) < 2:
        return ""
    rest = parts[1].strip()
    if rest[:1] == '"':
        end = rest.find('"', 1)
        return rest[1:end] if end > 0 else rest[1:]
    return rest.split()[0]
