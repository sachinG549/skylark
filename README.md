# Skylark

A computer-use agent that watches the screen and listens at the same time, instead of doing
"screenshot → ask the model → wait → act → repeat". Built for the Scogo AI challenge: put a Skydive-style agent
on the operating table and measure how much latency you can remove **without changing the model**.

**Result on a real model (Claude Haiku 5.5, 210 runs):** the first action lands a median **456 ms** after you stop
talking, against **1,829 ms** for the traditional loop with the same model. That is **4.0× faster**, **80% of runs
under one second** (0% before) and 100% task success (73% before). The whole real-model benchmark cost $0.05.

What that number assumes: The fast path applies when the screen has settled before you speak (the benchmark gives the user 2 s of looking first) and the command fits Skylark's small local grammar ("click X", "type Y into Z", "… then …"). In that case the model's grounding is done in advance and your words are matched locally. Anything else (a screen that just changed, a free-form request) goes to the model as usual, through the speculative, guarded path.

| | |
|---|---|
| Walkthrough video (~2 min, captions burned in) | [`video/skylark-demo.mp4`](video/skylark-demo.mp4) |
| How it is built and why | [ARCHITECTURE.md](ARCHITECTURE.md) |
| Every number, with raw runs | [BENCHMARKS.md](BENCHMARKS.md) |
| Challenges faced and how I solved them | [docs/Skylark-Challenges-and-Solutions.docx](docs/Skylark-Challenges-and-Solutions.docx) |

![Where the time goes on the real model](results/claude-haiku-5-5/breakdown.png)

## Use it on your Mac: the Skylark app

Skylark is a native macOS menu-bar app (AppKit, not Electron or a web page) built around the same engine the
benchmark measures.

<p align="center"><img src="docs/app-panel.png" width="428" alt="The Skylark orb listening hands-free, with the live transcript click settings then click dark mode in the bubble beside it"></p>

**Install (one command, about 3 minutes the first time):**

```bash
git clone https://github.com/sachinG549/skylark.git && cd skylark && ./install-app.sh
```

It needs a Mac on macOS 13+ (tested on Apple silicon, macOS 26) with Python 3.10+ (`brew install python@3.12`) and the Command Line
Tools (`xcode-select --install`). The script installs the packages and the on-device speech model, builds
`Skylark.app` into `~/Applications`, and opens it. After that, open it like any app: Spotlight → "Skylark".

**First run:** a **Setup** window opens (and reopens from the menu bar icon → Setup whenever something is missing):

1. **Choose a model**: Claude Haiku 5.5 (default, about $0.0002 per command), Claude Sonnet 5.5, Gemini (free
   key), or accessibility-only (no key).
2. **Add your API key**: paste it and press Save. "Get a key ↗" opens the provider's key page. The key is stored
   in your macOS Keychain, never in a file.
3. **Allow access**: one row each for **Screen Recording**, **Accessibility** and **Microphone**, with live
   status (✓ allowed / not allowed yet) and their own button that opens the right System Settings page or asks
   macOS directly. After allowing Screen Recording, press **Quit & Reopen** (macOS applies it on relaunch).
4. **How it should act**: **Dry run (safe)** shows a ring where it would click and touches nothing; **Live**
   really clicks and types.

**Talking to it:** a small blue orb floats at the right edge of the screen.

| You do | It does |
|---|---|
| **Hold** the orb, or hold **⌃Space** | listens for as long as you hold (up to 2 min); runs the moment you let go |
| **Tap** the orb or ⌃Space | hands-free: listens until you pause for 2.5 s, or until you tap again |
| Right-click the orb ▸ **Type a command…** | a text box; Return runs it |
| **Esc** | stops |

While it listens the orb's rings follow your voice; while it thinks they shimmer. Say things like "click Save",
"open Chrome", "type hello into the search field, then click Search".

**What you see:** a bubble appears beside the orb only when there is something to say: what it heard, what it
did, how many milliseconds after you finished, and where the answer came from (the screen map, the model,
accessibility, or instant for "open <app>"). A ring marks exactly where it acts. Drag the orb anywhere;
right-click it for Dry run / Live, Setup and Hide. Moving the mouse or pressing **Esc** stops it, and risky
targets like "Delete" wait 2.5 s first.

The first open may say the app is from an unidentified developer, because it is not signed with an Apple Developer
ID. Right-click → Open once. The log is at `~/Library/Logs/Skylark.log` (menu bar → Open log).

## Try the benchmark demo (no key, no permissions)

```bash
./quickstart.sh
```

It runs a step-by-step demo on a simulated desktop: the same two-step menu task through the traditional loop, the
guarded concurrent pipeline and the full pipeline with the screen index. It takes about a minute.

## How it works, in one paragraph

Five loops run at once. **Observe** captures ~30 fps and keeps a frame only when the screen *meaningfully*
changed. Animated regions are learned and masked, and a newer frame replaces an unread older one, so nothing piles
up. **Index**: whenever the screen settles, the *same model* lists every clickable target on it, so the expensive
grounding happens while you are still looking and talking. **Listen** follows partial transcripts. **Infer**
matches your final words against the index locally, or uses a model call it already started speculatively during
speech. If the screen changes under an in-flight call, that call is restarted on the new frame. **Execute** acts on
each command the moment it is complete, after a 3–5 ms check that the pixels under the target have not changed
since the model saw them. Nothing runs before you finish speaking, so "click save, no wait, click cancel" never
touches Save. Steps whose target is not on screen yet (inside a menu an earlier step opens) are planned on a fresh
frame once the screen has reacted.

Details, and how each of the challenge's four hard questions is answered: [ARCHITECTURE.md](ARCHITECTURE.md).

## Results

Real model, Claude Haiku 5.5, 6 runs × 5 tasks × 7 configurations, interleaved (ms after you stop talking):

| configuration | success | first action p50 | p95 | under 1 s | model calls/run |
|---|---:|---:|---:|---:|---:|
| 0 traditional loop (screenshot → model → act → verify) | 73% | 1,829 | 4,947 | 0% | 2.4 |
| 2 + concurrent loops, streamed execution | 97% | 1,623 | 10,123 | 0% | 1.2 |
| 4 + speculative call during speech + staleness guard | 77% | 1,179 | 15,868 | 27% | 2.0 |
| 6 + restart on UI change, half-size frames, keep-alive | 83% | 1,066 | 1,464 | 40% | 2.0 |
| **7 + screen index (same model, built before you speak)** | **100%** | **456** | 2,893 | **80%** | **1.8** |
| 8 + adaptive endpointing (trade-off, not the default) | 80% | 604 | 1,233 | 63% | 1.6 |

What the numbers say (full discussion in [BENCHMARKS.md](BENCHMARKS.md)):

* **The real wait is time-to-first-token.** 1.1 s median on Haiku and 2.2 s on Gemini's free tier, while a
  command line takes ~30 ms to write. Concurrency and streaming alone barely move a one-step request
  (1,829 → 1,623 ms). Only starting the model's work earlier does.
* **With the index, the model is off the critical path.** At rung 7 the first action is 450 ms of end-of-turn
  wait plus 5 ms of Skylark. With a model that answers instantly, Skylark's own overhead is 1–5 ms.
* **The next lever is the end-of-turn wait, and it has a price.** Rung 8 shortens it to 250 ms when the
  sentence is already a complete command, and that misfires on a 350 ms hesitation ("click save … no wait"). It
  is measured, not shipped as the default.
* **Staying aware costs calls per screen change, not per second.** With nobody talking, a quiet screen or a
  masked 30 fps animation costs 1–2 index calls in 30 s. Sending frames at a model's rate would be ~120 a minute.
* **Where it does not help.** If the UI changes while you are talking, the index is stale and is not used: the
  agent falls back to the guarded model call (~1.1–1.5 s on the real model).

A full 10-rung ladder with latencies replayed from 77 real Gemini calls, the pipeline-overhead run and the
idle-cost experiment are in [BENCHMARKS.md](BENCHMARKS.md).

## Setup

You need a Mac and Python 3.12 (`brew install python@3.12`).

```bash
make setup          # virtualenv + packages
make test           # the test suite, ~4 min, no key, no network
make demo           # one narrated run: traditional loop vs. the pipeline, step by step
make bench          # full 10-rung ladder, latencies replayed from real model calls, ~15 min, no key
```

### Choose a model and add your key

The model is a `vendor:model` string. Keys are read from the environment only; never put one in a file in the
repo.

```bash
# Claude (default model: claude-haiku-5-5, the fastest and cheapest; about $0.0002 per request)
export ANTHROPIC_API_KEY=your-key
.venv/bin/python -m skylark bench --provider anthropic                        # or: make bench-claude
.venv/bin/python -m skylark bench --provider anthropic:claude-sonnet-5-5      # any other Claude model
.venv/bin/python -m skylark models --provider anthropic                       # what your key can use

# Gemini (free key at https://aistudio.google.com/apikey)
export GEMINI_API_KEY=your-key
export SKYLARK_RPM=8                    # your requests-per-minute limit; waits never count as latency
.venv/bin/python -m skylark bench --provider gemini                           # or gemini:<model id>
```

`SKYLARK_ANTHROPIC_MODEL` and `SKYLARK_GEMINI_MODEL` set the default model from the environment. Real-model runs
save each result as it finishes. An exhausted quota, missing credit or a rejected key stops the run cleanly and
still writes a report.

### From the terminal instead of the app

```bash
.venv/bin/python -m skylark check                    # which macOS permissions are missing
.venv/bin/pip install -r requirements-mic.txt        # on-device speech-to-text (faster-whisper), free
.venv/bin/python -m skylark live --mic --provider anthropic        # speak; DRY RUN: prints and draws a circle
.venv/bin/python -m skylark live "click the apple menu" --provider anthropic --live   # really clicks
```

Give your terminal app **Screen Recording**, **Accessibility** and **Microphone** access in System Settings →
Privacy & Security. Live mode tries the accessibility tree first, then the screen index, then the model. Risky
targets like "Delete" wait 2.5 s first, and moving the mouse takes over at any time.

## What I have not verified

* Grounding on real, cluttered apps and websites. The model only saw the test desktop, which is small and clean.
* The app was tested on a real screen in Dry run (typed and voice commands, the ring, the panel, the screen map).
  Live clicking and the accessibility path were exercised much less than the simulator, and the voice path was
  tested with recorded speech, not a live microphone in a noisy room.
* The index helps the first request on a settled screen. After the agent acts, the screen changes and the index
  needs one more call before it can help again.

## Where things are

```
skylark/pipeline/   concurrent agent, perception (change gate + volatile mask), screen index, guard, parser,
                    sequential baseline, the ablation ladder
skylark/providers/  anthropic (official SDK), gemini (SSE), mock + replay (measured latencies)
skylark/env/        sim (deterministic test desktop with menus and scripted UI changes) and mac (real screen)
skylark/bench/      tasks, runner, report + charts, latency profiles, idle-cost experiment
skylark/app/        the Mac app: menu bar, floating panel, click ring, Keychain keys, agent runner
skylark/mic.py      streaming speech-to-text with adaptive noise floor and early decode
tools/              build Skylark.app; rebuild BENCHMARKS.md, the challenges .docx and the video from the committed results
tests/              pytest suite: fake Anthropic and Gemini servers, so no key is needed
results/            raw runs (runs.jsonl), summaries and charts for every benchmark above
```
