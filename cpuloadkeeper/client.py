"""Talks to the local service API (used by the tray icon, the dashboard launcher and the CLI).

`ensure_service()` makes sure the service is running: it starts it when it is stopped (the installer
allows signed-in users to start/stop the CpuLoadKeeper service) and waits until the API answers.
"""
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from .paths import data_dir, dev_data_dir

IS_WINDOWS = os.name == "nt"
NO_WINDOW = 0x08000000 if IS_WINDOWS else 0


class ServiceUnavailable(Exception):
    pass


def _candidates(dev):
    out = []
    if os.environ.get("CPULOADKEEPER_DATA"):
        out.append(Path(os.environ["CPULOADKEEPER_DATA"]))
    if dev is not True:
        out.append(data_dir())
    if dev is not False:
        out.append(dev_data_dir())
    return out


def api_info(dev=None):
    """Read api.json (port + token). Distinguishes 'missing' from 'not allowed to read'."""
    denied = None
    for c in _candidates(dev):
        p = c / "api.json"
        try:
            info = json.loads(p.read_text(encoding="utf-8").strip("\0 \r\n\t") or "{}")
        except FileNotFoundError:
            continue
        except PermissionError:
            denied = p
            continue
        except (OSError, ValueError):
            continue
        if info.get("token") and info.get("port"):
            return info
    if denied:
        raise ServiceUnavailable(f"This account is not allowed to read {denied}. "
                                 "Reinstall CPU Load Keeper while signed in to this account.")
    raise ServiceUnavailable("The CPU Load Keeper service is not running.")


def call(method, path, body=None, dev=None, timeout=10):
    info = api_info(dev)
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(f"http://127.0.0.1:{info['port']}{path}", data=data, method=method,
                                 headers={"X-Auth-Token": info["token"], "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8") or "null")
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read().decode("utf-8")).get("error")
        except Exception:
            msg = str(e)
        if e.code == 401:
            raise ServiceUnavailable("The service was restarted with a new access key - try again.")
        raise RuntimeError(msg)
    except (urllib.error.URLError, ConnectionError, TimeoutError, OSError) as e:
        raise ServiceUnavailable(f"The service is not answering ({getattr(e, 'reason', e)}).")


def is_up(dev=None):
    try:
        call("GET", "/api/status?samples=0", dev=dev, timeout=4)
        return True
    except (ServiceUnavailable, RuntimeError):
        return False


def dashboard_url(dev=None):
    info = api_info(dev)
    return f"http://127.0.0.1:{info['port']}/#token={info['token']}"


# ---------------------------------------------------------------------------- service manager

def service_state():
    """'running' | 'stopped' | 'starting' | 'stopping' | 'missing' | 'unknown'"""
    try:
        if IS_WINDOWS:
            r = subprocess.run(["sc.exe", "query", "CpuLoadKeeper"], capture_output=True, text=True, timeout=10,
                               creationflags=NO_WINDOW)
            if r.returncode == 1060 or "1060" in r.stdout:
                return "missing"
            for word, state in (("RUNNING", "running"), ("START_PENDING", "starting"), ("STOP_PENDING", "stopping"),
                                ("STOPPED", "stopped")):
                if word in r.stdout:
                    return state
            return "unknown"
        r = subprocess.run(["systemctl", "show", "-p", "LoadState,ActiveState", "cpuloadkeeper.service"],
                           capture_output=True, text=True, timeout=10)
        props = dict(line.split("=", 1) for line in r.stdout.splitlines() if "=" in line)
        if props.get("LoadState") == "not-found":
            return "missing"
        return {"active": "running", "activating": "starting", "deactivating": "stopping",
                "inactive": "stopped", "failed": "stopped"}.get(props.get("ActiveState"), "unknown")
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def start_service():
    """Ask the service manager to start the service. Returns an error text or None."""
    try:
        if IS_WINDOWS:
            r = subprocess.run(["sc.exe", "start", "CpuLoadKeeper"], capture_output=True, text=True, timeout=30,
                               creationflags=NO_WINDOW)
            if r.returncode in (0, 1056):          # 1056 = already running
                return None
            if r.returncode == 5:
                return "Windows did not allow this account to start the service (access denied)."
            return (r.stdout + r.stderr).strip() or f"sc start failed ({r.returncode})"
        r = subprocess.run(["systemctl", "start", "--no-ask-password", "cpuloadkeeper.service"],
                           capture_output=True, text=True, timeout=30)
        if r.returncode == 0:
            return None
        r = subprocess.run(["pkexec", "systemctl", "start", "cpuloadkeeper.service"], capture_output=True, text=True, timeout=120)
        return None if r.returncode == 0 else (r.stderr.strip() or "could not start the service")
    except (OSError, subprocess.SubprocessError) as e:
        return str(e)


def ensure_service(dev=None, timeout=60, progress=None, start=True):
    """Make sure the service answers. Starts it if it is stopped. Returns (ok, message)."""
    say = progress or (lambda m: None)
    if is_up(dev):
        return True, "running"
    if dev:
        return False, "The developer service is not running (python -m cpuloadkeeper service --dev)."
    state = service_state()
    if state == "missing":
        return False, "CPU Load Keeper is not installed (the CpuLoadKeeper service does not exist)."
    if state in ("stopped", "stopping") and start:
        say("Starting the CPU Load Keeper service…")
        if state == "stopping":
            time.sleep(3)
        err = start_service()
        if err:
            return False, f"The service is stopped and could not be started: {err}"
    else:
        say("Waiting for the CPU Load Keeper service…")
    deadline = time.time() + timeout
    while time.time() < deadline:
        if is_up(dev):
            return True, "running"
        time.sleep(1)
    return False, "The service did not answer within %d seconds (state: %s)." % (timeout, service_state())


def diagnostics(dev=None, lines=40):
    """Human-readable report for the dashboard's error page and `cpuloadkeeper doctor`."""
    out = [f"Service state: {service_state()}"]
    for c in _candidates(dev):
        p = c / "api.json"
        try:
            p.read_text()
            out.append(f"{p}: readable")
        except FileNotFoundError:
            out.append(f"{p}: missing")
        except PermissionError:
            out.append(f"{p}: NOT READABLE by this account")
        except OSError as e:
            out.append(f"{p}: {e}")
    log = data_dir() / "service.log"
    try:
        tail = log.read_text(encoding="utf-8", errors="replace").splitlines()[-lines:]
        out.append(f"\nLast lines of {log}:")
        out += tail
    except OSError as e:
        if not IS_WINDOWS:
            try:
                r = subprocess.run(["journalctl", "-u", "cpuloadkeeper", "-n", str(lines), "--no-pager"],
                                   capture_output=True, text=True, timeout=10)
                out.append("\njournalctl -u cpuloadkeeper:")
                out.append(r.stdout or r.stderr)
            except (OSError, subprocess.SubprocessError):
                out.append(f"(no service log: {e})")
        else:
            out.append(f"(no service log: {e})")
    out.append(f"\nClient: {sys.executable}")
    return "\n".join(out)
