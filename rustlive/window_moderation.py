"""Rust Live Map: модерация из меню игрока — мут чата, кик, бан, удаление имущества (ванильные команды RCON)."""

import time

from PySide6.QtWidgets import QDialog

from .config import save_config
from .dialogs_moderation import BanDialog, DeleteDialog, KickDialog
from .moderation import (
    MUTE_TERMS,
    cmd_ban,
    cmd_deleteby,
    cmd_kick,
    cmd_mute,
    cmd_unmute,
    cmd_writecfg,
    due_unmutes,
    sid_ok,
)


class ModerationMixin:
    """Пункты под разделителем в меню игрока. Каждое действие пишется в журнал консоли строкой [Mod]."""

    def mod_connected(self):
        """Соединение с консолью открыто прямо сейчас (во время переподключения — нет)."""
        return self.console_ready()

    def mod_send(self, note, cmds):
        """Запись в журнал + команды серверу. False — нет связи, ничего не отправлено и не будет отправлено позже.
        «Отправлено» в строке состояния пишется, только когда команды действительно ушли (сигнал mod_result)."""
        if not self.mod_connected():
            self.on_console_lines([(time.time(), "Error",
                                    f"Нет связи с консолью сервера — не выполнено: {note}")])
            self.statusBar().showMessage("Нет связи с консолью сервера — действие не выполнено", 8000)
            return False
        self.chat_worker.send_mod(note, cmds)
        self.statusBar().showMessage(f"Отправляется: {note}", 8000)
        return True

    def on_mod_result(self, note, ok):
        if ok:
            self.statusBar().showMessage(f"Отправлено серверу: {note} (ответ — в окне «Консоль»)", 10000)
        else:
            self.statusBar().showMessage(f"Нет связи с консолью сервера — не выполнено: {note}", 15000)

    @staticmethod
    def _who(name, sid):
        return f"{name} ({sid})" if name and name != sid else str(sid)

    def add_moderation_menu(self, menu, sid, name, online):
        if not sid_ok(sid):
            return
        menu.addSeparator()
        if not self.mod_connected():
            menu.addAction("🛡 Модерация: нет подключения к консоли сервера").setEnabled(False)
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

    # ---------- мут ----------
    def _set_mute_until(self, sid, until):
        mutes = dict(self.cfg.get("mutes") or {})
        if until:
            mutes[sid] = until
        else:
            mutes.pop(sid, None)
        self.cfg["mutes"] = mutes
        save_config(self.cfg)

    def mute_player(self, sid, name, secs, label):
        if self.mod_send(f"Мут чата: {self._who(name, sid)} — {label.lower()}", [cmd_mute(sid)]):
            self._set_mute_until(sid, time.time() + secs if secs else None)

    def unmute_player(self, sid, name, auto=False):
        why = "срок вышел" if auto else "вручную"
        if self.mod_send(f"Мут снят: {self._who(name, sid)} ({why})", [cmd_unmute(sid)]):
            self._set_mute_until(sid, None)

    def check_mutes(self):
        """Раз в несколько секунд: снять муты, у которых вышел срок (игрок должен быть в сети)."""
        mutes = self.cfg.get("mutes") or {}
        if not mutes or not self.mod_connected():
            return
        names = {p["steam_id"]: p.get("name") for p in self.players}
        for sid in due_unmutes(mutes, time.time(), names):
            self.unmute_player(sid, names.get(sid), auto=True)

    # ---------- кик, бан, имущество ----------
    def kick_player(self, sid, name):
        dlg = KickDialog(name, sid, self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            reason = dlg.reason.text().strip()
            self.mod_send(f"Кик: {self._who(name, sid)}, причина: {reason or '—'}", [cmd_kick(sid, reason)])
        dlg.deleteLater()

    def ban_player(self, sid, name):
        dlg = BanDialog(name, sid, self)
        if dlg.exec() == QDialog.DialogCode.Accepted and dlg.confirm.isChecked():
            reason = dlg.reason.text().strip()
            term, term_log = dlg.term()
            if self.mod_send(f"Бан {term_log}: {self._who(name, sid)}, причина: {reason or '—'}",
                             [cmd_ban(sid, name, reason, term), cmd_writecfg()]):
                self._set_mute_until(sid, None)          # таймер мута забаненному не нужен
        dlg.deleteLater()

    def delete_property(self, sid, name):
        dlg = DeleteDialog(name, sid, self)
        if dlg.exec() == QDialog.DialogCode.Accepted and dlg.ok.isEnabled():
            self.mod_send(f"Удалено всё имущество: {self._who(name, sid)}", [cmd_deleteby(sid)])
        dlg.deleteLater()
