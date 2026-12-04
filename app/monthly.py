"""Ежемесячный отчёт о работе программы (PDF) — можно прикладывать к счёту за поддержку."""
import calendar
import io
import os
from datetime import datetime

from . import db
from .receipt import _fonts
from .version import VERSION

REPORTS_DIR = os.path.join(db.DATA_DIR, "reports")
MONTHS_GEN = ["январь", "февраль", "март", "апрель", "май", "июнь", "июль", "август", "сентябрь", "октябрь",
              "ноябрь", "декабрь"]


def month_title(ym: str) -> str:
    return f"{MONTHS_GEN[int(ym[5:7]) - 1]} {ym[:4]}"


def collect(ym: str) -> dict:
    y, m = int(ym[:4]), int(ym[5:7])
    first, last = f"{ym}-01", f"{ym}-{calendar.monthrange(y, m)[1]:02d}"
    days_in_month = calendar.monthrange(y, m)[1]
    w = "pay_date BETWEEN ? AND ? AND status<>'ignored'"
    p = (first, last)
    rcv = (f"{first} 00:00:00", f"{last} 23:59:59")
    with db.tx() as c:
        c.execute("CREATE TABLE IF NOT EXISTS heartbeat (day TEXT PRIMARY KEY)")
    backups = []
    if os.path.isdir(db.BACKUP_DIR):
        backups = sorted(f for f in os.listdir(db.BACKUP_DIR) if f.startswith(f"base_{ym}"))
    return {
        "ym": ym,
        "total": db.q1(f"SELECT COUNT(*) n, COALESCE(SUM(amount),0) s FROM payments WHERE {w}", p),
        "by_bank": db.q(f"SELECT bank, COUNT(*) n, SUM(amount) s FROM payments WHERE {w} GROUP BY bank ORDER BY s DESC", p),
        "by_source": db.q("""SELECT i.source, COUNT(*) n FROM payments p JOIN imports i ON i.id=p.import_id
                             WHERE p.pay_date BETWEEN ? AND ? GROUP BY i.source""", p),
        "imports": db.q1("""SELECT COUNT(*) n, SUM(CASE WHEN status='error' THEN 1 ELSE 0 END) err,
                            SUM(CASE WHEN source='mail' THEN 1 ELSE 0 END) mail
                            FROM imports WHERE received_at BETWEEN ? AND ?""", rcv),
        "auto_matched": db.q1(f"SELECT COUNT(*) n FROM payments WHERE {w} AND status='matched'", p)["n"],
        "unmatched_now": db.q1("SELECT COUNT(*) n, COALESCE(SUM(amount),0) s FROM payments WHERE status='unmatched'"),
        "exported": db.q1(f"SELECT COUNT(*) n, COALESCE(SUM(amount),0) s FROM payments WHERE {w} AND exported_at IS NOT NULL", p),
        "alive_days": db.q1("SELECT COUNT(*) n FROM heartbeat WHERE day BETWEEN ? AND ?", p)["n"],
        "days_in_month": days_in_month,
        "alerts": db.q("SELECT ts, details FROM audit WHERE action='Уведомление разработчику' AND ts BETWEEN ? AND ? "
                       "ORDER BY ts", rcv),
        "updates": db.q("SELECT ts, details FROM audit WHERE action='Обновление программы' AND ts BETWEEN ? AND ?", rcv),
        "backups": backups,
        "clients": db.q1("SELECT COUNT(*) n FROM clients")["n"],
        "db_mb": os.path.getsize(db.DB_PATH) / 1e6 if os.path.exists(db.DB_PATH) else 0,
    }


def _money(v):
    return f"{(v or 0):,.2f}".replace(",", " ").replace(".", ",") + " ₸"


def make_pdf(d: dict) -> bytes:
    from reportlab.lib.colors import HexColor
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.pdfgen import canvas

    _fonts()
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    W, H = A4
    green, grey, text = HexColor("#1f6f5c"), HexColor("#66736f"), HexColor("#1d2624")
    x0 = 20 * mm
    y = H - 22 * mm

    def line(label, value, bold=False):
        nonlocal y
        c.setFont("Arial", 10)
        c.setFillColor(grey)
        c.drawString(x0, y, label)
        c.setFont("Arial-Bold" if bold else "Arial", 10.5)
        c.setFillColor(text)
        c.drawString(x0 + 85 * mm, y, str(value))
        y -= 6.5 * mm

    def section(title):
        nonlocal y
        y -= 4 * mm
        c.setFont("Arial-Bold", 12)
        c.setFillColor(green)
        c.drawString(x0, y, title)
        c.setStrokeColor(HexColor("#e2e8e6"))
        c.line(x0, y - 2 * mm, W - 20 * mm, y - 2 * mm)
        y -= 9 * mm

    c.setFillColor(green)
    c.rect(0, H - 8 * mm, W, 8 * mm, stroke=0, fill=1)
    c.setFillColor(text)
    c.setFont("Arial-Bold", 16)
    c.drawString(x0, y, f"Отчёт о работе программы «Платежи» за {month_title(d['ym'])}")
    y -= 6 * mm
    c.setFont("Arial", 10)
    c.setFillColor(grey)
    c.drawString(x0, y, f"{db.get_setting('company_name')} · версия программы {VERSION} · "
                        f"сформирован {datetime.now():%d.%m.%Y %H:%M}")
    y -= 6 * mm

    section("Поступления")
    line("Платежей за месяц", f"{d['total']['n']:,}".replace(",", " "), True)
    line("Сумма за месяц", _money(d["total"]["s"]), True)
    for b in d["by_bank"]:
        line(f"   {b['bank']}", f"{b['n']} шт. · {_money(b['s'])}")
    src = {r["source"]: r["n"] for r in d["by_source"]}
    line("Загружено автоматически с почты", f"{src.get('mail', 0)} платежей")
    line("Загружено вручную", f"{src.get('manual', 0)} платежей")
    line("Привязано к абонентам", f"{d['auto_matched']} из {d['total']['n']}")
    line("Выгружено в 1С", f"{d['exported']['n']} платежей · {_money(d['exported']['s'])}")

    section("Работа программы")
    line("Сервер работал", f"{d['alive_days']} из {d['days_in_month']} дней")
    imp = d["imports"]
    line("Получено файлов выписок", f"{imp['n'] or 0} (с почты: {imp['mail'] or 0})")
    line("Файлов с ошибкой чтения", imp["err"] or 0)
    line("Резервных копий базы за месяц", len(d["backups"]))
    line("Последняя копия", d["backups"][-1].replace("base_", "").replace(".db", "") if d["backups"] else "—")
    line("Абонентов в базе", f"{d['clients']:,}".replace(",", " "))
    line("Размер базы", f"{d['db_mb']:.1f} МБ")
    line("Нераспознанных платежей сейчас", f"{d['unmatched_now']['n']} · {_money(d['unmatched_now']['s'])}")

    section("Поддержка")
    if d["updates"]:
        for u in d["updates"]:
            line(f"   {u['ts'][8:10]}.{u['ts'][5:7]} обновление", u["details"])
    else:
        line("Обновления программы", "не требовались")
    if d["alerts"]:
        line("Автоматических уведомлений о проблемах", len(d["alerts"]))
        for a in d["alerts"][:12]:
            c.setFont("Arial", 9)
            c.setFillColor(grey)
            msg = f"{a['ts'][8:10]}.{a['ts'][5:7]} {a['ts'][11:16]} — " + a["details"].replace("\n", " ")
            if c.stringWidth(msg, "Arial", 9) > W - 45 * mm:
                while c.stringWidth(msg + "…", "Arial", 9) > W - 45 * mm:
                    msg = msg[:-1]
                msg += "…"
            c.drawString(x0 + 4 * mm, y, msg)
            y -= 5 * mm
    else:
        line("Проблем в работе", "не обнаружено ✓")
    c.setFont("Arial", 9)
    c.setFillColor(grey)
    c.drawString(x0, 16 * mm, "Программа круглосуточно проверяет свою работу и сама сообщает разработчику о неполадках.")
    c.showPage()
    c.save()
    return buf.getvalue()


def generate(ym: str) -> tuple[str, bytes]:
    pdf = make_pdf(collect(ym))
    os.makedirs(REPORTS_DIR, exist_ok=True)
    name = f"Отчёт о работе {ym}.pdf"
    with open(os.path.join(REPORTS_DIR, name), "wb") as f:
        f.write(pdf)
    return name, pdf


def list_reports() -> list[str]:
    if not os.path.isdir(REPORTS_DIR):
        return []
    return sorted((f for f in os.listdir(REPORTS_DIR) if f.endswith(".pdf")), reverse=True)
