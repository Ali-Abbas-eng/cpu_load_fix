"""Rebuilds power-up sessions from the event log and renders the full history report."""
from .config import level_name
from .storage import parse_time

CLASS_LABELS = {
    "first_run": ("First run", "neutral"),
    "current": ("Running now", "neutral"),
    "clean_os_shutdown": ("Normal shutdown / restart", "good"),
    "clean_service_stopped": ("Service stopped", "neutral"),
    "clean_user_exit": ("Stopped by user", "neutral"),
    "clean_restart": ("Service restarted", "neutral"),
    "clean_logoff": ("Signed out", "good"),
    "clean_os_shutdown_unrecorded": ("Normal shutdown (from OS log)", "good"),
    "app_terminated": ("Service restarted (same power-up)", "neutral"),
    "forced_power_button": ("Freeze - power button held", "critical"),
    "unexpected_power_off": ("Freeze - unexpected power-off", "critical"),
    "froze_during_sleep": ("Freeze - during sleep transition", "critical"),
    "unclean_unknown": ("Freeze - no shutdown recorded", "critical"),
    "kernel_panic": ("Crash - kernel panic", "critical"),
    "battery_depleted": ("Battery ran out", "warning"),
    "unclean_while_stopped": ("Forced off while service was stopped", "warning"),
    "hang_during_shutdown": ("Hung during shutdown", "warning"),
}


def class_label(cls):
    if not cls:
        return ("-", "neutral")
    if cls.startswith("bugcheck_"):
        return (f"Crash - blue screen {cls[9:]}", "critical")
    return CLASS_LABELS.get(cls, (cls, "neutral"))


def _lvl(ev, prefix=""):
    c, p = ev.get(prefix + "cores"), ev.get(prefix + "percent")
    return [int(c), int(p)] if c is not None and p is not None else None


def build_sessions(events):
    sessions, by_sid, freeze_owner = [], {}, {}
    for e in events:
        sid, typ, t = e.get("sid"), e.get("type"), e.get("t")
        if not sid or not t:
            continue
        s = by_sid.get(sid)
        if s is None:
            s = by_sid[sid] = {
                "sid": sid, "start": t, "boot": None, "last_alive": t, "end_reason": None, "end": None,
                "start_level": None, "last_level": None, "levels_used": [], "heartbeats": 0, "stalls": 0,
                "longest_stall": 0.0, "live_freezes": 0, "last_battery": None, "last_on_ac": True,
                "classification": None, "ended_in_freeze": False, "freeze_dismissed": False, "details": "",
                "cpu_sum": 0.0, "platform": None, "version": None, "event_count": 0,
            }
            sessions.append(s)
        s["event_count"] += 1
        if t > s["last_alive"]:
            s["last_alive"] = t
        if typ == "session_start":
            s["boot"] = e.get("boot")
            s["platform"] = e.get("platform")
            s["version"] = e.get("version")
            s["start_level"] = _lvl(e)
            _set_level(s, _lvl(e))
        elif typ == "heartbeat":
            s["heartbeats"] += 1
            _set_level(s, _lvl(e))
            s["last_battery"] = e.get("battery")
            s["last_on_ac"] = e.get("ac", True)
            s["cpu_sum"] += float(e.get("cpu_total") or 0)
        elif typ == "level_change":
            _set_level(s, _lvl(e, "to_"))
        elif typ == "stall":
            s["stalls"] += 1
            s["longest_stall"] = max(s["longest_stall"], float(e.get("seconds") or 0))
        elif typ == "session_end":
            s["end_reason"], s["end"] = e.get("reason"), t
        elif typ == "session_resumed":
            s["end_reason"], s["end"] = None, None
        elif typ == "session_analysis":
            prev = by_sid.get(e.get("prev_sid"))
            if prev:
                prev["classification"] = e.get("cls")
                prev["ended_in_freeze"] = bool(e.get("is_freeze"))
                prev["details"] = e.get("details") or ""
        elif typ == "freeze":
            target = s
            if e.get("source") == "boot" and e.get("prev_sid") in by_sid:
                target = by_sid[e["prev_sid"]]
            else:
                s["live_freezes"] += 1
            if e.get("id"):
                freeze_owner[e["id"]] = (target, e.get("source"))
        elif typ == "freeze_dismissed":
            owner = freeze_owner.get(e.get("id"))
            if owner:
                target, src = owner
                if src == "boot":
                    target["freeze_dismissed"], target["ended_in_freeze"] = True, False
                else:
                    target["live_freezes"] = max(0, target["live_freezes"] - 1)
    for s in sessions:
        s["avg_cpu"] = round(s.pop("cpu_sum") / s["heartbeats"], 1) if s["heartbeats"] else None
        st, la = parse_time(s["start"]), parse_time(s["end"] or s["last_alive"])
        s["duration_s"] = int((la - st).total_seconds()) if st and la else 0
        lab, tone = class_label(s["classification"] or (("clean_" + s["end_reason"]) if s["end_reason"] else None))
        s["label"], s["tone"] = lab, tone
    sessions.sort(key=lambda x: x["start"])
    return sessions


def _set_level(s, l):
    if not l:
        return
    s["last_level"] = l
    name = f"{l[0]}c@{l[1]}%"
    if name not in s["levels_used"]:
        s["levels_used"].append(name)


def fmt_duration(seconds):
    seconds = max(0, int(seconds))
    d, r = divmod(seconds, 86400)
    h, r = divmod(r, 3600)
    m, s = divmod(r, 60)
    if d:
        return f"{d}d {h}h {m}m"
    if h:
        return f"{h}h {m}m"
    if m:
        return f"{m}m {s}s"
    return f"{s}s"


def build_report(sessions, state, settings, max_sessions=None):
    from .storage import now_iso
    L = ["CPU Load Keeper - full power-up history report", f"Generated: {now_iso()}", "",
         "CURRENT CRITERIA",
         f"  Level        : {level_name(state.current_cores, state.current_percent)}",
         f"  Mode         : {settings.mode}",
         f"  Ladder       : {settings.start_percent}%..{settings.max_percent}% step {settings.step_percent}%, 1..{settings.max_cores} cores",
         f"  Report every : {settings.report_interval_minutes} min",
         f"  Stall log / freeze threshold: {settings.stall_log_seconds}s / {settings.stall_freeze_seconds}s",
         f"  Total freezes recorded: {state.total_freezes}", "", "LOADS TRIED",
         f"  {'Level':<16} {'Status':<9} {'Runtime':>10} {'Sessions':>8} {'Freezes':>8} {'Stalls':>7}"]
    for (c, p) in sorted({(v.cores, v.percent) for v in state.levels.values()}):
        st = state.stats(c, p)
        L.append(f"  {level_name(c, p):<16} {state.status_of(st, settings):<9} {fmt_duration(st.runtime_hours * 3600):>10} "
                 f"{st.sessions:>8} {st.freezes:>8} {st.stalls:>7}")
    shown = sessions[-max_sessions:] if max_sessions else sessions
    L += ["", f"POWER-UP HISTORY ({len(sessions)} sessions{', last ' + str(len(shown)) + ' shown' if len(shown) < len(sessions) else ''}, newest first)"]
    for s in reversed(shown):
        L += ["", f"== Session {s['start']}  (power-up {s['boot']}, {s.get('platform') or '?'})",
              f"   Ran for     : {fmt_duration(s['duration_s'])}, last alive {s['last_alive']}",
              f"   Ended       : {s['end_reason'] or 'no clean shutdown recorded'} -> {s['label']}"
              + (" (dismissed by user)" if s["freeze_dismissed"] else "")]
        if s["details"]:
            L.append(f"   Evidence    : {s['details']}")
        L.append(f"   Levels used : {', '.join(s['levels_used'])}")
        L.append(f"   Reports     : {s['heartbeats']} (avg CPU {s['avg_cpu']}%), stalls: {s['stalls']}"
                 + (f" (longest {s['longest_stall']:.1f}s)" if s["stalls"] else "") + f", live freezes: {s['live_freezes']}")
    return "\n".join(L) + "\n"
