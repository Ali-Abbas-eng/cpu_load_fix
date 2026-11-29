"""The service core: keeps the load, detects freezes, climbs the ladder, writes reports."""
import os
import platform
import threading
import time
import uuid
from collections import deque
from datetime import datetime, timedelta, timezone

from . import VERSION, osinfo
from .analyzer import analyze
from .config import Settings, State, level_name
from .cpumon import CpuMonitor
from .history import build_sessions, class_label
from .loadgen import LoadGenerator
from .paths import DataPaths
from .storage import EventLog, load_json, now_iso, parse_time, save_json

EXIT_STOP = 0        # stay stopped until next boot
EXIT_RESTART = 75    # service manager restarts us (used after code/port changes)


class Engine:
    def __init__(self, data_root, dev=False):
        self.p = DataPaths(data_root)
        self.p.ensure()
        self.dev = dev
        self.events = EventLog(self.p.events)
        self.lock = threading.RLock()
        self.settings = Settings.from_dict(load_json(self.p.settings, {}))
        self.state = State.from_dict(load_json(self.p.state, {}))
        self.install = load_json(self.p.install, {}) or {}
        self.gen = LoadGenerator()
        self.mon = None
        self.sid = uuid.uuid4().hex[:12]
        self.session_start = datetime.now(timezone.utc).astimezone()
        self.boot = osinfo.boot_time()
        self.analysis = None
        self.pending_prompt = None
        self.notices = deque(maxlen=200)
        self._notice_seq = 0
        self.samples = deque(maxlen=600)          # 10 min of 1 s samples for the dashboard chart
        self.stop_event = threading.Event()
        self.exit_code = EXIT_STOP
        self.ai = None                            # set by the service (ai.manager.AiManager)
        self._duty_cmd = []
        self._stalls = 0
        self._longest_stall = 0.0
        self._last_stall = None
        self._last_report = None
        self._next_report = time.time() + self.settings.report_interval_minutes * 60
        self._last_alive = 0.0
        self._session_end_written = False
        self._session_end_at = None
        self._agg = {"total": 0.0, "loaded": 0.0, "own": 0.0, "n": 0, "stalls": 0}
        self._last_top = []
        self._yielding = 0.0
        self._last_suspended = osinfo.suspended_seconds_total()
        self._state_version = 0
        self._verified_change = False
        self._last_ai_tick = 0.0

    # ================================================================ lifecycle

    def start(self):
        if self.state.current_cores <= 0 or self.state.current_percent <= 0:
            self.state.current_cores, self.state.current_percent = self.settings.ladder()[0]
        self.state.current_cores = min(self.state.current_cores, self.settings.max_cores)

        alive_sid, alive_time = self._read_alive()
        sessions = build_sessions(self.events.read())
        prev = sessions[-1] if sessions else None

        self.events.append("session_start", self.sid, boot=self.boot.isoformat(), version=VERSION,
                           platform=f"{platform.system()} {platform.release()}", logical_cpus=os.cpu_count(),
                           mode=self.settings.mode, dev=self.dev, cores=self.state.current_cores,
                           percent=self.state.current_percent)
        self._write_alive()

        if prev:
            self.analysis = analyze(prev, alive_sid, alive_time, self.boot, self.settings, osinfo.previous_boot_evidence)
            self.events.append("session_analysis", self.sid, prev_sid=prev["sid"], cls=self.analysis["cls"],
                               is_freeze=self.analysis["is_freeze"], last_alive=self.analysis["last_alive"],
                               details=self.analysis["details"])
            if self.analysis["is_freeze"]:
                self._handle_boot_freeze(self.analysis)
        else:
            self.analysis = {"cls": "first_run", "details": "No previous sessions recorded.", "is_freeze": False}

        self.mon = CpuMonitor()
        self._apply_level(self.state.current_cores, self.state.current_percent, "startup", log=False)
        threading.Thread(target=self._loop, name="engine", daemon=True).start()

    def shutdown(self, reason, exit_code=EXIT_STOP):
        """Write the end marker (so the next start knows this was not a freeze) and stop."""
        with self.lock:
            if not self._session_end_written:
                self._write_session_end(reason)
            save_json(self.p.state, self.state.to_dict())
        self.exit_code = exit_code
        self.stop_event.set()

    def os_session_ending(self, reason="os_shutdown"):
        """Windows host / Linux SIGTERM during shutdown: mark clean but keep the load running."""
        with self.lock:
            self._write_heartbeat()
            self._write_session_end(reason)
            save_json(self.p.state, self.state.to_dict())
            self._session_end_at = time.time()

    def close(self):
        self.gen.stop()

    def _write_session_end(self, reason):
        self.events.append("session_end", self.sid, reason=reason, cores=self.state.current_cores,
                           percent=self.state.current_percent,
                           uptime_min=round((datetime.now(timezone.utc) - self.session_start).total_seconds() / 60, 1))
        self._session_end_written = True

    def _read_alive(self):
        try:
            sid, t = self.p.alive.read_text().replace("\0", "").strip().split("|")
            return sid, parse_time(t)
        except (OSError, ValueError):
            return None, None

    def _write_alive(self):
        try:
            with open(self.p.alive, "w") as f:
                f.write(f"{self.sid}|{now_iso()}")
                f.flush()
                os.fsync(f.fileno())
        except OSError:
            pass

    # ================================================================ notices

    def notify(self, title, text, level="info"):
        with self.lock:
            self._notice_seq += 1
            self.notices.append({"seq": self._notice_seq, "t": now_iso(), "title": title, "text": text, "level": level})

    # ================================================================ levels

    @property
    def current(self):
        return (self.state.current_cores, self.state.current_percent)

    def _pin_cpus(self, cores):
        if self.settings.mode == "per_core" or self.settings.pin_workers:
            return osinfo.cpu_order(self.settings.prefer_physical_cores)[:cores]
        return [None] * cores

    def _apply_level(self, cores, percent, reason, log=True):
        with self.lock:
            old = self.current
            self.state.current_cores, self.state.current_percent = cores, percent
            st = self.state.stats(cores, percent)
            st.sessions += 1
            st.first_used = st.first_used or now_iso()
            st.last_used = now_iso()
            if log:
                self.events.append("level_change", self.sid, from_cores=old[0], from_percent=old[1],
                                   to_cores=cores, to_percent=percent, reason=reason)
            target = percent / 100.0
            self.gen.apply(cores, target, self._pin_cpus(cores))
            self._duty_cmd = [target] * cores
            save_json(self.p.state, self.state.to_dict())
            self._state_version += 1

    def set_level(self, cores, percent, reason):
        cores = max(1, min(int(cores), self.settings.max_cores))
        percent = max(1, min(int(percent), 100))
        if (cores, percent) != self.current:
            self._apply_level(cores, percent, reason)
        return self.current

    def _index(self, ladder, lvl):
        if lvl in ladder:
            return ladder.index(lvl)
        load = lvl[0] * lvl[1]
        idx = -1
        for i, (c, p) in enumerate(ladder):
            if c * p <= load:
                idx = i
        return idx

    def next_level(self):
        ladder = self.settings.ladder()
        for lvl in ladder[self._index(ladder, self.current) + 1:]:
            st = self.state.stats(*lvl, create=False)
            if st is None or st.freezes == 0:
                return lvl
        return None

    def prev_level(self):
        ladder = self.settings.ladder()
        i = self._index(ladder, self.current)
        return ladder[i - 1] if i > 0 else None

    def escalate(self, reason):
        with self.lock:
            nxt = self.next_level()
            if not nxt:
                self.notify("Top of the ladder", f"Already at the highest load ({level_name(*self.current)}). "
                            "Raise the max % or max cores in Settings.", "warning")
                return None
            self._apply_level(*nxt, reason)
            return nxt

    def step_down(self, reason):
        with self.lock:
            p = self.prev_level()
            if p:
                self._apply_level(*p, reason)
            return p

    def pause(self, minutes):
        with self.lock:
            until = datetime.now(timezone.utc).astimezone() + timedelta(minutes=max(1, min(int(minutes), 24 * 60)))
            self.state.paused_until = until.isoformat()
            self.events.append("paused", self.sid, until=self.state.paused_until)
            save_json(self.p.state, self.state.to_dict())
            self._state_version += 1

    def resume(self):
        with self.lock:
            if self.state.paused_until:
                self.state.paused_until = None
                self.events.append("resumed", self.sid)
                save_json(self.p.state, self.state.to_dict())
                self._state_version += 1

    def paused(self):
        t = parse_time(self.state.paused_until)
        return bool(t and t > datetime.now(timezone.utc))

    # ================================================================ freezes

    def record_freeze(self, source, level, cls, prev_sid=None, escalate=True):
        with self.lock:
            frm, to = self.current, None
            st = self.state.stats(*level)
            st.freezes += 1
            st.last_freeze = now_iso()
            self.state.total_freezes += 1
            fid = uuid.uuid4().hex[:8]
            if escalate:
                to = self.next_level()
            fields = dict(id=fid, source=source, cls=cls, cores=level[0], percent=level[1])
            if prev_sid:
                fields["prev_sid"] = prev_sid
            if to:
                fields.update(from_cores=frm[0], from_percent=frm[1], to_cores=to[0], to_percent=to[1])
            ev = self.events.append("freeze", self.sid, **fields)
            if to:
                self._apply_level(*to, f"freeze ({source})")
            else:
                save_json(self.p.state, self.state.to_dict())
            self._state_version += 1
        if self.ai:
            self.ai.on_freeze(ev)
        return fid, frm, to

    def _handle_boot_freeze(self, a):
        level = tuple(a["level"]) if a.get("level") else self.current
        fid, frm, to = self.record_freeze("boot", level, a["cls"], a["prev_sid"], self.settings.auto_escalate_on_unclean_shutdown)
        if self.settings.ask_after_unclean_shutdown:
            self.pending_prompt = {"freeze_id": fid, "cls": a["cls"], "label": class_label(a["cls"])[0],
                                   "details": a["details"], "prev_start": a.get("prev_start"),
                                   "last_alive": a.get("last_alive"), "level": list(level),
                                   "from": list(frm), "to": list(to) if to else None}
        else:
            self.notify("Freeze detected", f"The previous power-up ended with: {class_label(a['cls'])[0]}. "
                        + (f"Load raised to {level_name(*to)}." if to else "Load unchanged."), "warning")

    def manual_freeze(self):
        fid, frm, to = self.record_freeze("manual", self.current, "manual_report", None, True)
        self.notify("Freeze recorded", f"Load raised {level_name(*frm)} -> {level_name(*to)}." if to
                    else f"Already at the top of the ladder ({level_name(*frm)}).", "warning" if not to else "info")
        return to

    def resolve_prompt(self, was_freeze: bool):
        with self.lock:
            p, self.pending_prompt = self.pending_prompt, None
            if not p or was_freeze:
                return
            st = self.state.stats(*p["level"])
            st.freezes = max(0, st.freezes - 1)
            st.dismissed_freezes += 1
            self.state.total_freezes = max(0, self.state.total_freezes - 1)
            self.events.append("freeze_dismissed", self.sid, id=p["freeze_id"], source="boot")
            if p["to"] and list(self.current) == p["to"]:
                self._apply_level(*p["from"], "freeze dismissed by user")
            else:
                save_json(self.p.state, self.state.to_dict())
            self._state_version += 1

    # ================================================================ settings

    def update_settings(self, changes, source="user"):
        with self.lock:
            new = self.settings.validated(changes)
            old = self.settings
            self.settings = new
            save_json(self.p.settings, new.to_dict())
            diff = {k: v for k, v in new.to_dict().items() if old.to_dict().get(k) != v}
            self.events.append("settings_change", self.sid, source=source, changes=diff)
            ladder = new.ladder()
            if self.current not in ladder:
                i = max(0, self._index(ladder, self.current))
                self._apply_level(*ladder[i], "settings changed")
            elif old.mode != new.mode or old.pin_workers != new.pin_workers or old.prefer_physical_cores != new.prefer_physical_cores:
                self._apply_level(*self.current, "settings changed")
            if old.report_interval_minutes != new.report_interval_minutes:
                self._next_report = time.time() + new.report_interval_minutes * 60
            self._state_version += 1
            return diff

    # ================================================================ main loop

    def _loop(self):
        if osinfo.IS_WINDOWS:
            try:
                import ctypes
                ctypes.windll.kernel32.SetThreadPriority(ctypes.windll.kernel32.GetCurrentThread(), 2)  # HIGHEST
            except Exception:
                pass
        pending_stall = None
        while not self.stop_event.is_set():
            before = osinfo.unbiased_seconds()
            susp_before = osinfo.suspended_seconds_total()
            time.sleep(1.0)
            after = osinfo.unbiased_seconds()
            slept = osinfo.suspended_seconds_total() - susp_before
            overshoot = after - before - 1.0
            try:
                if overshoot >= self.settings.stall_log_seconds and pending_stall is None:
                    pending_stall = {"seconds": overshoot, "at": time.time(), "suspend": slept}
                if pending_stall and time.time() - pending_stall["at"] >= 10:
                    self._evaluate_stall(pending_stall)
                    pending_stall = None
                self._tick(max(0.2, after - before))
            except Exception as e:  # keep the loop alive no matter what
                self.events.append("error", self.sid, where="engine.tick", message=f"{type(e).__name__}: {e}")
                time.sleep(1)

    def _tick(self, dt):
        usage = self.mon.sample()
        cpus = self.gen.cpus
        busy = self.gen.take_busy(dt)
        n = len(busy)
        s = self.settings
        target = self.state.current_percent / 100.0
        paused = self.paused()
        with self.lock:
            if len(self._duty_cmd) != n:
                self._duty_cmd = [target] * n
            own = sum(busy)
            loaded = [usage[c] for c in cpus if c is not None and c < len(usage)]
            if paused:
                self._duty_cmd = [0.0] * n
                self._yielding = 0.0
            elif s.mode == "collective":
                # The machine as a whole must keep `cores x target` worth of CPU busy. Whatever other
                # programs already use counts; the keeper only fills what is missing.
                required = n * target
                others = max(0.0, sum(usage) - own)
                need_each = max(0.0, min(1.0, (required - others) / n)) if n else 0.0
                self._yielding = max(0.0, min(1.0, 1.0 - need_each / target)) if target else 0.0
                for i in range(n):
                    self._duty_cmd[i] = _clamp(self._duty_cmd[i] + 0.6 * (need_each - busy[i]), 0.0, 1.0)
            elif s.mode == "per_core":
                yields = []
                for i, c in enumerate(cpus):
                    u = usage[c] if c is not None and c < len(usage) else busy[i]
                    others_c = max(0.0, u - busy[i])
                    yields.append(min(1.0, others_c / target) if target else 0.0)
                    self._duty_cmd[i] = _clamp(self._duty_cmd[i] + 0.6 * (target - u), 0.0, min(1.0, target + 0.25))
                self._yielding = sum(yields) / len(yields) if yields else 0.0
            else:  # fixed
                for i in range(n):
                    self._duty_cmd[i] = _clamp(self._duty_cmd[i] + 0.6 * (target - busy[i]), 0.0, min(1.0, target + 0.3))
                self._yielding = 0.0
            for i, d in enumerate(self._duty_cmd):
                self.gen.set_duty(i, d)
            if not paused:
                self.state.stats(*self.current).runtime_hours += dt / 3600.0

            total = sum(usage) / len(usage) if usage else 0.0
            self.samples.append({"t": round(time.time(), 1), "total": round(total * 100, 1),
                                 "own": round(own / max(1, len(usage)) * 100, 1),
                                 "loaded": round(sum(loaded) / len(loaded) * 100, 1) if loaded else None})
            a = self._agg
            a["total"] += total
            a["loaded"] += sum(loaded) / len(loaded) if loaded else 0.0
            a["own"] += own / n if n else 0.0
            a["n"] += 1

            now = time.time()
            if now - self._last_alive >= 15:
                self._write_alive()
                self._last_alive = now
                self.gen.restart_dead()
            if self._session_end_written and self._session_end_at and now - self._session_end_at > 60:
                # shutdown was announced but we are still running: it was cancelled
                self.events.append("session_resumed", self.sid)
                self._session_end_written, self._session_end_at = False, None
            if now >= self._next_report:
                self._write_heartbeat()
                save_json(self.p.state, self.state.to_dict())
                self._next_report = now + s.report_interval_minutes * 60
            if not self._verified_change and now - self.session_start.timestamp() > 300:
                self._verified_change = True
                if self.ai:
                    self.ai.changes.mark_running_ok()
        if self.ai and now - self._last_ai_tick >= 30:
            self._last_ai_tick = now
            try:
                self.ai.tick()
            except Exception as e:
                self.events.append("error", self.sid, where="ai.tick", message=f"{type(e).__name__}: {e}")

    def _evaluate_stall(self, st):
        secs = st["seconds"]
        if st["suspend"] > 1.0:
            self.events.append("stall_ignored", self.sid, seconds=round(secs, 1), why="system was asleep")
            return
        with self.lock:
            self._stalls += 1
            self._agg["stalls"] += 1
            self._longest_stall = max(self._longest_stall, secs)
            self._last_stall = now_iso()
            self.state.stats(*self.current).stalls += 1
            self.events.append("stall", self.sid, seconds=round(secs, 1), cores=self.current[0], percent=self.current[1])
        if secs >= self.settings.stall_freeze_seconds:
            fid, frm, to = self.record_freeze("stall", self.current, f"stall_{round(secs)}s", None, self.settings.escalate_on_long_stall)
            self.notify(f"The system froze for {round(secs)} s",
                        f"Recorded as a freeze. Load raised {level_name(*frm)} -> {level_name(*to)}." if to
                        else f"Recorded as a freeze at {level_name(*frm)}.", "warning")
        else:
            self.notify("Short stall detected", f"The system did not respond for {secs:.1f} s (logged).", "info")

    def _write_heartbeat(self):
        a = self._agg
        n = max(1, a["n"])
        pct, ac = osinfo.battery()
        try:
            self._last_top = self.mon.top_processes(exclude_pids=set(self.gen.pids) | {os.getpid()}) if self.mon else []
        except Exception:
            self._last_top = []
        self.events.append("heartbeat", self.sid, cores=self.current[0], percent=self.current[1], mode=self.settings.mode,
                           cpu_total=round(a["total"] / n * 100, 1), cpu_loaded=round(a["loaded"] / n * 100, 1),
                           keeper_duty=round(a["own"] / n * 100, 1), stalls=a["stalls"], paused=self.paused(),
                           uptime_min=round((datetime.now(timezone.utc) - self.session_start).total_seconds() / 60, 1),
                           battery=pct, ac=ac, top=self._last_top)
        self._last_report = now_iso()
        self._agg = {"total": 0.0, "loaded": 0.0, "own": 0.0, "n": 0, "stalls": 0}

    # ================================================================ views for the API / AI

    def status(self):
        with self.lock:
            cpus = self.gen.cpus
            usage = self.mon.core_usage if self.mon else []
            duties = self.gen.duties()
            nxt = self.next_level()
            cur = self.current
            return {
                "version": VERSION, "platform": f"{platform.system()} {platform.release()}", "dev": self.dev,
                "session_id": self.sid, "session_start": self.session_start.isoformat(), "boot": self.boot.isoformat(),
                "level": list(cur), "level_name": level_name(*cur), "mode": self.settings.mode,
                "paused_until": self.state.paused_until if self.paused() else None,
                "yielding": round(self._yielding, 3),
                "cpu_total": round((self.mon.total if self.mon else 0) * 100, 1),
                "logical_cpus": os.cpu_count(),
                "workers": [{"cpu": c, "usage": round(usage[c] * 100, 1) if c is not None and c < len(usage) else None,
                             "duty": round(duties[i] * 100, 1) if i < len(duties) else None} for i, c in enumerate(cpus)],
                "last_report": self._last_report,
                "next_report": datetime.fromtimestamp(self._next_report, timezone.utc).astimezone().isoformat(),
                "report_interval_minutes": self.settings.report_interval_minutes,
                "stalls": self._stalls, "longest_stall": round(self._longest_stall, 1), "last_stall": self._last_stall,
                "total_freezes": self.state.total_freezes,
                "next_level": list(nxt) if nxt else None, "next_level_name": level_name(*nxt) if nxt else None,
                "previous_powerup": {"cls": (self.analysis or {}).get("cls"),
                                     "label": class_label((self.analysis or {}).get("cls"))[0],
                                     "tone": class_label((self.analysis or {}).get("cls"))[1],
                                     "details": (self.analysis or {}).get("details", "")},
                "prompt": self.pending_prompt,
                "top_processes": self._last_top,
                "state_version": self._state_version,
                "notice_seq": self._notice_seq,
                "ai": self.ai.summary() if self.ai else None,
            }

    def levels(self):
        with self.lock:
            ladder = self.settings.ladder()
            keys = set(ladder) | {(v.cores, v.percent) for v in self.state.levels.values()}
            out = []
            for (c, p) in sorted(keys):
                st = self.state.stats(c, p, create=False)
                d = st.__dict__.copy() if st else {"cores": c, "percent": p, "runtime_hours": 0, "sessions": 0, "freezes": 0,
                                                   "stalls": 0, "dismissed_freezes": 0, "first_used": None, "last_used": None,
                                                   "last_freeze": None}
                d["status"] = self.state.status_of(st, self.settings) if st else "untested"
                d["current"] = (c, p) == self.current
                d["on_ladder"] = (c, p) in ladder
                d["name"] = level_name(c, p)
                out.append(d)
            return out


def _clamp(v, lo, hi):
    return lo if v < lo else hi if v > hi else v
