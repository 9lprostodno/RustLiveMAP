"""Rust Live Map: «Новости сервера» в главном окне — кнопка на панели со счётчиком и подача строк в ленту."""

from .config import pdir
from .dialogs_news import NewsWindow
from .icons import badge_icon
from .news import NewsStore, classify_chat, classify_console, compile_words, words_from_cfg

NEWS_TIP = ("Новости сервера: репорты и отзывы F7, кики и баны (античит), упоминания админа и читов в чате, "
            "жалобы на лаги и баги")


class NewsMixin:
    def setup_news(self):
        self.news_win = None
        self.news_reload()

    def news_reload(self):
        """Лента текущего сервера (при запуске и смене сервера)."""
        self.news_store = NewsStore(pdir() / "news.json")
        self.news_rx = compile_words(words_from_cfg(self.cfg))
        self.update_news_action()

    def update_news_action(self):
        a = getattr(self, "a_news", None)
        st = getattr(self, "news_store", None)
        if a is None or st is None:
            return
        n = st.unread()
        a.setIcon(badge_icon("📰", n))
        a.setToolTip(NEWS_TIP + (f"\nНепрочитанных: {n}" if n else ""))

    def news_mark_read(self):
        st = getattr(self, "news_store", None)
        if st is not None and st.unread():
            st.mark_read()
            self.update_news_action()

    def _news_add(self, items):
        st = getattr(self, "news_store", None)
        if st is None:
            return
        added = False
        for it in items:
            if it is not None and st.add(it):
                added = True
        if added:
            self.update_news_action()
        win = self.news_win
        if win is not None and items:
            try:
                win.refresh()
            except RuntimeError:                 # окно уже закрыто
                self.news_win = None

    def news_feed_console(self, items):
        """Строки консоли сервера (рассылка RCON)."""
        self._news_add([classify_console(ts, typ, text) for ts, typ, text in items])

    def news_feed_chat(self, entries):
        """Новые сообщения чата (без повторов после переподключения)."""
        rx = getattr(self, "news_rx", None)
        self._news_add([classify_chat(e, rx) for e in entries])

    def open_news(self):
        win = self.news_win
        if win is not None:
            try:
                if win.isVisible():
                    win.raise_()
                    win.activateWindow()
                    return
            except RuntimeError:
                pass
        win = NewsWindow(self)
        self.news_win = win
        win.destroyed.connect(lambda *_, w=win: self.news_win is w and setattr(self, "news_win", None))
        win.show()
        win.raise_()
        win.activateWindow()
        self.news_mark_read()
