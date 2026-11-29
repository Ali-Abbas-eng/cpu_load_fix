"""Opens the dashboard as an app window.

The window opens immediately with a "Starting…" screen, makes sure the service is running (starting
it if needed) and then shows the dashboard - or a plain-language diagnosis if the service cannot run.
Window: native (pywebview) if available -> Edge/Chrome/Brave/Vivaldi app mode -> default browser.
"""
import html
import os
import shutil
import subprocess
import sys
import threading
import webbrowser
from pathlib import Path

from .client import dashboard_url, diagnostics, ensure_service

_PAGE = """<!doctype html><html><head><meta charset="utf-8"><title>CPU Load Keeper</title><style>
body{{margin:0;height:100vh;display:grid;place-items:center;font:15px/1.5 "Segoe UI",system-ui,sans-serif;background:#f3f3f3;color:#1b1b1b}}
@media (prefers-color-scheme:dark){{body{{background:#1c1c1c;color:#f3f3f3}} .card{{background:#2b2b2b!important}} pre{{background:#1c1c1c!important}}}}
.card{{background:#fff;border-radius:12px;padding:32px 36px;max-width:760px;box-shadow:0 8px 32px rgba(0,0,0,.12)}}
h1{{font-size:22px;margin:0 0 8px}} .spin{{width:28px;height:28px;border:3px solid rgba(0,95,184,.2);border-top-color:#005fb8;border-radius:50%;animation:s .8s linear infinite;margin-bottom:16px}}
@keyframes s{{to{{transform:rotate(360deg)}}}} pre{{background:#f3f3f3;padding:12px;border-radius:8px;max-height:320px;overflow:auto;font-size:12px;white-space:pre-wrap}}
.muted{{opacity:.7}}</style></head><body><div class="card">{body}</div></body></html>"""


def _waiting(msg):
    return _PAGE.format(body=f'<div class="spin"></div><h1>CPU Load Keeper</h1><div class="muted">{html.escape(msg)}</div>')


def _failure(msg, dev):
    repair = ('Run the installer again to repair it (it keeps your reports):<br><code>irm https://raw.githubusercontent.com/'
              'Ali-Abbas-eng/cpu_load_fix/main/install.ps1 | iex</code>') if os.name == "nt" else \
             ('Run the installer again to repair it (it keeps your reports):<br><code>curl -fsSL https://raw.githubusercontent.com/'
              'Ali-Abbas-eng/cpu_load_fix/main/install.sh | sudo bash</code>')
    return _PAGE.format(body=f'<h1>CPU Load Keeper could not start</h1><p>{html.escape(msg)}</p><p>{repair}</p>'
                             f'<details><summary>Technical details</summary><pre>{html.escape(diagnostics(dev))}</pre></details>')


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
        import webview  # pywebview: native window (WebView2 on Windows)
    except Exception:
        webview = None
    if webview is not None:
        try:
            win = webview.create_window("CPU Load Keeper", html=_waiting("Connecting to the service…"),
                                        width=1280, height=860, min_size=(900, 600))

            def work():
                # content sent before the first page finished loading gets lost - wait for it
                try:
                    win.events.loaded.wait(15)
                except Exception:
                    import time
                    time.sleep(1.5)
                ok, msg = ensure_service(dev, progress=lambda m: win.load_html(_waiting(m)))
                if ok:
                    win.load_url(dashboard_url(dev))
                else:
                    win.load_html(_failure(msg, dev))
            webview.start(work)
            return 0
        except Exception:
            pass     # no usable web engine - fall back to a browser window

    ok, msg = ensure_service(dev)
    if not ok:
        _error(msg + "\n\nRun the CPU Load Keeper installer again to repair it (your reports are kept).\n\n"
               + diagnostics(dev, lines=12))
        return 1
    url = dashboard_url(dev)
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
    if os.name == "nt":
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, msg, "CPU Load Keeper", 0x10)
        return
    for cmd in (["zenity", "--error", "--no-wrap", "--title=CPU Load Keeper", f"--text={msg}"],
                ["kdialog", "--title", "CPU Load Keeper", "--error", msg],
                ["notify-send", "CPU Load Keeper", msg]):
        if shutil.which(cmd[0]):
            subprocess.run(cmd)
            return
