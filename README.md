# Skylark

A small computer-use agent that watches the screen and listens at the same time, instead of doing
"screenshot → ask the model → wait → act → repeat". It's my attempt at the Scogo AI challenge: build something in
the spirit of OpenAI's Skydive and measure how much latency you can remove **without changing the model**.

It runs on a Mac, it's all Python, and the model is Gemini (free tier). There's also a built-in fake model so you can
run everything without an API key.

**Watch the ~100 second walkthrough:** [`video/skylark-demo.mp4`](video/skylark-demo.mp4)
(captions are burned in, so it works with the sound off).

## Try it in one command

```bash
git clone https://github.com/sachinG549/skylark.git && cd skylark && ./quickstart.sh
```

That needs a Mac with Python 3.10+ (`brew install python@3.12`). It sets up a virtualenv, installs the packages and
runs a step-by-step demo. No API key and no macOS permissions. About a minute.

## The short version

The agent has four loops running at the same time:

1. **observe**: grabs the screen about 30 times a second and keeps a frame only if something meaningful changed.
   A newer frame replaces an unread older one, so nothing piles up.
2. **listen**: takes partial transcripts as you speak.
3. **infer**: once the transcript has stopped changing for a moment, it starts the model call *before you finish
   talking*. When you do finish, it checks that the guess still matches what you said. If it does, the answer is
   already on its way.
4. **execute**: acts on each command the moment it has fully streamed in, without waiting for the whole reply.

Two extra checks keep it from doing dumb things:

* **Staleness guard**: before a click, look at the pixels around the target. If they changed since the model saw
  them (a button moved, a dialog popped up), drop the click and ask again on a fresh frame.
* **Nothing runs before you finish**: a guess can be thrown away at any point. So "click save, no wait, click
  cancel" never touches Save.

If a target is a named UI element, there's also a shortcut that uses the macOS accessibility tree and skips the model
entirely. I report that separately, because it isn't "the same model" anymore.

## Results

There are two sets of numbers and you should not mix them up.

### Real model (Gemini, free tier)

I ran 48 runs on `gemini-flash-lite-latest` (free tier, the only model I found that was both available and
reasonably quick): 4 setups, 4 tasks, 3 runs each. Same drawn test desktop as below, real screenshots, real model.

| setup | success | first action (median) | p95 | model calls per run |
|---|---:|---:|---:|---:|
| 0 normal sequential loop | 100% | 2164 ms | 4999 ms | 2.2 |
| 2 + concurrent loops, streamed execution | 92% | 3094 ms | 6161 ms | 1.0 |
| 4 + start the call during speech + staleness guard | 100% | 2463 ms | 5823 ms | 1.8 |
| 5 + prefix cache, keep-alive, half-size frames | 100% | 3699 ms | 10421 ms | 1.8 |

Straight answer: **on this free-tier model I did not get a latency win, and nothing here is close to one second.**

* A single call to this model took roughly 1.5 to 6 seconds and was very spiky (one run took 13 s). That is far larger
  than the 450 ms the architecture can hide, so with only 3 runs per cell the differences between rows are mostly noise.
* The speculative start did work as designed: the guess matched the final transcript in 12 of 12 runs in setups 4 and
  5, and the only runs that finished under one second (3 of 24) came from it. The plain sequential loop never did.
  But the speculative setups were also more variable, so the median doesn't show a gain.
* The only failure was one run of setup 2 where the model answered without clicking anything.
* Success is not a useful comparison here. All setups were about equally accurate on these four easy tasks.
* Zero rate-limit waits leaked into the timings, and there were no timeouts or API errors.

**What this means:** the architecture is sound and the pieces work against a real model, but showing a real speed-up needs
a faster, steadier model (or a paid tier) and many more runs. The simulation below shows what happens if the model is
quick. Don't treat it as a measurement of Gemini.

An earlier real-model run (kept in `results/gemini-v1-no-confirmation-banner/`) is also worth a look. My test app
showed only tiny text after a click, so the plain sequential loop kept re-clicking the same button until it timed out
(67% success, 11 wrong clicks). That wasn't the architecture being better. It was a fairness bug in my test app, which
I fixed by adding a clear "Done: ..." banner before running the numbers above. I'm keeping it because it's a real
failure mode of "look again and repeat" loops: if nothing on screen confirms success, they spiral.

Charts and tables: `results/gemini/overview.png`, `results/gemini/summary.md`.

![Real Gemini results](results/gemini/overview.png)

### Simulated model (for checking the design, not for quoting)

No API key is needed for this one. The "model" is a fake with an *assumed* latency profile, so these numbers show
what the pipeline does with a model of that speed. They say nothing about Gemini or anyone else's model. 280 runs,
8 tasks, 5 runs each.

| setup | success | first action (median) | last action (median) | model calls per run |
|---|---:|---:|---:|---:|
| 0 normal sequential loop | 88% | 1263 ms | 1998 ms | 2.8 |
| 1 + batch all actions in one call | 88% | 1416 ms | 1416 ms | 1.0 |
| 2 + concurrent loops, streamed execution | 88% | 1259 ms | 1360 ms | 1.0 |
| 3 + start the model call during speech | 88% | 607 ms | 941 ms | 1.9 |
| 4 + staleness guard | 100% | 642 ms | 985 ms | 2.0 |
| 5 + prefix cache, keep-alive, half-size frames | 100% | 456 ms | 658 ms | 2.0 |
| 6 + accessibility tree, no model call (hybrid) | 100% | 451 ms | 451 ms | 0.0 |

All times are measured from the moment you stop talking. Every row includes a fixed 450 ms wait for the system to
decide you're done, so about 450 ms is the floor.

Things I found, including the ones I didn't expect:

* Running things concurrently doesn't make the *first* action faster (1263 → 1259). It only shortens the last one.
* Batching on its own made the first action slower, because you wait for the whole reply.
* Starting the model call while you're still talking is what actually helps (1259 → 607). It costs extra calls.
* Speed isn't safety. Without the guard, one task failed 5 out of 5 times (the button moved after the screenshot).
* Rung 5 bundles three small tweaks together. In the simulation they're worth whatever I told the simulator
  they're worth, so don't read much into that row.

![Simulated results](results/mock-medium/overview.png)

Where the time goes on one task (grey = waiting to see if you're done talking, blue = model call, green = action):

![Timeline](results/mock-medium/timeline_shift_early.png)

Full tables: `results/mock-medium/summary.md`.

## How to use it

You need a Mac and Python 3.12 (`brew install python@3.12`).

```bash
git clone https://github.com/sachinG549/skylark.git
cd skylark
make setup          # makes a virtualenv and installs the packages
make test           # about 2 minutes
make demo           # prints one run, baseline vs. the full pipeline, step by step
make bench          # the full simulated benchmark, ~4 minutes, writes to results/mock-medium/
```

None of that needs a key or any macOS permission. The benchmark runs against a small fake desktop it draws itself.

### With a real model

1. Make a free key at <https://aistudio.google.com/apikey>.
2. Put it in your shell. Don't paste it into any file.

   ```bash
   export GEMINI_API_KEY=your-key-here
   export SKYLARK_RPM=8                       # your real requests-per-minute limit; the default is 5
   .venv/bin/python -m skylark models         # lists models your key can use, and which one gets picked
   make bench-gemini                          # ~15 min on the free tier, writes to results/gemini/
   ```

Free-tier models and limits change a lot. I tried several models: `gemini-flash-lite-latest` was the only one that
was both available and reasonably quick, so the benchmark uses it. Set `SKYLARK_GEMINI_MODEL` to use another.
Results are saved after every single run, and a daily-quota error stops the run cleanly and still writes a report.

### On your real desktop and with your voice

```bash
.venv/bin/python -m skylark check                 # tells you which permissions are missing
.venv/bin/pip install -r requirements-mic.txt     # on-device speech-to-text (faster-whisper), free
.venv/bin/python -m skylark live --mic            # say "click Safari". Dry run: it only prints and draws a circle.
.venv/bin/python -m skylark live "click the apple menu" --live    # really clicks. Move the mouse to take over.
```

For the live mode, give your terminal app **Screen Recording**, **Accessibility** and **Microphone** access in
System Settings → Privacy & Security. Risky things like a button called "Delete" wait a couple of seconds first.

## What I haven't verified

* Accessibility-tree clicking and `--live` on a real desktop. I didn't have that permission on the machine I built
  it on, so that code path has never been exercised. Voice and screen capture have (voice with computer-generated
  speech, not a real microphone).
* The model only sees a small drawn test app, not real websites. Grounding on a real, messy screen would be worse.
* Steps that need an earlier step to finish first (open a menu, then click an item) aren't handled.
* The 450 ms "are you done talking" wait is simple silence detection. A smarter end-of-turn guess would lower every
  number in the tables.

## Where things are

```
skylark/pipeline/   the sequential baseline, the concurrent agent, parser, guard, tree resolver, the ladder of configs
skylark/providers/  gemini (real) and mock (simulated)
skylark/env/        sim (drawn test desktop) and mac (real screen, accessibility tree, input)
skylark/bench/      tasks, runner, report/charts
skylark/mic.py      streaming speech-to-text
tools/make_video.py rebuilds the walkthrough video from the real results (needs requirements-video.txt)
tests/              pytest suite (includes a fake Gemini server, so no key is needed)
results/            the benchmark output I ran
```
