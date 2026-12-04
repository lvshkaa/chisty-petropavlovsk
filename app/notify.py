"""Уведомления разработчику в Telegram: проблемы сервера и ежемесячный отчёт.

В Telegram уходят только технические сведения (ошибки, количество и суммы платежей).
ФИО, адреса и лицевые счета жителей не отправляются.
"""
import json
import logging
import os
import shutil
import threading
import time
import urllib.parse
import urllib.request
import uuid
from datetime import date, datetime, timedelta

from . import db
from .version import VERSION

log = logging.getLogger("notify")
API = "https://api.telegram.org/bot{token}/{method}"


# ---------- Telegram ----------

def _call(method: str, token: str | None = None, data: dict | None = None, files: dict | None = None, timeout=20):
    token = token or db.get_setting("tg_token")
    if not token:
        raise RuntimeError("Не указан токен бота")
    url = API.format(token=token, method=method)
    if files:
        boundary = uuid.uuid4().hex
        body = b""
        for k, v in (data or {}).items():
            body += f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
        for k, (name, content) in files.items():
            body += (f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"; filename="{name}"\r\n'
                     f"Content-Type: application/octet-stream\r\n\r\n").encode() + content + b"\r\n"
        body += f"--{boundary}--\r\n".encode()
        req = urllib.request.Request(url, body, {"Content-Type": f"multipart/form-data; boundary={boundary}"})
    else:
        req = urllib.request.Request(url, urllib.parse.urlencode(data or {}).encode())
    with urllib.request.urlopen(req, timeout=timeout) as r:
        res = json.loads(r.read())
    if not res.get("ok"):
        raise RuntimeError(res.get("description", "ошибка Telegram"))
    return res["result"]


def enabled() -> bool:
    return db.get_setting("tg_enabled") == "1" and bool(db.get_setting("tg_token")) and bool(db.get_setting("tg_chat_id"))


def send(text: str, force: bool = False) -> bool:
    if not (force or enabled()):
        return False
    head = f"🏢 {db.get_setting('company_name')}\n"
    try:
        _call("sendMessage", data={"chat_id": db.get_setting("tg_chat_id"), "text": head + text})
        return True
    except Exception as e:  # noqa: BLE001 — нет интернета и т. п.: не мешаем работе программы
        log.warning("Telegram: %s", e)
        return False


def send_file(name: str, content: bytes, caption: str = "") -> bool:
    if not enabled():
        return False
    try:
        _call("sendDocument", data={"chat_id": db.get_setting("tg_chat_id"), "caption": caption},
              files={"document": (name, content)}, timeout=60)
        return True
    except Exception as e:  # noqa: BLE001
        log.warning("Telegram файл: %s", e)
        return False


def find_chat(token: str, username: str) -> str:
    """Ищет chat_id по нику: разработчик должен один раз написать боту /start."""
    username = username.lstrip("@").lower()
    for upd in reversed(_call("getUpdates", token=token)):
        chat = (upd.get("message") or upd.get("my_chat_member") or {}).get("chat") or {}
        if (chat.get("username") or "").lower() == username:
            return str(chat["id"])
    raise RuntimeError(f"Не нашёл сообщений от @{username}. Откройте бота в Telegram, нажмите «Старт» "
                       "(или напишите ему /start) и повторите.")


# ---------- тревоги без спама ----------

def _alerts() -> dict:
    try:
        return json.loads(db.get_setting("tg_alerts") or "{}")
    except ValueError:
        return {}


def alert(key: str, text: str, repeat_hours: int = 24):
    """Сообщает о проблеме один раз, затем напоминает не чаще repeat_hours."""
    a = _alerts()
    now = time.time()
    st = a.get(key)
    if st and now - st["sent"] < repeat_hours * 3600:
        return
    if send(("🔴 " if not st else "🔁 Всё ещё: ") + text):
        a[key] = {"since": st["since"] if st else now, "sent": now}
        db.set_setting("tg_alerts", json.dumps(a))
        db.audit("система", "Уведомление разработчику", text[:300])


def resolve(key: str, text: str):
    a = _alerts()
    if key in a:
        a.pop(key)
        db.set_setting("tg_alerts", json.dumps(a))
        send("✅ " + text)


# ---------- проверки ----------

def _business_days_since(day: str) -> int:
    d = datetime.strptime(day[:10], "%Y-%m-%d").date()
    n, cur = 0, d
    while cur < date.today():
        cur += timedelta(days=1)
        if cur.weekday() < 5:
            n += 1
    return n


def run_checks():
    from . import mail_worker
    # 1. почта: ошибка дольше часа
    st = mail_worker.status
    if db.get_setting("mail_enabled") == "1" and st.get("state") == "error":
        a = _alerts().get("mail")
        first = db.get_setting("mail_error_since")
        if not first:
            db.set_setting("mail_error_since", str(time.time()))
        elif time.time() - float(first) > 3600 or a:
            alert("mail", f"Почта не проверяется больше часа.\nОшибка: {st.get('last_error', '')[:300]}\n"
                          "Частая причина — сменили пароль от почты: нужен новый пароль для внешнего приложения.")
    else:
        db.set_setting("mail_error_since", "")
        resolve("mail", "Почта снова проверяется нормально.")

    # 2. давно не было выписок
    if db.get_setting("mail_enabled") == "1":
        last = db.q1("SELECT MAX(received_at) d FROM imports WHERE status='ok'")
        if last and last["d"] and _business_days_since(last["d"]) >= 2:
            alert("no_imports", f"Выписок не было уже {_business_days_since(last['d'])} рабочих дня "
                                f"(последняя: {last['d'][:16]}). Проверьте, приходят ли письма от банков.")
        elif last and last["d"]:
            resolve("no_imports", "Выписки снова поступают.")

    # 3. новые файлы, которые не удалось прочитать — сразу
    seen = int(db.get_setting("tg_last_import_id") or 0)
    for r in db.q("SELECT id, filename, bank, error, source FROM imports WHERE id>? AND status='error' ORDER BY id", (seen,)):
        send(f"⚠️ Не удалось прочитать файл «{r['filename']}» ({'с почты' if r['source'] == 'mail' else 'вручную'}).\n"
             f"Причина: {r['error'][:300]}\nВозможно, банк изменил формат выписки.")
    mx = db.q1("SELECT MAX(id) m FROM imports")
    if mx and mx["m"]:
        db.set_setting("tg_last_import_id", str(mx["m"]))

    # 4. резервные копии
    newest = 0.0
    if os.path.isdir(db.BACKUP_DIR):
        for f in os.listdir(db.BACKUP_DIR):
            if f.startswith("base_"):
                newest = max(newest, os.path.getmtime(os.path.join(db.BACKUP_DIR, f)))
    if newest and time.time() - newest > 36 * 3600:
        alert("backup", "Резервная копия базы не создавалась больше 36 часов.")
    elif newest:
        resolve("backup", "Резервные копии снова создаются.")

    # 4б. копия на флешке / в сетевой папке
    if db.get_setting("backup_extra_dir"):
        last = db.get_setting("backup_extra_last")
        age_h = (datetime.now() - datetime.strptime(last, "%Y-%m-%d %H:%M:%S")).total_seconds() / 3600 if last else 1e9
        if age_h > 72:
            err = db.get_setting("backup_extra_error")
            alert("backup_ext", "Копия базы на флешку / в сетевую папку не делалась больше 3 дней."
                                + (f"\nОшибка: {err[:200]}" if err else "") + "\nПроверьте, вставлена ли флешка.")
        else:
            resolve("backup_ext", "Копия на флешку / в сетевую папку снова делается.")

    # 5. место на диске
    free_gb = shutil.disk_usage(db.DATA_DIR).free / 1e9
    if free_gb < 2:
        alert("disk", f"На диске сервера осталось мало места: {free_gb:.1f} ГБ.")
    else:
        resolve("disk", "Места на диске снова достаточно.")


def _heartbeat():
    with db.tx() as c:
        c.execute("CREATE TABLE IF NOT EXISTS heartbeat (day TEXT PRIMARY KEY)")
        c.execute("INSERT OR IGNORE INTO heartbeat(day) VALUES(?)", (date.today().isoformat(),))


def _monthly_if_due():
    """1-го числа после 9:00 — отчёт за прошлый месяц (один раз)."""
    now = datetime.now()
    if now.day != 1 or now.hour < 9:
        return
    prev = (now.replace(day=1) - timedelta(days=1)).strftime("%Y-%m")
    if db.get_setting("report_last_month") == prev:
        return
    from . import monthly
    name, pdf = monthly.generate(prev)
    db.set_setting("report_last_month", prev)
    send_file(name, pdf, f"📊 Отчёт о работе программы за {monthly.month_title(prev)}")


def _loop():
    # сообщение о запуске / обновлении
    prev_ver = db.get_setting("last_version")
    if prev_ver and prev_ver != VERSION:
        send(f"⬆️ Программа обновлена: {prev_ver} → {VERSION}. Сервер работает.")
        db.audit("система", "Обновление программы", f"{prev_ver} → {VERSION}")
    else:
        send(f"🟢 Сервер запущен (версия {VERSION}).")
    db.set_setting("last_version", VERSION)
    time.sleep(120)            # даём почте время на первую проверку
    while True:
        for fn in (_heartbeat, run_checks, _monthly_if_due):
            try:
                fn()
            except Exception as e:  # noqa: BLE001
                log.warning("Проверка %s: %s", fn.__name__, e)
        time.sleep(15 * 60)


def start():
    threading.Thread(target=_loop, name="notify", daemon=True).start()
