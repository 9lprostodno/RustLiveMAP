"""Rust Live Map: параметры запуска RustDedicated — описание, проверка, сборка командной строки, импорт из .bat.

Модуль без Qt. Правило полей: заполнено — параметр попадает в команду, пусто — параметра нет (сервер берёт своё).
Перечень взят из официальной вики Facepunch (Creating a server); всё, чего здесь нет, вводится в «прочие аргументы»."""

import random
import subprocess

# (ключ, подпись, тип, подсказка по умолчанию, (мин, макс) или None)
MAIN = (
    ("server.hostname", "Имя сервера", "str", "Rust server", None),
    ("server.port", "Порт сервера (UDP)", "int", "28015 (подставляется: RCON порт − 1)", (1, 65535)),
    ("server.queryport", "Порт запросов (UDP)", "int", "не задавать (подставляется: RCON порт + 1)", (1, 65535)),
    ("rcon.port", "RCON порт (TCP)", "int", "28016", (1, 65535)),
    ("server.worldsize", "Размер карты", "int", "значение сервера Rust", (1000, 6000)),
    ("server.seed", "Seed карты", "int", "1337 (0 — случайный при запуске)", (0, 2147483647)),
    ("server.maxplayers", "Слотов", "int", "значение сервера Rust", (1, 5000)),
)
EXTRA = (
    ("server.saveinterval", "Интервал сохранения, с", "int", "600", (10, 86400)),
    ("server.level", "Тип карты", "str", "Procedural Map", None),
)
# Убраны из окна (2026-11-30): identity и IP. У уже настроенного сервера они не теряются — окно переносит их
# в «прочие аргументы» (смена identity = другая папка сохранений = пустой мир), а build_args пока передаёт как есть.
LEGACY = ("server.identity", "server.ip")
# Новый сервер (мастер установки): что подставить в пустые поля
NEW_DEFAULTS = {"server.worldsize": "4250", "server.maxplayers": "200"}
SEED_DEFAULT = "1337"          # пустой сид -> этот (передаётся явно); 0 -> случайный при запуске (resolve_seed)
# флаги и «фиксированные» параметры: показываются всегда, значения по умолчанию включены
FLAGS = (
    ("-batchmode", "-batchmode", "без графики (нужен для сервера)"),
    ("-silent-crashes", "-silent-crashes", "не показывать окно ошибки при падении"),
    ("-logfile", "-logfile", "писать вывод в файл лога (из него программа показывает консоль)"),
    ("rcon.web", "+rcon.web 1", "RCON по WebSocket (нужен программе)"),
    ("-autoupdate", "-autoupdate",
     "сервер сам завершается, когда в Steam выходит новая версия Rust; программа перезапускает его "
     "и перед запуском обновляет через steamcmd (нужна галочка «Обновлять перед запуском» в настройках)"),
)
FLAG_DEFAULTS = {"-batchmode": "1", "-silent-crashes": "1", "-logfile": "1", "rcon.web": "1", "-autoupdate": "0"}
ALL_FIELDS = MAIN + EXTRA
KNOWN = {f[0] for f in ALL_FIELDS} | {"rcon.web", "rcon.password"} | set(LEGACY)


def auto_ports(rcon):
    """RCON порт -> (порт сервера, порт запросов) = (RCON − 1, RCON + 1) или None, если порт не годится."""
    try:
        r = int(str(rcon).strip())
    except (TypeError, ValueError):
        return None
    if not 2 <= r <= 65534:
        return None
    return str(r - 1), str(r + 1)


def resolve_seed(params):
    """Сид 0 = «случайный при запуске»: выбираем случайный и возвращаем (новые params, сид) — его надо сохранить,
    чтобы следующий перезапуск поднял ту же карту (иначе каждый рестарт был бы вайпом). Иначе (params, None)."""
    if str((params or {}).get("server.seed", "")).strip() != "0":
        return params, None
    seed = str(random.randint(1, 2147483647))
    return dict(params, **{"server.seed": seed}), seed


def legacy_to_extra(params, extra=""):
    """identity / IP из сохранённых параметров -> в строку «прочих аргументов». -> (params без них, extra)."""
    p = dict(params or {})
    add = []
    for k in LEGACY:
        v = str(p.pop(k, "") or "").strip()
        if v:
            add.append(f'+{k} "{v}"' if " " in v else f"+{k} {v}")
    extra = " ".join(x for x in [str(extra or "").strip(), *add] if x)
    return p, extra


MANDATORY = {"-silent-crashes"}     # всегда включены: без него упавший сервер зависает с окном ошибки, а перезапуск не срабатывает


def flag_on(params, key):
    if key in MANDATORY:
        return True
    v = params.get(key)
    return FLAG_DEFAULTS.get(key, "") == "1" if v is None else str(v) == "1"


def _clean(params):
    return {k: str(v).strip() for k, v in (params or {}).items() if v is not None and str(v).strip() != ""}


def split_args(text):
    """Разбор строки «прочих аргументов» как в cmd: пробелы разделяют, двойные кавычки группируют."""
    out, cur, q, has = [], [], False, False
    for ch in text or "":
        if ch == '"':
            q, has = not q, True
        elif ch.isspace() and not q:
            if cur or has:
                out.append("".join(cur))
            cur, has = [], False
        else:
            cur.append(ch)
    if cur or has:
        out.append("".join(cur))
    return out


def validate(params, password, extra=""):
    """Список сообщений об ошибках; пустой — можно запускать."""
    p = _clean(params)
    errs = []
    for key, label, kind, _hint, rng in ALL_FIELDS:
        v = p.get(key)
        if v is None or kind != "int":
            continue
        try:
            n = int(v)
        except ValueError:
            errs.append(f"{label}: нужно целое число")
            continue
        if rng and not rng[0] <= n <= rng[1]:
            errs.append(f"{label}: от {rng[0]} до {rng[1]}")
    if not p.get("rcon.port"):
        errs.append("RCON порт: без него программа не сможет подключиться к серверу")
    if not password:
        errs.append("RCON пароль: укажите в блоке «Подключение к серверу»")
    if p.get("server.queryport") and p["server.queryport"] == p.get("server.port", "28015"):
        errs.append("Порт запросов не должен совпадать с портом игры")
    taken = [x for x in split_args(extra) if x.lower() in ("+rcon.password", "+rcon.port", "+rcon.web")]
    if taken:
        errs.append("В «прочих аргументах» не повторяйте " + ", ".join(sorted(set(taken))) + ": они задаются выше")
    return errs


def build_args(params, password, logfile=None, extra=""):
    """Список аргументов для запуска (без имени exe). Пароль — отдельным аргументом, оболочка не используется."""
    p = _clean(params)
    args = []
    if flag_on(params, "-batchmode"):
        args.append("-batchmode")
    for key, *_ in ALL_FIELDS:
        if key in p:
            args += ["+" + key, p[key]]
        elif key == "server.seed":
            args += ["+server.seed", SEED_DEFAULT]          # пусто — стандартный сид, явно
    for key in LEGACY:                                       # старые сохранённые параметры, которых нет в окне
        if key in p:
            args += ["+" + key, p[key]]
    if flag_on(params, "rcon.web"):
        args += ["+rcon.web", "1"]
    if password:
        args += ["+rcon.password", password]
    if flag_on(params, "-silent-crashes"):
        args.append("-silent-crashes")
    if logfile and flag_on(params, "-logfile"):
        args += ["-logfile", str(logfile)]
    if flag_on(params, "-autoupdate"):
        args.append("-autoupdate")
    args += split_args(extra)
    return args


def preview(params, password, logfile=None, extra="", exe="RustDedicated.exe"):
    """Командная строка для показа пользователю: пароль заменён звёздочками."""
    a = build_args(params, "\0", logfile, extra)
    line = subprocess.list2cmdline([exe] + a)
    return line.replace("\0", "******")


def _tokens(line):
    out, cur, q, has = [], [], False, False
    for ch in line:
        if ch == '"':
            q, has = not q, True
        elif ch.isspace() and not q:
            if cur or has:
                out.append("".join(cur))
            cur, has = [], False
        else:
            cur.append(ch)
    if cur or has:
        out.append("".join(cur))
    return out


def parse_bat(text):
    """Разбор .bat: ищем строку с RustDedicated.exe. Возвращает (params, password, extra, warnings)."""
    vars_, lines, buf = {}, [], ""
    for raw in (text or "").replace("\r", "").split("\n"):
        s = raw.rstrip()
        if s.endswith("^"):                                   # перенос строки
            buf += s[:-1] + " "
            continue
        lines.append(buf + s)
        buf = ""
    if buf:
        lines.append(buf)
    cmd = None
    for ln in lines:
        t = ln.strip()
        low = t.lower()
        if low.startswith("set ") and "=" in t:
            k, _, v = t[4:].partition("=")
            vars_[k.strip().strip('"').lower()] = v.strip().strip('"')
        elif "rustdedicated" in low and cmd is None and not low.startswith(("rem ", "::", "echo ")):
            cmd = t
    if cmd is None:
        return {}, "", "", ["В файле не найдена строка запуска RustDedicated.exe"]
    warns = []

    def sub(tok):
        if "%" not in tok:
            return tok
        out = tok
        for k, v in vars_.items():
            out = out.replace(f"%{k}%", v).replace(f"%{k.upper()}%", v)
        if "%" in out:
            warns.append(f"Не удалось подставить переменную в «{tok}» — проверьте значение вручную")
        return out
    toks = [sub(t) for t in _tokens(cmd)]
    i = next((k for k, t in enumerate(toks) if "rustdedicated" in t.lower()), -1)
    toks = toks[i + 1:]
    params, extra, password = {}, [], ""
    fl = {}
    k = 0
    while k < len(toks):
        t = toks[k]
        nxt = toks[k + 1] if k + 1 < len(toks) else None
        val_ok = nxt is not None and not (nxt.startswith("+") or (nxt.startswith("-") and not nxt[1:].replace(".", "").isdigit()))
        if t.startswith("+") and len(t) > 1:
            key = t[1:]
            if key == "rcon.password":
                password = nxt if val_ok else ""
                k += 2 if val_ok else 1
                continue
            if key == "rcon.web":
                fl["rcon.web"] = "1" if (nxt or "").lower() in ("1", "true") else "0"
                k += 2 if val_ok else 1
                continue
            if key in KNOWN and val_ok:
                params[key] = nxt
                k += 2
                continue
            extra.append(t if not val_ok else f'{t} "{nxt}"' if " " in nxt else f"{t} {nxt}")
            if key not in KNOWN:
                warns.append(f"Параметр «{t}» не из списка — перенесён в «прочие аргументы»")
            k += 2 if val_ok else 1
            continue
        low = t.lower()
        if low in ("-batchmode", "-silent-crashes"):               # эти флаги у сервера под управлением программы всегда включены
            k += 1
            continue
        if low == "-autoupdate":
            fl["-autoupdate"] = "1"
            k += 1
            continue
        if low == "-logfile":
            k += 2 if val_ok else 1                           # имя файла программа задаёт сама (с датой)
            continue
        extra.append(t)
        warns.append(f"Флаг «{t}» не из списка — перенесён в «прочие аргументы»")
        k += 1
    params.update(fl)
    return params, password, " ".join(extra), warns
