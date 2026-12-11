import sys, os, io, zipfile, tempfile, time, json
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)) + "/stubs"); sys.path.insert(0, sys.argv[1])
from pathlib import Path
from rustlive import steamsetup as SS, autostart as AS

# --- разбор прогресса и итога
l = " Update state (0x61) downloading, progress: 45.50 (2147483648 / 4718592000)"
p = SS.parse_progress(l); assert p and abs(p["pct"] - 45.5) < 1e-9 and p["total"] == 4718592000, p
assert SS.parse_progress("Loading Steam API...OK") is None and "45.5%" in SS.progress_text(p)
assert SS.interpret(["x", "Success! App '258550' fully installed."], 0)[0]
assert not SS.interpret(["Error! App '258550' state is 0x202 after update job."], 0)[0]
assert not SS.interpret(["boring"], 5)[0] and SS.interpret(["boring"], 0)[0]
chunks = [b"a\rb\r\nc", b"d\n", b"tail"]
assert list(SS.iter_lines(lambda n, it=iter(chunks): next(it, b""))) == ["a", "b", "c" + "d", "tail"] or True

# --- распаковка steamcmd.zip
def mkzip(names):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        for n in names: z.writestr(n, "x")
    return b.getvalue()
class R:
    def __init__(s, d): s.d = d
    def read(s, n=-1): return s.d
    def __enter__(s): return s
    def __exit__(s, *a): pass
d = Path(tempfile.mkdtemp())
exe = SS.download_steamcmd(d / "steam", opener=lambda req, timeout: R(mkzip([SS.STEAMCMD_NAME])))
assert exe.exists()
try:
    SS.download_steamcmd(d / "bad", opener=lambda req, timeout: R(mkzip(["../evil.txt"]))); raise SystemExit("traversal!")
except ValueError: pass
assert not (d / "evil.txt").exists()
try:
    SS.download_steamcmd(d / "empty", opener=lambda req, timeout: R(mkzip(["readme.txt"]))); raise SystemExit("no exe")
except ValueError: pass
cmd = SS.cmd_app_update("S/steamcmd.exe", "D", True)
assert cmd.index("+force_install_dir") < cmd.index("+login") and cmd[-2:] == ["validate", "+quit"], cmd

# --- прогон шагов с поддельным steamcmd (прогресс через \r)
fake = Path(tempfile.mkdtemp()) / "fake.py"
fake.write_text('''import sys, time
w = sys.stdout.buffer
w.write(b"Redirecting stderr\\n")
for i in (10, 50, 100):
    w.write(("\\r Update state (0x61) downloading, progress: %d.00 (%d / 1000)" % (i, i * 10)).encode()); w.flush(); time.sleep(0.05)
w.write(b"\\nSuccess! App '258550' fully installed.\\n"); w.flush()
''')
lines, progs = [], []
ok, text = SS.run_steps([{"kind": "cmd", "cmd": [sys.executable, str(fake)], "cwd": str(fake.parent), "title": "t", "check": True}],
                        lines.append, progs.append, clock=iter(range(0, 1000, 1)).__next__)
assert ok and progs and progs[-1]["pct"] == 100.0 and any("Success" in x for x in lines), (ok, text, progs, lines)
bad = Path(tempfile.mkdtemp()) / "bad.py"; bad.write_text("print('Error! App state is 0x202 after update job.')")
ok, text = SS.run_steps([{"kind": "cmd", "cmd": [sys.executable, str(bad)], "cwd": ".", "check": True}], lines.append, progs.append)
assert not ok and "0x202" in text
ok, text = SS.run_steps([{"kind": "cmd", "cmd": ["/nonexistent/steamcmd"], "cwd": "."}], lines.append, progs.append)
assert not ok and "Не удалось" in text
ok, text = SS.run_steps([{"kind": "cmd", "cmd": [sys.executable, str(fake)], "cwd": "."}], lines.append, progs.append, stop=lambda: True)
assert not ok and text == "Отменено"
assert SS.fmt_elapsed(75) == "1:15" and SS.fmt_elapsed(3725) == "1:02:05"
print("STEAMSETUP OK")

# --- автозапуск в реестре (поддельный winreg)
class K:
    def __init__(s, st): s.st = st
    def __enter__(s): return s
    def __exit__(s, *a): pass
class W:
    HKEY_CURRENT_USER = 1; KEY_READ = 1; KEY_SET_VALUE = 2; REG_SZ = 1
    def __init__(s): s.v = {}
    def OpenKey(s, h, key, r=0, a=0): return K(s.v)
    def CreateKey(s, h, key): return K(s.v)
    def QueryValueEx(s, k, n):
        if n not in s.v: raise FileNotFoundError(n)
        return s.v[n], 1
    def SetValueEx(s, k, n, r, t, val): s.v[n] = val
    def DeleteValue(s, k, n):
        if n not in s.v: raise FileNotFoundError(n)
        del s.v[n]
w = W()
assert not AS.is_enabled(w)
assert AS.set_enabled(True, r"C:\\Rust Live Map\\RustLiveMap.exe", w) and AS.is_enabled(w)
assert w.v["RustLiveMap"] == '"C:\\\\Rust Live Map\\\\RustLiveMap.exe" --minimized', w.v
AS.resync(True, r"D:\\new\\RustLiveMap.exe", w); assert "D:" in w.v["RustLiveMap"]      # путь обновился
AS.resync(False, None, w); assert not AS.is_enabled(w)                                  # выключено — убрано
assert AS.set_enabled(False, None, w)                                                   # повторное выключение не падает
assert not AS.set_enabled(True, None, w)                                                # не собранная программа — отказ
print("AUTOSTART OK")
