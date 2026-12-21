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
