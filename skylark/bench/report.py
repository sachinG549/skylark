from __future__ import annotations

import json
import statistics as st
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

from .run import pct, summarize  # noqa: E402
from .tasks import TASK_BY_ID  # noqa: E402

SURFACE, INK, INK2, GRID = "#fcfcfb", "#0b0b0b", "#52514e", "#e6e5e1"
BLUE, ORANGE, AQUA, GRAY = "#2a78d6", "#eb6834", "#1baf7a", "#b8b7b0"


def f(x, nd=0):
    return "–" if x is None else f"{x:.{nd}f}"


def markdown(results: list[dict], provider: str) -> str:
    summ = summarize(results)
    names = list(summ)
    runs_per = len(results) // max(1, len(names) * len({r["task"] for r in results}))
    L = [f"# Skylark benchmark — provider `{provider}`", "",
         f"{len(results)} runs · {len({r['task'] for r in results})} tasks · {len(names)} configurations · "
         f"~{runs_per} runs per task/config.", "",
         "All latencies are **ms from the moment the user stops speaking** to the action landing "
         "(each includes the fixed 450 ms end-of-turn endpointing that every configuration shares). "
         "Latency percentiles are over *successful* runs only; success rate is over all runs.", "",
         "## Ablation ladder (all tasks pooled)", "",
         "| configuration | success | first action p50 | p95 | last action p50 | p95 | model calls/run | wrong clicks/run |",
         "|---|---:|---:|---:|---:|---:|---:|---:|"]
    base = summ[names[0]]
    for n in names:
        s = summ[n]
        L.append(f"| {n} | {s['success_rate']*100:.0f}% | {f(s['first_p50'])} | {f(s['first_p95'])} | "
                 f"{f(s['total_p50'])} | {f(s['total_p95'])} | {s['model_calls_mean']:.1f} | {s['wrong_clicks_mean']:.2f} |")
    model_rungs = [n for n in names if summ[n]["model_calls_mean"] > 0]
    tree_rungs = [n for n in names if summ[n]["model_calls_mean"] == 0 and n != names[0]]
    best = summ[model_rungs[-1]] if model_rungs else None
    if best and best is not base and base["first_p50"] and best["first_p50"]:
        ratio = base["first_p50"] / best["first_p50"]
        verdict = f"{ratio:.1f}× faster" if ratio >= 1 else f"{1 / ratio:.1f}× SLOWER"
        L += ["", "### Headline (same model, every request still goes through it)",
              f"**{model_rungs[-1]}** vs the sequential baseline: first action p50 "
              f"**{base['first_p50']:.0f} → {best['first_p50']:.0f} ms ({verdict})**, "
              f"p95 {f(base['first_p95'])} → {f(best['first_p95'])} ms; success {base['success_rate']*100:.0f}% → "
              f"{best['success_rate']*100:.0f}%; model calls/run {base['model_calls_mean']:.1f} → {best['model_calls_mean']:.1f}.",
              "", "Every configuration includes a fixed 450 ms end-of-turn wait, so ~450 ms is the floor for any architecture."]
        if best["first_p50"] < 800:
            L.append("Speculation hides model latency behind that wait, which is why the model path can sit close to the floor.")
        else:
            L.append("Here the model's own latency (and its spread) dominates, so treat small differences as noise; "
                     "see the p95 column and the per-run spread in runs.jsonl.")
    for n in tree_rungs:
        t = summ[n]
        L += ["", "### Hybrid (reported separately: this rung removes the model from the loop where the AX tree suffices)",
              f"**{n}**: first action p50 {f(t['first_p50'])} ms, p95 {f(t['first_p95'])} ms, 0 model calls. "
              "Not a same-model comparison."]
    L += ["", "## Per task — first action p50 (ms) / success", "",
          "| task | " + " | ".join(f"{n.split(' ')[0]}" for n in names) + " |",
          "|---|" + "---:|" * len(names)]
    for tid in dict.fromkeys(r["task"] for r in results):
        cells = []
        for n in names:
            rs = [r for r in results if r["task"] == tid and r["config"] == n]
            ok = [r for r in rs if r["success"]]
            fp = pct([r["first_ms"] for r in ok if r["first_ms"] is not None], .5)
            cells.append(f"{f(fp)} / {len(ok)}/{len(rs)}")
        L.append(f"| `{tid}` ({TASK_BY_ID[tid].tag}) | " + " | ".join(cells) + " |")
    L += ["", "Config numbers: " + ", ".join(f"**{n.split(' ')[0]}** = {n[2:]}" for n in names), "",
          "## Cost / back-pressure counters (sum over all runs)", "",
          "| configuration | model calls | image tokens | wasted speculations | stale aborts | frames captured | ignored (no meaningful change) | dropped (back-pressure) | rate-limit wait ms |",
          "|---|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for n in names:
        rs = [r for r in results if r["config"] == n]
        L.append(f"| {n} | {sum(r['model_calls'] for r in rs)} | {sum(r['image_tokens'] for r in rs):,} | "
                 f"{sum(r['spec_wasted'] for r in rs):.0f} | {sum(r['stale_aborts'] for r in rs):.0f} | "
                 f"{sum(r['frames_captured'] for r in rs):,.0f} | {sum(r['frames_ignored'] for r in rs):,.0f} | "
                 f"{sum(r['frames_dropped_backpressure'] for r in rs):,.0f} | {sum(r['ratelimit_wait_ms'] for r in rs):.0f} |")
    L += ["", "> Rate-limit waits are taken *before* the timed region starts and are reported here so they "
              "can never silently inflate latency."]
    return "\n".join(L) + "\n"


def _style(ax):
    ax.set_facecolor(SURFACE)
    for s in ("top", "right", "left"):
        ax.spines[s].set_visible(False)
    ax.spines["bottom"].set_color(GRID)
    ax.tick_params(colors=INK2, length=0)
    ax.xaxis.grid(True, color=GRID, lw=.8)
    ax.set_axisbelow(True)


def chart_overview(results: list[dict], path: Path) -> None:
    summ = summarize(results)
    names = list(summ)[::-1]
    vmax = max((summ[n][k] or 0) for n in names for k in ("first_p50", "total_p50")) or 1
    fig, ax = plt.subplots(figsize=(10, 4.6), facecolor=SURFACE)
    _style(ax)
    for i, n in enumerate(names):
        s = summ[n]
        for off, key, col, lab in ((-0.19, "first_p50", BLUE, "first action"), (0.19, "total_p50", AQUA, "last action")):
            v = s[key] or 0
            ax.barh(i + off, v, height=.34, color=col, label=lab if i == 0 else None)
            ax.text(v + vmax * 0.012, i + off, f"{v:.0f}", va="center", fontsize=8.5, color=INK)
    ax.set_yticks(range(len(names)), [f"{n}   ({summ[n]['success_rate']*100:.0f}% ok)" for n in names], fontsize=9, color=INK)
    ax.set_xlim(0, vmax * 1.15)
    ax.set_xlabel("ms after the user stops speaking (median, successful runs)", color=INK2, fontsize=9)
    ax.set_title("Each added idea, measured: latency and success rate", loc="left", color=INK, fontsize=12, pad=12)
    ax.legend(frameon=False, fontsize=9, loc="upper center", bbox_to_anchor=(0.5, -0.16), ncol=2)
    fig.tight_layout()
    fig.savefig(path, dpi=160, facecolor=SURFACE)
    plt.close(fig)


def chart_timeline(results: list[dict], task_id: str, path: Path) -> None:
    names = list(dict.fromkeys(r["config"] for r in results))
    fig, ax = plt.subplots(figsize=(11, 4.8), facecolor=SURFACE)
    _style(ax)
    xmax = 0
    for row, n in enumerate(names):
        allr = [r for r in results if r["task"] == task_id and r["config"] == n and r["total_ms"]]
        rs = [r for r in allr if r["success"]] or allr
        if not rs:
            continue
        med = st.median(r["total_ms"] for r in rs)
        r = min(rs, key=lambda r: abs(r["total_ms"] - med))
        ev, y = r["events"], len(names) - 1 - row
        t0 = r["speech_end_ms"]  # time axis: 0 = user stops speaking
        ax.barh(y, r["final_ms"] - t0, left=0, height=.5, color=GRAY)  # endpoint wait
        starts = {e["session"]: e for e in ev if e["name"] == "infer_start"}
        for sid, a in starts.items():
            b = next((e for e in ev if e["name"] in ("infer_end", "infer_cancel") and e.get("session") == sid), None)
            end = (b["t"] if b else a["t"] + 1) - t0
            wasted = b is not None and b["name"] == "infer_cancel"
            ax.barh(y, end - (a["t"] - t0), left=a["t"] - t0, height=.22, color=ORANGE if wasted else BLUE, alpha=1)
        for e in ev:
            if e["name"] == "exec":
                ax.plot(e["t"] - t0, y + .33, marker="v", ms=7, color=AQUA, mec=SURFACE, mew=1.2)
        xmax = max(xmax, max(e["t"] for e in ev) - t0)
        if not r["success"]:
            ax.text(1150, y, "FAILED: clicked the wrong place", fontsize=8.5, color=ORANGE, va="center")
    ax.axvline(0, color=INK, lw=1)
    ax.text(0, len(names) - .45, " user stops speaking", fontsize=8.5, color=INK2, va="bottom")
    ax.set_yticks(range(len(names)), names[::-1], fontsize=9, color=INK)
    ax.set_xlabel("ms (0 = end of speech)", color=INK2, fontsize=9)
    ax.set_title(f"Where the time goes — task `{task_id}` (median run per configuration)", loc="left", color=INK, fontsize=12, pad=14)
    from matplotlib.lines import Line2D
    from matplotlib.patches import Patch
    ax.legend(handles=[Patch(color=GRAY, label="end-of-turn endpointing"), Patch(color=BLUE, label="model call"),
                       Patch(color=ORANGE, label="cancelled speculative call"),
                       Line2D([], [], marker="v", ls="", color=AQUA, label="action executed")],
              frameon=False, fontsize=8.5, ncol=4, loc="upper center", bbox_to_anchor=(.5, -.14))
    ax.set_xlim(-700, max(xmax * 1.06, 1500))
    fig.tight_layout()
    fig.savefig(path, dpi=160, facecolor=SURFACE)
    plt.close(fig)


def write_all(results: list[dict], out_dir: Path, provider: str) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "summary.md").write_text(markdown(results, provider))
    (out_dir / "summary.json").write_text(json.dumps(summarize(results), indent=2))
    chart_overview(results, out_dir / "overview.png")
    present = {r["task"] for r in results}
    for tid in ("two_step", "shift_early"):
        if tid in present:
            chart_timeline(results, tid, out_dir / f"timeline_{tid}.png")
