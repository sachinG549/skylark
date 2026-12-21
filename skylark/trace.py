"""Tiny event recorder. Every stage of a run drops a timestamped mark here; all
latency numbers in the benchmark are derived from these marks, never estimated."""
from __future__ import annotations

import time
from collections import defaultdict


def now_ms() -> float:
    return time.perf_counter() * 1000.0


class Recorder:
    def __init__(self) -> None:
        self.t0 = now_ms()
        self.events: list[dict] = []
        self.counters: dict[str, float] = defaultdict(float)

    def t(self) -> float:
        return now_ms() - self.t0

    def mark(self, name: str, **kw) -> float:
        t = self.t()
        self.events.append({"t": t, "name": name, **kw})
        return t

    def mark_at(self, name: str, t_ms: float, **kw) -> float:
        """Retro-dated mark (e.g. speech_end is only known after the silence is confirmed)."""
        self.events.append({"t": t_ms, "name": name, **kw})
        return t_ms

    def inc(self, key: str, v: float = 1) -> None:
        self.counters[key] += v

    def all(self, name: str) -> list[dict]:
        return [e for e in self.events if e["name"] == name]

    def first(self, name: str) -> dict | None:
        for e in self.events:
            if e["name"] == name:
                return e
        return None

    def last(self, name: str) -> dict | None:
        for e in reversed(self.events):
            if e["name"] == name:
                return e
        return None

