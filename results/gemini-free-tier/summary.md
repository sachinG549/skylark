# Skylark benchmark — provider `gemini`

48 runs · 4 tasks · 4 configurations · ~3 runs per task/config.

All latencies are **ms from the moment the user stops speaking** to the action landing (each includes the fixed 450 ms end-of-turn endpointing that every configuration shares). Latency percentiles are over *successful* runs only; success rate is over all runs.

## Ablation ladder (all tasks pooled)

| configuration | success | first action p50 | p95 | last action p50 | p95 | model calls/run | wrong clicks/run |
|---|---:|---:|---:|---:|---:|---:|---:|
| 0 sequential baseline | 100% | 2164 | 4999 | 2638 | 5411 | 2.2 | 0.00 |
| 2 +concurrent loops, streamed exec | 92% | 3094 | 6161 | 3094 | 6161 | 1.0 | 0.00 |
| 4 +staleness guard | 100% | 2463 | 5823 | 2941 | 5823 | 1.8 | 0.00 |
| 5 +inference tuning (prefix cache, keep-alive, half-res) | 100% | 3699 | 10421 | 4073 | 10424 | 1.8 | 0.00 |

### Headline (same model, every request still goes through it)
**5 +inference tuning (prefix cache, keep-alive, half-res)** vs the sequential baseline: first action p50 **2164 → 3699 ms (1.7× SLOWER)**, p95 4999 → 10421 ms; success 100% → 100%; model calls/run 2.2 → 1.8.

Every configuration includes a fixed 450 ms end-of-turn wait, so ~450 ms is the floor for any architecture.
Here the model's own latency (and its spread) dominates, so treat small differences as noise; see the p95 column and the per-run spread in runs.jsonl.

## Per task — first action p50 (ms) / success

| task | 0 | 2 | 4 | 5 |
|---|---:|---:|---:|---:|
| `save` (basic) | 2558 / 3/3 | 4060 / 3/3 | 2294 / 3/3 | 2982 / 3/3 |
| `two_step` (basic) | 1813 / 3/3 | 2742 / 2/3 | 783 / 3/3 | 5273 / 3/3 |
| `shift_early` (adversarial) | 1903 / 3/3 | 4568 / 3/3 | 4414 / 3/3 | 6399 / 3/3 |
| `correction` (adversarial) | 4619 / 3/3 | 2555 / 3/3 | 2633 / 3/3 | 1630 / 3/3 |

Config numbers: **0** = sequential baseline, **2** = +concurrent loops, streamed exec, **4** = +staleness guard, **5** = +inference tuning (prefix cache, keep-alive, half-res)

## Cost / back-pressure counters (sum over all runs)

| configuration | model calls | image tokens | wasted speculations | stale aborts | frames captured | ignored (no meaningful change) | dropped (back-pressure) | rate-limit wait ms |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 0 sequential baseline | 27 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| 2 +concurrent loops, streamed exec | 12 | 0 | 0 | 0 | 1,863 | 1,847 | 3 | 0 |
| 4 +staleness guard | 21 | 0 | 3 | 3 | 1,817 | 1,799 | 0 | 0 |
| 5 +inference tuning (prefix cache, keep-alive, half-res) | 21 | 0 | 3 | 3 | 2,316 | 2,299 | 0 | 0 |

> Rate-limit waits are taken *before* the timed region starts and are reported here so they can never silently inflate latency.
