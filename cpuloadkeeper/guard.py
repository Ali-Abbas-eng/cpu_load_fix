"""Start-up guard for AI code changes. PROTECTED: the AI agent cannot modify this file.

Uses only the standard library so it keeps working even if an applied change broke the rest of
the package. Before the service starts it counts start attempts since the last applied change;
if the service keeps failing (crash loop or import error) the change is rolled back from its backup.
"""
import json
import os
import shutil
import sys
import time
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent.parent
MAX_ATTEMPTS = 3


def _data_root(dev):
    env = os.environ.get("CPULOADKEEPER_DATA")
    if env:
        return Path(env)
    if dev:
        if os.name == "nt":
            return Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "CpuLoadKeeper-dev"
        return Path.home() / ".local" / "share" / "cpuloadkeeper-dev"
    if os.name == "nt":
        return Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData")) / "CpuLoadKeeper"
    return Path("/var/lib/cpuloadkeeper")


def _log(root, type_, **fields):
    ev = {"t": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "type": type_, "sid": "guard"}
    ev.update(fields)
    try:
        with open(root / "events.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(ev) + "\n")
            f.flush()
            os.fsync(f.fileno())
    except OSError:
        pass


def restore_backup(change_dir: Path, app_dir: Path = None):
    """Copy every backed-up original back into the app folder; delete files the change created."""
    app_dir = Path(app_dir or APP_DIR)
    meta = json.loads((change_dir / "meta.json").read_text(encoding="utf-8"))
    for f in meta.get("files", []):
        rel = f["path"]
        target = app_dir / rel
        backup = change_dir / "backup" / rel
        if f.get("created"):
            try:
                target.unlink()
            except FileNotFoundError:
                pass
        elif backup.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(backup, target)
    return meta


def _set_status(change_dir, status, note):
    p = change_dir / "meta.json"
    meta = json.loads(p.read_text(encoding="utf-8"))
    meta["status"] = status
    meta.setdefault("history", []).append({"t": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "status": status, "note": note})
    p.write_text(json.dumps(meta, indent=2), encoding="utf-8")


def rollback_pending(root: Path, reason: str):
    pending = root / "ai" / "pending-verification.json"
    try:
        info = json.loads(pending.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    change_dir = root / "ai" / "changes" / info["change_id"]
    try:
        restore_backup(change_dir)
        _set_status(change_dir, "rolled_back", reason)
    except Exception as e:  # pragma: no cover - last resort
        _log(root, "error", where="guard.rollback", message=str(e))
    pending.unlink(missing_ok=True)
    _log(root, "code_change_rolled_back", change_id=info["change_id"], reason=reason)
    return True


def before_start(dev=False):
    root = _data_root(dev)
    pending = root / "ai" / "pending-verification.json"
    if not pending.exists():
        return root
    try:
        info = json.loads(pending.read_text(encoding="utf-8"))
    except ValueError:
        pending.unlink(missing_ok=True)
        return root
    info["attempts"] = info.get("attempts", 0) + 1
    pending.write_text(json.dumps(info), encoding="utf-8")
    if info["attempts"] > MAX_ATTEMPTS:
        rollback_pending(root, f"service failed to stay up {MAX_ATTEMPTS} times after the change")
    return root


def run_service(argv):
    dev = "--dev" in argv
    root = before_start(dev)
    try:
        from .service import main
    except Exception as e:
        if rollback_pending(root, f"service could not start after the change: {type(e).__name__}: {e}"):
            sys.exit(75)      # ask the service manager to start us again with the restored code
        raise
    return main(argv)
