"""Unit tests (stdlib unittest). Run: python -m unittest discover -s tests -t .

These tests are also the safety gate for AI code changes: a proposed change is only applicable when
they pass on a staged copy of the code. PROTECTED from AI edits.
"""
import json
import os
import shutil
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from cpuloadkeeper import analyzer, guard, history, osinfo
from cpuloadkeeper.ai import changes as chg
from cpuloadkeeper.config import Settings, State
from cpuloadkeeper.paths import DataPaths
from cpuloadkeeper.storage import EventLog, load_json, save_json

NOW = datetime.now(timezone.utc).astimezone()


class TmpCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="clk-test-"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)


class SettingsTests(unittest.TestCase):
    def test_defaults_and_ladder_order(self):
        s = Settings.from_dict({"max_cores": 2, "start_percent": 20, "step_percent": 10, "max_percent": 40})
        self.assertEqual(s.ladder(), [(1, 20), (1, 30), (1, 40), (2, 20), (2, 30), (2, 40)][: len(s.ladder())])
        self.assertEqual(s.ladder()[0], (1, 20))

    def test_validation_clamps_and_rejects(self):
        s = Settings()
        self.assertEqual(s.validated({"start_percent": 500}).start_percent, 100)
        self.assertEqual(s.validated({"mode": "bogus"}).mode, "collective")
        self.assertTrue(s.validated({"pin_workers": "false"}).pin_workers is False)
        with self.assertRaises(ValueError):
            s.validated({"no_such_setting": 1})
        with self.assertRaises(ValueError):
            s.validated({"step_percent": "abc"})
        self.assertGreaterEqual(s.validated({"stall_log_seconds": 30, "stall_freeze_seconds": 5}).stall_freeze_seconds, 30)

    def test_state_roundtrip(self):
        st = State(current_cores=1, current_percent=30)
        st.stats(1, 30).freezes = 2
        st2 = State.from_dict(json.loads(json.dumps(st.to_dict())))
        self.assertEqual(st2.stats(1, 30).freezes, 2)
        self.assertEqual(st2.status_of(st2.stats(1, 30), Settings()), "froze")


class StorageTests(TmpCase):
    def test_eventlog_survives_torn_write(self):
        log = EventLog(self.tmp / "e.jsonl")
        log.append("session_start", "a", cores=1, percent=20)
        log.append("heartbeat", "a", cores=1, percent=20)
        with open(self.tmp / "e.jsonl", "ab") as f:
            f.write(b'{"t": "2026-11-2\x00\x00\x00')
        self.assertEqual([e["type"] for e in log.read()], ["session_start", "heartbeat"])

    def test_json_backup_used_when_main_is_corrupt(self):
        p = self.tmp / "s.json"
        save_json(p, {"v": 1})
        save_json(p, {"v": 2})
        p.write_bytes(b"\x00\x00{garbage")
        self.assertEqual(load_json(p), {"v": 1})


def _session(**kw):
    base = {"sid": "prev", "start": (NOW - timedelta(hours=5)).isoformat(), "boot": (NOW - timedelta(hours=5, minutes=1)).isoformat(),
            "last_alive": (NOW - timedelta(hours=1)).isoformat(), "end_reason": None, "end": None,
            "last_level": [1, 20], "last_battery": 80, "last_on_ac": True}
    base.update(kw)
    return base


def _ev(kind, minutes_ago, **data):
    return {"kind": kind, "time": NOW - timedelta(minutes=minutes_ago), "data": data, "text": kind}


class AnalyzerTests(unittest.TestCase):
    def run_a(self, prev, evidence, boot=NOW):
        return analyzer.analyze(prev, None, None, boot, Settings(), lambda since: evidence)

    def test_clean_marker(self):
        r = self.run_a(_session(end_reason="os_shutdown", end=(NOW - timedelta(hours=1)).isoformat()), [])
        self.assertEqual(r["cls"], "clean_os_shutdown")
        self.assertFalse(r["is_freeze"])

    def test_power_button(self):
        r = self.run_a(_session(), [_ev("kernel_power_41", 30, BugcheckCode="0", PowerButtonTimestamp="133", SleepInProgress="0")])
        self.assertEqual(r["cls"], "forced_power_button")
        self.assertTrue(r["is_freeze"])

    def test_unexpected_power_off_and_bugcheck(self):
        r = self.run_a(_session(), [_ev("kernel_power_41", 30, BugcheckCode="0", PowerButtonTimestamp="0")])
        self.assertEqual((r["cls"], r["is_freeze"]), ("unexpected_power_off", True))
        r = self.run_a(_session(), [_ev("kernel_power_41", 30, BugcheckCode="257")])
        self.assertEqual(r["cls"], "bugcheck_0x101")

    def test_old_41_before_last_alive_is_ignored(self):
        r = self.run_a(_session(), [_ev("kernel_power_41", 600, BugcheckCode="0"), _ev("requested_shutdown_1074", 30)])
        self.assertEqual(r["cls"], "clean_os_shutdown_unrecorded")

    def test_battery_depleted(self):
        r = self.run_a(_session(last_battery=3, last_on_ac=False), [_ev("kernel_power_41", 30, BugcheckCode="0")])
        self.assertEqual((r["cls"], r["is_freeze"]), ("battery_depleted", False))

    def test_same_boot_is_not_a_freeze(self):
        prev = _session(boot=NOW.isoformat())
        r = self.run_a(prev, [], boot=NOW + timedelta(seconds=20))
        self.assertEqual((r["cls"], r["is_freeze"]), ("app_terminated", False))

    def test_linux_journal(self):
        self.assertEqual(self.run_a(_session(), [_ev("journal_clean_shutdown", 30)])["cls"], "clean_os_shutdown_unrecorded")
        r = self.run_a(_session(), [_ev("journal_no_shutdown", 30)])
        self.assertEqual((r["cls"], r["is_freeze"]), ("unexpected_power_off", True))
        self.assertEqual(self.run_a(_session(), [_ev("kernel_panic_pstore", 30)])["cls"], "kernel_panic")

    def test_no_evidence_is_a_freeze(self):
        self.assertEqual(self.run_a(_session(), [])["cls"], "unclean_unknown")


class HistoryTests(TmpCase):
    def test_sessions_and_dismissed_freeze(self):
        log = EventLog(self.tmp / "e.jsonl")
        log.append("session_start", "a", cores=1, percent=20, boot="x")
        log.append("heartbeat", "a", cores=1, percent=20, cpu_total=10)
        log.append("session_start", "b", cores=1, percent=20, boot="y")
        log.append("session_analysis", "b", prev_sid="a", cls="unexpected_power_off", is_freeze=True, details="d")
        log.append("freeze", "b", id="f1", source="boot", prev_sid="a", cls="unexpected_power_off", cores=1, percent=20)
        s = history.build_sessions(log.read())
        self.assertTrue(s[0]["ended_in_freeze"])
        self.assertEqual(s[0]["avg_cpu"], 10.0)
        log.append("freeze_dismissed", "b", id="f1", source="boot")
        s = history.build_sessions(log.read())
        self.assertFalse(s[0]["ended_in_freeze"])
        self.assertTrue(s[0]["freeze_dismissed"])
        report = history.build_report(s, State(current_cores=1, current_percent=20), Settings())
        self.assertIn("POWER-UP HISTORY", report)


class OsInfoTests(unittest.TestCase):
    def test_systemtime_parse(self):
        t = osinfo._parse_systemtime("2026-11-20T06:48:25.1234567Z")
        self.assertEqual(t.astimezone(timezone.utc).strftime("%H:%M:%S"), "06:48:25")

    def test_cpu_order_and_clocks(self):
        order = osinfo.cpu_order(True)
        self.assertEqual(sorted(order), list(range(len(order))))
        self.assertGreaterEqual(osinfo.suspended_seconds_total(), -1)
        self.assertGreater(osinfo.unbiased_seconds(), 0)


class _NoTestChanges(chg.ChangeManager):
    def run_tests(self, overlay=None, timeout=300):
        return {"passed": True, "steps": [], "t": "now"}


class ChangeTests(TmpCase):
    def setUp(self):
        super().setUp()
        self.app = self.tmp / "app"
        (self.app / "cpuloadkeeper").mkdir(parents=True)
        (self.app / "cpuloadkeeper" / "engine.py").write_text("A = 1\nB = 2\n", encoding="utf-8")
        self.p = DataPaths(self.tmp / "data")
        self.p.ensure()
        self.cm = _NoTestChanges(self.p, EventLog(self.p.events), lambda: "s", app_dir=self.app)

    def test_protected_and_invalid_edits(self):
        for path in ("cpuloadkeeper/guard.py", "tests/test_core.py", "install.ps1", "../evil.py", "cpuloadkeeper/x.exe"):
            with self.assertRaises(chg.ChangeError):
                self.cm.propose([{"path": path, "old_text": "", "new_text": "x"}], "t", "r", "e")
        with self.assertRaises(chg.ChangeError):
            self.cm.propose([{"path": "cpuloadkeeper/engine.py", "old_text": "C = 3", "new_text": "x"}], "t", "r", "e")

    def test_apply_revert_and_guard_rollback(self):
        m = self.cm.propose([{"path": "cpuloadkeeper/engine.py", "old_text": "B = 2", "new_text": "B = 3"}], "t", "r", "e")
        self.assertEqual(m["status"], "awaiting_approval")
        self.assertIn("+B = 3", self.cm.get(m["id"])["diff"])
        self.cm.apply(m["id"])
        f = self.app / "cpuloadkeeper" / "engine.py"
        self.assertIn("B = 3", f.read_text())
        self.assertTrue(self.p.pending_change.exists())
        self.cm.revert(m["id"])
        self.assertIn("B = 2", f.read_text())

        m2 = self.cm.propose([{"path": "cpuloadkeeper/engine.py", "old_text": "A = 1", "new_text": "A = 9"}], "t", "r", "e")
        self.cm.apply(m2["id"])
        old_app = guard.APP_DIR
        guard.APP_DIR = self.app
        try:
            self.assertTrue(guard.rollback_pending(self.p.root, "test"))
        finally:
            guard.APP_DIR = old_app
        self.assertIn("A = 1", f.read_text())
        self.assertEqual(self.cm.get(m2["id"])["status"], "rolled_back")

    def test_new_file_and_auto_apply(self):
        m = self.cm.propose([{"path": "cpuloadkeeper/extra.py", "old_text": "", "new_text": "X = 1\n"}], "t", "r", "e",
                            require_approval=False)
        self.assertEqual(m["status"], "applied")
        self.assertTrue((self.app / "cpuloadkeeper" / "extra.py").exists())


if __name__ == "__main__":
    unittest.main()
