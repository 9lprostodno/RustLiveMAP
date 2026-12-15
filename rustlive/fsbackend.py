"""Rust Live Map: доступ к файлам сервера — локальная папка, FTP/FTPS или SFTP (SSH, для Linux-серверов).
Без Qt. У каждой реализации одинаковые методы, пути на сервере — со слешами «/»."""

import base64
import ftplib
import hashlib
import os
import posixpath
import shutil
import ssl
import stat
import sys
from pathlib import Path


class Entry:
    """is_link — ссылка (symlink, в Windows ещё junction): не папка, внутрь не заходим и не удаляем
    содержимое — оно лежит в другом месте, возможно вне папки сервера."""
    __slots__ = ("name", "is_dir", "size", "mtime", "is_link")

    def __init__(self, name, is_dir, size=0, mtime=0, is_link=False):
        self.name, self.is_dir, self.size, self.mtime = name, bool(is_dir), int(size or 0), float(mtime or 0)
        self.is_link = bool(is_link)
        if self.is_link:
            self.is_dir = False


FILE_ATTRIBUTE_REPARSE_POINT = 0x400


def is_link_path(path):
    """Симлинк или junction (точка соединения Windows: Path.is_symlink() для неё — False, а is_dir() — True,
    и рекурсивное удаление уходило по ней в чужую папку)."""
    try:
        if os.path.islink(path):
            return True
        isj = getattr(os.path, "isjunction", None)          # Python 3.12+
        if isj is not None and isj(path):
            return True
        attrs = getattr(os.lstat(path), "st_file_attributes", 0)   # Windows, Python 3.11
        return bool(attrs & FILE_ATTRIBUTE_REPARSE_POINT)
    except (OSError, ValueError):
        return False


def proto_of(cfg):
    """'local' | 'smb' | 'ftp' | 'sftp'. Старые конфиги знали только галочку FTP."""
    p = cfg.get("srv_proto")
    if p in ("local", "ftp", "sftp", "smb"):
        return p
    return "ftp" if cfg.get("srv_ftp") else "local"


def safe_name(name):
    """Имя файла от удалённого сервера пригодно для локального диска: без путей, «..» и диска (C:)."""
    return bool(name) and name not in (".", "..") and not any(c in name for c in '/\\\0:')


class BaseFs:
    """Общие операции. Конкретные классы реализуют listdir/download/upload/remove_file/remove_dir/rename/mkdir."""
    host_fp = None            # отпечаток ключа SSH-сервера (только SFTP)

    # ---- пути (по умолчанию как на Linux) ----
    def join(self, a, *parts):
        return posixpath.join(a, *parts)

    def parent(self, p):
        return posixpath.dirname(p.rstrip("/")) or "/"

    def base(self, p):
        return posixpath.basename(p.rstrip("/"))

    def within(self, root, p):
        """p лежит внутри root (или это сам root)? Защита от выхода за пределы папки сервера через «..»."""
        r = posixpath.normpath(root)
        q = posixpath.normpath(p)
        return q == r or q.startswith(r.rstrip("/") + "/")

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()

    def close(self):
        pass

    def exists(self, path):
        parent = self.parent(path)
        return any(e.name == self.base(path) for e in self.listdir(parent))

    def replace(self, src, dst):
        """Переименовать src в dst, затирая dst, если он есть."""
        if self.exists(dst):
            self.remove_file(dst)
        self.rename(src, dst)

    def get_mode(self, path):
        return None

    def set_mode(self, path, mode):
        pass

    def delete_tree(self, path):
        for e in self.listdir(path):
            p = self.join(path, e.name)
            if e.is_dir and not e.is_link:
                self.delete_tree(p)
            else:
                self.remove_file(p)
        self.remove_dir(path)

    def walk_files(self, path, rel=""):
        """Все файлы под path: (удалённый путь, относительный путь)."""
        for e in self.listdir(path):
            p = self.join(path, e.name)
            r = f"{rel}/{e.name}" if rel else e.name
            if e.is_link:
                continue                                  # ссылки не скачиваем: их содержимое — в другом месте
            if e.is_dir:
                yield from self.walk_files(p, r)
            else:
                yield p, r


class LocalFs(BaseFs):
    def join(self, a, *parts):
        return os.path.join(a, *parts)

    def parent(self, p):
        return os.path.dirname(os.path.normpath(p)) or p

    def base(self, p):
        return os.path.basename(os.path.normpath(p))

    def within(self, root, p):
        # realpath раскрывает ссылки и junction: папка-ссылка внутри корня, ведущая наружу, — уже не «внутри»
        r = os.path.normcase(os.path.realpath(root))
        q = os.path.normcase(os.path.realpath(p))
        return q == r or q.startswith(r.rstrip(os.sep) + os.sep)

    def listdir(self, path):
        d = Path(path)
        if not d.is_dir():
            raise FileNotFoundError(f"Папка не найдена: {d}")
        out = []
        for p in d.iterdir():
            try:
                st = p.lstat()
            except OSError:
                continue
            link = is_link_path(p)
            # ссылку на папку не раскрываем: удаление и скачивание не должны выйти за корень
            is_dir = not link and stat.S_ISDIR(st.st_mode)
            out.append(Entry(p.name, is_dir, 0 if (is_dir or link) else st.st_size, st.st_mtime, link))
        return out

    def exists(self, path):
        return Path(path).exists()

    def download(self, remote, local):
        Path(local).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(remote, local)

    def upload(self, local, remote):
        shutil.copy2(local, remote)

    def remove_file(self, path):
        try:
            os.remove(path)
        except OSError:
            if is_link_path(path):
                os.rmdir(path)                              # ссылка на папку в Windows удаляется как папка (сама ссылка)
            else:
                raise

    def remove_dir(self, path):
        os.rmdir(path)

    def rename(self, src, dst):
        os.rename(src, dst)

    def replace(self, src, dst):
        os.replace(src, dst)

    def mkdir(self, path):
        os.mkdir(path)

    def get_mode(self, path):
        try:
            return stat.S_IMODE(os.stat(path).st_mode)
        except OSError:
            return None

    def set_mode(self, path, mode):
        try:
            os.chmod(path, mode)
        except OSError:
            pass


def _mdtm(text):
    import calendar
    import time
    try:
        return calendar.timegm(time.strptime(str(text)[:14], "%Y%m%d%H%M%S"))
    except (ValueError, TypeError):
        return 0


def tls_context(trust=False):
    """TLS для FTPS. По умолчанию сертификат сервера проверяется (системные центры сертификации + имя хоста):
    без этого пароль мог бы уйти подставному серверу. trust=True — для самоподписанного сертификата
    (галочка в настройках профиля): шифрование остаётся, проверка подлинности сервера — нет."""
    ctx = ssl.create_default_context()
    if trust:
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
    return ctx


CERT_HINT = ("Сертификат FTPS-сервера не прошёл проверку ({}). Если на сервере самоподписанный сертификат, "
             "включите «Доверять сертификату сервера» в «Настройках» → «Папка сервера».")


class ReuseFTP_TLS(ftplib.FTP_TLS):
    """FTPS, у которого канал данных продолжает TLS-сессию управляющего соединения. Многие серверы (FileZilla
    Server, vsftpd с require_ssl_reuse) иначе отказывают: «425 TLS session of data connection not resumed»,
    а стандартный ftplib сессию не передаёт."""

    def ntransfercmd(self, cmd, rest=None):
        conn, size = ftplib.FTP.ntransfercmd(self, cmd, rest)
        if self._prot_p:
            try:
                conn = self.context.wrap_socket(conn, server_hostname=self.host, session=self.sock.session)
            except Exception:
                conn.close()
                raise
        return conn, size


class FtpFs(BaseFs):
    def __init__(self, host, port=21, user="", password="", tls=False, timeout=20, trust=False):
        self.ftp = ReuseFTP_TLS(context=tls_context(trust), timeout=timeout) if tls else ftplib.FTP(timeout=timeout)
        try:
            self.ftp.connect(host, int(port or 21))
            if tls:
                self.ftp.auth()            # TLS до передачи логина и пароля
            self.ftp.login(user or "anonymous", password or "")
            if tls:
                self.ftp.prot_p()
        except ssl.SSLCertVerificationError as e:
            self.close()
            raise ConnectionError(CERT_HINT.format(getattr(e, "verify_message", "") or e)) from None
        self.ftp.set_pasv(True)

    def close(self):
        try:
            self.ftp.quit()
        except Exception:
            try:
                self.ftp.close()
            except Exception:
                pass

    def listdir(self, path):
        f = self.ftp
        try:
            out = []
            for name, facts in f.mlsd(path, facts=["type", "size", "modify"]):
                t = facts.get("type", "file")
                if t in ("cdir", "pdir") or name in (".", ".."):
                    continue
                if safe_name(name):
                    link = "symlink" in t.lower() or t.lower().startswith("os.unix=slink")
                    out.append(Entry(name, t == "dir", facts.get("size") or 0, _mdtm(facts.get("modify", "")), link))
            return out
        except ftplib.error_perm as e:
            if not str(e).startswith(("500", "501", "502", "504")):
                raise                                    # реальная ошибка (нет папки, нет прав), а не «нет MLSD»
        f.voidcmd("TYPE I")                              # сервер не знает MLSD — старый способ
        out = []
        for raw in f.nlst(path):
            name = raw.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]
            if not safe_name(name):
                continue
            full = self.join(path, name)
            is_dir = False
            here = f.pwd()
            try:
                f.cwd(full)
                is_dir = True
            except ftplib.all_errors:
                pass
            finally:
                try:
                    f.cwd(here)
                except ftplib.all_errors:
                    pass
            size = mt = 0
            if not is_dir:
                try:
                    size = f.size(full) or 0
                except ftplib.all_errors:
                    pass
                try:
                    mt = _mdtm(f.sendcmd("MDTM " + full).split()[-1])
                except ftplib.all_errors:
                    pass
            out.append(Entry(name, is_dir, size, mt))
        return out

    def download(self, remote, local):
        Path(local).parent.mkdir(parents=True, exist_ok=True)
        tmp = Path(str(local) + ".part")
        try:
            with open(tmp, "wb") as fh:
                self.ftp.retrbinary("RETR " + remote, fh.write)
            tmp.replace(local)
        finally:
            tmp.unlink(missing_ok=True)                 # оборванная загрузка не оставляет .part

    def upload(self, local, remote):
        with open(local, "rb") as fh:
            self.ftp.storbinary("STOR " + remote, fh)

    def remove_file(self, path):
        self.ftp.delete(path)

    def remove_dir(self, path):
        self.ftp.rmd(path)

    def rename(self, src, dst):
        self.ftp.rename(src, dst)

    def mkdir(self, path):
        self.ftp.mkd(path)


def fingerprint(key):
    """Отпечаток ключа сервера в виде SHA256:… (как показывает ssh)."""
    return "SHA256:" + base64.b64encode(hashlib.sha256(key.asbytes()).digest()).decode().rstrip("=")


class SftpFs(BaseFs):
    """SFTP по SSH. Ключ сервера запоминается при первом подключении; если потом изменится — подключение отклоняется."""

    def __init__(self, host, port=22, user="", password="", key_file="", known_fp="", timeout=20):
        import paramiko                                      # нужен только для SFTP, поэтому импорт здесь
        self._pm = paramiko
        outer = self

        class Policy(paramiko.MissingHostKeyPolicy):
            def missing_host_key(self, client, hostname, key):
                fp = fingerprint(key)
                outer.host_fp = fp
                if known_fp and known_fp != fp:
                    raise paramiko.SSHException(
                        f"Ключ сервера изменился (был {known_fp}, стал {fp}). Если вы не меняли и не переустанавливали "
                        "сервер, это может быть подмена: подключение отклонено.")

        self.client = paramiko.SSHClient()
        self.client.set_missing_host_key_policy(Policy())
        kw = {"hostname": host, "port": int(port or 22), "username": user or None, "timeout": timeout,
              "banner_timeout": timeout, "auth_timeout": timeout, "allow_agent": False, "look_for_keys": False}
        if key_file:
            kw["key_filename"] = key_file
            kw["passphrase"] = password or None              # при ключе поле «пароль» — это пароль к ключу
        else:
            kw["password"] = password or None
        try:
            self.client.connect(**kw)
            self.sftp = self.client.open_sftp()
        except Exception:
            self.client.close()                              # не оставляем полуоткрытое SSH-соединение
            raise

    def close(self):
        for res in (getattr(self, "sftp", None), self.client):
            if res is None:
                continue
            try:
                res.close()
            except Exception:
                pass

    def listdir(self, path):
        return [Entry(a.filename, stat.S_ISDIR(a.st_mode or 0), a.st_size or 0, a.st_mtime or 0,
                      stat.S_ISLNK(a.st_mode or 0))
                for a in self.sftp.listdir_attr(path) if safe_name(a.filename)]

    def exists(self, path):
        try:
            self.sftp.stat(path)
            return True
        except OSError:
            return False

    def download(self, remote, local):
        Path(local).parent.mkdir(parents=True, exist_ok=True)
        tmp = Path(str(local) + ".part")
        try:
            self.sftp.get(remote, str(tmp))
            tmp.replace(local)
        finally:
            tmp.unlink(missing_ok=True)

    def upload(self, local, remote):
        self.sftp.put(str(local), remote)

    def remove_file(self, path):
        self.sftp.remove(path)

    def remove_dir(self, path):
        self.sftp.rmdir(path)

    def rename(self, src, dst):
        self.sftp.rename(src, dst)

    def replace(self, src, dst):
        try:
            self.sftp.posix_rename(src, dst)                # атомарно затирает существующий файл
        except (IOError, AttributeError):
            super().replace(src, dst)

    def mkdir(self, path):
        self.sftp.mkdir(path)

    def get_mode(self, path):
        try:
            return stat.S_IMODE(self.sftp.stat(path).st_mode)
        except OSError:
            return None

    def set_mode(self, path, mode):
        try:
            self.sftp.chmod(path, mode)
        except OSError:
            pass


_SMB_OK = set()                       # (общая папка, логин): уже подключались в этом запуске

_WNET_ERRORS = {5: "доступ запрещён", 53: "сервер не найден в сети", 67: "общая папка с таким именем не найдена",
                86: "неверный пароль", 1326: "неверный логин или пароль", 1219: None, 85: None}


def unc_share(path):
    """\\\\сервер\\папка\\что-то -> \\\\сервер\\папка. None, если это не сетевой путь; ValueError, если нет имени папки."""
    p = (path or "").strip().replace("/", "\\")
    if not p.startswith("\\\\"):
        return None
    parts = [x for x in p[2:].split("\\") if x]
    if len(parts) < 2:
        raise ValueError("Укажите сетевую папку целиком: \\\\сервер\\общая_папка (одного имени сервера мало).")
    return "\\\\" + parts[0] + "\\" + parts[1]


def _wnet_connect(share, user, password):
    """Подключение к общей папке под указанной учётной записью (Windows). Пароль на диск не записывается."""
    if sys.platform != "win32":
        return
    import ctypes
    from ctypes import wintypes

    class NetResource(ctypes.Structure):
        _fields_ = [("dwScope", wintypes.DWORD), ("dwType", wintypes.DWORD), ("dwDisplayType", wintypes.DWORD),
                    ("dwUsage", wintypes.DWORD), ("lpLocalName", wintypes.LPWSTR), ("lpRemoteName", wintypes.LPWSTR),
                    ("lpComment", wintypes.LPWSTR), ("lpProvider", wintypes.LPWSTR)]

    nr = NetResource()
    nr.dwType = 1                                   # RESOURCETYPE_DISK
    nr.lpRemoteName = share
    fn = ctypes.windll.mpr.WNetAddConnection2W
    fn.argtypes = [ctypes.POINTER(NetResource), wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD]
    fn.restype = wintypes.DWORD
    rc = fn(ctypes.byref(nr), password or None, user or None, 4)      # 4 = CONNECT_TEMPORARY: не запоминать после выхода
    if rc and rc in _WNET_ERRORS and _WNET_ERRORS[rc] is None:
        return                                      # уже есть подключение к этому серверу — пробуем с ним
    if rc:
        raise OSError(f"Сетевая папка {share}: {_WNET_ERRORS.get(rc, 'ошибка Windows ' + str(rc))}.")


def make_smb(cfg):
    """Сетевая папка Windows/Samba (\\\\сервер\\папка): Windows сам ходит по SMB, мы работаем как с обычной папкой."""
    share = unc_share(cfg.get("srv_root") or cfg.get("srv_dir"))
    user, pw = (cfg.get("ftp_user") or "").strip(), cfg.get("ftp_pass") or ""
    if share and user and (share, user) not in _SMB_OK:
        _wnet_connect(share, user, pw)
        _SMB_OK.add((share, user))
    return LocalFs()


def make_backend(cfg):
    """Подключение к папке сервера по настройкам профиля. Использовать как «with make_backend(cfg) as fs:»."""
    p = proto_of(cfg)
    if p == "smb":
        return make_smb(cfg)
    if p == "ftp":
        if not cfg.get("ftp_host"):
            raise ValueError("Укажите адрес FTP-сервера.")
        return FtpFs(cfg["ftp_host"], cfg.get("ftp_port") or 21, cfg.get("ftp_user"), cfg.get("ftp_pass"),
                     bool(cfg.get("ftp_tls")), trust=bool(cfg.get("ftp_tls_trust")))
    if p == "sftp":
        if not cfg.get("ftp_host"):
            raise ValueError("Укажите адрес SSH-сервера.")
        return SftpFs(cfg["ftp_host"], cfg.get("ftp_port") or 22, cfg.get("ftp_user"), cfg.get("ftp_pass"),
                      cfg.get("ssh_key") or "", cfg.get("ssh_hostkey") or "")
    return LocalFs()
