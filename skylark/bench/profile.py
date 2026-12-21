"""Turn a real-model benchmark run into a latency profile the replay model can sample from.

    python -m skylark profile results/gemini-free-tier        # writes results/gemini-free-tier/latency_profile.json

Every number comes from the recorder marks of real calls: time-to-first-token (request sent -> first text),
time per streamed line, and, when the run built screen indexes, the whole index call. Nothing is fitted or
smoothed: replay draws from these lists as they are, so the tail (the 9 s call) is kept.
"""
from __future__ import annotations

import json
import statistics as st
from pathlib import Path


def build_profile(run_dir: Path) -> dict:
    rows = [json.loads(line) for line in open(run_dir / "runs.jsonl") if line.strip()]
    ttft, line_ms, index_ms, provider = [], [], [], rows[0].get("provider", "?") if rows else "?"
    for r in rows:
        ev = r["events"]
        starts = {e["session"]: e["t"] for e in ev if e["name"] == "infer_start"}
        for sid, t0 in starts.items():
            fc = next((e["t"] for e in ev if e["name"] == "first_chunk" and e.get("session") == sid), None)
            end = next((e["t"] for e in ev if e["name"] == "infer_end" and e.get("session") == sid), None)
            if fc is None:
                continue
            ttft.append(round(fc - t0, 1))
            if end is not None:
                n_cmd = sum(1 for e in ev if e["name"] == "cmd" and e.get("session") == sid) or 1
                line_ms.append(round((end - fc) / (n_cmd + 1), 1))  # + the closing "done" line
        idx_start = {e["seq"]: e["t"] for e in ev if e["name"] == "index_start"}
        for e in ev:
            if e["name"] == "index_ready" and e.get("seq") in idx_start:
                index_ms.append(round(e["t"] - idx_start[e["seq"]], 1))
    prof = {"source": f"{run_dir.name} ({provider})", "n_calls": len(ttft), "ttft_ms": sorted(ttft),
            "line_ms": sorted(line_ms) or [10.0]}
    if index_ms:
        prof["index_total_ms"] = sorted(index_ms)
    return prof


def write_profile(run_dir: Path) -> Path:
    prof = build_profile(run_dir)
    out = run_dir / "latency_profile.json"
    out.write_text(json.dumps(prof, indent=1))
    t = prof["ttft_ms"]
    print(f"{prof['source']}: {len(t)} calls, time-to-first-token p50 {st.median(t):.0f} ms, "
          f"min {t[0]:.0f}, max {t[-1]:.0f}; per line p50 {st.median(prof['line_ms']):.0f} ms"
          + (f"; index p50 {st.median(prof['index_total_ms']):.0f} ms" if "index_total_ms" in prof else ""))
    return out
