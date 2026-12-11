import sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)) + "/stubs"); sys.path.insert(0, sys.argv[1])
import rustlive.window_tray as T
class Ev:
    ign = False
    def ignore(s): s.ign = True
class Tray:
    def __init__(s): s.msgs = []; s.hid = False
    def showMessage(s, *a): s.msgs.append(a)
    def hide(s): s.hid = True
class Box:
    pick = "stop"
    class ButtonRole: DestructiveRole = 1; AcceptRole = 2; RejectRole = 3
    def __init__(s, *a): s.b = {}
    def setWindowTitle(s, t): pass
    def setText(s, t): pass
    def addButton(s, t, r): s.b[t] = object(); return s.b[t]
    def exec(s): pass
    def clickedButton(s): return {"stop": s.b.get("Выйти и ОСТАНОВИТЬ сервер"), "keep": s.b.get("Выйти, сервер ОСТАВИТЬ работать")}.get(Box.pick)
T.QMessageBox = Box
class W(T.TrayMixin):
    def __init__(s, **k):
        s.cfg = {"tray_on_close": True, "local_server": True}; s.cfg.update(k)
        s._really_quit = False; s.tray = Tray(); s.hidden = False; s.alive = True; s._ls_stop = None; s._ls_exit_after = False
        s.stops = []; s.exited = False
    def hide(s): s.hidden = True
    def ls_enabled(s): return s.cfg["local_server"]
    def ls_state(s): return {"pid": 1} if s.alive else None
    def stop_local_server(s, exit_after=False): s.stops.append(exit_after)
    def finish_exit(s): s.exited = True
w = W(); e = Ev(); assert w.handle_close(e) and e.ign and w.hidden and len(w.tray.msgs) == 1     # крестик — в трей
w.handle_close(Ev()); assert len(w.tray.msgs) == 1                                              # подсказка один раз
w._really_quit = True; e = Ev(); assert not w.handle_close(e) and not e.ign                    # настоящий выход проходит
w = W(tray_on_close=False); e = Ev(); Box.pick = "cancel"; assert w.handle_close(e) and e.ign and not w.exited   # без трея, сервер жив: спрашиваем
w = W(); w.tray = None; e = Ev(); Box.pick = "keep"; assert w.handle_close(e) and w.exited                          # «оставить» → выход
w = W(); Box.pick = "stop"; w.request_exit(); assert w.stops == [True] and not w.exited          # «остановить» → выйдем после остановки
w = W(); Box.pick = "cancel"; w.request_exit(); assert not w.exited and not w.stops
w = W(); w.alive = False; w.request_exit(); assert w.exited                                      # сервер не запущен — без вопросов
w = W(); w._ls_stop = {"deadline": 0}; w.request_exit(); assert w._ls_exit_after and not w.exited
w = W(tray_on_close=False); w.alive = False; assert not w.handle_close(Ev())                      # трей выключен, сервера нет — обычное закрытие
print("TRAY OK")
