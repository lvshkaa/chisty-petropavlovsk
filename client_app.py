"""Ярлык «Платежи» на рабочем месте: находит сервер в сети и открывает окно программы."""
import json
import os
import sys

import launcher

CFG_DIR = os.path.join(os.environ.get("APPDATA", "."), "Platezhi")
CFG = os.path.join(CFG_DIR, "client.json")
# адрес, указанный при установке (необязательно)
INSTALL_CFG = os.path.join(os.path.dirname(os.path.abspath(sys.executable if getattr(sys, "frozen", False) else __file__)),
                           "server.txt")


def load_saved() -> list[str]:
    hosts = []
    for path, reader in ((CFG, lambda f: json.load(f).get("server", "")), (INSTALL_CFG, lambda f: f.read().strip())):
        try:
            with open(path, encoding="utf-8") as f:
                h = reader(f)
                if h and h not in hosts:
                    hosts.append(h)
        except (OSError, ValueError):
            pass
    return hosts


def _local_server() -> bool:
    """На этом же компьютере установлен сервер (папка server рядом с ярлыком)."""
    here = os.path.dirname(os.path.abspath(sys.executable if getattr(sys, "frozen", False) else __file__))
    return os.path.exists(os.path.join(here, "server", "PlatezhiServer.exe"))


def save(host: str):
    os.makedirs(CFG_DIR, exist_ok=True)
    with open(CFG, "w", encoding="utf-8") as f:
        json.dump({"server": host}, f)


def ask_host() -> str | None:
    import tkinter as tk
    from tkinter import simpledialog
    root = tk.Tk()
    root.withdraw()
    h = simpledialog.askstring(
        "Платежи",
        "Не удалось найти главный компьютер с программой автоматически.\n\n"
        "Проверьте, что он включён и подключён к той же сети.\n"
        "Или введите его адрес (показан в меню значка «Платежи» возле часов на главном компьютере),\n"
        "например 192.168.1.10:",
        parent=root)
    root.destroy()
    return (h or "").strip().replace("http://", "").split(":")[0].strip("/") or None


def wait_with_splash(hosts: list[str], seconds: int = 90) -> str | None:
    """Окно «Подключаюсь к серверу…»: сервер может запускаться или обновляться. Возвращает адрес, который ответил."""
    import threading
    import tkinter as tk
    found = {"host": None, "done": False}

    def worker():
        import time
        for _ in range(seconds // 3):
            for h in hosts:
                if launcher.ping(h, 2):
                    found["host"] = h
                    found["done"] = True
                    return
            time.sleep(1)
        found["done"] = True

    root = tk.Tk()
    root.title("Платежи")
    root.resizable(False, False)
    root.attributes("-topmost", True)
    tk.Label(root, text="Подключаюсь к серверу «Платежи»…", font=("Segoe UI", 12, "bold"), padx=30, pady=(16)).pack()
    tk.Label(root, text="Если сервер только что включили или он обновляется,\nэто может занять до минуты.",
             font=("Segoe UI", 10), fg="#555", padx=30).pack()
    tk.Button(root, text="Отмена", command=root.destroy, padx=14).pack(pady=14)
    root.update_idletasks()
    w, h = root.winfo_width(), root.winfo_height()
    root.geometry(f"+{(root.winfo_screenwidth() - w) // 2}+{(root.winfo_screenheight() - h) // 3}")
    threading.Thread(target=worker, daemon=True).start()

    def poll():
        if found["done"]:
            root.destroy()
        else:
            root.after(300, poll)
    poll()
    root.mainloop()
    return found["host"]


def main():
    saved = load_saved()
    for h in saved + ["127.0.0.1"]:
        if launcher.ping(h):
            save(h) if h != "127.0.0.1" else None
            return launcher.open_app(f"http://{h}:{launcher.HTTP_PORT}")
    # сервер уже находили раньше — он, скорее всего, ещё запускается: ждём с окном «Подключаюсь…»
    h = wait_with_splash(saved + ["127.0.0.1"]) if saved or os.path.exists(INSTALL_CFG) or _local_server() else None
    if h:
        return launcher.open_app(f"http://{h}:{launcher.HTTP_PORT}")
    h = launcher.discover()
    while not h or not launcher.ping(h):
        h = ask_host()
        if h is None:
            return
        if not launcher.ping(h):
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, f"По адресу {h} программа не отвечает.", "Платежи", 0x30)
            h = None
    save(h)
    launcher.open_app(f"http://{h}:{launcher.HTTP_PORT}")


if __name__ == "__main__":
    main()
