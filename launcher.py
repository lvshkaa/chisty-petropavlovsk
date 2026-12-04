"""Общие функции запуска: открыть окно программы, найти сервер в сети."""
import json
import os
import socket
import subprocess
import urllib.request
import webbrowser

HTTP_PORT = 8765
DISCOVERY_PORT = 8766

EDGE_PATHS = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\Edge\Application\msedge.exe"),
]
CHROME_PATHS = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
]


def open_app(url: str):
    """Открывает программу отдельным окном (без адресной строки), как обычное приложение."""
    for exe in EDGE_PATHS + CHROME_PATHS:
        if os.path.exists(exe):
            profile = os.path.join(os.environ.get("LOCALAPPDATA", "."), "Platezhi", "window")
            subprocess.Popen([exe, f"--app={url}", f"--user-data-dir={profile}", "--window-size=1400,900",
                              "--no-first-run", "--no-default-browser-check"])
            return
    webbrowser.open(url)


def ping(host: str, timeout: float = 2.0, port: int = HTTP_PORT) -> bool:
    try:
        with urllib.request.urlopen(f"http://{host}:{port}/api/ping", timeout=timeout) as r:
            return json.loads(r.read()).get("app") == "platezhi"
    except Exception:  # noqa: BLE001
        return False


def discover(timeout: float = 2.5) -> str | None:
    """Ищет главный компьютер в локальной сети (широковещательный запрос)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    s.settimeout(timeout)
    try:
        for _ in range(2):
            s.sendto(b"PLATEZHI?", ("255.255.255.255", DISCOVERY_PORT))
            try:
                data, addr = s.recvfrom(64)
                if data.startswith(b"PLATEZHI:"):
                    return addr[0]
            except socket.timeout:
                continue
    except OSError:
        return None
    finally:
        s.close()
    return None


def local_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except OSError:
        return "127.0.0.1"
