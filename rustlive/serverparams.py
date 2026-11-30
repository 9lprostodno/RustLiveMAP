"""Rust Live Map: параметры запуска RustDedicated — описание, проверка, сборка командной строки, импорт из .bat.

Модуль без Qt. Правило полей: заполнено — параметр попадает в команду, пусто — параметра нет (сервер берёт своё).
Перечень взят из официальной вики Facepunch (Creating a server); всё, чего здесь нет, вводится в «прочие аргументы»."""

import subprocess

# (ключ, подпись, тип, подсказка по умолчанию, (мин, макс) или None)
MAIN = (
    ("server.hostname", "Имя сервера", "str", "Rust server", None),
    ("server.port", "Порт игры (UDP)", "int", "28015", (1, 65535)),
    ("server.queryport", "Порт запросов (UDP)", "int", "", (1, 65535)),
    ("rcon.port", "RCON порт (TCP)", "int", "28016", (1, 65535)),
    ("server.worldsize", "Размер карты", "int", "3000", (1000, 6000)),
    ("server.seed", "Seed карты", "int", "случайный", (0, 2147483647)),
    ("server.maxplayers", "Слотов", "int", "50", (1, 5000)),
)
EXTRA = (
    ("server.identity", "Identity (папка данных)", "str", "my_server_identity", None),
    ("server.ip", "IP сервера", "str", "0.0.0.0", None),
    ("server.saveinterval", "Интервал сохранения, с", "int", "600", (10, 86400)),
    ("server.level", "Тип карты", "str", "Procedural Map", None),
)
# флаги и «фиксированные» параметры: показываются всегда, значения по умолчанию включены
FLAGS = (
    ("-batchmode", "-batchmode", "без графики (нужен для сервера)"),
    ("-silent-crashes", "-silent-crashes", "не показывать окно ошибки при падении"),
    ("-logfile", "-logfile", "писать вывод в файл лога (из него программа показывает консоль)"),
    ("rcon.web", "+rcon.web 1", "RCON по WebSocket (нужен программе)"),
)
FLAG_DEFAULTS = {"-batchmode": "1", "-silent-crashes": "1", "-logfile": "1", "rcon.web": "1"}
ALL_FIELDS = MAIN + EXTRA
KNOWN = {f[0] for f in ALL_FIELDS} | {"rcon.web", "rcon.password"}


def flag_on(params, key):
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
    if flag_on(params, "rcon.web"):
        args += ["+rcon.web", "1"]
    if password:
        args += ["+rcon.password", password]
    if flag_on(params, "-silent-crashes"):
        args.append("-silent-crashes")
    if logfile and flag_on(params, "-logfile"):
        args += ["-logfile", str(logfile)]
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
        if low == "-logfile":
            k += 2 if val_ok else 1                           # имя файла программа задаёт сама (с датой)
            continue
        extra.append(t)
        warns.append(f"Флаг «{t}» не из списка — перенесён в «прочие аргументы»")
        k += 1
    params.update(fl)
    return params, password, " ".join(extra), warns
