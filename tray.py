"""
BMD CCU tray app: runs the web CCU in the background with an icon in the
Windows taskbar notification area. This is the entry point for BMD-CCU.exe.

    python tray.py              # normal (tray icon)
    python tray.py --no-tray    # headless, e.g. to test a build
"""
import argparse
import logging
import os
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from logging.handlers import RotatingFileHandler

import server
from icon import draw_icon

APP_NAME = "BMD CCU"
LOG_FILE = server.CONFIG_DIR / "ccu.log"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
log = logging.getLogger("ccu")


# ---------------------------------------------------------------- helpers

def setup_logging():
    # A windowed exe has no console: stdout/stderr are None, so give them somewhere to go.
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w")
    server.CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(LOG_FILE, maxBytes=1_000_000, backupCount=2, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(handler)
    if sys.stderr and not getattr(sys, "frozen", False):
        root.addHandler(logging.StreamHandler())


def lan_ip():
    """Best guess at this machine's address on the production network."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))      # no packet is sent
            return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"


def copy_to_clipboard(text):
    if sys.platform == "win32":
        subprocess.run("clip", input=text.encode("utf-16le"), check=False,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    elif sys.platform == "darwin":
        subprocess.run("pbcopy", input=text.encode(), check=False)


def open_path(path):
    if sys.platform == "win32":
        os.startfile(path)                                    # noqa: S606
    elif sys.platform == "darwin":
        subprocess.run(["open", str(path)], check=False)
    else:
        subprocess.run(["xdg-open", str(path)], check=False)


def launch_command():
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}"'
    pyw = sys.executable.replace("python.exe", "pythonw.exe")
    return f'"{pyw}" "{os.path.abspath(__file__)}"'


def autostart_enabled():
    if sys.platform != "win32":
        return False
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.QueryValueEx(k, APP_NAME)
            return True
    except OSError:
        return False


def set_autostart(on):
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if on:
            winreg.SetValueEx(k, APP_NAME, 0, winreg.REG_SZ, launch_command())
        else:
            try:
                winreg.DeleteValue(k, APP_NAME)
            except OSError:
                pass


# ---------------------------------------------------------------- tray

class TrayApp:
    def __init__(self, cfg):
        self.cfg = cfg
        self.port = int(cfg.get("port", 8080))
        self.status = (False, "starting")
        self.icon = None
        self.srv = server.ServerThread(cfg, on_status=self.on_status)

    @property
    def local_url(self):
        return f"http://localhost:{self.port}/"

    @property
    def lan_url(self):
        return f"http://{lan_ip()}:{self.port}/"

    def on_status(self, ok, info):          # called from the server thread
        self.status = (ok, info)
        if self.icon:
            try:
                self.icon.icon = draw_icon(64, "ok" if ok else "bad")
                self.icon.title = f"{APP_NAME} - {info}"[:127]
                self.icon.update_menu()
            except Exception:                 # icon not running yet / already gone
                log.debug("tray update skipped", exc_info=True)

    def start_server(self):
        self.srv.start()
        self.srv.ready.wait(10)
        return self.srv.error

    # menu actions
    def open_ui(self, *_):
        webbrowser.open(self.local_url)

    def open_settings(self, *_):
        webbrowser.open(self.local_url + "#settings")

    def find_camera(self, *_):
        webbrowser.open(self.local_url + "#scan")

    def copy_lan(self, *_):
        copy_to_clipboard(self.lan_url)
        if self.icon and self.icon.HAS_NOTIFICATION:
            self.icon.notify(f"{self.lan_url}\nOpen this on a tablet or phone on the same network.", "Address copied")

    def toggle_autostart(self, *_):
        set_autostart(not autostart_enabled())

    def open_log(self, *_):
        open_path(LOG_FILE)

    def quit(self, *_):
        self.srv.stop()
        self.icon.stop()

    def run(self):
        import pystray
        from pystray import Menu, MenuItem as Item

        def status_text(_):
            ok, info = self.status
            cam = "demo mode" if self.cfg.get("mock") else (self.cfg.get("camera") or "no camera")
            return f"{'●' if ok else '○'} {cam}: {info}"[:80]

        menu = Menu(
            Item("Open CCU", self.open_ui, default=True),
            Item(status_text, None, enabled=False),
            Menu.SEPARATOR,
            Item("Find camera on network...", self.find_camera),
            Item("Camera settings...", self.open_settings),
            Item(lambda _: f"Copy network address ({lan_ip()}:{self.port})", self.copy_lan),
            Item("Start with Windows", self.toggle_autostart,
                 checked=lambda _: autostart_enabled(), visible=sys.platform == "win32"),
            Item("Open log file", self.open_log),
            Menu.SEPARATOR,
            Item("Quit", self.quit),
        )
        ok, info = self.status
        self.icon = pystray.Icon("bmd-ccu", draw_icon(64, "ok" if ok else "bad"),
                                 f"{APP_NAME} - {info}"[:127], menu)

        def setup(icon):
            icon.visible = True
            if not self.cfg.get("camera") and not self.cfg.get("mock"):
                self.find_camera()            # first run: scan for the camera

        self.icon.run(setup=setup)


def already_running(port):
    """True if something is already listening on our port (probably another copy of us)."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


def main():
    p = argparse.ArgumentParser(description="BMD CCU tray app")
    p.add_argument("--no-tray", action="store_true", help="run without the tray icon")
    p.add_argument("--mock", action="store_true", help="demo mode (overrides saved setting for this run)")
    p.add_argument("--port", type=int, help="web port (saved for next time)")
    args = p.parse_args()

    setup_logging()
    cfg = server.load_config()
    if args.port:
        cfg["port"] = args.port
        server.save_config(cfg)
    if args.mock:
        cfg["mock"] = True
    port = int(cfg.get("port", 8080))
    log.info("starting %s on port %d (settings: %s)", APP_NAME, port, server.CONFIG_FILE)

    if already_running(port):
        log.info("port %d already in use - opening the existing CCU instead", port)
        webbrowser.open(f"http://localhost:{port}/")
        return

    app = TrayApp(cfg)
    err = app.start_server()
    if err:
        log.error("could not start web server on port %d: %s", port, err)
        if sys.platform == "win32" and not args.no_tray:
            import ctypes
            ctypes.windll.user32.MessageBoxW(
                None, f"Could not start the CCU web server on port {port}:\n{err}\n\n"
                      f"Change \"port\" in {server.CONFIG_FILE} or close whatever is using it.",
                APP_NAME, 0x10)
        sys.exit(1)

    if args.no_tray:
        log.info("running headless at %s (Ctrl+C to stop)", app.lan_url)
        try:
            while app.srv.is_alive():
                time.sleep(0.5)
        except KeyboardInterrupt:
            app.srv.stop()
        return
    app.run()


if __name__ == "__main__":
    main()
