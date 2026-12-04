"""ВЫДУМАННЫЕ PDF-выписки для проверки (папка demo/): с рамками, без рамок и «скан»."""
import os
import random
from datetime import datetime, timedelta

from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas
from reportlab.platypus import SimpleDocTemplate, Paragraph, Table, TableStyle, Spacer
from reportlab.lib.styles import ParagraphStyle

random.seed(11)
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "demo")
FONTS = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
pdfmetrics.registerFont(TTFont("Arial", os.path.join(FONTS, "arial.ttf")))
pdfmetrics.registerFont(TTFont("Arial-Bold", os.path.join(FONTS, "arialbd.ttf")))
title = ParagraphStyle("t", fontName="Arial-Bold", fontSize=13, spaceAfter=4)
norm = ParagraphStyle("n", fontName="Arial", fontSize=9)

NAMES = ["Иванов Алексей", "Ахметова Айгерим", "Петров Сергей", "Жумабаев Ерлан", "Ким Наталья", "Оспанов Мурат",
         "Смагулов Виктор", "Бекова Асель", "Морозова Ольга", "Абенов Дана"]


def rows(n):
    base = datetime(2026, 10, 1, 9, 0)
    out = []
    for i in range(n):
        acc = str(100000 + random.randint(0, 119) * 7)
        d = base + timedelta(days=random.randint(0, 11), minutes=random.randint(0, 600))
        out.append((i + 1, acc, random.choice(NAMES), d, random.choice([600, 1200, 1800, 2400])))
    return out


def money(v):
    return f"{v:,.2f}".replace(",", " ").replace(".", ",")


# 1) Kaspi: таблица с рамками, 2 страницы
data = rows(60)
doc = SimpleDocTemplate(os.path.join(OUT, "Kaspi_реестр_пример.pdf"), pagesize=A4, leftMargin=15 * mm, rightMargin=15 * mm)
tbl = [["№", "Лицевой счет", "ФИО плательщика", "Дата и время платежа", "Сумма платежа"]] + \
      [[i, a, f, d.strftime("%d.%m.%Y %H:%M"), money(s)] for i, a, f, d, s in data] + \
      [["Итого", "", "", "", money(sum(r[4] for r in data))]]
t = Table(tbl, repeatRows=1, colWidths=[12 * mm, 30 * mm, 55 * mm, 45 * mm, 35 * mm])
t.setStyle(TableStyle([("FONT", (0, 0), (-1, -1), "Arial", 9), ("FONT", (0, 0), (-1, 0), "Arial-Bold", 9),
                       ("GRID", (0, 0), (-1, -1), 0.5, "#999999"), ("ALIGN", (4, 0), (4, -1), "RIGHT")]))
doc.build([Paragraph("АО «Kaspi Bank» — Реестр платежей (пример, данные выдуманы)", title),
           Paragraph("Получатель: ТОО Чистый Петропавловск. Период: 01.10.2026 — 12.10.2026", norm), Spacer(1, 6), t])

# 2) Halyk: таблица без рамок, ЛС внутри назначения платежа
data = rows(25)
c = canvas.Canvas(os.path.join(OUT, "Halyk_выписка_пример.pdf"), pagesize=A4)
c.setFont("Arial-Bold", 13)
c.drawString(20 * mm, 280 * mm, "Halyk Bank — Выписка по счёту (пример)")
c.setFont("Arial-Bold", 9)
y = 265 * mm
cols = [20, 45, 95, 175]
for x, h in zip(cols, ["Дата операции", "Плательщик", "Назначение платежа", "Сумма"]):
    c.drawString(x * mm, y, h)
c.setFont("Arial", 9)
for i, a, f, d, s in data:
    y -= 6 * mm
    c.drawString(cols[0] * mm, y, d.strftime("%d.%m.%Y"))
    c.drawString(cols[1] * mm, y, f.upper())
    c.drawString(cols[2] * mm, y, f"Оплата за вывоз ТБО л/с {a}")
    c.drawRightString(195 * mm, y, money(s))
c.save()

# 3) «Скан»: только картинка, без текста
from PIL import Image, ImageDraw  # noqa: E402
img = Image.new("RGB", (1240, 1754), "white")
dr = ImageDraw.Draw(img)
for k in range(30):
    dr.line((100, 200 + k * 40, 1140, 200 + k * 40), fill=(180, 180, 180))
img_path = os.path.join(OUT, "_scan.png")
img.save(img_path)
c = canvas.Canvas(os.path.join(OUT, "Скан_выписки_пример.pdf"), pagesize=A4)
c.drawImage(img_path, 0, 0, *A4)
c.save()
os.remove(img_path)
print("PDF-примеры созданы в", OUT)
