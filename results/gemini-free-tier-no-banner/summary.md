# Skylark benchmark — provider `gemini (earlier run: test app without a confirmation banner)`

48 runs · 4 tasks · 4 configurations · ~3 runs per task/config.

All latencies are **ms from the moment the user stops speaking** to the action landing (each includes the fixed 450 ms end-of-turn endpointing that every configuration shares). Latency percentiles are over *successful* runs only; success rate is over all runs.

## Ablation ladder (all tasks pooled)

| configuration | success | first action p50 | p95 | last action p50 | p95 | model calls/run | wrong clicks/run |
|---|---:|---:|---:|---:|---:|---:|---:|
| 0 sequential baseline | 67% | 1971 | 3114 | 2926 | 7000 | 3.0 | 0.92 |
| 2 +concurrent loops, streamed exec | 100% | 2014 | 9066 | 2094 | 9073 | 1.0 | 0.00 |
| 4 +staleness guard | 100% | 1669 | 7474 | 1874 | 7474 | 1.8 | 0.00 |
| 5 +inference tuning (prefix cache, keep-alive, half-res) | 100% | 2681 | 8598 | 2681 | 8598 | 1.8 | 0.00 |

### Headline (same model, every request still goes through it)
**5 +inference tuning (prefix cache, keep-alive, half-res)** vs the sequential baseline: first action p50 **1971 → 2681 ms (1.4× SLOWER)**, p95 3114 → 8598 ms; success 67% → 100%; model calls/run 3.0 → 1.8.

Every configuration includes a fixed 450 ms end-of-turn wait, so ~450 ms is the floor for any architecture.
Here the model's own latency (and its spread) dominates, so treat small differences as noise; see the p95 column and the per-run spread in runs.jsonl.

## Per task — first action p50 (ms) / success

| task | 0 | 2 | 4 | 5 |
|---|---:|---:|---:|---:|
| `save` (basic) | 1850 / 2/3 | 2533 / 3/3 | 1378 / 3/3 | 4578 / 3/3 |
| `two_step` (basic) | 1977 / 3/3 | 2128 / 3/3 | 579 / 3/3 | 457 / 3/3 |
| `shift_early` (adversarial) | – / 0/3 | 2548 / 3/3 | 7023 / 3/3 | 6358 / 3/3 |
| `correction` (adversarial) | 2300 / 3/3 | 1618 / 3/3 | 1933 / 3/3 | 3071 / 3/3 |

Config numbers: **0** = sequential baseline, **2** = +concurrent loops, streamed exec, **4** = +staleness guard, **5** = +inference tuning (prefix cache, keep-alive, half-res)

## Cost / back-pressure counters (sum over all runs)

| configuration | model calls | image tokens | wasted speculations | stale aborts | frames captured | ignored (no meaningful change) | dropped (back-pressure) | rate-limit wait ms |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 0 sequential baseline | 36 | 0 | 0 | 0 | 0 | 0 | 0 | 7297 |
| 2 +concurrent loops, streamed exec | 12 | 0 | 0 | 0 | 1,812 | 1,797 | 3 | 0 |
| 4 +staleness guard | 21 | 0 | 3 | 3 | 1,762 | 1,747 | 0 | 0 |
| 5 +inference tuning (prefix cache, keep-alive, half-res) | 21 | 0 | 3 | 3 | 1,941 | 1,926 | 0 | 0 |

> Rate-limit waits are taken *before* the timed region starts and are reported here so they can never silently inflate latency.
