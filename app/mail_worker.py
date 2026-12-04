"""Фоновая проверка почты mail.ru: новые письма банков с Excel -> платежи в базе.

Обработанные письма запоминаются по UID, поэтому неважно, прочитал ли
их кто-то в почте вручную — каждое письмо загружается ровно один раз.
"""
import email
import imaplib
import logging
import os
import re
import tempfile
import threading
import time
from email.header import decode_header, make_header
from email.utils import parseaddr

from . import archive, db, services

log = logging.getLogger("mail")
ATTACH_EXT = (".xlsx", ".xls", ".xlsm", ".csv", ".pdf")

status = {"state": "off", "last_check": "", "last_error": "", "last_found": 0}
_wake = threading.Event()


def _decode(s) -> str:
    if not s:
        return ""
    try:
        return str(make_header(decode_header(s)))
    except Exception:  # noqa: BLE001
        return str(s)


def bank_senders() -> list[tuple[str, str]]:
    out = []
    for line in db.get_setting("bank_senders").splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            if k.strip():
                out.append((k.strip().lower(), v.strip()))
    return out


def _lines(key: str) -> list[str]:
    return [x.strip().lower() for x in (db.get_setting(key) or "").splitlines() if x.strip()]


def sender_blocked(addr: str) -> bool:
    """Адрес из списка «игнорировать»: письма с него программа не трогает и в журнал не пишет."""
    addr = (addr or "").lower()
    return any(addr == p or addr.endswith("@" + p) or addr.endswith("." + p) for p in _lines("mail_blocked"))


def sender_bank(addr: str) -> str | None:
    addr = addr.lower()
    senders = bank_senders()
    # точный адрес важнее домена: aplat13@kassa24.kz = Aplat, остальные @kassa24.kz = Касса24
    for pattern, bank in senders:
        if addr == pattern:
            return bank
    for pattern, bank in senders:
        if addr.endswith("@" + pattern) or addr.endswith("." + pattern) or pattern in addr:
            return bank
    return None


def connect(host=None, port=None, login=None, password=None):
    host = host or db.get_setting("mail_host")
    port = int(port or db.get_setting("mail_port") or 993)
    m = imaplib.IMAP4_SSL(host, port, timeout=30)
    m.login(login or db.get_setting("mail_login"), password or db.get_setting("mail_password"))
    return m


def test_connection(host, port, login, password) -> str:
    m = connect(host, port, login, password)
    try:
        typ, data = m.select("INBOX", readonly=True)
        return f"Подключение успешно. Писем во входящих: {data[0].decode()}"
    finally:
        m.logout()


def check_once() -> int:
    """Один проход: скачивает новые письма. Возвращает число загруженных файлов."""
    m = connect()
    found = 0
    try:
        m.select(db.get_setting("mail_folder") or "INBOX", readonly=True)
        last_uid = int(db.get_setting("mail_last_uid") or 0)
        if last_uid == 0:
            # первый запуск: не тянем всю историю ящика, начинаем с писем за последние 3 дня
            since = time.strftime("%d-%b-%Y", time.localtime(time.time() - 3 * 86400))
            typ, data = m.uid("search", None, f"(SINCE {since})")
        else:
            typ, data = m.uid("search", None, f"(UID {last_uid + 1}:*)")
        uids = sorted(int(u) for u in (data[0] or b"").split() if int(u) > last_uid)
        only_known = db.get_setting("mail_only_known_senders") == "1"
        for uid in uids:
            typ, msg_data = m.uid("fetch", str(uid), "(BODY.PEEK[])")   # PEEK: письмо остаётся непрочитанным
            raw = next((p[1] for p in msg_data if isinstance(p, tuple)), None)
            if raw:
                found += _process_message(email.message_from_bytes(raw), only_known)
            db.set_setting("mail_last_uid", uid)
    finally:
        try:
            m.logout()
        except Exception:  # noqa: BLE001
            pass
    return found


def _process_message(msg, only_known: bool) -> int:
    from_addr = parseaddr(msg.get("From", ""))[1]
    subject = _decode(msg.get("Subject"))
    if sender_blocked(from_addr):
        return 0
    bank = sender_bank(from_addr)
    if only_known and not bank:
        # письмо не от известного банка: файлы не берём, но если в нём есть выписка — пишем в журнал,
        # чтобы реестр нового банка или с нового адреса не пропадал молча
        for part in msg.walk():
            fname = _decode(part.get_filename())
            if not fname or not fname.lower().endswith(ATTACH_EXT + archive.ARCHIVE_EXT):
                continue
            # файл сохраняется — его можно открыть из журнала и решить, реестр это или нет
            services.log_import_skip("mail", fname, "",
                                     f"Отправителя {from_addr} нет в списке банков — файл не загружен. Если это реестр, "
                                     "добавьте адрес: «Настройки» → «Показать последние письма» → «Это банк», "
                                     "затем «Проверить почту сейчас».", from_addr, subject, "почта",
                                     data=part.get_payload(decode=True) or b"")
            log.info("Письмо от %s пропущено: отправителя нет в списке банков (%s)", from_addr, fname)
        return 0
    n = 0
    for part in msg.walk():
        fname = _decode(part.get_filename())
        if not fname or not fname.lower().endswith(ATTACH_EXT + archive.ARCHIVE_EXT):
            continue
        payload = part.get_payload(decode=True)
        if not payload:
            continue
        if archive.is_archive(fname):
            try:
                files = archive.extract(fname, payload)
            except archive.ArchiveError as e:
                services.log_import_error("mail", fname, bank or "", str(e), from_addr, subject, "почта")
                log.warning("Письмо от %s, архив %s: %s", from_addr, fname, e)
                continue
            if not files:
                services.log_import_error("mail", fname, bank or "", "В архиве нет файлов Excel или PDF",
                                          from_addr, subject, "почта")
        else:
            files = [(fname, payload)]
        for name, data in files:
            shown = f"{fname} → {name}" if name != fname else fname
            fd, tmp = tempfile.mkstemp(suffix=os.path.splitext(name)[1])
            with os.fdopen(fd, "wb") as f:
                f.write(data)
            try:
                res = services.import_payments_file(tmp, "mail", shown, bank or "", from_addr, subject, "почта")
                log.info("Письмо от %s, файл %s: %s", from_addr, shown, res)
                n += 1
            finally:
                os.remove(tmp)
    return n


_FNAME_RE = re.compile(r'"(?:name|filename)(\*\d*\*?)?"\s+"((?:[^"\\]|\\.)*)"', re.I)


def _attach_names(meta: str) -> list[str]:
    """Имена вложений из BODYSTRUCTURE: обычные, =?UTF-8?B?…?= и RFC 2231 (filename*=UTF-8''%D0%A0…)."""
    from urllib.parse import unquote
    names = []
    for star, val in _FNAME_RE.findall(meta):
        if star and "''" in val:
            enc, _, raw = val.partition("''")
            val = unquote(raw, encoding=enc or "utf-8", errors="replace")
        val = _decode(val)
        if val and val not in names:
            names.append(val)
    return names


def recent_messages(limit: int = 30) -> list[dict]:
    """Последние письма ящика: от кого, тема, вложения и что с ними сделает программа.
    Только читает заголовки — письма остаются непрочитанными, ничего не загружается."""
    m = connect()
    try:
        m.select(db.get_setting("mail_folder") or "INBOX", readonly=True)
        typ, data = m.uid("search", None, "ALL")
        uids = (data[0] or b"").split()[-limit:]
        if not uids:
            return []
        typ, resp = m.uid("fetch", b",".join(uids).decode(),
                          "(BODYSTRUCTURE BODY.PEEK[HEADER.FIELDS (FROM SUBJECT DATE)])")
    finally:
        try:
            m.logout()
        except Exception:  # noqa: BLE001
            pass
    only_known = db.get_setting("mail_only_known_senders") == "1"
    last_uid = int(db.get_setting("mail_last_uid") or 0)
    # ответ IMAP: (метаданные, заголовки) + хвост метаданных отдельной строкой, если сервер поставил
    # BODYSTRUCTURE после заголовков — склеиваем хвост с письмом, к которому он относится
    items = []
    for part in resp or []:
        if isinstance(part, tuple):
            items.append([part[0].decode("utf-8", "replace"), part[1]])
        elif isinstance(part, bytes) and items:
            items[-1][0] += part.decode("utf-8", "replace")
    out = []
    for meta, raw in items:
        uid = re.search(r"UID (\d+)", meta)
        hdr = email.message_from_bytes(raw)
        addr = parseaddr(_decode(hdr.get("From", "")))
        files = _attach_names(meta)
        useful = [f for f in files if f.lower().endswith(ATTACH_EXT + archive.ARCHIVE_EXT)]
        bank = sender_bank(addr[1])
        if sender_blocked(addr[1]):
            action = "адрес в списке игнорируемых"
        elif not useful:
            action = "нет файлов выписки — пропускается"
        elif only_known and not bank:
            action = "отправителя нет в списке банков — пропускается"
        else:
            action = f"загружается{' как ' + bank if bank else ''}"
        out.append({"uid": int(uid[1]) if uid else 0, "date": _decode(hdr.get("Date", "")),
                    "from_name": addr[0], "from": addr[1], "subject": _decode(hdr.get("Subject", "")),
                    "files": files, "bank": bank or "", "action": action,
                    "done": bool(uid) and int(uid[1]) <= last_uid})
    out.sort(key=lambda x: -x["uid"])
    return out


def check_now():
    _wake.set()


def _loop():
    while True:
        interval = max(20, int(db.get_setting("mail_interval") or 60))
        if db.get_setting("mail_enabled") == "1" and db.get_setting("mail_login"):
            status["state"] = "checking"
            try:
                status["last_found"] = check_once()
                status["last_error"] = ""
                status["state"] = "ok"
            except Exception as e:  # noqa: BLE001
                status["last_error"] = str(e)
                status["state"] = "error"
                log.warning("Ошибка проверки почты: %s", e)
            status["last_check"] = db.now()
        else:
            status["state"] = "off"
        _wake.wait(interval)
        _wake.clear()


def start():
    threading.Thread(target=_loop, name="mail", daemon=True).start()
