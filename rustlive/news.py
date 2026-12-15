"""Rust Live Map: «Новости сервера» — важное из консоли и чата в одной ленте. Только ванильный RCON, без плагинов.

Что попадает в ленту:
  * репорт F7 на игрока. Строка консоли
        [PlayerReport] Ник[SteamID] reported Цель[SteamID] - "[cheat] текст"
    и то же событие отдельным сообщением RCON с типом Report (JSON: PlayerId, PlayerName, TargetId, TargetName,
    Subject, Message, Type). Оба источника сливаются в одну запись;
  * отзыв F7 (общее, баг, читы, оскорбления, идея):
        [FeedbackReport] Ник[SteamID] reported Cheat - "тема" "текст"
    и сообщение Report без TargetId;
  * античит, кики и баны: «[EAC] Kicking …», «Kicking ip:port/SteamID/Ник (…ban…)», «Kickbanned User…»,
    выход игрока с причиной «Kicked: …» (кик античита или админа), «… (banned by anticheat)» в чате от сервера;
  * сообщения игроков в чате со словами-триггерами: зовут админа, пишут про читы, жалуются на сервер (лаги,
    баги, вылеты). Списки слов настраиваются в окне «Новости сервера».

Форматы строк сверены по Assembly-CSharp.dll сервера Rust (декабрь 2026)."""

import json
import os
import re
import time
from pathlib import Path

# вид новости -> (значок, название)
KINDS = {
    "report": ("⚠", "Репорт F7"),
    "feedback": ("📋", "Отзыв F7"),
    "anticheat": ("🚪", "Кик / бан / античит"),
    "cheat": ("🚫", "Читы в чате"),
    "admin": ("🛡", "Зовут админа"),
    "server": ("🖥", "Жалобы на сервер"),
}
KIND_ORDER = ("report", "feedback", "anticheat", "cheat", "admin", "server")

# слова-триггеры для чата. «слово*» — слово с любым окончанием, иначе слово целиком. Регистр и ё/е не важны.
DEFAULT_WORDS = {
    "cheat": ["чит", "читы", "читов", "читам", "читами", "читом", "читер*", "читак*", "читор*", "cheat*",
              "хак", "хаки", "хакер*", "hack*", "аим", "аимбот*", "aim", "aimbot*", "вх", "wh", "esp",
              "софт", "софтер*", "макрос*", "macro*", "спидхак*", "флайхак*", "дюп*", "dupe*"],
    "admin": ["админ*", "адм", "адмен*", "admin*", "модер*", "moder*", "забан*"],
    "server": ["лаг", "лаги", "лагов", "лагает", "лагают", "лагать", "лаганул*", "lag", "lags", "laggy",
               "фриз*", "freez*", "вылет*", "краш*", "crash*", "баг", "баги", "багов", "багует", "забагал*",
               "bug", "bugs", "текстур*", "застрял*", "застрева*", "пинг", "ping"],
}
CHAT_KINDS = ("cheat", "admin", "server")     # одно сообщение — одна запись: первая подходящая группа

REPORT_TYPES = {
    "general": "общее", "bug": "баг", "cheat": "читы", "abuse": "оскорбления", "abusive": "оскорбления",
    "idea": "идея", "spam": "спам", "name": "ник", "break_server_rules": "нарушение правил",
    "0": "общее", "1": "баг", "2": "читы", "3": "оскорбления", "4": "идея",
}

RE_PLAYER_REPORT = re.compile(
    r'^\[PlayerReport\] (?P<who>.+?)\[(?P<sid>\d+)\] reported (?P<tname>.*?)\[(?P<tid>\d*)\]'
    r'(?: - "(?P<subj>.*?)"?)?\s*$')
RE_FEEDBACK = re.compile(
    r'^\[FeedbackReport\] (?P<who>.+?)\[(?P<sid>\d+)\] reported (?P<typ>\w+)'
    r'(?: - "(?P<subj>.*?)"(?: "(?P<msg>.*?)"?)?)?\s*$')
RE_SUBJ_TYPE = re.compile(r"^\[([^\]]+)\]\s*(.*)$")
RE_EAC = re.compile(r"^\[EAC\] Kicking (?P<sid>\d{17}) / (?P<who>.+?) \((?P<why>.+)\)\s*$")
RE_KICK = re.compile(r"^(?:\(SILENT\) )?Kicking (?:[\d.:]+/)?(?P<sid>\d{17})/(?P<who>.*?) \((?P<why>.+)\)\s*$")
RE_BANNED = re.compile(r"^(?:Kickbanned|Banned) User(?P<rest>.*)$")
# «ip:порт/SteamID/Ник kicked: причина» (сеть, кик сервера или админа) и «… disconnecting: причина» (выход игрока)
RE_DISC = re.compile(r"^[\d.:]+/(?P<sid>\d{17})/(?P<who>.*?) (?P<what>disconnecting|kicked): (?P<why>.*)$")
RE_ANTICHEAT_CHAT = re.compile(r"Kicking (?P<who>.+?) \(banned by anticheat\)")
RE_SERIOUS = re.compile(r"ban|vac|eac|anti.?cheat|anti.?hack|invalid|cheat|hack", re.IGNORECASE)
# обычные кики сети, которых на живом сервере десятки в день, — не новости
RE_NOISE = re.compile(r"steam auth|auth timeout|unresponsive|timed? ?out|server (?:is )?full|shutting down|"
                      r"restart|wrong connection|outdated|protocol", re.IGNORECASE)


def _norm(s):
    return str(s or "").lower().replace("ё", "е")


def compile_words(words):
    """{группа: [слова]} -> {группа: regex}. Пустая группа -> None."""
    out = {}
    for kind in CHAT_KINDS:
        parts = []
        for w in (words or {}).get(kind) or []:
            w = _norm(w).strip()
            if not w:
                continue
            if w.endswith("*"):
                stem = w.rstrip("*").strip()
                if stem:
                    parts.append(re.escape(stem) + r"\w*")
            else:
                parts.append(re.escape(w))
        out[kind] = re.compile(r"(?<!\w)(?:" + "|".join(parts) + r")(?!\w)") if parts else None
    return out


def words_from_cfg(cfg):
    """Слова из настроек; группы, которых там нет, — по умолчанию."""
    saved = (cfg or {}).get("news_words")
    res = {}
    for kind in CHAT_KINDS:
        v = saved.get(kind) if isinstance(saved, dict) else None
        res[kind] = [str(x) for x in v] if isinstance(v, list) else list(DEFAULT_WORDS[kind])
    return res


def _type_name(t):
    k = _norm(t).strip()
    return REPORT_TYPES.get(k, str(t or "").strip())


def _split_subject(subj):
    """«[cheat] текст» -> ("читы", "текст")."""
    m = RE_SUBJ_TYPE.match(str(subj or "").strip())
    if m:
        return _type_name(m.group(1)), m.group(2).strip()
    return "", str(subj or "").strip()


def _item(ts, kind, who="", sid="", text="", key=None, **extra):
    it = {"t": float(ts), "kind": kind, "who": str(who or ""), "sid": str(sid or ""), "text": str(text or "")}
    it.update({k: v for k, v in extra.items() if v})
    if key:
        it["key"] = key
    return it


def _report_json(ts, raw):
    """Сообщение RCON типа Report (JSON) -> новость или None."""
    try:
        d = json.loads(raw) if isinstance(raw, str) else raw
    except (TypeError, ValueError):
        return None
    if not isinstance(d, dict):
        return None
    sid = str(d.get("PlayerId") or "")
    who = str(d.get("PlayerName") or "")
    subj = str(d.get("Subject") or "")
    msg = str(d.get("Message") or "").strip()
    tid = str(d.get("TargetId") or "")
    if tid and tid != "0":
        typ, text = _split_subject(subj)
        typ = typ or _type_name(d.get("Type"))
        return _item(ts, "report", who, sid, text or msg, key=f"rep:{sid}:{tid}", target=str(d.get("TargetName") or ""),
                     tid=tid, rtype=typ, msg=msg if msg and msg != text else "")
    return _item(ts, "feedback", who, sid, subj or msg, key=f"fb:{sid}:{_norm(subj)[:40]}", rtype=_type_name(d.get("Type")),
                 msg=msg if msg and msg != subj else "")


def classify_console(ts, typ, text):
    """Строка консоли сервера (рассылка RCON) -> новость или None."""
    if str(typ) == "Report":
        return _report_json(ts, text)
    s = str(text or "").strip()
    if not s:
        return None
    if s.startswith("[PlayerReport] "):
        m = RE_PLAYER_REPORT.match(s)
        if not m:
            return None
        rtype, body = _split_subject(m.group("subj"))
        return _item(ts, "report", m.group("who"), m.group("sid"), body, key=f"rep:{m.group('sid')}:{m.group('tid')}",
                     target=m.group("tname"), tid=m.group("tid"), rtype=rtype)
    if s.startswith("[FeedbackReport] "):
        m = RE_FEEDBACK.match(s)
        if not m:
            return None
        return _item(ts, "feedback", m.group("who"), m.group("sid"), m.group("subj") or "", key=f"fb:{m.group('sid')}:{_norm(m.group('subj'))[:40]}",
                     rtype=_type_name(m.group("typ")), msg=(m.group("msg") or "").strip())
    if s.startswith("[EAC] Kicking "):
        m = RE_EAC.match(s)
        if m:
            return _item(ts, "anticheat", m.group("who"), m.group("sid"), f"EAC: {m.group('why')}",
                         key=f"ac:{m.group('sid')}")
        return None
    if s.startswith("Kicking ") or s.startswith("(SILENT) Kicking "):
        m = RE_KICK.match(s)
        if m and RE_SERIOUS.search(m.group("why")):
            return _item(ts, "anticheat", m.group("who"), m.group("sid"), m.group("why"), key=f"ac:{m.group('sid')}")
        m = RE_ANTICHEAT_CHAT.search(s)
        if m:
            return _item(ts, "anticheat", m.group("who"), "", "забанен античитом", key=f"acchat:{_norm(m.group('who'))}")
        return None
    if s.startswith("Kickbanned User") or s.startswith("Banned User"):
        rest = RE_BANNED.match(s).group("rest").strip(" :")
        return _item(ts, "anticheat", text=f"Бан: {rest}")
    if " disconnecting: " in s or " kicked: " in s:
        m = RE_DISC.match(s)
        if m:
            why = m.group("why").strip()
            kicked = m.group("what") == "kicked" or why.lower().startswith("kicked")
            if RE_SERIOUS.search(why) or (kicked and not RE_NOISE.search(why)):
                return _item(ts, "anticheat", m.group("who"), m.group("sid"), f"Кик: {why}" if kicked else why,
                             key=f"ac:{m.group('sid')}")
    return None


def classify_chat(e, rx):
    """Сообщение чата -> новость или None. rx — compile_words(...)."""
    text = " ".join(str(e.get("text") or "").split())
    if not text:
        return None
    uid = str(e.get("user_id") or "").strip()
    name = str(e.get("name") or "")
    if uid in ("", "0") or name.upper() == "SERVER":       # сообщения сервера (say, задания) — не жалобы игроков
        m = RE_ANTICHEAT_CHAT.search(text)
        if m:
            return _item(e.get("time") or time.time(), "anticheat", m.group("who"), "", "забанен античитом",
                         key=f"acchat:{_norm(m.group('who'))}")
        return None
    low = _norm(text)
    for kind in CHAT_KINDS:
        r = (rx or {}).get(kind)
        if r is None:
            continue
        hit = r.search(low)
        if hit:
            ch = {1: "команда", 2: "сервер"}.get(e.get("channel"), "")
            return _item(e.get("time") or time.time(), kind, name, uid, text, word=hit.group(0), channel=ch)
    return None


class NewsStore:
    """Лента новостей одного сервера: data/<сервер>/news.json — последние MAX записей и время «прочитано»."""
    MAX = 500
    MERGE_S = 120            # строка консоли и JSON одного репорта приходят почти вместе — сливаем в одну запись

    def __init__(self, path):
        self.path = Path(path)
        self.items = []
        self.seen = 0.0
        self._load()

    def _load(self):
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if isinstance(d, dict):
            self.items = [x for x in d.get("items") or [] if isinstance(x, dict) and "t" in x and "kind" in x]
            try:
                self.seen = float(d.get("seen") or 0)
            except (TypeError, ValueError):
                self.seen = 0.0

    def save(self):
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_name(self.path.name + ".tmp")
            tmp.write_text(json.dumps({"seen": self.seen, "items": self.items[-self.MAX:]}, ensure_ascii=False),
                           encoding="utf-8")
            os.replace(tmp, self.path)
        except OSError:
            pass

    def add(self, item):
        """Новая запись -> True. Повтор того же события (тот же ключ за MERGE_S секунд) дополняет прежнюю -> False."""
        item.setdefault("at", time.time())      # когда запись появилась в ленте: по нему считаются непрочитанные
        key = item.get("key")
        if key:
            for it in reversed(self.items[-60:]):
                if it.get("key") == key and abs(float(item["t"]) - float(it["t"])) <= self.MERGE_S:
                    for k, v in item.items():
                        if v and (not it.get(k) or (k in ("text", "msg") and len(str(v)) > len(str(it[k])))):
                            it[k] = v
                    self.save()
                    return False
        self.items.append(item)
        if len(self.items) > self.MAX:
            del self.items[:-self.MAX]
        self.save()
        return True

    @staticmethod
    def _added(it):
        try:
            return float(it.get("at") or it["t"])
        except (TypeError, ValueError):
            return 0.0

    def unread(self):
        return sum(1 for it in self.items if self._added(it) > self.seen)

    def is_new(self, it):
        return self._added(it) > self.seen

    def mark_read(self):
        if self.unread():
            self.seen = max(time.time(), max(self._added(it) for it in self.items))
            self.save()

    def clear(self):
        self.items = []
        self.seen = time.time()
        self.save()


def describe(it):
    """Запись -> (кто, текст) для таблицы."""
    kind = it.get("kind")
    who = it.get("who") or ""
    if kind == "report":
        typ = it.get("rtype") or ""
        head = f"на {it.get('target') or '?'}" + (f" ({typ})" if typ else "")
        body = " — ".join(x for x in (it.get("text"), it.get("msg")) if x)
        return who, f"{head}: {body}" if body else head
    if kind == "feedback":
        typ = it.get("rtype") or ""
        body = " — ".join(x for x in (it.get("text"), it.get("msg")) if x)
        return who, (f"[{typ}] " if typ else "") + body
    if kind in CHAT_KINDS:
        ch = it.get("channel")
        return who, (f"[{ch}] " if ch else "") + (it.get("text") or "")
    return who, it.get("text") or ""
