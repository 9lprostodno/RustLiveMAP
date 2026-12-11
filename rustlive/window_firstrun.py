"""Rust Live Map: мастер первого запуска — «сервер уже есть» или «установить и настроить»."""

from PySide6.QtWidgets import QDialog, QLabel, QMessageBox, QPushButton, QVBoxLayout

from .config import save_config
from .dialogs_install import InstallServerDialog
from .dialogs_localserver import LocalServerParamsDialog

EXISTING, INSTALL = "existing", "install"


class ModeDialog(QDialog):
    """Первое окно: как именно будет использоваться программа."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Добро пожаловать в Rust Live Map")
        self.setMinimumWidth(520)
        self.choice = None
        lay = QVBoxLayout(self)
        t = QLabel("Как вы будете использовать программу?")
        t.setStyleSheet("font-size:15px;font-weight:600")
        lay.addWidget(t)
        for key, title, text in (
                (EXISTING, "Сервер уже есть",
                 "Он работает на этом компьютере или на другой машине.\nУкажите адрес, RCON-порт, пароль и папку сервера."),
                (INSTALL, "Сервера нет — установить и настроить",
                 "Программа скачает и установит Rust Dedicated Server, поможет задать параметры\nи будет запускать и обновлять его сама.")):
            b = QPushButton(f"{title}\n{text}")
            b.setStyleSheet("text-align:left;padding:10px 14px")
            b.clicked.connect(lambda _=False, k=key: self._pick(k))
            lay.addWidget(b)
        later = QPushButton("Позже")
        later.clicked.connect(self.reject)
        lay.addWidget(later)

    def _pick(self, key):
        self.choice = key
        self.accept()


class FirstRunMixin:
    def run_first_setup(self):
        """Вызывается при первом запуске и при добавлении нового сервера."""
        dlg = ModeDialog(self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        if dlg.choice == EXISTING:
            self.open_settings(ask_folder=True, mode=EXISTING)
        else:
            self.run_install_wizard()

    def run_install_wizard(self):
        # шаг 1: подключение, папка, настройки программы
        if not self.open_settings(mode=INSTALL):
            return
        cfg = self.cfg
        # шаг 2: параметры запуска (порт RCON уже подставлен из шага 1)
        dlg = LocalServerParamsDialog(cfg.get("ls_params") or {}, cfg.get("ls_extra") or "", cfg.get("rcon_password"), self,
                                      new_server=True)
        dlg.setWindowTitle("Установка сервера — шаг 2 из 2: параметры запуска")
        if dlg.exec() != QDialog.DialogCode.Accepted:
            QMessageBox.information(self, "Установка сервера",
                                    "Параметры не заданы. Их можно настроить позже: «Настройки» → «Параметры запуска…».")
            return
        cfg["ls_params"], cfg["ls_extra"] = dlg.values()
        port = str(cfg["ls_params"].get("rcon.port") or "").strip()
        if port.isdigit():
            cfg["rcon_port"] = int(port)
        save_config(cfg)
        # установка: steamcmd + Rust Dedicated Server
        inst = InstallServerDialog(cfg["ls_root"], self)
        inst.exec()
        if not inst.installed_dir:
            QMessageBox.information(self, "Установка сервера",
                                    "Сервер не установлен. Повторить можно в «Настройках» → «Установить сервер…».")
            return
        cfg.update({"ls_root": str(inst.installed_dir), "ls_steamcmd": str(inst.steamcmd), "ls_update": True,
                    "local_server": True, "srv_proto": "local", "srv_ftp": False, "srv_dir": str(inst.installed_dir)})
        save_config(cfg)
        self.refresh_ls_action()
        self.start_rcon()
        if QMessageBox.question(self, "Сервер установлен", "Запустить сервер сейчас?",
                                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes:
            self.start_local_server()
