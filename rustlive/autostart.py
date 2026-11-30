"""Запуск программы вместе с Windows (HKCU\\...\\Run), без прав администратора."""

import sys

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE = "RustLiveMap"


def _winreg():
    try:
        import winreg
        return winreg
    except ImportError:
        return None


def command(exe=None):
    if exe is None:
        exe = sys.executable if getattr(sys, "frozen", False) else None
    return f'"{exe}" --minimized' if exe else None


def supported():
    return _winreg() is not None and getattr(sys, "frozen", False)


def is_enabled(reg=None):
    w = reg or _winreg()
    if w is None:
        return False
    try:
        with w.OpenKey(w.HKEY_CURRENT_USER, RUN_KEY, 0, w.KEY_READ) as k:
            w.QueryValueEx(k, VALUE)
        return True
    except OSError:
        return False


def current(reg=None):
    w = reg or _winreg()
    if w is None:
        return None
    try:
        with w.OpenKey(w.HKEY_CURRENT_USER, RUN_KEY, 0, w.KEY_READ) as k:
            return w.QueryValueEx(k, VALUE)[0]
    except OSError:
        return None


def set_enabled(on, exe=None, reg=None):
    """True при успехе. Без реестра (не Windows) — False."""
    w = reg or _winreg()
    if w is None:
        return False
    try:
        if on:
            cmd = command(exe)
            if not cmd:
                return False
            with w.CreateKey(w.HKEY_CURRENT_USER, RUN_KEY) as k:
                w.SetValueEx(k, VALUE, 0, w.REG_SZ, cmd)
        else:
            try:
                with w.OpenKey(w.HKEY_CURRENT_USER, RUN_KEY, 0, w.KEY_SET_VALUE) as k:
                    w.DeleteValue(k, VALUE)
            except OSError:
                pass
        return True
    except OSError:
        return False


def resync(want, exe=None, reg=None):
    """При старте: если включено, а путь в реестре устарел (папку перенесли) — обновить; если выключено — убрать."""
    if want:
        cmd = command(exe)
        if cmd and current(reg) != cmd:
            set_enabled(True, exe, reg)
    elif is_enabled(reg):
        set_enabled(False, exe, reg)
