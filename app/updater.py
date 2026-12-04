"""Автообновление сервера.

Разработчик выкладывает в интернет два файла (см. build\\make_update.py):
  version.json  — {"version": "1.2.0", "url": "...zip", "sha256": "...", "notes": "что нового"}
  PlatezhiServer-1.2.0.zip — новая версия программы
Сервер раз в несколько часов проверяет version.json. Обновление ставится по кнопке
администратора или автоматически ночью. Перед обновлением делается копия базы,
при неудаче возвращается старая версия.
"""
import hashlib
import json
import logging
import os
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import zipfile
from datetime import datetime

from . import db, notify
from .version import VERSION, parse

log = logging.getLogger("update")
UPDATE_DIR = os.path.join(db.DATA_DIR, "update")
state = {"checking": False, "installing": False, "error": ""}


def frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def available() -> dict | None:
    try:
        info = json.loads(db.get_setting("update_available") or "null")
    except ValueError:
        return None
    if info and parse(info.get("version", "0")) > parse(VERSION):
        return info
    return None


def check() -> dict | None:
    url = db.get_setting("update_url").strip()
    if not url:
        return None
    state["checking"] = True
    try:
        req = urllib.request.Request(url, headers={"Cache-Control": "no-cache", "User-Agent": f"Platezhi/{VERSION}"})
        with urllib.request.urlopen(req, timeout=20) as r:
            info = json.loads(r.read())
        if not all(k in info for k in ("version", "url", "sha256")):
            raise ValueError("в version.json нет version/url/sha256")
        db.set_setting("update_available", json.dumps(info) if parse(info["version"]) > parse(VERSION) else "null")
        db.set_setting("update_last_check", db.now())
        state["error"] = ""
        return available()
    except Exception as e:  # noqa: BLE001
        state["error"] = f"Не удалось проверить обновления: {e}"
        raise
    finally:
        state["checking"] = False


def install(user_name: str = "автообновление"):
    """Скачивает, проверяет и запускает установку новой версии. Сервер перезапустится сам."""
    if not frozen():
        raise RuntimeError("Обновление работает только в установленной программе.")
    info = available()
    if not info:
        raise RuntimeError("Новой версии нет.")
    if state["installing"]:
        raise RuntimeError("Обновление уже устанавливается.")
    state["installing"] = True
    try:
        ver = info["version"]
        os.makedirs(UPDATE_DIR, exist_ok=True)
        zpath = os.path.join(UPDATE_DIR, f"PlatezhiServer-{ver}.zip")
        with urllib.request.urlopen(info["url"], timeout=300) as r, open(zpath, "wb") as f:
            while chunk := r.read(1 << 20):
                f.write(chunk)
        h = hashlib.sha256()
        with open(zpath, "rb") as f:
            while chunk := f.read(1 << 20):
                h.update(chunk)
        if h.hexdigest().lower() != info["sha256"].lower():
            os.remove(zpath)
            raise RuntimeError("Файл обновления повреждён (контрольная сумма не совпала). Установка отменена.")
        src = os.path.join(UPDATE_DIR, ver)
        if os.path.isdir(src):
            import shutil
            shutil.rmtree(src, ignore_errors=True)
        with zipfile.ZipFile(zpath) as z:
            z.extractall(src)
        if os.path.isdir(os.path.join(src, "PlatezhiServer")):
            src = os.path.join(src, "PlatezhiServer")
        if not os.path.exists(os.path.join(src, "PlatezhiServer.exe")):
            raise RuntimeError("В архиве обновления нет PlatezhiServer.exe")
        db.backup(name=f"before_update_{ver}_{datetime.now():%Y-%m-%d_%H%M%S}.db")
        db.audit(user_name, "Установка обновления", f"{VERSION} → {ver}")
        _spawn_swap(src, ver)
    except Exception as e:  # noqa: BLE001
        state["installing"] = False
        state["error"] = str(e)
        notify.send(f"⚠️ Обновление до {info.get('version')} не установлено: {e}")
        raise
    # даём ответу уйти в браузер, затем выходим — скрипт заменит файлы и запустит сервер
    threading.Timer(2.0, lambda: os._exit(0)).start()


def _spawn_swap(src: str, ver: str):
    dst = os.path.dirname(sys.executable)
    rollback = os.path.join(UPDATE_DIR, "rollback")
    exe = os.path.join(dst, "PlatezhiServer.exe")
    log_path = os.path.join(UPDATE_DIR, f"update-{ver}.log")
    ps = f"""
$ErrorActionPreference = 'Continue'
Start-Transcript -Path '{log_path}' -Force | Out-Null
Wait-Process -Id {os.getpid()} -Timeout 60 -ErrorAction SilentlyContinue
Start-Sleep -Seconds 2
robocopy '{dst}' '{rollback}' /MIR /NFL /NDL /NJH /NJS | Out-Null
robocopy '{src}' '{dst}' /MIR /NFL /NDL /NJH /NJS | Out-Null
if ($LASTEXITCODE -ge 8) {{
  Write-Output 'Ошибка копирования, возвращаю старую версию'
  robocopy '{rollback}' '{dst}' /MIR /NFL /NDL /NJH /NJS | Out-Null
}}
Start-Process -FilePath '{exe}' -ArgumentList '--silent'
Stop-Transcript | Out-Null
"""
    fd, script = tempfile.mkstemp(suffix=".ps1", dir=UPDATE_DIR)
    with os.fdopen(fd, "w", encoding="utf-8-sig") as f:
        f.write(ps)
    # Отдельная скрытая консоль: такой процесс продолжает работать после выхода сервера
    # (DETACHED_PROCESS в некоторых окружениях завершается вместе с родителем — проверено).
    si = subprocess.STARTUPINFO()
    si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    si.wShowWindow = 0
    flags = subprocess.CREATE_NEW_CONSOLE | subprocess.CREATE_NEW_PROCESS_GROUP
    subprocess.Popen(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden",
                      "-File", script], creationflags=flags, close_fds=True, startupinfo=si)


def _loop():
    time.sleep(300)
    while True:
        try:
            if db.get_setting("update_url"):
                last = db.get_setting("update_last_check")
                if not last or (datetime.now() - datetime.strptime(last, "%Y-%m-%d %H:%M:%S")).total_seconds() > 6 * 3600:
                    info = check()
                    if info and db.get_setting("update_notified") != info["version"]:
                        db.set_setting("update_notified", info["version"])
                        notify.send(f"🆕 Найдена новая версия {info['version']}. "
                                    + ("Установится ночью автоматически." if db.get_setting("update_auto") == "1"
                                       else "Ждёт установки администратором."))
                # ночная автоустановка: 02:00–05:00, когда никто не работает
                if frozen() and db.get_setting("update_auto") == "1" and available() and 2 <= datetime.now().hour < 5:
                    install()
        except Exception as e:  # noqa: BLE001
            log.warning("Обновление: %s", e)
        time.sleep(30 * 60)


def start():
    threading.Thread(target=_loop, name="updater", daemon=True).start()
