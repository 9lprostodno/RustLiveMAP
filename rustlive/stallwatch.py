"""Rust Live Map: диагностика подвисаний интерфейса (stalls.log рядом с программой).

Таймер в потоке окна каждые 20 мс отмечается; сторожевой поток проверяет отметку. Если окно не отвечает дольше
THRESHOLD, сторож снимает стек потока окна (что именно выполняется) и после восстановления пишет в stalls.log:
длительность и где висело. Одинаковые места объединяются (сколько раз, максимум), файл ограничен по размеру.
Если в стеке нет Python-кода — окно было занято самим Qt (отрисовка, раскладка), это тоже пишется."""

import sys
import threading
import time
import traceback

from PySide6.QtCore import QObject, QTimer

from .config import BASE_DIR

THRESHOLD = 0.08          # сек: окно «подвисло», если не отвечает дольше
FLUSH_EVERY = 10.0        # сек: как часто дописывать сводку в файл
MAX_BYTES = 1_000_000     # stalls.log больше — начинаем заново
LOG_FILE = BASE_DIR / "stalls.log"
_OWN = ("stallwatch.py", "threading.py")


def _where(frame):
    """Стек потока окна -> короткая строка «файл:строка функция» (до 4 своих кадров, от внешнего к внутреннему)."""
    if frame is None:
        return "Qt (без Python-кода: отрисовка/раскладка/события)"
    rows = [f for f in traceback.extract_stack(frame) if "rustlive" in f.filename.replace("\\", "/")]
    if rows and rows[-1].name == "main" and rows[-1].filename.replace("\\", "/").endswith("app.py"):
        rows = []                            # стоит в app.exec(): Python не выполняется, занят сам Qt
    if not rows:
        return "Qt (без Python-кода: отрисовка/раскладка/события)"
    tail = rows[-4:]
    return " > ".join(f"{f.filename.replace(chr(92), '/').rsplit('/', 1)[-1]}:{f.lineno} {f.name}" for f in tail)


class StallWatch(QObject):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._beat = time.perf_counter()
        self._main = threading.get_ident()
        self._stats = {}             # место -> [сколько раз, максимум мс, сумма мс]
        self._reporters = []         # функции -> [строки] (сводки, которые надо дописать раз в FLUSH_EVERY)
        self._stop = False
        self._timer = QTimer(self)
        self._timer.setInterval(20)
        self._timer.timeout.connect(self._tick)
        self._thread = threading.Thread(target=self._watch, name="stall-watch", daemon=True)

    def start(self):
        self._beat = time.perf_counter()
        self._timer.start()
        self._thread.start()
        self._write(f"--- запуск {time.strftime('%Y-%m-%d %H:%M:%S')} (порог {int(THRESHOLD * 1000)} мс)\n")

    def stop(self):
        self._stop = True
        self._flush()

    def _tick(self):
        self._beat = time.perf_counter()

    def _watch(self):
        stall_from, places, last_flush = None, [], time.time()
        while not self._stop:
            time.sleep(0.02)
            now = time.perf_counter()
            lag = now - self._beat
            if lag > THRESHOLD:
                if stall_from is None:
                    stall_from = self._beat
                    places = []
                if len(places) < 3:              # что выполняется: снимок в начале и по ходу подвисания
                    w = _where(sys._current_frames().get(self._main))
                    if w not in places:
                        places.append(w)
            elif stall_from is not None:
                ms = (self._beat - stall_from) * 1000
                key = " | ".join(places) or "?"
                st = self._stats.setdefault(key, [0, 0.0, 0.0])
                st[0] += 1
                st[1] = max(st[1], ms)
                st[2] += ms
                stall_from = None
            if time.time() - last_flush >= FLUSH_EVERY:
                last_flush = time.time()
                self._flush()

    def add_reporter(self, fn):
        self._reporters.append(fn)

    def _flush(self):
        stats, self._stats = self._stats, {}
        extra = []
        for fn in self._reporters:
            try:
                extra += fn()
            except Exception:
                pass
        if not stats and not extra:
            return
        lines = [time.strftime("%H:%M:%S") + (" подвисания за последние секунды:" if stats else " замеры:")]
        for key, (n, mx, total) in sorted(stats.items(), key=lambda kv: -kv[1][2]):
            lines.append(f"  {n}× макс {mx:.0f} мс, всего {total:.0f} мс — {key}")
        self._write("\n".join(lines + extra) + "\n")

    @staticmethod
    def _write(text):
        try:
            if LOG_FILE.exists() and LOG_FILE.stat().st_size > MAX_BYTES:
                LOG_FILE.unlink()
            with open(LOG_FILE, "a", encoding="utf-8") as f:
                f.write(text)
        except OSError:
            pass
