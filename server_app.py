"""Сервер «Платежи» для установленной версии: работает в фоне, значок возле часов."""
import logging
import os
import sys
import threading
import time

# В оконной сборке нет консоли — перенаправляем вывод, иначе логирование падает.
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w")

import uvicorn  # noqa: E402

import launcher  # noqa: E402
from app import db  # noqa: E402

PORT = int(os.environ.get("PLATEZHI_PORT") or launcher.HTTP_PORT)   # другой порт — только для проверок


def message(text: str, title: str = "Платежи"):
    import ctypes
    ctypes.windll.user32.MessageBoxW(None, text, title, 0x40)


def main():
    os.makedirs(db.DATA_DIR, exist_ok=True)
    logging.basicConfig(filename=os.path.join(db.DATA_DIR, "server.log"), level=logging.INFO,
                        format="%(asctime)s %(name)s: %(message)s", encoding="utf-8")

    if launcher.ping("127.0.0.1", 1, PORT):      # уже запущен — просто открываем окно
        if "--silent" not in sys.argv:
            launcher.open_app(f"http://localhost:{PORT}")
        return

    from app.main import app
    server = uvicorn.Server(uvicorn.Config(app, host="0.0.0.0", port=PORT, log_config=None, log_level="warning"))
    t = threading.Thread(target=server.run, daemon=True)
    t.start()

    import pystray
    from PIL import Image

    ico = os.path.join(getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__))), "icon.ico")
    image = Image.open(ico) if os.path.exists(ico) else Image.new("RGB", (64, 64), (31, 111, 92))
    ip = launcher.local_ip()

    def open_app(*_):
        launcher.open_app(f"http://localhost:{PORT}")

    def open_data(*_):
        os.startfile(db.DATA_DIR)

    def do_backup(*_):
        try:
            message(f"Резервная копия сохранена:\n{db.backup()}")
        except Exception as e:  # noqa: BLE001
            message(f"Не удалось сделать копию: {e}")

    def stop(icon, *_):
        if ctypes_confirm("Остановить сервер?\n\nПока сервер остановлен, почта не проверяется "
                          "и сотрудники не смогут работать в программе."):
            server.should_exit = True
            icon.stop()

    menu = pystray.Menu(
        pystray.MenuItem("Открыть программу", open_app, default=True),
        pystray.MenuItem(f"Адрес для других ПК: http://{ip}:{PORT}", None, enabled=False),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Открыть папку с данными", open_data),
        pystray.MenuItem("Сделать резервную копию сейчас", do_backup),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Остановить сервер", stop),
    )
    icon = pystray.Icon("platezhi", image, "Платежи — сервер работает", menu)
    if "--silent" not in sys.argv:
        def open_when_ready():
            # после обновления база может перестраиваться до минуты — открываем окно, когда сервер ответит
            for _ in range(180):
                if launcher.ping("127.0.0.1", 1, PORT):
                    break
                time.sleep(1)
            open_app()
        threading.Thread(target=open_when_ready, daemon=True).start()
    icon.run()


def ctypes_confirm(text: str) -> bool:
    import ctypes
    return ctypes.windll.user32.MessageBoxW(None, text, "Платежи", 0x4 | 0x30) == 6


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # noqa: BLE001
        logging.exception("Сбой сервера")
        message(f"Не удалось запустить сервер:\n{e}\n\nПодробности в файле server.log в папке данных.")
