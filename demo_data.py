"""Создаёт ВЫДУМАННЫЕ примеры файлов для проверки (папка demo/).
Настоящие форматы Kaspi / Halyk / BCC подстроим, когда будут реальные выписки.
"""
import os
import random
from datetime import datetime, timedelta

import openpyxl

random.seed(7)
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "demo")
os.makedirs(OUT, exist_ok=True)

SUR = ["Иванов", "Ахметов", "Петров", "Жумабаев", "Сидоров", "Нурланов", "Ким", "Смагулов", "Кузнецов", "Оспанов",
       "Попов", "Касымов", "Васильев", "Бекова", "Морозова", "Сейткали", "Волков", "Абенов", "Лебедева", "Тлеубаев"]
NAM = ["Алексей", "Айгерим", "Сергей", "Ерлан", "Ольга", "Дана", "Виктор", "Асель", "Наталья", "Мурат"]
STREETS = ["ул. Конституции Казахстана", "ул. Жамбыла", "ул. Пушкина", "ул. Абая", "ул. Букетова", "ул. Ауэзова"]

clients = []
for i in range(120):
    acc = str(100000 + i * 7)
    clients.append([acc, f"{random.choice(SUR)} {random.choice(NAM)}", f"г. Петропавловск, {random.choice(STREETS)}, д. {random.randint(1, 150)}, кв. {random.randint(1, 90)}",
                    f"+7 7{random.randint(0, 9)}{random.randint(10, 99)} {random.randint(100, 999)} {random.randint(10, 99)} {random.randint(10, 99)}",
                    random.randint(1, 6), round(random.choice([0, 0, 1200, 2400, 3600, 7800, 15600]) * 1.0, 2)])

wb = openpyxl.Workbook()
ws = wb.active
ws.append(["Выгрузка абонентов (пример, данные выдуманы)"])
ws.append([])
ws.append(["Лицевой счет", "ФИО абонента", "Адрес", "Телефон", "Кол-во проживающих", "Сальдо на 01.10.2026"])
for c in clients:
    ws.append(c)
wb.save(os.path.join(OUT, "Абоненты_пример.xlsx"))


def statement(bank, header, fmt_row, n, fname):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append([f"Реестр платежей {bank} (пример)"])
    ws.append(["ТОО Чистый Петропавловск"])
    ws.append([])
    ws.append(header)
    total = 0
    base = datetime(2026, 10, 1, 9, 0)
    for k in range(n):
        c = random.choice(clients)
        amt = random.choice([600, 1200, 1800, 2400, 3600])
        acc = c[0] if random.random() > 0.08 else str(random.randint(900000, 999999))  # часть — с ошибкой в ЛС
        dt = base + timedelta(days=random.randint(0, 11), minutes=random.randint(0, 600))
        ws.append(fmt_row(k + 1, acc, c[1], dt, amt))
        total += amt
    ws.append(["Итого", None, None, None, total])
    wb.save(os.path.join(OUT, fname))


statement("Kaspi", ["№", "Лицевой счет", "ФИО плательщика", "Дата и время платежа", "Сумма платежа"],
          lambda i, a, f, d, s: [i, a, f, d, s], 40, "Kaspi_реестр_пример.xlsx")
statement("Halyk", ["Дата операции", "Плательщик", "Назначение платежа", "Сумма", "Комиссия"],
          lambda i, a, f, d, s: [d.strftime("%d.%m.%Y"), f.upper(), f"Оплата за вывоз ТБО л/с {a}", f"{s:,.2f}".replace(",", " ").replace(".", ","), 0],
          30, "Halyk_выписка_пример.xlsx")
statement("BCC", ["N п/п", "Дата", "Лиц. счет", "ФИО", "Сумма, тг"],
          lambda i, a, f, d, s: [i, d.date(), int(a), f, float(s)], 25, "BCC_платежи_пример.xlsx")
print("Примеры созданы в", OUT)
