"""Crash-safe persistence: atomic JSON files and an append-only JSON-lines event log.

Everything is fsync'ed - a hard power-off is exactly what this program tries to detect,
so it must lose as little as possible when one happens.
"""
import json
import os
import threading
from datetime import datetime, timezone
from pathlib import Path

_lock = threading.RLock()


def now_iso():
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="milliseconds")


def parse_time(s):
    if not s:
        return None
    try:
        return datetime.fromisoformat(s)
    except (TypeError, ValueError):
        return None


def _fsync_write(path: Path, data: bytes, mode="wb"):
    with open(path, mode) as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())


def load_json(path: Path, default=None):
    for p in (Path(path), Path(str(path) + ".bak")):
        try:
            text = p.read_text(encoding="utf-8").strip("\0 \r\n\t")
            if text:
                return json.loads(text)
        except (OSError, ValueError):
            continue
    return default


def save_json(path: Path, obj):
    path = Path(path)
    with _lock:
        tmp = Path(str(path) + ".tmp")
        _fsync_write(tmp, json.dumps(obj, indent=2, ensure_ascii=False).encode("utf-8"))
        if path.exists():
            try:
                import shutil
                shutil.copy2(path, str(path) + ".bak")   # last good version, used if the next write is torn
            except OSError:
                pass
        os.replace(tmp, path)


class EventLog:
    """Append-only log, one JSON object per line: {"t", "type", "sid", ...}."""

    def __init__(self, path: Path):
        self.path = Path(path)

    def append(self, type_, sid, **fields):
        ev = {"t": now_iso(), "type": type_, "sid": sid}
        ev.update(fields)
        line = (json.dumps(ev, ensure_ascii=False, default=str) + "\n").encode("utf-8")
        with _lock:
            try:
                _fsync_write(self.path, line, "ab")
            except OSError:
                pass
        return ev

    def read(self, limit=None):
        with _lock:
            try:
                raw = self.path.read_bytes()
            except OSError:
                return []
        out = []
        for line in raw.split(b"\n"):
            line = line.replace(b"\0", b"").strip()
            if not line.startswith(b"{"):
                continue
            try:
                ev = json.loads(line)
            except ValueError:
                continue    # torn write after a power loss
            if isinstance(ev, dict) and "type" in ev:
                out.append(ev)
        return out[-limit:] if limit else out
