"""Фоновые службы сервера: поиск сервера по сети, ежедневная резервная копия и её копия на флешку/в сеть."""
import ctypes
import logging
import os
import shutil
import socket
import threading
import time

from . import db

DISCOVERY_PORT = 8766
EXT_FOLDER = "Platezhi-копии"
log = logging.getLogger("bg")


def _discovery(http_port: int):
    """Отвечает программам на рабочих местах, которые ищут сервер в локальной сети."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        s.bind(("0.0.0.0", DISCOVERY_PORT))
    except OSError as e:
        log.warning("Автопоиск сервера недоступен: %s", e)
        return
    while True:
        try:
            data, addr = s.recvfrom(64)
            if data == b"PLATEZHI?":
                s.sendto(f"PLATEZHI:{http_port}".encode(), addr)
        except OSError:
            time.sleep(1)


# ---------- вторая копия на другом носителе ----------

def drives() -> list[dict]:
    """Диски компьютера, куда можно класть копии (флешки, сетевые и другие диски)."""
    out = []
    if os.name != "nt":
        return out
    k32 = ctypes.windll.kernel32
    mask = k32.GetLogicalDrives()
    system = os.environ.get("SystemDrive", "C:").upper()
    kinds = {2: "Флешка / съёмный диск", 3: "Жёсткий диск", 4: "Сетевой диск"}
    for i in range(26):
        if not mask & (1 << i):
            continue
        root = f"{chr(65 + i)}:\\"
        t = k32.GetDriveTypeW(root)
        if t not in kinds:
            continue
        label = ctypes.create_unicode_buffer(256)
        k32.GetVolumeInformationW(root, label, 256, None, None, None, None, 0)
        try:
            free = shutil.disk_usage(root).free / 1e9
        except OSError:
            continue
        out.append({"path": root, "kind": kinds[t], "label": label.value, "free_gb": round(free, 1),
                    "same_disk": root[:2].upper() == system and t == 3,
                    "same_as_data": os.path.splitdrive(db.DATA_DIR)[0].upper() == root[:2].upper()})
    return out


def copy_external(fresh: bool = False) -> str:
    """Копирует последнюю резервную копию базы в папку на флешке/сетевом диске. Хранит 30 последних."""
    target = db.get_setting("backup_extra_dir").strip()
    if not target:
        return ""
    if fresh or not _latest_local():
        db.backup()
    src = _latest_local()
    dest_dir = target if os.path.basename(target.rstrip("\\/")) == EXT_FOLDER else os.path.join(target, EXT_FOLDER)
    try:
        os.makedirs(dest_dir, exist_ok=True)
        dest = os.path.join(dest_dir, os.path.basename(src))
        shutil.copy2(src, dest + ".part")          # сначала во временный файл: обрыв не испортит прошлую копию
        os.replace(dest + ".part", dest)
        old = sorted(f for f in os.listdir(dest_dir) if f.startswith("base_") and f.endswith(".db"))
        for f in old[:-30]:
            os.remove(os.path.join(dest_dir, f))
    except OSError as e:
        db.set_setting("backup_extra_error", f"{db.now()}: {e}")
        raise RuntimeError(f"Не удалось записать копию в «{dest_dir}»: {e}. "
                           "Проверьте, что флешка вставлена или сетевая папка доступна.") from e
    db.set_setting("backup_extra_last", db.now())
    db.set_setting("backup_extra_error", "")
    return dest


def _latest_local() -> str:
    if not os.path.isdir(db.BACKUP_DIR):
        return ""
    files = sorted(f for f in os.listdir(db.BACKUP_DIR) if f.startswith("base_") and f.endswith(".db"))
    return os.path.join(db.BACKUP_DIR, files[-1]) if files else ""


def _backups():
    while True:
        try:
            db.backup()
        except Exception as e:  # noqa: BLE001
            log.warning("Не удалось сделать резервную копию: %s", e)
        try:
            copy_external()
        except Exception as e:  # noqa: BLE001
            log.warning("Копия на внешний носитель: %s", e)
        time.sleep(6 * 3600)          # копия за день перезаписывается, хранится 30 дней


def start(http_port: int = 8765):
    threading.Thread(target=_discovery, args=(http_port,), name="discovery", daemon=True).start()
    threading.Thread(target=_backups, name="backup", daemon=True).start()
