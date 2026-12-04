"""Квитанция об оплате в PDF (по данным банковской выписки)."""
import io
import os
from datetime import datetime, timedelta

from . import db

MONTHS = ["январь", "февраль", "март", "апрель", "май", "июнь", "июль", "август", "сентябрь", "октябрь",
          "ноябрь", "декабрь"]

_UNITS = [["", "один", "два", "три", "четыре", "пять", "шесть", "семь", "восемь", "девять"],
          ["", "одна", "две", "три", "четыре", "пять", "шесть", "семь", "восемь", "девять"]]
_TEENS = ["десять", "одиннадцать", "двенадцать", "тринадцать", "четырнадцать", "пятнадцать", "шестнадцать",
          "семнадцать", "восемнадцать", "девятнадцать"]
_TENS = ["", "", "двадцать", "тридцать", "сорок", "пятьдесят", "шестьдесят", "семьдесят", "восемьдесят", "девяносто"]
_HUND = ["", "сто", "двести", "триста", "четыреста", "пятьсот", "шестьсот", "семьсот", "восемьсот", "девятьсот"]
_ORDERS = [("", "", "", 0), ("тысяча", "тысячи", "тысяч", 1), ("миллион", "миллиона", "миллионов", 0),
           ("миллиард", "миллиарда", "миллиардов", 0)]


def _plural(n, one, few, many):
    n = n % 100
    if 11 <= n <= 19:
        return many
    return one if n % 10 == 1 else few if 2 <= n % 10 <= 4 else many


def _triad(n, fem):
    words = [_HUND[n // 100]]
    t = n % 100
    if 10 <= t <= 19:
        words.append(_TEENS[t - 10])
    else:
        words += [_TENS[t // 10], _UNITS[fem][t % 10]]
    return [w for w in words if w]


def amount_in_words(amount: float) -> str:
    """1250.50 -> 'Одна тысяча двести пятьдесят тенге 50 тиын'"""
    tenge = int(round(amount * 100)) // 100
    tiyn = int(round(amount * 100)) % 100
    if tenge == 0:
        words = ["ноль"]
    else:
        words, i, n = [], 0, tenge
        while n:
            part = n % 1000
            if part:
                one, few, many, fem = _ORDERS[i]
                chunk = _triad(part, fem)
                if one:
                    chunk.append(_plural(part, one, few, many))
                words = chunk + words
            n //= 1000
            i += 1
    s = " ".join(words)
    return f"{s[0].upper()}{s[1:]} тенге {tiyn:02d} тиын"


def _fonts():
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    if "Arial" in pdfmetrics.getRegisteredFontNames():
        return
    fdir = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
    pdfmetrics.registerFont(TTFont("Arial", os.path.join(fdir, "arial.ttf")))
    pdfmetrics.registerFont(TTFont("Arial-Bold", os.path.join(fdir, "arialbd.ttf")))


def make_pdf(p: dict) -> bytes:
    """p — платёж с полями клиента (c_account, c_fio, c_address) и именем файла выписки."""
    from reportlab.lib.colors import HexColor
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.pdfgen import canvas

    _fonts()
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    W, H = A4
    green = HexColor("#1f6f5c")
    grey = HexColor("#66736f")
    x0, y = 20 * mm, H - 22 * mm

    c.setFillColor(green)
    c.rect(0, H - 8 * mm, W, 8 * mm, stroke=0, fill=1)
    c.setFillColor(HexColor("#1d2624"))
    c.setFont("Arial-Bold", 13)
    c.drawString(x0, y, db.get_setting("company_name"))
    # реквизиты компании (заполняются в «Настройки → Общие»)
    req = [f"БИН {db.get_setting('company_bin')}" if db.get_setting("company_bin") else "",
           db.get_setting("company_address"),
           f"тел. {db.get_setting('company_phone')}" if db.get_setting("company_phone") else ""]
    bank = [f"ИИК {db.get_setting('company_iban')}" if db.get_setting("company_iban") else "",
            db.get_setting("company_bank")]
    c.setFont("Arial", 8.5)
    c.setFillColor(HexColor("#66736f"))
    for i, line in enumerate(filter(None, [" · ".join(filter(None, req)), " · ".join(filter(None, bank))])):
        c.drawString(x0, y - (5 + i * 4.2) * mm, line[:140])

    y -= 15 * mm
    c.setFillColor(HexColor("#1d2624"))
    c.setFont("Arial-Bold", 18)
    c.drawString(x0, y, f"Квитанция об оплате № {p['id']}")
    c.setFont("Arial", 10)
    c.setFillColor(grey)
    d = p["pay_date"]
    c.drawString(x0, y - 6 * mm, f"от {d[8:10]}.{d[5:7]}.{d[:4]}{(' ' + p['pay_time']) if p.get('pay_time') else ''}")

    # статус «Оплачено»
    c.setStrokeColor(green)
    c.setFillColor(green)
    c.setLineWidth(1.5)
    c.roundRect(W - 70 * mm, y - 8 * mm, 50 * mm, 14 * mm, 3 * mm, stroke=1, fill=0)
    c.setFont("Arial-Bold", 14)
    c.drawCentredString(W - 45 * mm, y - 3 * mm, "ОПЛАЧЕНО")

    per = d[:7]                             # платёж числится в том месяце, когда внесён
    period = f"{MONTHS[int(per[5:7]) - 1]} {per[:4]}"
    rows = [
        ("Лицевой счёт", p.get("c_account") or p.get("account") or "—"),
        ("Абонент", p.get("c_fio") or "—"),
        ("Адрес", p.get("c_address") or "—"),
        ("Плательщик (по данным банка)", p.get("fio") or "—"),
        ("Период оплаты", period),
        ("Дата и время платежа", f"{d[8:10]}.{d[5:7]}.{d[:4]} {p.get('pay_time') or ''}".strip()),
        ("Банк / способ оплаты", p.get("bank") or "—"),
        ("Назначение платежа", p.get("purpose") or "—"),
        ("Источник", p.get("import_filename") or "—"),
    ]
    y -= 22 * mm
    c.setLineWidth(0.5)
    for label, value in rows:
        c.setStrokeColor(HexColor("#e2e8e6"))
        c.line(x0, y - 2.5 * mm, W - 20 * mm, y - 2.5 * mm)
        c.setFillColor(grey)
        c.setFont("Arial", 10)
        c.drawString(x0, y, label)
        c.setFillColor(HexColor("#1d2624"))
        c.setFont("Arial", 11)
        text = str(value)
        while c.stringWidth(text, "Arial", 11) > 100 * mm and len(text) > 5:
            text = text[:-2]
        c.drawString(x0 + 70 * mm, y, text if text == str(value) else text + "…")
        y -= 9 * mm

    y -= 6 * mm
    c.setFillColor(HexColor("#e5f3ee"))
    c.roundRect(x0, y - 16 * mm, W - 40 * mm, 22 * mm, 3 * mm, stroke=0, fill=1)
    c.setFillColor(HexColor("#1d2624"))
    c.setFont("Arial", 10)
    c.drawString(x0 + 5 * mm, y, "Сумма платежа")
    c.setFont("Arial-Bold", 20)
    amount = f"{p['amount']:,.2f}".replace(",", " ").replace(".", ",") + " ₸"
    c.drawString(x0 + 5 * mm, y - 9 * mm, amount)
    c.setFont("Arial", 9)
    c.setFillColor(grey)
    c.drawString(x0 + 5 * mm, y - 14 * mm, amount_in_words(p["amount"]))

    c.setFont("Arial", 8)
    c.drawString(x0, 20 * mm, "Квитанция сформирована по данным реестра платежей банка. "
                              f"Дата формирования: {datetime.now():%d.%m.%Y %H:%M}")
    c.showPage()
    c.save()
    return buf.getvalue()


# ================= счёт-квитанции за месяц (как в Municipal Service) =================

def _fmt_money(v, rounded=True):
    if rounded:
        from .billing import r0
        return f"{r0(v):,}".replace(",", " ")
    return f"{(v or 0):,.2f}".replace(",", " ").replace(".", ",")


def _logo():
    """Логотип для квитанций: свой файл logo.png в папке данных или логотип из квитанции Municipal Service."""
    from reportlab.lib.utils import ImageReader
    for p in (os.path.join(db.DATA_DIR, "logo.png"), os.path.join(os.path.dirname(__file__), "static", "logo.png")):
        if os.path.exists(p):
            try:
                return ImageReader(p)
            except Exception:  # noqa: BLE001 — битая картинка не должна ломать квитанции
                pass
    return None


def make_monthly_pdf(rows: list[dict], ym: str) -> bytes:
    """Счёт-извещение + счёт-квитанция на каждого абонента, по два абонента на лист A4."""
    from reportlab.lib.colors import HexColor
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.pdfgen import canvas

    from .billing import last_day, month_title
    _fonts()
    rounded = db.get_setting("round_tenge") == "1"
    S = {k: db.get_setting(k) for k in ("company_name", "company_bin", "company_iban", "company_bank", "company_phone",
                                         "company_service", "receipt_deadline", "receipt_note1", "receipt_note2")}
    supplier = f"Поставщик: {S['company_name']}" + (f", БИН {S['company_bin']}" if S["company_bin"] else "") + \
               (f", р/с {S['company_iban']}" if S["company_iban"] else "") + (f", {S['company_bank']}" if S["company_bank"] else "")
    start_s = f"01.{ym[5:7]}.{ym[:4]}"
    # остаток на конец месяца пишется на 1-е число следующего месяца, как в Municipal Service (01.10 за сентябрь)
    end_s = (last_day(ym) + timedelta(days=1)).strftime("%d.%m.%Y")
    title = month_title(ym)

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    W, H = A4
    grey, ink = HexColor("#555555"), HexColor("#111111")
    x0, x1 = 12 * mm, W - 12 * mm

    def money(v):
        return _fmt_money(v, rounded)

    logo = _logo()

    def debt_line(label_debt, label_over, v):
        return (label_over if v < 0 else label_debt), money(abs(v))

    def head(y, kind, r):
        c.setFont("Arial", 7.5)
        c.setFillColor(grey)
        c.drawString(x0, y, supplier[:150])
        c.setFillColor(ink)
        c.setFont("Arial-Bold", 8.5)
        c.drawString(x0, y - 4 * mm, S["company_service"])
        if S["company_phone"]:
            c.setFont("Arial", 8)
            c.drawRightString(x1, y - 4 * mm, f"тел: {S['company_phone']} (аб.отдел)")
        c.setFont("Arial-Bold", 11)
        c.drawString(x0, y - 10 * mm, kind)
        c.setFont("Arial", 10)
        c.drawString(x0 + 50 * mm, y - 10 * mm, f"за: {title}")
        c.setFont("Arial-Bold", 11)
        c.drawRightString(x1, y - 10 * mm, f"Лицевой счет №{r['account']}")
        c.setFont("Arial", 9.5)
        c.drawString(x0, y - 15.5 * mm, "Абонент:")
        c.setFont("Arial-Bold", 10)
        c.drawString(x0 + 18 * mm, y - 15.5 * mm, (r["fio"] or "")[:70])
        c.setFont("Arial", 9.5)
        c.drawString(x0, y - 20.5 * mm, "Адрес:")
        res = r["res_charged"] if r.get("res_charged") is not None else r["residents"]
        c.drawString(x0 + 18 * mm, y - 20.5 * mm, f"{r['address'] or ''}. Проживает: {res or 0} чел."[:95])
        if logo:
            c.drawImage(logo, x1 - 11 * mm, y - 23 * mm, 10.5 * mm, 10.5 * mm, preserveAspectRatio=True, mask="auto")
        return y - 20.5 * mm

    def sign_line(y):
        c.setFont("Arial", 9)
        c.drawString(x0 + 40 * mm, y, "Сумма платежа ____________ тенге")
        c.drawString(x0 + 40 * mm, y - 6 * mm, "Подпись плательщика ____________")
        c.drawString(x0 + 120 * mm, y - 6 * mm, "Дата ____________")

    def block(top, r):
        # --- счёт-извещение
        y = head(top, "Счет-извещение", r)
        lbl, val = debt_line("Задолженность за вывоз ТБО:", "Переплата за вывоз ТБО:", r["closing"])
        c.setFont("Arial-Bold", 10)
        c.drawString(x0 + 40 * mm, y - 7 * mm, lbl)
        c.drawRightString(x1 - 12 * mm, y - 7 * mm, val)
        c.setFont("Arial", 9)
        c.drawString(x1 - 10 * mm, y - 7 * mm, "тенге")
        sign_line(y - 14 * mm)
        # --- линия отрыва
        ycut = y - 25 * mm
        c.setDash(2, 2)
        c.setStrokeColor(grey)
        c.line(x0, ycut, x1, ycut)
        c.setDash()
        c.setFont("Arial", 6.5)
        c.setFillColor(grey)
        c.drawCentredString(W / 2, ycut + 1 * mm, "линия отрыва")
        c.setFillColor(ink)
        # --- счёт-квитанция
        y = head(ycut - 5 * mm, "Счет-квитанция", r)
        lbl, val = debt_line(f"Задолженность на {start_s}:", f"Переплата на {start_s}:", r["opening"])
        c.setFont("Arial", 9.5)
        c.drawString(x0 + 40 * mm, y - 6 * mm, lbl)
        c.drawRightString(x1 - 12 * mm, y - 6 * mm, val)
        c.drawString(x1 - 10 * mm, y - 6 * mm, "тенге")
        # таблица
        ty = y - 11 * mm
        c.setFont("Arial", 8.5)
        c.setFillColor(grey)
        for x, t in ((x0 + 75 * mm, "Прож-щих"), (x0 + 100 * mm, "Тариф"), (x0 + 130 * mm, "Сумма")):
            c.drawRightString(x, ty, t)
        c.setFillColor(ink)
        c.setFont("Arial", 9.5)
        res = r["res_charged"] if r.get("res_charged") is not None else ""
        tar = r.get("tariff_charged") or ""
        lines = [("Начислено:", res, money(tar) if tar else "", money(r["charged"]) if r["charged"] else ""),
                 ("Перерасчет:", "", "", money(r["recalc"]) if r["recalc"] else ""),
                 ("Оплачено:", "", "", money(r["paid"]) if r["paid"] else "")]
        for i, (a, b, t, s) in enumerate(lines):
            yy = ty - (5 + i * 5) * mm
            c.drawString(x0 + 40 * mm, yy, a)
            c.drawRightString(x0 + 75 * mm, yy, str(b))
            c.drawRightString(x0 + 100 * mm, yy, str(t))
            c.drawRightString(x0 + 130 * mm, yy, s)
        yy = ty - 21 * mm
        lbl, val = debt_line(f"Задолженность на {end_s}:", f"Переплата на {end_s}:", r["closing"])
        c.setFont("Arial-Bold", 10)
        c.drawString(x0 + 40 * mm, yy, lbl)
        c.drawRightString(x1 - 12 * mm, yy, val)
        c.setFont("Arial", 9)
        c.drawString(x1 - 10 * mm, yy, "тенге")
        sign_line(yy - 7 * mm)
        c.setFont("Arial", 8)
        c.drawString(x0, yy - 19 * mm, "кассир: ____________")
        c.drawString(x0 + 40 * mm, yy - 19 * mm, (S["receipt_deadline"] or "")[:110])
        c.setFont("Arial", 7)
        c.setFillColor(grey)
        notes = [n for n in (S["receipt_note1"], S["receipt_note2"]) if n]
        for i, n in enumerate(notes[:2]):
            c.drawString(x0, yy - (23.5 + i * 3.5) * mm, n[:160])
        c.setFillColor(ink)

    half = H / 2
    for i, r in enumerate(rows):
        pos = i % 2
        if i and pos == 0:
            c.showPage()
        top = H - 10 * mm if pos == 0 else half - 6 * mm
        block(top, r)
        if pos == 0 and i + 1 < len(rows):
            c.setStrokeColor(HexColor("#999999"))
            c.setDash(4, 3)
            c.line(0, half + 2 * mm, W, half + 2 * mm)
            c.setDash()
    c.showPage()
    c.save()
    return buf.getvalue()


def make_statement_pdf(st: dict) -> bytes:
    """Выписка лицевого счёта за период (как ConsReport в Municipal Service)."""
    from reportlab.lib.colors import HexColor
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.pdfgen import canvas

    _fonts()
    rounded = db.get_setting("round_tenge") == "1"
    money = lambda v: _fmt_money(v, rounded)  # noqa: E731
    cl = st["client"]
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    W, H = A4
    x0 = 18 * mm
    grey, ink = HexColor("#66736f"), HexColor("#1d2624")
    d = lambda s: f"{s[8:10]}.{s[5:7]}.{s[:4]}"  # noqa: E731

    def header():
        c.setFont("Arial-Bold", 13)
        c.setFillColor(ink)
        c.drawString(x0, H - 18 * mm, f"Выписка лицевого счёта №{cl['account']}")
        c.setFont("Arial", 10)
        c.drawString(x0, H - 24 * mm, f"Абонент: {cl['fio']}")
        c.drawString(x0, H - 29 * mm, f"Адрес: {cl['address']}")
        c.drawString(x0, H - 34 * mm, f"Количество проживающих на {d(st['date_to'])}: {st['residents_end'] or 0} чел.")
        c.setFillColor(grey)
        c.setFont("Arial", 8)
        c.drawRightString(W - 18 * mm, H - 18 * mm, f"{db.get_setting('company_name')} · сформирована {datetime.now():%d.%m.%Y}")
        c.setFillColor(ink)

    def debt_text(label, v):
        return f"{'Переплата' if v < 0 else 'Задолженность'} на {label}: {money(abs(v))} тг."

    header()
    y = H - 44 * mm
    c.setFont("Arial-Bold", 10.5)
    c.drawString(x0, y, debt_text(d(st["date_from"]), st["opening"]))
    y -= 9 * mm
    cols = [(x0, "Дата"), (x0 + 50 * mm, "Начислено"), (x0 + 78 * mm, "Перерасчёт"), (x0 + 106 * mm, "Оплачено"),
            (x0 + 112 * mm, "Комментарий")]

    def table_head(y):
        c.setFont("Arial-Bold", 9)
        c.drawString(cols[0][0], y, cols[0][1])
        for x, t in cols[1:4]:
            c.drawRightString(x, y, t)
        c.drawString(cols[4][0], y, cols[4][1])
        c.setStrokeColor(HexColor("#cccccc"))
        c.line(x0, y - 1.8 * mm, W - 18 * mm, y - 1.8 * mm)
        return y - 6 * mm

    y = table_head(y)
    c.setFont("Arial", 9)
    for m in st["months"]:
        first = True
        for o in m["rows"]:
            if y < 22 * mm:
                c.showPage()
                header()
                y = table_head(H - 44 * mm)
                c.setFont("Arial", 9)
            label = m["title"] if first and o["type"] == "charge" else (d(o["date"]) if o["type"] != "charge" else m["title"])
            c.drawString(cols[0][0], y, label)
            pos = {"charge": 1, "recalc": 2, "payment": 3}[o["type"]]
            c.drawRightString(cols[pos][0], y, money(o["amount"]))
            comment = o["comment"] or ("Мусор" if o["type"] == "charge" else "")
            c.drawString(cols[4][0], y, str(comment)[:45])
            y -= 5.2 * mm
            first = False
    c.line(x0, y + 2 * mm, W - 18 * mm, y + 2 * mm)
    c.setFont("Arial-Bold", 9)
    c.drawString(cols[0][0], y - 2 * mm, "Итого за период")
    for (x, _), k in zip(cols[1:4], ("charged", "recalc", "paid")):
        c.drawRightString(x, y - 2 * mm, money(st[k]))
    c.setFont("Arial-Bold", 10.5)
    c.drawString(x0, y - 12 * mm, debt_text(d(st["date_to"]), st["closing"]))
    c.showPage()
    c.save()
    return buf.getvalue()


def make_table_pdf(title: str, subtitle: str, columns: list[tuple[str, str, float]], rows: list[dict],
                   total: str = "") -> bytes:
    """Простой список для печати (A4, повторяющаяся шапка таблицы). columns: (ключ, заголовок, ширина в мм)."""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    from xml.sax.saxutils import escape

    _fonts()
    cell = ParagraphStyle("c", fontName="Arial", fontSize=9, leading=11)
    head = ParagraphStyle("h", fontName="Arial-Bold", fontSize=9, leading=11, textColor=colors.white)
    data = [[Paragraph(h, head) for _, h, _ in columns]]
    for r in rows:
        data.append([Paragraph(escape(str(r[k]) if r.get(k) is not None else ""), cell) for k, _, _ in columns])
    t = Table(data, colWidths=[w * mm for _, _, w in columns], repeatRows=1)
    t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1F6F5C")),
                           ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#BBBBBB")),
                           ("VALIGN", (0, 0), (-1, -1), "TOP"),
                           ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F3F6F5")])]))
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=12 * mm, rightMargin=12 * mm, topMargin=12 * mm,
                            bottomMargin=12 * mm, title=title)
    story = [Paragraph(escape(title), ParagraphStyle("t", fontName="Arial-Bold", fontSize=14, leading=18)),
             Paragraph(escape(subtitle), ParagraphStyle("s", fontName="Arial", fontSize=9.5, leading=13,
                                                textColor=colors.HexColor("#555555"))),
             Spacer(1, 4 * mm), t]
    if total:
        story += [Spacer(1, 3 * mm), Paragraph(escape(total), ParagraphStyle("f", fontName="Arial-Bold", fontSize=10))]

    def footer(canv, d):
        canv.setFont("Arial", 7.5)
        canv.setFillColor(colors.HexColor("#777777"))
        canv.drawRightString(A4[0] - 12 * mm, 7 * mm, f"стр. {d.page}")

    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return buf.getvalue()


_MONTHS_GEN = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября",
               "ноября", "декабря"]


def make_controller_pdf(houses: list[dict], controller: str, ym: str) -> bytes:
    """«Отчёт по абонентам. Контроллер» как в Municipal Service: каждый дом с новой страницы, итог и подпись."""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    from xml.sax.saxutils import escape

    _fonts()
    rounded = db.get_setting("round_tenge") == "1"
    money = lambda v: _fmt_money(v, rounded) if v else ""  # noqa: E731
    now = datetime.now()
    period = f"1 {_MONTHS_GEN[int(ym[5:7]) - 1]} {ym[:4]} г."
    made = f"{now.day} {_MONTHS_GEN[now.month - 1]} {now.year} г."
    director = f"{db.get_setting('company_director_title') or 'Директор'}"
    director_name = db.get_setting("company_director") or ""
    st_t = ParagraphStyle("t", fontName="Arial-Bold", fontSize=12.5, leading=16)
    st_s = ParagraphStyle("s", fontName="Arial", fontSize=9.5, leading=13)
    st_a = ParagraphStyle("a", fontName="Arial-Bold", fontSize=10.5, leading=14)
    # ширины в мм — вместе 186 (A4 минус поля 12 мм)
    cols = [("account", "Код\nабонента", 18), ("fio", "ФИО", 50), ("flat", "Кв-ра", 12), ("res", "Прож.", 10),
            ("charged", "Начис-\nлено", 19), ("recalc", "Пере-\nрасчёт", 18), ("paid", "Оплачено", 20),
            ("opening", "Дебет на\nначало", 20), ("closing", "Дебет\nтекущий", 19)]
    from reportlab.pdfbase.pdfmetrics import stringWidth

    def fit(s: str, width: float) -> str:
        """Обрезать текст под ширину колонки, чтобы не залезал на соседнюю."""
        if stringWidth(s, "Arial", 8.5) <= width:
            return s
        while s and stringWidth(s + "…", "Arial", 8.5) > width:
            s = s[:-1]
        return s.rstrip() + "…"

    story = []
    for i, h in enumerate(houses):
        if i:
            story.append(PageBreak())
        story += [Paragraph(escape(f"Отчёт по абонентам. Контроллер: {h.get('controller') or controller}"), st_t),
                  Table([[Paragraph(escape(f"Дата отчётного периода: {period}"), st_s),
                          Paragraph(escape(f"Дата формирования: {made}"), st_s)]], colWidths=[93 * mm, 93 * mm],
                        style=[("LEFTPADDING", (0, 0), (-1, -1), 0), ("ALIGN", (1, 0), (1, 0), "RIGHT")]),
                  Paragraph(escape(f"Адрес: {h['title']}"), st_a), Spacer(1, 2 * mm)]
        data = [[t for _, t, _ in cols]]
        for r in h["rows"]:
            data.append([r["account"], fit(r["fio"] or "", 47 * mm), r["flat"] or "", r["res_charged"] or r["residents"] or "",
                         money(r["charged"]), money(r["recalc"]), money(r["paid"]),
                         money(r["opening"]), money(r["closing"])])
        tt = h["tot"]
        data.append(["Итого:", f"абонентов: {len(h['rows'])}", "", "", money(tt["charged"]), money(tt["recalc"]),
                     money(tt["paid"]), money(tt["opening"]), money(tt["closing"])])
        t = Table(data, colWidths=[w * mm for _, _, w in cols], repeatRows=1)
        t.setStyle(TableStyle([
            ("FONT", (0, 0), (-1, -1), "Arial", 8.5),
            ("FONT", (0, 0), (-1, 0), "Arial-Bold", 8),
            ("FONT", (0, -1), (-1, -1), "Arial-Bold", 8.5),
            ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#888888")),
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#EEEEEE")),
            ("BACKGROUND", (0, -1), (-1, -1), colors.HexColor("#EEEEEE")),
            ("ALIGN", (0, 0), (-1, 0), "CENTER"), ("VALIGN", (0, 0), (-1, 0), "MIDDLE"),
            ("ALIGN", (2, 1), (3, -1), "CENTER"), ("ALIGN", (4, 1), (-1, -1), "RIGHT"),
            ("TOPPADDING", (0, 1), (-1, -1), 1.2), ("BOTTOMPADDING", (0, 1), (-1, -1), 1.2)]))
        story += [t, Spacer(1, 8 * mm),
                  Table([[director, "_______________", director_name]], colWidths=[50 * mm, 60 * mm, 76 * mm],
                        style=[("FONT", (0, 0), (-1, -1), "Arial", 10), ("LEFTPADDING", (0, 0), (-1, -1), 0)])]

    def footer(canv, d):
        canv.setFont("Arial", 7.5)
        canv.setFillColor(colors.HexColor("#777777"))
        canv.drawRightString(A4[0] - 12 * mm, 7 * mm, f"стр. {d.page}")

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=12 * mm, rightMargin=12 * mm, topMargin=10 * mm,
                            bottomMargin=12 * mm, title=f"Отчёт по абонентам — {controller}")
    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return buf.getvalue()
