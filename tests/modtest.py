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
assert W.weather_icon(w, 12) == "☁"                       # ветер сильный, но облачность > 0.5
tip = W.weather_tooltip(w, 0)
assert "Погода: ясно → пасмурно" in tip and "Дальше: дождь" in tip, tip
assert "Ветер: сильный" in tip and "Туман: лёгкий" in tip and "Облачность: средняя" in tip and "Дождь: нет" in tip, tip
assert not any(ch.isdigit() for ln in tip.splitlines()[:-1] for ch in ln), tip    # без чисел (кроме времени)

simple = "Storm | Storm | Clear\nprevious | current | up next\nWind 0.5\nRain 1\nThunder 0.8\nFogginess 0.2\nCoverage 1\n"
s = W.parse_weather_report(simple)
assert s["blend"] == 100 and W.weather_icon(s, 12) == "⛈"
assert "Гроза: есть" in W.weather_tooltip(s) and "Погода: гроза" in W.weather_tooltip(s)

def icon(h=12, **kw):
    base = dict(wind=0, rain=0, thunder=0, fog=0, clouds=0)
    base.update(kw)
    return W.weather_icon(base, h)

assert icon(rain=0.6) == "🌧" and icon(rain=0.2) == "🌦" and icon(rain=0.2, h=23) == "🌧"
assert icon(fog=0.6, clouds=0.9) == "🌫" and icon(wind=0.9) == "🌬"
assert icon(clouds=0.3) == "🌤" and icon(clouds=0.3, h=2) == "☁"
assert icon() == "☀" and icon(h=3) == "🌙" and W.weather_icon(None, 3) == "🌙"
assert W.parse_weather_report("") is None and W.parse_weather_report("Unknown command") is None
assert W.preset_ru("RainHeavy") == "ливень" and W.preset_ru("NewPreset") == "NewPreset"
print("MOD OK")
