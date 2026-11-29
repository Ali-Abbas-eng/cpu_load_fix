"""Runs the AI agent: configuration, runs (one at a time), automatic triggers and follow-ups."""
import json
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone

from ..storage import load_json, now_iso, parse_time, save_json
from . import llm, providers, secrets
from .changes import ChangeManager
from .tools import TOOLS, ToolBox, dumps

DEFAULT_CONFIG = {
    "enabled": False, "provider": "anthropic", "model": "claude-opus-5-5", "base_url": "", "effort": "high",
    "auto_analyze_on_freeze": True, "allow_settings_changes": True, "allow_code_changes": True,
    "require_approval": True, "max_steps": 30, "max_runs_per_day": 8,
}

SYSTEM_PROMPT = """You are the maintenance engineer built into "CPU Load Keeper", a background service on a \
laptop that freezes when its CPU goes idle. The service keeps a configurable, low-priority CPU load running \
(a number of cores at a target percent) so the machine never goes fully idle. It climbs a "load ladder" \
(more percent per core, then more cores) every time a freeze is detected, writes a heartbeat report every few \
minutes, detects freezes from unclean shutdowns (power button held, Windows Kernel-Power 41, Linux journal) and \
from live stalls, and records every power-up.

Your job: read the reports, understand why and when the laptop freezes, and make the program better at \
preventing it - while keeping the extra load (heat, battery, fan noise) as low as possible.

How to work:
- Start by gathering evidence: get_status, get_power_up_history, get_load_levels, and get_events for the \
  relevant event types. Look for patterns: time since boot, battery vs AC, sleep/resume, CPU usage in the last \
  reports before a freeze, which levels froze, stalls preceding freezes, the programs using the CPU.
- Prefer the smallest effective intervention: first settings (update_settings / set_load_level), then code \
  changes (propose_code_change) only when the logic itself is wrong or missing something.
- Before a code change, read the relevant source files. Keep edits minimal, in the existing style, and make \
  sure they keep working on both Windows and Linux. Every change is compiled and unit-tested on a staged copy; \
  if tests fail, fix and re-propose.
- After changing anything that needs time to show an effect, schedule_followup to check the logs later.
- If there is not enough data yet, say so and schedule a follow-up instead of guessing.
- Never try to weaken safety features (rollback, approval, protected files, low priority of the load).

Finish with a short summary for the user (plain language, no more than ~12 lines): what you found, what you \
changed (or recommend), and what to watch for."""


class Run:
    def __init__(self, trigger, prompt, cfg):
        self.id = time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:4]
        self.trigger, self.prompt = trigger, prompt
        self.provider, self.model = cfg.get("provider"), cfg.get("model")
        self.started, self.finished = now_iso(), None
        self.status = "running"
        self.steps, self.actions = [], []
        self.summary, self.error = "", None
        self.tokens = {"input": 0, "output": 0}
        self.cancel = False

    def to_dict(self):
        return {k: getattr(self, k) for k in ("id", "trigger", "prompt", "provider", "model", "started", "finished",
                                               "status", "steps", "actions", "summary", "error", "tokens")}


class AiManager:
    def __init__(self, engine):
        self.engine = engine
        self.p = engine.p
        self.lock = threading.RLock()
        cfg = dict(DEFAULT_CONFIG)
        cfg.update(load_json(self.p.ai_config, {}) or {})
        self.config = cfg
        self.changes = ChangeManager(self.p, engine.events, lambda: engine.sid)
        self.current = None
        self.queue = []            # pending automatic triggers: {trigger, prompt, not_before, attempts}
        self.restart_after_run = False

    # ------------------------------------------------------------------ configuration

    def key(self):
        return secrets.load_key(self.p.ai_secret)

    def configured(self):
        prov = providers.get(self.config.get("provider"))
        if not prov or not self.config.get("model"):
            return False
        if prov.get("base_url_required") and not self.config.get("base_url"):
            return False
        return bool(self.key()) or not prov.get("key_required", True)

    def public_config(self):
        k = self.key()
        return dict(self.config, has_key=bool(k), key_hint=secrets.mask(k), configured=self.configured())

    def update_config(self, changes):
        with self.lock:
            if "api_key" in changes:
                key = changes.pop("api_key")
                if key is not None:
                    secrets.save_key(self.p.ai_secret, key)
            for k, v in changes.items():
                if k not in DEFAULT_CONFIG:
                    raise ValueError(f"unknown AI setting '{k}'")
                if isinstance(DEFAULT_CONFIG[k], bool):
                    v = bool(v)
                elif isinstance(DEFAULT_CONFIG[k], int):
                    v = max(1, min(int(v), 200))
                else:
                    v = str(v or "").strip()
                self.config[k] = v
            if self.config["provider"] not in providers.BY_ID:
                self.config["provider"] = "anthropic"
            save_json(self.p.ai_config, self.config)
            self.engine.events.append("ai_config_change", self.engine.sid,
                                      changes={k: v for k, v in changes.items()})
        return self.public_config()

    def test_connection(self, cfg_override=None, key_override=None):
        cfg = dict(self.config, **(cfg_override or {}))
        key = key_override if key_override else self.key()
        models = llm.list_models(cfg, key)
        return {"ok": True, "models": models[:500]}

    # ------------------------------------------------------------------ runs

    def runs(self, limit=50):
        out = []
        if self.p.ai_runs.exists():
            for f in sorted(self.p.ai_runs.glob("*.json"), reverse=True)[:limit]:
                d = load_json(f)
                if d:
                    out.append({k: d.get(k) for k in ("id", "trigger", "prompt", "status", "started", "finished",
                                                      "summary", "error", "actions", "provider", "model", "tokens")})
        return out

    def get_run(self, rid):
        if self.current and self.current.id == rid:
            return self.current.to_dict()
        return load_json(self.p.ai_runs / f"{rid}.json")

    def _runs_today(self):
        day = time.strftime("%Y%m%d")
        return len(list(self.p.ai_runs.glob(f"{day}-*.json"))) if self.p.ai_runs.exists() else 0

    def start_run(self, trigger, prompt, manual=False):
        with self.lock:
            if self.current and self.current.status == "running":
                raise RuntimeError("An analysis is already running.")
            if not self.config.get("enabled"):
                raise RuntimeError("The AI assistant is turned off (AI assistant > Enable).")
            if not self.configured():
                raise RuntimeError("Choose a provider, model and API key first.")
            if not manual and self._runs_today() >= self.config.get("max_runs_per_day", 8):
                raise RuntimeError("Daily limit of automatic AI runs reached.")
            run = Run(trigger, prompt, self.config)
            self.current = run
            self._save(run)
        threading.Thread(target=self._execute, args=(run,), name="ai-run", daemon=True).start()
        return run.id

    def cancel(self, rid):
        if self.current and self.current.id == rid:
            self.current.cancel = True

    def _save(self, run):
        save_json(self.p.ai_runs / f"{run.id}.json", run.to_dict())

    def _execute(self, run):
        e = self.engine
        e.events.append("ai_run_started", e.sid, run_id=run.id, trigger=run.trigger, provider=run.provider, model=run.model)
        box = ToolBox(self, run)
        try:
            chat = llm.make_chat(self.config, self.key(), SYSTEM_PROMPT, TOOLS)
            status = e.status()
            status.pop("ai", None)
            first = (f"Trigger: {run.trigger}\n" + (f"Request: {run.prompt}\n" if run.prompt else "") +
                     f"Time now: {now_iso()}\n\nCurrent status:\n{json.dumps(status, default=str)[:6000]}")
            run.steps.append({"role": "user", "text": first})
            turn = chat.send_user(first)
            for _ in range(int(self.config.get("max_steps", 30))):
                run.tokens["input"] += turn.input_tokens
                run.tokens["output"] += turn.output_tokens
                if turn.text:
                    run.steps.append({"role": "assistant", "text": turn.text})
                    run.summary = turn.text
                self._save(run)
                if run.cancel:
                    run.status = "cancelled"
                    break
                if not turn.calls:
                    if turn.stop in ("max_tokens", "length"):
                        turn = chat.send_user("Continue.")
                        continue
                    run.status = "done"
                    break
                results = []
                for c in turn.calls:
                    step = {"role": "tool", "tool": c.name, "args": c.args}
                    if c.error:
                        out, err = c.error, True
                    else:
                        try:
                            out, err = dumps(box.call(c.name, c.args)), False
                        except Exception as ex:
                            out, err = f"{type(ex).__name__}: {ex}", True
                    step["result"] = out[:20000]
                    step["error"] = err
                    run.steps.append(step)
                    results.append(llm.ToolResult(c.id, out, err))
                self._save(run)
                turn = chat.send_tool_results(results)
            else:
                run.status = "done"
                run.summary = (run.summary + "\n\n" if run.summary else "") + "(Stopped: step limit reached.)"
        except llm.LlmError as ex:
            run.status, run.error = "failed", str(ex)
            if ex.retryable and run.trigger != "manual":
                self._enqueue(run.trigger, run.prompt, delay_min=15)
        except Exception as ex:
            run.status, run.error = "failed", f"{type(ex).__name__}: {ex}"
        run.finished = now_iso()
        self._save(run)
        e.events.append("ai_run_finished", e.sid, run_id=run.id, status=run.status, actions=run.actions,
                        summary=(run.summary or run.error or "")[:2000])
        e.notify("AI analysis finished" if run.status == "done" else "AI analysis " + run.status,
                 (run.summary or run.error or "")[:300], "info" if run.status == "done" else "warning")
        if self.restart_after_run:
            self.restart_after_run = False
            e.shutdown("restart", exit_code=75)

    # ------------------------------------------------------------------ triggers & follow-ups

    def _enqueue(self, trigger, prompt, delay_min=0):
        with self.lock:
            self.queue.append({"trigger": trigger, "prompt": prompt, "not_before": time.time() + delay_min * 60, "attempts": 0})

    def on_freeze(self, ev):
        if self.config.get("enabled") and self.config.get("auto_analyze_on_freeze") and self.configured():
            prompt = (f"A freeze was just recorded (source: {ev.get('source')}, classification: {ev.get('cls')}, "
                      f"at level {ev.get('cores')} cores @ {ev.get('percent')}%). Analyse why and improve prevention.")
            # wait 2 minutes so the network is up after a boot
            self._enqueue("freeze", prompt, delay_min=2)

    def followups(self):
        return load_json(self.p.ai_followups, []) or []

    def add_followup(self, hours, note, run_id=None):
        hours = max(0.25, min(hours, 336))
        f = {"id": uuid.uuid4().hex[:8], "due": (datetime.now(timezone.utc) + timedelta(hours=hours)).astimezone().isoformat(),
             "note": note, "run_id": run_id, "created": now_iso()}
        with self.lock:
            lst = self.followups() + [f]
            save_json(self.p.ai_followups, lst)
        return f

    def delete_followup(self, fid):
        with self.lock:
            save_json(self.p.ai_followups, [f for f in self.followups() if f["id"] != fid])

    def tick(self):
        """Called every ~30 s by the engine: start due follow-ups and queued automatic runs."""
        if not self.config.get("enabled") or (self.current and self.current.status == "running"):
            return
        now = datetime.now(timezone.utc)
        for f in self.followups():
            due = parse_time(f["due"])
            if due and due <= now:
                self.delete_followup(f["id"])
                self._enqueue("followup", f"Scheduled follow-up (from run {f.get('run_id')}): {f['note']}")
        with self.lock:
            ready = [q for q in self.queue if q["not_before"] <= time.time()]
            if not ready:
                return
            q = ready[0]
            self.queue.remove(q)
        try:
            self.start_run(q["trigger"], q["prompt"])
        except RuntimeError as ex:
            self.engine.events.append("ai_run_skipped", self.engine.sid, trigger=q["trigger"], reason=str(ex))

    def summary(self):
        last = self.runs(1)
        pending = [c for c in self.changes.list() if c["status"] == "awaiting_approval"]
        return {"enabled": self.config.get("enabled"), "configured": self.configured(),
                "provider": self.config.get("provider"), "model": self.config.get("model"),
                "running": bool(self.current and self.current.status == "running"),
                "running_id": self.current.id if self.current and self.current.status == "running" else None,
                "last_run": last[0] if last else None, "pending_changes": len(pending),
                "followups": len(self.followups())}
