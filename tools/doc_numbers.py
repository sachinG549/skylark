#!/usr/bin/env python
"""Collects the headline numbers used by the docs and the video from the committed results, so no number in
the prose is typed by hand.   python tools/doc_numbers.py  ->  docs/numbers.json"""
from __future__ import annotations

import json
import statistics as st
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def rung(summary: dict, n: int) -> dict | None:
    return next((v for k, v in summary.items() if k.split(" ", 1)[0] == str(n)), None)


def load(d: str) -> dict:
    p = ROOT / "results" / d / "summary.json"
    return json.loads(p.read_text()) if p.exists() else {}


def runs(d: str) -> list[dict]:
    p = ROOT / "results" / d / "runs.jsonl"
    return [json.loads(x) for x in open(p)] if p.exists() else []


def main() -> None:
    out: dict = {}
    for tag, d in (("claude", "claude-haiku-5-5"), ("replay", "replay-gemini"), ("zero", "mock-zero"),
                   ("gemfree", "gemini-free-tier")):
        s = load(d)
        if not s:
            continue
        out[tag] = {str(n): rung(s, n) for n in range(10) if rung(s, n)}
        rs = runs(d)
        out[tag + "_runs"] = len(rs)
        out[tag + "_cost"] = round(sum(r.get("cost_usd", 0) for r in rs), 4)
    prof = ROOT / "results/gemini-free-tier/latency_profile.json"
    if prof.exists():
        p = json.loads(prof.read_text())
        out["gem_ttft"] = {"p50": st.median(p["ttft_ms"]), "min": p["ttft_ms"][0], "max": p["ttft_ms"][-1],
                           "n": len(p["ttft_ms"]), "line_p50": st.median(p["line_ms"])}
    cprof = ROOT / "results/claude-haiku-5-5/latency_profile.json"
    if cprof.exists():
        p = json.loads(cprof.read_text())
        out["claude_ttft"] = {"p50": st.median(p["ttft_ms"]), "min": p["ttft_ms"][0], "max": p["ttft_ms"][-1],
                              "n": len(p["ttft_ms"]), "line_p50": st.median(p["line_ms"]),
                              "index_p50": st.median(p["index_total_ms"]) if p.get("index_total_ms") else None}
    idle = ROOT / "results/idle/idle.json"
    if idle.exists():
        out["idle"] = json.loads(idle.read_text())
    (ROOT / "docs").mkdir(exist_ok=True)
    (ROOT / "docs/numbers.json").write_text(json.dumps(out, indent=1))
    print("wrote docs/numbers.json")


if __name__ == "__main__":
    main()
