from __future__ import annotations

import asyncio
import json
import statistics as st
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from ..env.sim import Mutation, SimEnv
from ..intent import ScriptedIntent, make_speech
from ..pipeline.concurrent import ConcurrentAgent
from ..pipeline.config import LADDER, Config
from ..pipeline.sequential import run_sequential
from ..providers.base import QuotaExhausted
from ..trace import Recorder
from .tasks import TASK_BY_ID, TASKS, Task


def make_provider(spec: str, seed: int | None):
    if spec.startswith("mock"):
        from ..providers.mock import MockProvider
        return MockProvider(spec.split(":", 1)[1] if ":" in spec else "medium", seed)
    if spec == "gemini":
        from ..providers.gemini import GeminiProvider
        return GeminiProvider()
    raise SystemExit(f"unknown provider {spec!r} (use mock[:fast|medium|slow] or gemini)")


def expected_calls(cfg: Config, task: Task) -> int:
    n = len(task.expect_hits) + (1 if task.expect_fields else 0)
    if cfg.mode == "sequential":
        return n + 1 if not cfg.batch else 1
    if cfg.tree:
        return 1
    return 1 + cfg.spec_max + (2 if task.tag == "adversarial" else 0)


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


async def run_once(task: Task, cfg: Config, provider_spec: str, seed: int) -> dict:
    provider = make_provider(provider_spec, seed)
    speech = make_speech(task.utterance, pauses=task.pauses)
    muts = [Mutation(speech.speech_end_ms + dt, w, dx, dy) for dt, w, dx, dy in task.mutations]
    await provider.prepare(expected_calls(cfg, task))  # rate-limit waits happen BEFORE the clock starts
    env = SimEnv(muts, task.animation)
    rec = Recorder()
    env.start()
    intent = ScriptedIntent(speech, rec)
    error = None
    try:
        if cfg.mode == "sequential":
            try:
                await asyncio.wait_for(run_sequential(env, provider, intent, cfg, rec), cfg.timeout_s)
            except asyncio.TimeoutError:
                rec.mark("timeout")
        else:
            await ConcurrentAgent(env, provider, intent, cfg, rec).run()
    except QuotaExhausted:
        if hasattr(provider, "aclose"):
            await provider.aclose()
        raise
    except Exception as e:  # a provider/network failure is a scored failed run, not a crashed benchmark
        error = repr(e)[:300]
        rec.mark("infer_error", error=error)
    ok, wrong = score(task, env)
    se = rec.first("speech_end")["t"]
    fin = rec.first("final")["t"] if rec.first("final") else None
    ex = rec.all("exec")
    out = {
        "task": task.id, "config": cfg.name, "provider": provider.name, "seed": seed,
        "success": ok, "wrong_clicks": wrong,
        "first_ms": (ex[0]["t"] - se) if ex else None,
        "total_ms": (ex[-1]["t"] - se) if ex else None,
        "from_final_first_ms": (ex[0]["t"] - fin) if ex and fin else None,
        "speech_end_ms": se, "final_ms": fin,
        "model_calls": getattr(provider, "calls", 0),
        "spec_hits": rec.counters.get("spec_hits", 0), "spec_wasted": rec.counters.get("spec_wasted", 0),
        "stale_aborts": rec.counters.get("stale_aborts", 0),
        "frames_captured": rec.counters.get("frames_captured", 0),
        "frames_ignored": rec.counters.get("frames_ignored", 0),
        "frames_dropped_backpressure": rec.counters.get("frames_dropped_backpressure", 0),
        "image_tokens": round(getattr(provider, "image_tokens", 0)),
        "ratelimit_wait_ms": round(getattr(provider, "wait_ms", 0.0)),
        "timeout": bool(rec.first("timeout")),
        "error": error or (rec.first("infer_error") or {}).get("error"),
        "events": rec.events,
    }
    if hasattr(provider, "aclose"):
        await provider.aclose()
    return out


def _worker(args):
    task_id, cfg, provider_spec, runs, base_seed = args
    task = TASK_BY_ID[task_id]

    async def go():
        res = []
        for i in range(runs):
            res.append(await run_once(task, cfg, provider_spec, base_seed + i))
        return res

    return asyncio.run(go())


def estimate_calls(task_ids, cfgs, runs) -> int:
    return sum(expected_calls(c, TASK_BY_ID[t]) for c in cfgs for t in task_ids) * runs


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

    def emit(rs: list[dict]) -> None:
        results.extend(rs)
        with open(path, "a") as f:
            for r in rs:
                f.write(json.dumps(r) + "\n")

    progress(f"{len(cfgs)} configs x {len(task_ids)} tasks x {runs} runs = {len(cfgs) * len(task_ids) * runs} runs, "
             f"~{estimate_calls(task_ids, cfgs, runs)} model calls (upper estimate; tree rung makes none)")
    if jobs <= 1:
        for c in cfgs:
            for t in task_ids:
                for i in range(runs):
                    try:
                        emit([asyncio.run(run_once(TASK_BY_ID[t], c, provider_spec, seed + i))])
                    except QuotaExhausted as e:
                        progress(f"STOP: {e}\nkeeping the {len(results)} runs measured so far (partial report follows)")
                        return results
                    except KeyboardInterrupt:
                        progress("interrupted; keeping partial results")
                        return results
                progress(f"  {c.name} / {t} done ({time.time() - t0:.0f}s)")
    else:
        work = [(t, c, provider_spec, runs, seed) for c in cfgs for t in task_ids]
        with ProcessPoolExecutor(jobs) as ex:
            for i, r in enumerate(ex.map(_worker, work), 1):
                emit(r)
                progress(f"[{i}/{len(work)}] done ({time.time() - t0:.0f}s)")
    return results


def pct(xs: list[float], p: float) -> float | None:
    if not xs:
        return None
    xs = sorted(xs)
    k = (len(xs) - 1) * p
    lo, hi = int(k), min(int(k) + 1, len(xs) - 1)
    return xs[lo] + (xs[hi] - xs[lo]) * (k - lo)


def summarize(results: list[dict]) -> dict:
    by_cfg: dict[str, list[dict]] = {}
    for r in results:
        by_cfg.setdefault(r["config"], []).append(r)
    out = {}
    for name, rs in by_cfg.items():
        okr = [r for r in rs if r["success"]]
        out[name] = {
            "runs": len(rs),
            "success_rate": len(okr) / len(rs),
            "first_p50": pct([r["first_ms"] for r in okr if r["first_ms"] is not None], .5),
            "first_p95": pct([r["first_ms"] for r in okr if r["first_ms"] is not None], .95),
            "total_p50": pct([r["total_ms"] for r in okr if r["total_ms"] is not None], .5),
            "total_p95": pct([r["total_ms"] for r in okr if r["total_ms"] is not None], .95),
            "model_calls_mean": st.mean(r["model_calls"] for r in rs),
            "image_tokens_mean": st.mean(r["image_tokens"] for r in rs),
            "wrong_clicks_mean": st.mean(r["wrong_clicks"] for r in rs),
            "stale_aborts": sum(r["stale_aborts"] for r in rs),
            "spec_wasted": sum(r["spec_wasted"] for r in rs),
        }
    return out
