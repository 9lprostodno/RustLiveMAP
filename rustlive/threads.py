"""Rust Live Map: учёт фоновых потоков (QThread).

Python удаляет QThread, как только на него не остаётся ссылок. Если поток в этот момент ещё работает
(например, ждёт ответа от зависшего сервера), Qt завершает всю программу аварийно («QThread: Destroyed while
thread is still running»). Поэтому:
  * каждый поток программы записывается сюда (track) — при выходе видно, кто ещё работает;
  * поток, который окну больше не нужен, «отпускается» через Graveyard: ссылка на него хранится, пока он
    сам не закончится (сигнал finished), и только потом забывается."""

import weakref

from PySide6.QtCore import QObject, Slot

_all = weakref.WeakSet()


def track(t):
    """Запомнить поток (слабая ссылка: учёт не продлевает ему жизнь)."""
    try:
        _all.add(t)
    except TypeError:
        pass
    return t


def is_running(t):
    try:
        return bool(t.isRunning())
    except (RuntimeError, AttributeError):     # объект Qt уже удалён
        return False


def alive():
    """Потоки программы, которые сейчас работают."""
    return [t for t in list(_all) if is_running(t)]


class Graveyard(QObject):
    """Держит ссылки на остановленные, но ещё не закончившиеся потоки, пока те не завершатся сами.
    Живёт в потоке интерфейса: сигнал finished приходит сюда очередью, а не в сам завершающийся поток."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.items = set()

    def add(self, t):
        if t is None or not is_running(t):
            return
        self.items.add(t)
        try:
            t.finished.connect(self.reap)
        except (RuntimeError, AttributeError, TypeError):
            pass
        if not is_running(t):          # закончился, пока подключали сигнал
            self.reap()

    @Slot()
    def reap(self):
        """По сигналу finished (и раз в несколько секунд по таймеру окна): забыть закончившиеся потоки."""
        try:
            snd = self.sender()
        except (RuntimeError, AttributeError):
            snd = None
        for t in list(self.items):
            if t is snd or not is_running(t):
                try:
                    t.wait(500)            # finished приходит чуть раньше, чем поток окончательно выходит
                except (RuntimeError, AttributeError):
                    pass
                if not is_running(t):
                    self.items.discard(t)

    def __len__(self):
        return len(self.items)
