# Benchmarks

**Question:** how much of the latency between "the user stops talking" and "the click happens" can be removed
without changing the model?

**Answer, on a real model (Claude Haiku 5.5, 210 runs, $0.05 of API spend):** the median first action went from
**1,829 ms** with the traditional loop to **456 ms** (95% CI 454–458 ms) with the full pipeline. That is 4.0×
faster with the same model, and **80% of runs land under one second** (0% before). Success rose from 73% to 100%,
and model calls per run fell from 2.4 to 1.8. The remaining ~450 ms is the end-of-turn wait: once it is subtracted,
Skylark adds about **5 ms**.

**Conditions.** The fast path applies when the screen has settled before you speak (the benchmark gives the user 2 s of looking first) and the command fits Skylark's small local grammar ("click X", "type Y into Z", "… then …"). In that case the model's grounding is done in advance and your words are matched locally. Anything else (a screen that just changed, a free-form request) goes to the model as usual, through the speculative, guarded path. Finding 5 shows what happens when the screen has not settled.

How it was measured: everything is timed from the moment the user stops speaking to the moment the input is
posted. Each run starts with the user looking at the screen for 2 s before speaking, the same for every
configuration. Task × configuration pairs are interleaved in a shuffled order every trial, rate-limit waits
happen before the clock starts, and medians carry 95% bootstrap intervals. All of it is derived from timestamped
marks in the raw runs, which are committed.

## Findings

### 1. On a real model, the wait is time-to-first-token, and streaming cannot hide it

Over 304 real Claude Haiku 5.5 calls, time to first token was median **1,108 ms** (range 595 ms to 17.9 s).
Writing a command line took **29 ms**. The earlier Gemini free-tier calls look the same, only slower: median
**2,203 ms** (1.0–9.1 s) vs 32 ms per line. So:

* Concurrent loops with streamed execution alone (rung 2) improve the first action only from 1,829 to
  **1,623 ms**. A one-step request has one line, and there is nothing to overlap.
* Starting the call speculatively during speech (rungs 4–6) hides part of that wait behind the end of the sentence:
  **1,066–1,179 ms**, with 27–40% of runs under a second. But the call still has to *finish* after the user
  speaks, which happens only if they keep talking for longer than the call takes.
* The **screen index** (rung 7) moves the model's work *before* the request. The same model lists every target
  on the settled screen while the user is looking at it, and the final words are matched locally. In 73% of
  successful runs the first action came straight from the index. The "waiting for the model" segment drops to
  **0 ms**, leaving endpoint (450) + dispatch (5).

### 2. Where the remaining time goes

| rung 7 on Claude Haiku | median |
|---|---:|
| end-of-turn wait (fixed 450 ms of silence) | 450 ms |
| waiting for the model after the turn ended | 0 ms |
| dispatch: staleness check (fresh capture + pixel compare) and input | 5 ms |
| **first action** | **456 ms** |

The next big lever is the endpoint itself. Rung 8 shortens it to 250 ms when the transcript is already a
complete command whose target is in the index. It reached 256 ms on single commands, **but ended the turn early in
6 of 30 runs**: every `correction` run, where the user hesitates for 350 ms before "no wait, click cancel", so Save
got clicked. A shorter end-of-turn wait is faster on every request and wrong on every hesitation longer than it.
That is why it is a separate rung and not the default.

### 3. The index is cheaper and, here, more accurate

* **Cost.** Rung 7 makes 1.8 model calls per run against 2.4 for the traditional loop, and costs **$0.00019 per
  request** on Haiku (input is ~1,900 tokens per call with a half-size screenshot). The index is one call per
  settled screen, not one per request, so several requests on the same screen share it.
* **Accuracy (an observation, not a design claim).** Asked directly to click "dark mode", Haiku consistently
  aimed at the wrong control on the full-size screenshot (Submit or Delete; `two_step` succeeded 0/6 at rungs 0, 4
  and 5). When it *listed the whole screen* for the index, it placed the toggle correctly (6/6). Half-size frames
  alone got 3/6. Grounding quality depends on how the question is asked; this was one task on one model.

### 4. The same pattern under a slower, spikier model (replay)

Replaying the 77 measured Gemini free-tier latencies (median 2.2 s, tail to 9 s) through the full 10-rung ladder
(300 runs): the traditional loop's first action is **3,119 ms**, speculation and the guard get it to
**~3,330 ms** (a 2.2 s call is longer than the time the end of a sentence can hide), and the screen index gets it
to **455 ms**, with 57% of all runs under one second. The accessibility-tree hybrid, which makes no model call, sits
at 451 ms. On a slow model, only moving the work before the request makes the difference.

### 5. Where the index does not help (and one weakness I found)

When the UI changes while the user is speaking, or right after (`shift_early`, `late_change`), the index is
stale and is never used. The agent falls back to the guarded, speculative model call. On the real model
`shift_early` stays at **~1.1–1.5 s** on every rung, which is where rung 7's p95 (2.9 s) comes from: the fast
path depends on the screen having settled before the request.

In the replay, `late_change` was **slower** with the index (6.2 s) than without it (1.9 s). Tracing a run showed
why. While the old index still covered the partial sentence, no speculative call was started. After the UI moved,
the speculative call started late, at −162 ms, and drew a 6.4 s sample from the tail. The rebuilt index was ready at
+3.5 s, but the agent does not yet switch to an index that arrives after commit. The fix is to race the two: when
a fresh index places the remaining steps before the model call answers, use it. It is the first item on my list,
and is not in these numbers.

### 6. Safety held on every rung that has the guard

* `correction`: Save was never clicked on any fixed-endpoint rung, real or simulated.
* `shift_early` (the button moves 200 ms after speech): with speculation but no guard, the replay runs click the old
  position. With the guard, the click is dropped and re-aimed. Restarting the in-flight call on the UI change
  (rung 5) shortens that recovery.
* `menu` (Export only exists after File opens) needs the closed loop: the batched plan (rung 1) fails it, and
  every concurrent rung completes it without a model round trip for the first step.

### 7. Tail latency is real

Two Haiku calls took 17–18 s to first token (probably retried by the SDK after an overloaded or slow response;
the cause was not recorded). They are in the data and in the p95 column, not filtered out.

### 8. Staying aware costs calls per *screen change*, not per second

With nobody speaking, a static screen costs one index call and then nothing. A screen with a 30 fps animated
band also costs one call once the band is learned as volatile. Without the volatile mask that screen never
settles, so the agent never gets an index. Sending frames at a model's rate would cost ~120 calls a minute at
2 FPS (table below).

## What is real and what is simulated

* **Real model**: Claude Haiku 5.5 through the official SDK, real screenshots of the test desktop, real API
  latency. The earlier Gemini free-tier runs are kept in `results/gemini-free-tier/`.
* **Replay**: the same pipeline and test desktop, but the model's *answers* come from the scene's ground truth
  while its *latency* is sampled call by call from the 77 measured Gemini calls. It shows how each idea behaves
  under a slower, spikier model. It says nothing about Gemini's grounding accuracy.
* **Zero-latency mock**: the model answers instantly, so what remains is Skylark's own overhead.

## Full results

### Real model: Claude Haiku 5.5

*real model, real API, real screenshots of the test desktop* Raw runs: [`results/claude-haiku-5-5/runs.jsonl`](results/claude-haiku-5-5/runs.jsonl).


210 runs · 5 tasks · 7 configurations · ~6 runs per task/config, interleaved (every trial runs all task/config pairs in shuffled order).

Latencies are **ms from the moment the user stops speaking** to the input being posted. Each run starts with the user looking at the screen for 2 s before speaking (the same for every configuration). Latency percentiles are over successful runs; success rate is over all runs.

#### Ablation ladder (all tasks pooled)

| configuration | success | first action p50 [95% CI] | p95 | < 1 s | last action p50 | model calls/run | wrong clicks/run | $/run |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 0 sequential baseline | 73% | 1829 [1624–1960] | 4947 | 0% | 1893 | 2.4 | 0.27 | 0.00043 |
| 2 +concurrent loops, streamed exec | 97% | 1623 [1563–1701] | 10123 | 0% | 1692 | 1.2 | 0.03 | 0.00021 |
| 4 +staleness guard | 77% | 1179 [880–1642] | 15868 | 27% | 1790 | 2.0 | 0.23 | 0.00033 |
| 5 +restart calls when the UI changes | 80% | 1176 [953–1422] | 4859 | 27% | 1464 | 2.0 | 0.20 | 0.00030 |
| 6 +half-size frames, keep-alive | 83% | 1066 [874–1121] | 1464 | 40% | 1101 | 2.0 | 0.10 | 0.00013 |
| 7 +screen index (same model, before you speak) | 100% | 456 [454–458] | 2893 | 80% | 459 | 1.8 | 0.00 | 0.00019 |
| 8 +adaptive endpointing | 80% | 604 [257–719] | 1233 | 63% | 970 | 1.6 | 0.20 | 0.00017 |

##### Headline (same model)
**7 +screen index (same model, before you speak)** vs **0 sequential baseline**: first action p50 **1829 → 456 ms (4.0× faster)** (95% CI 454–458), p95 4947 → 2893 ms; under 1 s in 0% → 80% of runs; success 73% → 100%; model calls/run 2.4 → 1.8.

##### Trade-off rung
**8 +adaptive endpointing**: first action p50 604 ms, success 80%, turns ended early inside a pause: 6 of 30. A shorter end-of-turn wait is faster on every request and wrong on a hesitation longer than it.

#### Where the time to the first action goes (medians over successful runs, ms)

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

#### Per task — first action p50 (ms) / success

| task | 0 | 2 | 4 | 5 | 6 | 7 | 8 |
|---|---:|---:|---:|---:|---:|---:|---:|
| `menu` (dependent) | 1954 / 4/6 | 1468 / 5/6 | 461 / 5/6 | 466 / 6/6 | 463 / 4/6 | 457 / 6/6 | 604 / 6/6 |
| `two_step` (basic) | – / 0/6 | 1658 / 6/6 | – / 0/6 | – / 0/6 | 455 / 3/6 | 456 / 6/6 | 256 / 6/6 |
| `shift_early` (adversarial) | 1943 / 6/6 | 1725 / 6/6 | 2332 / 6/6 | 1898 / 6/6 | 1347 / 6/6 | 1551 / 6/6 | 1142 / 6/6 |
| `save` (basic) | 1561 / 6/6 | 1589 / 6/6 | 1030 / 6/6 | 1106 / 6/6 | 915 / 6/6 | 455 / 6/6 | 256 / 6/6 |
| `correction` (adversarial) | 1593 / 6/6 | 1658 / 6/6 | 1401 / 6/6 | 1352 / 6/6 | 1120 / 6/6 | 453 / 6/6 | – / 0/6 |

Config numbers: **0** = sequential baseline, **2** = +concurrent loops, streamed exec, **4** = +staleness guard, **5** = +restart calls when the UI changes, **6** = +half-size frames, keep-alive, **7** = +screen index (same model, before you speak), **8** = +adaptive endpointing

#### Cost / back-pressure counters (sum over all runs)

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

![latency by configuration](results/claude-haiku-5-5/overview.png)

![where the time goes](results/claude-haiku-5-5/breakdown.png)

![timeline, UI moves after speech](results/claude-haiku-5-5/timeline_shift_early.png)

![timeline, dependent menu steps](results/claude-haiku-5-5/timeline_menu.png)


### Replay: full ladder with latencies measured on real Gemini calls

*simulated perception, but every model call waits a time-to-first-token sampled from the 77 real Gemini free-tier calls from the earlier real-model run (tail included). Use it to compare designs under a slow, spiky model; it is not a measurement of Gemini's accuracy.* Raw runs: [`results/replay-gemini/runs.jsonl`](results/replay-gemini/runs.jsonl).


300 runs · 10 tasks · 10 configurations · ~3 runs per task/config, interleaved (every trial runs all task/config pairs in shuffled order).

Latencies are **ms from the moment the user stops speaking** to the input being posted. Each run starts with the user looking at the screen for 2 s before speaking (the same for every configuration). Latency percentiles are over successful runs; success rate is over all runs.

#### Ablation ladder (all tasks pooled)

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

##### Headline (same model)
**7 +screen index (same model, before you speak)** vs **0 sequential baseline**: first action p50 **3119 → 455 ms (6.9× faster)** (95% CI 453–1905), p95 6185 → 6225 ms; under 1 s in 0% → 57% of runs; success 90% → 100%; model calls/run 2.7 → 2.6.

##### Trade-off rung
**8 +adaptive endpointing**: first action p50 604 ms, success 93%, turns ended early inside a pause: 2 of 30. A shorter end-of-turn wait is faster on every request and wrong on a hesitation longer than it.

##### Hybrid (reported separately: no model call where the accessibility tree suffices)
**9 hybrid: +accessibility-tree fast path (no model call)**: first action p50 451 ms, p95 452 ms, 0.0 model calls/run. Not a same-model comparison.

#### Where the time to the first action goes (medians over successful runs, ms)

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

#### Per task — first action p50 (ms) / success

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

#### Cost / back-pressure counters (sum over all runs)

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

![latency by configuration](results/replay-gemini/overview.png)

![where the time goes](results/replay-gemini/breakdown.png)

![timeline, UI moves after speech](results/replay-gemini/timeline_shift_early.png)

![timeline, dependent menu steps](results/replay-gemini/timeline_menu.png)


### Pipeline overhead: a model that answers instantly

*what is left when the model takes zero time: Skylark's own cost (endpointing, parsing, guard, input).* Raw runs: [`results/mock-zero/runs.jsonl`](results/mock-zero/runs.jsonl).


500 runs · 10 tasks · 10 configurations · ~5 runs per task/config, interleaved (every trial runs all task/config pairs in shuffled order).

Latencies are **ms from the moment the user stops speaking** to the input being posted. Each run starts with the user looking at the screen for 2 s before speaking (the same for every configuration). Latency percentiles are over successful runs; success rate is over all runs.

#### Ablation ladder (all tasks pooled)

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

##### Headline (same model)
**7 +screen index (same model, before you speak)** vs **0 sequential baseline**: first action p50 **455 → 454 ms (1.0× faster)** (95% CI 453–455), p95 458 → 459 ms; under 1 s in 100% → 100% of runs; success 100% → 100%; model calls/run 2.7 → 1.5.

##### Trade-off rung
**8 +adaptive endpointing**: first action p50 256 ms, success 90%, turns ended early inside a pause: 5 of 50. A shorter end-of-turn wait is faster on every request and wrong on a hesitation longer than it.

##### Hybrid (reported separately: no model call where the accessibility tree suffices)
**9 hybrid: +accessibility-tree fast path (no model call)**: first action p50 451 ms, p95 451 ms, 0.0 model calls/run. Not a same-model comparison.

#### Where the time to the first action goes (medians over successful runs, ms)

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

#### Per task — first action p50 (ms) / success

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

#### Cost / back-pressure counters (sum over all runs)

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

![latency by configuration](results/mock-zero/overview.png)

![where the time goes](results/mock-zero/breakdown.png)

![timeline, UI moves after speech](results/mock-zero/timeline_shift_early.png)

![timeline, dependent menu steps](results/mock-zero/timeline_menu.png)


### Staying aware while nobody talks (inference cost)

`skylark idle`: the full agent (rung 7) watches the test desktop for 30 s with no speech; model latencies replayed from real Gemini calls. Raw: [`results/idle/idle.json`](results/idle/idle.json).

| screen | model calls | per minute | index ready at the end |
|---|---:|---:|---|
| static screen | 1 | 2.0 | yes |
| busy screen (animated band), masked | 2 | 4.0 | yes |
| busy screen (animated band), NOT masked | 0 | 0.0 | no (blind) |
| user working: a real change every 5 s | 6 | 12.0 | yes |
| *naive: send frames at the model's rate (2 FPS)* | – | 120 | – |
| *naive: call again as soon as the last call returns* | – | 27 | – |


### Earlier real-model run on Gemini (kept for comparison)

The earlier real-model run (`gemini-flash-lite-latest`, free tier, 48 runs, a shorter ladder) is in [`results/gemini-free-tier/`](results/gemini-free-tier/summary.md); its measured call latencies are what the replay model samples from. The first simulated ladder (assumed latencies) is in [`results/mock-medium-assumed/`](results/mock-medium-assumed/summary.md).

## Reproduce

```bash
make bench          # replay ladder, no key (~15 min)
make bench-zero     # pipeline overhead
make idle           # cost while silent
export ANTHROPIC_API_KEY=...  && make bench-claude   # real model, ~$0.10
python tools/doc_numbers.py && python tools/render_benchmarks.py   # rebuild this page
```
