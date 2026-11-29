"""Where code and data live.

Code:  the folder that contains the ``cpuloadkeeper`` package (install dir or a git checkout).
Data:  C:\\ProgramData\\CpuLoadKeeper (Windows) or /var/lib/cpuloadkeeper (Linux),
       overridable with the CPULOADKEEPER_DATA environment variable.
"""
import os
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent.parent
PKG_DIR = APP_DIR / "cpuloadkeeper"
WEB_DIR = PKG_DIR / "web"
IS_WINDOWS = os.name == "nt"


def data_dir() -> Path:
    env = os.environ.get("CPULOADKEEPER_DATA")
    if env:
        return Path(env)
    if IS_WINDOWS:
        return Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData")) / "CpuLoadKeeper"
    return Path("/var/lib/cpuloadkeeper")


def dev_data_dir() -> Path:
    """Per-user data folder used by `service --dev` (no admin rights needed)."""
    if IS_WINDOWS:
        return Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "CpuLoadKeeper-dev"
    return Path.home() / ".local" / "share" / "cpuloadkeeper-dev"


class DataPaths:
    def __init__(self, root: Path):
        self.root = Path(root)

    def __getattr__(self, name):  # pragma: no cover - only for typos
        raise AttributeError(name)

    @property
    def settings(self): return self.root / "settings.json"
    @property
    def state(self): return self.root / "state.json"
    @property
    def events(self): return self.root / "events.jsonl"
    @property
    def alive(self): return self.root / "alive.txt"
    @property
    def api(self): return self.root / "api.json"
    @property
    def install(self): return self.root / "install.json"
    @property
    def report(self): return self.root / "history-report.txt"
    @property
    def ai(self): return self.root / "ai"
    @property
    def ai_config(self): return self.root / "ai" / "config.json"
    @property
    def ai_secret(self): return self.root / "ai" / "secret.bin"
    @property
    def ai_runs(self): return self.root / "ai" / "runs"
    @property
    def ai_changes(self): return self.root / "ai" / "changes"
    @property
    def ai_followups(self): return self.root / "ai" / "followups.json"
    @property
    def pending_change(self): return self.root / "ai" / "pending-verification.json"

    def ensure(self):
        for d in (self.root, self.ai, self.ai_runs, self.ai_changes):
            d.mkdir(parents=True, exist_ok=True)
