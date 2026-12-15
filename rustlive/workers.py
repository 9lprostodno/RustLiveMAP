"""Rust Live Map: модуль workers."""

import json
import re
import shutil
import threading
import time
import websocket
from PySide6.QtCore import QThread, Signal
from collections import deque
from pathlib import Path
from urllib.parse import quote

from .chat import (
    DayLog,
    chat_file_line,
    parse_chat,
    search_chat_files,
)
from .config import (
    chat_dir,
    console_dir,
    log_error,
    map_output,
    mapsrc_dir,
    maps_dir,
    render_dir,
)
from .events import (
    LIVE_MARKERS_RE,
    is_chat_echo,
)
from .teams import parse_teaminfo
from .threads import track
from .weather import parse_weather_report
from .updatecheck import fetch_public
from .steamsetup import run_steps
from .mapsource import (
    MapNotReady,
    fetch_map,
    fetch_render_png,
    parse_map_name,
)
from .monuments import (
    compact_monuments,
    monuments_file_name,
    save_monuments,
)
from .maps import (
    crop_render_margin,
)
from .gamedata import (
    parse_bases,
    parse_players,
)


# ============================================================
# ПОТОКИ
# ============================================================

def rcon_ident(data):
    """Identifier сообщения RCON. Ответ на команду несёт номер запроса (у нас всегда > 0);
    рассылка сервера всем (консоль, чат) приходит с 0 или -1."""
    v = data.get("Identifier") if isinstance(data, dict) else None
    if isinstance(v, bool):
        return 0
    try:
        return int(v)
    except (TypeError, ValueError):
        return 0


class _RconThread(QThread):
    """Общая база: своё WebSocket-соединение + запрос команды с быстрой реакцией на stop()."""

    def __init__(self, cfg):
        super().__init__()
        self.cfg = dict(cfg)
        self._stop = False
        self._ident = 1000
        self._ws = None           # текущее соединение: stop() обрывает его, чтобы поток не ждал ответа
        self.last_ms = 0.0        # время последнего запроса (отправка -> ответ), мс
        self.last_bytes = 0       # размер ответа последнего запроса, байт
        track(self)

    def stop(self):
        """Просьба остановиться: флаг + обрыв сокета (ожидание ответа прерывается сразу, а не по таймауту)."""
        self._stop = True
        ws = self._ws
        if ws is not None:
            try:
                ws.abort()
            except Exception:
                pass

    def _on_other(self, data):
        """Сообщение, пришедшее во время ожидания ответа, но не ответ на этот запрос (рассылка сервера)."""

    def _sleep(self, seconds):
        end = time.time() + seconds
        while not self._stop and time.time() < end:
            time.sleep(0.05)

    def _connect(self):
        cfg = self.cfg
        url = f"ws://{cfg['rcon_host']}:{int(cfg['rcon_port'])}/{quote(str(cfg['rcon_password']), safe='')}"
        ws = websocket.WebSocket()
        self._ws = ws
        if self._stop:
            raise ConnectionAbortedError("остановлено")
        ws.connect(url, timeout=5)
        if self._stop:                 # stop() пришёл во время подключения — сокет ещё не был открыт
            self._close(ws)
            raise ConnectionAbortedError("остановлено")
        return ws

    def _query(self, ws, command, timeout=5):
        self._ident += 1
        ident = self._ident
        t_send = time.perf_counter()
        ws.send(json.dumps({"Identifier": ident, "Message": command, "Stacktrace": "", "Type": 3}))
        deadline = time.time() + timeout
        while not self._stop:
            remaining = deadline - time.time()
            if remaining <= 0:
                return None
            try:
                # короткие «квантизации» ожидания, чтобы stop() срабатывал быстро
                ws.settimeout(min(0.5, remaining))
                raw = ws.recv()
            except websocket.WebSocketTimeoutException:
                continue
            if not raw:
                continue
            try:
                data = json.loads(raw)
            except Exception:
                continue
            if not isinstance(data, dict):
                continue
            if data.get("Identifier") != ident:
                self._on_other(data)
                continue
            msg = data.get("Message")
            self.last_ms = (time.perf_counter() - t_send) * 1000
            self.last_bytes = len(raw) if isinstance(raw, (str, bytes)) else 0
            if isinstance(msg, str):
                try:
                    return json.loads(msg)
                except Exception:
                    return msg
            return msg
        return None

    def _close(self, ws):
        if ws is not None and ws is self._ws:
            self._ws = None
        if ws:
            try:
                ws.close(timeout=1)        # зависший сервер не держит поток дольше секунды
            except Exception:
                pass


RE_ENV_TIME = re.compile(r"env\.time\W*", re.IGNORECASE)


def parse_env_time(res):
    """Ответ на env.time -> часы 0..24 (float) или None. Понимает «env.time: 14.5» и «… 14:30»."""
    text = str(res or "")
    m = RE_ENV_TIME.search(text)
    if m:
        text = text[m.end():]
    m = re.search(r"(\d{1,2}):(\d{2})", text)
    if m and int(m.group(1)) < 24 and int(m.group(2)) < 60:
        h = int(m.group(1)) % 12 if re.search(r"[AP]M", text, re.IGNORECASE) else int(m.group(1))
        if re.search(r"PM", text, re.IGNORECASE):
            h += 12
        return h + int(m.group(2)) / 60.0
    m = re.search(r"-?\d+(?:[.,]\d+)?", text)
    if not m:
        return None
    v = float(m.group(0).replace(",", "."))
    return v if 0 <= v <= 24 else None


def parse_serverinfo(res):
    """Ответ на serverinfo (JSON, возможно с префиксом) -> dict или None."""
    if isinstance(res, dict):          # _query уже разобрал JSON-ответ
        return res
    text = str(res or "")
    a, b = text.find("{"), text.rfind("}")
    if a < 0 or b <= a:
        return None
    try:
        d = json.loads(text[a:b + 1])
    except ValueError:
        return None
    return d if isinstance(d, dict) else None


def fmt_uptime(secs):
    secs = int(secs or 0)
    d, rem = divmod(secs, 86400)
    h, rem = divmod(rem, 3600)
    m = rem // 60
    return f"{d}д {h}ч" if d else f"{h}ч {m:02d}м"


def fmt_mem(mb):
    mb = float(mb or 0)
    return f"{mb / 1024:.1f} ГБ" if mb >= 1024 else f"{mb:.0f} МБ"


# Сервер ещё загружает мир: строки загрузки из консоли (RCON открывается раньше, чем мир готов)
RE_BOOT_LINE = re.compile(
    r"^(?:\[\d+(?:[.,]\d+)?s\] |Loading Scene\b|Generating procedural map\b|Destroying \d+ old entities"
    r"|Spawning \d+ entities from |Postprocessing \d+ entities|Initializing \d+ |\[RustNav\] Loading navmesh"
    r"|Enforcing SpawnPopulation|Bootstrap Startup|\[Bootstrap\] (?!completed))")
BOOT_READY = "Server startup complete"


class BootGate:
    """Можно ли уже спрашивать погоду. weather.report, отправленный, пока сервер грузит мир, падает на сервере
    с NullReferenceException (видно в его логе). RCON открывается раньше мира, поэтому после подключения:
      * видна строка «Server startup complete» — можно;
      * видны строки загрузки мира — ждём «Server startup complete» (не дольше CAP);
      * ничего не видно GRACE секунд — сервер уже работал до подключения, можно."""
    GRACE = 10.0
    CAP = 900.0

    def __init__(self, now):
        self.since = now
        self.state = None            # None — неизвестно | "loading" | "ready"
        self.loading_at = 0.0

    def feed(self, text, now):
        for line in str(text or "").splitlines():
            line = line.strip()
            if line.startswith(BOOT_READY):
                self.state = "ready"
            elif RE_BOOT_LINE.match(line):
                self.state, self.loading_at = "loading", now

    def failed(self, now):
        """weather.report упал на сервере (NullReferenceException): мир ещё не готов — ждём строку готовности."""
        self.state, self.loading_at = "loading", now

    def loading(self, now):
        return self.state == "loading" and now - self.loading_at < self.CAP

    def ready(self, now):
        if self.state == "ready":
            return True
        if self.state == "loading":
            return not self.loading(now)
        return now - self.since >= self.GRACE


class RconWorker(_RconThread):
    """Опрос игроков (быстрый цикл), времени суток и serverinfo."""
    players_updated = Signal(list)
    players_stale = Signal()       # сервер не ответил на запрос списка игроков — прежний список устарел
    time_updated = Signal(float)
    info_updated = Signal(dict)
    weather_updated = Signal(dict)
    status_changed = Signal(str, bool)

    TIME_EVERY = 5.0
    INFO_EVERY = 12.0
    WEATHER_EVERY = 300.0         # погода меняется медленно: раз в 5 минут
    WEATHER_RETRY = 30.0          # сервер не ответил или ответ не разобран — повторить через 30 с, а не через 5 минут

    def __init__(self, cfg):
        super().__init__(cfg)
        self.boot = BootGate(time.time())

    def _on_other(self, data):
        """Рассылка консоли сервера, пришедшая между ответами: следим, загрузился ли мир."""
        msg = data.get("Message")
        if not isinstance(msg, str):
            return
        now = time.time()
        self.boot.feed(msg, now)
        if "NullReferenceException" in msg and "Weather.report" in (msg + str(data.get("Stacktrace") or "")):
            self.boot.failed(now)

    def _poll_players(self, ws):
        res = self._query(ws, self.cfg["players_command"])
        if self._stop:
            return
        if res is None:                # таймаут: список не стираем, окно пометит его как устаревший
            self.players_stale.emit()
        else:
            self.players_updated.emit(parse_players(res))

    def run(self):
        cfg = self.cfg
        while not self._stop:
            ws = None
            try:
                self.status_changed.emit("Подключение...", False)
                ws = self._connect()
                self.status_changed.emit(f"RCON: подключено ({cfg['rcon_host']}:{cfg['rcon_port']})", True)
                self.boot = BootGate(time.time())
                last_time = 0.0
                last_info = 0.0
                last_weather = 0.0
                while not self._stop:
                    self._poll_players(ws)
                    if time.time() - last_info >= self.INFO_EVERY:
                        last_info = time.time()
                        info = parse_serverinfo(self._query(ws, "serverinfo", timeout=5))
                        if info:
                            self.info_updated.emit(info)
                    if time.time() - last_time >= self.TIME_EVERY and not self.boot.loading(time.time()):
                        last_time = time.time()        # пока мир грузится, env.time отвечает 0 — не показываем полночь
                        h = parse_env_time(self._query(ws, "env.time", timeout=3))
                        if h is not None:
                            self.time_updated.emit(h)
                    if time.time() - last_weather >= self.WEATHER_EVERY and self.boot.ready(time.time()):
                        last_weather = time.time()
                        w = parse_weather_report(self._query(ws, "weather.report", timeout=8))
                        if w:
                            self.weather_updated.emit(w)
                        else:
                            last_weather -= self.WEATHER_EVERY - self.WEATHER_RETRY
                    self._sleep(float(cfg["update_interval"]))
            except Exception as e:
                if not self._stop:
                    self.status_changed.emit(f"RCON ошибка: {e}. Повтор через 3с", False)
                    self._sleep(3)
            finally:
                self._close(ws)
        self.status_changed.emit("RCON: отключено", False)


class BasesWorker(_RconThread):
    """Опрос шкафов в отдельном соединении: тяжёлый ответ не тормозит обновление игроков."""
    bases_updated = Signal(list)
    status_changed = Signal(str)

    def run(self):
        every = float(self.cfg.get("bases_interval") or 0)
        if every <= 0:
            return
        self._ident = 5000
        while not self._stop:
            ws = None
            try:
                ws = self._connect()
                while not self._stop:
                    res = self._query(ws, "server.listtoolcupboards", timeout=20)
                    if res is not None:
                        self.bases_updated.emit(parse_bases(res))
                    elif not self._stop:  # при таймауте прошлый список не стираем
                        self.status_changed.emit("Базы (TC): нет ответа от сервера")
                    self._sleep(every)
            except Exception as e:
                if not self._stop:
                    self.status_changed.emit(f"Базы (TC): ошибка ({e})")
                    self._sleep(5)
            finally:
                self._close(ws)


MIN_TEAM_GAP = 60.0      # минимальный интервал опроса одной команды, сек


class TeamsWorker(_RconThread):
    """Составы команд: global.teaminfo <steamid> — по одному игроку онлайн от каждой команды (раз в teams_interval
    секунд и сразу, когда у онлайн-команды поменялся состав онлайн). Отдельное соединение — игроков не тормозит."""
    team_info = Signal(dict)         # результат parse_teaminfo + "ts"
    status_changed = Signal(str)

    def __init__(self, cfg):
        super().__init__(cfg)
        self.targets = {}            # team (из playerlist) -> (steamid представителя, frozenset(steamid онлайн))
        self.extra = deque()         # steamid, по которым опросить срочно (кнопка в окне команды)
        self._done = {}              # team -> (время опроса, состав онлайн в тот момент)
        self._lock = threading.Lock()

    def set_targets(self, targets):
        with self._lock:
            self.targets = dict(targets)

    def ask(self, sid):
        self.extra.append(str(sid))

    def _ask_one(self, ws, sid):
        info = parse_teaminfo(self._query(ws, f"global.teaminfo {sid}", timeout=6))
        if info:
            info["ts"] = time.time()
            self.team_info.emit(info)
        return info

    def run(self):
        every = float(self.cfg.get("teams_interval") or 0)
        if every <= 0:
            return
        self._ident = 7000
        while not self._stop:
            ws = None
            try:
                ws = self._connect()
                while not self._stop:
                    while self.extra and not self._stop:
                        self._ask_one(ws, self.extra.popleft())
                    with self._lock:
                        targets = dict(self.targets)
                    now = time.time()
                    for team, (sid, online) in targets.items():
                        if self._stop:
                            break
                        prev = self._done.get(team)
                        if prev and (now - prev[0] < MIN_TEAM_GAP or (now - prev[0] < every and prev[1] == online)):
                            continue            # не чаще раза в минуту на команду, даже если онлайн-состав меняется
                        self._done[team] = (now, online)
                        self._ask_one(ws, sid)
                        self._sleep(0.2)           # не заваливаем сервер пачкой запросов
                    self._sleep(2.0)
            except Exception as e:
                if not self._stop:
                    self.status_changed.emit(f"Команды: ошибка ({e})")
                    self._sleep(5)
            finally:
                self._close(ws)


class ChatSearchWorker(QThread):
    """Поиск по архиву чата в фоне: на больших архивах окно не зависает."""
    done = Signal(int, str, list, bool)

    def __init__(self, token, folder, query, parent=None):
        super().__init__(parent)
        self.token, self.folder, self.query = token, folder, query
        track(self)

    def run(self):
        res, more = search_chat_files(self.folder, self.query, 500)
        self.done.emit(self.token, self.query, res, more)


class ConsoleWorker(_RconThread):
    # Одно соединение, два дела:
    #  1) игровой чат (push-сообщения RCON + опрос chat.tail как страховка);
    #  2) консольные строки сервера -> LogStore (убийства, смерти, входы/выходы, ивенты...).
    # Что куда идёт, решает Identifier сообщения:
    #  * номер нашего запроса chat.tail (любого из последних, не только последнего) — это чат;
    #  * номер нашей команды из окна «Консоль» — ответ на неё;
    #  * любой другой наш номер (> 0) — запоздавший ответ, его не разбираем (в нём может быть текст чата);
    #  * 0 / -1 — рассылка сервера: строки консоли, только они идут в статистику.
    chat_received = Signal(list)
    console_lines = Signal(list)       # [(время, тип, текст)] — свои строки: команды, ответы, модерация, ошибки
    server_lines = Signal(list)        # [(время, тип, текст)] — вывод консоли сервера (рассылка RCON)
    status_changed = Signal(str)
    link_changed = Signal(bool)        # True — подключились к консоли сервера, False — связь пропала
    host_seen = Signal(str)
    mod_result = Signal(int, str, bool)   # действие модерации: (номер, запись, отправлено ли серверу)
    mod_reply = Signal(int, str, str)     # ответ сервера на команду действия: (номер, команда, текст)
    mod_done = Signal(int)                # сервер обработал все команды действия (пришёл ответ на контрольный запрос)

    # Контрольный запрос после команд модерации. Сервер выполняет команды RCON по очереди и отвечает в том же
    # порядке, поэтому ответ на него означает: все команды действия выполнены, а у тех, на которые ответа
    # не было, ответа не будет (ванильные mute/unmute при успехе молчат). Команда только читает значение.
    MOD_MARK = "server.seed"
    GUARD_LOG = 60.0                      # ошибку базы/диска пишем в error.log не чаще раза в минуту

    MOD_TTL = 10.0                     # действие модерации не отправляется позже, чем через 10 с после нажатия

    # Первая неудача подряд — тихий быстрый повтор. Сервер Rust держит ограниченное число RCON-подключений
    # с одного адреса (на живом сервере — 5), а программа при старте и переподключении открывает сразу несколько;
    # прежние сокеты сервер освобождает не мгновенно. Одно подключение отбивалось («Invalid WebSocket Header»,
    # 10053/10054), и в чате висела ошибка, хотя через секунду всё подключалось.
    FIRST_RETRY = 1.5
    RETRY = 5

    POLL = 3.0
    TAIL = 40
    CHAT_IDS = 64                      # столько последних номеров запросов chat.tail помним

    def __init__(self, cfg, store):
        super().__init__(cfg)
        self.store = store
        self.chat_on = bool(cfg.get("chat_enabled", True))
        self.live_on = bool(cfg.get("live_stats", True))
        self.outbox = deque(maxlen=50)   # команды, введённые в приложении
        self.mod_box = deque(maxlen=50)  # действия модерации: (когда нажато, запись для журнала, [команды])
        self.connected = False           # соединение с консолью сейчас открыто (между повторами подключения — нет)
        self.cmds = {}                 # Identifier -> команда, ждём ответ
        self.mod_ids = {}              # Identifier -> номер действия модерации (команда из self.cmds)
        self.marks = {}                # Identifier контрольного запроса -> номер действия модерации
        self._guard_t = 0.0
        self.chat_ids = deque()        # номера наших запросов chat.tail (ответ на любой из них — чат)
        self._seen_set, self._seen_q = set(), deque()
        self._err_shown = False          # в панели чата висит «ошибка» — после подключения напишем «подключено»
        self.clog = DayLog(console_dir())
        self.chatlog = DayLog(chat_dir(), dedup=True)

    def send_command(self, cmd):
        """Команда серверу. Только при открытом соединении: во время переподключения команды не копятся,
        чтобы не выполниться потом, когда о них уже забыли. False — не принято."""
        if not self.connected or self._stop:
            return False
        self.outbox.append(cmd)
        return True

    def send_mod(self, note, cmds, action=0):
        """Действие модерации: строка «[Mod] …» в журнал консоли и команды — только при живом соединении.
        Если связь пропала (переподключение), действие не копится и не выполняется позже само:
        mod_result(номер, .., False). Ответы сервера — сигналы mod_reply и mod_done с тем же номером."""
        self.mod_box.append((time.time(), note, list(cmds), int(action or 0)))

    @staticmethod
    def _trim(d, n=200):
        while len(d) > n:                  # ответы, которые так и не пришли, не копим бесконечно
            d.pop(next(iter(d)))

    def _send(self, ws, cmd, now, action=0):
        self._ident += 1
        self.cmds[self._ident] = cmd
        self._trim(self.cmds)
        if action:
            self.mod_ids[self._ident] = action
            self._trim(self.mod_ids)
        ws.send(json.dumps({"Identifier": self._ident, "Message": cmd, "Stacktrace": "", "Type": 3}))
        self._emit_console([(now, "Cmd", "> " + cmd)])

    def _send_mark(self, ws, action):
        self._ident += 1
        self.marks[self._ident] = action
        self._trim(self.marks)
        ws.send(json.dumps({"Identifier": self._ident, "Message": self.MOD_MARK, "Stacktrace": "", "Type": 3}))

    def _send_mods(self, ws, now):
        while self.mod_box:
            _t, note, cmds, action = self.mod_box.popleft()
            sent = False
            try:
                self._emit_console([(now, "Mod", note)])
                for cmd in cmds:
                    self._send(ws, cmd, now, action)
                    sent = True
                if action:
                    self._send_mark(ws, action)
            finally:
                self.mod_result.emit(action, note, sent)

    def _guard(self, what, fn, *a):
        """Ошибка базы статистики или диска при разборе строки — не обрыв связи с сервером:
        раньше любое исключение здесь считалось разрывом, и консоль переподключалась по кругу."""
        try:
            return fn(*a)
        except Exception as e:
            now = time.time()
            if now - self._guard_t >= self.GUARD_LOG:
                self._guard_t = now
                log_error(f"Консоль сервера: ошибка ({what}): {type(e).__name__}: {e}")
                items = [(now, "Error", f"Ошибка записи ({what}): {e}. Связь с сервером не прервана.")]
                self._log(items)
                self.console_lines.emit(items)
            return None

    def _ask_chat(self, ws):
        self._ident += 1
        self.chat_ids.append(self._ident)
        while len(self.chat_ids) > self.CHAT_IDS:
            self.chat_ids.popleft()
        ws.send(json.dumps({"Identifier": self._ident, "Message": f"chat.tail {self.TAIL}",
                            "Stacktrace": "", "Type": 3}))

    def _drop_stale_mod(self, now, everything=False):
        while self.mod_box and (everything or now - self.mod_box[0][0] > self.MOD_TTL):
            _t, note, _c, action = self.mod_box.popleft()
            self._emit_console([(now, "Error", f"Нет связи с консолью сервера — не выполнено: {note}")])
            self.mod_result.emit(action, note, False)

    def _drop_outbox(self, now):
        while self.outbox:
            cmd = self.outbox.popleft()
            self._emit_console([(now, "Error", f"Нет связи с консолью сервера — команда не отправлена: {cmd}")])

    @staticmethod
    def _split(ts, typ, msg):
        text = msg if isinstance(msg, str) else ("" if msg is None else json.dumps(msg, ensure_ascii=False))
        return [(ts, typ, ln.rstrip()) for ln in text.splitlines() if ln.strip()]

    def _log(self, items):
        try:
            for ts, typ, text in items:
                prefix = "" if typ in ("Generic", "None", "", "Cmd") else f"[{typ}] "
                self.clog.write(ts, f"{time.strftime('%H:%M:%S', time.localtime(ts))} {prefix}{text}")
        except Exception:                   # диск полон / нет прав — консоль на экране работает дальше
            pass

    def _emit_console(self, items):
        self._log(items)
        if items:
            self.console_lines.emit(items)

    def _emit_server(self, items):
        self._log(items)
        if items:
            self.server_lines.emit(items)

    def _live(self, text):
        lines = []
        for line in str(text or "").splitlines():
            line = line.strip()
            if line[:1] == "(" and line[9:13] == ") | ":  # на случай, если префикс времени пришёл
                line = line[13:]
            if is_chat_echo(line):                        # «[CHAT] Ник : текст» — это чат, а не событие сервера
                continue
            if LIVE_MARKERS_RE.search(line):
                lines.append(line)
        if lines:
            self._guard("статистика", self.store.apply_live, time.time(), lines)

    @staticmethod
    def _last_int(v):
        nums = re.findall(r"-?\d+", str(v if v is not None else ""))
        return int(nums[-1]) if nums else None

    def _handshake(self, ws):
        # какой сейчас вайп (сид) и тот ли это сервер (hostname)
        seed = self._last_int(self._query(ws, "server.seed", timeout=4))
        world = self._last_int(self._query(ws, "server.worldsize", timeout=4))
        host = self._query(ws, "server.hostname", timeout=4)
        if self._stop:
            return
        if seed is not None:
            self._guard("вайп", self.store.note_seed, time.time(), seed, world, True)
        if host is not None:
            h = str(host)
            m = re.search(r'"(.*)"', h)
            h = (m.group(1) if m else h).strip()
            if h:
                self.host_seen.emit(h)

    def _fresh(self, entries):
        out = []
        for e in entries:
            k = e["key"]
            if k in self._seen_set:
                continue
            self._seen_set.add(k)
            self._seen_q.append(k)
            if len(self._seen_q) > 3000:
                self._seen_set.discard(self._seen_q.popleft())
            out.append(e)
        out.sort(key=lambda e: e["time"])
        return out

    def _on_other(self, data):
        """Сообщение, пришедшее во время запросов рукопожатия (server.seed и др.), — разбираем как обычно."""
        self._dispatch(data)

    def _dispatch(self, data):
        ident = rcon_ident(data)
        if ident in self.chat_ids or str(data.get("Type")) == "Chat":
            if ident in self.chat_ids:
                self.chat_ids.remove(ident)
            if self.chat_on:
                new = self._fresh(parse_chat(data.get("Message")))
                for e in new:
                    self._guard("лог чата", self.chatlog.write, e["time"], chat_file_line(e))
                if new:
                    self.chat_received.emit(new)
        elif ident in self.marks:                      # контрольный запрос после команд модерации
            self.mod_done.emit(self.marks.pop(ident))
        elif ident in self.cmds:                       # ответ на нашу команду
            cmd = self.cmds.pop(ident)
            action = self.mod_ids.pop(ident, 0)
            msg = data.get("Message")
            items = self._split(time.time(), "Reply", msg)
            self._emit_console(items or [(time.time(), "Reply", "(пустой ответ)")])
            if action:
                self.mod_reply.emit(action, str(cmd), "\n".join(t for _ts, _ty, t in items))
        elif ident > 0:
            return                                     # запоздавший ответ на наш прежний запрос — не событие сервера
        else:
            msg = data.get("Message")
            typ = str(data.get("Type") or "Generic")
            if typ == "Report":           # репорт F7 приходит JSON в несколько строк — одной строкой для «Новостей»
                try:
                    msg = json.dumps(json.loads(msg), ensure_ascii=False) if isinstance(msg, str) else msg
                except ValueError:
                    pass
            self._emit_server(self._split(time.time(), typ, msg))
            if self.live_on:
                self._live(msg)

    def run(self):
        self._ident = 9000
        fails = 0
        while not self._stop:
            ws = None
            try:
                ws = self._connect()
                fails = 0
                self.connected = True
                self.link_changed.emit(True)
                if self._err_shown:
                    self._err_shown = False
                    self.status_changed.emit("Консоль/чат: подключено")
                if self.live_on:
                    self._handshake(ws)
                last_poll = 0.0
                while not self._stop:
                    now = time.time()
                    self._drop_stale_mod(now)
                    self._send_mods(ws, now)
                    while self.outbox:          # команды из окна «Консоль»
                        self._send(ws, self.outbox.popleft(), now)
                    if self.chat_on and now - last_poll >= self.POLL:
                        last_poll = now
                        self._ask_chat(ws)
                    try:
                        ws.settimeout(0.5)
                        raw = ws.recv()
                    except websocket.WebSocketTimeoutException:
                        continue
                    if not raw:
                        continue
                    try:
                        data = json.loads(raw)
                    except Exception:
                        continue
                    if isinstance(data, dict):
                        self._dispatch(data)
            except Exception as e:
                was = self.connected
                self.connected = False
                if was:
                    self.link_changed.emit(False)
                now = time.time()
                self._drop_stale_mod(now, everything=True)    # связь пропала — ничего не выполнять потом
                self._drop_outbox(now)
                if not self._stop:
                    fails += 1
                    if fails == 1:
                        self._sleep(self.FIRST_RETRY)
                    else:
                        self._err_shown = True
                        self.status_changed.emit(f"Консоль/чат: ошибка ({e}). Повтор через {self.RETRY}с")
                        self._sleep(self.RETRY)
            finally:
                if self.connected:
                    self.connected = False
                    self.link_changed.emit(False)
                self.chat_ids.clear()
                self.marks.clear()             # ответов на прежнем соединении уже не будет
                self.mod_ids.clear()
                self._close(ws)
        self._drop_outbox(time.time())
        self.clog.close()
        self.chatlog.close()


# строка ответа целиком, с начала строки: «[CHAT] Вася : Saved map render to: …» — не она
RE_RENDER_SAVED = re.compile(r"^\s*Saved map render to:\s*(.+?\.png)\s*$", re.IGNORECASE | re.MULTILINE)
RE_RENDER_NAME = re.compile(r"map_(\d+)_(-?\d+)\.png", re.IGNORECASE)


def find_render_path(text):
    """'Saved map render to: D:\\Server\\rustds\\map_3750_505918.png' -> путь к png или None."""
    m = RE_RENDER_SAVED.search(str(text or ""))
    return m.group(1).strip() if m else None


def render_reply_path(data, ident):
    """Путь к карте из сообщения RCON, только если это ответ на наш world.rendermap (номер ident) или строка
    консоли сервера (0/-1), не чат, и имя файла — как у рендера сервера (map_<размер>_<сид>.png).
    Раньше путь брался из любого сообщения, и игрок мог написать в чат «Saved map render to: …»."""
    if not isinstance(data, dict) or str(data.get("Type")) == "Chat":
        return None
    if rcon_ident(data) not in (ident, 0, -1):
        return None
    path = find_render_path(data.get("Message"))
    if not path:
        return None
    name = path.replace("\\", "/").rsplit("/", 1)[-1]
    return path if parse_render_name(name) else None


def parse_render_name(name):
    """map_<размер>_<сид>.png -> (размер мира, сид) или None."""
    m = RE_RENDER_NAME.fullmatch(name)
    return (int(m.group(1)), m.group(2)) if m else None


class MapFetchWorker(_RconThread):
    """Просит сервер нарисовать карту (world.rendermap), ждёт строку «Saved map render to: <путь>»
    и копирует готовый png в папку профиля."""
    done = Signal(str, str)      # путь на сервере, копия в профиле
    missing = Signal(str)        # сервер сохранил карту, но файл отсюда не виден
    failed = Signal(str)

    WAIT_REPLY = 180             # сек: рендер большой карты бывает долгим
    WAIT_FILE = 15

    def __init__(self, cfg, dst, profile_id):
        super().__init__(cfg)
        self.dst = Path(dst)
        self.profile_id = profile_id

    def _wait_file(self, src):
        # файл может ещё дописываться — ждём, пока он появится и перестанет расти
        end = time.time() + self.WAIT_FILE
        last = -1
        while not self._stop and time.time() < end:
            try:
                size = src.stat().st_size
            except OSError:
                size = -1
            if size > 0 and size == last:
                return True
            last = size
            self._sleep(0.5)
        return False

    def run(self):
        ws = None
        try:
            ws = self._connect()
            self._ident += 1
            ws.send(json.dumps({"Identifier": self._ident, "Message": "world.rendermap",
                                "Stacktrace": "", "Type": 3}))
            deadline = time.time() + self.WAIT_REPLY
            path = None
            while not self._stop and time.time() < deadline and not path:
                try:
                    ws.settimeout(0.5)
                    raw = ws.recv()
                except websocket.WebSocketTimeoutException:
                    continue
                if not raw:
                    continue
                try:
                    data = json.loads(raw)
                except Exception:
                    continue
                path = render_reply_path(data, self._ident)
            if self._stop:
                return
            if not path:
                self.failed.emit("Сервер не прислал путь к карте (world.rendermap). Проверьте, что команда "
                                 "доступна на этом сервере.")
                return
            src = Path(path)
            self.dst.parent.mkdir(parents=True, exist_ok=True)
            got = False
            if not src.exists() and (self.cfg.get("srv_dir") or "").strip():
                # сервер на другом компьютере: забираем png через настроенный доступ к папке сервера
                for _ in range(5):
                    try:
                        if fetch_render_png(self.cfg, path, self.dst):
                            got = True
                            break
                    except Exception:
                        pass
                    if self._stop:
                        return
                    self._sleep(3)
            if not got:
                if not self._wait_file(src):
                    self.missing.emit(path)
                    return
                shutil.copy2(src, self.dst)
            info = parse_render_name(src.name)
            crop_render_margin(self.dst, info[0] if info else self.cfg.get("world_size"), force=True)
            self.done.emit(path, str(self.dst))
        except Exception as e:
            if not self._stop:
                self.failed.emit(f"{e}")
        finally:
            self._close(ws)


class MapSourceWorker(QThread):
    """Берёт файл карты .map из папки сервера (локально или по FTP) и кладёт копию в папку профиля."""
    status = Signal(str)
    done = Signal(str)
    failed = Signal(str)
    not_ready = Signal(str)      # карты текущего вайпа в папке ещё нет
    hostkey = Signal(str)        # отпечаток ключа SSH-сервера: запомнить при первом подключении

    def __init__(self, cfg, seed=None):
        super().__init__()
        self.cfg = dict(cfg)
        self.seed = seed
        self.profile_id = self.cfg.get("active_profile")
        self.dst_dir = mapsrc_dir()      # папка профиля — на момент запуска: смена сервера во время работы не путает
        track(self)

    def run(self):
        try:
            info = {}
            path = fetch_map(self.cfg, self.dst_dir, self.seed, self.status.emit, info, strict=bool(self.seed))
            if info.get("host_fp"):
                self.hostkey.emit(info["host_fp"])
            self.done.emit(str(path))
        except MapNotReady as e:
            self.not_ready.emit(str(e))
        except Exception as e:
            self.failed.emit(str(e) or e.__class__.__name__)


class MapRenderWorker(QThread):
    """Рисует png карты из .map и заодно вытаскивает из него монументы (кэш рядом с архивом карт)."""
    finished_ok = Signal(str)
    failed = Signal(str)

    def __init__(self, map_path, seed=None, out_path=None, profile_id=None):
        super().__init__()
        self.map_path = Path(map_path)
        self.seed = seed
        # Все пути — на момент запуска: если во время рендера переключили сервер, картинка и монументы
        # всё равно попадут в папку того сервера, для которого рисовали, а не в папку нового.
        self.out_path = Path(out_path) if out_path else map_output()     # по умолчанию — текущая карта профиля
        self.render_dir = render_dir()
        self.maps_dir = maps_dir()
        self.profile_id = profile_id
        track(self)

    def run(self):
        try:
            from rustmap_parser import ExportConfig, ExportOptions, RustMapExporter, TerrainOptions

            RENDER_DIR = self.render_dir
            RENDER_DIR.mkdir(parents=True, exist_ok=True)
            config = ExportConfig(
                map_path=self.map_path,
                output_dir=RENDER_DIR,
                exports=ExportOptions(terrain=TerrainOptions(full_size=True, formats=("png",)), monuments=True),
                status_updates=False,
                timing_debug=False,
            )
            result = RustMapExporter(config).run()
            generated = Path(result.full_map_image)
            if not generated.exists():
                raise FileNotFoundError(f"Результат рендера не найден: {generated}")
            out = self.out_path
            out.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(generated, out)
            self._save_monuments(result)
            self.finished_ok.emit(str(out))
        except Exception as e:
            self.failed.emit(str(e))

    def _save_monuments(self, result):
        """Подписи монументов — приятное дополнение: если не вышло, карта всё равно загружается."""
        try:
            mf = getattr(result, "monuments_file", None)
            if not mf:
                return
            data = compact_monuments(json.loads(Path(mf).read_text(encoding="utf-8")))
            info = parse_map_name(self.map_path.name)
            world = data["world"] or (info[0] if info else 0)
            seed = self.seed or (info[1] if info else None)
            if world and seed:
                save_monuments(self.maps_dir / monuments_file_name(world, seed), data)
        except Exception as e:
            log_error(f"Монументы из .map: {e}")


class UpdateWorker(QThread):
    """Один запрос к API обновлений в фоне (сеть — не в потоке интерфейса)."""
    done = Signal(dict)

    def __init__(self, url):
        super().__init__()
        self.url = url
        track(self)

    def run(self):
        try:
            r = fetch_public(self.url)
            self.done.emit({"ok": True, "build": r["build"], "updated": r["updated"], "at": time.time()})
        except Exception as e:
            self.done.emit({"ok": False, "err": f"{type(e).__name__}: {e}"[:200], "at": time.time()})


class SteamWorker(QThread):
    """Шаги steamcmd (скачивание, установка, обновление) в фоне; строки и прогресс — сигналами."""
    line = Signal(str)
    progress = Signal(dict)
    done = Signal(bool, str)

    def __init__(self, steps):
        super().__init__()
        self.steps = steps
        self._stop = False
        track(self)

    def stop(self):
        self._stop = True

    def run(self):
        try:
            ok, text = run_steps(self.steps, self.line.emit, self.progress.emit, lambda: self._stop)
        except Exception as e:
            ok, text = False, f"{type(e).__name__}: {e}"
        self.done.emit(ok, text)
