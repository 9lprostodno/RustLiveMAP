"""Rust Live Map: установка и обновление сервера Rust через steamcmd (без Qt).

steamcmd берётся с официального адреса Valve. Для Rust Dedicated Server нужна анонимная учётная запись:
force_install_dir (строго до login) -> login anonymous -> app_update 258550 [validate]."""

import io
import os
import re
import shutil
import subprocess
import threading
import time
import urllib.request
import zipfile
from pathlib import Path

STEAMCMD_URL = "https://steamcdn-a.akamaihd.net/client/installer/steamcmd.zip"
APP_ID = "258550"
MIN_FREE_GB = 12
MAX_ZIP = 60 * 1024 * 1024
IS_WIN = os.name == "nt"
STEAMCMD_NAME = "steamcmd.exe" if IS_WIN else "steamcmd.sh"
CREATE_NO_WINDOW = 0x08000000

PROGRESS_RE = re.compile(r"Update state \((0x[0-9a-fA-F]+)\)\s*([A-Za-z ]+?),\s*progress:\s*([\d.]+)\s*\((\d+)\s*/\s*(\d+)\)")
OK_RE = re.compile(r"Success! App '\d+' (fully installed|already up to date)", re.I)
ERR_RE = re.compile(r"^(ERROR!|Error!|FAILED)", re.I)
STATE_HINTS = {"0x202": "обычно это нехватка места на диске", "0x602": "обычно файл занят или нет доступа на запись"}
STATE_NAMES = {"verifying install": "Проверка файлов", "downloading": "Загрузка", "preallocating": "Выделение места",
               "committing": "Запись на диск", "reconfiguring": "Подготовка", "validating": "Проверка"}


def steamcmd_exe(steam_dir):
    return Path(steam_dir) / STEAMCMD_NAME


def check_target(root, need_gb=MIN_FREE_GB):
    """Предупреждения о папке установки (список строк; пустой — всё хорошо)."""
    out = []
    r = Path(str(root))
    if not str(root).strip():
        return ["Папка не указана"]
    try:
        str(r).encode("ascii")
    except UnicodeEncodeError:
        out.append("В пути есть не латинские символы: steamcmd иногда плохо работает с такими путями")
    low = str(r).lower()
    if "program files" in low or "\\windows\\" in low:
        out.append("Лучше не ставить сервер в Program Files или Windows: там нет прав записи")
    probe = r
    while not probe.exists() and probe.parent != probe:
        probe = probe.parent
    try:
        free = shutil.disk_usage(str(probe)).free / 1024 ** 3
        if free < need_gb:
            out.append(f"Свободно {free:.1f} ГБ, нужно не меньше {need_gb} ГБ")
    except OSError:
        out.append("Не удалось узнать свободное место на диске")
    return out


def download_steamcmd(dest_dir, url=STEAMCMD_URL, opener=None, on_line=None):
    """Скачивает steamcmd.zip и распаковывает в dest_dir. Возвращает путь к исполняемому файлу."""
    dest = Path(dest_dir)
    dest.mkdir(parents=True, exist_ok=True)
    if on_line:
        on_line("Скачиваю steamcmd с сайта Valve…")
    op = opener or urllib.request.urlopen
    req = urllib.request.Request(url, headers={"User-Agent": "RustLiveMap"})
    with op(req, timeout=30) as r:
        data = r.read(MAX_ZIP + 1)
    if len(data) > MAX_ZIP:
        raise ValueError("слишком большой файл steamcmd")
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for info in z.infolist():
            name = info.filename.replace("\\", "/")
            target = (dest / name).resolve()
            if name.startswith("/") or ".." in name.split("/") or dest.resolve() not in target.parents and target != dest.resolve():
                raise ValueError(f"небезопасное имя в архиве: {info.filename}")
        z.extractall(dest)
    exe = steamcmd_exe(dest)
    if not exe.exists():
        raise ValueError(f"в архиве нет {STEAMCMD_NAME}")
    if on_line:
        on_line("steamcmd распакован: " + str(exe))
    return exe


def cmd_selfupdate(exe):
    return [str(exe), "+quit"]


def cmd_app_update(exe, install_dir, validate=False):
    """+force_install_dir строго до +login (требование steamcmd)."""
    return ([str(exe), "+force_install_dir", str(install_dir), "+login", "anonymous", "+app_update", APP_ID]
            + (["validate"] if validate else []) + ["+quit"])


def parse_progress(line):
    m = PROGRESS_RE.search(line or "")
    if not m:
        return None
    state, what, pct, done, total = m.groups()
    return {"state": state.lower(), "what": what.strip().lower(), "pct": float(pct), "done": int(done), "total": int(total)}


EXPECTED_BYTES = int(6.5 * 1024 ** 3)       # примерный объём установленного Rust Dedicated Server


def dir_size(path):
    total = 0
    for base, _dirs, files in os.walk(path):
        for n in files:
            try:
                total += os.path.getsize(os.path.join(base, n))
            except OSError:
                pass
    return total


def watch_dir(path, expected, on_progress, stop_evt, real_seen, period=1.5, size_fn=dir_size, clock=time.time, window=10.0):
    """steamcmd при выводе в канал не печатает процент до самого конца, поэтому следим за ростом папки установки:
    сообщаем, сколько уже на диске, скорость (среднее за последние ~10 с) и сколько прошло. Если пришёл настоящий
    прогресс steamcmd — замолкаем."""
    t0 = clock()
    samples = []                                   # (время, размер) за последние window секунд
    last = None
    while not stop_evt.wait(period):
        if real_seen:
            return
        try:
            done = size_fn(path)
        except Exception:
            continue
        now = clock()
        samples.append((now, done))
        while len(samples) > 2 and now - samples[0][0] > window:
            samples.pop(0)
        speed = 0.0
        if len(samples) >= 2 and samples[-1][0] > samples[0][0]:
            speed = max(0.0, (samples[-1][1] - samples[0][1]) / (samples[-1][0] - samples[0][0]))
        key = (done, int(now - t0))
        if key != last:
            last = key
            on_progress({"state": "approx", "what": "downloading", "approx": True, "done": done, "total": expected,
                         "speed": speed, "elapsed": now - t0, "pct": 0.0})


def fmt_elapsed(sec):
    sec = int(sec)
    return f"{sec // 3600}:{sec % 3600 // 60:02d}:{sec % 60:02d}" if sec >= 3600 else f"{sec // 60}:{sec % 60:02d}"


def fmt_speed(bps):
    return f"{bps / 1024 ** 2:.1f} МБ/с" if bps >= 1024 ** 2 else f"{bps / 1024:.0f} КБ/с"


def progress_text(p):
    if p.get("approx"):
        txt = f"Скачано {p['done'] / 1024 ** 3:.2f} ГБ · {fmt_speed(p['speed'])} · прошло {fmt_elapsed(p['elapsed'])}"
        if p["speed"] < 50 * 1024 and p["elapsed"] > 20:
            txt += " · прироста нет (проверка или распаковка файлов — это нормально)"
        return txt
    name = STATE_NAMES.get(p["what"], p["what"].capitalize())
    gb = lambda n: f"{n / 1024 ** 3:.2f}"
    return f"{name}: {p['pct']:.1f}% ({gb(p['done'])} / {gb(p['total'])} ГБ)"


def interpret(lines, code):
    """(успех, пояснение) по выводу и коду завершения шага app_update."""
    for ln in lines:
        if OK_RE.search(ln):
            return True, ln.strip()
    for ln in lines:
        m = re.search(r"state is (0x[0-9a-fA-F]+) after update job", ln)
        if m:
            hint = STATE_HINTS.get(m.group(1).lower())
            return False, ln.strip() + (f" — {hint}" if hint else "")
    for ln in lines:
        if ERR_RE.search(ln.strip()):
            return False, ln.strip()
    return (code == 0), ("завершено без явного подтверждения (код 0)" if code == 0 else f"steamcmd завершился с кодом {code}")


def iter_lines(read, stop=lambda: False):
    """Разбирает поток байтов на строки по \\n и \\r (прогресс steamcmd обновляется возвратом каретки)."""
    buf = b""
    while True:
        chunk = read(4096)
        if not chunk:
            break
        buf += chunk
        parts = re.split(rb"[\r\n]+", buf)
        buf = parts.pop()
        for p in parts:
            if p:
                yield p.decode("utf-8", "replace")
        if stop():
            break
    if buf.strip():
        yield buf.decode("utf-8", "replace")


def run_steps(steps, on_line, on_progress, stop=lambda: False, popen=subprocess.Popen, clock=time.time):
    """Выполняет шаги по порядку. Шаг: {"kind": "download", "dest": ...} или
    {"kind": "cmd", "cmd": [...], "cwd": ..., "title": "...", "check": True/False}.
    Возвращает (успех, текст)."""
    for st in steps:
        if stop():
            return False, "Отменено"
        if st["kind"] == "download":
            try:
                download_steamcmd(st["dest"], st.get("url", STEAMCMD_URL), on_line=on_line)
            except Exception as e:
                return False, f"Не удалось скачать steamcmd: {e}"
            continue
        on_line(st.get("title", "Запуск steamcmd"))
        kw = dict(cwd=str(st.get("cwd") or "."), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
        if IS_WIN:
            kw["creationflags"] = CREATE_NO_WINDOW
        try:
            p = popen(st["cmd"], **kw)
        except OSError as e:
            return False, f"Не удалось запустить steamcmd: {e}"
        seen, last, last_pct = [], 0.0, -1.0
        real_seen, stop_evt, th = [], threading.Event(), None
        if st.get("watch"):
            th = threading.Thread(target=watch_dir, daemon=True,
                                  args=(st["watch"], st.get("expected", EXPECTED_BYTES), on_progress, stop_evt, real_seen))
            th.start()
        for line in iter_lines(lambda n: p.stdout.read1(n) if hasattr(p.stdout, "read1") else p.stdout.read(n), stop):
            prog = parse_progress(line)
            if prog:
                real_seen.append(1)
                now = clock()
                if abs(prog["pct"] - last_pct) >= 0.1 and (now - last >= 0.4 or prog["pct"] >= 99.9):
                    last, last_pct = now, prog["pct"]
                    on_progress(prog)
                continue
            seen.append(line)
            del seen[:-200]
            on_line(line)
        if stop():
            stop_evt.set()
            try:
                p.kill()
            except OSError:
                pass
            return False, "Отменено"
        code = p.wait()
        stop_evt.set()
        if st.get("check"):
            ok, text = interpret(seen, code)
            if not ok:
                return False, text
    return True, "Готово"
