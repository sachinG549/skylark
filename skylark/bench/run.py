from __future__ import annotations

import asyncio
import json
import random
import statistics as st
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from ..env.sim import Mutation, SimEnv
from ..intent import AdaptiveEndpointer, FixedEndpointer, ScriptedIntent, make_speech
from ..pipeline.concurrent import ConcurrentAgent
from ..pipeline.config import LADDER, Config
from ..pipeline.sequential import run_sequential
from ..providers.base import FatalProviderError, make_provider
from ..trace import Recorder
from .tasks import PREROLL_MS, TASK_BY_ID, TASKS, Task


def expected_calls(cfg: Config, task: Task) -> int:
    n = len(task.expect_hits) + (1 if task.expect_fields else 0)
    if cfg.mode == "sequential":
        return n + 1 if not cfg.batch else 1
    if cfg.tree:
        return 1
    return (1 + cfg.spec_max + (2 if task.tag == "adversarial" else 0) + (1 if cfg.index else 0)
            + (cfg.max_restarts if cfg.restart else 0) + (1 if task.tag == "dependent" else 0))


def score(task: Task, env: SimEnv) -> tuple[bool, int]:
    s = env.state
    hits_ok = tuple(h for h in s.hits) == task.expect_hits
    fields_ok = all(s.fields.get(k, "") == v for k, v in task.expect_fields.items())
    tog_ok = all(s.toggles.get(k) for k in task.expect_toggles)
    remaining = list(task.expect_hits)
    wrong = 0
    for h in s.hits:
        if h in remaining:
            remaining.remove(h)
        else:
            wrong += 1
    return bool(hits_ok and fields_ok and tog_ok), wrong


def breakdown(events: list[dict], se: float, fin: float | None) -> dict:
    """Where the time to the first action went, from the recorder's marks (never estimated).

    endpoint   speech end -> the listener decides the turn is over
    model      turn over -> the first command was ready (0 when it was ready before the turn ended)
    dispatch   max(turn over, ready) -> input posted: rest of the reply (sequential), guard, executor
    plus, for the model call that produced it: time-to-first-token, decode, the age of the frame it saw and
    how long before the end of the turn it had started (its head start)."""
    ex = [e for e in events if e["name"] == "exec"]
    out = {k: None for k in ("bd_endpoint", "bd_model", "bd_dispatch", "ttft_ms", "decode_ms", "frame_age_ms",
                             "head_start_ms", "via_first")}
    if not ex or fin is None:
        return out
    first = ex[0]
    ready = first.get("ready", first["t"])
    out.update(bd_endpoint=fin - se, bd_model=max(0.0, ready - fin), bd_dispatch=first["t"] - max(fin, ready),
               via_first=first.get("via"))
    sid = first.get("session")
    start = next((e for e in events if e["name"] == "infer_start" and e.get("session") == sid), None)
    fc = next((e for e in events if e["name"] == "first_chunk" and e.get("session") == sid), None)
    if start and first.get("via") == "model":
        out["frame_age_ms"] = start.get("frame_age_ms")
        out["head_start_ms"] = fin - start["t"]
        if fc:
            out["ttft_ms"] = fc["t"] - start["t"]
            out["decode_ms"] = ready - fc["t"]
    return out


async def run_once(task: Task, cfg: Config, provider_spec: str, seed: int, preroll_ms: float = PREROLL_MS) -> dict:
    provider = make_provider(provider_spec, seed)
    speech = make_speech(task.utterance, pauses=task.pauses, preroll_ms=preroll_ms)
    muts = [Mutation(speech.speech_end_ms + dt, w, dx, dy) for dt, w, dx, dy in task.mutations]
    await provider.prepare(expected_calls(cfg, task))  # rate-limit waits happen BEFORE the clock starts
    env = SimEnv(muts, task.animation)
    rec = Recorder()
    env.start()
    intent = ScriptedIntent(speech, rec, FixedEndpointer(cfg.endpoint_ms))
    error = None
    try:
        if cfg.mode == "sequential":
            try:
                await asyncio.wait_for(run_sequential(env, provider, intent, cfg, rec), cfg.timeout_s)
            except asyncio.TimeoutError:
                rec.mark("timeout")
        else:
            agent = ConcurrentAgent(env, provider, intent, cfg, rec)
            if cfg.adaptive_endpoint:  # "is the target on screen?" answered by the model-built index only
                intent.endpointer = AdaptiveEndpointer(lambda t: agent._index_fresh() and agent.index.has(t))
            await agent.run()
    except FatalProviderError:
        if hasattr(provider, "aclose"):
            await provider.aclose()
        raise
    except Exception as e:  # a provider/network failure is a scored failed run, not a crashed benchmark
        error = repr(e)[:300]
        rec.mark("infer_error", error=error)
    ok, wrong = score(task, env)
    se = rec.first("speech_end")["t"]
    fin_ev = rec.first("final")
    fin = fin_ev["t"] if fin_ev else None
    ex = rec.all("exec")
    idx_ready = [e for e in rec.all("index_ready")]
    c = rec.counters
    out = {
        "task": task.id, "config": cfg.name, "provider": provider.name, "seed": seed,
        "success": ok, "wrong_clicks": wrong,
        "first_ms": (ex[0]["t"] - se) if ex else None,
        "total_ms": (ex[-1]["t"] - se) if ex else None,
        "from_final_first_ms": (ex[0]["t"] - fin) if ex and fin else None,
        "speech_end_ms": se, "final_ms": fin,
        "endpoint_cut": bool(fin_ev and fin_ev.get("cut")),
        **breakdown(rec.events, se, fin),
        "model_calls": getattr(provider, "calls", 0),
        "index_calls": c.get("index_calls", 0), "index_cancelled": c.get("index_cancelled", 0),
        "index_ready_at_final": bool(fin is not None and any(e["t"] <= fin for e in idx_ready)),
        "spec_hits": c.get("spec_hits", 0), "spec_wasted": c.get("spec_wasted", 0),
        "stale_aborts": c.get("stale_aborts", 0), "restarts": c.get("restarts", 0),
        "continuations": c.get("continuations", 0),
        "frames_captured": c.get("frames_captured", 0),
        "frames_ignored": c.get("frames_ignored", 0),
        "frames_dropped_backpressure": c.get("frames_dropped_backpressure", 0),
        "volatile_cells": c.get("volatile_cells", 0),
        "image_tokens": round(getattr(provider, "image_tokens", 0)),
        "in_tokens": getattr(provider, "in_tokens", 0), "out_tokens": getattr(provider, "out_tokens", 0),
        "cost_usd": provider.cost_usd() if hasattr(provider, "cost_usd") else 0.0,
        "ratelimit_wait_ms": round(getattr(provider, "wait_ms", 0.0)),
        "timeout": bool(rec.first("timeout")),
        "error": error or (rec.first("infer_error") or {}).get("error"),
        "events": rec.events,
    }
    if hasattr(provider, "aclose"):
        await provider.aclose()
    return out


def _worker(args):
    task_id, cfg, provider_spec, seed = args
    return asyncio.run(run_once(TASK_BY_ID[task_id], cfg, provider_spec, seed))


def estimate_calls(task_ids, cfgs, runs) -> int:
    return sum(expected_calls(c, TASK_BY_ID[t]) for c in cfgs for t in task_ids) * runs


def schedule(task_ids: list[str], cfgs: list[Config], runs: int, seed: int) -> list[tuple]:
    """Round-robin: trial i runs every (task, config) before trial i+1 starts, in a shuffled order per trial.
    Against a real API whose latency drifts over a 20-minute session, running configs in blocks would hand
    the drift to whichever config ran at that time."""
    rng = random.Random(seed)
    work = []
    for i in range(runs):
        # one seed per (trial, task): every config of that pair sees the same simulated draws (a paired
        # comparison), and different tasks/trials see different ones
        trial = [(t, c, seed + 1000 * i + k) for k, t in enumerate(task_ids) for c in cfgs]
        rng.shuffle(trial)
        work += trial
    return work


def run_bench(provider_spec: str, runs: int, jobs: int, tasks: list[str] | None, configs: list[Config] | None,
              out_dir: Path, seed: int = 1000, progress=print) -> list[dict]:
    """Results are appended to runs.jsonl the moment each run finishes, so a crash, Ctrl-C or an exhausted
    daily quota never loses what was already measured."""
    task_ids = tasks or [t.id for t in TASKS]
    cfgs = configs or LADDER
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / "runs.jsonl"
    path.write_text("")
    results: list[dict] = []
    t0 = time.time()
    work = schedule(task_ids, cfgs, runs, seed)

    def emit(r: dict) -> None:
        results.append(r)
        with open(path, "a") as f:
            f.write(json.dumps(r) + "\n")

    progress(f"{len(cfgs)} configs x {len(task_ids)} tasks x {runs} runs = {len(work)} runs (interleaved), "
             f"~{estimate_calls(task_ids, cfgs, runs)} model calls (upper estimate)")
    if jobs <= 1:
        for k, (t, c, s) in enumerate(work, 1):
            try:
                emit(asyncio.run(run_once(TASK_BY_ID[t], c, provider_spec, s)))
            except FatalProviderError as e:
                progress(f"STOP: {e}\nkeeping the {len(results)} runs measured so far (partial report follows)")
                return results
            except KeyboardInterrupt:
                progress("interrupted; keeping partial results")
                return results
            if k % 10 == 0 or k == len(work):
                cost = sum(r["cost_usd"] for r in results)
                progress(f"  [{k}/{len(work)}] {time.time() - t0:.0f}s  spent ~${cost:.4f}")
    else:
        with ProcessPoolExecutor(jobs) as ex:
            for k, r in enumerate(ex.map(_worker, [(t, c, provider_spec, s) for t, c, s in work], chunksize=4), 1):
                emit(r)
                if k % 50 == 0 or k == len(work):
                    progress(f"  [{k}/{len(work)}] {time.time() - t0:.0f}s")
    return results


def pct(xs: list[float], p: float) -> float | None:
    if not xs:
        return None
    xs = sorted(xs)
    k = (len(xs) - 1) * p
    lo, hi = int(k), min(int(k) + 1, len(xs) - 1)
    return xs[lo] + (xs[hi] - xs[lo]) * (k - lo)


def boot_ci(xs: list[float], p: float = 0.5, n: int = 1000, seed: int = 0) -> tuple[float, float] | None:
    """95% bootstrap interval of the p-quantile."""
    if len(xs) < 3:
        return None
    rng = random.Random(seed)
    qs = sorted(pct([rng.choice(xs) for _ in xs], p) for _ in range(n))
    return qs[int(0.025 * n)], qs[int(0.975 * n) - 1]


def _med(rs: list[dict], key: str) -> float | None:
    v = [r[key] for r in rs if r.get(key) is not None]
    return st.median(v) if v else None


def summarize(results: list[dict]) -> dict:
    by_cfg: dict[str, list[dict]] = {}
    for r in results:
        by_cfg.setdefault(r["config"], []).append(r)
    out = {}
    for name, rs in by_cfg.items():
        okr = [r for r in rs if r["success"]]
        first = [r["first_ms"] for r in okr if r["first_ms"] is not None]
        out[name] = {
            "runs": len(rs),
            "success_rate": len(okr) / len(rs),
            "first_p50": pct(first, .5),
            "first_p50_ci": boot_ci(first),
            "first_p95": pct(first, .95),
            "under_1s": (sum(1 for x in first if x < 1000) / len(rs)) if rs else 0.0,
            "total_p50": pct([r["total_ms"] for r in okr if r["total_ms"] is not None], .5),
            "total_p95": pct([r["total_ms"] for r in okr if r["total_ms"] is not None], .95),
            "model_calls_mean": st.mean(r["model_calls"] for r in rs),
            "index_calls_mean": st.mean(r.get("index_calls", 0) for r in rs),
            "image_tokens_mean": st.mean(r["image_tokens"] for r in rs),
            "wrong_clicks_mean": st.mean(r["wrong_clicks"] for r in rs),
            "cost_usd_mean": st.mean(r.get("cost_usd", 0.0) for r in rs),
            "endpoint_cuts": sum(1 for r in rs if r.get("endpoint_cut")),
            "stale_aborts": sum(r["stale_aborts"] for r in rs),
            "restarts": sum(r.get("restarts", 0) for r in rs),
            "spec_wasted": sum(r["spec_wasted"] for r in rs),
            "bd_endpoint": _med(okr, "bd_endpoint"), "bd_model": _med(okr, "bd_model"),
            "bd_dispatch": _med(okr, "bd_dispatch"), "ttft_ms": _med(okr, "ttft_ms"),
            "decode_ms": _med(okr, "decode_ms"), "frame_age_ms": _med(okr, "frame_age_ms"),
            "head_start_ms": _med(okr, "head_start_ms"),
            "via_index_share": (sum(1 for r in okr if r.get("via_first") == "index") / len(okr)) if okr else 0.0,
        }
    return out
