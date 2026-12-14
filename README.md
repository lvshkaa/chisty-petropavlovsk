# Payments — automatic payment matching for a waste-collection company

Desktop + LAN web app for **Chisty Petropavlovsk**, a waste-collection company in Petropavlovsk, Kazakhstan.
It is used by the client's staff every day.

**Result: manual payment entry is gone. This saves the team 2–3 hours of work every day.**

## The problem

Residents pay through five channels (Kaspi, Halyk, BCC, Kazpost, Kassa24). Each bank sends statements and
registers by email in its own format: xls, xlsx, pdf, html, sometimes inside password-protected archives.
Staff used to copy every payment by hand into the old billing program and attach it to the resident's account.

## What the app does

- **Collects statements automatically.** It reads the mailbox over IMAP, unpacks zip/7z archives and detects which bank a file came from.
- **Parses every bank format.** It finds the right columns by their header words (account number, payer name, date, amount, purpose) instead of fixed positions, so a new layout does not break it.
- **Matches each payment to a resident and a month.** When the account number is wrong, it suggests the most likely residents from four signals:
  - the same wrong number was matched by hand before;
  - the same payer paid for this resident before;
  - the number is one typo away (missing, extra or swapped digit);
  - the payer's name matches the resident's name.
- **Billing like the old system.** Charges are residents × tariff, split by days when the number of residents changes mid-month. It also handles recalculations, debts, account statements and PDF receipts.
- **Bank reconciliation.** It compares the sum of bank registers with the money that actually reached the company account, taking bank fees and transfer delays into account.
- **Several workplaces.** One computer is the server, the others connect over the local network.
- **Ready for non-technical users.** Windows installer (PyInstaller + Inno Setup), daily backups, and auto-update that checks a sha256, backs up the database and rolls back if the update fails.
- **Monitoring.** Server problems and a monthly report go to me in Telegram. Only technical data is sent, never residents' names, addresses or accounts.
- **Migration.** The full resident database was imported from the previous program, Municipal Service on SQL Server (`tools/import_ms.py`, `tools/go_live.py`).

## Stack

Python · FastAPI · SQLite · openpyxl / xlrd / pdfplumber (bank files) · reportlab (PDF) ·
vanilla JS frontend · PyInstaller + Inno Setup · IMAP · Telegram Bot API

## Run the demo

```bash
pip install -r requirements.txt
python server.py
```

Open http://localhost:8765 and log in with `admin` / `admin`.

The `demo/` folder has sample bank statements with **made-up data** (created by `demo_data.py`).
Upload them to see how payments are parsed and matched.

Real resident data and bank statements are not in this repository.

Staff instructions (in Russian): [ИНСТРУКЦИЯ.md](ИНСТРУКЦИЯ.md)
