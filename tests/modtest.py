"""Модерация (команды RCON) и погода (разбор weather.report) — без Qt."""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)) + "/stubs")
sys.path.insert(0, sys.argv[1])
import rustlive.moderation as M
import rustlive.weather as W

SID = "76561198000000001"

# ---------- команды модерации ----------
assert M.sid_ok(SID) and not M.sid_ok("123") and not M.sid_ok("7656119800000000x")
assert M.cmd_mute(SID) == f'mute "{SID}"'
assert M.cmd_unmute(SID) == f'unmute "{SID}"'
assert M.cmd_kick(SID, 'спам "капсом"\nи флуд') == f"kick \"{SID}\" \"спам 'капсом' и флуд\""
assert M.cmd_kick(SID, "") == f'kick "{SID}" "Кик администратором"'
assert M.cmd_ban(SID, 'Ник "x"', "читы", "7d") == f"banid {SID} \"Ник 'x'\" \"читы\" 7d"
assert M.cmd_ban(SID, "", "", "") == f'banid {SID} "unnamed" "Бан администратором"'      # навсегда — без срока
assert [t for _l, t, _g in M.BAN_TERMS] == ["1d", "7d", ""]
assert M.cmd_writecfg() == "server.writecfg"
assert M.cmd_deleteby(SID) == f"entity.deleteby {SID}"
# мут снимается, когда срок вышел и игрок в сети
mutes = {SID: 100.0, "76561198000000002": 500.0, "76561198000000003": 50.0}
assert M.due_unmutes(mutes, 200.0, {SID, "76561198000000002"}) == [SID]
assert M.due_unmutes({}, 200.0, {SID}) == []

# ---------- погода ----------
REPORT = """Clear            | Overcast         | RainMild
fading out (40%) | fading in (60%)  | up next
Wind 0.81
Rain 0
Thunder 0
Rainbow 0
RayleighMultiplier 1
MieMultiplier 1
Brightness 1
Contrast 1
Directionality 0.7
Fogginess 0,12
Size 1
Opacity 1
Coverage 0.62
Sharpness 1
Coloring 1
Attenuation 1
Saturation 1
Scattering 1
Brightness 0.9
Ocean 1
"""
w = W.parse_weather_report(REPORT)
assert (w["prev"], w["cur"], w["next"], w["blend"]) == ("Clear", "Overcast", "RainMild", 60), w
assert abs(w["fog"] - 0.12) < 1e-9 and w["clouds"] == 0.62 and w["wind"] == 0.81, w
# блок у времени: облачно + сильный ветер; подсказка — только то, что есть
assert W.block_icons(w, 14.9) == ["☁", "💨"]
lines = W.block_lines(w, 14.92)
assert lines == [("☀", "День, 14:55"), ("☁", "Облачно"), ("💨", "Сильный ветер"), ("⏭", "Скоро дождь")], lines

simple = "Storm | Storm | Storm\nprevious | current | up next\nWind 0.5\nRain 1\nThunder 0.8\nFogginess 0.2\nCoverage 1\n"
s = W.parse_weather_report(simple)
assert s["blend"] == 100 and W.block_icons(s, 12) == ["⛈"]
assert [t for _k, t in W.block_lines(s, 12)][1:] == ["Гроза"]          # «Скоро …» нет: дальше та же погода

def wx(**kw):
    base = dict(wind=0, rain=0, thunder=0, fog=0, clouds=0, cur="Clear", next="Clear")
    base.update(kw)
    return base

clear = wx(fog=0.45, wind=0.3)                                   # обычный фон: лёгкая дымка, ветерок
assert W.block_icons(clear, 14) == []                            # ясно — значка погоды нет, только время суток
assert W.block_lines(clear, 14.0) == [("☀", "День, 14:00"), (None, "Ясно")]
assert W.block_lines(wx(fog=0.6, clouds=0.9), 12)[1] == ("🌫", "Туман")
assert W.block_lines(wx(rain=0.7, fog=0.6), 12)[1] == ("🌧", "Дождь, туман")
assert W.sky(wx(rain=0.2), 12)[0] == "🌦" and W.sky(wx(rain=0.2), 23)[0] == "🌧"
assert W.sky(wx(clouds=0.3), 12)[0] == "🌤" and W.sky(wx(clouds=0.3), 2)[0] == "☁"
assert W.block_icons(wx(wind=0.9), 12) == ["💨"]
assert [W.day_phase(h)[1] for h in (2, 5.5, 12, 19, 21, 23.9)] == ["Ночь", "Рассвет", "День", "Закат", "Ночь", "Ночь"]
assert W.block_lines(None, 6) == [("🌅", "Рассвет, 06:00")] and W.block_icons(None, 6) == []
# пресет сервера важнее слабых чисел: пасмурно/морось/туман при малых значениях — не «ясно»
assert W.sky(wx(cur="Overcast", next="Overcast", clouds=0.1), 12) == ("☁", "Облачно")
assert W.sky(wx(cur="RainMild", rain=0.05), 12) == ("🌦", "Небольшой дождь")
assert W.sky(wx(cur="RainMild", rain=0.05), 23)[0] == "🌧"
assert W.sky(wx(cur="Fog", fog=0.3), 12) == ("🌫", "Туман")
# переход: до середины — прежний пресет, после — новый
assert W.sky(wx(prev="Clear", cur="Overcast", blend=30), 12) == (None, "Ясно")
assert W.sky(wx(prev="Clear", cur="Overcast", blend=70), 12)[1] == "Облачно"
assert W.sky(wx(cur="Clear", clouds=0.6), 12)[1] == "Облачно"         # ясный пресет — по числам
assert W.sky(wx(cur="SomethingNew"), 12) == (None, "Ясно")
assert W.block_lines(wx(next="RainMild"), 12)[-1] == ("⏭", "Скоро дождь")
assert W.parse_weather_report("") is None and W.parse_weather_report("Unknown command") is None
assert W.preset_ru("RainHeavy") == "ливень" and W.preset_ru("NewPreset") == "NewPreset"
print("MOD OK")
