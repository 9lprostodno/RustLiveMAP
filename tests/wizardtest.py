import sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)) + "/stubs"); sys.path.insert(0, sys.argv[1])
from pathlib import Path
import rustlive.window_firstrun as F
from rustlive.window_firstrun import FirstRunMixin, EXISTING, INSTALL
ACC = F.QDialog.DialogCode.Accepted if hasattr(F.QDialog, "DialogCode") else 1
log = []
class MD:
    go = True
    def __init__(s, p=None): pass
    def exec(s): return F.QDialog.DialogCode.Accepted if MD.go else 0
    @property
    def choice(s): return MD.pick
class _DC: Accepted = 1
class _QD: DialogCode = _DC
F.QDialog = _QD
F.ModeDialog = MD
class _B(str):
    def __or__(s, o): return s
class Msg:
    @staticmethod
    def information(*a): log.append(("i", a[2]))
    @staticmethod
    def question(*a): log.append(("q", a[2])); return Msg.StandardButton.Yes
    class StandardButton: Yes = _B("Yes"); No = _B("No")
F.QMessageBox = Msg
class PD:
    ok = True
    def __init__(s, params, extra, pw, parent=None, new_server=False): s.p = params; log.append(("new", new_server))
    def setWindowTitle(s, t): log.append(("title", t))
    def exec(s): return F.QDialog.DialogCode.Accepted if PD.ok else 0
    def values(s): return {"rcon.port": "28020", "server.hostname": "T"}, "-nographics"
F.LocalServerParamsDialog = PD
class ID:
    ok = True
    def __init__(s, root, parent=None): s.installed_dir = Path("/x/rustds") if ID.ok else None; s.steamcmd = Path("/x/steam/steamcmd.exe")
    def exec(s): pass
F.InstallServerDialog = ID
F.save_config = lambda c: log.append(("save",))
class W(FirstRunMixin):
    def __init__(s): s.cfg = {"ls_root": "/r", "rcon_password": "pw", "rcon_port": 28016}; s.calls = []; s.settings_ok = True
    def open_settings(s, ask_folder=False, mode=None): s.calls.append(mode); return s.settings_ok
    def refresh_ls_action(s): s.calls.append("refresh")
    def start_rcon(s): s.calls.append("rcon")
    def start_local_server(s): s.calls.append("start")
w = W(); MD.pick = EXISTING; w.run_first_setup(); assert w.calls == [EXISTING]
w = W(); MD.go = False; w.run_first_setup(); assert w.calls == []
MD.go = True
w = W(); MD.pick = INSTALL; w.run_first_setup()
assert w.calls == [INSTALL, "refresh", "rcon", "start"] and w.cfg["rcon_port"] == 28020 and w.cfg["local_server"] and w.cfg["ls_root"] == str(Path("/x/rustds")) and w.cfg["ls_update"]
w = W(); w.settings_ok = False; w.run_install_wizard(); assert w.calls == [INSTALL]
w = W(); PD.ok = False; w.run_install_wizard(); assert "start" not in w.calls
PD.ok = True; ID.ok = False; w = W(); w.run_install_wizard(); assert "start" not in w.calls and w.cfg.get("local_server") is None
assert ("new", True) in log, "мастер установки открывает параметры как для нового сервера"
# автоподстановка портов от RCON: пустые и ранее подставленные поля следуют за RCON, ручные — нет
from rustlive.dialogs_localserver import LocalServerParamsDialog as D
class E:
    def __init__(s, t=""): s.t = t
    def text(s): return s.t
    def setText(s, t): s.t = t
d = D.__new__(D)
d.fields = {"rcon.port": E("28016"), "server.port": E(""), "server.queryport": E("")}
d._auto = {}
d.on_rcon_port()
assert (d.fields["server.port"].t, d.fields["server.queryport"].t) == ("28015", "28017")
d.fields["rcon.port"].t = "28080"; d.on_rcon_port()
assert (d.fields["server.port"].t, d.fields["server.queryport"].t) == ("28079", "28081"), "подставленное следует за RCON"
d.fields["server.port"].t = "30000"; d.fields["rcon.port"].t = "28090"; d.on_rcon_port()
assert (d.fields["server.port"].t, d.fields["server.queryport"].t) == ("30000", "28091"), "ручное значение не трогаем"
d.fields["rcon.port"].t = "abc"; d.on_rcon_port()
assert d.fields["server.queryport"].t == "28091"
# Настройки: при сервере на этом ПК карта и «Файлы сервера» — из его папки, steamcmd на своём месте не хранится
import tempfile as _tf
from pathlib import Path as _P
from rustlive import dialogs as DLG
from rustlive.localserver import EXE_NAME
from rustlive.steamsetup import STEAMCMD_NAME
_root = _P(_tf.mkdtemp()); (_root / "rustds").mkdir(); (_root / "rustds" / EXE_NAME).write_bytes(b"")
(_root / "steam").mkdir(); (_root / "steam" / STEAMCMD_NAME).write_bytes(b"")
class _T:
    def __init__(s, v): s.v = v
    def text(s): return s.v
    def value(s): return s.v
    def isChecked(s): return s.v
sd = DLG.SettingsDialog.__new__(DLG.SettingsDialog)
sd.host, sd.port, sd.password, sd.update_url = _T("127.0.0.1"), _T(28016), _T("pw"), _T("")
sd.box_ls, sd.ls_root, sd.ls_steamcmd = _T(True), _T(str(_root)), _T(str(_root / "steam" / STEAMCMD_NAME))
for _n in ("ls_update", "ls_validate", "ls_autorestart", "ls_autostart", "tray_on_close", "autostart"):
    setattr(sd, _n, _T(False))
sd._ls_params, sd._ls_extra = {"rcon.port": "28016"}, ""
sd._source_cfg = lambda: {"srv_proto": "ftp", "srv_ftp": True, "srv_dir": "/remote/x", "srv_root": "/remote"}
_cfg = {}
sd.apply(_cfg)
assert _cfg["srv_proto"] == "local" and _cfg["srv_dir"] == str(_root / "rustds") and not _cfg["srv_ftp"], _cfg
assert _cfg["srv_root"] == "" and _cfg["ls_steamcmd"] == "", "steamcmd на своём месте — путь не храним"
sd.box_ls = _T(False); _cfg = {}; sd.apply(_cfg)
assert _cfg["srv_proto"] == "ftp" and _cfg["srv_dir"] == "/remote/x", "удалённый сервер: папка из блока «Папка сервера»"
# программа открылась, а её сервер уже работает (упала / «оставить сервер») — подхват без перезапуска
from rustlive.window_localserver import LocalServerMixin
class _LS(LocalServerMixin):
    def __init__(s):
        s.said = []; s._ls_was_alive = None; s._ls_stop = None; s._ls_restart_at = None; s._ls_phase = None
    def ls_enabled(s): return True
    def ls_state(s): return {"pid": 4242}
    def refresh_ls_action(s): pass
    def _ls_say(s, t, typ="Cmd"): s.said.append(t)
_m = _LS(); _m.tick_localserver(); _m.tick_localserver()
assert len(_m.said) == 1 and "4242" in _m.said[0] and "уже работает" in _m.said[0], _m.said
print("WIZARD OK")
