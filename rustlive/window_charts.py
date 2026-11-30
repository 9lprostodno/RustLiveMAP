"""Rust Live Map: кнопка «Графики» — отдельное окно с мини-графиками состояния сервера."""

from .dialogs_charts import ServerChartsDialog


class ChartsMixin:
    def open_charts(self):
        win = getattr(self, "charts_win", None)
        if win is not None:
            try:
                if win.isVisible():
                    win.raise_()
                    win.activateWindow()
                    return
            except RuntimeError:
                pass
        win = ServerChartsDialog(self)
        self.charts_win = win
        win.show()
