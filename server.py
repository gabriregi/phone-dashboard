#!/usr/bin/env python3
"""Phone dashboard server: serve la pagina web, espone statistiche di sistema
e esegue SOLO le azioni definite in config.json (il client manda un id, mai comandi)."""
import ctypes
import json
import os
import platform
import shutil
import socket
import subprocess
import threading
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import psutil

ROOT = Path(__file__).resolve().parent
WEB = ROOT / "web"
CONFIG = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
PORT = int(CONFIG.get("port", 8765))
IS_WIN = platform.system() == "Windows"
BUTTONS = {b["id"]: b for b in CONFIG["buttons"]}

# ---------- statistiche (campionate in background, 1 Hz) ----------
state = {
    "cpu": 0.0, "cores": psutil.cpu_count(logical=True),
    "ram": 0.0, "ram_used": 0.0, "ram_total": 0.0,
    "disk": 0.0, "net_down": 0.0, "net_up": 0.0,
    "gpu": None, "gpu_temp": None, "gpu_mem_used": None, "gpu_mem_total": None,
}
NVSMI = shutil.which("nvidia-smi")


def read_gpu():
    try:
        flags = 0x08000000 if IS_WIN else 0  # CREATE_NO_WINDOW
        out = subprocess.check_output(
            [NVSMI, "--query-gpu=utilization.gpu,temperature.gpu,memory.used,memory.total",
             "--format=csv,noheader,nounits"],
            text=True, timeout=2, creationflags=flags,
        ).splitlines()[0]
        u, t, mu, mt = [float(x) for x in out.split(",")]
        return u, t, mu / 1024, mt / 1024
    except Exception:
        return None


def sampler():
    psutil.cpu_percent(None)
    last = psutil.net_io_counters()
    t0 = time.time()
    tick = 0
    while True:
        time.sleep(1)
        now = time.time()
        n = psutil.net_io_counters()
        dt = max(now - t0, 1e-3)
        vm = psutil.virtual_memory()
        state["cpu"] = psutil.cpu_percent(None)
        state["ram"] = vm.percent
        state["ram_used"] = vm.used / 2**30
        state["ram_total"] = vm.total / 2**30
        state["net_down"] = (n.bytes_recv - last.bytes_recv) / dt
        state["net_up"] = (n.bytes_sent - last.bytes_sent) / dt
        last, t0 = n, now
        if tick % 5 == 0:
            try:
                state["disk"] = psutil.disk_usage(os.path.abspath(os.sep)).percent
            except Exception:
                pass
        if NVSMI and tick % 2 == 0:
            g = read_gpu()
            if g:
                state["gpu"], state["gpu_temp"], state["gpu_mem_used"], state["gpu_mem_total"] = g
        tick += 1


# ---------- azioni ----------
VK = {"play_pause": 0xB3, "next": 0xB0, "prev": 0xB1, "mute": 0xAD,
      "vol_down": 0xAE, "vol_up": 0xAF, "win": 0x5B, "shift": 0x10,
      "ctrl": 0x11, "alt": 0x12, "d": 0x44, "s": 0x53, "l": 0x4C, "e": 0x45}


def press(keys):
    u = ctypes.windll.user32
    for k in keys:
        u.keybd_event(VK[k], 0, 0, 0)
    for k in reversed(keys):
        u.keybd_event(VK[k], 0, 2, 0)


def run_action(btn):
    if not IS_WIN:
        raise RuntimeError("azioni disponibili solo su Windows")
    t = btn["type"]
    if t == "keys":
        press(btn["keys"])
    elif t == "lock":
        ctypes.windll.user32.LockWorkStation()
    elif t == "open":
        os.startfile(os.path.expanduser(btn["target"]))
    else:
        raise ValueError(f"tipo sconosciuto: {t}")


# ---------- HTTP ----------
class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *a, **kw):
        super().__init__(*a, directory=str(WEB), **kw)

    def log_message(self, *a):
        pass

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def _json(self, obj, code=200):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.startswith("/api/stats"):
            return self._json(state)
        if self.path.startswith("/api/buttons"):
            return self._json([{k: b[k] for k in ("id", "label", "icon")} for b in CONFIG["buttons"]])
        return super().do_GET()

    def do_POST(self):
        if not self.path.startswith("/api/action"):
            return self._json({"ok": False, "error": "not found"}, 404)
        try:
            n = min(int(self.headers.get("Content-Length", 0)), 1024)
            bid = json.loads(self.rfile.read(n) or b"{}").get("id")
            if bid not in BUTTONS:
                return self._json({"ok": False, "error": "azione sconosciuta"}, 400)
            run_action(BUTTONS[bid])
            return self._json({"ok": True})
        except Exception as e:
            return self._json({"ok": False, "error": str(e)}, 500)


def lan_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except Exception:
        return "127.0.0.1"
    finally:
        s.close()


if __name__ == "__main__":
    threading.Thread(target=sampler, daemon=True).start()
    print(f"\n  Dashboard attiva. Sull'iPhone apri Safari su:\n\n      http://{lan_ip()}:{PORT}\n")
    print("  (Windows chiede il permesso del firewall al primo avvio: consenti solo rete Privata)\n")
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
