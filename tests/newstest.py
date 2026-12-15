"""«Новости сервера»: разбор строк консоли и чата, слияние повторов, непрочитанные (без Qt)."""
import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)) + "/stubs")
sys.path.insert(0, sys.argv[1])
import rustlive.news as N

T = 1765800000.0
A, B = "76561198000000001", "76561198000000002"

# --- репорт F7 на игрока: строка консоли (формат из Assembly-CSharp.dll) ---
it = N.classify_console(T, "Generic", f'[PlayerReport] Вася[{A}] reported Петя[{B}] - "[cheat] стреляет сквозь стены"')
assert it and it["kind"] == "report" and it["who"] == "Вася" and it["sid"] == A, it
assert it["target"] == "Петя" and it["tid"] == B and it["rtype"] == "читы" and it["text"] == "стреляет сквозь стены", it
it2 = N.classify_console(T, "Generic", f'[PlayerReport] Вася[{A}] reported Петя[{B}] - "[break_server_rules] "a" b"')
assert it2["rtype"] == "нарушение правил" and it2["text"] == '"a" b', it2

# то же событие пришло отдельным сообщением RCON с типом Report (JSON одной строкой — см. workers._dispatch)
js = json.dumps({"PlayerId": A, "PlayerName": "Вася", "TargetId": B, "TargetName": "Петя",
                 "Subject": "[cheat] стреляет сквозь стены", "Message": "видел на Аэропорту, 2 раза", "Type": "cheat"},
                ensure_ascii=False)
rj = N.classify_console(T + 1, "Report", js)
assert rj["kind"] == "report" and rj["key"] == it["key"] and rj["msg"] == "видел на Аэропорту, 2 раза", rj

# --- отзыв F7 ---
fb = N.classify_console(T, "Generic", f'[FeedbackReport] Коля[{A}] reported Bug - "Не открывается дверь" "в доме у реки"')
assert fb["kind"] == "feedback" and fb["rtype"] == "баг" and fb["text"] == "Не открывается дверь" and fb["msg"] == "в доме у реки", fb
fbj = N.classify_console(T, "Report", json.dumps({"PlayerId": A, "PlayerName": "Коля", "Subject": "Лаги",
                                                   "Message": "после рестарта", "Type": 1}, ensure_ascii=False))
assert fbj["kind"] == "feedback" and fbj["rtype"] == "баг" and fbj["text"] == "Лаги", fbj
assert N.classify_console(T, "Report", "не json") is None

# --- античит, кики, баны ---
ac = N.classify_console(T, "Generic", f"[EAC] Kicking {A} / Читер (Banned by anticheat)")
assert ac["kind"] == "anticheat" and ac["who"] == "Читер" and ac["sid"] == A, ac
assert N.classify_console(T, "Generic", f"Kicking 1.2.3.4:5000/{A}/Читер (VAC banned)")["kind"] == "anticheat"
assert N.classify_console(T, "Generic", "Kicking Читер (banned by anticheat)")["who"] == "Читер"
assert N.classify_console(T, "Generic", f'Kickbanned User{A}: Читер - "macro"')["text"].startswith("Бан: ")
assert N.classify_console(T, "Generic", f'Banned User{A}: Читер - "x" for "y"')["kind"] == "anticheat"
k = N.classify_console(T, "Generic", f"1.2.3.4:5000/{A}/Петя kicked: Kicked: Invalid Position")
assert k and k["text"].startswith("Кик: ") and k["who"] == "Петя", k
k = N.classify_console(T, "Generic", f"1.2.3.4:5000/{A}/Петя kicked: AFK")
assert k and k["text"] == "Кик: AFK", k                         # кик админа с причиной
# шум: таймаут Steam, обычный выход, сохранение — не новости
assert N.classify_console(T, "Generic", f"127.0.0.1:60395/{A}/Сеня kicked: Steam Auth Timeout: No auth response") is None
assert N.classify_console(T, "Generic", f"1.2.3.4:5000/{A}/Петя disconnecting: closing") is None
assert N.classify_console(T, "Generic", f"1.2.3.4:5000/{A}/Петя disconnecting: Timed Out") is None
assert N.classify_console(T, "Generic", "Saving complete") is None
assert N.classify_console(T, "Generic", "") is None
print("CONSOLE OK")

# --- чат: слова-триггеры ---
rx = N.compile_words(N.DEFAULT_WORDS)


def chat(text, name="Игрок", uid=A, ch=0):
    return {"time": T, "channel": ch, "name": name, "text": text, "user_id": uid, "color": "#fff"}


assert N.classify_chat(chat("АДМИН, тут читер на РТ"), rx)["kind"] == "cheat"      # читы важнее «админа»
assert N.classify_chat(chat("админ зайди пожалуйста"), rx)["kind"] == "admin"
assert N.classify_chat(chat("Админы, помогите"), rx)["word"] == "админы"
assert N.classify_chat(chat("у него аим, 100%"), rx)["kind"] == "cheat"
assert N.classify_chat(chat("сервер лагает жесть"), rx)["kind"] == "server"
assert N.classify_chat(chat("застрял в текстурах"), rx)["kind"] == "server"
assert N.classify_chat(chat("всё ок", ch=1), rx) is None
assert N.classify_chat(chat("читаю правила"), rx) is None                         # «чит» — только целым словом
assert N.classify_chat(chat("прицел норм"), rx) is None                           # «aim» не внутри слов
assert N.classify_chat(chat("я с ёлкой"), rx) is None
assert N.classify_chat(chat("админ выдал кит", name="SERVER", uid="0"), rx) is None   # сообщения сервера — не жалобы
s = N.classify_chat(chat("Kicking Читер (banned by anticheat)", name="SERVER", uid="0"), rx)
assert s and s["kind"] == "anticheat" and s["who"] == "Читер", s
tc = N.classify_chat(chat("админ где ты", ch=1), rx)
assert tc["channel"] == "команда", tc
# свои слова, «*» — окончание, ё = е
rx2 = N.compile_words({"admin": ["ёжик*"], "cheat": [], "server": ["ддос"]})
assert N.classify_chat(chat("Ежики пришли"), rx2)["kind"] == "admin"
assert N.classify_chat(chat("ддос!"), rx2)["kind"] == "server"
assert N.classify_chat(chat("тут читер"), rx2) is None                             # пустая группа выключена
assert N.words_from_cfg({})["admin"] == N.DEFAULT_WORDS["admin"]
assert N.words_from_cfg({"news_words": {"admin": []}})["admin"] == []
print("CHAT OK")

# --- лента: слияние повторов, непрочитанные, файл ---
with tempfile.TemporaryDirectory() as d:
    p = Path(d) / "news.json"
    st = N.NewsStore(p)
    assert st.add(dict(it)) is True
    assert st.add(dict(rj)) is False                     # JSON того же репорта дополнил строку консоли
    assert len(st.items) == 1 and st.items[0]["msg"] == "видел на Аэропорту, 2 раза"
    late = dict(it, t=T + 600)
    assert st.add(late) is True                          # повтор через 10 минут — новая запись
    assert st.add(dict(fb)) is True and st.add(dict(fbj)) is True    # разные отзывы одного игрока не сливаются
    assert st.unread() == 4
    st.mark_read()
    assert st.unread() == 0
    old = dict(N.classify_chat(chat("админ"), rx), t=T - 86400)     # старое сообщение пришло позже (хвост чата)
    st.add(old)
    assert st.unread() == 1                              # непрочитанное — по времени появления в ленте
    st2 = N.NewsStore(p)
    assert len(st2.items) == 5 and st2.unread() == 1
    for i in range(N.NewsStore.MAX + 20):
        st2.add(N._item(T + i, "admin", "x", "", f"m{i}"))
    assert len(N.NewsStore(p).items) == N.NewsStore.MAX
    st2.clear()
    assert N.NewsStore(p).items == [] and N.NewsStore(p).unread() == 0
    p.write_text("{битый", encoding="utf-8")
    assert N.NewsStore(p).items == []                    # битый файл — пустая лента, без падения
w, t = N.describe(it)
assert w == "Вася" and t == "на Петя (читы): стреляет сквозь стены", t
print("STORE OK")

# --- v8: подпись версии, «Вся карта» в меню ⇔, галочки в меню, отступы в «Заданиях» ---
src = Path(sys.argv[1]) / "rustlive"
import rustlive as R
assert R.__version__.count(".") == 2
assert "ver_label" in (src / "window_build.py").read_text(encoding="utf-8")
assert "Вся карта в окне (Ctrl+0)" in (src / "window_screen.py").read_text(encoding="utf-8")
assert (src / "window_build.py").read_text(encoding="utf-8").count("icons.menu_check(") >= 4
assert "PadDelegate" in (src / "dialogs_tasks.py").read_text(encoding="utf-8")
assert "newspaper" in __import__("rustlive.icons", fromlist=["EMOJI"]).EMOJI.values()
print("V8 OK")
