import sys, os, time, tempfile
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)) + "/stubs"); sys.path.insert(0, sys.argv[1])
from pathlib import Path
import rustlive.dialogs_console as DC
from rustlive import localserver as LS

class Txt:
    def __init__(s, t=""): s.t = t
    def text(s): return s.t
    def setText(s, t): s.t = t
    def clear(s): s.t = ""
class View:
    def __init__(s): s.html = []
    def append(s, h): s.html.append(h)
    def clear(s): s.html = []
    def setHtml(s, h): s.html = h.split("<br>") if h else []
    def setUpdatesEnabled(s, v): pass
    def verticalScrollBar(s):
        return type("SB", (), {"value": lambda self: 0, "maximum": lambda self: 0, "setValue": lambda self, v: None})()
class Chk:
    def isChecked(s): return False
data = Path(tempfile.mkdtemp())
class Win:
    def __init__(s): s.console_buf = []; s._console_sinks = []; s.cfg = {"local_server": True}; s._srv_info = None; s.chat_worker = None; s.state = None; s.sent = []
    def ls_enabled(s): return s.cfg["local_server"]
    def ls_state(s): return s.state
    def ls_data_dir(s): return data
    def _console_html(s, ts, typ, text): return f"{typ}:{text}"
    def run_console_command(s, c): s.sent.append(c); return None
    def console_ready(s): return False
w = Win(); w.console_buf = [(1, "Generic", "из RCON 1")]
d = DC.ServerConsoleDialog(w)
d.view, d.flt, d.src, d.status, d.scroll, d.inp = View(), Txt(), Txt(), Txt(), Chk(), type("I", (Txt,), {"push": lambda s, c: None})()
class T:
    def isActive(s): return False
    def start(s, *a): pass
d._flush_t = T()
d.render()
assert d._mode == "rcon" and d.view.html == ["Generic:из RCON 1"], d.view.html
assert w._console_sinks == [d.on_rcon_lines]
d.poll(); assert "RCON" in d.src.t and "нет подключения" in d.src.t
d.on_rcon_lines([(2, "Generic", "ещё строка")]); d.flush(); assert d.view.html[-1] == "Generic:ещё строка"
# появился файл лога сервера: переключаемся на файл, строки RCON больше не дублируются
log = LS.new_log_path(data); log.write_text("Server startup complete\nNullReferenceException x\n", encoding="utf-8")
w.state = {"pid": 1, "log": str(log)}
d.poll(); assert d._mode == "file" and "файл лога" in d.src.t
d.flush(); assert d.view.html[:2] == ["Generic:Server startup complete", "Error:NullReferenceException x"], d.view.html
# строки, лежавшие в файле до открытия окна, — без времени (Rust его не пишет), и пояснение после них
assert d.view.html[2].startswith("Info:") and "до открытия окна" in d.view.html[2]
assert [it[0] for it in d.buf] == [None, None, None], list(d.buf)
d.on_rcon_lines([(3, "Generic", "дубль из RCON")], True); d.flush(); assert "дубль" not in " ".join(d.view.html)
d.on_rcon_lines([(3, "Mod", "Кик: X")]); d.flush(); assert d.view.html[-1] == "Mod:Кик: X"      # свои строки — видны
d.on_rcon_lines([(4, "Reply", "ответ на команду")]); d.flush(); assert d.view.html[-1] == "Reply:ответ на команду"
with open(log, "a", encoding="utf-8") as f: f.write("Бабочка[1] has spawned\n")
d.poll(); d.flush(); assert d.view.html[-1] == "Generic:Бабочка[1] has spawned"
assert d.buf[-1][0] is not None and abs(d.buf[-1][0] - time.time()) < 5        # новая строка — со временем появления
# перезапуск сервера: новый файл лога читается сначала
log2 = LS.new_log_path(data, time.time() + 5); log2.write_text("Bootstrap\n", encoding="utf-8")
w.state = {"pid": 2, "log": str(log2)}
d.poll(); d.flush(); assert d.view.html[-1] == "Generic:Bootstrap"
# ввод
d.inp.t = "status"; d.send(); assert w.sent == ["status"]           # строку «> status» пришлёт поток консоли
# сервер остановлен и состояния нет — берём последний лог по файлам; выключили режим — снова RCON
w.state = None; d.poll(); assert d._mode == "file"
w.cfg["local_server"] = False; d.poll(); assert d._mode == "rcon"
d.closeEvent(type("E", (), {"accept": lambda s: None, "ignore": lambda s: None})()) if False else None
print("CONSOLE DIALOG OK")
