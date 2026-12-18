"""skylark CLI.

  skylark check                     permissions, capture speed, key status
  skylark demo  [--task two_step]   one narrated run: sequential vs full pipeline, side by side
  skylark bench [--runs 5]          full ablation benchmark -> results/<tag>/
  skylark models                    list models your Gemini key can use
  skylark live  "click Safari"      real desktop (dry-run unless --live)
"""
from __future__ import annotations

import argparse
import asyncio
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def cmd_check(a) -> int:
    ok = True
    print("python", sys.version.split()[0])
    try:
        import mss
        import numpy as np
        with mss.MSS() if hasattr(mss, "MSS") else mss.mss() as s:
            m = s.monitors[1]
            t, n = time.perf_counter(), 0
            while time.perf_counter() - t < 1:
                img = s.grab(m)
                n += 1
            arr = np.asarray(img)[:, :, :3]
        black = arr.std() < 2
        print(f"capture   : {n} fps @ {m['width']}x{m['height']}  ->", "BLACK FRAME - grant Screen Recording to your terminal "
              "(System Settings > Privacy & Security > Screen & System Audio Recording)" if black else "OK")
        ok &= not black
    except Exception as e:  # noqa: BLE001
        print("capture   : FAIL", e)
        ok = False
    try:
        from ApplicationServices import AXIsProcessTrusted
        trusted = bool(AXIsProcessTrusted())
        print("accessib. :", "OK" if trusted else "NOT GRANTED - needed for --live clicks & the AX tree "
              "(System Settings > Privacy & Security > Accessibility)")
    except Exception as e:  # noqa: BLE001
        print("accessib. : unavailable", e)
    print("mic       : needs `pip install -r requirements-mic.txt` and Microphone permission (live voice only)")
    key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    print("gemini key:", "set" if key else "not set (optional) - free key: https://aistudio.google.com/apikey")
    print("sim bench : needs NO permissions and NO key  ->  `python -m skylark bench`")
    return 0 if ok else 1


def cmd_models(a) -> int:
    from .providers.gemini import GeminiProvider

    async def go():
        p = GeminiProvider()
        for m in await p.list_models():
            print(m["name"].split("/", 1)[1], "-", m.get("displayName", ""))
        print("auto-selected:", await p._ensure_model())
        await p.aclose()
    asyncio.run(go())
    return 0


def cmd_bench(a) -> int:
    from .bench.report import write_all
    from .bench.run import run_bench
    from .pipeline.config import LADDER
    tag = a.tag or a.provider.replace(":", "-")
    out = ROOT / "results" / tag
    real = a.provider == "gemini"
    jobs = 1 if real else a.jobs
    tasks = a.tasks.split(",") if a.tasks else (["save", "two_step", "shift_early", "correction"] if real else None)
    idx = [int(x) for x in a.configs.split(",")] if a.configs else ([0, 2, 4, 5] if real else list(range(len(LADDER))))
    if real and not a.tasks and not a.configs:
        print("Gemini defaults: rungs 0,2,4,5 x tasks save,two_step,shift_early,correction (free-tier quotas are small). "
              "Override with --configs/--tasks.")
    res = run_bench(a.provider, a.runs, jobs, tasks, [LADDER[i] for i in idx], out)
    if not res:
        print("no runs completed")
        return 1
    write_all(res, out, a.provider)
    print((out / "summary.md").read_text())
    print(f"\nwrote {out}/ (summary.md, summary.json, runs.jsonl, overview.png, timeline_*.png)")
    return 0


def cmd_demo(a) -> int:
    from .bench.run import run_once
    from .bench.tasks import TASK_BY_ID
    from .pipeline.config import LADDER

    async def go():
        t = TASK_BY_ID[a.task]
        print(f'\nTask `{t.id}`: "{t.utterance}"   ({t.note})\nprovider: {a.provider}\n')
        for cfg in (LADDER[0], LADDER[4], LADDER[-1]):
            r = await run_once(t, cfg, a.provider, 7)
            print(f"== {cfg.name}")
            print(f"   success={r['success']}  first action {r['first_ms'] and round(r['first_ms'])} ms, "
                  f"last action {r['total_ms'] and round(r['total_ms'])} ms after you stop talking, "
                  f"model calls={r['model_calls']}, stale aborts={r['stale_aborts']:.0f}")
            for e in r["events"]:
                if e["name"] in ("speech_end", "final", "infer_start", "first_chunk", "infer_end", "infer_cancel",
                                 "spec_hit", "tree_resolved", "stale", "exec"):
                    extra = {k: v for k, v in e.items() if k not in ("t", "name") and v not in (None, "")}
                    print(f"     {e['t'] - r['speech_end_ms']:+7.0f} ms  {e['name']:13s} {extra or ''}")
    asyncio.run(go())
    return 0


def cmd_live(a) -> int:
    from .live import run_live
    return run_live(a)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="skylark", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="cmd", required=True)
    sp.add_parser("check").set_defaults(fn=cmd_check)
    sp.add_parser("models").set_defaults(fn=cmd_models)
    b = sp.add_parser("bench")
    b.add_argument("--provider", default="mock:medium", help="mock:fast|medium|slow or gemini")
    b.add_argument("--runs", type=int, default=5)
    b.add_argument("--jobs", type=int, default=4)
    b.add_argument("--tasks", default="", help="comma list of task ids")
    b.add_argument("--configs", default="", help="comma list of ladder rungs, e.g. 0,2,4,5")
    b.add_argument("--tag", default="")
    b.set_defaults(fn=cmd_bench)
    d = sp.add_parser("demo")
    d.add_argument("--task", default="two_step")
    d.add_argument("--provider", default="mock:medium")
    d.set_defaults(fn=cmd_demo)
    l = sp.add_parser("live")
    l.add_argument("utterance", nargs="?", default="", help="what to say (typed, streamed word by word like speech)")
    l.add_argument("--mic", action="store_true", help="use the microphone instead of typed text")
    l.add_argument("--wav", default="", help="16kHz mono wav instead of the mic (tests the live voice path)")
    l.add_argument("--provider", default="tree", help="tree (AX only, no key) | gemini")
    l.add_argument("--live", action="store_true", help="actually move the mouse / type. Default is dry-run.")
    l.add_argument("--confirm-ms", type=int, default=2500)
    l.set_defaults(fn=cmd_live)
    a = ap.parse_args(argv)
    return a.fn(a)


if __name__ == "__main__":
    raise SystemExit(main())
