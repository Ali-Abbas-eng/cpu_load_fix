"""Tray icon (runs in the user's session; the load itself runs in the background service)."""
import subprocess
import sys
import threading
import time

from .client import ServiceUnavailable, call

GREEN, ORANGE, RED, GREY, BLUE = (16, 124, 16), (202, 80, 16), (196, 43, 28), (110, 110, 110), (0, 95, 184)


def make_icon(text, color, cores=0, size=64):
    from PIL import Image, ImageDraw, ImageFont
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((0, 0, size - 1, size - 1), radius=size // 5, fill=color + (255,))
    font = None
    for name in ("segoeuib.ttf", "arialbd.ttf", "DejaVuSans-Bold.ttf", "LiberationSans-Bold.ttf"):
        try:
            font = ImageFont.truetype(name, int(size * (0.56 if len(text) <= 2 else 0.42)))
            break
        except OSError:
            continue
    font = font or ImageFont.load_default()
    box = d.textbbox((0, 0), text, font=font)
    w, h = box[2] - box[0], box[3] - box[1]
    d.text(((size - w) / 2 - box[0], (size - h) / 2 - box[1] - size * 0.05), text, font=font, fill="white")
    n = min(cores, 8)
    if n:
        tw = (size - 8) / 8
        for i in range(n):
            x = 4 + i * tw
            d.rectangle((x + 1, size - 8, x + tw - 2, size - 4), fill="white")
    return img


class Tray:
    def __init__(self, dev=None):
        import pystray
        self.pystray = pystray
        self.dev = dev
        self.status = None
        self.error = None
        self.seen_notice = None
        self.key = None
        M = pystray.MenuItem
        self.icon = pystray.Icon("cpuloadkeeper", make_icon("…", GREY), "CPU Load Keeper", menu=pystray.Menu(
            M("Open dashboard", self.open_dashboard, default=True),
            M("Start protection", self.start_protection, visible=lambda i: self.status is None),
            M(lambda i: self._line(0), None, enabled=False),
            M(lambda i: self._line(1), None, enabled=False),
            M(lambda i: self._line(2), None, enabled=False),
            pystray.Menu.SEPARATOR,
            M("I just had a freeze (raise load)", lambda: self._post("/api/freeze")),
            M("Raise load one step", lambda: self._post("/api/escalate")),
            M("Lower load one step", lambda: self._post("/api/stepdown")),
            M(lambda i: "Resume load" if self.status and self.status.get("paused_until") else "Pause load for 30 minutes",
              self.toggle_pause),
            pystray.Menu.SEPARATOR,
            M("Hide tray icon (service keeps running)", self.quit),
        ))

    def _line(self, n):
        s = self.status
        if not s:
            return ["Service not running", self.error or "", ""][n] or " "
        lines = [f"Keeping {s['level_name']}  ({s['mode'].replace('_', '-')})",
                 f"CPU {s['cpu_total']:.0f}%  ·  stalls {s['stalls']}  ·  freezes {s['total_freezes']}",
                 "Last report " + (s["last_report"][11:16] if s.get("last_report") else "pending")]
        return lines[n]

    def _post(self, path, body=None):
        try:
            call("POST", path, body or {}, dev=self.dev)
        except (ServiceUnavailable, RuntimeError) as e:
            self.icon.notify(str(e), "CPU Load Keeper")

    def start_protection(self):
        def run():
            from .client import ensure_service
            ok, msg = ensure_service(self.dev)
            self.icon.notify("Protection is running." if ok else msg, "CPU Load Keeper")
        threading.Thread(target=run, daemon=True).start()

    def toggle_pause(self):
        if self.status and self.status.get("paused_until"):
            self._post("/api/resume")
        else:
            self._post("/api/pause", {"minutes": 30})

    def open_dashboard(self):
        args = [sys.executable, "-m", "cpuloadkeeper", "dashboard"] + (["--dev"] if self.dev else [])
        subprocess.Popen(args, creationflags=0x08000000 if sys.platform == "win32" else 0)

    def quit(self):
        self.icon.stop()

    def poll(self):
        while True:
            try:
                s = call("GET", "/api/status?samples=0", dev=self.dev, timeout=5)
                self.status, self.error = s, None
                if self.seen_notice is None:
                    self.seen_notice = s.get("notice_seq", 0)
                elif s.get("notice_seq", 0) > self.seen_notice:
                    for n in call("GET", f"/api/notices?after={self.seen_notice}", dev=self.dev):
                        self.icon.notify(n["text"], n["title"])
                    self.seen_notice = s["notice_seq"]
            except (ServiceUnavailable, RuntimeError) as e:
                self.status, self.error = None, str(e)
            self.refresh()
            time.sleep(3)

    def refresh(self):
        s = self.status
        if not s:
            key, img, title = "down", make_icon("!", GREY), "CPU Load Keeper - service not running"
        else:
            cores, pct = s["level"]
            if s.get("paused_until"):
                color, text = GREY, "II"
            elif s.get("prompt") or (s.get("last_stall") and s["stalls"]):
                color, text = ORANGE, str(pct)
            elif s.get("next_level") is None and s["total_freezes"]:
                color, text = RED, str(pct)
            else:
                color, text = GREEN, str(pct)
            key = (text, color, cores)
            img = make_icon(text, color, cores) if key != self.key else None
            title = f"CPU Load Keeper - {s['level_name']}, CPU {s['cpu_total']:.0f}%"
        if key != self.key and img is not None:
            self.icon.icon = img
            self.key = key
        self.icon.title = title[:127]
        try:
            self.icon.update_menu()
        except Exception:
            pass

    def run(self):
        threading.Thread(target=self.poll, daemon=True).start()
        self.icon.run()


def main(dev=None):
    try:
        Tray(dev).run()
    except ImportError as e:
        print(f"Tray icon unavailable ({e}). Install pystray and Pillow, or use: python -m cpuloadkeeper dashboard")
        return 1
    return 0
