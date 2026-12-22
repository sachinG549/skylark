# Skylark

**Talk to your Mac → it sees the screen → it clicks for you.** A low-latency computer-use agent built for the
Scogo AI challenge: same model, far less waiting.

<p align="center"><img src="docs/app-panel.png" width="560" alt="The Skylark orb listening, with the live transcript in the bubble beside it"></p>

| | Traditional loop | **Skylark** |
|---|---:|---:|
| First action after you stop talking (median, real Claude Haiku 5.5) | 1,829 ms | **456 ms** (4× faster) |
| Runs with the first action under 1 second | 0% | **80%** |
| Task success | 73% | **100%** |

> Same model for both. 210 real runs, $0.05 total. Applies when the screen has settled before you speak and the
> command fits the local grammar; anything else goes to the model as usual. Details: [BENCHMARKS.md](BENCHMARKS.md).

**🎬 Demo video:** [Watch the walkthrough on Loom](https://www.loom.com/share/39d7fc46c6724db398dc0b57f8619171)

**Docs:** [🏗 Architecture](ARCHITECTURE.md) · [📊 Benchmarks](BENCHMARKS.md) · [📝 Challenges & solutions (.docx)](docs/Skylark-Challenges-and-Solutions.docx) · [🖥 Simulated demo (.mp4)](video/skylark-demo.mp4)

---

## 🚀 Install (one command)

```bash
git clone https://github.com/sachinG549/skylark.git && cd skylark && ./install-app.sh
```

```mermaid
flowchart LR
    A["./install-app.sh"] --> B["Skylark.app<br/>in ~/Applications"] --> C["Setup window<br/>opens by itself"] --> D["Hold the orb<br/>and talk"]
```

Needs: macOS 13+ · Python 3.10+ (`brew install python@3.12`) · Command Line Tools (`xcode-select --install`)

## ⚙️ First-run setup (once)

```mermaid
flowchart LR
    M["1 · Pick a model<br/>Claude Haiku 5.5"] --> K["2 · Paste API key<br/>checked, kept in Keychain"] --> P["3 · Allow access<br/>Screen · Accessibility · Mic"] --> R["4 · Dry run or Live"] --> S(["Start"])
```

| Step | What to do |
|---|---|
| 🔑 API key | console.anthropic.com → **API Keys → Create Key** → copy the key starting `sk-ant-` → paste → **Save** |
| 🖥 Screen Recording | **Open Settings** → switch Skylark on → **Quit & Reopen** |
| 🖱 Accessibility | **Open Settings** → switch Skylark on |
| 🎙 Microphone | **Allow…** |
| 🛡 Mode | **Dry run** = shows where it would click, touches nothing · **Live** = really clicks and types |

> First open says "unidentified developer"? Right-click Skylark → **Open** (once).

## 🎙 How to use it

| You do | → It does |
|---|---|
| **Hold** the orb (or **⌃Space**) and talk | listens as long as you hold → runs when you let go |
| **Tap** the orb (or ⌃Space) | hands-free → stops after 2.5 s of quiet, or tap again |
| Right-click orb → **Type a command…** | text box → **Return** runs it |
| **Esc** / move the mouse | stops |

**Try saying:** `click Save` · `open Chrome` · `type hello into the search field, then click Search`

| Orb | Means |
|---|---|
| 🔵 gentle waves | ready |
| 🔵 waves follow your voice | listening |
| 🔵 shimmering · `…` | thinking |
| ✔ / ❗ | done / something needs attention (read the bubble) |

---

## 🧠 How it works

```mermaid
flowchart LR
    subgraph Before["while you look and talk"]
        S["Screen 30 fps"] --> G{"meaningful<br/>change?"}
        G -- yes --> I["Screen map<br/>same model, built early"]
        V["Your voice"] --> T["live transcript"]
    end
    T --> C{"turn over"}
    I --> C
    C -- "target on the map" --> X["match locally<br/>~0 ms"]
    C -- "not on the map" --> L["model call<br/>(already started)"]
    X --> Q{"pixels still<br/>the same?"}
    L --> Q
    Q -- yes --> A(["click / type"])
    Q -- no --> L
```

| Challenge question | Skylark's answer |
|---|---|
| 30 FPS in, ~1 call/s out (back-pressure) | keep only *meaningful* frames, newest wins, animated regions masked |
| UI changes while the model is answering | pixel check before every click + restart in-flight calls on change |
| You change your mind mid-sentence | nothing runs until you finish; guesses are thrown away |
| Stay aware without burning credits | ~1 call per *screen change*, not per second (vs ~120/min naive) |

→ Full design: [ARCHITECTURE.md](ARCHITECTURE.md)

## 📊 Where the time goes (real model)

![Where the time goes on the real model](results/claude-haiku-5-5/breakdown.png)

```mermaid
flowchart LR
    subgraph Traditional["Traditional · ~1.8 s"]
        direction LR
        a1["wait for end<br/>450 ms"] --> a2["model<br/>~1,300 ms"] --> a3["act"]
    end
    subgraph Skylark["Skylark · ~0.46 s"]
        direction LR
        b1["wait for end<br/>450 ms"] --> b2["map lookup<br/>~0 ms"] --> b3["check + act<br/>5 ms"]
    end
```

→ All numbers, raw runs and caveats: [BENCHMARKS.md](BENCHMARKS.md)

---

<details>
<summary><b>🧪 Run the benchmark yourself (no key needed)</b></summary>

```bash
./quickstart.sh          # 1-minute narrated demo on a simulated desktop
make test                # test suite, ~4 min
make bench               # full 10-step ladder, latencies replayed from real model calls
export ANTHROPIC_API_KEY=...  && make bench-claude    # real model, ~$0.10
```
</details>

<details>
<summary><b>💻 Use from the terminal / pick another model</b></summary>

```bash
.venv/bin/python -m skylark live "click the apple menu" --provider anthropic          # dry run
.venv/bin/python -m skylark live --mic --provider anthropic:claude-sonnet-5-5 --live  # really clicks
.venv/bin/python -m skylark bench --provider gemini                                   # free Gemini key
```

| Provider string | Model |
|---|---|
| `anthropic` | Claude Haiku 5.5 (default) |
| `anthropic:<model id>` | any Claude model |
| `gemini[:model]` | Gemini (free tier) |
| `replay:<results dir>` | simulated, real latencies |
| `mock[:zero]` | simulated |

Keys come only from the environment (`ANTHROPIC_API_KEY`, `GEMINI_API_KEY`) or the app's Keychain entry.
</details>

<details>
<summary><b>⚠️ Known limits</b></summary>

- Tested on a real screen in dry run plus a clean test desktop; cluttered real apps will be harder.
- Live clicking and a live microphone in a noisy room were tested much less than the simulator.
- The screen map helps the first command on a settled screen; after acting, it rebuilds (one call).
</details>

<details>
<summary><b>📁 Code map</b></summary>

```
skylark/app/        Mac app: orb, bubble, setup window, Keychain, agent runner
skylark/pipeline/   concurrent agent, screen map, perception, guard, baseline, ablation ladder
skylark/providers/  Claude (official SDK), Gemini, replay + mock
skylark/env/        real macOS screen/input + simulated test desktop
skylark/bench/      tasks, runner, reports, latency profiles, idle-cost test
tools/              build Skylark.app, BENCHMARKS.md, .docx and video from the results
tests/              pytest suite (fake API servers, no key needed)
results/            raw runs + charts for every benchmark
```
</details>
