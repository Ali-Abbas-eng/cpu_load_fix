"""Per-logical-CPU utilisation and the programs using the CPU."""
import os

import psutil


class CpuMonitor:
    def __init__(self):
        self.n = min(64, os.cpu_count() or 1)
        self._prev = psutil.cpu_times(percpu=True)[: self.n]
        self.core_usage = [0.0] * self.n
        self.total = 0.0
        self._procs = {}

    def sample(self):
        cur = psutil.cpu_times(percpu=True)[: self.n]
        usage = []
        for a, b in zip(self._prev, cur):
            idle = (b.idle + getattr(b, "iowait", 0)) - (a.idle + getattr(a, "iowait", 0))
            total = sum(b) - sum(a)
            u = 1.0 - idle / total if total > 0 else 0.0
            usage.append(min(1.0, max(0.0, u)))
        self._prev = cur
        if usage:
            self.core_usage = usage
            self.total = sum(usage) / len(usage)
        return self.core_usage

    def top_processes(self, exclude_pids=(), limit=5):
        """Programs using the most CPU since the previous call (percent of one core)."""
        items, keep = [], {}
        for p in psutil.process_iter(["name"]):
            try:
                proc = self._procs.get(p.pid, p)   # reuse the object so cpu_percent has a baseline
                pct = proc.cpu_percent(None)
                keep[p.pid] = proc
                if p.pid and p.pid not in exclude_pids and pct > 0.5:
                    items.append((pct, p.info.get("name") or "?", p.pid))
            except (psutil.Error, OSError):
                continue
        self._procs = keep
        items.sort(reverse=True)
        return [{"name": n, "pid": pid, "cpu": round(c, 1)} for c, n, pid in items[:limit]]
