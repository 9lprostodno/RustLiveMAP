"""Rust Live Map: модерация из меню игрока — мут чата, кик, бан, удаление имущества, телепорт (ванильные команды RCON).

Каждое действие получает номер и запись в журнале действий (actionlog.py). Результат определяется по ответу
сервера: после команд действия поток консоли шлёт контрольный запрос, и когда приходит ответ на него, все
ответы на команды действия уже получены (сервер выполняет команды RCON по очереди). Ответ с признаком ошибки
(«Player not found» и т. п.) — «ошибка», иначе — «выполнено». Нет ответа за MOD_WAIT секунд — «сервер не ответил».

Срок мута отсчитывает программа (у ванильного mute срока нет): таймер в профиле (cfg["mutes"]) снимается
только после того, как сервер подтвердил unmute; если не вышло — повтор позже, с паузой."""

import re
import time

from PySide6.QtWidgets import QDialog

from .actionlog import RESULT_FAIL, RESULT_NO_LINK, RESULT_OK, RESULT_TIMEOUT, ActionLog
from .config import save_config
from .dialogs_actions import ActionsWindow
from .dialogs_moderation import BanDialog, DeleteDialog, KickDialog
from .moderation import (
    MUTE_TERMS,
    cmd_ban,
    cmd_deleteby,
    cmd_kick,
    cmd_mute,
    cmd_unmute,
    cmd_writecfg,
    console_target,
    console_verb,
    due_unmutes,
    reply_failed,
    sid_ok,
)

_QUOTED = re.compile(r'"([^"]*)"')


class ModerationMixin:
    """Пункты под разделителем в меню игрока. Каждое действие пишется в журнал консоли строкой [Mod]
    и в журнал действий (data/actions.db)."""

    MOD_WAIT = 30.0                 # столько ждём ответа сервера на действие
    UNMUTE_RETRY = 60.0             # снять мут не вышло — повтор через минуту, дальше реже (до 30 мин)
    UNMUTE_RETRY_MAX = 1800.0

    # ---------- журнал ----------
    def action_log(self):
        log = getattr(self, "_action_log", None)
        if log is None:
            log = self._action_log = ActionLog()
        return log

    def _mod_state(self):
        if not hasattr(self, "_mod_pending"):
            self._mod_pending = {}          # номер действия -> что ждём от сервера
            self._mod_seq = 0
            self._unmute_wait = {}          # (профиль, SteamID) -> (когда пробовали, пауза до следующей попытки)
        return self._mod_pending

    def server_title(self):
        return f"{self.cfg.get('rcon_host') or ''}:{self.cfg.get('rcon_port') or ''}"

    def _journal(self, action, sid, name, cmds, **kw):
        try:
            rid = self.action_log().add(action, sid, name, profile_id=self.cfg.get("active_profile") or "",
                                        profile=self.profile_name(), server=self.server_title(),
                                        commands=cmds, **kw)
        except Exception:                  # журнал не должен мешать модерации
            rid = None
        self._actions_changed()
        return rid

    def _journal_result(self, rid, result, reply=None):
        if rid:
            try:
                self.action_log().set_result(rid, result, reply)
            except Exception:
                pass
        self._actions_changed()

    def open_actions(self, query=""):
        """Окно «Журнал действий»; query — сразу искать (SteamID игрока из его меню)."""
        win = getattr(self, "actions_win", None)
        if win is not None:
            try:
                if win.isVisible():
                    if query:
                        win.search.setText(str(query))
                    win.raise_()
                    win.activateWindow()
                    return
            except RuntimeError:
                pass
        win = ActionsWindow(self, query)
        self.actions_win = win
        win.destroyed.connect(lambda *_, w=win: self.actions_win is w and setattr(self, "actions_win", None))
        win.show()
        win.raise_()
        win.activateWindow()

    def _actions_changed(self):
        win = getattr(self, "actions_win", None)
        if win is not None:
            try:
                win.schedule_reload()
            except RuntimeError:            # окно журнала уже закрыто
                self.actions_win = None

    # ---------- отправка ----------
    def mod_connected(self):
        """Соединение с консолью открыто прямо сейчас (во время переподключения — нет)."""
        return self.console_ready()

    def mod_action(self, action, sid, name, cmds, note, *, reason="", term="", details="", known=(),
                   on_ok=None, on_fail=None, on_timeout=None, quiet=False):
        """Действие модерации: запись в журнал действий + команды серверу. False — нет связи, ничего не
        отправлено и не будет отправлено позже. Итог (выполнено / ошибка / нет ответа) приходит позже."""
        pending = self._mod_state()
        rid = self._journal(action, sid, name, cmds, reason=reason, term=term, details=details)
        if not self.mod_connected():
            if not quiet:
                self.on_console_lines([(time.time(), "Error", f"Нет связи с консолью сервера — не выполнено: {note}")])
                self.statusBar().showMessage("Нет связи с консолью сервера — действие не выполнено", 8000)
            self._journal_result(rid, RESULT_NO_LINK)
            if on_fail:
                on_fail(RESULT_NO_LINK)
            return False
        self._mod_seq += 1
        aid = self._mod_seq
        pending[aid] = {
            "t": time.time(), "note": note, "action": action, "rid": rid, "cmds": list(cmds), "replies": [],
            "known": tuple(str(x) for x in (name, reason, sid) + tuple(known) if x),
            "on_ok": on_ok, "on_fail": on_fail, "on_timeout": on_timeout,
        }
        self.chat_worker.send_mod(note, cmds, aid)
        self.statusBar().showMessage(f"Отправляется: {note}", 8000)
        return True

    def on_mod_result(self, aid, note, ok):
        """Поток консоли: команды действия ушли серверу (ok) или связь пропала раньше (не выполнено)."""
        st = self._mod_state().get(aid)
        if ok:
            self.statusBar().showMessage(f"Отправлено серверу: {note} — ждём ответ", 10000)
            return
        self.statusBar().showMessage(f"Нет связи с консолью сервера — не выполнено: {note}", 15000)
        if st is not None:
            self._mod_pending.pop(aid, None)
            self._journal_result(st["rid"], RESULT_NO_LINK)
            if st["on_fail"]:
                st["on_fail"](RESULT_NO_LINK)

    def on_mod_reply(self, aid, cmd, text):
        st = self._mod_state().get(aid)
        if st is not None:
            st["replies"].append((cmd, str(text or "")))

    def on_mod_done(self, aid):
        """Сервер выполнил все команды действия: итог по ответам."""
        st = self._mod_state().pop(aid, None)
        if st is None:
            return
        replies = st["replies"]
        reply = "\n".join(t for _c, t in replies if t)
        failed = [(c, t) for c, t in replies if reply_failed(t, *st["known"])]
        first = st["cmds"][0] if st["cmds"] else None
        primary_ok = not any(c == first for c, _t in failed)

        def short(t):
            return " ".join(str(t).split())[:160]

        if not failed:
            self._journal_result(st["rid"], RESULT_OK, reply)
            self.statusBar().showMessage(f"Выполнено: {st['note']}", 10000)
            if st["on_ok"]:
                st["on_ok"]()
        elif primary_ok:
            c, t = failed[0]
            self._journal_result(st["rid"], f"{RESULT_OK}, но «{c}»: {short(t)}", reply)
            self.statusBar().showMessage(f"Выполнено, но «{c}» — ошибка: {short(t)}", 15000)
            if st["on_ok"]:
                st["on_ok"]()
        else:
            _c, t = failed[0]
            self._journal_result(st["rid"], f"{RESULT_FAIL}: {short(t)}", reply)
            self.on_console_lines([(time.time(), "Error", f"Сервер не выполнил: {st['note']} — {short(t)}")])
            self.statusBar().showMessage(f"Сервер не выполнил: {st['note']} — {short(t)}", 15000)
            if st["on_fail"]:
                st["on_fail"](short(t))

    def sweep_mod_pending(self, now=None):
        """Действия без ответа сервера дольше MOD_WAIT — «сервер не ответил» (связь оборвалась и т. п.)."""
        now = now or time.time()
        pending = self._mod_state()
        for aid in [a for a, st in pending.items() if now - st["t"] > self.MOD_WAIT]:
            st = pending.pop(aid)
            reply = "\n".join(t for _c, t in st["replies"] if t)
            self._journal_result(st["rid"], RESULT_TIMEOUT, reply or None)
            if st["on_timeout"]:
                st["on_timeout"]()

    @staticmethod
    def _who(name, sid):
        return f"{name} ({sid})" if name and name != sid else str(sid)

    def add_moderation_menu(self, menu, sid, name, online):
        if not sid_ok(sid):
            return
        menu.addSeparator()
        if not self.mod_connected():
            menu.addAction("🛡 Модерация: нет подключения к консоли сервера").setEnabled(False)
            menu.addAction("🛡 Журнал действий…", lambda: self.open_actions(sid))
            return
        off = "" if online else " (игрок не в сети)"
        mute = menu.addMenu("🔇 Мут чата" + off)
        mute.setEnabled(online)
        until = (self.cfg.get("mutes") or {}).get(sid)
        if until:
            mute.addAction(f"Мут до {time.strftime('%H:%M', time.localtime(float(until)))}").setEnabled(False)
            mute.addSeparator()
        for label, secs in MUTE_TERMS:
            mute.addAction(label, lambda s=secs, lb=label: self.mute_player(sid, name, s, lb))
        mute.addSeparator()
        mute.addAction("Снять мут", lambda: self.unmute_player(sid, name))
        kick = menu.addAction("🚪 Кик…" + off, lambda: self.kick_player(sid, name))
        kick.setEnabled(online)
        menu.addAction("🚫 Бан…", lambda: self.ban_player(sid, name))
        menu.addAction("💣 Удалить всё имущество…", lambda: self.delete_property(sid, name))
        menu.addAction("🛡 Журнал действий…", lambda: self.open_actions(sid))

    # ---------- мут ----------
    def _mutes_of(self, pid):
        """(где лежат муты, копия словаря мутов) профиля pid: активного — в cfg, другого — в его записи."""
        if not pid or pid == self.cfg.get("active_profile"):
            return self.cfg, dict(self.cfg.get("mutes") or {})
        for p in self.cfg.get("profiles") or []:
            if p.get("id") == pid:
                s = p.setdefault("settings", {})
                return s, dict(s.get("mutes") or {})
        return None, {}

    def _set_mute_until(self, sid, until, pid=None):
        """Таймер мута игрока в профиле pid (по умолчанию — в текущем). Ответ сервера может прийти уже после
        смены сервера в окне — тогда таймер меняется в записи прежнего профиля, а не у нового сервера."""
        holder, mutes = self._mutes_of(pid)
        if holder is None:
            return
        if until:
            mutes[sid] = until
        else:
            mutes.pop(sid, None)
        holder["mutes"] = mutes
        save_config(self.cfg)

    def _mute_until(self, sid, pid=None):
        return self._mutes_of(pid)[1].get(sid)

    def mute_player(self, sid, name, secs, label):
        pid = self.cfg.get("active_profile")
        prev = self._mute_until(sid, pid)
        until = time.time() + secs if secs else None

        def undo(_why=None):          # сервер не выполнил mute — таймер, поставленный этим действием, не нужен
            if self._mute_until(sid, pid) == until:
                self._set_mute_until(sid, prev, pid)

        self._mod_state()
        if self.mod_action("mute", sid, name, [cmd_mute(sid)],
                           f"Мут чата: {self._who(name, sid)} — {label.lower()}", term=label, on_fail=undo):
            self._set_mute_until(sid, until, pid)
            self._unmute_wait.pop((pid, sid), None)

    def unmute_player(self, sid, name, auto=False):
        pid = self.cfg.get("active_profile")
        why = "срок вышел" if auto else "вручную"
        key = (pid, sid)

        def ok():
            self._unmute_wait.pop(key, None)
            self._set_mute_until(sid, None, pid)    # таймер снимаем только после ответа сервера

        def retry(_why=None):
            last = self._unmute_wait.get(key)
            delay = min(self.UNMUTE_RETRY_MAX, max(self.UNMUTE_RETRY, last[1] * 2)) if last else self.UNMUTE_RETRY
            self._unmute_wait[key] = (time.time(), delay)

        self._mod_state()
        prev = self._unmute_wait.get(key)
        self._unmute_wait[key] = (time.time(), max(self.MOD_WAIT * 2, prev[1] if prev else 0))  # ждём ответ — не повторять
        self.mod_action("unmute", sid, name, [cmd_unmute(sid)], f"Мут снят: {self._who(name, sid)} ({why})",
                        details=why, on_ok=ok, on_fail=retry, on_timeout=retry)

    def check_mutes(self):
        """Раз в несколько секунд: снять муты, у которых вышел срок (игрок должен быть в сети)."""
        self.sweep_mod_pending()
        mutes = self.cfg.get("mutes") or {}
        if not mutes or not self.mod_connected() or getattr(self, "_players_stale", False):
            return
        self._mod_state()
        pid = self.cfg.get("active_profile")
        names = {p["steam_id"]: p.get("name") for p in self.players}
        now = time.time()
        for sid in due_unmutes(mutes, now, names):
            wait = self._unmute_wait.get((pid, sid))
            if wait and now - wait[0] < wait[1]:
                continue
            self.unmute_player(sid, names.get(sid), auto=True)

    # ---------- кик, бан, имущество ----------
    def kick_player(self, sid, name):
        dlg = KickDialog(name, sid, self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            reason = dlg.reason.text().strip()
            self.mod_action("kick", sid, name, [cmd_kick(sid, reason)],
                            f"Кик: {self._who(name, sid)}, причина: {reason or '—'}", reason=reason)
        dlg.deleteLater()

    def ban_player(self, sid, name):
        dlg = BanDialog(name, sid, self)
        if dlg.exec() == QDialog.DialogCode.Accepted and dlg.confirm.isChecked():
            reason = dlg.reason.text().strip()
            term, term_log = dlg.term()
            pid = self.cfg.get("active_profile")
            self.mod_action("ban", sid, name, [cmd_ban(sid, name, reason, term), cmd_writecfg()],
                            f"Бан {term_log}: {self._who(name, sid)}, причина: {reason or '—'}",
                            reason=reason, term=term_log,
                            on_ok=lambda: self._set_mute_until(sid, None, pid))   # таймер мута забаненному не нужен
        dlg.deleteLater()

    def teammates_of(self, sid):
        """Тиммейты игрока: {SteamID: ник} — по командам онлайн и по последнему снимку команд вайпа."""
        out = {}
        me = next((p for p in self.players if p["steam_id"] == sid), None)
        team = me.get("team") if me else None
        if team:
            for p in self.players:
                if p.get("team") == team and p["steam_id"] != sid:
                    out[p["steam_id"]] = p.get("name") or p["steam_id"]
        try:
            st = self.log_store
            wipe = st.current_wipe()
            if wipe:
                for v in st.teams_state(wipe["id"]).values():
                    sids = [s for s, _lead in v["members"]]
                    if sid in sids:
                        for s in sids:
                            if s != sid:
                                out.setdefault(s, st.names.get(s) or s)
        except Exception:
            pass
        return out

    def delete_property(self, sid, name):
        dlg = DeleteDialog(name, sid, self, self.teammates_of(sid))
        if dlg.exec() == QDialog.DialogCode.Accepted and dlg.ok.isEnabled():
            self.mod_action("deleteby", sid, name, [cmd_deleteby(sid)],
                            f"Удалено всё имущество: {self._who(name, sid)}")
        dlg.deleteLater()

    # ---------- телепорт ----------
    def teleport_player(self, who, to):
        """teleport всегда по SteamID: по нику сервер берёт первого, чьё имя начинается так же
        («Bob» мог найти «Bobby»), а между открытием меню и кликом список игроков меняется."""
        a, b = str(who["steam_id"]), str(to["steam_id"])
        na, nb = who.get("name") or a, to.get("name") or b
        self.mod_action("teleport", a, na, [f'teleport "{a}" "{b}"'],
                        f"Телепорт: {self._who(na, a)} → {self._who(nb, b)}", details=f"к {nb} ({b})", known=(nb, b))

    # ---------- команды, набранные в окне «Консоль» ----------
    def console_mod_command(self, cmd):
        """Команда модерации из окна «Консоль» (mute, kick, banid, teleport…) — тем же путём, что меню игрока:
        с записью в журнал действий и итогом по ответу сервера. None — это не команда модерации."""
        verb = console_verb(cmd)
        if not verb:
            return None
        target = console_target(cmd)
        sid, name = "", target
        if sid_ok(target):
            sid = target
            p = next((q for q in self.players if q["steam_id"] == target), None)
            name = (p or {}).get("name") or (getattr(self.log_store, "names", None) or {}).get(target, "")
        else:
            p = next((q for q in self.players if str(q.get("name") or "") == target), None)
            if p:
                sid = p["steam_id"]
        return self.mod_action("console", sid, name, [cmd], f"Команда в консоли: {cmd}", details=verb,
                               known=tuple(_QUOTED.findall(cmd)), quiet=True)
