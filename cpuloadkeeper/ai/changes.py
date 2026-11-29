"""Code changes proposed by the AI agent. PROTECTED: the AI agent cannot modify this file.

Life cycle:  proposed -> (tests run on a staged copy) -> awaiting_approval | tests_failed
             awaiting_approval -> applied (service restarts) -> verified (ran 5 min) | rolled_back
             applied/verified -> reverted (by the user)
Every applied change keeps a backup of the original files; guard.py rolls back automatically if the
service cannot start or keeps crashing afterwards.
"""
import difflib
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path, PurePosixPath

from ..guard import restore_backup
from ..paths import APP_DIR
from ..storage import load_json, now_iso, save_json

PROTECTED_FILES = {"cpuloadkeeper/guard.py", "cpuloadkeeper/__main__.py", "cpuloadkeeper/ai/changes.py",
                   "cpuloadkeeper/ai/secrets.py"}
PROTECTED_PREFIXES = ("service/", "tests/", ".git/", ".venv/", "install", "uninstall", "requirements")
EDITABLE_SUFFIXES = {".py", ".js", ".html", ".css", ".json", ".md", ".txt"}
SKIP_DIRS = {".git", ".venv", "venv", "__pycache__", "node_modules", ".mypy_cache", ".pytest_cache"}


class ChangeError(Exception):
    pass


def normalize(path: str) -> str:
    p = PurePosixPath(str(path).replace("\\", "/").lstrip("/"))
    if ".." in p.parts or not str(p) or str(p) == ".":
        raise ChangeError(f"invalid path '{path}'")
    return str(p)


def check_editable(rel: str):
    if rel in PROTECTED_FILES or rel.startswith(PROTECTED_PREFIXES):
        raise ChangeError(f"'{rel}' is protected and cannot be changed by the AI")
    if PurePosixPath(rel).suffix not in EDITABLE_SUFFIXES:
        raise ChangeError(f"'{rel}': only {', '.join(sorted(EDITABLE_SUFFIXES))} files can be changed")


def _sha(data: bytes):
    return hashlib.sha256(data).hexdigest()


def source_files(app_dir: Path = APP_DIR):
    out = []
    for root, dirs, files in os.walk(app_dir):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for f in files:
            rel = Path(root, f).relative_to(app_dir).as_posix()
            if PurePosixPath(rel).suffix in EDITABLE_SUFFIXES | {".ps1", ".sh", ".cs", ".service", ".in"}:
                out.append(rel)
    return sorted(out)


class ChangeManager:
    def __init__(self, paths, events, sid_fn, app_dir: Path = APP_DIR):
        self.p = paths
        self.events = events
        self.sid = sid_fn
        self.app_dir = Path(app_dir)

    # ------------------------------------------------------------------ queries

    def _dir(self, cid):
        return self.p.ai_changes / cid

    def get(self, cid, with_diff=True):
        meta = load_json(self._dir(cid) / "meta.json")
        if not meta:
            return None
        if with_diff:
            try:
                meta["diff"] = (self._dir(cid) / "change.diff").read_text(encoding="utf-8")
            except OSError:
                meta["diff"] = ""
        return meta

    def list(self):
        out = []
        if self.p.ai_changes.exists():
            for d in self.p.ai_changes.iterdir():
                m = self.get(d.name, with_diff=False)
                if m:
                    out.append(m)
        return sorted(out, key=lambda m: m["created"], reverse=True)

    # ------------------------------------------------------------------ propose

    def propose(self, edits, title, rationale, expected_effect, run_id=None, require_approval=True):
        if not edits:
            raise ChangeError("no edits given")
        new_contents, originals, files = {}, {}, []
        for e in edits:
            rel = normalize(e.get("path", ""))
            check_editable(rel)
            target = self.app_dir / rel
            old_text, new_text = e.get("old_text", ""), e.get("new_text", "")
            if rel in new_contents:
                current = new_contents[rel]
            elif target.exists():
                current = target.read_text(encoding="utf-8")
                originals[rel] = current
            else:
                if old_text:
                    raise ChangeError(f"'{rel}' does not exist")
                if not rel.startswith("cpuloadkeeper/"):
                    raise ChangeError("new files may only be created inside cpuloadkeeper/")
                current = None
            if current is None:
                new_contents[rel] = new_text
                files.append({"path": rel, "created": True, "sha_before": None})
                continue
            if not old_text:
                raise ChangeError(f"'{rel}' exists: give old_text (the exact text to replace)")
            n = current.count(old_text)
            if n != 1:
                raise ChangeError(f"old_text must appear exactly once in '{rel}' (found {n} times); include more context")
            new_contents[rel] = current.replace(old_text, new_text, 1)
            if not any(f["path"] == rel for f in files):
                files.append({"path": rel, "created": False, "sha_before": _sha(current.encode("utf-8"))})

        diff = "".join(
            "".join(difflib.unified_diff((originals.get(rel) or "").splitlines(True), new_contents[rel].splitlines(True),
                                         fromfile=f"a/{rel}", tofile=f"b/{rel}"))
            for rel in new_contents)
        cid = time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:4]
        d = self._dir(cid)
        (d / "new").mkdir(parents=True)
        for rel, text in new_contents.items():
            out = d / "new" / rel
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(text, encoding="utf-8")
        (d / "change.diff").write_text(diff, encoding="utf-8")

        tests = self.run_tests(overlay=new_contents)
        status = "tests_failed" if not tests["passed"] else "awaiting_approval"
        meta = {"id": cid, "title": title, "rationale": rationale, "expected_effect": expected_effect,
                "created": now_iso(), "run_id": run_id, "status": status, "files": files, "tests": tests,
                "history": [{"t": now_iso(), "status": status, "note": "proposed by the AI"}]}
        save_json(d / "meta.json", meta)
        self.events.append("code_change_proposed", self.sid(), change_id=cid, title=title, status=status,
                           files=[f["path"] for f in files])
        if status == "awaiting_approval" and not require_approval:
            self.apply(cid, by="ai (auto-apply enabled)")
            meta = self.get(cid, with_diff=False)
        return meta

    # ------------------------------------------------------------------ tests

    def run_tests(self, overlay=None, timeout=300):
        """Compile everything and run the unit tests - on a staged copy when ``overlay`` is given."""
        with tempfile.TemporaryDirectory(prefix="clk-stage-") as tmp:
            root = self.app_dir
            if overlay:
                root = Path(tmp) / "app"
                shutil.copytree(self.app_dir, root, ignore=shutil.ignore_patterns(*SKIP_DIRS))
                for rel, text in overlay.items():
                    (root / rel).parent.mkdir(parents=True, exist_ok=True)
                    (root / rel).write_text(text, encoding="utf-8")
            env = dict(os.environ, CPULOADKEEPER_DATA=str(Path(tmp) / "data"), PYTHONDONTWRITEBYTECODE="1")
            # The embedded Python runtime ignores the working directory/PYTHONPATH (._pth file), so put the
            # staged copy first on sys.path explicitly - otherwise the tests would import the installed code.
            unittest_cmd = ("import sys, runpy; sys.path.insert(0, %r); "
                            "sys.argv = ['unittest', 'discover', '-s', 'tests', '-t', '.']; "
                            "runpy.run_module('unittest', run_name='__main__')") % str(root)
            steps = [("compile", [sys.executable, "-m", "compileall", "-q", str(Path(root) / "cpuloadkeeper")]),
                     ("unit tests", [sys.executable, "-c", unittest_cmd])]
            results, passed = [], True
            for name, cmd in steps:
                try:
                    r = subprocess.run(cmd, cwd=root, env=env, capture_output=True, text=True, timeout=timeout,
                                       creationflags=0x08000000 if os.name == "nt" else 0)
                    out = (r.stdout + r.stderr).strip()
                    ok = r.returncode == 0
                except subprocess.TimeoutExpired:
                    out, ok = f"timed out after {timeout}s", False
                results.append({"step": name, "ok": ok, "output": out[-4000:]})
                if not ok:
                    passed = False
                    break
            return {"passed": passed, "steps": results, "t": now_iso()}

    # ------------------------------------------------------------------ apply / reject / revert

    def apply(self, cid, by="user"):
        meta = self.get(cid, with_diff=False)
        if not meta:
            raise ChangeError("unknown change")
        if meta["status"] != "awaiting_approval":
            raise ChangeError(f"change is '{meta['status']}', not awaiting approval")
        if self.p.pending_change.exists():
            raise ChangeError("another change is still being verified - wait a few minutes")
        d = self._dir(cid)
        for f in meta["files"]:
            target = self.app_dir / f["path"]
            if f["created"]:
                if target.exists():
                    raise ChangeError(f"'{f['path']}' was created meanwhile")
                continue
            if _sha(target.read_bytes().replace(b"\r\n", b"\n")) != f["sha_before"] and _sha(target.read_bytes()) != f["sha_before"]:
                raise ChangeError(f"'{f['path']}' changed since the proposal - ask the AI to propose it again")
            b = d / "backup" / f["path"]
            b.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(target, b)
        for f in meta["files"]:
            target = self.app_dir / f["path"]
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(d / "new" / f["path"], target)
        self._status(cid, "applied", f"applied by {by}; restarting the service")
        save_json(self.p.pending_change, {"change_id": cid, "applied_at": now_iso(), "attempts": 0})
        self.events.append("code_change_applied", self.sid(), change_id=cid, by=by)
        return True

    def reject(self, cid):
        meta = self.get(cid, with_diff=False)
        if not meta or meta["status"] not in ("awaiting_approval", "tests_failed"):
            raise ChangeError("only proposed changes can be rejected")
        self._status(cid, "rejected", "rejected by user")
        self.events.append("code_change_rejected", self.sid(), change_id=cid)

    def revert(self, cid):
        meta = self.get(cid, with_diff=False)
        if not meta or meta["status"] not in ("applied", "verified"):
            raise ChangeError("only applied changes can be reverted")
        d = self._dir(cid)
        for f in meta["files"]:
            target = self.app_dir / f["path"]
            if target.exists() and target.read_bytes() != (d / "new" / f["path"]).read_bytes():
                raise ChangeError(f"'{f['path']}' was changed again after this change; revert the newer change first")
        restore_backup(d, self.app_dir)
        self.p.pending_change.unlink(missing_ok=True)
        self._status(cid, "reverted", "reverted by user")
        self.events.append("code_change_reverted", self.sid(), change_id=cid)

    def mark_running_ok(self):
        info = load_json(self.p.pending_change)
        if not info:
            return
        self.p.pending_change.unlink(missing_ok=True)
        try:
            self._status(info["change_id"], "verified", "service ran 5 minutes with the change")
            self.events.append("code_change_verified", self.sid(), change_id=info["change_id"])
        except Exception:
            pass

    def _status(self, cid, status, note):
        p = self._dir(cid) / "meta.json"
        meta = load_json(p)
        meta["status"] = status
        meta.setdefault("history", []).append({"t": now_iso(), "status": status, "note": note})
        save_json(p, meta)
