# Skylark benchmark — provider `mock:medium`

280 runs · 8 tasks · 7 configurations · ~5 runs per task/config.

All latencies are **ms from the moment the user stops speaking** to the action landing (each includes the fixed 450 ms end-of-turn endpointing that every configuration shares). Latency percentiles are over *successful* runs only; success rate is over all runs.

## Ablation ladder (all tasks pooled)

| configuration | success | first action p50 | p95 | last action p50 | p95 | model calls/run | wrong clicks/run |
|---|---:|---:|---:|---:|---:|---:|---:|
| 0 sequential baseline | 88% | 1263 | 1371 | 1998 | 3879 | 2.8 | 0.12 |
| 1 +batched actions | 88% | 1416 | 1782 | 1416 | 1783 | 1.0 | 0.12 |
| 2 +concurrent loops, streamed exec | 88% | 1259 | 1360 | 1360 | 1721 | 1.0 | 0.12 |
| 3 +speculative start on partial speech | 88% | 607 | 996 | 941 | 1624 | 1.9 | 0.12 |
| 4 +staleness guard | 100% | 642 | 1519 | 985 | 1643 | 2.0 | 0.00 |
| 5 +inference tuning (prefix cache, keep-alive, half-res) | 100% | 456 | 961 | 658 | 1267 | 2.0 | 0.00 |
| 6 hybrid: +accessibility-tree fast path (no model call) | 100% | 451 | 452 | 451 | 452 | 0.0 | 0.00 |

### Headline (same model, every request still goes through it)
**5 +inference tuning (prefix cache, keep-alive, half-res)** vs the sequential baseline: first action p50 **1263 → 456 ms (2.8× faster)**, p95 1371 → 961 ms; success 88% → 100%; model calls/run 2.8 → 2.0.

Every configuration includes a fixed 450 ms end-of-turn wait, so ~450 ms is the floor for any architecture.
Speculation hides model latency behind that wait, which is why the model path can sit close to the floor.

### Hybrid (reported separately: this rung removes the model from the loop where the AX tree suffices)
**6 hybrid: +accessibility-tree fast path (no model call)**: first action p50 451 ms, p95 452 ms, 0 model calls. Not a same-model comparison.

## Per task — first action p50 (ms) / success

| task | 0 | 1 | 2 | 3 | 4 | 5 | 6 |
|---|---:|---:|---:|---:|---:|---:|---:|
| `save` (basic) | 1260 / 5/5 | 1305 / 5/5 | 1253 / 5/5 | 664 / 5/5 | 639 / 5/5 | 455 / 5/5 | 451 / 5/5 |
| `two_step` (basic) | 1269 / 5/5 | 1482 / 5/5 | 1261 / 5/5 | 451 / 5/5 | 455 / 5/5 | 455 / 5/5 | 451 / 5/5 |
| `type` (basic) | 1262 / 5/5 | 1425 / 5/5 | 1269 / 5/5 | 709 / 5/5 | 713 / 5/5 | 456 / 5/5 | 451 / 5/5 |
| `workflow` (basic) | 1259 / 5/5 | 1759 / 5/5 | 1253 / 5/5 | 451 / 5/5 | 455 / 5/5 | 455 / 5/5 | 451 / 5/5 |
| `shift_early` (adversarial) | 1264 / 5/5 | 1310 / 5/5 | 1256 / 5/5 | – / 0/5 | 1517 / 5/5 | 960 / 5/5 | 451 / 5/5 |
| `shift_mid` (adversarial) | – / 0/5 | – / 0/5 | – / 0/5 | 643 / 5/5 | 652 / 5/5 | 456 / 5/5 | 451 / 5/5 |
| `correction` (adversarial) | 1261 / 5/5 | 1313 / 5/5 | 1255 / 5/5 | 986 / 5/5 | 981 / 5/5 | 657 / 5/5 | 451 / 5/5 |
| `heavy_anim` (adversarial) | 1265 / 5/5 | 1472 / 5/5 | 1259 / 5/5 | 451 / 5/5 | 456 / 5/5 | 456 / 5/5 | 451 / 5/5 |

Config numbers: **0** = sequential baseline, **1** = +batched actions, **2** = +concurrent loops, streamed exec, **3** = +speculative start on partial speech, **4** = +staleness guard, **5** = +inference tuning (prefix cache, keep-alive, half-res), **6** = hybrid: +accessibility-tree fast path (no model call)

## Cost / back-pressure counters (sum over all runs)

| configuration | model calls | image tokens | wasted speculations | stale aborts | frames captured | ignored (no meaningful change) | dropped (back-pressure) | rate-limit wait ms |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 0 sequential baseline | 110 | 150,195 | 0 | 0 | 0 | 0 | 0 | 0 |
| 1 +batched actions | 40 | 54,600 | 0 | 0 | 0 | 0 | 0 | 0 |
| 2 +concurrent loops, streamed exec | 40 | 54,600 | 0 | 0 | 4,039 | 3,536 | 438 | 0 |
| 3 +speculative start on partial speech | 75 | 102,400 | 15 | 0 | 3,550 | 3,112 | 368 | 0 |
| 4 +staleness guard | 80 | 109,230 | 15 | 5 | 3,676 | 3,237 | 369 | 0 |
| 5 +inference tuning (prefix cache, keep-alive, half-res) | 80 | 27,310 | 15 | 5 | 3,292 | 2,906 | 319 | 0 |
| 6 hybrid: +accessibility-tree fast path (no model call) | 0 | 0 | 0 | 0 | 2,955 | 2,620 | 295 | 0 |

> Rate-limit waits are taken *before* the timed region starts and are reported here so they can never silently inflate latency.
