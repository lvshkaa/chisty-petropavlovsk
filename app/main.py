"""Сервер приложения: API + интерфейс. Запускается на одном ПК, остальные подключаются к нему."""
import csv
import io
import json
import os
import re
import secrets
import sys
import tempfile
from datetime import date, datetime, timedelta
from urllib.parse import quote

from fastapi import Depends, FastAPI, File, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import (archive, background, billing, compare, db, mail_worker, monthly, notify, parser, receipt, reconcile, services,
               suggest, updater)
from .version import VERSION

STATIC = os.path.join(getattr(sys, "_MEIPASS", os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                      "app", "static")
app = FastAPI(title="Платежи — Чистый Петропавловск", docs_url=None, redoc_url=None)

SESSIONS: dict[str, int] = {}          # токен -> id пользователя
UPLOADS: dict[str, str] = {}           # токен загрузки базы -> путь к временному файлу


@app.on_event("startup")
def _startup():
    if db.init():
        services.refresh_stats()
    mail_worker.start()
    background.start()
    notify.start()
    updater.start()


@app.get("/api/ping")
def ping():
    return {"app": "platezhi", "version": VERSION}


@app.exception_handler(parser.ParseError)
def _parse_err(_, e):
    return JSONResponse({"detail": str(e)}, status_code=400)


# ---------- вход ----------

def user(request: Request) -> dict:
    uid = SESSIONS.get(request.cookies.get("sid", ""))
    u = db.q1("SELECT id, login, name, role, must_change FROM users WHERE id=? AND active=1", (uid,)) if uid else None
    if not u:
        raise HTTPException(401, "Нужно войти в систему")
    return u


def admin(u=Depends(user)) -> dict:
    if u["role"] != "admin":
        raise HTTPException(403, "Доступно только администратору")
    return u


class LoginIn(BaseModel):
    login: str
    password: str


@app.post("/api/login")
def login(data: LoginIn, response: Response):
    u = db.q1("SELECT * FROM users WHERE login=? AND active=1", (data.login.strip().lower(),))
    if not u or not db.check_password(data.password, u["pass_hash"]):
        raise HTTPException(400, "Неверный логин или пароль")
    sid = secrets.token_urlsafe(24)
    SESSIONS[sid] = u["id"]
    response.set_cookie("sid", sid, httponly=True, samesite="strict", max_age=30 * 86400)
    db.audit(u["name"], "Вход в систему")
    return {"ok": True}


@app.post("/api/logout")
def logout(request: Request, response: Response):
    SESSIONS.pop(request.cookies.get("sid", ""), None)
    response.delete_cookie("sid")
    return {"ok": True}


@app.get("/api/me")
def me(u=Depends(user)):
    upd = updater.available()
    return {**u, "company": db.get_setting("company_name"), "version": VERSION,
            "round": db.get_setting("round_tenge") == "1",
            "billing": bool(db.q1("SELECT 1 FROM houses LIMIT 1")),
            "update": upd if u["role"] == "admin" else None}


class PassIn(BaseModel):
    old: str
    new: str


@app.post("/api/me/password")
def change_password(data: PassIn, u=Depends(user)):
    row = db.q1("SELECT pass_hash FROM users WHERE id=?", (u["id"],))
    if not db.check_password(data.old, row["pass_hash"]):
        raise HTTPException(400, "Старый пароль введён неверно")
    if len(data.new) < 6:
        raise HTTPException(400, "Новый пароль должен быть не короче 6 символов")
    with db.tx() as c:
        c.execute("UPDATE users SET pass_hash=?, must_change=0 WHERE id=?", (db.hash_password(data.new), u["id"]))
    return {"ok": True}


# ---------- главная ----------

@app.get("/api/dashboard")
def dashboard(u=Depends(user)):
    today = date.today().isoformat()
    month = today[:7] + "-01"
    def agg(where, params=()):
        return db.q1(f"SELECT COUNT(*) n, COALESCE(SUM(amount),0) s FROM payments WHERE status<>'ignored' AND {where}", params)
    debtors = db.q1(f"SELECT COUNT(*) n, COALESCE(SUM(debt),0) s FROM ({services.CLIENTS_SQL}) WHERE debt > ?",
                    (float(db.get_setting("debt_threshold") or 0),))
    by_bank = db.q("""SELECT bank, COUNT(*) n, SUM(amount) s FROM payments
                      WHERE status<>'ignored' AND pay_date>=? GROUP BY bank ORDER BY s DESC""", (month,))
    days = db.q("""SELECT pay_date d, SUM(amount) s, COUNT(*) n FROM payments
                   WHERE status<>'ignored' AND pay_date>=? GROUP BY pay_date ORDER BY pay_date""",
                ((date.today() - timedelta(days=29)).isoformat(),))
    return {
        "today": agg("pay_date=?", (today,)),
        "month": agg("pay_date>=?", (month,)),
        "unmatched": db.q1("SELECT COUNT(*) n, COALESCE(SUM(amount),0) s FROM payments WHERE status='unmatched'"),
        "not_exported": agg("exported_at IS NULL AND status='matched'"),
        "debtors": debtors,
        "clients": db.q1("SELECT COUNT(*) n FROM clients")["n"],
        "by_bank": by_bank,
        "days": days,
        "imports": db.q("SELECT * FROM imports ORDER BY id DESC LIMIT 8"),
        "mail": {**mail_worker.status, "enabled": db.get_setting("mail_enabled") == "1",
                 "login": db.get_setting("mail_login")},
    }


# ---------- платежи ----------

def _pay_filter(date_from="", date_to="", bank="", status="", q="", import_id=0):
    where, params = ["1=1"], []
    if date_from:
        where.append("p.pay_date>=?"); params.append(date_from)
    if date_to:
        where.append("p.pay_date<=?"); params.append(date_to)
    if bank:
        where.append("p.bank=?"); params.append(bank)
    if status == "exported":
        where.append("p.exported_at IS NOT NULL")
    elif status == "not_exported":
        where.append("p.exported_at IS NULL AND p.status='matched'")
    elif status:
        where.append("p.status=?"); params.append(status)
    else:
        where.append("p.status<>'ignored'")
    if import_id:
        where.append("p.import_id=?"); params.append(import_id)
    if q:
        q = q.strip()
        sw, sp = db.search_where(q)
        # Сначала находим подходящих абонентов (их десятки тысяч — это быстро), потом их платежи по индексу.
        # Полный перебор платежей по тексту — только для нераспознанных и в пределах выбранного периода.
        # client_id заполнен только у привязанных платежей, поэтому статус здесь не проверяем — так работает индекс
        parts = [f"SELECT id FROM payments WHERE client_id IN (SELECT id FROM clients WHERE {sw})",
                 f"SELECT id FROM payments WHERE status IN ('unmatched','ignored') AND {sw}"]
        sub = [*sp, *sp]
        if q.isdigit():
            parts.append("SELECT id FROM payments WHERE account=?")
            sub.append(q)
        if date_from:
            parts.append(f"SELECT id FROM payments WHERE pay_date BETWEEN ? AND ? AND {sw}")
            sub += [date_from, date_to or "9999-12-31", *sp]
        where.append(f"p.id IN ({' UNION '.join(parts)})")
        params += sub
    return " AND ".join(where), params


PAY_SELECT = """SELECT p.*, c.account AS c_account, c.fio AS c_fio, c.address AS c_address
                FROM payments p LEFT JOIN clients c ON c.id=p.client_id"""


@app.get("/api/payments")
def payments(date_from: str = "", date_to: str = "", bank: str = "", status: str = "", q: str = "",
             import_id: int = 0, limit: int = 100, offset: int = 0, suggest_: int = Query(0, alias="suggest"),
             u=Depends(user)):
    where, params = _pay_filter(date_from, date_to, bank, status, q, import_id)
    rows = db.q(f"{PAY_SELECT} WHERE {where} ORDER BY p.pay_date DESC, p.id DESC LIMIT ? OFFSET ?",
                (*params, min(limit, 1000), offset))
    if suggest_:
        ctx = suggest.Context()
        for r in rows:
            if r["status"] == "unmatched":
                s = suggest.suggest(r, ctx, limit=1)
                r["suggestion"] = s[0] if s else None
    # итог без лишнего соединения с абонентами, если фильтр их не касается (по 850 тыс. платежей это в разы быстрее)
    join = "LEFT JOIN clients c ON c.id=p.client_id" if "c." in where else ""
    tot = db.q1(f"SELECT COUNT(*) n, COALESCE(SUM(p.amount),0) s FROM payments p {join} WHERE {where}", params)
    return {"rows": rows, "count": tot["n"], "sum": tot["s"]}


PAY_COLS = [("pay_date", "Дата", "date"), ("pay_time", "Время", "text"), ("account", "Лицевой счёт", "text"),
            ("fio", "ФИО (из банка)", "text"), ("c_address", "Адрес", "text"), ("amount", "Сумма, ₸", "money"),
            ("bank", "Банк", "text"), ("purpose", "Назначение", "text"), ("status_ru", "Статус", "text")]
STATUS_RU = {"matched": "Привязан", "unmatched": "Не найден абонент", "ignored": "Исключён"}


def xlsx_response(data: bytes, name: str):
    return Response(data, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"})


def _period(date_from, date_to):
    f = lambda d: f"{d[8:10]}.{d[5:7]}.{d[0:4]}" if d else "…"
    return f"Период: {f(date_from)} — {f(date_to)}"


@app.get("/api/payments/export")
def payments_export(date_from: str = "", date_to: str = "", bank: str = "", status: str = "", q: str = "",
                    u=Depends(user)):
    where, params = _pay_filter(date_from, date_to, bank, status, q)
    rows = db.q(f"{PAY_SELECT} WHERE {where} ORDER BY p.pay_date, p.id", params)
    for r in rows:
        r["status_ru"] = STATUS_RU.get(r["status"], r["status"])
    data = services.make_xlsx("Платежи", PAY_COLS, rows, _period(date_from, date_to), ("amount",))
    return xlsx_response(data, f"Платежи {date_from}_{date_to}.xlsx")


@app.post("/api/payments/upload")
async def payments_upload(file: UploadFile = File(...), u=Depends(user)):
    content = await file.read()
    if archive.is_archive(file.filename or ""):
        return _upload_archive(file.filename or "архив.zip", content, u)
    tmp = _save_upload(content, file.filename)
    try:
        if _looks_like_clients(tmp):
            return {"ok": False, "kind": "clients"}
        res = services.import_payments_file(tmp, "manual", file.filename or "file.xlsx", user_name=u["name"])
    finally:
        os.remove(tmp)
    db.audit(u["name"], "Загрузка выписки вручную", f"{file.filename}: {res}")
    if not res["ok"]:
        raise HTTPException(400, res["error"])
    return res


def _upload_archive(name: str, content: bytes, u: dict) -> dict:
    """Архив (.zip/.7z) с выписками: каждый файл внутри загружается как обычная выписка."""
    try:
        files = archive.extract(name, content)
    except archive.ArchiveError as e:
        services.log_import_error("manual", name, "", str(e), user_name=u["name"])
        raise HTTPException(400, str(e))
    if not files:
        raise HTTPException(400, "В архиве нет файлов Excel или PDF")
    tot = {"ok": True, "added": 0, "dup": 0, "unmatched": 0, "sum": 0.0, "total": 0, "files": []}
    banks, ids, errors = [], [], []
    for fname, data in files:
        shown = f"{name} → {fname}"
        tmp = _save_upload(data, fname)
        try:
            res = services.import_payments_file(tmp, "manual", shown, user_name=u["name"])
        finally:
            os.remove(tmp)
        tot["files"].append({"name": fname, **res})
        if not res["ok"]:
            errors.append(f"{fname}: {res['error']}")
            continue
        for k in ("added", "dup", "unmatched", "total"):
            tot[k] += res[k]
        tot["sum"] = round(tot["sum"] + res["sum"], 2)
        banks.append(res["bank"]); ids.append(res["import_id"])
    db.audit(u["name"], "Загрузка архива вручную", f"{name}: {len(files)} файл(ов), добавлено {tot['added']}")
    if not ids:
        raise HTTPException(400, "; ".join(errors))
    tot["bank"] = ", ".join(dict.fromkeys(banks))
    tot["import_id"] = ids[0] if len(ids) == 1 else None
    return tot


def _looks_like_clients(path: str) -> bool:
    """Файл с лицевыми счетами и ФИО, но без даты платежа — это база абонентов, а не выписка."""
    try:
        rows = parser.read_rows(path)
        hi, pm = parser.find_header(rows, parser.PAYMENT_FIELDS, ("amount", "date"))
        _, cm = parser.find_header(rows, parser.CLIENT_FIELDS, ("account", "fio"))
    except Exception:  # noqa: BLE001
        return False
    # реестр Казпочты: даты в строках нет, она одна на весь файл в шапке («на дату: 13.10.2026»)
    has_date = "date" in pm or ("amount" in pm and parser._doc_date(rows, hi))
    return "account" in cm and ("fio" in cm or "address" in cm) and not (has_date and "amount" in pm)


def _save_upload(content: bytes, filename: str | None) -> str:
    fd, tmp = tempfile.mkstemp(suffix=os.path.splitext(filename or "")[1] or ".xlsx")
    with os.fdopen(fd, "wb") as f:
        f.write(content)
    return tmp


class AssignIn(BaseModel):
    client_id: int


@app.post("/api/payments/{pid}/assign")
def payment_assign(pid: int, data: AssignIn, u=Depends(user)):
    c = db.q1("SELECT account, fio FROM clients WHERE id=?", (data.client_id,))
    if not c:
        raise HTTPException(404, "Абонент не найден")
    with db.tx() as conn:
        old = conn.execute("SELECT client_id FROM payments WHERE id=?", (pid,)).fetchone()
        conn.execute("UPDATE payments SET client_id=?, status='matched' WHERE id=?", (data.client_id, pid))
        services.refresh_stats([data.client_id, old["client_id"] if old else None], conn)
    db.audit(u["name"], "Привязка платежа", f"платёж #{pid} → ЛС {c['account']} {c['fio']}")
    return {"ok": True}


@app.get("/api/payments/{pid}/suggest")
def payment_suggest(pid: int, u=Depends(user)):
    p = db.q1("SELECT * FROM payments WHERE id=?", (pid,))
    if not p:
        raise HTTPException(404, "Платёж не найден")
    return suggest.suggest(p)


class BatchAssignIn(BaseModel):
    items: list[dict]


@app.post("/api/payments/assign-batch")
def payment_assign_batch(data: BatchAssignIn, u=Depends(user)):
    """Привязка сразу нескольких платежей по уверенным подсказкам (после подтверждения сотрудником)."""
    done, touched = 0, set()
    with db.tx() as conn:
        for it in data.items:
            pid, cid = int(it["payment_id"]), int(it["client_id"])
            r = conn.execute("SELECT status FROM payments WHERE id=?", (pid,)).fetchone()
            if not r or r["status"] != "unmatched":
                continue
            if not conn.execute("SELECT 1 FROM clients WHERE id=?", (cid,)).fetchone():
                continue
            conn.execute("UPDATE payments SET client_id=?, status='matched' WHERE id=?", (cid, pid))
            touched.add(cid)
            done += 1
        services.refresh_stats(touched, conn)
    db.audit(u["name"], "Привязка по подсказкам", f"{done} платежей")
    return {"assigned": done}


class StatusIn(BaseModel):
    status: str


@app.post("/api/payments/{pid}/status")
def payment_status(pid: int, data: StatusIn, u=Depends(user)):
    if data.status not in ("ignored", "unmatched"):
        raise HTTPException(400, "Недопустимый статус")
    p = db.q1("SELECT pay_date FROM payments WHERE id=?", (pid,))
    _billing_call(billing.check_open, p["pay_date"] if p else "", "Исключение платежа")
    with db.tx() as conn:
        old = conn.execute("SELECT client_id FROM payments WHERE id=?", (pid,)).fetchone()
        conn.execute("UPDATE payments SET status=?, client_id=NULL WHERE id=?", (data.status, pid))
        services.refresh_stats([old["client_id"] if old else None], conn)
    db.audit(u["name"], "Исключение платежа" if data.status == "ignored" else "Возврат платежа", f"#{pid}")
    return {"ok": True}


@app.get("/api/banks")
def banks(u=Depends(user)):
    return [r["bank"] for r in db.q("SELECT DISTINCT bank FROM imports WHERE bank<>'' AND status='ok' ORDER BY bank")]


# ---------- абоненты ----------

SORTS = {"account": "account", "fio": "fio", "debt": "debt DESC", "last_pay": "last_pay DESC", "address": "address"}


def _months_ago_start(n: int) -> str:
    """Первое число месяца n месяцев назад: n=11 → начало 12-месячного окна, включая текущий месяц."""
    d = date.today().replace(day=1)
    y, m = d.year, d.month - n
    while m <= 0:
        y, m = y - 1, m + 12
    return f"{y}-{m:02d}-01"


@app.get("/api/clients")
def clients(q: str = "", sort: str = "account", limit: int = 100, offset: int = 0, u=Depends(user)):
    where, params = "1=1", []
    if q:
        where, params = db.search_where(q)
    # регулярность: в скольких из последних 12 месяцев (включая текущий) были оплаты
    reg = """SELECT client_id, COUNT(DISTINCT substr(pay_date, 1, 7)) m FROM payments
             WHERE status='matched' AND client_id IS NOT NULL AND pay_date >= ? GROUP BY client_id"""
    order = ("pay_months DESC, last_pay DESC, account" if sort == "regular"
             else "pay_months, last_pay, account" if sort == "irregular" else SORTS.get(sort, "account"))
    rows = db.q(f"""SELECT c.*, COALESCE(r.m, 0) pay_months FROM ({services.CLIENTS_SQL}) c
                    LEFT JOIN ({reg}) r ON r.client_id = c.id
                    WHERE {where} ORDER BY {order} LIMIT ? OFFSET ?""",
                (_months_ago_start(11), *params, min(limit, 1000), offset))
    n = db.q1(f"SELECT COUNT(*) n FROM clients WHERE {where}", params)["n"]
    return {"rows": rows, "count": n}


@app.get("/api/clients/export")
def clients_export(q: str = "", u=Depends(user)):
    """Список абонентов: ЛС Чистого Петропавловска и ЛС СевКазЭнерго рядом — для сверки списков."""
    where, params = ("1=1", []) if not q else db.search_where(q)
    rows = db.q(f"""SELECT c.*, s.name street, h.number, h.letter FROM clients c LEFT JOIN houses h ON h.id=c.house_id
                    LEFT JOIN streets s ON s.id=h.street_id WHERE {where.replace('search', 'c.search')}
                    ORDER BY s.name, CAST(h.number AS INTEGER), h.letter, CAST(c.flat AS INTEGER), c.account""", params)
    cols = [("account", "ЛС Чистый Петропавловск", "text"), ("ske_account", "ЛС СевКазЭнерго", "text"),
            ("fio", "ФИО", "text"), ("address", "Адрес", "text"), ("phone", "Телефон", "text"),
            ("residents", "Проживающих", "int"), ("debt", "Долг", "money")]
    data = services.make_xlsx("Абоненты", cols, rows, f"На {date.today():%d.%m.%Y}. Абонентов: {len(rows)}", ("debt",))
    db.audit(u["name"], "Список абонентов в Excel", f"{len(rows)} строк")
    return xlsx_response(data, f"Абоненты {date.today():%Y-%m-%d}.xlsx")


@app.get("/api/clients/{cid}")
def client_card(cid: int, u=Depends(user)):
    c = db.q1(f"SELECT * FROM ({services.CLIENTS_SQL}) WHERE id=?", (cid,))
    if not c:
        raise HTTPException(404, "Абонент не найден")
    c["payments"] = db.q("""SELECT p.*, i.filename AS import_filename, i.source AS import_source
                            FROM payments p LEFT JOIN imports i ON i.id=p.import_id
                            WHERE p.client_id=? AND p.status='matched' ORDER BY p.pay_date DESC, p.id DESC""", (cid,))
    return c


@app.get("/api/payments/{pid}/receipt")
def payment_receipt(pid: int, u=Depends(user)):
    p = db.q1(f"""SELECT p.*, c.account AS c_account, c.fio AS c_fio, c.address AS c_address,
                  i.filename AS import_filename FROM payments p LEFT JOIN clients c ON c.id=p.client_id
                  LEFT JOIN imports i ON i.id=p.import_id WHERE p.id=?""", (pid,))
    if not p:
        raise HTTPException(404, "Платёж не найден")
    data = receipt.make_pdf(p)
    name = f"Квитанция {p['c_account'] or p['account']} от {p['pay_date']}.pdf"
    return Response(data, media_type="application/pdf",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"})


class ClientIn(BaseModel):
    account: str
    fio: str = ""
    address: str = ""
    phone: str = ""
    residents: int | None = None
    tariff: str = ""
    debt_start: float = 0
    debt_date: str | None = None
    note: str = ""
    house_id: int | None = None
    flat: str = ""
    ske_account: str = ""            # лицевой счёт в СевКазЭнерго


def _client_address(data: "ClientIn") -> str:
    if not data.house_id:
        return data.address
    h = db.q1("SELECT s.name street, h.number, h.letter FROM houses h JOIN streets s ON s.id=h.street_id WHERE h.id=?",
              (data.house_id,))
    if not h:
        raise HTTPException(400, "Дом не найден")
    return _address(h["street"], h["number"], h["letter"], data.flat.strip())


@app.post("/api/clients")
def client_create(data: ClientIn, u=Depends(user)):
    acc = data.account.strip()
    if not acc:
        raise HTTPException(400, "Укажите лицевой счёт")
    if db.q1("SELECT 1 FROM clients WHERE account=?", (acc,)):
        raise HTTPException(400, f"Абонент с лицевым счётом {acc} уже есть")
    addr = _client_address(data)
    with db.tx() as c:
        cur = c.execute("""INSERT INTO clients(account,fio,address,phone,residents,tariff,debt_start,debt_date,note,
                           created_at,updated_at,search,house_id,flat,ske_account) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (acc, data.fio, addr, data.phone, data.residents, data.tariff, data.debt_start,
                         data.debt_date or None, data.note, db.now(), db.now(),
                         services.client_search(acc, data.fio, addr, data.phone, data.ske_account.strip()),
                         data.house_id, data.flat.strip(), data.ske_account.strip()))
        new_id = cur.lastrowid
        if data.house_id and data.residents:
            # новый абонент: проживающие считаются с сегодняшнего дня (первый месяц — по дням)
            c.execute("""INSERT INTO residents_history(client_id, change_date, old_value, new_value, comment, user_name,
                         created_at) VALUES(?,?,0,?,'новый абонент',?,?)""",
                      (new_id, date.today().isoformat(), data.residents, u["name"], db.now()))
        services.refresh_stats([new_id], c)
    services.rematch_unmatched()
    db.audit(u["name"], "Новый абонент", f"ЛС {acc} {data.fio}")
    return {"id": new_id}


@app.put("/api/clients/{cid}")
def client_update(cid: int, data: ClientIn, u=Depends(user)):
    acc = data.account.strip()
    other = db.q1("SELECT id FROM clients WHERE account=? AND id<>?", (acc, cid))
    if other:
        raise HTTPException(400, f"Лицевой счёт {acc} уже занят другим абонентом")
    addr = _client_address(data)
    cur = db.q1("SELECT residents FROM clients WHERE id=?", (cid,))
    # при начислениях число проживающих меняется только через историю (с датой), а не здесь
    residents = cur["residents"] if cur and db.q1("SELECT 1 FROM residents_history WHERE client_id=?", (cid,)) \
        else data.residents
    with db.tx() as c:
        c.execute("""UPDATE clients SET account=?, fio=?, address=?, phone=?, residents=?, tariff=?, debt_start=?,
                     debt_date=?, note=?, updated_at=?, search=?, house_id=?, flat=?, ske_account=? WHERE id=?""",
                  (acc, data.fio, addr, data.phone, residents, data.tariff, data.debt_start,
                   data.debt_date or None, data.note, db.now(),
                   services.client_search(acc, data.fio, addr, data.phone, data.ske_account.strip()),
                   data.house_id, data.flat.strip(), data.ske_account.strip(), cid))
        services.refresh_stats([cid], c)
    services.rematch_unmatched()
    db.audit(u["name"], "Изменение абонента", f"ЛС {acc} {data.fio}")
    return {"ok": True}


@app.post("/api/clients/import/preview")
async def clients_import_preview(file: UploadFile = File(...), u=Depends(user)):
    tmp = _save_upload(await file.read(), file.filename)
    token = secrets.token_urlsafe(12)
    UPLOADS[token] = tmp
    try:
        return {"token": token, **parser.preview_clients(tmp)}
    except Exception:
        UPLOADS.pop(token, None)
        os.remove(tmp)
        raise


class ImportIn(BaseModel):
    token: str
    header_row: int
    mapping: dict[str, int]
    debt_date: str | None = None
    update_existing: bool = True


@app.post("/api/clients/import/commit")
def clients_import_commit(data: ImportIn, u=Depends(user)):
    path = UPLOADS.pop(data.token, None)
    if not path or not os.path.exists(path):
        raise HTTPException(400, "Файл устарел, загрузите его заново")
    try:
        rows = parser.parse_clients(path, data.header_row, data.mapping)
        res = services.import_clients(rows, data.debt_date or date.today().isoformat(), data.update_existing)
    finally:
        os.remove(path)
    db.audit(u["name"], "Загрузка базы абонентов", str(res))
    return res


# ---------- должники ----------

def _debtors(min_debt: float, no_pay_days: int, q: str):
    where, params = ["debt > ?"], [min_debt]
    if no_pay_days:
        where.append("(last_pay IS NULL OR last_pay < ?)")
        params.append((date.today() - timedelta(days=no_pay_days)).isoformat())
    if q:
        sw, sp = db.search_where(q)
        where.append(sw)
        params += sp
    return db.q(f"SELECT * FROM ({services.CLIENTS_SQL}) WHERE {' AND '.join(where)} ORDER BY debt DESC", params)


@app.get("/api/debtors")
def debtors(min_debt: float = 0, no_pay_days: int = 0, q: str = "", u=Depends(user)):
    rows = _debtors(min_debt, no_pay_days, q)
    return {"rows": rows[:2000], "count": len(rows), "sum": round(sum(r["debt"] for r in rows), 2)}


@app.get("/api/debtors/export")
def debtors_export(min_debt: float = 0, no_pay_days: int = 0, q: str = "", u=Depends(user)):
    rows = _debtors(min_debt, no_pay_days, q)
    cols = [("account", "ЛС Чистый Петропавловск", "text"), ("ske_account", "ЛС СевКазЭнерго", "text"),
            ("fio", "ФИО", "text"), ("address", "Адрес", "text"),
            ("phone", "Телефон", "text"), ("debt_start", "Долг на дату сверки", "money"),
            ("debt_date", "Дата сверки", "date"), ("paid_after", "Оплачено после", "money"),
            ("debt", "Текущий долг", "money"), ("last_pay", "Последняя оплата", "date")]
    data = services.make_xlsx("Должники", cols, rows, f"На {date.today():%d.%m.%Y}",
                              ("debt_start", "paid_after", "debt"))
    return xlsx_response(data, f"Должники {date.today():%Y-%m-%d}.xlsx")


# ---------- отчёты и выгрузка в 1С / биллинг ----------

@app.get("/api/reports/summary")
def report_summary(date_from: str, date_to: str, u=Depends(user)):
    w = "status<>'ignored' AND pay_date BETWEEN ? AND ?"
    p = (date_from, date_to)
    by_bank = db.q(f"SELECT bank, COUNT(*) n, SUM(amount) s FROM payments WHERE {w} GROUP BY bank ORDER BY s DESC", p)
    # по дням — колонка на КАЖДЫЙ источник за период (Kaspi, Halyk, Казпочта, Aplat, наличные…),
    # чтобы сумма колонок всегда равнялась «Всего»
    banks = [b["bank"] or "Без источника" for b in by_bank]
    days: dict = {}
    for r in db.q(f"""SELECT pay_date d, bank, COUNT(*) n, SUM(amount) s FROM payments WHERE {w}
                      GROUP BY pay_date, bank ORDER BY pay_date""", p):
        d = days.setdefault(r["d"], {"d": r["d"], "n": 0, "s": 0.0, "by": {}})
        d["n"] += r["n"]
        d["s"] = round(d["s"] + r["s"], 2)
        d["by"][r["bank"] or "Без источника"] = round(r["s"], 2)
    by_day = list(days.values())
    for d in by_day:      # прежние поля — для совместимости
        d.update(kaspi=d["by"].get("Kaspi", 0), halyk=d["by"].get("Halyk", 0), bcc=d["by"].get("BCC", 0))
    return {
        "total": db.q1(f"SELECT COUNT(*) n, COALESCE(SUM(amount),0) s FROM payments WHERE {w}", p),
        "by_bank": by_bank,
        "banks": banks,
        "by_day": by_day,
        "unmatched": db.q1(f"SELECT COUNT(*) n, COALESCE(SUM(amount),0) s FROM payments WHERE status='unmatched' "
                           f"AND pay_date BETWEEN ? AND ?", p),
        "no_payment": db.q1(f"SELECT COUNT(*) n FROM clients WHERE id NOT IN (SELECT client_id FROM payments "
                            f"WHERE client_id IS NOT NULL AND {w})", p)["n"],
    }


@app.get("/api/reports/export")
def report_export(kind: str, date_from: str, date_to: str, u=Depends(user)):
    w = "status<>'ignored' AND pay_date BETWEEN ? AND ?"
    p = (date_from, date_to)
    per = _period(date_from, date_to)
    names = {"by_day": "Поступления по дням", "by_bank": "Поступления по банкам", "no_payment": "Не оплатили за период"}
    if kind == "by_day":
        sm = report_summary(date_from, date_to, u)
        rows = [{"d": r["d"], "n": r["n"], "s": r["s"], **{f"b{i}": r["by"].get(b, 0) for i, b in enumerate(sm["banks"])}}
                for r in sm["by_day"]]
        bcols = [(f"b{i}", b, "money") for i, b in enumerate(sm["banks"])]
        cols = [("d", "Дата", "date"), ("n", "Платежей", "int")] + bcols + [("s", "Всего", "money")]
        data = services.make_xlsx("Поступления по дням", cols, rows, per, ("n", *[k for k, _, _ in bcols], "s"))
    elif kind == "by_bank":
        rows = report_summary(date_from, date_to, u)["by_bank"]
        cols = [("bank", "Банк", "text"), ("n", "Платежей", "int"), ("s", "Сумма", "money")]
        data = services.make_xlsx("Поступления по банкам", cols, rows, per, ("n", "s"))
    elif kind == "no_payment":
        rows = db.q(f"SELECT * FROM ({services.CLIENTS_SQL}) WHERE id NOT IN (SELECT client_id FROM payments "
                    f"WHERE client_id IS NOT NULL AND {w}) ORDER BY address, account", p)
        cols = [("account", "Лицевой счёт", "text"), ("fio", "ФИО", "text"), ("address", "Адрес", "text"),
                ("phone", "Телефон", "text"), ("debt", "Текущий долг", "money"), ("last_pay", "Последняя оплата", "date")]
        data = services.make_xlsx("Не оплатили за период", cols, rows, per, ("debt",))
    else:
        raise HTTPException(400, "Неизвестный отчёт")
    return xlsx_response(data, f"{names[kind]} {date_from}_{date_to}.xlsx")


def _why_nothing_to_export(date_from: str, date_to: str, only_new: bool) -> str:
    """Понятное объяснение, почему выгружать нечего."""
    w, p = ["status<>'ignored'"], []
    if date_from:
        w.append("pay_date>=?"); p.append(date_from)
    if date_to:
        w.append("pay_date<=?"); p.append(date_to)
    s = db.q1(f"""SELECT COUNT(*) total,
                         SUM(CASE WHEN status='unmatched' THEN 1 ELSE 0 END) unmatched,
                         SUM(CASE WHEN status='matched' AND exported_at IS NOT NULL THEN 1 ELSE 0 END) exported
                  FROM payments WHERE {' AND '.join(w)}""", p)
    total, unmatched, exported = s["total"] or 0, s["unmatched"] or 0, s["exported"] or 0
    if total == 0:
        return "За выбранный период платежей нет. Выберите другой период."
    if db.q1("SELECT COUNT(*) n FROM clients")["n"] == 0:
        return (f"Выгружать нечего: база абонентов пустая, поэтому все {total} платежей не привязаны к лицевым счетам. "
                "Сначала загрузите базу: «Абоненты» → «Загрузить базу из Excel».")
    parts = []
    if unmatched:
        parts.append(f"{unmatched} — не привязаны к абонентам (разберите их в «Нераспознанных»)")
    if exported and only_new:
        parts.append(f"{exported} — уже были выгружены раньше (снимите галочку «Только ещё не выгруженные», "
                     "если нужно выгрузить повторно)")
    return "Выгружать нечего. Из платежей за период: " + "; ".join(parts) + "." if parts else \
        "Выгружать нечего: нет привязанных к абонентам платежей за период."


@app.get("/api/export/1c")
def export_1c(date_from: str = "", date_to: str = "", only_new: bool = True, fmt: str = "xlsx",
              mark: bool = True, u=Depends(user)):
    """Реестр платежей для загрузки в 1С / биллинг. Формат подстроим под вашу конфигурацию 1С."""
    where, params = ["p.status='matched'"], []
    if date_from:
        where.append("p.pay_date>=?"); params.append(date_from)
    if date_to:
        where.append("p.pay_date<=?"); params.append(date_to)
    if only_new:
        where.append("p.exported_at IS NULL")
    rows = db.q(f"{PAY_SELECT} WHERE {' AND '.join(where)} ORDER BY p.pay_date, p.id", params)
    if not rows:
        raise HTTPException(400, _why_nothing_to_export(date_from, date_to, only_new))
    if mark:
        with db.tx() as c:
            c.executemany("UPDATE payments SET exported_at=? WHERE id=?", [(db.now(), r["id"]) for r in rows])
        db.audit(u["name"], "Выгрузка в 1С", f"{len(rows)} платежей, {sum(r['amount'] for r in rows):.2f} ₸")
    name = f"Реестр для 1С {date.today():%Y-%m-%d}"
    cmap = conducting_map()
    for r in rows:
        c = cmap.get(r["bank"], {})
        r["debet"], r["credit"] = c.get("debet", ""), c.get("credit", "301.1")
    if fmt == "csv":
        buf = io.StringIO()
        w = csv.writer(buf, delimiter=";")
        w.writerow(["Дата", "ЛицевойСчет", "ФИО", "Адрес", "Сумма", "Банк", "Дебет", "Кредит", "Назначение"])
        for r in rows:
            w.writerow([f"{r['pay_date'][8:10]}.{r['pay_date'][5:7]}.{r['pay_date'][:4]}", r["c_account"],
                        r["c_fio"] or r["fio"], r["c_address"] or "", f"{r['amount']:.2f}".replace(".", ","),
                        r["bank"], r["debet"], r["credit"], r["purpose"]])
        return Response(buf.getvalue().encode("cp1251", errors="replace"), media_type="text/csv; charset=windows-1251",
                        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name + '.csv')}"})
    cols = [("pay_date", "Дата", "date"), ("c_account", "Лицевой счёт", "text"), ("c_fio", "ФИО", "text"),
            ("c_address", "Адрес", "text"), ("amount", "Сумма", "money"), ("bank", "Банк", "text"),
            ("debet", "Дебет", "text"), ("credit", "Кредит", "text"), ("purpose", "Назначение", "text")]
    data = services.make_xlsx("Реестр платежей", cols, rows, _period(date_from, date_to), ("amount",))
    return xlsx_response(data, name + ".xlsx")


# ---------- журнал загрузок ----------

@app.get("/api/imports")
def imports(limit: int = 100, u=Depends(user)):
    return db.q("SELECT * FROM imports ORDER BY id DESC LIMIT ?", (min(limit, 500),))


@app.get("/api/sources")
def sources_list(u=Depends(user)):
    """Источники оплат для ручного выбора (если программа не узнала файл)."""
    return [b for b in parser.SOURCES if b not in ("СевКазЭнерго", "Север Телеком")]


class ImportBankIn(BaseModel):
    bank: str


@app.post("/api/imports/{iid}/bank")
def import_set_bank(iid: int, data: ImportBankIn, u=Depends(user)):
    """Указать вручную, откуда файл (Казпочта, Касса24, Aplat…) — у всех его платежей меняется источник."""
    if data.bank not in parser.SOURCES:
        raise HTTPException(400, "Неизвестный источник")
    imp = db.q1("SELECT * FROM imports WHERE id=?", (iid,))
    if not imp:
        raise HTTPException(404, "Загрузка не найдена")
    with db.tx() as c:
        c.execute("UPDATE imports SET bank=? WHERE id=?", (data.bank, iid))
        n = c.execute("UPDATE payments SET bank=? WHERE import_id=?", (data.bank, iid)).rowcount
    db.audit(u["name"], "Указан источник файла", f"{imp['filename']}: {imp['bank']} → {data.bank}")
    return {"ok": True, "payments": n}


@app.get("/api/imports/{iid}/file")
def import_file(iid: int, inline: bool = False, u=Depends(user)):
    path, name = _import_path(iid)
    # inline — открыть в окне (PDF), иначе — скачать
    return FileResponse(path, filename=os.path.basename(name),
                        content_disposition_type="inline" if inline else "attachment")


def _import_path(iid: int) -> tuple[str, str]:
    r = db.q1("SELECT file_path, filename FROM imports WHERE id=?", (iid,))
    if not r or not r["file_path"] or not os.path.exists(r["file_path"]):
        raise HTTPException(404, "Файл не сохранён (так бывает у старых записей журнала)")
    name = r["filename"].split("→")[-1].strip()      # «архив.7z → реестр.XLS» — внутри архива
    return r["file_path"], name


# ---------- сверка с Municipal Service ----------

_COMPARE: dict[str, dict] = {}


@app.post("/api/compare/ms")
async def compare_ms(file: UploadFile = File(...), u=Depends(user)):
    """Сверка долгов с «Отчётом по абонентам контроллера» из Municipal Service (Excel)."""
    tmp = _save_upload(await file.read(), file.filename)
    try:
        res = compare.compare(tmp)
    except compare.CompareError as e:
        raise HTTPException(400, str(e))
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, parser.human_error(e))
    finally:
        os.remove(tmp)
    token = secrets.token_hex(8)
    _COMPARE.clear()
    _COMPARE[token] = res
    db.audit(u["name"], "Сверка с Municipal Service",
             f"{file.filename}: абонентов {res['total']}, совпало {res['same']}, расхождений {len(res['diffs'])}")
    return {**res, "token": token}


@app.get("/api/compare/ms-duplicates")
def compare_ms_dups(u=Depends(user)):
    """Платежи, учтённые дважды: перенесены из Municipal Service и ещё раз пришли реестром банка."""
    d = compare.ms_duplicates()
    return {"count": len(d), "sum": round(sum(x["amount"] for x in d), 2), "items": d[:300]}


@app.post("/api/compare/ms-duplicates/remove")
def compare_ms_dups_remove(u=Depends(admin)):
    path = db.backup(name=f"before_dups_{datetime.now():%Y-%m-%d_%H%M%S}.db")
    res = compare.remove_ms_duplicates()
    db.audit(u["name"], "Убраны двойные платежи (MS + банк)",
             f"{res['removed']} платежей на {res['sum']:.2f} ₸, копия базы: {os.path.basename(path)}")
    return {**res, "backup": os.path.basename(path)}


@app.get("/api/compare/ms/{token}")
def compare_ms_xlsx(token: str, u=Depends(user)):
    res = _COMPARE.get(token)
    if not res:
        raise HTTPException(404, "Сверка устарела — загрузите отчёт ещё раз")
    cols = [("account", "ЛС", "text"), ("fio", "ФИО", "text"), ("address", "Адрес", "text"),
            ("ms_debt", "Долг в Municipal Service", "money"), ("app_debt", "Долг в программе", "money"),
            ("diff", "Разница", "money"), ("reason", "Вероятная причина", "text")]
    data = services.make_xlsx("Сверка с Municipal Service", cols, res["diffs"],
                              f"Отчёт Municipal Service от {res['report_date'] or '?'}. Абонентов {res['total']}, "
                              f"совпало {res['same']}, расхождений {len(res['diffs'])}", ("ms_debt", "app_debt", "diff"))
    return xlsx_response(data, f"Сверка с Municipal Service {date.today():%Y-%m-%d}.xlsx")


# ---------- «Что сделано»: лента работы программы и людей ----------

# действия из журнала, которые в ленте не нужны: дублируют записи о файлах или это служебные мелочи
_FEED_SKIP_ACTIONS = {"Загрузка выписки вручную", "Загрузка архива вручную", "Повторная загрузка файла", "Приём наличных",
                      "Вход в систему", "Изменение настроек", "Список домов", "Квитанции по дому"}


def _bank_group(bank: str) -> str:
    b = (bank or "").strip()
    if b.startswith("Наличные"):
        return "Наличные"
    return b or "Другое"


@app.get("/api/activity")
def activity(date_from: str = "", date_to: str = "", bank: str = "", u=Depends(user)):
    """Что программа получила и внесла (по письмам и файлам) и что сделали люди — по дням."""
    dt = (date_to or date.today().isoformat())[:10]
    df = (date_from or (date.fromisoformat(dt) - timedelta(days=6)).isoformat())[:10]
    after = (date.fromisoformat(dt) + timedelta(days=1)).isoformat()
    imps = db.q("""SELECT i.*, (SELECT COUNT(*) FROM payments p WHERE p.import_id=i.id AND p.status='unmatched') unmatched_now,
                          (SELECT COUNT(*) FROM payments p WHERE p.import_id=i.id AND p.status='matched') matched_now
                   FROM imports i WHERE i.source<>'ms' AND i.bank<>'Municipal Service' AND i.received_at>=? AND i.received_at<?
                   ORDER BY i.received_at DESC, i.id DESC""", (df, after))
    events = []
    for i in imps:
        g = _bank_group(i["bank"])
        if bank and g != bank:
            continue
        cash = i["filename"] == "Приём наличных"
        events.append({
            "ts": i["received_at"], "kind": "cash" if cash else ("mail" if i["source"] == "mail" else "file"),
            "bank": g, "status": i["status"], "import_id": i["id"], "filename": i["filename"],
            "from": i["mail_from"], "user": i["user_name"], "added": i["rows_added"], "dup": i["rows_dup"],
            "sum": i["sum_added"], "matched": i["matched_now"], "unmatched": i["unmatched_now"], "reason": i["error"],
            "has_file": bool(i["file_path"]),
        })
    if u["role"] == "admin" and not bank:
        for a in db.q("SELECT * FROM audit WHERE ts>=? AND ts<? ORDER BY ts DESC, id DESC", (df, after)):
            if a["action"] in _FEED_SKIP_ACTIONS:
                continue
            events.append({"ts": a["ts"], "kind": "action", "user": a["user_name"], "action": a["action"],
                           "details": a["details"]})
    events.sort(key=lambda e: e["ts"], reverse=True)
    days: dict = {}
    for e in events:
        d = days.setdefault(e["ts"][:10], {"date": e["ts"][:10], "events": [], "by_bank": {}, "sum": 0.0, "n": 0})
        d["events"].append(e)
        if e["kind"] in ("mail", "file", "cash") and e["status"] == "ok" and e["added"]:
            d["by_bank"][e["bank"]] = round(d["by_bank"].get(e["bank"], 0) + e["sum"], 2)
            d["sum"] = round(d["sum"] + e["sum"], 2)
            d["n"] += e["added"]
    banks = sorted({_bank_group(r["bank"]) for r in db.q("""SELECT DISTINCT bank FROM imports WHERE source<>'ms' AND bank<>''
                                                             AND bank<>'Municipal Service'""")})
    mail = mail_worker.status
    return {"date_from": df, "date_to": dt, "days": list(days.values()), "banks": banks,
            "mail": {"enabled": db.get_setting("mail_enabled") == "1", "state": mail.get("state"),
                     "last_check": mail.get("last_check"), "error": mail.get("last_error")}}


@app.post("/api/imports/{iid}/reimport")
def import_again(iid: int, u=Depends(user)):
    """Загрузить файл, который раньше пропустили (например, отправителя ещё не было в списке банков)."""
    path, name = _import_path(iid)
    imp = db.q1("SELECT mail_from, mail_subject, status FROM imports WHERE id=?", (iid,))
    bank = mail_worker.sender_bank(imp["mail_from"]) if imp and imp["mail_from"] else None
    res = services.import_payments_file(path, "manual", name, bank or "", imp["mail_from"] or "",
                                        imp["mail_subject"] or "", u["name"])
    if res["ok"] and not res.get("skipped"):
        with db.tx() as c:          # прежняя запись «пропущен» больше не нужна — файл загружен
            c.execute("UPDATE imports SET error=? WHERE id=?", (f"Загружен повторно: запись №{res['import_id']}", iid))
    db.audit(u["name"], "Повторная загрузка файла", f"{name}: {res}")
    if not res["ok"]:
        raise HTTPException(400, res["error"])
    return res


@app.get("/api/imports/{iid}/view")
def import_view(iid: int, u=Depends(user)):
    """Содержимое файла из письма для просмотра в программе: таблица (Excel/CSV) или PDF."""
    path, name = _import_path(iid)
    ext = os.path.splitext(path)[1].lower()
    if ext == ".pdf":
        return {"kind": "pdf", "filename": name}
    try:
        rows = parser.read_rows(path)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, parser.human_error(e))
    out = []
    for r in rows[:1000]:
        cells = ["" if v is None else (v.strftime("%d.%m.%Y %H:%M") if hasattr(v, "strftime") else str(v)) for v in r]
        while cells and cells[-1] == "":
            cells.pop()
        out.append(cells)
    width = max((len(r) for r in out), default=0)
    # пустые колонки (у Halyk их десятки: «Доп. поле № …») не показываем
    keep = [j for j in range(width) if sum(1 for r in out if j < len(r) and r[j].strip()) >= min(2, len(out))]
    return {"kind": "table", "filename": name, "total": len(rows),
            "rows": [[r[j] if j < len(r) else "" for j in keep] for r in out]}


# ---------- настройки и пользователи ----------

SETTING_KEYS = ["mail_enabled", "mail_host", "mail_port", "mail_login", "mail_folder", "mail_interval",
                "mail_only_known_senders", "bank_senders", "mail_blocked", "debt_threshold", "company_name",
                "company_bin", "company_address", "company_phone", "company_iban", "company_bank", "setup_hidden",
                "company_service", "company_director_title", "company_director", "company_accountant",
                "receipt_deadline", "receipt_note1", "receipt_note2", "round_tenge", "archive_passwords",
                "tg_enabled", "tg_chat_id", "tg_username", "update_url", "update_auto"]


@app.get("/api/settings")
def settings_get(u=Depends(admin)):
    s = {k: db.get_setting(k) for k in SETTING_KEYS}
    s["mail_password_set"] = bool(db.get_setting("mail_password"))
    s["tg_token_set"] = bool(db.get_setting("tg_token"))
    s["version"] = VERSION
    s["update"] = {"available": updater.available(), "last_check": db.get_setting("update_last_check"),
                   "error": updater.state["error"], "installing": updater.state["installing"],
                   "installed_app": updater.frozen()}
    s["reports"] = monthly.list_reports()
    return s


@app.post("/api/settings")
def settings_save(data: dict, u=Depends(admin)):
    for k in SETTING_KEYS:
        if k in data:
            db.set_setting(k, str(data[k]))
    if data.get("mail_password"):
        db.set_setting("mail_password", data["mail_password"])
    if data.get("tg_token"):
        db.set_setting("tg_token", data["tg_token"].strip())
    db.audit(u["name"], "Изменение настроек")
    mail_worker.check_now()
    return {"ok": True}


@app.post("/api/settings/test-mail")
def settings_test_mail(data: dict, u=Depends(admin)):
    try:
        msg = mail_worker.test_connection(data.get("mail_host"), data.get("mail_port"), data.get("mail_login"),
                                          data.get("mail_password") or db.get_setting("mail_password"))
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, f"Не удалось подключиться: {e}. Проверьте логин и пароль приложения.")
    return {"message": msg}


@app.get("/api/mail/recent")
def mail_recent(u=Depends(admin)):
    """Последние письма в ящике — чтобы увидеть, с каких адресов банки присылают реестры."""
    if not db.get_setting("mail_login") or not db.get_setting("mail_password"):
        raise HTTPException(400, "Сначала укажите адрес почты и пароль приложения и нажмите «Сохранить»")
    try:
        return mail_worker.recent_messages()
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, f"Не удалось прочитать почту: {e}. Проверьте логин и пароль приложения.")


class BlockIn(BaseModel):
    addr: str


@app.post("/api/mail/block")
def mail_block(data: BlockIn, u=Depends(user)):
    """Игнорировать письма с адреса: больше не появятся в журнале, прежние записи «пропущен» убираются."""
    addr = data.addr.strip().lower()
    if "@" not in addr and "." not in addr:
        raise HTTPException(400, "Укажите адрес почты")
    if mail_worker.sender_bank(addr) and db.get_setting("mail_only_known_senders") == "1":
        raise HTTPException(400, f"Адрес {addr} есть в списке банков — сначала уберите его оттуда в «Настройках»")
    cur = [x for x in (db.get_setting("mail_blocked") or "").splitlines() if x.strip()]
    if addr not in [x.strip().lower() for x in cur]:
        db.set_setting("mail_blocked", "\n".join(cur + [addr]))
    with db.tx() as c:
        n = c.execute("""DELETE FROM imports WHERE status='skip' AND lower(mail_from)=?
                         AND NOT EXISTS (SELECT 1 FROM payments p WHERE p.import_id=imports.id)""", (addr,)).rowcount
    db.audit(u["name"], "Игнорировать адрес почты", f"{addr}, убрано записей журнала: {n}")
    return {"ok": True, "removed": n}


@app.post("/api/mail/check-now")
def mail_check_now(u=Depends(user)):
    mail_worker.check_now()
    return {"ok": True}


@app.get("/api/users")
def users_list(u=Depends(admin)):
    return db.q("SELECT id, login, name, role, active FROM users ORDER BY id")


class UserIn(BaseModel):
    login: str
    name: str
    role: str = "operator"
    active: bool = True
    password: str = ""


@app.post("/api/users")
def users_create(data: UserIn, u=Depends(admin)):
    login_ = data.login.strip().lower()
    if not login_ or len(data.password) < 6:
        raise HTTPException(400, "Укажите логин и пароль (не короче 6 символов)")
    if db.q1("SELECT 1 FROM users WHERE login=?", (login_,)):
        raise HTTPException(400, "Такой логин уже есть")
    with db.tx() as c:
        c.execute("INSERT INTO users(login,name,pass_hash,role,active,must_change) VALUES(?,?,?,?,?,1)",
                  (login_, data.name, db.hash_password(data.password), data.role, int(data.active)))
    db.audit(u["name"], "Новый пользователь", login_)
    return {"ok": True}


@app.put("/api/users/{uid}")
def users_update(uid: int, data: UserIn, u=Depends(admin)):
    if uid == u["id"] and (data.role != "admin" or not data.active):
        raise HTTPException(400, "Нельзя снять права администратора или отключить самого себя")
    with db.tx() as c:
        c.execute("UPDATE users SET name=?, role=?, active=? WHERE id=?", (data.name, data.role, int(data.active), uid))
        if data.password:
            if len(data.password) < 6:
                raise HTTPException(400, "Пароль не короче 6 символов")
            c.execute("UPDATE users SET pass_hash=?, must_change=1 WHERE id=?", (db.hash_password(data.password), uid))
    if not data.active:
        for sid in [s for s, i in SESSIONS.items() if i == uid]:
            SESSIONS.pop(sid, None)
    db.audit(u["name"], "Изменение пользователя", data.login)
    return {"ok": True}


# ---------- Telegram, обновления, отчёты о работе ----------

@app.post("/api/telegram/find-chat")
def telegram_find_chat(data: dict, u=Depends(admin)):
    token = (data.get("tg_token") or db.get_setting("tg_token")).strip()
    username = (data.get("tg_username") or db.get_setting("tg_username")).strip()
    try:
        chat_id = notify.find_chat(token, username)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, str(e))
    if data.get("tg_token"):
        db.set_setting("tg_token", token)
    db.set_setting("tg_chat_id", chat_id)
    db.set_setting("tg_username", username.lstrip("@"))
    return {"chat_id": chat_id}


@app.post("/api/telegram/test")
def telegram_test(u=Depends(admin)):
    if not db.get_setting("tg_token"):
        raise HTTPException(400, "Вставьте токен бота и нажмите «Сохранить».")
    if not db.get_setting("tg_chat_id"):
        raise HTTPException(400, "Не заполнен Chat ID. Откройте своего бота в Telegram, нажмите «Старт», "
                                 "затем здесь нажмите «1. Найти chat ID».")
    if not notify.send(f"🔔 Проверка связи. Уведомления о работе программы будут приходить сюда.\n"
                       f"Версия {VERSION}, отправил: {u['name']}.", force=True):
        raise HTTPException(400, "Не удалось отправить. Проверьте токен бота, chat_id и интернет на сервере.")
    return {"ok": True}


@app.post("/api/update/check")
def update_check(u=Depends(admin)):
    if not db.get_setting("update_url"):
        raise HTTPException(400, "Не указан адрес обновлений")
    try:
        info = updater.check()
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, str(e))
    return {"available": info, "version": VERSION}


@app.post("/api/update/install")
def update_install(u=Depends(admin)):
    try:
        updater.install(u["name"])
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, str(e))
    return {"ok": True}


@app.post("/api/reports/monthly")
def monthly_generate(data: dict, u=Depends(admin)):
    ym = str(data.get("month") or "")[:7]
    if len(ym) != 7:
        raise HTTPException(400, "Укажите месяц")
    name, pdf = monthly.generate(ym)
    if data.get("send"):
        notify.send_file(name, pdf, f"📊 Отчёт о работе программы за {monthly.month_title(ym)}")
    return {"name": name}


@app.get("/api/reports/monthly/{name}")
def monthly_download(name: str, u=Depends(admin)):
    if name not in monthly.list_reports():
        raise HTTPException(404, "Отчёт не найден")
    return FileResponse(os.path.join(monthly.REPORTS_DIR, name), filename=name, media_type="application/pdf")


# ---------- копия базы на флешку / в сетевую папку ----------

@app.get("/api/backup/status")
def backup_status(u=Depends(admin)):
    local = sorted(f for f in os.listdir(db.BACKUP_DIR) if f.startswith("base_")) if os.path.isdir(db.BACKUP_DIR) else []
    return {"local_dir": db.BACKUP_DIR, "local_count": len(local), "local_last": local[-1][5:15] if local else "",
            "extra_dir": db.get_setting("backup_extra_dir"), "extra_last": db.get_setting("backup_extra_last"),
            "extra_error": db.get_setting("backup_extra_error"), "drives": background.drives()}


def _backup_files() -> list[dict]:
    if not os.path.isdir(db.BACKUP_DIR):
        return []
    kinds = {"base_": "ежедневная", "before_wipe_": "перед очисткой базы", "before_update_": "перед обновлением",
             "before_restore_": "перед восстановлением"}
    out = []
    for f in os.listdir(db.BACKUP_DIR):
        kind = next((v for k, v in kinds.items() if f.startswith(k)), None)
        if not kind or not f.endswith(".db"):
            continue
        st = os.stat(os.path.join(db.BACKUP_DIR, f))
        out.append({"name": f, "kind": kind, "size_mb": round(st.st_size / 1e6, 1),
                    "time": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M:%S")})
    return sorted(out, key=lambda x: x["time"], reverse=True)


@app.get("/api/backup/files")
def backup_files(u=Depends(admin)):
    return _backup_files()


@app.post("/api/backup/now")
def backup_now(u=Depends(admin)):
    path = db.backup()
    db.audit(u["name"], "Резервная копия вручную", os.path.basename(path))
    return {"name": os.path.basename(path)}


@app.get("/api/backup/download/{name}")
def backup_download(name: str, u=Depends(admin)):
    if name not in {f["name"] for f in _backup_files()}:          # только файлы из папки копий
        raise HTTPException(404, "Копия не найдена")
    db.audit(u["name"], "Скачана копия базы", name)
    return FileResponse(os.path.join(db.BACKUP_DIR, name), media_type="application/octet-stream",
                        filename=f"Платежи — копия базы {name.replace('.db', '')}.db")


class RestoreIn(BaseModel):
    name: str
    confirm: str


@app.post("/api/backup/restore")
def backup_restore(data: RestoreIn, u=Depends(admin)):
    """Возврат базы к копии. Текущая база перед этим сохраняется — восстановление можно отменить."""
    if data.confirm.strip().upper() != "ВОССТАНОВИТЬ":
        raise HTTPException(400, "Для подтверждения введите слово ВОССТАНОВИТЬ")
    if data.name not in {f["name"] for f in _backup_files()}:
        raise HTTPException(404, "Копия не найдена")
    import sqlite3
    safety = db.backup(name=f"before_restore_{datetime.now():%Y-%m-%d_%H%M%S}.db")
    src = sqlite3.connect(os.path.join(db.BACKUP_DIR, data.name))
    try:
        with db._lock:
            dst = db._connect()
            try:
                src.backup(dst)
            finally:
                dst.close()
    finally:
        src.close()
    db.init()                     # если копия старой версии — дополнит её до текущей
    services.refresh_stats()
    SESSIONS.clear()              # в копии могли быть другие пароли — всем войти заново
    db.audit(u["name"], "Восстановление базы из копии", f"{data.name}; прежняя база сохранена: {os.path.basename(safety)}")
    return {"ok": True, "safety": os.path.basename(safety)}


@app.get("/api/setup-status")
def setup_status(u=Depends(admin)):
    """«Первые шаги» на главной: что ещё не настроено."""
    admin_row = db.q1("SELECT pass_hash FROM users WHERE login='admin'")
    steps = [
        ("password", "Сменить стандартный пароль администратора",
         not (admin_row and db.check_password("admin", admin_row["pass_hash"])), "password"),
        ("mail", "Подключить почту, куда банки присылают выписки",
         db.get_setting("mail_enabled") == "1" and bool(db.get_setting("mail_login")), "#/settings"),
        ("clients", "Загрузить базу абонентов", db.q1("SELECT COUNT(*) n FROM clients")["n"] > 0, "#/clients"),
        ("company", "Заполнить реквизиты компании для квитанций", bool(db.get_setting("company_bin")), "#/settings"),
        ("users", "Добавить сотрудников со своими логинами", db.q1("SELECT COUNT(*) n FROM users")["n"] > 1, "#/settings"),
        ("backup", "Настроить вторую копию базы на флешку или в сеть", bool(db.get_setting("backup_extra_dir")),
         "#/settings"),
        ("telegram", "Включить уведомления разработчику в Telegram", notify.enabled(), "#/settings"),
    ]
    return {"hidden": db.get_setting("setup_hidden") == "1",
            "steps": [{"key": k, "title": t, "done": bool(d), "link": l} for k, t, d, l in steps]}


@app.post("/api/backup/external")
def backup_external(data: dict, u=Depends(admin)):
    if "dir" in data:
        db.set_setting("backup_extra_dir", str(data["dir"]).strip())
    if not db.get_setting("backup_extra_dir"):
        db.audit(u["name"], "Копия на внешний носитель выключена")
        return {"path": ""}
    try:
        path = background.copy_external(fresh=True)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, str(e))
    db.audit(u["name"], "Копия базы на внешний носитель", path)
    return {"path": path}


# ---------- сверка с банком ----------

@app.get("/api/reconcile")
def reconcile_report(date_from: str, date_to: str, u=Depends(user)):
    return reconcile.report(date_from, date_to)


@app.post("/api/reconcile/settings")
def reconcile_settings(data: dict, u=Depends(admin)):
    cfg = {b: {"commission": float(data.get(b, {}).get("commission") or 0),
               "shift": int(data.get(b, {}).get("shift") or 0)} for b in reconcile.BANKS}
    db.set_setting("reconcile_cfg", json.dumps(cfg))
    return cfg


class TransferIn(BaseModel):
    pay_date: str
    bank: str
    amount: float
    note: str = ""


@app.post("/api/transfers")
def transfer_add(data: TransferIn, u=Depends(user)):
    if data.amount <= 0 or data.bank not in reconcile.BANKS:
        raise HTTPException(400, "Укажите банк и сумму больше нуля")
    with db.tx() as c:
        c.execute("""INSERT INTO bank_transfers(pay_date, bank, amount, note, source, created_at, user_name)
                     VALUES(?,?,?,?,?,?,?)""", (data.pay_date, data.bank, data.amount, data.note, "manual",
                                                db.now(), u["name"]))
    db.audit(u["name"], "Поступление на счёт", f"{data.pay_date} {data.bank} {data.amount:.2f}")
    return {"ok": True}


@app.delete("/api/transfers/{tid}")
def transfer_delete(tid: int, u=Depends(user)):
    t = db.q1("SELECT * FROM bank_transfers WHERE id=?", (tid,))
    with db.tx() as c:
        c.execute("DELETE FROM bank_transfers WHERE id=?", (tid,))
    if t:
        db.audit(u["name"], "Удалено поступление на счёт", f"{t['pay_date']} {t['bank']} {t['amount']:.2f}")
    return {"ok": True}


@app.post("/api/transfers/import")
async def transfers_import(file: UploadFile = File(...), u=Depends(user)):
    tmp = _save_upload(await file.read(), file.filename)
    try:
        res = reconcile.import_statement(tmp, u["name"])
    finally:
        os.remove(tmp)
    db.audit(u["name"], "Загрузка выписки по счёту", f"{file.filename}: {res}")
    return res


# ================= биллинг: дома, начисления, перерасчёты, проживающие =================

def _billing_call(fn, *a, **k):
    try:
        return fn(*a, **k)
    except billing.BillingError as e:
        raise HTTPException(400, str(e))


@app.get("/api/controllers")
def controllers_list(u=Depends(user)):
    return db.q("""SELECT c.*, (SELECT COUNT(*) FROM houses h WHERE h.controller_id=c.id) houses
                   FROM controllers c ORDER BY active DESC, name""")


@app.get("/api/houses")
def houses_list(q: str = "", controller_id: int = 0, u=Depends(user)):
    where, params = ["1=1"], []
    if controller_id:
        where.append("h.controller_id=?"); params.append(controller_id)
    if q:
        for t in db.norm_words(q).split():
            if t.isdigit():      # номер дома — точно: «3» не должно находить 30–39
                where.append("h.number=?"); params.append(t)
            else:
                where.append("(lower(s.name) LIKE ? OR lower(h.number || h.letter)=?)"); params += [f"%{t}%", t]
    return db.q(f"""SELECT h.*, s.name street, ct.short controller,
                    COUNT(c.id) clients, COALESCE(SUM(c.residents),0) residents, COALESCE(SUM(c.debt),0) debt,
                    SUM(CASE WHEN c.debt > 0 THEN 1 ELSE 0 END) debtors
                    FROM houses h JOIN streets s ON s.id=h.street_id LEFT JOIN controllers ct ON ct.id=h.controller_id
                    LEFT JOIN clients c ON c.house_id=h.id
                    WHERE {' AND '.join(where)} GROUP BY h.id
                    ORDER BY s.name, CAST(h.number AS INTEGER), h.letter""", params)


@app.get("/api/houses/export")
def houses_export(ids: str = "", q: str = "", controller_id: int = 0, fmt: str = "xlsx", u=Depends(user)):
    """Список домов для печати / отправки: отмеченные галочками или все по фильтру."""
    rows = houses_list(q, controller_id, u)
    sel = {int(x) for x in ids.split(",") if x.strip().isdigit()}
    if sel:
        rows = [h for h in rows if h["id"] in sel]
    if not rows:
        raise HTTPException(400, "Нет домов для списка")
    for i, h in enumerate(rows, 1):
        h["n"] = i
        h["title"] = billing.house_title(h)
        h["kind"] = ", ".join(x for x in ("евроконтейнер" if h["evro"] else "", "общежитие" if h.get("hostel") else "",
                                          "закрыт" if h["closed"] else "") if x)
    ctrl = db.q1("SELECT name FROM controllers WHERE id=?", (controller_id,)) if controller_id else None
    sub = (f"{db.get_setting('company_name')}. На {date.today():%d.%m.%Y}. Домов: {len(rows)}"
           + (f", контролёр: {ctrl['name']}" if ctrl else ""))
    total = (f"Итого домов: {len(rows)}, абонентов: {sum(h['clients'] for h in rows)}, "
             f"проживающих: {sum(h['residents'] for h in rows)}")
    db.audit(u["name"], "Список домов", f"{len(rows)} домов, {fmt}")
    name = f"Список домов {date.today():%Y-%m-%d}"
    if fmt == "pdf":
        cols = [("n", "№", 10), ("title", "Адрес дома", 66), ("controller", "Контролёр", 36),
                ("clients", "Абонентов", 24), ("residents", "Прожив.", 19), ("kind", "Отметки", 30)]
        pdf = receipt.make_table_pdf("Список обслуживаемых домов", sub, cols, rows, total)
        return Response(pdf, media_type="application/pdf",
                        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name + '.pdf')}"})
    cols = [("n", "№", "int"), ("title", "Адрес дома", "text"), ("controller", "Контролёр", "text"),
            ("clients", "Абонентов", "int"), ("residents", "Проживающих", "int"), ("kind", "Отметки", "text")]
    data = services.make_xlsx("Список обслуживаемых домов", cols, rows, sub, ("clients", "residents"))
    return xlsx_response(data, name + ".xlsx")


@app.get("/api/houses/{hid}")
def house_card(hid: int, u=Depends(user)):
    h = db.q1("""SELECT h.*, s.name street, ct.name controller FROM houses h JOIN streets s ON s.id=h.street_id
                 LEFT JOIN controllers ct ON ct.id=h.controller_id WHERE h.id=?""", (hid,))
    if not h:
        raise HTTPException(404, "Дом не найден")
    h["title"] = billing.house_title(h)
    h["clients"] = db.q("""SELECT id, account, fio, flat, residents, debt, last_pay, phone FROM clients WHERE house_id=?
                           ORDER BY CAST(flat AS INTEGER), flat, account""", (hid,))
    return h


@app.get("/api/houses/{hid}/receipts")
def house_receipts(hid: int, month: str, ids: str = "", u=Depends(user)):
    ym = _billing_call(billing.parse_month, month)
    sel = [int(x) for x in ids.split(",") if x.strip().isdigit()]
    rows = billing.month_rows(ym, house_id=hid, client_ids=sel or None)
    if not rows:
        raise HTTPException(400, "В доме нет абонентов")
    h = house_card(hid, u)
    pdf = receipt.make_monthly_pdf(rows, ym)
    db.audit(u["name"], "Квитанции по дому", f"{h['title']}, {billing.month_title(ym)}: {len(rows)} шт.")
    name = f"Квитанции {h['title']} {ym}.pdf"
    return Response(pdf, media_type="application/pdf",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"})


@app.get("/api/clients/{cid}/receipt")
def client_month_receipt(cid: int, month: str, u=Depends(user)):
    ym = _billing_call(billing.parse_month, month)
    rows = billing.month_rows(ym, client_ids=[cid])
    if not rows:
        raise HTTPException(404, "Абонент не найден")
    pdf = receipt.make_monthly_pdf(rows, ym)
    name = f"Квитанция {rows[0]['account']} {ym}.pdf"
    return Response(pdf, media_type="application/pdf",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"})


class HouseRecalcIn(BaseModel):
    month: str
    client_ids: list[int] | None = None
    comment: str = ""


@app.post("/api/houses/{hid}/recalc")
def house_recalc(hid: int, data: HouseRecalcIn, u=Depends(user)):
    ym = _billing_call(billing.parse_month, data.month)
    return _billing_call(billing.house_recalc, hid, ym, data.client_ids, data.comment, u["name"])


@app.post("/api/billing/undo/{batch}")
def billing_undo(batch: str, u=Depends(admin)):
    return {"deleted": _billing_call(billing.undo_batch, batch, u["name"])}


@app.get("/api/billing/status")
def billing_status(u=Depends(user)):
    return {"months": billing.month_status(), "next": billing.next_month_to_charge(),
            "tariffs": billing.tariffs()[::-1][:12], "closed_until": billing.closed_until()}


class MonthIn(BaseModel):
    month: str


@app.post("/api/billing/preview")
def billing_preview(data: MonthIn, u=Depends(admin)):
    ym = _billing_call(billing.parse_month, data.month)
    return _billing_call(billing.run_month, ym, u["name"], preview=True)


@app.post("/api/billing/run")
def billing_run(data: MonthIn, u=Depends(admin)):
    ym = _billing_call(billing.parse_month, data.month)
    db.backup(name=f"before_charge_{ym}_{datetime.now():%Y-%m-%d_%H%M%S}.db")
    return _billing_call(billing.run_month, ym, u["name"])


@app.post("/api/billing/cancel")
def billing_cancel(data: MonthIn, u=Depends(admin)):
    ym = _billing_call(billing.parse_month, data.month)
    return {"deleted": _billing_call(billing.cancel_month, ym, u["name"])}


class TariffIn(BaseModel):
    date_from: str
    t0: float
    t1: float


@app.post("/api/tariffs")
def tariff_add(data: TariffIn, u=Depends(admin)):
    if data.t0 <= 0 or data.t1 <= 0:
        raise HTTPException(400, "Тариф должен быть больше нуля")
    with db.tx() as c:
        c.execute("INSERT INTO tariffs(date_from, t0, t1) VALUES(?,?,?)", (data.date_from[:10], data.t0, data.t1))
    db.audit(u["name"], "Новый тариф", f"с {data.date_from}: {data.t0} / {data.t1}")
    return {"ok": True}


@app.delete("/api/tariffs/{tid}")
def tariff_delete(tid: int, u=Depends(admin)):
    t = db.q1("SELECT * FROM tariffs WHERE id=?", (tid,))
    if t and db.q1("SELECT 1 FROM charges WHERE kind='charge' AND op_date>=? LIMIT 1", (t["date_from"],)):
        raise HTTPException(400, "По этому тарифу уже были начисления — удалить нельзя. Добавьте новый тариф с нужной даты.")
    with db.tx() as c:
        c.execute("DELETE FROM tariffs WHERE id=?", (tid,))
    return {"ok": True}


class ResidentsIn(BaseModel):
    value: int
    date: str
    comment: str = ""
    auto_recalc: bool = True


@app.get("/api/clients/{cid}/residents")
def residents_history(cid: int, u=Depends(user)):
    return db.q("SELECT * FROM residents_history WHERE client_id=? ORDER BY change_date DESC, id DESC", (cid,))


@app.post("/api/clients/{cid}/residents")
def residents_change(cid: int, data: ResidentsIn, u=Depends(user)):
    return _billing_call(billing.change_residents, cid, data.value, data.date[:10], data.comment, u["name"],
                         data.auto_recalc)


class RecalcIn(BaseModel):
    month: str
    amount: float
    comment: str = ""


@app.post("/api/clients/{cid}/recalc")
def client_recalc(cid: int, data: RecalcIn, u=Depends(user)):
    if not data.amount:
        raise HTTPException(400, "Укажите сумму перерасчёта")
    ym = _billing_call(billing.parse_month, data.month)
    billing.add_recalc(cid, ym, data.amount, data.comment or "Перерасчёт", u["name"])
    db.audit(u["name"], "Перерасчёт", f"абонент #{cid}, {billing.month_title(ym)}: {data.amount:.2f}")
    return {"ok": True}


@app.get("/api/clients/{cid}/charges")
def client_charges(cid: int, limit: int = 60, u=Depends(user)):
    return db.q("""SELECT * FROM charges WHERE client_id=? ORDER BY op_date DESC, id DESC LIMIT ?""", (cid, limit))


@app.get("/api/clients/{cid}/statement")
def client_statement(cid: int, date_from: str, date_to: str = "", fmt: str = "json", u=Depends(user)):
    st = _billing_call(billing.statement, cid, date_from[:10], (date_to or date.today().isoformat())[:10])
    if fmt == "json":
        return st
    name = f"Выписка ЛС {st['client']['account']} {st['date_from']}_{st['date_to']}"
    if fmt == "pdf":
        return Response(receipt.make_statement_pdf(st), media_type="application/pdf",
                        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name + '.pdf')}"})
    rows = []
    for m in st["months"]:
        for o in m["rows"]:
            rows.append({"month": m["title"], "date": o["date"],
                         "charged": o["amount"] if o["type"] == "charge" else None,
                         "recalc": o["amount"] if o["type"] == "recalc" else None,
                         "paid": o["amount"] if o["type"] == "payment" else None, "comment": o["comment"] or ""})
    cols = [("month", "Месяц", "text"), ("date", "Дата", "date"), ("charged", "Начислено", "money"),
            ("recalc", "Перерасчёт", "money"), ("paid", "Оплачено", "money"), ("comment", "Комментарий", "text")]
    c = st["client"]
    data = services.make_xlsx("Выписка лицевого счёта", cols, rows,
                              f"ЛС {c['account']} {c['fio']}, {c['address']}. Долг на {st['date_from']}: "
                              f"{st['opening']:.2f}; на {st['date_to']}: {st['closing']:.2f}",
                              ("charged", "recalc", "paid"))
    return xlsx_response(data, name + ".xlsx")


class CashIn(BaseModel):
    client_id: int
    amount: float
    pay_date: str
    channel: str = "office"      # office | controller
    doc_no: str = ""
    comment: str = ""


CASH_LABELS = {"office": "Наличные (касса офиса)", "controller": "Наличные (контролёр)"}


@app.post("/api/payments/cash")
def payment_cash(data: CashIn, u=Depends(user)):
    """Приём оплаты наличными в офисе или через контролёра."""
    if data.amount <= 0:
        raise HTTPException(400, "Сумма должна быть больше нуля")
    cl = db.q1("SELECT id, account, fio FROM clients WHERE id=?", (data.client_id,))
    if not cl:
        raise HTTPException(404, "Абонент не найден")
    _billing_call(billing.check_open, data.pay_date[:10], "Приём оплаты")
    bank = CASH_LABELS.get(data.channel, "Наличные")
    purpose = " ".join(x for x in (f"№{data.doc_no}" if data.doc_no else "", data.comment) if x)
    with db.tx() as c:
        imp = c.execute("""INSERT INTO imports(source, filename, bank, received_at, rows_total, rows_added, sum_added,
                           status, user_name) VALUES('manual','Приём наличных',?,?,1,1,?,'ok',?)""",
                        (bank, db.now(), data.amount, u["name"])).lastrowid
        c.execute("""INSERT INTO payments(account, fio, pay_date, pay_time, amount, bank, purpose, client_id, status,
                     import_id, row_hash, created_at, search) VALUES(?,?,?,?,?,?,?,?,'matched',?,?,?,?)""",
                  (cl["account"], cl["fio"], data.pay_date[:10], datetime.now().strftime("%H:%M"), data.amount, bank,
                   purpose, cl["id"], imp, f"cash:{secrets.token_hex(8)}", db.now(),
                   services.payment_search(cl["account"], cl["fio"], purpose)))
        services.refresh_stats([cl["id"]], c)
    db.audit(u["name"], "Приём наличных", f"ЛС {cl['account']}: {data.amount:.2f} ({bank})")
    return {"ok": True}


@app.get("/api/reports/controller")
def report_controller(month: str, controller_id: int = 0, house_ids: str = "", fmt: str = "json", u=Depends(user)):
    """Отчёт по абонентам контролёра за месяц, по домам (как HousesReport в Municipal Service).
    house_ids — только эти дома (через запятую), иначе все дома контролёра."""
    ym = _billing_call(billing.parse_month, month)
    hids = [int(x) for x in house_ids.split(",") if x.strip().isdigit()]
    if hids and not controller_id:
        # отчёт по одному дому — в шапке его контролёр
        r = db.q1("SELECT controller_id FROM houses WHERE id=?", (hids[0],))
        controller_id = (r["controller_id"] if r else 0) or 0
    ctrl = db.q1("SELECT * FROM controllers WHERE id=?", (controller_id,)) if controller_id else None
    if hids:
        rows = [r for h in hids for r in billing.month_rows(ym, house_id=h, to_now=True)]
    else:
        rows = billing.month_rows(ym, controller_id=controller_id or None, to_now=True)
    houses: dict = {}
    for r in rows:
        key = r["house_id"] or 0
        h = houses.setdefault(key, {"house_id": key, "title": billing.house_title(r) or "Без дома", "rows": [],
                                    "tot": {k: 0.0 for k in ("charged", "recalc", "paid", "opening", "closing")}})
        h["rows"].append(r)
        for k in h["tot"]:
            h["tot"][k] = round(h["tot"][k] + r[k], 2)
    if fmt == "json":
        return {"month": ym, "title": billing.month_title(ym), "controller": ctrl["name"] if ctrl else "все",
                "houses": list(houses.values())}
    if not houses:
        raise HTTPException(404, "Нет абонентов для отчёта — проверьте контролёра и дом")
    # у каждого дома в шапке — его контролёр (отмеченные дома могут быть у разных)
    for h in houses.values():
        r = db.q1("""SELECT ct.name FROM houses hh JOIN controllers ct ON ct.id=hh.controller_id
                     WHERE hh.id=?""", (h["house_id"],))
        h["controller"] = r["name"] if r else ""
    one = len(houses) == 1 and next(iter(houses.values()))["title"]
    fname = f"Отчёт контролёра {ym}" + (f" — {one}" if one else "")
    fname = re.sub(r'[\\/:*?"<>|]', " ", fname)
    if fmt == "pdf":
        data = receipt.make_controller_pdf(list(houses.values()), ctrl["name"] if ctrl else "все", ym)
        return Response(data, media_type="application/pdf",
                        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(fname + '.pdf')}"})
    out = []
    for h in houses.values():
        out.append({"account": h["title"]})
        out += [{"account": r["account"], "fio": r["fio"], "flat": r["flat"], "residents": r["res_charged"] or r["residents"],
                 "charged": r["charged"], "recalc": r["recalc"], "paid": r["paid"], "opening": r["opening"],
                 "closing": r["closing"]} for r in h["rows"]]
        out.append({"account": "Итого по дому", **h["tot"]})
    cols = [("account", "Код абонента", "text"), ("fio", "ФИО", "text"), ("flat", "Кв-ра", "text"),
            ("residents", "Прож.", "int"), ("charged", "Начислено", "money"), ("recalc", "Перерасчёт", "money"),
            ("paid", "Оплачено", "money"), ("opening", "Дебет на начало", "money"), ("closing", "Дебет текущий", "money")]
    data = services.make_xlsx(f"Отчёт по абонентам. Контролёр: {ctrl['name'] if ctrl else 'все'}", cols, out,
                              f"С 1-го числа: {billing.month_title(ym)} — по {date.today():%d.%m.%Y}")
    return xlsx_response(data, fname + ".xlsx")


# ---------- справочники: улицы, дома, контролёры, проводки ----------

class StreetIn(BaseModel):
    name: str


@app.get("/api/streets")
def streets_list(u=Depends(user)):
    return db.q("""SELECT s.*, (SELECT COUNT(*) FROM houses h WHERE h.street_id=s.id) houses
                   FROM streets s ORDER BY s.name""")


@app.post("/api/streets")
def street_add(data: StreetIn, u=Depends(admin)):
    name = data.name.strip()
    if not name:
        raise HTTPException(400, "Укажите название улицы")
    if db.q1("SELECT 1 FROM streets WHERE lower(name)=lower(?)", (name,)):
        raise HTTPException(400, "Такая улица уже есть")
    with db.tx() as c:
        sid = c.execute("INSERT INTO streets(name) VALUES(?)", (name,)).lastrowid
    db.audit(u["name"], "Новая улица", name)
    return {"id": sid}


@app.put("/api/streets/{sid}")
def street_edit(sid: int, data: StreetIn, u=Depends(admin)):
    name = data.name.strip()
    if not name:
        raise HTTPException(400, "Укажите название улицы")
    with db.tx() as c:
        c.execute("UPDATE streets SET name=? WHERE id=?", (name, sid))
        ids = [r[0] for r in c.execute("""SELECT c.id FROM clients c JOIN houses h ON h.id=c.house_id
                                          WHERE h.street_id=?""", (sid,))]
    _rebuild_addresses(ids)
    db.audit(u["name"], "Переименование улицы", name)
    return {"ok": True, "clients": len(ids)}


class HouseIn(BaseModel):
    street_id: int
    number: str
    letter: str = ""
    controller_id: int | None = None
    evro: bool = False
    closed: bool = False
    hostel: bool = False
    note: str = ""


def _house_check(data: HouseIn, hid: int = 0):
    if not data.number.strip():
        raise HTTPException(400, "Укажите номер дома")
    if not db.q1("SELECT 1 FROM streets WHERE id=?", (data.street_id,)):
        raise HTTPException(400, "Выберите улицу")
    if db.q1("SELECT 1 FROM houses WHERE street_id=? AND number=? AND letter=? AND id<>?",
             (data.street_id, data.number.strip(), data.letter.strip().upper(), hid)):
        raise HTTPException(400, "Такой дом уже есть")


@app.post("/api/houses")
def house_add(data: HouseIn, u=Depends(admin)):
    _house_check(data)
    with db.tx() as c:
        hid = c.execute("""INSERT INTO houses(street_id, number, letter, controller_id, evro, closed, hostel, note)
                           VALUES(?,?,?,?,?,?,?,?)""",
                        (data.street_id, data.number.strip(), data.letter.strip().upper(), data.controller_id,
                         int(data.evro), int(data.closed), int(data.hostel), data.note)).lastrowid
    db.audit(u["name"], "Новый дом", f"#{hid}")
    return {"id": hid}


@app.put("/api/houses/{hid}")
def house_edit(hid: int, data: HouseIn, u=Depends(admin)):
    _house_check(data, hid)
    old = db.q1("SELECT * FROM houses WHERE id=?", (hid,))
    if not old:
        raise HTTPException(404, "Дом не найден")
    with db.tx() as c:
        c.execute("""UPDATE houses SET street_id=?, number=?, letter=?, controller_id=?, evro=?, closed=?, hostel=?, note=?
                     WHERE id=?""", (data.street_id, data.number.strip(), data.letter.strip().upper(), data.controller_id,
                                     int(data.evro), int(data.closed), int(data.hostel), data.note, hid))
        ids = [r[0] for r in c.execute("SELECT id FROM clients WHERE house_id=?", (hid,))]
    _rebuild_addresses(ids)
    db.audit(u["name"], "Изменение дома", f"#{hid}: евро {old['evro']}→{int(data.evro)}, закрыт {old['closed']}→"
                                          f"{int(data.closed)}, контролёр {old['controller_id']}→{data.controller_id}")
    return {"ok": True}


def _rebuild_addresses(client_ids: list[int]):
    """Адрес абонента собирается из справочника: «ул.Победы 3"А" кв. 4»."""
    if not client_ids:
        return
    with db.tx() as c:
        for i in range(0, len(client_ids), 500):
            part = client_ids[i:i + 500]
            rows = c.execute(f"""SELECT c.id, c.account, c.fio, c.phone, c.flat, s.name street, h.number, h.letter
                                 FROM clients c JOIN houses h ON h.id=c.house_id JOIN streets s ON s.id=h.street_id
                                 WHERE c.id IN ({','.join('?' * len(part))})""", part).fetchall()
            for r in rows:
                addr = _address(r["street"], r["number"], r["letter"], r["flat"])
                c.execute("UPDATE clients SET address=?, search=? WHERE id=?",
                          (addr, services.client_search(r["account"], r["fio"], addr, r["phone"]), r["id"]))


def _address(street, number, letter, flat) -> str:
    a = f"{street} {number}" + (f'"{letter}"' if letter else "")
    return f"{a} кв. {flat}" if flat else a


class ControllerIn(BaseModel):
    name: str
    short: str = ""
    active: bool = True


@app.post("/api/controllers")
def controller_add(data: ControllerIn, u=Depends(admin)):
    if not data.name.strip():
        raise HTTPException(400, "Укажите ФИО контролёра")
    short = data.short.strip() or data.name.strip().split()[0]
    with db.tx() as c:
        cid = c.execute("INSERT INTO controllers(name, short, active) VALUES(?,?,?)",
                        (data.name.strip(), short, int(data.active))).lastrowid
    db.audit(u["name"], "Новый контролёр", data.name)
    return {"id": cid}


@app.put("/api/controllers/{cid}")
def controller_edit(cid: int, data: ControllerIn, u=Depends(admin)):
    if not data.name.strip():
        raise HTTPException(400, "Укажите ФИО контролёра")
    with db.tx() as c:
        c.execute("UPDATE controllers SET name=?, short=?, active=? WHERE id=?",
                  (data.name.strip(), data.short.strip() or data.name.strip().split()[0], int(data.active), cid))
    db.audit(u["name"], "Изменение контролёра", data.name)
    return {"ok": True}


class HousesMoveIn(BaseModel):
    house_ids: list[int]
    controller_id: int


@app.post("/api/houses/assign-controller")
def houses_assign(data: HousesMoveIn, u=Depends(admin)):
    """Передать дома другому контролёру."""
    with db.tx() as c:
        n = 0
        for i in range(0, len(data.house_ids), 500):
            part = data.house_ids[i:i + 500]
            n += c.execute(f"UPDATE houses SET controller_id=? WHERE id IN ({','.join('?' * len(part))})",
                           (data.controller_id, *part)).rowcount
    db.audit(u["name"], "Передача домов контролёру", f"{n} домов → #{data.controller_id}")
    return {"houses": n}


@app.get("/api/conductings")
def conductings_list(u=Depends(user)):
    rows = db.q("SELECT * FROM conductings ORDER BY CASE kind WHEN 'charge' THEN 0 WHEN 'recalc' THEN 1 ELSE 2 END, debet")
    used = {r["bank"]: r["n"] for r in db.q("SELECT bank, COUNT(*) n FROM payments GROUP BY bank")}
    for r in rows:
        r["payments"] = used.get(r["bank"], 0) if r["kind"] == "payment" else None
    return rows


class ConductingIn(BaseModel):
    kind: str = "payment"
    bank: str = ""
    debet: str = ""
    credit: str = ""
    name: str = ""


@app.post("/api/conductings")
def conducting_add(data: ConductingIn, u=Depends(admin)):
    if data.kind != "payment" or not data.bank.strip():
        raise HTTPException(400, "Укажите название источника оплаты")
    if db.q1("SELECT 1 FROM conductings WHERE kind='payment' AND bank=?", (data.bank.strip(),)):
        raise HTTPException(400, "Такой источник уже есть")
    with db.tx() as c:
        c.execute("INSERT INTO conductings(kind, bank, debet, credit, name) VALUES('payment',?,?,?,?)",
                  (data.bank.strip(), data.debet.strip(), data.credit.strip() or "301.1", data.name.strip()))
    db.audit(u["name"], "Новая проводка", f"{data.bank}: {data.debet}-{data.credit}")
    return {"ok": True}


@app.put("/api/conductings/{cid}")
def conducting_edit(cid: int, data: ConductingIn, u=Depends(admin)):
    with db.tx() as c:
        c.execute("UPDATE conductings SET debet=?, credit=?, name=? WHERE id=?",
                  (data.debet.strip(), data.credit.strip(), data.name.strip(), cid))
    db.audit(u["name"], "Изменение проводки", f"#{cid}: {data.debet}-{data.credit} {data.name}")
    return {"ok": True}


def conducting_map() -> dict[str, dict]:
    return {r["bank"]: r for r in db.q("SELECT * FROM conductings WHERE kind='payment'")}


def payment_sources() -> list[str]:
    """Все источники оплат: из справочника проводок и из уже загруженных платежей."""
    names = [r["bank"] for r in db.q("SELECT bank FROM conductings WHERE kind='payment' ORDER BY bank")]
    names += [r["bank"] for r in db.q("SELECT DISTINCT bank FROM payments WHERE bank<>''")]
    return list(dict.fromkeys(names))


class PayBankIn(BaseModel):
    bank: str


@app.post("/api/payments/{pid}/bank")
def payment_set_bank(pid: int, data: PayBankIn, u=Depends(user)):
    """Замена проводки: платёж пришёл через другой банк/кассу."""
    p = db.q1("SELECT * FROM payments WHERE id=?", (pid,))
    if not p:
        raise HTTPException(404, "Платёж не найден")
    if data.bank not in payment_sources():
        raise HTTPException(400, "Неизвестный источник оплаты")
    _billing_call(billing.check_open, p["pay_date"], "Замена проводки")
    with db.tx() as c:
        c.execute("UPDATE payments SET bank=? WHERE id=?", (data.bank, pid))
    db.audit(u["name"], "Замена проводки", f"платёж #{pid} {p['amount']:.2f}: {p['bank']} → {data.bank}")
    return {"ok": True}


# ---------- закрытие периода, проверка сальдо ----------

@app.post("/api/billing/close")
def billing_close(data: MonthIn, u=Depends(admin)):
    ym = _billing_call(billing.parse_month, data.month)
    if ym >= date.today().strftime("%Y-%m"):
        raise HTTPException(400, "Закрыть можно только прошедший месяц")
    billing.close_period(ym, u["name"])
    return {"closed_until": ym}


@app.post("/api/billing/reopen")
def billing_reopen(u=Depends(admin)):
    billing.reopen_period(u["name"])
    return {"closed_until": ""}


@app.post("/api/billing/check-saldo")
def billing_check_saldo(u=Depends(admin)):
    """Проверка сальдо (как «Проверка дебетового сальдо» в Municipal Service): сохранённые итоги абонентов
    сверяются с суммой всех операций; расхождения исправляются."""
    before = {r["id"]: r for r in db.q("SELECT id, account, fio, debt FROM clients")}
    services.refresh_stats(None)
    bad = []
    for r in db.q("SELECT id, debt FROM clients"):
        b = before.get(r["id"])
        if b and abs((b["debt"] or 0) - (r["debt"] or 0)) >= 0.01:
            bad.append({"account": b["account"], "fio": b["fio"], "was": b["debt"], "now": r["debt"]})
    db.audit(u["name"], "Проверка сальдо", f"абонентов {len(before)}, исправлено {len(bad)}")
    return {"clients": len(before), "fixed": bad[:200], "fixed_count": len(bad)}


# ---------- отчёты как в Municipal Service ----------

def _period_bounds(date_from: str, date_to: str) -> tuple[str, str, str]:
    """(с, по, день после «по») — для запросов «op_date >= с AND op_date < после»."""
    df, dt = date_from[:10], (date_to or date.today().isoformat())[:10]
    return df, dt, (date.fromisoformat(dt) + timedelta(days=1)).isoformat()


@app.get("/api/reports/movement")
def report_movement(date_from: str, date_to: str = "", fmt: str = "json", u=Depends(user)):
    """Сводные данные по движению средств: сальдо на начало (дебет/кредит), начислено, перерасчёт,
    оплачено по источникам, сальдо на конец."""
    df, dt, after = _period_bounds(date_from, date_to)
    # один проход по операциям с группировкой — быстрее, чем подзапрос на каждого абонента
    rows = db.q("""
        WITH g AS (
          SELECT g.client_id,
            SUM(CASE WHEN g.op_date < :df THEN (CASE WHEN g.kind='charge' THEN g.amount ELSE -g.amount END) END) a0,
            SUM(CASE WHEN g.op_date < :af THEN (CASE WHEN g.kind='charge' THEN g.amount ELSE -g.amount END) END) a1
          FROM charges g JOIN clients c ON c.id=g.client_id
          WHERE g.op_date < :af AND (c.debt_date IS NULL OR g.op_date > c.debt_date) GROUP BY g.client_id),
        p AS (
          SELECT p.client_id, SUM(CASE WHEN p.pay_date < :df THEN p.amount END) p0, SUM(p.amount) p1
          FROM payments p JOIN clients c ON c.id=p.client_id
          WHERE p.status='matched' AND p.pay_date < :af AND (c.debt_date IS NULL OR p.pay_date > c.debt_date)
          GROUP BY p.client_id),
        b AS (
          SELECT c.debt_start + COALESCE(g.a0,0) - COALESCE(p.p0,0) s0, c.debt_start + COALESCE(g.a1,0) - COALESCE(p.p1,0) s1
          FROM clients c LEFT JOIN g ON g.client_id=c.id LEFT JOIN p ON p.client_id=c.id)
        SELECT SUM(CASE WHEN s0>0 THEN s0 ELSE 0 END) debet0, SUM(CASE WHEN s0<0 THEN -s0 ELSE 0 END) credit0,
               SUM(CASE WHEN s1>0 THEN s1 ELSE 0 END) debet1, SUM(CASE WHEN s1<0 THEN -s1 ELSE 0 END) credit1,
               SUM(s0) saldo0, SUM(s1) saldo1, SUM(CASE WHEN s1>0 THEN 1 ELSE 0 END) debtors FROM b""",
                {"df": df, "af": after})[0]
    ch = db.q1("""SELECT COALESCE(SUM(CASE WHEN kind='charge' THEN amount END),0) charged,
                         COALESCE(SUM(CASE WHEN kind='recalc' THEN amount END),0) recalc
                  FROM charges WHERE op_date>=? AND op_date<?""", (df, after))
    cmap = conducting_map()
    by_src = db.q("""SELECT bank, COUNT(*) n, SUM(amount) s FROM payments WHERE status='matched' AND client_id IS NOT NULL
                     AND pay_date>=? AND pay_date<? GROUP BY bank ORDER BY s DESC""", (df, after))
    for r in by_src:
        r["debet"] = cmap.get(r["bank"], {}).get("debet", "")
    paid = round(sum(r["s"] for r in by_src), 2)
    res = {"date_from": df, "date_to": dt, **{k: round(v or 0, 2) for k, v in rows.items()},
           "charged": round(ch["charged"], 2), "recalc": round(ch["recalc"], 2), "paid": paid, "by_source": by_src}
    if fmt == "json":
        return res
    out = [{"name": "Сальдо на начало, дебет (долг абонентов)", "sum": res["debet0"]},
           {"name": "Сальдо на начало, кредит (переплата)", "sum": res["credit0"]},
           {"name": "Начислено (301.1 – 701.1)", "sum": res["charged"]},
           {"name": "Перерасчёт (701.0 – 301.1)", "sum": res["recalc"]},
           {"name": "Оплачено всего", "sum": res["paid"]}]
    out += [{"name": f"   в т.ч. {r['bank']}", "code": r["debet"], "n": r["n"], "sum": round(r["s"], 2)} for r in by_src]
    out += [{"name": "Сальдо на конец, дебет (долг абонентов)", "sum": res["debet1"]},
            {"name": "Сальдо на конец, кредит (переплата)", "sum": res["credit1"]}]
    cols = [("name", "Показатель", "text"), ("code", "Счёт", "text"), ("n", "Платежей", "int"), ("sum", "Сумма", "money")]
    data = services.make_xlsx("Сводные данные по движению средств", cols, out, _period(df, dt))
    return xlsx_response(data, f"Движение средств {df}_{dt}.xlsx")


@app.get("/api/reports/journal")
def report_journal(date_from: str, date_to: str = "", fmt: str = "json", u=Depends(user)):
    """Журнал-ордер: обороты по проводкам за период (по дням) — начисления, перерасчёты, оплаты по источникам."""
    df, dt, after = _period_bounds(date_from, date_to)
    cmap = conducting_map()
    ch_c = db.q1("SELECT * FROM conductings WHERE kind='charge'") or {"debet": "301.1", "credit": "701.1"}
    rc_c = db.q1("SELECT * FROM conductings WHERE kind='recalc'") or {"debet": "701.0", "credit": "301.1"}
    lines: dict = {}

    def add(key, name, debet, credit, d, s, n=1):
        L = lines.setdefault(key, {"name": name, "debet": debet, "credit": credit, "n": 0, "sum": 0.0, "days": {}})
        L["n"] += n
        L["sum"] = round(L["sum"] + s, 2)
        L["days"][d] = round(L["days"].get(d, 0) + s, 2)

    for r in db.q("""SELECT op_date d, kind, COUNT(*) n, SUM(amount) s FROM charges WHERE op_date>=? AND op_date<?
                     GROUP BY op_date, kind""", (df, after)):
        c = ch_c if r["kind"] == "charge" else rc_c
        add(r["kind"], "Начисление" if r["kind"] == "charge" else "Перерасчёт", c["debet"], c["credit"], r["d"], r["s"], r["n"])
    for r in db.q("""SELECT pay_date d, bank, COUNT(*) n, SUM(amount) s FROM payments WHERE status='matched'
                     AND client_id IS NOT NULL AND pay_date>=? AND pay_date<? GROUP BY pay_date, bank""", (df, after)):
        c = cmap.get(r["bank"], {})
        add("p:" + r["bank"], r["bank"], c.get("debet", ""), c.get("credit", "301.1"), r["d"], r["s"], r["n"])
    res = sorted(lines.values(), key=lambda x: (x["credit"] != "701.1", x["debet"], x["name"]))
    if fmt == "json":
        for x in res:
            x.pop("days")
        return {"date_from": df, "date_to": dt, "lines": res}
    days = sorted({d for x in res for d in x["days"]})
    out = [{"date": d, **{f"c{i}": x["days"].get(d) for i, x in enumerate(res)}} for d in days]
    cols = [("date", "Дата", "date")] + [(f"c{i}", f"{x['debet']}–{x['credit']} {x['name']}", "money") for i, x in enumerate(res)]
    data = services.make_xlsx("Журнал-ордер по проводкам", cols, out, _period(df, dt), tuple(f"c{i}" for i in range(len(res))))
    return xlsx_response(data, f"Журнал-ордер {df}_{dt}.xlsx")


@app.get("/api/reports/houses-pay")
def report_houses_pay(date_from: str, date_to: str = "", controller_id: int = 0, fmt: str = "json", u=Depends(user)):
    """Оплата по домам: сколько заплатили жильцы каждого дома за период, по источникам."""
    df, dt, after = _period_bounds(date_from, date_to)
    where, params = ["p.status='matched'", "p.pay_date>=?", "p.pay_date<?"], [df, after]
    if controller_id:
        where.append("h.controller_id=?"); params.append(controller_id)
    raw = db.q(f"""SELECT h.id house_id, s.name street, h.number, h.letter, p.bank, COUNT(*) n, SUM(p.amount) s
                   FROM payments p JOIN clients c ON c.id=p.client_id JOIN houses h ON h.id=c.house_id
                   JOIN streets s ON s.id=h.street_id WHERE {' AND '.join(where)}
                   GROUP BY h.id, p.bank ORDER BY s.name, CAST(h.number AS INTEGER), h.letter""", params)
    houses: dict = {}
    banks: list = []
    for r in raw:
        h = houses.setdefault(r["house_id"], {"house_id": r["house_id"], "title": billing.house_title(r), "n": 0, "sum": 0.0, "by": {}})
        h["n"] += r["n"]
        h["sum"] = round(h["sum"] + r["s"], 2)
        h["by"][r["bank"]] = round(r["s"], 2)
        if r["bank"] not in banks:
            banks.append(r["bank"])
    rows = list(houses.values())
    if fmt == "json":
        return {"date_from": df, "date_to": dt, "banks": banks, "houses": rows,
                "total": round(sum(h["sum"] for h in rows), 2), "n": sum(h["n"] for h in rows)}
    out = [{"title": h["title"], "n": h["n"], "sum": h["sum"], **{f"b{i}": h["by"].get(b) for i, b in enumerate(banks)}} for h in rows]
    cols = [("title", "Дом", "text"), ("n", "Платежей", "int")] + [(f"b{i}", b, "money") for i, b in enumerate(banks)] + \
           [("sum", "Всего", "money")]
    data = services.make_xlsx("Оплата по домам", cols, out, _period(df, dt),
                              ("n", "sum", *[f"b{i}" for i in range(len(banks))]))
    return xlsx_response(data, f"Оплата по домам {df}_{dt}.xlsx")


@app.get("/api/reports/population")
def report_population(month: str, fmt: str = "json", u=Depends(user)):
    """Справка о численности абонентов и начислении за месяц: по тарифам (обычный / евроконтейнер)."""
    ym = _billing_call(billing.parse_month, month)
    s, e = billing.month_bounds(ym)
    days = (e - s).days + 1
    rows = db.q("""SELECT COALESCE(h.evro,0) evro, g.tariff, COUNT(DISTINCT g.client_id) clients,
                          SUM(g.residents * (julianday(g.days_to) - julianday(g.days_from) + 1)) res_days,
                          SUM(g.amount) amount
                   FROM charges g JOIN clients c ON c.id=g.client_id LEFT JOIN houses h ON h.id=c.house_id
                   WHERE g.kind='charge' AND g.month=? GROUP BY COALESCE(h.evro,0), g.tariff ORDER BY evro, g.tariff""", (ym,))
    for r in rows:
        r["residents"] = round((r["res_days"] or 0) / days, 2)    # «человеко-месяцы», как в Municipal Service
        r["kind"] = "С евроконтейнером" if r["evro"] else "Обычные дома"
    tot = db.q1("""SELECT COUNT(*) clients, SUM(CASE WHEN COALESCE(h.closed,0)=0 THEN 1 ELSE 0 END) open_clients,
                          SUM(c.residents) residents, COUNT(DISTINCT c.house_id) houses
                   FROM clients c LEFT JOIN houses h ON h.id=c.house_id""")
    rc = db.q1("SELECT COALESCE(SUM(amount),0) s, COUNT(DISTINCT client_id) n FROM charges WHERE kind='recalc' AND month=?", (ym,))
    res = {"month": ym, "title": billing.month_title(ym), "rows": rows, "totals": tot,
           "charged": round(sum(r["amount"] for r in rows), 2), "charged_clients": sum(r["clients"] for r in rows),
           "recalc": round(rc["s"], 2), "recalc_clients": rc["n"]}
    if fmt == "json":
        return res
    out = [{"kind": r["kind"], "tariff": r["tariff"], "clients": r["clients"], "residents": r["residents"],
            "amount": round(r["amount"], 2)} for r in rows]
    cols = [("kind", "Тип дома", "text"), ("tariff", "Тариф, ₸/чел", "money"), ("clients", "Абонентов", "int"),
            ("residents", "Проживающих (чел.-мес.)", "money"), ("amount", "Начислено", "money")]
    data = services.make_xlsx("Справка о численности абонентов и начислении", cols, out,
                              f"{billing.month_title(ym)}. Всего абонентов в базе: {tot['clients']}, "
                              f"проживающих сейчас: {tot['residents']}, перерасчёт за месяц: {rc['s']:.2f}",
                              ("clients", "residents", "amount"))
    return xlsx_response(data, f"Справка о численности {ym}.xlsx")


class WipeIn(BaseModel):
    what: str          # payments | all
    confirm: str


@app.post("/api/admin/wipe")
def admin_wipe(data: WipeIn, u=Depends(admin)):
    """Удаление тестовых данных. Перед удалением всегда сохраняется резервная копия базы."""
    if data.confirm.strip().upper() != "УДАЛИТЬ":
        raise HTTPException(400, "Для подтверждения введите слово УДАЛИТЬ")
    if data.what not in ("payments", "all"):
        raise HTTPException(400, "Неизвестный режим")
    backup = db.backup(name=f"before_wipe_{datetime.now():%Y-%m-%d_%H%M%S}.db")
    with db.tx() as c:
        n_pay = c.execute("SELECT COUNT(*) FROM payments").fetchone()[0]
        n_cl = c.execute("SELECT COUNT(*) FROM clients").fetchone()[0]
        c.execute("DELETE FROM payments")
        c.execute("DELETE FROM imports")
        if data.what == "all":
            # сначала всё, что ссылается на абонентов: начисления, перерасчёты, история проживающих
            c.execute("DELETE FROM charges")
            c.execute("DELETE FROM residents_history")
            c.execute("DELETE FROM clients")
        else:
            services.refresh_stats(None, c)
    import shutil
    shutil.rmtree(db.INBOX_DIR, ignore_errors=True)
    os.makedirs(db.INBOX_DIR, exist_ok=True)
    details = f"удалено платежей: {n_pay}" + (f", абонентов: {n_cl}" if data.what == "all" else "") + f"; копия: {backup}"
    db.audit(u["name"], "Очистка базы", details)
    return {"payments": n_pay, "clients": n_cl if data.what == "all" else 0, "backup": backup}


@app.get("/api/audit")
def audit_list(u=Depends(admin)):
    return db.q("SELECT * FROM audit ORDER BY id DESC LIMIT 300")


# ---------- интерфейс ----------

class _FreshStatic(StaticFiles):
    """После обновления программы окно должно сразу брать новые экраны, а не старые из кэша браузера."""

    async def get_response(self, path, scope):
        resp = await super().get_response(path, scope)
        resp.headers["Cache-Control"] = "no-cache"
        return resp


app.mount("/static", _FreshStatic(directory=STATIC), name="static")


@app.get("/")
def index():
    # ссылки на app.js и style.css с номером версии: новая версия программы = новый адрес файла
    with open(os.path.join(STATIC, "index.html"), encoding="utf-8") as f:
        html = f.read().replace("/static/app.js", f"/static/app.js?v={VERSION}") \
                       .replace("/static/style.css", f"/static/style.css?v={VERSION}")
    return Response(html, media_type="text/html", headers={"Cache-Control": "no-cache"})
