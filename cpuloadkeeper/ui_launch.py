"""Opens the dashboard as an app window.

Order of preference: a native window (pywebview, if installed) -> Edge/Chrome/Chromium in app mode
(looks like a desktop app: no tabs, no address bar) -> the default browser.
"""
import os
import shutil
import subprocess
import sys
import webbrowser
from pathlib import Path

from .client import ServiceUnavailable, dashboard_url


def _app_mode_browser():
    if os.name == "nt":
        roots = [os.environ.get(v) for v in ("PROGRAMFILES(X86)", "PROGRAMFILES", "LOCALAPPDATA")]
        rels = [r"Microsoft\Edge\Application\msedge.exe", r"Google\Chrome\Application\chrome.exe",
                r"BraveSoftware\Brave-Browser\Application\brave.exe", r"Vivaldi\Application\vivaldi.exe",
                r"Chromium\Application\chrome.exe"]
        for r in roots:
            for rel in rels:
                if r and Path(r, rel).exists():
                    return str(Path(r, rel))
        return None
    for name in ("microsoft-edge", "google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "brave-browser"):
        p = shutil.which(name)
        if p:
            return p
    return None


def _profile_dir():
    base = os.environ.get("LOCALAPPDATA") if os.name == "nt" else os.path.join(Path.home(), ".cache")
    d = Path(base or Path.home()) / "CpuLoadKeeper" / "window"
    d.mkdir(parents=True, exist_ok=True)
    return str(d)


def open_dashboard(dev=None):
    try:
        url = dashboard_url(dev)
    except ServiceUnavailable as e:
        _error(str(e) + "\n\nStart it from the installer, or (developers) run:  python -m cpuloadkeeper service --dev")
        return 1
    try:
        import webview  # pywebview (optional)
        webview.create_window("CPU Load Keeper", url, width=1280, height=860, min_size=(900, 600))
        webview.start()
        return 0
    except Exception:
        pass
    exe = _app_mode_browser()
    if exe:
        subprocess.Popen([exe, f"--app={url}", f"--user-data-dir={_profile_dir()}", "--window-size=1280,860",
                          "--no-first-run", "--no-default-browser-check"],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return 0
    webbrowser.open(url)
    return 0


def _error(msg):
    print(msg, file=sys.stderr)
    try:
        import tkinter
        from tkinter import messagebox
        root = tkinter.Tk()
        root.withdraw()
        messagebox.showerror("CPU Load Keeper", msg)
        root.destroy()
    except Exception:
        pass
