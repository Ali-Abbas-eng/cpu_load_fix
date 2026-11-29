"""Tools the AI agent can call. Each returns a JSON-serialisable result."""
import json
import re
from pathlib import Path

from ..config import Settings, level_name
from ..history import build_report, build_sessions
from ..paths import APP_DIR
from .changes import ChangeError, check_editable, normalize, source_files


def _obj(props, required=()):
    return {"type": "object", "properties": props, "required": list(required), "additionalProperties": False}


TOOLS = [
    {"name": "get_status", "description": "Current live status: load level, mode, CPU usage, workers, stalls, freezes, "
     "how the previous power-up ended, top CPU-consuming programs.", "parameters": _obj({})},
    {"name": "get_power_up_history", "description": "Summary of recent power-ups (newest last): how each ended "
     "(freeze/clean), evidence, levels used, reports, stalls, average CPU.",
     "parameters": _obj({"limit": {"type": "integer", "description": "How many recent power-ups (default 30)."}})},
    {"name": "get_events", "description": "Raw events from the log (heartbeat reports every few minutes, stalls, freezes, "
     "level changes, settings changes, code changes, errors), newest last.",
     "parameters": _obj({"limit": {"type": "integer", "description": "Max events (default 150, max 1000)."},
                         "types": {"type": "array", "items": {"type": "string"},
                                   "description": "Only these event types, e.g. ['freeze','stall','session_analysis']."}})},
    {"name": "get_load_levels", "description": "Every load level tried: status (froze/stable/testing), runtime, freezes, stalls.",
     "parameters": _obj({})},
    {"name": "get_full_report", "description": "The full human-readable history report.",
     "parameters": _obj({"max_sessions": {"type": "integer", "description": "Limit to the most recent N power-ups (default 60)."}})},
    {"name": "get_settings", "description": "All settings with current values, descriptions and allowed ranges.",
     "parameters": _obj({})},
    {"name": "update_settings", "description": "Change one or more settings (validated and clamped to safe ranges). "
     "Use for thresholds, ladder steps, mode, detection sensitivity.",
     "parameters": _obj({"changes": {"type": "object", "description": "setting name -> new value"},
                         "reason": {"type": "string"}}, ["changes", "reason"])},
    {"name": "set_load_level", "description": "Switch the current load level immediately.",
     "parameters": _obj({"cores": {"type": "integer"}, "percent": {"type": "integer"}, "reason": {"type": "string"}},
                        ["cores", "percent", "reason"])},
    {"name": "list_source_files", "description": "Files of this program's source code (paths relative to the app folder).",
     "parameters": _obj({})},
    {"name": "read_source_file", "description": "Read a source file, with line numbers.",
     "parameters": _obj({"path": {"type": "string"}, "start_line": {"type": "integer"}, "end_line": {"type": "integer"}}, ["path"])},
    {"name": "search_source", "description": "Regex search across the source code. Returns matching lines.",
     "parameters": _obj({"pattern": {"type": "string"}}, ["pattern"])},
    {"name": "propose_code_change", "description": "Propose a code change. Each edit replaces old_text (which must "
     "appear exactly once in the file - include enough surrounding lines) with new_text. The change is compiled and "
     "the unit tests run on a staged copy; the result is returned. Depending on the user's settings it is applied "
     "automatically or waits for the user's approval. Applying restarts the service; if the service then fails to "
     "start, the change is rolled back automatically. Protected files (installer, service host, tests, guard, "
     "change manager, key storage) cannot be changed.",
     "parameters": _obj({"title": {"type": "string", "description": "Short title."},
                         "rationale": {"type": "string", "description": "Why - what in the reports led to this."},
                         "expected_effect": {"type": "string", "description": "What should change in the logs, and how to verify it."},
                         "edits": {"type": "array", "items": _obj({"path": {"type": "string"}, "old_text": {"type": "string"},
                                                                   "new_text": {"type": "string"}}, ["path", "old_text", "new_text"])}},
                        ["title", "rationale", "expected_effect", "edits"])},
    {"name": "list_code_changes", "description": "Code changes proposed so far and their status.", "parameters": _obj({})},
    {"name": "run_tests", "description": "Compile the code and run the unit tests on the current code.", "parameters": _obj({})},
    {"name": "schedule_followup", "description": "Schedule a new analysis run later, e.g. to check whether a change "
     "reduced freezes. The note is given to that run.",
     "parameters": _obj({"after_hours": {"type": "number", "description": "0.25 .. 336"},
                         "what_to_check": {"type": "string"}}, ["after_hours", "what_to_check"])},
]


class ToolBox:
    def __init__(self, manager, run):
        self.m = manager
        self.e = manager.engine
        self.run = run

    def call(self, name, args):
        fn = getattr(self, "t_" + name, None)
        if fn is None:
            raise ValueError(f"unknown tool '{name}'")
        return fn(**(args or {}))

    # ------------------------------------------------------------------ read-only

    def t_get_status(self):
        s = self.e.status()
        s.pop("ai", None)
        return s

    def t_get_power_up_history(self, limit=30):
        sessions = build_sessions(self.e.events.read())
        out = []
        for s in sessions[-max(1, min(int(limit), 200)):]:
            out.append({k: s[k] for k in ("start", "boot", "last_alive", "end_reason", "label", "classification",
                                          "ended_in_freeze", "freeze_dismissed", "details", "levels_used", "heartbeats",
                                          "stalls", "longest_stall", "live_freezes", "avg_cpu", "duration_s", "platform")})
        return {"total_power_ups": len(sessions), "shown": len(out), "power_ups": out}

    def t_get_events(self, limit=150, types=None):
        evs = self.e.events.read()
        if types:
            evs = [e for e in evs if e.get("type") in set(types)]
        n = max(1, min(int(limit), 1000))
        return {"total_matching": len(evs), "shown": min(n, len(evs)), "events": evs[-n:]}

    def t_get_load_levels(self):
        return self.e.levels()

    def t_get_full_report(self, max_sessions=60):
        sessions = build_sessions(self.e.events.read())
        return build_report(sessions, self.e.state, self.e.settings, max_sessions=max(1, int(max_sessions)))

    def t_get_settings(self):
        s = self.e.settings.to_dict()
        return {k: {"value": v, "description": Settings.DESCRIPTIONS.get(k, ""),
                    "range": Settings.BOUNDS.get(k)} for k, v in s.items()}

    def t_list_source_files(self):
        return source_files()

    def t_read_source_file(self, path, start_line=None, end_line=None):
        rel = normalize(path)
        f = APP_DIR / rel
        if not f.is_file() or rel not in source_files():
            raise ValueError(f"no such source file '{rel}'")
        lines = f.read_text(encoding="utf-8").splitlines()
        a = max(1, int(start_line or 1))
        b = min(len(lines), int(end_line or len(lines)))
        body = "\n".join(f"{i:5d}  {lines[i - 1]}" for i in range(a, b + 1))
        return f"{rel} (lines {a}-{b} of {len(lines)})\n{body}"

    def t_search_source(self, pattern):
        rx = re.compile(pattern)
        hits = []
        for rel in source_files():
            try:
                for i, line in enumerate((APP_DIR / rel).read_text(encoding="utf-8").splitlines(), 1):
                    if rx.search(line):
                        hits.append(f"{rel}:{i}: {line.strip()[:200]}")
            except (OSError, UnicodeDecodeError):
                continue
        return {"matches": len(hits), "shown": hits[:300]}

    def t_list_code_changes(self):
        return [{k: c.get(k) for k in ("id", "title", "status", "created", "files", "expected_effect")}
                for c in self.m.changes.list()]

    def t_run_tests(self):
        return self.m.changes.run_tests()

    # ------------------------------------------------------------------ actions

    def t_update_settings(self, changes, reason):
        if not self.m.config.get("allow_settings_changes", True):
            return {"applied": False, "message": "The user does not allow the AI to change settings. Recommend the change in your summary instead."}
        diff = self.e.update_settings(changes, source=f"ai: {reason}")
        self.run.actions.append({"type": "settings", "changes": diff, "reason": reason})
        return {"applied": True, "changed": diff}

    def t_set_load_level(self, cores, percent, reason):
        if not self.m.config.get("allow_settings_changes", True):
            return {"applied": False, "message": "The user does not allow the AI to change the load. Recommend it instead."}
        lvl = self.e.set_level(cores, percent, f"ai: {reason}")
        self.run.actions.append({"type": "level", "level": list(lvl), "reason": reason})
        return {"applied": True, "level": level_name(*lvl)}

    def t_propose_code_change(self, title, rationale, expected_effect, edits):
        if not self.m.config.get("allow_code_changes", True):
            return {"created": False, "message": "The user does not allow the AI to change code. Describe the change in your summary instead."}
        try:
            meta = self.m.changes.propose(edits, title, rationale, expected_effect, run_id=self.run.id,
                                          require_approval=self.m.config.get("require_approval", True))
        except ChangeError as e:
            return {"created": False, "error": str(e)}
        self.run.actions.append({"type": "code_change", "change_id": meta["id"], "status": meta["status"], "title": title})
        if meta["status"] == "applied":
            self.m.restart_after_run = True
        msg = {"awaiting_approval": "Tests passed. The change now waits for the user's approval in the dashboard.",
               "applied": "Tests passed and the change was applied; the service restarts when this run ends.",
               "tests_failed": "Tests FAILED - the change cannot be applied. Fix it and propose again."}[meta["status"]]
        return {"created": True, "change_id": meta["id"], "status": meta["status"], "message": msg, "tests": meta["tests"]}

    def t_schedule_followup(self, after_hours, what_to_check):
        f = self.m.add_followup(float(after_hours), what_to_check, self.run.id)
        self.run.actions.append({"type": "followup", "due": f["due"], "note": what_to_check})
        return {"scheduled": True, "due": f["due"]}


def dumps(obj):
    if isinstance(obj, str):
        return obj
    return json.dumps(obj, ensure_ascii=False, default=str, indent=1)
