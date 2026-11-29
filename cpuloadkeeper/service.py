"""`python -m cpuloadkeeper service [--dev]` - the background service process.

Started at boot by the Windows service host (service/windows) or systemd (service/linux).
Exit codes: 0 = stay stopped (user stopped it), 75 = restart me (code change, settings needing restart).
"""
import os
import secrets as pysecrets
import signal
import sys
import threading
import time

from . import osinfo
from .ai.manager import AiManager
from .api import make_server
from .engine import EXIT_STOP, Engine
from .paths import data_dir, dev_data_dir
from .storage import load_json, save_json


def main(argv):
    dev = "--dev" in argv
    root = os.environ.get("CPULOADKEEPER_DATA") or str(dev_data_dir() if dev else data_dir())
    os.environ["CPULOADKEEPER_DATA"] = root       # child processes (tests, workers) see the same folder

    engine = Engine(root, dev=dev)
    engine.ai = AiManager(engine)
    engine.start()

    # keep the token across restarts so open dashboards keep working (e.g. after an AI change is applied)
    old = load_json(engine.p.api, {}) or {}
    token = old.get("token") or pysecrets.token_urlsafe(32)
    internal = os.environ.get("CPULOADKEEPER_INTERNAL") or None
    server, port = None, None
    for port in range(engine.settings.api_port, engine.settings.api_port + 20):
        try:
            server = make_server(engine, port, token, internal)
            break
        except OSError:
            continue
    if server is None:
        engine.events.append("error", engine.sid, where="api", message="no free port for the dashboard API")
    else:
        save_json(engine.p.api, {"port": port, "token": token, "pid": os.getpid(), "dev": dev})
        if not dev:
            osinfo.restrict_to_user(engine.p.api, engine.install.get("client_user"))
        threading.Thread(target=server.serve_forever, name="api", daemon=True).start()
        print(f"CPU Load Keeper running. Dashboard API on http://127.0.0.1:{port}  data: {root}", flush=True)

    def on_signal(signum, frame):
        if signum == getattr(signal, "SIGTERM", None) and osinfo.system_is_shutting_down():
            # Linux: systemd stops services during shutdown -> clean marker, then exit
            engine.shutdown("os_shutdown", EXIT_STOP)
        else:
            engine.shutdown("service_stopped", EXIT_STOP)

    for sig in ("SIGTERM", "SIGINT", "SIGBREAK"):
        if hasattr(signal, sig):
            try:
                signal.signal(getattr(signal, sig), on_signal)
            except (ValueError, OSError):
                pass

    try:
        while not engine.stop_event.wait(0.5):
            pass
    except KeyboardInterrupt:
        engine.shutdown("service_stopped", EXIT_STOP)
    time.sleep(0.5)            # let the last API response go out
    if server:
        server.shutdown()
    engine.close()
    return engine.exit_code
