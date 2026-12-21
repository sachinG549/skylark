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
BLUE, ORANGE, AQUA, GRAY, PURPLE = "#2a78d6", "#eb6834", "#1baf7a", "#b8b7b0", "#7b5cd6"


def f(x, nd=0):
    return "–" if x is None else f"{x:.{nd}f}"


def rung(name: str) -> int:
    return int(name.split(" ", 1)[0])


def pick(names: list[str], n: int) -> str | None:
    return next((x for x in names if rung(x) == n), None)


def headline(summ: dict, base: str, best: str) -> str:
    b, s = summ[base], summ[best]
    if not (b["first_p50"] and s["first_p50"]):
        return ""
    ratio = b["first_p50"] / s["first_p50"]
    verdict = f"{ratio:.1f}× faster" if ratio >= 1 else f"{1 / ratio:.1f}× SLOWER"
    ci = s.get("first_p50_ci")
    cis = f" (95% CI {ci[0]:.0f}–{ci[1]:.0f})" if ci else ""
    return (f"**{best}** vs **{base}**: first action p50 **{b['first_p50']:.0f} → {s['first_p50']:.0f} ms "
            f"({verdict})**{cis}, p95 {f(b['first_p95'])} → {f(s['first_p95'])} ms; under 1 s in "
            f"{b['under_1s']*100:.0f}% → {s['under_1s']*100:.0f}% of runs; success {b['success_rate']*100:.0f}% → "
            f"{s['success_rate']*100:.0f}%; model calls/run {b['model_calls_mean']:.1f} → {s['model_calls_mean']:.1f}.")


def markdown(results: list[dict], provider: str) -> str:
    summ = summarize(results)
    names = sorted(summ, key=rung)
    tasks = list(dict.fromkeys(r["task"] for r in results))
    runs_per = len(results) // max(1, len(names) * len(tasks))
    real_cost = any(r.get("cost_usd") for r in results)
    L = [f"# Skylark benchmark — provider `{provider}`", "",
         f"{len(results)} runs · {len(tasks)} tasks · {len(names)} configurations · ~{runs_per} runs per "
         "task/config, interleaved (every trial runs all task/config pairs in shuffled order).", "",
         "Latencies are **ms from the moment the user stops speaking** to the input being posted. Each run "
         "starts with the user looking at the screen for 2 s before speaking (the same for every configuration). "
         "Latency percentiles are over successful runs; success rate is over all runs.", "",
         "## Ablation ladder (all tasks pooled)", "",
         "| configuration | success | first action p50 [95% CI] | p95 | < 1 s | last action p50 | model calls/run "
         "| wrong clicks/run |" + (" $/run |" if real_cost else ""),
         "|---|---:|---:|---:|---:|---:|---:|---:|" + ("---:|" if real_cost else "")]
    for n in names:
        s = summ[n]
        ci = s.get("first_p50_ci")
        cis = f" [{ci[0]:.0f}–{ci[1]:.0f}]" if ci else ""
        L.append(f"| {n} | {s['success_rate']*100:.0f}% | {f(s['first_p50'])}{cis} | {f(s['first_p95'])} | "
                 f"{s['under_1s']*100:.0f}% | {f(s['total_p50'])} | {s['model_calls_mean']:.1f} | "
                 f"{s['wrong_clicks_mean']:.2f} |" + (f" {s['cost_usd_mean']:.5f} |" if real_cost else ""))
    base, best, trade, hyb = names[0], pick(names, 7), pick(names, 8), pick(names, 9)
    if best is None:
        model_rungs = [n for n in names if summ[n]["model_calls_mean"] > 0 and rung(n) not in (8, 9)]
        best = model_rungs[-1] if model_rungs else None
    if best and best != base:
        L += ["", "### Headline (same model)", headline(summ, base, best)]
    if trade:
        t = summ[trade]
        L += ["", "### Trade-off rung", f"**{trade}**: first action p50 {f(t['first_p50'])} ms, success "
              f"{t['success_rate']*100:.0f}%, turns ended early inside a pause: {t['endpoint_cuts']} of {t['runs']}. "
              "A shorter end-of-turn wait is faster on every request and wrong on a hesitation longer than it."]
    if hyb:
        t = summ[hyb]
        L += ["", "### Hybrid (reported separately: no model call where the accessibility tree suffices)",
              f"**{hyb}**: first action p50 {f(t['first_p50'])} ms, p95 {f(t['first_p95'])} ms, "
              f"{t['model_calls_mean']:.1f} model calls/run. Not a same-model comparison."]
    L += ["", "## Where the time to the first action goes (medians over successful runs, ms)", "",
          "`endpoint` = speech end → turn over; `model` = turn over → first command ready (0 if it was ready "
          "earlier); `dispatch` = then → input posted (rest of the reply for the batched loops, staleness check, "
          "executor). For the model call that produced the first action: time to first token, decode, how old "
          "its frame was, and how long before the end of the turn it had started.", "",
          "| configuration | endpoint | model | dispatch | first action | TTFT | decode | frame age | head start "
          "| first action from index |", "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for n in names:
        s = summ[n]
        L.append(f"| {n} | {f(s['bd_endpoint'])} | {f(s['bd_model'])} | {f(s['bd_dispatch'])} | "
                 f"{f(s['first_p50'])} | {f(s['ttft_ms'])} | {f(s['decode_ms'])} | {f(s['frame_age_ms'])} | "
                 f"{f(s['head_start_ms'])} | {s['via_index_share']*100:.0f}% |")
    L += ["", "## Per task — first action p50 (ms) / success", "",
          "| task | " + " | ".join(str(rung(n)) for n in names) + " |", "|---|" + "---:|" * len(names)]
    for tid in tasks:
        cells = []
        for n in names:
            rs = [r for r in results if r["task"] == tid and r["config"] == n]
            ok = [r for r in rs if r["success"]]
            fp = pct([r["first_ms"] for r in ok if r["first_ms"] is not None], .5)
            cells.append(f"{f(fp)} / {len(ok)}/{len(rs)}")
        tag = TASK_BY_ID[tid].tag if tid in TASK_BY_ID else ""
        L.append(f"| `{tid}` ({tag}) | " + " | ".join(cells) + " |")
    L += ["", "Config numbers: " + ", ".join(f"**{rung(n)}** = {n.split(' ', 1)[1]}" for n in names), "",
          "## Cost / back-pressure counters (sum over all runs)", "",
          "| configuration | model calls | of which index | wasted speculations | stale aborts | restarts "
          "| frames captured | ignored (no meaningful change) | dropped (back-pressure) | rate-limit wait ms |",
          "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for n in names:
        rs = [r for r in results if r["config"] == n]
        L.append(f"| {n} | {sum(r['model_calls'] for r in rs)} | {sum(r.get('index_calls', 0) for r in rs):.0f} | "
                 f"{sum(r['spec_wasted'] for r in rs):.0f} | {sum(r['stale_aborts'] for r in rs):.0f} | "
                 f"{sum(r.get('restarts', 0) for r in rs):.0f} | {sum(r['frames_captured'] for r in rs):,.0f} | "
                 f"{sum(r['frames_ignored'] for r in rs):,.0f} | "
                 f"{sum(r['frames_dropped_backpressure'] for r in rs):,.0f} | "
                 f"{sum(r['ratelimit_wait_ms'] for r in rs):.0f} |")
    if real_cost:
        L += ["", f"Total spend for this benchmark: **${sum(r.get('cost_usd', 0) for r in results):.4f}** "
                  f"({sum(r.get('in_tokens', 0) for r in results):,} input + "
                  f"{sum(r.get('out_tokens', 0) for r in results):,} output tokens)."]
    errs = [r for r in results if r.get("error")]
    if errs:
        L += ["", f"Runs with a provider error: {len(errs)} (scored as failures if nothing was clicked). "
                  f"Example: `{errs[0]['error'][:160]}`"]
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


def chart_overview(results: list[dict], path: Path, title: str = "") -> None:
    summ = summarize(results)
    names = sorted(summ, key=rung)[::-1]
    vmax = max((summ[n][k] or 0) for n in names for k in ("first_p50", "total_p50")) or 1
    fig, ax = plt.subplots(figsize=(10.5, 0.55 * len(names) + 1.8), facecolor=SURFACE)
    _style(ax)
    for i, n in enumerate(names):
        s = summ[n]
        for off, key, col, lab in ((-0.19, "first_p50", BLUE, "first action"), (0.19, "total_p50", AQUA, "last action")):
            v = s[key] or 0
            ax.barh(i + off, v, height=.34, color=col, label=lab if i == 0 else None)
            ax.text(v + vmax * 0.012, i + off, f"{v:.0f}", va="center", fontsize=8.5, color=INK)
    ax.axvline(1000, color=ORANGE, lw=1, ls="--")
    ax.text(1000, len(names) - 0.45, " 1 s target", color=ORANGE, fontsize=8.5, va="bottom")
    ax.set_yticks(range(len(names)), [f"{n}   ({summ[n]['success_rate']*100:.0f}% ok)" for n in names], fontsize=9, color=INK)
    ax.set_xlim(0, max(vmax, 1000) * 1.15)
    ax.set_xlabel("ms after the user stops speaking (median, successful runs)", color=INK2, fontsize=9)
    ax.set_title(title or "Each added idea, measured: latency and success rate", loc="left", color=INK, fontsize=12, pad=12)
    ax.legend(frameon=False, fontsize=9, loc="upper center", bbox_to_anchor=(0.5, -0.5 / len(names) * 4), ncol=2)
    fig.tight_layout()
    fig.savefig(path, dpi=160, facecolor=SURFACE)
    plt.close(fig)


def chart_breakdown(results: list[dict], path: Path, title: str = "") -> None:
    """Stacked: endpoint wait / waiting for the model / dispatch, medians per rung."""
    summ = summarize(results)
    names = sorted(summ, key=rung)[::-1]
    fig, ax = plt.subplots(figsize=(10.5, 0.5 * len(names) + 1.8), facecolor=SURFACE)
    _style(ax)
    segs = (("bd_endpoint", GRAY, "end-of-turn wait"), ("bd_model", BLUE, "waiting for the model"),
            ("bd_dispatch", AQUA, "dispatch (rest of reply, guard, input)"))
    xmax = 0
    for i, n in enumerate(names):
        left = 0.0
        for key, col, lab in segs:
            v = summ[n][key] or 0.0
            ax.barh(i, v, left=left, height=.55, color=col, label=lab if i == 0 else None)
            left += v
        xmax = max(xmax, left)
        ax.text(left + 15, i, f"{left:.0f}", va="center", fontsize=8.5, color=INK)
    ax.axvline(1000, color=ORANGE, lw=1, ls="--")
    ax.set_yticks(range(len(names)), names, fontsize=9, color=INK)
    ax.set_xlim(0, max(xmax, 1000) * 1.12)
    ax.set_xlabel("ms from end of speech to the first action (medians of each segment)", color=INK2, fontsize=9)
    ax.set_title(title or "Where the time to the first action goes", loc="left", color=INK, fontsize=12, pad=12)
    ax.legend(frameon=False, fontsize=8.5, ncol=3, loc="upper center", bbox_to_anchor=(.5, -0.5 / len(names) * 4))
    fig.tight_layout()
    fig.savefig(path, dpi=160, facecolor=SURFACE)
    plt.close(fig)


def chart_timeline(results: list[dict], task_id: str, path: Path) -> None:
    names = sorted(dict.fromkeys(r["config"] for r in results), key=rung)
    fig, ax = plt.subplots(figsize=(11, 0.45 * len(names) + 2.2), facecolor=SURFACE)
    _style(ax)
    xmax, xmin = 0, -700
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
        for kind, start_name, end_names, col in (("model", "infer_start", ("infer_end", "infer_cancel"), BLUE),
                                                  ("index", "index_start", ("index_ready", "index_stale"), PURPLE)):
            key = "session" if kind == "model" else "seq"
            for a in [e for e in ev if e["name"] == start_name]:
                b = next((e for e in ev if e["name"] in end_names and e.get(key) == a.get(key) and e["t"] >= a["t"]), None)
                end = (b["t"] if b else a["t"] + 1) - t0
                wasted = b is None or b["name"] in ("infer_cancel", "index_stale")
                col2 = ORANGE if (wasted and kind == "model") else col
                ax.barh(y, end - (a["t"] - t0), left=a["t"] - t0, height=.22, color=col2, alpha=.55 if wasted else 1)
                xmin = min(xmin, a["t"] - t0)
        for e in ev:
            if e["name"] == "exec":
                ax.plot(e["t"] - t0, y + .33, marker="v", ms=7, color=AQUA, mec=SURFACE, mew=1.2)
        xmax = max(xmax, max(e["t"] for e in ev) - t0)
        if not r["success"]:
            ax.text(xmax, y, "  FAILED", fontsize=8.5, color=ORANGE, va="center")
    ax.axvline(0, color=INK, lw=1)
    ax.text(0, len(names) - .45, " user stops speaking", fontsize=8.5, color=INK2, va="bottom")
    ax.set_yticks(range(len(names)), names[::-1], fontsize=9, color=INK)
    ax.set_xlabel("ms (0 = end of speech; negative = while the user was still looking or talking)", color=INK2, fontsize=9)
    ax.set_title(f"Where the time goes — task `{task_id}` (median run per configuration)", loc="left", color=INK, fontsize=12, pad=14)
    from matplotlib.lines import Line2D
    from matplotlib.patches import Patch
    ax.legend(handles=[Patch(color=GRAY, label="end-of-turn wait"), Patch(color=BLUE, label="model call"),
                       Patch(color=PURPLE, label="screen-index call"),
                       Patch(color=ORANGE, label="cancelled call"),
                       Line2D([], [], marker="v", ls="", color=AQUA, label="action executed")],
              frameon=False, fontsize=8.5, ncol=5, loc="upper center", bbox_to_anchor=(.5, -.16))
    ax.set_xlim(max(xmin - 100, -4000), max(xmax * 1.06, 1500))
    fig.tight_layout()
    fig.savefig(path, dpi=160, facecolor=SURFACE)
    plt.close(fig)


def write_all(results: list[dict], out_dir: Path, provider: str) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "summary.md").write_text(markdown(results, provider))
    (out_dir / "summary.json").write_text(json.dumps(summarize(results), indent=2))
    chart_overview(results, out_dir / "overview.png", f"Latency by configuration — {provider}")
    chart_breakdown(results, out_dir / "breakdown.png", f"Where the time to the first action goes — {provider}")
    present = {r["task"] for r in results}
    for tid in ("two_step", "shift_early", "menu"):
        if tid in present:
            chart_timeline(results, tid, out_dir / f"timeline_{tid}.png")
