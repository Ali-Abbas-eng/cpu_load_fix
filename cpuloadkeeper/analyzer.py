"""Decides how the previous power-up ended.

Inputs: our own clean-shutdown markers, the alive file, battery level from the last report and
OS evidence (Windows: Kernel-Power 41 / EventLog 6008 / User32 1074; Linux: the previous boot's
journal and pstore crash records).
"""
from datetime import timedelta

from .storage import parse_time


def analyze(prev, alive_sid, alive_time, current_boot, settings, evidence_fn):
    start = parse_time(prev["start"])
    last_alive = parse_time(prev["last_alive"])
    if alive_sid == prev["sid"] and alive_time and (last_alive is None or alive_time > last_alive):
        last_alive = alive_time
    r = {"prev_sid": prev["sid"], "cls": None, "is_freeze": False, "details": "",
         "level": prev.get("last_level"), "last_alive": last_alive.isoformat() if last_alive else None,
         "prev_start": prev["start"], "evidence": []}

    boot = parse_time(prev.get("boot"))
    same_boot = boot is not None and abs((boot - current_boot).total_seconds()) < 120
    if same_boot and not prev["end_reason"]:
        r["cls"] = "app_terminated"
        r["details"] = "No end marker, but the computer was not restarted (the service crashed, was killed or was restarted)."
        return r
    if same_boot:
        r["cls"] = "clean_" + prev["end_reason"]
        r["details"] = f"Ended with a '{prev['end_reason']}' marker; same power-up."
        return r

    evidence = evidence_fn((start or last_alive) - timedelta(minutes=1))
    r["evidence"] = [e["text"] for e in evidence]
    after = (last_alive - timedelta(minutes=2)) if last_alive else None

    def later(e):
        return e.get("time") is None or after is None or e["time"] >= after

    kp41 = next((e for e in evidence if e["kind"] == "kernel_power_41" and later(e)), None)
    ev6008 = next((e for e in evidence if e["kind"] == "unexpected_shutdown_6008" and later(e)), None)
    ev1074 = next((e for e in reversed(evidence) if e["kind"] == "requested_shutdown_1074" and later(e)), None)
    j_clean = next((e for e in evidence if e["kind"] == "journal_clean_shutdown"), None)
    j_dirty = next((e for e in evidence if e["kind"] == "journal_no_shutdown"), None)
    panic = next((e for e in evidence if e["kind"] == "kernel_panic_pstore" and later(e)), None)

    if prev["end_reason"]:
        r["cls"] = "clean_" + prev["end_reason"]
        r["details"] = f"The session wrote a '{prev['end_reason']}' marker at {prev['end']}."
        end = parse_time(prev["end"])
        if kp41 and end and kp41["time"] and kp41["time"] > end:
            r["cls"] = "unclean_while_stopped" if prev["end_reason"] in ("user_exit", "service_stopped") else "hang_during_shutdown"
            r["details"] += f" But Windows logged {kp41['text']} at {kp41['time']:%Y-%m-%d %H:%M:%S}."
        return r

    r["details"] = f"No clean-shutdown marker; last alive {last_alive:%Y-%m-%d %H:%M:%S}." if last_alive else "No clean-shutdown marker."
    low_battery = prev.get("last_battery") is not None and prev["last_battery"] <= 5 and not prev.get("last_on_ac", True)

    if kp41:
        d = kp41["data"]
        bug = _int(d.get("BugcheckCode"))
        r["details"] += f" {kp41['text']} at {kp41['time']:%Y-%m-%d %H:%M:%S}."
        if bug:
            r["cls"], r["is_freeze"] = f"bugcheck_0x{bug:X}", settings.treat_bugcheck_as_freeze
        elif _int(d.get("PowerButtonTimestamp")):
            r["cls"], r["is_freeze"] = "forced_power_button", True
        elif _int(d.get("SleepInProgress")):
            r["cls"], r["is_freeze"] = "froze_during_sleep", True
        elif low_battery:
            r["cls"] = "battery_depleted"
            r["details"] += f" Battery was at {prev['last_battery']}% on battery power."
        else:
            r["cls"], r["is_freeze"] = "unexpected_power_off", True
        return r

    if panic:
        r["cls"], r["is_freeze"] = "kernel_panic", settings.treat_bugcheck_as_freeze
        r["details"] += f" {panic['text']}."
        return r

    if ev1074 or j_clean:
        r["cls"] = "clean_os_shutdown_unrecorded"
        r["details"] += " " + (ev1074 or j_clean)["text"] + "."
        return r

    if low_battery:
        r["cls"] = "battery_depleted"
        r["details"] += f" Battery was at {prev['last_battery']}% on battery power."
        return r

    r["cls"], r["is_freeze"] = ("unexpected_power_off" if (ev6008 or j_dirty) else "unclean_unknown"), True
    if ev6008 or j_dirty:
        r["details"] += " " + (ev6008 or j_dirty)["text"] + "."
    return r


def _int(v):
    try:
        v = str(v).strip()
        return int(v, 16) if v.lower().startswith("0x") else int(v)
    except (TypeError, ValueError):
        return 0
