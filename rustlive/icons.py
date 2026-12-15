"""Rust Live Map: цветные значки Fluent Emoji Flat (Microsoft, MIT — assets/fluent-emoji/LICENSE).

Раньше значки были символами эмодзи прямо в тексте («🔌 Подключиться»). В Windows они рисуются одноцветными
или разными по размеру в зависимости от шрифта, поэтому теперь у кнопок и пунктов меню — QIcon из SVG,
а в тексте с разметкой (строка состояния, карточка игрока) — картинка <img>.

Масштаб: размеры значков заданы в логических пикселях Qt (как и весь интерфейс) и берутся от высоты шрифта,
поэтому при 125–200 % в Windows значок растёт вместе с текстом, а растровая картинка рисуется из SVG сразу
под плотность пикселей экрана (devicePixelRatio) — без размытия. Размеры кнопок и строк не меняются:
значок не выше строки текста.

В коде по-прежнему пишется привычный текст с эмодзи в начале: apply(action) / set_text(obj, "⏹ Отключиться")
сами превращают его в значок + подпись."""

import atexit
import html
import math
import os
import shutil
import tempfile

from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import QFontMetrics, QGuiApplication, QIcon, QImage, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer     # явный импорт: PyInstaller кладёт QtSvg в exe
from PySide6.QtWidgets import QAbstractButton, QToolButton

from .branding import resource_path

ICON_DIR = "assets/fluent-emoji"
VS16 = "️"                             # «показывать как эмодзи» — в ключах не нужен

# эмодзи в тексте -> файл assets/fluent-emoji/<имя>.svg
EMOJI = {
    "🔌": "electric-plug", "⏹": "stop-button", "▶": "play-button", "⏳": "hourglass-not-done", "⚙": "gear",
    "🗺": "world-map", "🗂": "card-index-dividers", "📈": "chart-increasing", "⏰": "alarm-clock",
    "📋": "clipboard", "⌨": "keyboard", "🗔": "desktop-computer", "➕": "plus", "✏": "pencil", "✎": "pencil",
    "🗄": "file-cabinet", "💾": "floppy-disk", "🧹": "broom", "📅": "calendar", "👥": "busts-in-silhouette",
    "🏠": "house", "▦": "straight-ruler", "🏷": "label", "⤢": "magnifying-glass-tilted-right",
    "⛶": "left-right-arrow", "🗗": "framed-picture", "🔥": "fire", "🚶": "person-walking",
    "⚔": "crossed-swords", "💀": "skull", "🐺": "wolf", "📍": "round-pushpin", "🌐": "globe-with-meridians",
    "🚀": "rocket", "☀": "sun", "🌙": "crescent-moon", "🖥": "desktop-computer", "⏱": "stopwatch",
    "🧠": "brain", "⚡": "high-voltage", "⬆": "up-arrow", "⬇": "down-arrow", "📁": "file-folder",
    "🗑": "wastebasket", "⚠": "warning", "🔍": "magnifying-glass-tilted-left", "💬": "speech-balloon",
    "📊": "bar-chart", "👑": "crown",
    # модерация в меню игрока
    "🔇": "muted-speaker", "🚪": "door", "🚫": "prohibited", "💣": "bomb", "🛡": "shield",
    # погода у времени суток
    "⛈": "cloud-with-lightning-and-rain", "🌧": "cloud-with-rain", "🌦": "sun-behind-rain-cloud", "🌫": "fog",
    "☁": "cloud", "🌤": "sun-behind-small-cloud", "💨": "dashing-away", "⏭": "next-track-button",
    # время суток у часов
    "🌅": "sunrise", "🌇": "sunset",
}

# размеры растров внутри QIcon: 16–32 логических пикселя при масштабе 100–300 %
_PX = (16, 20, 24, 28, 32, 36, 40, 48, 56, 64, 72, 96)

_renderers = {}
_icons = {}
_tmp = None
_files = set()


def _key(k):
    return str(k or "").replace(VS16, "")


def name_of(key):
    """Эмодзи или имя файла -> имя файла (без .svg) или None."""
    k = _key(key)
    return EMOJI.get(k) or (k if k in EMOJI.values() else None)


def _renderer(name):
    r = _renderers.get(name)
    if r is None:
        r = QSvgRenderer(str(resource_path(f"{ICON_DIR}/{name}.svg")))
        _renderers[name] = r
    return r


def _render(name, px):
    """Картинка px×px физических пикселей, прозрачный фон."""
    img = QImage(px, px, QImage.Format.Format_ARGB32_Premultiplied)
    img.fill(0)
    r = _renderer(name)
    if r.isValid():
        p = QPainter(img)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        r.render(p, QRectF(0, 0, px, px))
        p.end()
    return img


def icon(key):
    """QIcon для эмодзи («🔥») или имени файла («fire»); пустой QIcon, если такого значка нет."""
    name = name_of(key)
    if name is None:
        return QIcon()
    ic = _icons.get(name)
    if ic is None:
        ic = QIcon()
        for px in _PX:                       # Qt сам выберет растр под размер и devicePixelRatio экрана
            ic.addPixmap(QPixmap.fromImage(_render(name, px)))
        _icons[name] = ic
    return ic


def pixmap(key, size, dpr=1.0):
    """Растр для рисования (значки на карте): size логических пикселей с учётом плотности экрана."""
    name = name_of(key)
    px = max(1, round(size * max(1.0, float(dpr or 1.0))))
    pm = QPixmap.fromImage(_render(name, px)) if name else QPixmap()
    if name:
        pm.setDevicePixelRatio(px / size)
    return pm


def split(text):
    """«🔌 Подключиться» -> ("🔌", "Подключиться"); текст без известного значка в начале -> (None, текст)."""
    t = str(text or "")
    s = t.lstrip()
    for n in (2, 1):                        # «🗺» + VS16 — два символа
        head = s[:n]
        if len(head) == n and _key(head) in EMOJI and (len(s) == n or s[n] == " "):
            return _key(head), s[n:].strip()
    return None, t


def set_text(obj, text):
    """setText для QAction / кнопки: значок из эмодзи в начале текста, подпись — остальное.
    У кнопки значок высотой со строку текста, чтобы она не стала выше прежней."""
    k, rest = split(text)
    obj.setIcon(icon(k) if k else QIcon())
    obj.setText(rest if k else str(text or ""))
    if k and isinstance(obj, QAbstractButton):
        obj.setIconSize(text_size(obj.font()))
        if isinstance(obj, QToolButton) and rest:
            obj.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
    return obj


def apply(obj):
    """Перенести эмодзи из текста объекта в значок (для только что созданного действия или кнопки)."""
    k, _rest = split(obj.text())
    if k:
        set_text(obj, obj.text())
    return obj


def apply_menu(menu):
    """apply() для пунктов меню (вложенные меню не трогаем: там бывают ники игроков)."""
    for a in menu.actions():
        apply(a)
    return menu


def text_px(font=None):
    """Размер значка в строке текста: не выше строки, чтобы высота надписей и кнопок не менялась."""
    fm = QFontMetrics(font) if font is not None else QFontMetrics(QGuiApplication.font())
    return max(12, fm.height() - 1)


def text_size(font=None):
    s = text_px(font)
    return QSize(s, s)


# ---------- значки в тексте с разметкой (QLabel с RichText) ----------
# QLabel берёт <img src="файл"> с диска и сам подбирает вариант «файл@2x.png» под плотность экрана, но
# масштабирует без сглаживания. Поэтому вариант @Nx рендерится сразу под настоящий масштаб экрана (125 % ->
# в файле @2x картинка 1,25×), а размер на экране задают width/height в логических пикселях.

def _dpr():
    try:
        scr = QGuiApplication.screens()
        return max([s.devicePixelRatio() for s in scr] or [1.0])
    except (RuntimeError, AttributeError, TypeError):
        return 1.0


def _cleanup():
    if _tmp:
        shutil.rmtree(_tmp, ignore_errors=True)


def _file(name, px):
    global _tmp
    if _tmp is None:
        _tmp = tempfile.mkdtemp(prefix="rustlivemap-icons-")
        atexit.register(_cleanup)
    d = _dpr()
    tag = f"{name}-{px}-{d:g}"
    base = os.path.join(_tmp, tag)
    if tag not in _files:
        for n in (1, 2, 3, 4):
            scale = d if math.ceil(d) == n else n
            _render(name, max(1, round(px * scale))).save(base + (f"@{n}x" if n > 1 else "") + ".png")
        _files.add(tag)
    return base + ".png"


def img(key, px=None, font=None):
    """HTML-картинка значка высотой со строку текста (для QLabel с разметкой)."""
    name = name_of(key)
    if name is None:
        return html.escape(_key(key))
    px = px or text_px(font)
    src = _file(name, px).replace(os.sep, "/")
    return f'<img src="{html.escape(src)}" width="{px}" height="{px}" style="vertical-align: middle">'


def rich(text, px=None, font=None, escape=False):
    """Заменить известные эмодзи в тексте (HTML или простом, escape=True) на картинки."""
    out = []
    s = str(text or "").replace(VS16, "")
    for ch in s:
        if ch in EMOJI:
            out.append(img(ch, px, font))
        else:
            out.append(html.escape(ch, quote=False) if escape else ch)
    res = "".join(out)
    return res.replace("\n", "<br>") if escape else res
