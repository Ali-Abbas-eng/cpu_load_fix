"""Settings (user-tunable criteria) and persistent state, with validation.

Every change - from the dashboard or from the AI agent - goes through ``Settings.validated``
so values always stay inside safe bounds.
"""
import os
from dataclasses import dataclass, field, asdict, fields

MODES = ("collective", "per_core", "fixed")


@dataclass
class Settings:
    # load
    mode: str = "collective"           # collective | per_core | fixed
    start_percent: int = 20
    step_percent: int = 10
    max_percent: int = 80
    max_cores: int = field(default_factory=lambda: os.cpu_count() or 1)
    prefer_physical_cores: bool = True
    pin_workers: bool = True           # pin each worker to one logical CPU (always on in per_core mode)
    # reporting & detection
    report_interval_minutes: int = 5
    stall_log_seconds: int = 3
    stall_freeze_seconds: int = 20
    escalate_on_long_stall: bool = True
    auto_escalate_on_unclean_shutdown: bool = True
    ask_after_unclean_shutdown: bool = True
    treat_bugcheck_as_freeze: bool = True
    stable_hours: int = 48
    # misc
    api_port: int = 47613

    BOUNDS = {
        "start_percent": (5, 100), "step_percent": (1, 50), "max_percent": (5, 100),
        "report_interval_minutes": (1, 60), "stall_log_seconds": (2, 60),
        "stall_freeze_seconds": (2, 600), "stable_hours": (1, 1440), "api_port": (1024, 65535),
    }
    DESCRIPTIONS = {
        "mode": "collective: the loaded cores' worth of CPU must be busy across the whole machine - other "
                "programs' load counts, the keeper only fills the gap. per_core: each pinned CPU is topped up "
                "to the target. fixed: always add the target load.",
        "start_percent": "First rung of the load ladder (percent per core).",
        "step_percent": "How much the load rises after each freeze.",
        "max_percent": "After this percent, one more core is added and the percent restarts.",
        "max_cores": "Maximum number of logical CPUs that may be loaded.",
        "prefer_physical_cores": "Load CPU 0,2,4,... (one per physical core) before hyper-thread siblings.",
        "pin_workers": "Pin each load worker to its own logical CPU.",
        "report_interval_minutes": "Heartbeat report interval.",
        "stall_log_seconds": "Log a stall when the system was unresponsive this long.",
        "stall_freeze_seconds": "A stall this long counts as a freeze even if the system recovers.",
        "escalate_on_long_stall": "Raise the load after a stall that counts as a freeze.",
        "auto_escalate_on_unclean_shutdown": "Raise the load when the previous power-up ended in a freeze.",
        "ask_after_unclean_shutdown": "Ask the user to confirm detected freezes (lets them undo).",
        "treat_bugcheck_as_freeze": "Count blue screens / kernel panics as freezes.",
        "stable_hours": "Runtime without a freeze after which a level is marked stable.",
        "api_port": "Local port of the dashboard/API (127.0.0.1 only). Needs a service restart.",
    }

    @classmethod
    def from_dict(cls, d):
        s = cls()
        return s.validated(d or {}, strict=False)

    def to_dict(self):
        return asdict(self)

    def validated(self, changes: dict, strict=True):
        """Return a new Settings with ``changes`` applied. With strict=True unknown keys or bad types raise."""
        cur = asdict(self)
        names = {f.name: f for f in fields(self)}
        for k, v in changes.items():
            if k not in names:
                if strict:
                    raise ValueError(f"unknown setting '{k}'")
                continue
            typ = type(cur[k])
            try:
                if typ is bool:
                    if isinstance(v, str):
                        v = v.strip().lower() in ("1", "true", "yes", "on")
                    else:
                        v = bool(v)
                elif typ is int:
                    v = int(v)
                else:
                    v = str(v)
            except (TypeError, ValueError):
                if strict:
                    raise ValueError(f"bad value for '{k}': {v!r}")
                continue
            cur[k] = v
        out = Settings(**cur)
        out._normalize()
        return out

    def _normalize(self):
        if self.mode not in MODES:
            self.mode = "collective"
        for k, (lo, hi) in self.BOUNDS.items():
            setattr(self, k, max(lo, min(hi, getattr(self, k))))
        self.max_percent = max(self.max_percent, self.start_percent)
        self.max_cores = max(1, min(self.max_cores, os.cpu_count() or 1, 64))
        self.stall_freeze_seconds = max(self.stall_freeze_seconds, self.stall_log_seconds)

    def ladder(self):
        out = []
        for c in range(1, self.max_cores + 1):
            p = self.start_percent
            while p <= self.max_percent:
                out.append((c, p))
                p += self.step_percent
        return out


def level_key(cores, percent):
    return f"{cores}x{percent}"


def level_name(cores, percent):
    return f"{cores} core{'s' if cores != 1 else ''} @ {percent}%"


@dataclass
class LevelStats:
    cores: int
    percent: int
    runtime_hours: float = 0.0
    sessions: int = 0
    freezes: int = 0
    stalls: int = 0
    dismissed_freezes: int = 0
    first_used: str = None
    last_used: str = None
    last_freeze: str = None


@dataclass
class State:
    current_cores: int = 0
    current_percent: int = 0
    total_freezes: int = 0
    paused_until: str = None
    levels: dict = field(default_factory=dict)   # key -> LevelStats dict

    @classmethod
    def from_dict(cls, d):
        d = dict(d or {})
        s = cls(**{k: d[k] for k in ("current_cores", "current_percent", "total_freezes", "paused_until") if k in d})
        for k, v in (d.get("levels") or {}).items():
            try:
                s.levels[k] = LevelStats(**v)
            except TypeError:
                pass
        return s

    def to_dict(self):
        d = asdict(self)
        return d

    def stats(self, cores, percent, create=True):
        k = level_key(cores, percent)
        st = self.levels.get(k)
        if st is None and create:
            st = self.levels[k] = LevelStats(cores=cores, percent=percent)
        return st

    def status_of(self, st: LevelStats, settings: Settings):
        if st.freezes > 0:
            return "froze"
        if st.runtime_hours >= settings.stable_hours:
            return "stable"
        if st.runtime_hours > 0 or st.sessions > 0:
            return "testing"
        return "untested"
