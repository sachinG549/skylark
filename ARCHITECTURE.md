# Architecture

Skylark is a voice + screen computer-use agent built to answer one question: **how much latency can you remove
from "say it → it happens on screen" without changing the model?** This document explains how it is built and
why. The measurements are in [BENCHMARKS.md](BENCHMARKS.md).

## 1. The problem with the traditional loop

```
wait for the user to finish → screenshot → send to model → wait for the WHOLE reply → act → screenshot → ...
```

Every arrow is a serial wait. Measured on real models, almost all of the cost of one model call is
**time to first token** (`gemini-flash-lite-latest`, free tier: median 2.2 s, range 1.0–9.1 s over 77 calls; Claude Haiku 5.5:
median 1.1 s over 304 calls). Decoding the command itself takes ~30 ms per line. That single fact drives the whole design:

* Streaming the reply and acting on each line as it completes helps multi-step requests, but **cannot help a
  one-step request** because there is only one line.
* For a single command, latency can only be removed by **starting the model's work earlier**, by **asking it fewer
  times**, or by **not needing it on the critical path at all**.

## 2. The concurrent pipeline

Five loops run at the same time, coupled only through latest-wins slots and one ordered queue
(`skylark/pipeline/concurrent.py`).

```mermaid
flowchart LR
    subgraph perceive
      C[capture ~30 fps] --> D{ChangeDetector<br/>meaningful change?<br/>volatile regions masked}
      D -- no --> X[drop]
      D -- yes --> S[(LatestFrame slot<br/>newest wins)]
    end
    S --> I[index loop<br/>screen settles → same model<br/>lists every target + centre]
    I --> IX[(ScreenIndex)]
    M[mic / scripted speech] --> L[listen<br/>partial transcripts]
    L --> E{endpointer<br/>turn over?}
    L --> SP[infer: speculate<br/>on a stable partial]
    E --> CM[infer: commit]
    IX --> CM
    SP --> CM
    S --> SP
    CM --> Q[(ordered action queue<br/>only committed commands)]
    Q --> G{staleness guard<br/>pixels under target<br/>still the same?}
    G -- yes --> A[execute]
    G -- no --> R[re-ground on the fresh frame]
    A -- screen reacts --> S
    A -. step not visible yet .-> CL[closed loop: wait for the<br/>screen to react, plan the rest]
```

| loop | what it does | code |
|---|---|---|
| observe | captures ~30 fps, keeps a frame only on a *meaningful* change, newest replaces unread (back-pressure by dropping, never queueing) | `concurrent.py:89`, `perception.py:41` |
| index | when the screen settles, asks the same model for an index of every target; a newer change cancels an in-flight build | `concurrent.py:141`, `index.py:36` |
| listen | consumes partial transcripts; the transcript is the single source of truth for intent | `concurrent.py:189` |
| infer | speculates on a stable partial transcript, commits on the final one, reuses speculation only if it still matches | `concurrent.py:197`, `:251`, `:277` |
| execute | runs each command the moment it is complete, behind a staleness guard; closed-loop continuation for steps that were not on screen yet | `concurrent.py:442`, `:419` |

The baseline it is benchmarked against is a faithful traditional loop (`pipeline/sequential.py:14`): wait for
the final transcript, screenshot, wait for the full reply, act, then take a new screenshot to verify, and repeat until the model says
`done`.

## 3. The four hard questions from the challenge

### Q1. "The screen streams at 30 FPS and the model can process 2 FPS. Handle back pressure."

* **Change gating, not rate limiting** (`perception.py:41`). Every capture becomes a 64×40 grey thumbnail.
  A frame only counts if at least 8 cells changed noticeably against the last *kept* frame. A caret or a
  spinner never qualifies, but a moved button, an opened menu or a page load does. On a quiet screen about 1 frame in 100 is kept.
* **Latest-wins slot** (`perception.py:85`). There is no queue anywhere between capture and model. A newer kept
  frame overwrites an unread older one (the `dropped (back-pressure)` counter in the benchmark). The model
  always works from the newest view, so a lag can never build up.
* **Volatile-region mask.** A video, ticker or animated ad changes *some* cell on every frame, so a naive gate
  would treat a busy screen as permanently new. Each frame's change map is dilated by one cell, and a
  neighbourhood that changed in 3 of the last ~60 frames is masked. A real UI change flips its cells once, so it
  never masks itself. The test `test_animated_band_is_learned_and_masked_but_real_changes_still_count` shows a
  moved button still detected inside a 30 fps animation. Getting this right took three attempts; see
  [the challenges doc](docs/Skylark-Challenges-and-Solutions.docx).

### Q2. "What if the UI changes while the model is generating the coordinates for a click?"

Three layers, from cheapest to most expensive:

1. **Staleness guard** (`guard.py:13`). Every command remembers the pixels around its target *in the frame the
   model saw*. Just before clicking, the executor grabs a fresh frame (~3–5 ms) and compares that patch. If it
   changed, the click is dropped and the remaining steps are re-grounded on the fresh frame (`concurrent.py:481`).
   The guard ignores the volatile mask, so clicks inside animated areas are still checked.
2. **Restart in-flight calls** (`concurrent.py:117`). If the observer sees a meaningful change that is *not* the
   effect of our own click, any model call still thinking about an older frame is cancelled and restarted on the
   new frame immediately, instead of the mistake being found at click time a second later.
3. **Stale index is never used.** The screen index is tagged with the frame sequence it was built from. Any
   meaningful change invalidates it, so the agent falls back to the model (task `late_change`).

### Q3. "What if I change my instruction mid-sentence?"

* **Nothing runs before the turn is committed.** Speculative calls run during speech, but their commands sit in
  a session buffer that the pump (`concurrent.py:378`) releases only after commit. "Click save, no wait, click
  cancel" can never touch Save; the `correction` task checks this on every rung.
* **Speculation is compared, not trusted.** At commit, the speculative steps are compared with the final
  transcript *by the UI element they resolve to*, so "click dark" (partial) and "click dark mode" (final) count as the same step. On a
  mismatch, speculation is cancelled and the request is re-planned from the final words.
* **Hold words.** A partial ending in "no", "wait", "actually", "I mean" never starts speculation.
* **The endpoint is the real trade-off.** A shorter end-of-turn wait is faster on every request and wrong on any
  hesitation longer than it. Rung 8 (adaptive endpointing: 250 ms when the transcript is already a complete command
  whose target is in the screen index, 600 ms otherwise) is benchmarked separately for exactly this reason.
  The simulated speech models silence honestly (`intent.py:87`): a pause longer than the endpoint ends the turn
  and the rest of the sentence is lost, as with a real voice-activity detector.

### Q4. "How do you keep the agent continuously aware without burning through inference credits?"

* **Cost follows meaningful screen changes, not the clock.** The only model calls that happen without speech are
  screen-index builds. One build happens when the screen *settles* after a meaningful change (150 ms debounce).
  A newer change cancels a build in progress, so each settled screen costs at most one completed call.
* **Masked animation means no re-trigger.** With the volatile mask a busy screen costs one call. Without it, the
  screen never settles, so the agent is either blind (with debouncing) or pays for a call on every frame
  (without it). Measured in `skylark idle`, see BENCHMARKS.md.
* **No speculation the index can answer.** If the index already places every step of the partial transcript, no
  speculative model call is made.
* **The comparison point.** "Continuous awareness" done naively means sending frames at the model's rate: about
  120 calls a minute at 2 FPS. Skylark's index on a quiet screen costs about 1 call per *change*.

## 4. The idea that moves the most latency: the screen index

The expensive part of grounding ("where is everything on this screen?") does not depend on what the user is
about to say. So the agent does it **while the user is looking at the screen and talking**, with the **same
model**, and resolves the final words against the result locally (`index.py:48`, in microseconds):

```
traditional:  [user speaks][endpoint 450 ms][—— model 1–2 s ——][act]
skylark r7:   [index built while the user looks / talks][user speaks][endpoint 450 ms][act]
```

Requirements and safeguards:

* Intent still comes from the local grammar (`nlu.parse_steps`); the model does the grounding, in advance. A request the
  grammar cannot split into steps is sent to the model as raw text (`concurrent.py:_commit`).

* The index is only used if no meaningful change happened since it was built (`concurrent.py:_index_fresh`).
* Index-based clicks still pass the staleness guard. Their reference pixels come from the frame the index was built on.
* Anything the index cannot place (a target that is not on screen yet, a label it missed) falls back to the model.
  The model call was already started speculatively during speech.
* Model calls are counted honestly: index builds appear in "model calls/run" and in the cost column.

This is not "a different model". The same model does the same perception, earlier. The accessibility-tree path
(rung 9), which uses **no** model, is reported separately as a hybrid.

## 5. Dependent steps: a closed loop without a round trip per step

"Open the File menu, then click Export": Export does not exist until File is open, so no single screenshot can
ground both steps. The traditional loop handles this by re-screenshotting after every step, which costs a full
model round trip each time. A batched plan cannot handle it at all (rung 1 fails `menu`). Skylark asks the
model to emit only actions whose targets are visible and stop. After those run, the executor waits for the screen
to react, **counted by kept-frame sequence, not by timestamps** (`concurrent.py:404`), and plans the rest on the
fresh frame (`concurrent.py:419`), from the tree or index if possible, otherwise from the model.

## 6. Providers and model choice

One `vendor:model` string selects the model; keys are read from the environment only.

| provider string | what it is |
|---|---|
| `anthropic[:model]` | Claude via the official Anthropic SDK, streamed. Default `claude-haiku-5-5`. Coordinates in pixels of the sent image (what Claude models are trained on). |
| `gemini[:model]` | Gemini over HTTPS + SSE. Coordinates on a 0–1000 grid. |
| `replay:<results dir>` | simulated model whose latencies are **sampled from a real run's measured calls** (`skylark profile`) |
| `mock[:zero\|fast\|medium\|slow]` | simulated model; `zero` answers instantly and measures the pipeline's own overhead |

Latency settings for real models: thinking off (or minimal effort where a model requires thinking), a small
`max_tokens`, one persistent connection (`persistent=False` opens a fresh connection per call, which is how rung 6
measures what keep-alive is worth), and a half-size JPEG from rung 6 on.

## 7. How the numbers are made trustworthy

* **Every number comes from a timestamped mark** in `trace.Recorder`. Nothing is estimated. The per-action
  breakdown (endpoint / waiting for the model / dispatch, plus TTFT, decode, frame age and head start) is
  derived from those marks (`bench/run.py:46`).
* **Configurations are interleaved** (`bench/run.py:151`): every trial runs all task × config pairs in a shuffled
  order, so API latency drift over a 20-minute session cannot land on one configuration.
* **Rate-limit waits happen before the clock starts** and are reported in their own column.
* **Medians have 95% bootstrap intervals** (`bench/run.py:217`).
* **Three kinds of numbers, never mixed:** real model (`anthropic`, `gemini`), replay (real latency
  distribution, simulated perception) and mock (assumed latencies, for checking the design only).
* **A deterministic test desktop** (`env/sim.py`) renders real pixels, so real models can be pointed at it.
  It applies scripted UI changes at exact times and records every click for objective scoring.

## 8. The Mac app

`Skylark.app` (`skylark/app/`, built by `tools/build_app.py`) is a native AppKit menu-bar app, written with PyObjC,
around the same `ConcurrentAgent` the benchmark measures.

* **Bundle and permissions.** The bundle's executable is a small native launcher compiled with clang. It is a
  minimal Cocoa app that runs the Python process as its child and forwards macOS's "open again" events to it,
  so macOS attributes Screen Recording, Accessibility and Microphone to "Skylark"
  (Info.plist carries the microphone usage text). Keys live in the login Keychain (`security`), settings in
  `~/.skylark/settings.json`.
* **One request at a time** runs on a worker thread with its own asyncio loop (`app/runner.py`). The recorder's
  marks are forwarded to the UI on the main thread, so the panel shows exactly the events the benchmark measures.
* **Talking: hold or tap.** Holding the orb (or ⌃Space) is push to talk: only the release ends the turn, so
  long requests are never cut off by a pause. A tap is hands-free: the turn ends after 2.5 s of quiet or a
  second tap. The mic's per-chunk level drives the orb's rings. The speech model is loaded at launch.
* **Typing is treated like speech.** Every edit of the command field is a partial transcript (`TypedIntent`), so
  speculation and the screen index start while you type. Return is an explicit end of turn and needs no silence
  wait.
* **The screen map carries over between requests** when the first frame of the new request has not meaningfully
  changed, so a second command on the same screen needs no new index call.
* **Our own windows never reach the model.** The panel and the click ring are blanked out of every captured frame
  (`MacEnv(mask=…)`), so the model never sees them and they never count as a screen change.

## 9. Code map

```
skylark/pipeline/concurrent.py  the agent: observe / index / listen / infer / execute loops
skylark/pipeline/perception.py  change detection, volatile mask, latest-wins slot
skylark/pipeline/index.py       screen index (model-built target map) and local resolution
skylark/pipeline/guard.py       staleness guard
skylark/pipeline/parser.py      incremental JSON-lines parser (acts on each command as soon as it closes)
skylark/pipeline/sequential.py  the traditional baseline
skylark/pipeline/config.py      the ablation ladder (one idea per rung)
skylark/pipeline/resolver.py    accessibility-tree resolver (hybrid rung, live mode)
skylark/intent.py               scripted speech, fixed + adaptive endpointers
skylark/mic.py                  on-device streaming STT (faster-whisper), adaptive noise floor, early decode
skylark/providers/              anthropic (SDK), gemini (SSE), mock + replay, shared prompts and rate limiter
skylark/env/sim.py              deterministic test desktop with menus and scripted UI changes
skylark/app/                    the Mac app: menu bar, panel, click ring, Keychain, agent runner
skylark/env/mac.py              real macOS: mss capture, AX tree, Quartz input (dry-run by default)
skylark/bench/                  tasks, runner, report + charts, latency profiles, idle-cost experiment
```

## 10. Known limits

* The simulated desktop is small and clean. Grounding on real, cluttered apps and websites will be worse, and the
  index will miss some targets (which costs a fallback model call, not a wrong click).
* `--live` clicking and accessibility-tree clicking on a real desktop were exercised much less than the simulator.
  The real voice path was tested with recorded speech (`tests/audio`), not a live microphone in a noisy room.
* The index helps the *first* request on a screen. After the agent acts, the screen changes and the index has to
  be rebuilt before it can help again (that build is one model call).
* Adaptive endpointing (rung 8) trades correctness on hesitations for speed. It is not the default.
* An index rebuilt *after* the request was committed is not used yet. When the UI changes during speech, the agent
  waits for the speculative model call even if a fresh index arrives first (BENCHMARKS.md, finding 5). Racing the
  two is the next change.
