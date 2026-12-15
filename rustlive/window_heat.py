"""Rust Live Map: модуль window_heat."""

from .config import (
    save_config,
)
from .heat import (
    HEAT_FLOOR_MOVE,
    HEAT_FLOOR_PLAYER,
    HEAT_FLOOR_PVP,
    heat_dims,
    heat_levels,
    heat_rgba,
)
from .periods import (
    is_range_period,
)


class HeatMixin:
    """Heatmap: общий и по одному игроку."""

    # ---- Heatmap ----
    def _heat_btn_text(self):
        names = {"off": "🔥 Heatmap", "move": "🔥 Heatmap: движение", "pvp": "🔥 Heatmap: PvP"}
        self._tb_set_text(self.heat_btn, names.get(self.cfg.get("heat_mode", "off"), "🔥 Heatmap"))   # в узком окне — только значок

    def set_heat_mode(self, mode):
        self.cfg["heat_mode"] = mode
        save_config(self.cfg)
        self._heat_btn_text()
        self.refresh_heat(True)

    def refresh_heat(self, force=False):
        """Пересчитать слой Heatmap, если пришли новые данные. Считается в фоне (запрос, сглаживание, картинка —
        на десятках тысяч клеток это ~0,1–0,2 с), окно только подставляет готовую картинку: apply_heat_result."""
        mode = "player" if self.player_heat else self.cfg.get("heat_mode", "off")
        if mode not in ("move", "pvp", "player") or self.view.pix_item is None:
            self._heat_want = None
            if self._heat_sig is not None or force:
                self._heat_sig = None
                self.view.set_heat(None, self.view.world_size)
            self.heat_label.setText("")
            return
        wipe = self.archive_wipe or self.log_store.current_wipe()
        if not wipe:
            self._heat_want = None
            self.view.set_heat(None, self.view.world_size)
            self.heat_label.setText("")
            return
        per = self.log_store.period
        t1, t2 = (per[1], per[2]) if is_range_period(per) else (None, None)
        idle = False                      # «Передвижение» считает только идущих: стоящие (базы, афк) не учитываются
        if force:
            self.log_store.heat_flush(True)   # по явному действию — с самыми свежими позициями
        # Пересчёт только когда реально пришли новые данные: позиции или PvP-убийство (общая version растёт
        # от любой строки консоли — по ней карта пересчитывалась бы каждые 5 с).
        store = self.log_store
        fresh = store.pvp_version if mode == "pvp" else store.heat_version
        sig = (mode, idle, wipe["id"], t1, t2, fresh, store.epoch, id(self.view.pix_item), self.player_heat, id(store))
        if not force and sig in (self._heat_sig, getattr(self, "_heat_want", None)):
            return
        self._heat_want = sig
        world = float(wipe["world"] or self.cfg["world_size"])
        wid, sid = wipe["id"], self.player_heat
        if mode == "player":
            what = "передвижения " + store.name_of(sid)
        else:
            what = "передвижение" if mode == "move" else "PvP"
        floor = {"move": HEAT_FLOOR_MOVE, "player": HEAT_FLOOR_PLAYER}.get(mode, HEAT_FLOOR_PVP)

        def fn(conn):
            if mode == "pvp":
                cells = store.heat_pvp(wid, world, t1, t2, db=conn)
            else:
                cells = store.heat_move(wid, t1, t2, idle, sid=sid if mode == "player" else None, db=conn)
            gx, gz = heat_dims(world)
            rgba = heat_rgba(heat_levels(cells, gx, gz, floor), gx, gz) if cells else None
            return {"sig": sig, "mode": mode, "what": what, "world": world, "gx": gx, "gz": gz, "rgba": rgba,
                    "n": len(cells), "sum": sum(cells.values())}

        def done(_k, res):
            self._heat_result = res
            store._notify("heat")
        store.bg.submit(("heat", sig), fn, done)

    def apply_heat_result(self):
        """Готовый слой из фона -> на карту (только если это ответ на последний запрос)."""
        res = getattr(self, "_heat_result", None)
        if not res or res["sig"] != getattr(self, "_heat_want", None):
            return
        self._heat_result = None
        self._heat_sig = res["sig"]
        self.view.set_heat_rgba(res["rgba"], res["gx"], res["gz"], res["world"])
        mode, what = res["mode"], res["what"]
        if not res["n"]:
            hint = ("данных нет: позиции копятся, пока программа подключена к серверу"
                    if mode in ("move", "player") else "убийств игрок→игрок с координатами за период нет")
            self.heat_label.setText(f"  Heatmap ({what}): {hint}")
        elif mode == "player":
            self.heat_label.setText(f"  Heatmap: {what}, клеток {res['n']}")
        elif mode == "pvp":
            self.heat_label.setText(f"  Heatmap PvP: убийств {res['sum']}")
        else:
            self.heat_label.setText(f"  Heatmap: {what}, клеток {res['n']}")

    def heat_live(self):
        """Показан Heatmap передвижений текущего вайпа (общий или одного игрока) — данные растут прямо сейчас."""
        mode = "player" if self.player_heat else self.cfg.get("heat_mode", "off")
        return mode in ("move", "player") and self.archive_wipe is None and self.view.pix_item is not None

    def stop_player_heat(self):
        if self.player_heat:
            self.player_heat = None
            self.refresh_heat(True)

    def show_player_heat(self, sid):
        self.select_player(sid)           # заодно снимет карту другого игрока
        self.player_heat = sid
        self.refresh_heat(True)
