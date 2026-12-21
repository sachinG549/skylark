# Skylark benchmark — provider `mock:zero`

500 runs · 10 tasks · 10 configurations · ~5 runs per task/config, interleaved (every trial runs all task/config pairs in shuffled order).

Latencies are **ms from the moment the user stops speaking** to the input being posted. Each run starts with the user looking at the screen for 2 s before speaking (the same for every configuration). Latency percentiles are over successful runs; success rate is over all runs.

## Ablation ladder (all tasks pooled)

| configuration | success | first action p50 [95% CI] | p95 | < 1 s | last action p50 | model calls/run | wrong clicks/run |
|---|---:|---:|---:|---:|---:|---:|---:|
| 0 sequential baseline | 100% | 455 [454–455] | 458 | 100% | 457 | 2.7 | 0.00 |
| 1 +batched actions | 90% | 455 [454–455] | 457 | 90% | 455 | 1.0 | 0.00 |
| 2 +concurrent loops, streamed exec | 100% | 452 [451–452] | 454 | 100% | 452 | 1.1 | 0.00 |
| 3 +speculative start on partial speech | 90% | 451 [451–451] | 453 | 90% | 451 | 1.9 | 0.10 |
| 4 +staleness guard | 100% | 454 [453–455] | 458 | 100% | 457 | 2.0 | 0.00 |
| 5 +restart calls when the UI changes | 100% | 454 [453–455] | 459 | 100% | 456 | 2.0 | 0.00 |
| 6 +half-size frames, keep-alive | 100% | 454 [453–455] | 458 | 100% | 457 | 2.0 | 0.00 |
| 7 +screen index (same model, before you speak) | 100% | 454 [453–455] | 459 | 100% | 456 | 1.5 | 0.00 |
| 8 +adaptive endpointing | 90% | 256 [255–256] | 603 | 90% | 257 | 1.5 | 0.10 |
| 9 hybrid: +accessibility-tree fast path (no model call) | 100% | 451 [450–451] | 451 | 100% | 451 | 0.0 | 0.00 |

### Headline (same model)
**7 +screen index (same model, before you speak)** vs **0 sequential baseline**: first action p50 **455 → 454 ms (1.0× faster)** (95% CI 453–455), p95 458 → 459 ms; under 1 s in 100% → 100% of runs; success 100% → 100%; model calls/run 2.7 → 1.5.

### Trade-off rung
**8 +adaptive endpointing**: first action p50 256 ms, success 90%, turns ended early inside a pause: 5 of 50. A shorter end-of-turn wait is faster on every request and wrong on a hesitation longer than it.

### Hybrid (reported separately: no model call where the accessibility tree suffices)
**9 hybrid: +accessibility-tree fast path (no model call)**: first action p50 451 ms, p95 451 ms, 0.0 model calls/run. Not a same-model comparison.

## Where the time to the first action goes (medians over successful runs, ms)

`endpoint` = speech end → turn over; `model` = turn over → first command ready (0 if it was ready earlier); `dispatch` = then → input posted (rest of the reply for the batched loops, staleness check, executor). For the model call that produced the first action: time to first token, decode, how old its frame was, and how long before the end of the turn it had started.

| configuration | endpoint | model | dispatch | first action | TTFT | decode | frame age | head start | first action from index |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 0 sequential baseline | 450 | 4 | 1 | 455 | 0 | 0 | 0 | -3 | 0% |
| 1 +batched actions | 450 | 3 | 1 | 455 | 0 | 0 | 0 | -3 | 0% |
| 2 +concurrent loops, streamed exec | 450 | 1 | 1 | 452 | 0 | 0 | 4012 | -0 | 0% |
| 3 +speculative start on partial speech | 450 | 0 | 1 | 451 | 0 | 0 | 3088 | 612 | 0% |
| 4 +staleness guard | 450 | 0 | 4 | 454 | 0 | 0 | 3088 | 611 | 0% |
| 5 +restart calls when the UI changes | 450 | 0 | 4 | 454 | 0 | 0 | 3088 | 611 | 0% |
| 6 +half-size frames, keep-alive | 450 | 0 | 4 | 454 | 0 | 0 | 3088 | 611 | 0% |
| 7 +screen index (same model, before you speak) | 450 | 0 | 3 | 454 | – | – | – | – | 100% |
| 8 +adaptive endpointing | 250 | 0 | 4 | 256 | 0 | 0 | 30 | -0 | 89% |
| 9 hybrid: +accessibility-tree fast path (no model call) | 450 | 0 | 0 | 451 | – | – | – | – | 0% |

## Per task — first action p50 (ms) / success

| task | 0 | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `late_change` (adversarial) | 455 / 5/5 | 454 / 5/5 | 452 / 5/5 | 451 / 5/5 | 454 / 5/5 | 453 / 5/5 | 453 / 5/5 | 453 / 5/5 | 257 / 5/5 | 450 / 5/5 |
| `heavy_anim` (adversarial) | 455 / 5/5 | 455 / 5/5 | 452 / 5/5 | 451 / 5/5 | 454 / 5/5 | 453 / 5/5 | 454 / 5/5 | 456 / 5/5 | 256 / 5/5 | 451 / 5/5 |
| `two_step` (basic) | 456 / 5/5 | 456 / 5/5 | 452 / 5/5 | 450 / 5/5 | 455 / 5/5 | 453 / 5/5 | 453 / 5/5 | 453 / 5/5 | 253 / 5/5 | 451 / 5/5 |
| `workflow` (basic) | 453 / 5/5 | 456 / 5/5 | 452 / 5/5 | 451 / 5/5 | 453 / 5/5 | 455 / 5/5 | 454 / 5/5 | 456 / 5/5 | 254 / 5/5 | 451 / 5/5 |
| `menu` (dependent) | 455 / 5/5 | – / 0/5 | 451 / 5/5 | 451 / 5/5 | 455 / 5/5 | 453 / 5/5 | 453 / 5/5 | 454 / 5/5 | 604 / 5/5 | 450 / 5/5 |
| `correction` (adversarial) | 455 / 5/5 | 455 / 5/5 | 451 / 5/5 | 451 / 5/5 | 454 / 5/5 | 454 / 5/5 | 455 / 5/5 | 454 / 5/5 | – / 0/5 | 450 / 5/5 |
| `shift_mid` (adversarial) | 455 / 5/5 | 454 / 5/5 | 452 / 5/5 | 451 / 5/5 | 453 / 5/5 | 455 / 5/5 | 453 / 5/5 | 453 / 5/5 | 256 / 5/5 | 450 / 5/5 |
| `save` (basic) | 453 / 5/5 | 454 / 5/5 | 452 / 5/5 | 451 / 5/5 | 453 / 5/5 | 454 / 5/5 | 454 / 5/5 | 454 / 5/5 | 255 / 5/5 | 451 / 5/5 |
| `type` (basic) | 454 / 5/5 | 456 / 5/5 | 454 / 5/5 | 452 / 5/5 | 454 / 5/5 | 456 / 5/5 | 453 / 5/5 | 456 / 5/5 | 256 / 5/5 | 450 / 5/5 |
| `shift_early` (adversarial) | 455 / 5/5 | 456 / 5/5 | 452 / 5/5 | – / 0/5 | 458 / 5/5 | 458 / 5/5 | 458 / 5/5 | 454 / 5/5 | 256 / 5/5 | 450 / 5/5 |

Config numbers: **0** = sequential baseline, **1** = +batched actions, **2** = +concurrent loops, streamed exec, **3** = +speculative start on partial speech, **4** = +staleness guard, **5** = +restart calls when the UI changes, **6** = +half-size frames, keep-alive, **7** = +screen index (same model, before you speak), **8** = +adaptive endpointing, **9** = hybrid: +accessibility-tree fast path (no model call)

## Cost / back-pressure counters (sum over all runs)

| configuration | model calls | of which index | wasted speculations | stale aborts | restarts | frames captured | ignored (no meaningful change) | dropped (back-pressure) | rate-limit wait ms |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 0 sequential baseline | 135 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| 1 +batched actions | 50 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| 2 +concurrent loops, streamed exec | 55 | 0 | 0 | 0 | 0 | 6,468 | 6,323 | 90 | 0 |
| 3 +speculative start on partial speech | 95 | 0 | 15 | 0 | 0 | 6,467 | 6,321 | 85 | 0 |
| 4 +staleness guard | 100 | 0 | 15 | 5 | 0 | 6,474 | 6,322 | 87 | 0 |
| 5 +restart calls when the UI changes | 100 | 0 | 15 | 5 | 0 | 6,478 | 6,326 | 85 | 0 |
| 6 +half-size frames, keep-alive | 100 | 0 | 15 | 5 | 0 | 6,477 | 6,325 | 85 | 0 |
| 7 +screen index (same model, before you speak) | 75 | 60 | 0 | 0 | 0 | 6,474 | 6,318 | 103 | 0 |
| 8 +adaptive endpointing | 75 | 55 | 0 | 0 | 0 | 6,008 | 5,859 | 96 | 0 |
| 9 hybrid: +accessibility-tree fast path (no model call) | 0 | 0 | 0 | 0 | 0 | 6,464 | 6,319 | 95 | 0 |

> Rate-limit waits are taken *before* the timed region starts and are reported here so they can never silently inflate latency.
