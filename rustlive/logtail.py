"""Rust Live Map: чтение растущего файла лога (как tail -f), без Qt."""

import os
import re
from collections import deque

CHUNK = 1024 * 1024
ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
_ERR = re.compile(r"\b(error|exception|nullreference|fatal|crash)", re.I)
_WARN = re.compile(r"\b(warning|failed|invalid|kicking|\[eac\] kick|null on)", re.I)


def classify(line):
    if _ERR.search(line):
        return "Error"
    if _WARN.search(line):
        return "Warning"
    return "Generic"


class LogTail:
    """Читает дописанное в файл с прошлого вызова. Неполную последнюю строку придерживает до перевода строки.
    Если файл стал короче (сервер перезапущен и лог перезаписан) — читает заново с начала."""

    def __init__(self, path=None, from_start=False, tail_bytes=65536):
        self.path = None
        self.pos = 0
        self.carry = b""
        self.size_seen = 0
        self._last_plain = None
        if path:
            self.open(path, from_start, tail_bytes)

    def open(self, path, from_start=True, tail_bytes=65536):
        self.path = str(path)
        self.carry = b""
        self.size_seen = 0
        try:
            size = os.path.getsize(self.path)
        except OSError:
            size = 0
        self.pos = 0 if from_start else max(0, size - tail_bytes)
        self._skip_partial = (not from_start) and self.pos > 0   # начали с середины файла — первую строку отбросим

    def read_new(self):
        """Список новых строк (str). Нет файла или ничего нового — пусто."""
        if not self.path:
            return []
        try:
            size = os.path.getsize(self.path)
        except OSError:
            return []
        if size < self.pos:                                      # файл перезаписан
            self.pos, self.carry, self._skip_partial = 0, b"", False
        if size == self.pos:
            return []
        try:
            with open(self.path, "rb") as f:
                f.seek(self.pos)
                data = f.read(CHUNK)
        except OSError:
            return []
        self.pos += len(data)
        buf = self.carry + data
        parts = buf.split(b"\n")
        self.carry = parts.pop()                                 # последний кусок без перевода строки — ждём продолжения
        if self._skip_partial and parts:
            parts = parts[1:]
            self._skip_partial = False
        elif self._skip_partial:
            self._skip_partial = False
        return self._clean([p.rstrip(b"\r").decode("utf-8", "replace") for p in parts])

    def _clean(self, lines):
        """Rust пишет каждую строку дважды: обычную и с цветовыми кодами (ESC[37m…). Коды убираем, повтор отбрасываем."""
        out = []
        for ln in lines:
            if "\x1b" in ln:
                plain = ANSI.sub("", ln)
                if plain == self._last_plain:                    # цветная копия только что выведенной строки
                    self._last_plain = None
                    continue
                ln = plain
            self._last_plain = ln
            out.append(ln)
        return out


def latest_log(folder, prefix="output-"):
    """Самый свежий файл лога в папке или None."""
    try:
        files = [os.path.join(folder, n) for n in os.listdir(folder) if n.startswith(prefix)]
    except OSError:
        return None
    files = [f for f in files if os.path.isfile(f)]
    return max(files, key=os.path.getmtime) if files else None


class LineBuffer(deque):
    def __init__(self, maxlen=5000):
        super().__init__(maxlen=maxlen)
