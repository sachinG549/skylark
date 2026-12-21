# Skylark benchmark — provider `replay:gemini (gemini)`

300 runs · 10 tasks · 10 configurations · ~3 runs per task/config, interleaved (every trial runs all task/config pairs in shuffled order).

Latencies are **ms from the moment the user stops speaking** to the input being posted. Each run starts with the user looking at the screen for 2 s before speaking (the same for every configuration). Latency percentiles are over successful runs; success rate is over all runs.

## Ablation ladder (all tasks pooled)

| configuration | success | first action p50 [95% CI] | p95 | < 1 s | last action p50 | model calls/run | wrong clicks/run |
|---|---:|---:|---:|---:|---:|---:|---:|
| 0 sequential baseline | 90% | 3119 [2237–4485] | 6185 | 0% | 4356 | 2.7 | 0.10 |
| 1 +batched actions | 80% | 2685 [2241–4378] | 6337 | 0% | 2685 | 1.0 | 0.10 |
| 2 +concurrent loops, streamed exec | 90% | 3118 [2230–4482] | 6184 | 0% | 3118 | 1.1 | 0.10 |
| 3 +speculative start on partial speech | 80% | 3329 [1939–3745] | 5995 | 7% | 3691 | 1.9 | 0.20 |
| 4 +staleness guard | 100% | 3666 [2855–4110] | 9262 | 3% | 3827 | 2.1 | 0.00 |
| 5 +restart calls when the UI changes | 100% | 3333 [2366–3693] | 5869 | 3% | 3655 | 2.1 | 0.00 |
| 6 +half-size frames, keep-alive | 100% | 3332 [2368–3708] | 5868 | 7% | 3658 | 2.1 | 0.00 |
| 7 +screen index (same model, before you speak) | 100% | 455 [453–1905] | 6225 | 57% | 1186 | 2.6 | 0.00 |
| 8 +adaptive endpointing | 93% | 604 [257–1899] | 6230 | 50% | 1398 | 2.5 | 0.07 |
| 9 hybrid: +accessibility-tree fast path (no model call) | 100% | 451 [450–451] | 452 | 100% | 451 | 0.0 | 0.00 |

### Headline (same model)
**7 +screen index (same model, before you speak)** vs **0 sequential baseline**: first action p50 **3119 → 455 ms (6.9× faster)** (95% CI 453–1905), p95 6185 → 6225 ms; under 1 s in 0% → 57% of runs; success 90% → 100%; model calls/run 2.7 → 2.6.

### Trade-off rung
**8 +adaptive endpointing**: first action p50 604 ms, success 93%, turns ended early inside a pause: 2 of 30. A shorter end-of-turn wait is faster on every request and wrong on a hesitation longer than it.

### Hybrid (reported separately: no model call where the accessibility tree suffices)
**9 hybrid: +accessibility-tree fast path (no model call)**: first action p50 451 ms, p95 452 ms, 0.0 model calls/run. Not a same-model comparison.

## Where the time to the first action goes (medians over successful runs, ms)

`endpoint` = speech end → turn over; `model` = turn over → first command ready (0 if it was ready earlier); `dispatch` = then → input posted (rest of the reply for the batched loops, staleness check, executor). For the model call that produced the first action: time to first token, decode, how old its frame was, and how long before the end of the turn it had started.

| configuration | endpoint | model | dispatch | first action | TTFT | decode | frame age | head start | first action from index |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 0 sequential baseline | 450 | 2669 | 1 | 3119 | 2639 | 31 | 0 | -3 | 0% |
| 1 +batched actions | 450 | 2183 | 49 | 2685 | 2160 | 31 | 0 | -3 | 0% |
| 2 +concurrent loops, streamed exec | 450 | 2667 | 1 | 3118 | 2639 | 30 | 4324 | -0 | 0% |
| 3 +speculative start on partial speech | 450 | 2879 | 1 | 3329 | 3792 | 24 | 3088 | 924 | 0% |
| 4 +staleness guard | 450 | 3212 | 3 | 3666 | 3627 | 25 | 2931 | 612 | 0% |
| 5 +restart calls when the UI changes | 450 | 2879 | 4 | 3333 | 3468 | 23 | 2932 | 611 | 0% |
| 6 +half-size frames, keep-alive | 450 | 2877 | 4 | 3332 | 3469 | 23 | 2932 | 611 | 0% |
| 7 +screen index (same model, before you speak) | 450 | 1 | 3 | 455 | 3862 | 16 | 524 | 611 | 50% |
| 8 +adaptive endpointing | 599 | 1 | 3 | 604 | 3498 | 18 | 518 | 760 | 46% |
| 9 hybrid: +accessibility-tree fast path (no model call) | 450 | 0 | 0 | 451 | – | – | – | – | 0% |

## Per task — first action p50 (ms) / success

| task | 0 | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `late_change` (adversarial) | 2475 / 3/3 | 2495 / 3/3 | 2474 / 3/3 | 1862 / 3/3 | 1863 / 3/3 | 1866 / 3/3 | 1864 / 3/3 | 6199 / 3/3 | 6199 / 3/3 | 451 / 3/3 |
| `heavy_anim` (adversarial) | 2588 / 3/3 | 2643 / 3/3 | 2586 / 3/3 | 1389 / 3/3 | 1390 / 3/3 | 1393 / 3/3 | 1400 / 3/3 | 452 / 3/3 | 253 / 3/3 | 451 / 3/3 |
| `two_step` (basic) | 2680 / 3/3 | 2727 / 3/3 | 2675 / 3/3 | 1082 / 3/3 | 1085 / 3/3 | 1084 / 3/3 | 1087 / 3/3 | 454 / 3/3 | 252 / 3/3 | 451 / 3/3 |
| `workflow` (basic) | 5099 / 3/3 | 5282 / 3/3 | 5100 / 3/3 | 3676 / 3/3 | 3680 / 3/3 | 3681 / 3/3 | 3681 / 3/3 | 454 / 3/3 | 253 / 3/3 | 451 / 3/3 |
| `menu` (dependent) | 5085 / 3/3 | – / 0/3 | 5089 / 3/3 | 3501 / 3/3 | 3500 / 3/3 | 3506 / 3/3 | 3499 / 3/3 | 453 / 3/3 | 604 / 3/3 | 451 / 3/3 |
| `correction` (adversarial) | 2585 / 3/3 | 2587 / 3/3 | 2581 / 3/3 | 4480 / 3/3 | 4485 / 3/3 | 4482 / 3/3 | 4489 / 3/3 | 453 / 3/3 | 604 / 1/3 | 450 / 3/3 |
| `shift_mid` (adversarial) | – / 0/3 | – / 0/3 | – / 0/3 | – / 0/3 | 6878 / 3/3 | 2648 / 3/3 | 2650 / 3/3 | 2289 / 3/3 | 2286 / 3/3 | 450 / 3/3 |
| `save` (basic) | 3986 / 3/3 | 4032 / 3/3 | 3983 / 3/3 | 3372 / 3/3 | 3376 / 3/3 | 3375 / 3/3 | 3376 / 3/3 | 1085 / 3/3 | 1085 / 3/3 | 451 / 3/3 |
| `type` (basic) | 2237 / 3/3 | 2238 / 3/3 | 2230 / 3/3 | 4534 / 3/3 | 4536 / 3/3 | 4538 / 3/3 | 4540 / 3/3 | 453 / 3/3 | 255 / 3/3 | 451 / 3/3 |
| `shift_early` (adversarial) | 4315 / 3/3 | 4320 / 3/3 | 4315 / 3/3 | – / 0/3 | 5041 / 3/3 | 3621 / 3/3 | 3629 / 3/3 | 4323 / 3/3 | 1511 / 3/3 | 450 / 3/3 |

Config numbers: **0** = sequential baseline, **1** = +batched actions, **2** = +concurrent loops, streamed exec, **3** = +speculative start on partial speech, **4** = +staleness guard, **5** = +restart calls when the UI changes, **6** = +half-size frames, keep-alive, **7** = +screen index (same model, before you speak), **8** = +adaptive endpointing, **9** = hybrid: +accessibility-tree fast path (no model call)

## Cost / back-pressure counters (sum over all runs)

| configuration | model calls | of which index | wasted speculations | stale aborts | restarts | frames captured | ignored (no meaningful change) | dropped (back-pressure) | rate-limit wait ms |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 0 sequential baseline | 81 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| 1 +batched actions | 30 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| 2 +concurrent loops, streamed exec | 33 | 0 | 0 | 0 | 0 | 7,050 | 6,947 | 57 | 0 |
| 3 +speculative start on partial speech | 57 | 0 | 9 | 0 | 0 | 6,778 | 6,681 | 52 | 0 |
| 4 +staleness guard | 63 | 0 | 9 | 6 | 0 | 7,317 | 7,219 | 53 | 0 |
| 5 +restart calls when the UI changes | 63 | 0 | 9 | 0 | 6 | 6,667 | 6,569 | 53 | 0 |
| 6 +half-size frames, keep-alive | 63 | 0 | 9 | 0 | 6 | 6,667 | 6,570 | 52 | 0 |
| 7 +screen index (same model, before you speak) | 77 | 36 | 4 | 0 | 4 | 5,663 | 5,570 | 53 | 0 |
| 8 +adaptive endpointing | 76 | 35 | 4 | 0 | 4 | 5,451 | 5,359 | 52 | 0 |
| 9 hybrid: +accessibility-tree fast path (no model call) | 0 | 0 | 0 | 0 | 0 | 3,881 | 3,794 | 57 | 0 |

> Rate-limit waits are taken *before* the timed region starts and are reported here so they can never silently inflate latency.
