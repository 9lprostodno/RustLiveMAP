"""Rust Live Map: запуск и остановка локального сервера RustDedicated, без Qt.

Сервер стартует скрытым процессом, не привязанным к программе: закрытие или сбой программы его не останавливает.
Сведения о запущенном процессе лежат в localserver.json (pid, время, лог), поэтому после перезапуска программы
сервер находится снова. Вывод сервера идёт в файл лога (-logfile), программа его только читает."""

import json
import os
import socket
import subprocess
import time
from pathlib import Path

IS_WIN = os.name == "nt"
EXE_NAME = "RustDedicated.exe" if IS_WIN else "RustDedicated"
CREATE_NO_WINDOW = 0x08000000
CREATE_NEW_PROCESS_GROUP = 0x00000200
CREATE_BREAKAWAY_FROM_JOB = 0x01000000
STILL_ACTIVE = 259


def find_exe_dir(root):
    """Папка с RustDedicated: сама root, root/rustds или root/rust_dedicated (имя по умолчанию у steamcmd)."""
    if not root:
        return None
    r = Path(str(root))
    for d in (r, r / "rustds", r / "rust_dedicated"):
        if (d / EXE_NAME).is_file():
            return d
    return None


def find_steamcmd(root, custom=""):
    """steamcmd для обновления сервера: указанный файл, иначе рядом с папкой сервера — так его ставит мастер
    установки (…/Server/steam/steamcmd.exe при …/Server/rustds). -> Path или None."""
    from .steamsetup import steamcmd_exe
    c = str(custom or "").strip()
    if c and Path(c).is_file():
        return Path(c)
    if not root:
        return None
    r = Path(str(root))
    bases = [r]
    exe = find_exe_dir(root)
    if exe is not None and exe.parent not in bases:
        bases.insert(0, exe.parent)
    for b in bases:
        for sub in ("steam", "steamcmd", "."):
            p = steamcmd_exe(b / sub)
            if p.is_file():
                return p
    return None


def log_dir(data_dir):
    return Path(data_dir) / "serverlogs"


def new_log_path(data_dir, now=None):
    d = log_dir(data_dir)
    d.mkdir(parents=True, exist_ok=True)
    return d / ("output-" + time.strftime("%Y%m%d-%H%M%S", time.localtime(now or time.time())) + ".txt")


def prune_logs(data_dir, keep=20):
    """Оставляем последние keep файлов лога: каждый запуск пишет свой."""
    d = log_dir(data_dir)
    try:
        files = sorted((p for p in d.iterdir() if p.name.startswith("output-")), key=lambda p: p.stat().st_mtime)
    except OSError:
        return
    for p in files[:-keep]:
        try:
            p.unlink()
        except OSError:
            pass


def _state_path(data_dir):
    return Path(data_dir) / "localserver.json"


def read_state(data_dir):
    try:
        s = json.loads(_state_path(data_dir).read_text(encoding="utf-8"))
        return s if isinstance(s, dict) and s.get("pid") else None
    except (OSError, ValueError):
        return None


def write_state(data_dir, state):
    p = _state_path(data_dir)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, p)


def clear_state(data_dir):
    try:
        _state_path(data_dir).unlink()
    except OSError:
        pass


def _win_image(pid):
    import ctypes
    from ctypes import wintypes
    k = ctypes.windll.kernel32
    h = k.OpenProcess(0x1000, False, int(pid))              # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return None
    try:
        buf = ctypes.create_unicode_buffer(1024)
        n = wintypes.DWORD(1024)
        if k.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)):
            return buf.value
        return ""
    finally:
        k.CloseHandle(h)


def is_alive(pid, image=None):
    """Процесс с таким pid работает (и, если указан image, его имя файла совпадает: защита от повторного pid)."""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if IS_WIN:
        import ctypes
        from ctypes import wintypes
        k = ctypes.windll.kernel32
        h = k.OpenProcess(0x1000, False, pid)
        if not h:
            return False
        try:
            code = wintypes.DWORD()
            if not k.GetExitCodeProcess(h, ctypes.byref(code)) or code.value != STILL_ACTIVE:
                return False
        finally:
            k.CloseHandle(h)
        if image:
            img = _win_image(pid)
            return bool(img) and os.path.basename(img).lower() == os.path.basename(image).lower()
        return True
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    try:                                                    # зомби считаем завершённым
        if Path(f"/proc/{pid}/stat").read_text().split(")")[-1].split()[0] == "Z":
            return False
    except (OSError, IndexError):
        pass
    if image:
        try:
            return os.path.basename(os.readlink(f"/proc/{pid}/exe")) == os.path.basename(image)
        except OSError:
            return True
    return True


def port_in_use(port, host="127.0.0.1", timeout=0.5):
    """Что-то уже слушает этот TCP-порт (для RCON): сервер уже запущен или порт занят."""
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True
    except (OSError, ValueError):
        return False


def spawn(exe_dir, args, log_path=None):
    """Запускает RustDedicated скрытым процессом. Возвращает pid. Бросает OSError при неудаче."""
    exe = Path(exe_dir) / EXE_NAME
    kw = {"cwd": str(exe_dir), "stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL,
              "close_fds": True}
    if IS_WIN:
        # RustDedicated сам создаёт окно консоли (AllocConsole), и CREATE_NO_WINDOW его не скрывает.
        # Поэтому процесс запускается с обычной консолью, но окно скрыто через STARTUPINFO (SW_HIDE):
        # и готовая консоль, и созданная сервером получают скрытое состояние.
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        si.wShowWindow = 0                                     # SW_HIDE
        base = CREATE_NEW_PROCESS_GROUP                        # Ctrl+C программы сервер не касается
        kw["startupinfo"] = si
        try:
            p = subprocess.Popen([str(exe)] + list(args), creationflags=base | CREATE_BREAKAWAY_FROM_JOB, **kw)
        except OSError:                                        # задание (job) не разрешает выход — пробуем без него
            p = subprocess.Popen([str(exe)] + list(args), creationflags=base, **kw)
    else:
        p = subprocess.Popen([str(exe)] + list(args), start_new_session=True, **kw)
    return p.pid


def start(data_dir, exe_dir, args, log_path):
    """Запуск + запись состояния. Возвращает pid."""
    pid = spawn(exe_dir, args, log_path)
    write_state(data_dir, {"pid": pid, "started": time.time(), "log": str(log_path),
                           "exe": str(Path(exe_dir) / EXE_NAME)})
    return pid


def running(data_dir):
    """Состояние запущенного нами сервера, если процесс ещё жив; иначе None (и устаревшее состояние удаляется)."""
    s = read_state(data_dir)
    if not s:
        return None
    if is_alive(s["pid"], s.get("exe") if IS_WIN else None):   # имя образа сверяем только в Windows (защита от повторного pid)
        return s
    clear_state(data_dir)
    return None


def kill_tree(pid):
    """Принудительно завершает процесс вместе с дочерними."""
    if IS_WIN:
        subprocess.run(["taskkill", "/PID", str(int(pid)), "/T", "/F"], capture_output=True,
                       creationflags=CREATE_NO_WINDOW, timeout=20, check=False)
        return
    import signal
    try:
        os.kill(int(pid), signal.SIGKILL)
    except OSError:
        pass
