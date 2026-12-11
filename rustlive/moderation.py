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


def arg(text):
    """Строка в кавычках для консоли сервера: кавычки и переводы строк внутри ломают разбор аргументов."""
    s = " ".join(str(text or "").replace('"', "'").split())
    return f'"{s}"'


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
