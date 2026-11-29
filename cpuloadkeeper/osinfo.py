"""Everything that differs between Windows and Linux lives here."""
import ctypes
import os
import re
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path

import psutil

IS_WINDOWS = os.name == "nt"
IS_LINUX = sys.platform.startswith("linux")

# ----------------------------------------------------------------------------- clocks

if IS_WINDOWS:
    _k32 = ctypes.windll.kernel32
    _k32.GetTickCount64.restype = ctypes.c_ulonglong

    def unbiased_seconds() -> float:
        """Seconds that do NOT advance while the machine sleeps or hibernates."""
        v = ctypes.c_ulonglong()
        if _k32.QueryUnbiasedInterruptTime(ctypes.byref(v)):
            return v.value / 1e7
        return _k32.GetTickCount64() / 1000.0

    def suspended_seconds_total() -> float:
        """Total time spent in sleep/hibernate since boot."""
        return _k32.GetTickCount64() / 1000.0 - unbiased_seconds()
else:
    def unbiased_seconds() -> float:
        return time.monotonic()           # CLOCK_MONOTONIC stops during suspend on Linux

    def suspended_seconds_total() -> float:
        try:
            return time.clock_gettime(time.CLOCK_BOOTTIME) - time.monotonic()
        except (AttributeError, OSError):
            return 0.0


def boot_time() -> datetime:
    return datetime.fromtimestamp(psutil.boot_time(), timezone.utc).astimezone()


def battery():
    """(percent or None, on_ac: bool)"""
    try:
        b = psutil.sensors_battery()
        if b is None:
            return None, True
        return round(b.percent), bool(b.power_plugged)
    except Exception:
        return None, True


# ----------------------------------------------------------------------------- load workers

def prepare_worker(cpu):
    """Called inside each load worker process: lowest priority, optional pinning, no throttling."""
    p = psutil.Process()
    if cpu is not None and cpu >= 0:
        try:
            p.cpu_affinity([cpu])
        except Exception:
            pass
    if IS_WINDOWS:
        try:
            p.nice(psutil.IDLE_PRIORITY_CLASS)      # runs only when nothing else wants the CPU
        except Exception:
            pass
        try:
            class PTS(ctypes.Structure):
                _fields_ = [("Version", ctypes.c_ulong), ("ControlMask", ctypes.c_ulong), ("StateMask", ctypes.c_ulong)]
            s = PTS(1, 0x1 | 0x4, 0)   # opt out of EcoQoS execution-speed + timer-resolution throttling
            _k32.SetProcessInformation(_k32.GetCurrentProcess(), 4, ctypes.byref(s), ctypes.sizeof(s))
            ctypes.windll.winmm.timeBeginPeriod(1)
        except Exception:
            pass
    else:
        try:
            os.sched_setscheduler(0, os.SCHED_IDLE, os.sched_param(0))   # yields to every normal task
        except (AttributeError, OSError):
            try:
                os.nice(19)
            except OSError:
                pass


def cpu_order(prefer_physical: bool):
    """Logical CPUs in the order they get loaded: one per physical core first, then SMT siblings."""
    n = min(64, os.cpu_count() or 1)
    physical = psutil.cpu_count(logical=False) or n
    if prefer_physical and n > 2 and physical * 2 == n:
        return list(range(0, n, 2)) + list(range(1, n, 2))
    return list(range(n))


# ----------------------------------------------------------------------------- shutdown context

def system_is_shutting_down() -> bool:
    if IS_LINUX:
        try:
            out = subprocess.run(["systemctl", "is-system-running"], capture_output=True, text=True, timeout=3).stdout
            return out.strip() == "stopping"
        except Exception:
            return False
    return False


# ----------------------------------------------------------------------------- evidence about how the previous boot ended

def previous_boot_evidence(since: datetime):
    """Facts from the OS about the end of the previous power-up. Each item: {kind, time, data, text}."""
    try:
        return _windows_evidence(since) if IS_WINDOWS else _linux_evidence()
    except Exception as e:  # never let evidence gathering break start-up
        return [{"kind": "error", "time": None, "data": {}, "text": f"could not read OS logs: {e}"}]


def _windows_evidence(since: datetime):
    ts = since.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    q = f"*[System[(EventID=41 or EventID=6008 or EventID=1074) and TimeCreated[@SystemTime>='{ts}']]]"
    r = subprocess.run(["wevtutil", "qe", "System", f"/q:{q}", "/f:xml", "/c:200"],
                       capture_output=True, text=True, timeout=30,
                       creationflags=0x08000000)  # CREATE_NO_WINDOW
    out = []
    ns = "{http://schemas.microsoft.com/win/2004/08/events/event}"
    for chunk in re.findall(r"<Event .*?</Event>", r.stdout, flags=re.S):
        try:
            x = ET.fromstring(chunk)
        except ET.ParseError:
            continue
        sysn = x.find(ns + "System")
        eid = int(sysn.find(ns + "EventID").text)
        prov = sysn.find(ns + "Provider").get("Name", "")
        when = _parse_systemtime(sysn.find(ns + "TimeCreated").get("SystemTime", ""))
        data = {d.get("Name"): (d.text or "") for d in x.iter(ns + "Data") if d.get("Name")}
        if eid == 41 and "Kernel-Power" in prov:
            out.append({"kind": "kernel_power_41", "time": when, "data": data,
                        "text": "Kernel-Power 41: rebooted without a clean shutdown " + _fmt41(data)})
        elif eid == 6008 and prov == "EventLog":
            out.append({"kind": "unexpected_shutdown_6008", "time": when, "data": data, "text": "EventLog 6008: previous shutdown was unexpected"})
        elif eid == 1074 and "User32" in prov:
            out.append({"kind": "requested_shutdown_1074", "time": when, "data": data, "text": "User32 1074: a shutdown/restart was requested"})
    out.sort(key=lambda e: e["time"] or datetime.min.replace(tzinfo=timezone.utc))
    return out


def _parse_systemtime(t):
    """'2026-11-20T06:48:25.1234567Z' (7 fraction digits) -> aware local datetime."""
    m = re.match(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.(\d+))?", t or "")
    if not m:
        return None
    frac = (m.group(2) or "0")[:6].ljust(6, "0")
    return datetime.fromisoformat(f"{m.group(1)}.{frac}+00:00").astimezone()


def _fmt41(d):
    keys = ("BugcheckCode", "PowerButtonTimestamp", "SleepInProgress")
    return "(" + ", ".join(f"{k}={d[k]}" for k in keys if k in d) + ")"


_CLEAN_MARKERS = ("systemd-shutdown", "Reached target System Power Off", "Reached target Power-Off",
                  "Reached target System Reboot", "Reached target Reboot", "Reached target System Halt",
                  "Journal stopped", "System is powering down", "System is rebooting", "Stopped target Graphical Interface")


def _linux_evidence():
    out = []
    try:
        r = subprocess.run(["journalctl", "-b", "-1", "-n", "60", "--no-pager", "-o", "short-iso"],
                           capture_output=True, text=True, timeout=30)
        lines = [l for l in r.stdout.splitlines() if l.strip() and not l.startswith("--")]
        if r.returncode != 0 or not lines:
            out.append({"kind": "journal_unavailable", "time": None, "data": {},
                        "text": "No journal for the previous boot (journal not persistent?)"})
        else:
            last = lines[-1]
            when = None
            m = re.match(r"(\S+)", last)
            if m:
                try:
                    when = datetime.fromisoformat(m.group(1)).astimezone()
                except ValueError:
                    pass
            clean = any(mk in l for l in lines for mk in _CLEAN_MARKERS)
            out.append({"kind": "journal_clean_shutdown" if clean else "journal_no_shutdown", "time": when,
                        "data": {"last_line": last[-200:]},
                        "text": ("Journal of the previous boot shows an orderly shutdown" if clean
                                 else "Journal of the previous boot ends without any shutdown messages")})
    except FileNotFoundError:
        out.append({"kind": "journal_unavailable", "time": None, "data": {}, "text": "journalctl not available"})
    for d in ("/var/lib/systemd/pstore", "/sys/fs/pstore"):
        try:
            files = [p for p in Path(d).rglob("*") if p.is_file()]
        except OSError:
            files = []
        if files:
            newest = max(files, key=lambda p: p.stat().st_mtime)
            when = datetime.fromtimestamp(newest.stat().st_mtime, timezone.utc).astimezone()
            out.append({"kind": "kernel_panic_pstore", "time": when, "data": {"file": str(newest)},
                        "text": f"Kernel crash record in {d}"})
    return out


# ----------------------------------------------------------------------------- file permissions for the local client

def restrict_to_user(path: Path, client=None, secret=False):
    """Data files: admins/root full access; read-only for the installing user and (Windows) signed-in
    users, so the tray and dashboard can connect; nothing for `secret` files.
    ``client`` is install.json's dict ({client_user, client_sid}) or a user name."""
    path = Path(path)
    if not is_admin():
        return      # dev mode as a normal user: the files are already private to that user
    info = client if isinstance(client, dict) else {"client_user": client}
    client_user = info.get("client_user")
    try:
        if IS_WINDOWS:
            grants = ["*S-1-5-18:F", "*S-1-5-32-544:F"]      # SYSTEM, Administrators (SIDs work in any language)
            if not secret:
                grants.append("*S-1-5-4:R")                  # INTERACTIVE: whoever is signed in at the console
                if info.get("client_sid"):
                    grants.append(f"*{info['client_sid']}:R")
                elif client_user:
                    grants.append(f"{client_user}:R")
            args = ["icacls", str(path), "/inheritance:r"]
            for g in grants:
                args += ["/grant:r", g]
            subprocess.run(args, capture_output=True, timeout=15, creationflags=0x08000000)
        else:
            if secret or not client_user:
                os.chmod(path, 0o600)
            else:
                import grp, pwd
                gid = pwd.getpwnam(client_user).pw_gid
                os.chown(path, 0, gid)
                os.chmod(path, 0o640)
    except Exception:
        pass


def is_admin() -> bool:
    if IS_WINDOWS:
        try:
            return bool(ctypes.windll.shell32.IsUserAnAdmin())
        except Exception:
            return False
    return os.geteuid() == 0
