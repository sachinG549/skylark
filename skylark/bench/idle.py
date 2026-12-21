"""What does staying aware cost while nobody is talking?

The agent runs with no speech for N seconds on the test desktop, with the screen index on, and we count model
calls. Compared with the naive way to keep a vision model "continuously aware" - send it frames at the rate it
can take them - cost should follow how often the screen *meaningfully* changes, not the clock.

    python -m skylark idle --seconds 20 --provider replay:results/gemini-free-tier
"""
from __future__ import annotations

import asyncio
import json
import statistics as st
from pathlib import Path

from ..env.sim import Mutation, SimEnv
from ..intent import SilentIntent
from ..pipeline.concurrent import ConcurrentAgent
from ..pipeline.config import LADDER, HEADLINE, variant
from ..providers.base import make_provider
from ..trace import Recorder

SCENARIOS = [
    # name, animation, mask volatile, seconds between real UI changes (0 = never)
    ("static screen", "ticker", True, 0),
    ("busy screen (animated band), masked", "heavy", True, 0),
    ("busy screen (animated band), NOT masked", "heavy", False, 0),
    ("user working: a real change every 5 s", "ticker", True, 5),
]


async def idle_once(provider_spec: str, seconds: float, animation: str, mask: bool, every_s: float) -> dict:
    muts = []
    if every_s:
        k = 0
        while (k + 1) * every_s < seconds:
            k += 1
            muts.append(Mutation(k * every_s * 1000, "save", 40 if k % 2 else -40, 0))
    env, rec = SimEnv(muts, animation), Recorder()
    env.start()
    provider = make_provider(provider_spec, 1)
    cfg = variant(LADDER[HEADLINE], timeout_s=seconds, mask_volatile=mask)
    agent = ConcurrentAgent(env, provider, SilentIntent(), cfg, rec)
    await agent.run()
    c = rec.counters
    ready = rec.all("index_ready")
    return {"calls": provider.calls, "calls_per_min": provider.calls * 60 / seconds,
            "cancelled": c.get("index_cancelled", 0), "frames_captured": c.get("frames_captured", 0),
            "frames_kept": c.get("frames_kept", 0), "index_ready_n": len(ready),
            "fresh_at_end": agent._index_fresh(), "volatile_cells": c.get("volatile_cells", 0)}


def run_idle(provider_spec: str, seconds: float, out_dir: Path) -> list[dict]:
    rows = []
    for name, anim, mask, every in SCENARIOS:
        r = asyncio.run(idle_once(provider_spec, seconds, anim, mask, every))
        r["scenario"] = name
        rows.append(r)
        print(f"  {name:45s} {r['calls']:3d} calls  ({r['calls_per_min']:.1f}/min)  index ready at end: "
              f"{'yes' if r['fresh_at_end'] else 'NO'}")
    prof = None
    if provider_spec.startswith("replay:"):
        p = Path(provider_spec[7:])
        prof = json.loads((p / "latency_profile.json" if p.is_dir() else p).read_text())
    out = {"provider": provider_spec, "seconds": seconds, "rows": rows,
           "naive_2fps_per_min": 120.0,
           "naive_back_to_back_per_min": (60000 / st.median(prof["ttft_ms"])) if prof else None}
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "idle.json").write_text(json.dumps(out, indent=1))
    return rows
