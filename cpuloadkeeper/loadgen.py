"""Load workers: one low-priority process per loaded core.

Each worker spins for ``duty`` x 100 ms of every 100 ms period and sleeps the rest. Workers run at
idle priority (Windows IDLE_PRIORITY_CLASS / Linux SCHED_IDLE), so any other program that wants the
CPU always wins; the engine's control loop sets the duty once per second.
"""
import multiprocessing as mp
import os
import time

_ctx = mp.get_context("spawn")
PERIOD = 0.1


def _worker_main(cpu, duty, busy, stop):
    from . import osinfo
    osinfo.prepare_worker(cpu)
    parent = mp.parent_process()
    x = 1.0
    last_parent_check = time.perf_counter()
    while not stop.is_set():
        t0 = time.perf_counter()
        end = t0 + duty.value * PERIOD
        while time.perf_counter() < end:
            for _ in range(300):
                x = x * 0.5 + 1.0001
        spent = time.perf_counter() - t0
        with busy.get_lock():
            busy.value += spent
        rest = PERIOD - (time.perf_counter() - t0)
        if rest > 0:
            stop.wait(rest)
        if t0 - last_parent_check > 2:
            last_parent_check = t0
            if parent is not None and not parent.is_alive():
                return     # service died: never leave orphaned load behind


class LoadGenerator:
    def __init__(self):
        self.workers = []       # dicts: proc, cpu, duty, busy, stop

    @property
    def cpus(self):
        return [w["cpu"] for w in self.workers]

    @property
    def pids(self):
        return [w["proc"].pid for w in self.workers if w["proc"].pid]

    def apply(self, count, initial_duty, cpus):
        """Start ``count`` workers. ``cpus`` is the list of CPUs to pin to (or None entries = unpinned)."""
        self.stop()
        for i in range(count):
            cpu = cpus[i] if cpus and i < len(cpus) else None
            duty = _ctx.Value("d", max(0.0, min(1.0, initial_duty)), lock=False)
            busy = _ctx.Value("d", 0.0)
            stop = _ctx.Event()
            p = _ctx.Process(target=_worker_main, args=(cpu, duty, busy, stop), daemon=True,
                             name=f"clk-load-{i}")
            p.start()
            self.workers.append({"proc": p, "cpu": cpu, "duty": duty, "busy": busy, "stop": stop})

    def stop(self):
        for w in self.workers:
            w["stop"].set()
        for w in self.workers:
            w["proc"].join(1.0)
            if w["proc"].is_alive():
                w["proc"].kill()
        self.workers = []

    def set_duty(self, i, d):
        if i < len(self.workers):
            self.workers[i]["duty"].value = max(0.0, min(1.0, d))

    def duties(self):
        return [w["duty"].value for w in self.workers]

    def take_busy(self, seconds):
        """Fraction of the last ``seconds`` each worker actually spent spinning."""
        out = []
        for w in self.workers:
            with w["busy"].get_lock():
                b = w["busy"].value
                w["busy"].value = 0.0
            out.append(min(1.0, b / seconds) if seconds > 0 else 0.0)
        return out

    def restart_dead(self):
        """Respawn a worker that died (e.g. killed by the user)."""
        for w in self.workers:
            if not w["proc"].is_alive():
                p = _ctx.Process(target=_worker_main, args=(w["cpu"], w["duty"], w["busy"], w["stop"]), daemon=True)
                p.start()
                w["proc"] = p
