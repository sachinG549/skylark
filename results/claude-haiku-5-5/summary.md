# Skylark benchmark — provider `anthropic`

210 runs · 5 tasks · 7 configurations · ~6 runs per task/config, interleaved (every trial runs all task/config pairs in shuffled order).

Latencies are **ms from the moment the user stops speaking** to the input being posted. Each run starts with the user looking at the screen for 2 s before speaking (the same for every configuration). Latency percentiles are over successful runs; success rate is over all runs.

## Ablation ladder (all tasks pooled)

| configuration | success | first action p50 [95% CI] | p95 | < 1 s | last action p50 | model calls/run | wrong clicks/run | $/run |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 0 sequential baseline | 73% | 1829 [1624–1960] | 4947 | 0% | 1893 | 2.4 | 0.27 | 0.00043 |
| 2 +concurrent loops, streamed exec | 97% | 1623 [1563–1701] | 10123 | 0% | 1692 | 1.2 | 0.03 | 0.00021 |
| 4 +staleness guard | 77% | 1179 [880–1642] | 15868 | 27% | 1790 | 2.0 | 0.23 | 0.00033 |
| 5 +restart calls when the UI changes | 80% | 1176 [953–1422] | 4859 | 27% | 1464 | 2.0 | 0.20 | 0.00030 |
| 6 +half-size frames, keep-alive | 83% | 1066 [874–1121] | 1464 | 40% | 1101 | 2.0 | 0.10 | 0.00013 |
| 7 +screen index (same model, before you speak) | 100% | 456 [454–458] | 2893 | 80% | 459 | 1.8 | 0.00 | 0.00019 |
| 8 +adaptive endpointing | 80% | 604 [257–719] | 1233 | 63% | 970 | 1.6 | 0.20 | 0.00017 |

### Headline (same model)
**7 +screen index (same model, before you speak)** vs **0 sequential baseline**: first action p50 **1829 → 456 ms (4.0× faster)** (95% CI 454–458), p95 4947 → 2893 ms; under 1 s in 0% → 80% of runs; success 73% → 100%; model calls/run 2.4 → 1.8.

### Trade-off rung
**8 +adaptive endpointing**: first action p50 604 ms, success 80%, turns ended early inside a pause: 6 of 30. A shorter end-of-turn wait is faster on every request and wrong on a hesitation longer than it.

## Where the time to the first action goes (medians over successful runs, ms)

`endpoint` = speech end → turn over; `model` = turn over → first command ready (0 if it was ready earlier); `dispatch` = then → input posted (rest of the reply for the batched loops, staleness check, executor). For the model call that produced the first action: time to first token, decode, how old its frame was, and how long before the end of the turn it had started.

| configuration | endpoint | model | dispatch | first action | TTFT | decode | frame age | head start | first action from index |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 0 sequential baseline | 450 | 1375 | 4 | 1829 | 1284 | 58 | 0 | -3 | 0% |
| 2 +concurrent loops, streamed exec | 450 | 1169 | 1 | 1623 | 1117 | 56 | 4324 | -0 | 0% |
| 4 +staleness guard | 450 | 723 | 6 | 1179 | 1088 | 55 | 3088 | 300 | 0% |
| 5 +restart calls when the UI changes | 450 | 722 | 5 | 1176 | 1185 | 55 | 3088 | 455 | 0% |
| 6 +half-size frames, keep-alive | 450 | 610 | 5 | 1066 | 970 | 58 | 3088 | 611 | 0% |
| 7 +screen index (same model, before you speak) | 450 | 0 | 5 | 456 | 962 | 56 | 232 | -0 | 73% |
| 8 +adaptive endpointing | 250 | 1 | 5 | 604 | 905 | 61 | 31 | -0 | 67% |

## Per task — first action p50 (ms) / success

| task | 0 | 2 | 4 | 5 | 6 | 7 | 8 |
|---|---:|---:|---:|---:|---:|---:|---:|
| `menu` (dependent) | 1954 / 4/6 | 1468 / 5/6 | 461 / 5/6 | 466 / 6/6 | 463 / 4/6 | 457 / 6/6 | 604 / 6/6 |
| `two_step` (basic) | – / 0/6 | 1658 / 6/6 | – / 0/6 | – / 0/6 | 455 / 3/6 | 456 / 6/6 | 256 / 6/6 |
| `shift_early` (adversarial) | 1943 / 6/6 | 1725 / 6/6 | 2332 / 6/6 | 1898 / 6/6 | 1347 / 6/6 | 1551 / 6/6 | 1142 / 6/6 |
| `save` (basic) | 1561 / 6/6 | 1589 / 6/6 | 1030 / 6/6 | 1106 / 6/6 | 915 / 6/6 | 455 / 6/6 | 256 / 6/6 |
| `correction` (adversarial) | 1593 / 6/6 | 1658 / 6/6 | 1401 / 6/6 | 1352 / 6/6 | 1120 / 6/6 | 453 / 6/6 | – / 0/6 |

Config numbers: **0** = sequential baseline, **2** = +concurrent loops, streamed exec, **4** = +staleness guard, **5** = +restart calls when the UI changes, **6** = +half-size frames, keep-alive, **7** = +screen index (same model, before you speak), **8** = +adaptive endpointing

## Cost / back-pressure counters (sum over all runs)

| configuration | model calls | of which index | wasted speculations | stale aborts | restarts | frames captured | ignored (no meaningful change) | dropped (back-pressure) | rate-limit wait ms |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 0 sequential baseline | 72 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| 2 +concurrent loops, streamed exec | 36 | 0 | 0 | 0 | 0 | 6,424 | 6,376 | 6 | 0 |
| 4 +staleness guard | 60 | 0 | 6 | 6 | 0 | 6,136 | 6,089 | 0 | 0 |
| 5 +restart calls when the UI changes | 60 | 0 | 6 | 0 | 6 | 5,612 | 5,564 | 0 | 0 |
| 6 +half-size frames, keep-alive | 61 | 0 | 6 | 0 | 6 | 5,611 | 5,564 | 0 | 0 |
| 7 +screen index (same model, before you speak) | 54 | 36 | 1 | 0 | 1 | 4,382 | 4,339 | 10 | 0 |
| 8 +adaptive endpointing | 47 | 31 | 0 | 0 | 1 | 3,779 | 3,736 | 11 | 0 |

Total spend for this benchmark: **$0.0527** (463,572 input + 12,765 output tokens).

> Rate-limit waits are taken *before* the timed region starts and are reported here so they can never silently inflate latency.
