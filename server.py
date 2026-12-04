"""Запуск сервера. Запускается на ОДНОМ компьютере (лучше всегда включённом).
Остальные сотрудники открывают http://<IP этого компьютера>:8765
"""
import logging
import os
import socket

import uvicorn

PORT = int(os.environ.get("PLATEZHI_PORT") or 8765)

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s: %(message)s")
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
    except OSError:
        ip = "127.0.0.1"
    print("=" * 60)
    print(" Сервер «Платежи» запущен. Не закрывайте это окно.")
    print(f" На этом компьютере:      http://localhost:{PORT}")
    print(f" С других компьютеров:    http://{ip}:{PORT}")
    print("=" * 60)
    uvicorn.run("app.main:app", host="0.0.0.0", port=PORT, log_level="warning")
