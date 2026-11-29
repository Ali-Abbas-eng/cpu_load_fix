"""Command line. PROTECTED: the AI agent cannot modify this file.

    python -m cpuloadkeeper service [--dev]   run the background service (normally started at boot)
    python -m cpuloadkeeper tray [--dev]      tray icon (started at sign-in)
    python -m cpuloadkeeper dashboard         open the dashboard window
    python -m cpuloadkeeper status            print the current status
    python -m cpuloadkeeper freeze            "I just had a freeze": record it and raise the load
    python -m cpuloadkeeper stop              stop the service until the next boot
    python -m cpuloadkeeper start             start the service (and wait until it answers)
    python -m cpuloadkeeper doctor            print diagnostics (service state, files, service log)
"""
import json
import sys


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    cmd = argv[0] if argv else "dashboard"
    rest = argv[1:]
    dev = True if "--dev" in rest else None

    if cmd == "service":
        from .guard import run_service
        sys.exit(run_service(rest) or 0)
    if cmd == "tray":
        from .tray import main as tray_main
        return tray_main(dev)
    if cmd == "dashboard":
        from .ui_launch import open_dashboard
        return open_dashboard(dev)

    from .client import ServiceUnavailable, call
    try:
        if cmd == "status":
            s = call("GET", "/api/status?samples=0", dev=dev)
            s.pop("samples", None)
            print(json.dumps(s, indent=2))
        elif cmd == "freeze":
            print(call("POST", "/api/freeze", {}, dev=dev))
        elif cmd == "stop":
            print(call("POST", "/api/service/stop", {}, dev=dev))
        elif cmd == "start":
            from .client import ensure_service
            ok, msg = ensure_service(dev, progress=print)
            print("Protection is running." if ok else msg)
            return 0 if ok else 1
        elif cmd == "doctor":
            from .client import diagnostics, is_up
            print("API answering:", is_up(dev))
            print(diagnostics(dev))
        else:
            print(__doc__)
            return 2
    except (ServiceUnavailable, RuntimeError) as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
