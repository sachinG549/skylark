// Builds docs/Skylark-Challenges-and-Solutions.docx from docs/numbers.json (tools/doc_numbers.py), so every
// number in the document comes from the committed benchmark results.
//   python tools/doc_numbers.py && (cd tools && npm install docx@9) && node tools/make_challenges_doc.js
const fs = require("fs");
const path = require("path");
const {
  Document, Packer, Paragraph, TextRun, HeadingLevel, AlignmentType, Table, TableRow, TableCell, WidthType,
  ShadingType, BorderStyle, LevelFormat, Footer, PageNumber,
} = require("docx");

const ROOT = path.resolve(__dirname, "..");
const N = JSON.parse(fs.readFileSync(path.join(ROOT, "docs/numbers.json"), "utf8"));
const ms = (x) => (x == null ? "–" : `${Math.round(x).toLocaleString("en-US")} ms`);
const pc = (x) => (x == null ? "–" : `${Math.round(x * 100)}%`);
const C = N.claude || {}, R = N.replay || {}, Z = N.zero || {}, G = N.gemfree || {};
const r = (set, k) => set[String(k)] || {};

const FONT = "Calibri";
const ACCENT = "1F4E79";
const p = (text, opts = {}) => new Paragraph({ spacing: { after: 120, line: 276 }, ...opts,
  children: (Array.isArray(text) ? text : [text]).map((t) => (typeof t === "string" ? new TextRun(t) : t)) });
const b = (t) => new TextRun({ text: t, bold: true });
const i = (t) => new TextRun({ text: t, italics: true });
const code = (t) => new TextRun({ text: t, font: "Consolas", size: 20 });
const bullet = (parts) => new Paragraph({ numbering: { reference: "bullets", level: 0 }, spacing: { after: 80, line: 276 },
  children: (Array.isArray(parts) ? parts : [parts]).map((t) => (typeof t === "string" ? new TextRun(t) : t)) });
const h1 = (t) => new Paragraph({ heading: HeadingLevel.HEADING_1, children: [new TextRun(t)] });
const h2 = (t) => new Paragraph({ heading: HeadingLevel.HEADING_2, children: [new TextRun(t)] });
const label = (t) => new TextRun({ text: t + "  ", bold: true, color: ACCENT });

function challenge(n, title, { problem, tried, solution, evidence }) {
  const out = [h2(`${n}. ${title}`)];
  out.push(p([label("Problem."), ...[].concat(problem)]));
  if (tried) out.push(p([label("What I tried first."), ...[].concat(tried)]));
  out.push(p([label("Solution."), ...[].concat(solution)]));
  if (evidence) out.push(p([label("Evidence."), ...[].concat(evidence)]));
  return out;
}

const border = { style: BorderStyle.SINGLE, size: 4, color: "BFBFBF" };
const borders = { top: border, bottom: border, left: border, right: border };
function table(headers, rows, widths) {
  const total = widths.reduce((a, c) => a + c, 0);
  const cell = (text, w, head) => new TableCell({
    borders, width: { size: w, type: WidthType.DXA },
    shading: head ? { fill: "DCE6F1", type: ShadingType.CLEAR, color: "auto" } : undefined,
    margins: { top: 60, bottom: 60, left: 100, right: 100 },
    children: [new Paragraph({ alignment: head ? AlignmentType.LEFT : AlignmentType.LEFT,
      children: [new TextRun({ text: String(text), bold: !!head, size: 19 })] })],
  });
  return new Table({
    width: { size: total, type: WidthType.DXA }, columnWidths: widths,
    rows: [new TableRow({ tableHeader: true, children: headers.map((h, k) => cell(h, widths[k], true)) }),
      ...rows.map((row) => new TableRow({ children: row.map((t, k) => cell(t, widths[k], false)) }))],
  });
}

const ladderRows = [0, 2, 4, 5, 6, 7, 8].filter((k) => r(C, k).runs).map((k) => [
  ["0 sequential baseline", "", "2 concurrent loops, streamed exec", "", "4 + speculation + staleness guard",
    "5 + restart on UI change", "6 + half-size frames, keep-alive", "7 + screen index", "8 + adaptive endpointing"][k],
  pc(r(C, k).success_rate), ms(r(C, k).first_p50), ms(r(C, k).first_p95), pc(r(C, k).under_1s),
  (r(C, k).model_calls_mean || 0).toFixed(1)]);

const gt = N.gem_ttft || {}, ct = N.claude_ttft || {};
const idle = (N.idle && N.idle.rows) || [];
const idleRow = (name) => idle.find((x) => x.scenario.startsWith(name)) || {};

const children = [
  new Paragraph({ heading: HeadingLevel.TITLE, children: [new TextRun("Skylark: Challenges Faced and Solutions")] }),
  p([i("Scogo AI internship challenge: a computer-use agent that sees the screen, hears the user and acts in under " +
    "a second. Companion to ARCHITECTURE.md and BENCHMARKS.md in the repository " +
    "(github.com/sachinG549/skylark).")]),
  p([b("Summary. "), `My first design had a sound concurrent architecture but showed no speed-up on a real ` +
    `model. Profiling explained why: on the real model almost all of a call is time-to-first-token (median ` +
    `${ms(gt.p50)} on Gemini's free tier), while writing the command takes about ${ms(gt.line_p50)}. The final design ` +
    `moves the model's grounding work before the end of speech (a screen index built by the same model), ` +
    `restarts calls when the screen changes under them, handles dependent steps in a closed loop, and fixes ` +
    `several measurement problems. On Claude Haiku 5.5 the first action now lands a median ` +
    `${ms(r(C, 7).first_p50)} after the user stops talking (the traditional loop: ${ms(r(C, 0).first_p50)}), ` +
    `with the same model. This holds when the screen has settled before the request and the command fits ` +
    `Skylark's local grammar; other requests go to the model as usual.`]),

  h1("Results at a glance (real model)"),
  p(`Claude Haiku 5.5, ${N.claude_runs || "–"} runs, tasks interleaved and shuffled, total API spend ` +
    `$${(N.claude_cost || 0).toFixed(3)}. Latency is measured from the end of speech to the input being posted. ` +
    `"< 1 s" is the share of all runs whose first action landed within one second.`),
  table(["configuration", "success", "first action p50", "p95", "< 1 s", "calls/run"], ladderRows,
    [3500, 1000, 1500, 1200, 900, 1000]),
  p(""),

  h1("Challenges"),
  ...challenge(1, "The real model was slower than the time the architecture could hide", {
    problem: `My first design started the model call during speech and executed commands as they streamed. In simulation ` +
      `that looked like a 2.8× win, but on real Gemini (free tier) the full pipeline was not faster than the plain ` +
      `loop. Its median was even higher, within noise. That result was disappointing, but it was the honest one.`,
    tried: `More runs and smaller screenshots. Neither changed the picture, because the cause was elsewhere.`,
    solution: [`I measured where each millisecond goes. Every run is now broken down into endpoint wait, waiting ` +
      `for the model, and dispatch, plus each call's time-to-first-token, decode time, frame age and head start. ` +
      `Over ${gt.n || "–"} real calls, time-to-first-token was ${ms(gt.min)}–${ms(gt.max)} (median ${ms(gt.p50)}), ` +
      `and a command line took ~${ms(gt.line_p50)} to decode. Streaming cannot hide one long wait, so I moved ` +
      `the work earlier. `, b("The screen index"), `: whenever the screen settles, the same model lists every ` +
      `target on it with its centre. When the user finishes speaking, their words are matched against that list ` +
      `locally, and the click goes out after the usual staleness check. When the index is missing, out of date ` +
      `or does not contain the target, the agent falls back to the speculative model call.`],
    evidence: `Claude Haiku 5.5, first action p50: traditional loop ${ms(r(C, 0).first_p50)}, best rung without ` +
      `the index ${ms(r(C, 6).first_p50)}, with the index ${ms(r(C, 7).first_p50)}. Share of runs under one ` +
      `second: ${pc(r(C, 0).under_1s)} → ${pc(r(C, 7).under_1s)}.`,
  }),
  ...challenge(2, "Making the benchmark trustworthy", {
    problem: `Reviewing my first benchmark I found three ways the numbers could mislead. (a) Configurations ran in blocks, so API ` +
      `latency drift over a 20-minute session landed on whichever configuration happened to run then. (b) One rung ` +
      `was labelled "prefix cache, keep-alive", but the Gemini adapter ignored both flags; only the screenshot ` +
      `size changed. (c) Medians from three runs per cell were reported without any sense of their uncertainty.`,
    solution: [`Every trial now runs all task × configuration pairs in a shuffled order. The keep-alive flag is ` +
      `real (a fresh connection per call when it is off) and the rung is renamed honestly; prompt caching is not ` +
      `claimed, because these prompts are shorter than the minimum cacheable size. Medians carry 95% bootstrap ` +
      `intervals. Rate-limit waits happen before the clock starts and are reported in their own column. ` +
      `Simulated numbers are now `, b("replayed from measured latencies"), ` (every call draws a real ` +
      `time-to-first-token from the recorded distribution, tail included) instead of an assumed profile. A ` +
      `zero-latency model measures the pipeline's own overhead.`],
  }),
  ...challenge(3, "Back-pressure on a busy screen (30 FPS in, ~1 call/s out)", {
    problem: `Change-gating frames works on a quiet screen, but a video or animated banner changes some pixels on ` +
      `every frame. The agent would either re-run the model constantly or never see a "settled" screen.`,
    tried: [`Two masks that failed. `, b("Per-cell frequency"), ` (mask cells that change often) did not work: ` +
      `in an animated band each cell changes only when an edge crosses it, so no cell was frequent but some cell ` +
      `changed every frame. `, b("Spatial pooling"), ` of change counts masked the animation, but it also masked ` +
      `real changes: a moved button changes ~40 neighbouring cells in one frame, so its own appearance crossed ` +
      `the threshold.`],
    solution: `Volatility is a property of a region over time. Each frame's change map is dilated by one cell, ` +
      `and a neighbourhood that changed in at least 3 of the last ~60 frames is masked. The mask is computed from ` +
      `history before the current frame, so a real change never masks itself. The staleness guard ignores the ` +
      `mask, so clicks inside animated regions are still checked.`,
    evidence: `With nobody speaking, a static screen and a masked busy screen cost ` +
      `${idleRow("static").calls ?? "–"} and ${idleRow("busy screen (animated band), masked").calls ?? "–"} model ` +
      `call(s) in ${N.idle ? N.idle.seconds : "–"} s. Without the mask the busy screen never settles and no index ` +
      `is ever built. Sending frames at the model's rate would cost about 120 calls a minute at 2 FPS.`,
  }),
  ...challenge(4, "The UI changes while the model is still generating coordinates", {
    problem: `By the time a model answers (1–2 s), the button it aimed at may have moved.`,
    solution: [b("Three layers. "), `A staleness guard compares the pixels around the target in a fresh frame ` +
      `(~3–5 ms) with the frame the model saw, and re-grounds if they differ. In-flight calls are `, b("restarted"),
      ` as soon as the observer sees a meaningful change that is not the effect of our own click, so the mistake ` +
      `is not discovered a second later at click time. A screen index built before the change is never used.`],
    evidence: `On the adversarial "button moves 200 ms after speech" task, speculation without the guard clicks the ` +
      `old position every time; with the guard it recovers. With a fast model the restart shortens the recovery ` +
      `(see BENCHMARKS.md, task shift_early).`,
  }),
  ...challenge(5, "Mid-sentence corrections and the end-of-turn wait", {
    problem: [`"Click save, no wait, click cancel" must never click Save. While re-checking this I found that the first ` +
      `benchmark was inconsistent: the correction task paused 650 ms inside the sentence, but every configuration ` +
      `used a 450 ms end-of-turn wait, so a real voice-activity detector would have ended the turn in that pause.`],
    solution: `The simulated speech now models silence explicitly: if a pause is longer than the endpoint, the turn ` +
      `ends there and the rest of the sentence is lost. The hesitation in the task is 350 ms. Nothing executes ` +
      `before commit, partial transcripts ending in "no", "wait" or "actually" never start speculation, and ` +
      `speculation is compared with the final words by the UI element they resolve to. Adaptive endpointing ` +
      `(250 ms when the transcript is a complete command whose target is on screen) is benchmarked as a separate ` +
      `rung because it trades correctness for speed.`,
    evidence: `Adaptive endpointing cut the first-action median to ${ms(r(C, 8).first_p50)}, but it ended the turn ` +
      `early in ${r(C, 8).endpoint_cuts ?? "–"} of ${r(C, 8).runs ?? "–"} runs, clicking Save in the correction ` +
      `task. It is therefore not the default.`,
  }),
  ...challenge(6, "Steps that depend on an earlier step (menus)", {
    problem: `"Open the File menu, then click Export": Export does not exist until File is open, so no single ` +
      `screenshot can ground both steps. A batched plan fails, and the traditional loop pays a full round trip ` +
      `per step.`,
    solution: [`The model is asked to emit only actions whose targets are visible and stop. After those run, the ` +
      `executor waits for the screen to react and plans the rest on a fresh frame. This waiting had a subtle ` +
      `race: the capture thread can render a frame `, i("while"), ` the click is being posted, so that frame showed ` +
      `the effect but had an earlier timestamp, and the agent then waited a full second for a change that had ` +
      `already happened. The fix is to count kept frames instead of comparing timestamps.`],
  }),
  ...challenge(7, "Coordinate conventions differ between models", {
    problem: `The first real Claude runs missed their targets (Save hit nothing; File hit Submit), although the ` +
      `pipeline itself worked.`,
    solution: `Gemini is used to a 0–1000 normalised grid; Claude models point in the pixels of the image they ` +
      `are shown. The prompt and parser now take the coordinate space from the provider (pixels of the exact ` +
      `image sent, e.g. 640×400 at half size), and the index uses the same conversion.`,
  }),
  ...challenge(8, "Cost control and API keys", {
    problem: `A benchmark with hundreds of real calls must not run up a bill, and keys must never end up in the ` +
      `repository.`,
    solution: `The default model is Claude Haiku 5.5 (the cheapest current Claude model). Spend is tracked per ` +
      `run from the stream's usage events, so calls the agent cancels part-way are still counted. Keys are read ` +
      `only from environment variables, and the model is chosen with a flag (--provider anthropic:<model>).`,
    evidence: `The whole real-model benchmark cost $${(N.claude_cost || 0).toFixed(3)}.`,
  }),
  ...challenge(9, "A fair test bed", {
    problem: `In my first real-model run the test app showed only tiny text after a click, so the plain loop ` +
      `kept re-clicking the same button. That was a flaw in my test app, not an advantage of the pipeline.`,
    solution: `The simulated desktop shows a clear "Done: …" banner, renders real pixels a real model can read, ` +
      `applies scripted UI changes at exact times, and scores every click objectively. The flawed run is kept in ` +
      `the repository with a note, because it shows a real failure mode of look-and-repeat loops.`,
  }),
  ...challenge(10, "Speech-to-text latency on a laptop CPU", {
    problem: `Whisper is not a streaming model. Partials come from re-decoding the growing buffer, and the final ` +
      `decode after the end of speech added another pass to every request.`,
    solution: `An adaptive noise floor replaces the fixed energy threshold; the audio is decoded as soon as the ` +
      `speaker pauses; and when nothing voiced arrived after that decode, it is reused as the final transcript ` +
      `instead of decoding again.`,
  }),

  ...challenge(11, "Turning the pipeline into a real Mac app", {
    problem: `A command-line tool is not something people can try. A real app raised its own problems: macOS gives ` +
      `permissions to whichever program asks, so a script would ask as "Terminal" or "Python". The app's own ` +
      `panel would appear in the screenshots the model sees. Typed commands would wait for a silence endpoint ` +
      `they do not need. And code signing failed inside an iCloud-synced folder.`,
    solution: [`A native menu-bar app (AppKit through PyObjC) with a small clang-compiled launcher that starts the ` +
      `agent as its child, so macOS asks for permissions as "Skylark". The panel and the click ring are blanked out ` +
      `of every captured frame before the model or the change detector sees it. Every edit of the command field is ` +
      `a partial transcript, so the screen map and speculation start while you type, and Return ends the turn at ` +
      `once. The bundle is built and signed in a temporary folder. Keys go to the macOS Keychain. The screen map is `,
      `reused between commands when the screen has not changed.`],
    evidence: `On a real screen in Dry run, a typed "click code review" resolved from the screen map and placed its ` +
      `ring on the right tab 42 ms after Return, with one model call, $0.0001.`,
  }),

  h1("What I would do next"),
  bullet(`Race a freshly rebuilt index against an in-flight model call after commit. In the replay, a UI ` +
    `change during speech made the index rung slower than the plain pipeline on that task (BENCHMARKS.md, finding 5).`),
  bullet(`Measure grounding accuracy on real applications and websites, not only the test desktop, and let the ` +
    `index fall back per element rather than per request.`),
  bullet(`Rebuild the index incrementally (only the changed region) so the second command on a screen is as ` +
    `fast as the first.`),
  bullet(`Learn the end-of-turn decision from the transcript and prosody, instead of a fixed or rule-based wait.`),
  bullet(`Run the live desktop path (accessibility tree, real input) through the same benchmark harness.`),
];

const doc = new Document({
  creator: "Sachin", title: "Skylark: Challenges Faced and Solutions",
  styles: {
    default: { document: { run: { font: FONT, size: 22 } } },
    paragraphStyles: [
      { id: "Title", name: "Title", basedOn: "Normal", next: "Normal",
        run: { font: FONT, size: 40, bold: true, color: ACCENT }, paragraph: { spacing: { before: 0, after: 160 }, keepNext: true } },
      { id: "Heading1", name: "Heading 1", basedOn: "Normal", next: "Normal", quickFormat: true,
        run: { font: FONT, size: 30, bold: true, color: ACCENT }, paragraph: { spacing: { before: 320, after: 120 }, keepNext: true, outlineLevel: 0 } },
      { id: "Heading2", name: "Heading 2", basedOn: "Normal", next: "Normal", quickFormat: true,
        run: { font: FONT, size: 25, bold: true, color: "262626" }, paragraph: { spacing: { before: 240, after: 80 }, keepNext: true, outlineLevel: 1 } },
    ],
  },
  numbering: { config: [{ reference: "bullets", levels: [{ level: 0, format: LevelFormat.BULLET, text: "•",
    alignment: AlignmentType.LEFT, style: { paragraph: { indent: { left: 540, hanging: 270 } } } }] }] },
  sections: [{
    properties: { page: { size: { width: 11906, height: 16838 }, margin: { top: 1300, bottom: 1300, left: 1300, right: 1300 } } },
    footers: { default: new Footer({ children: [new Paragraph({ alignment: AlignmentType.CENTER,
      children: [new TextRun({ text: "Skylark · challenges and solutions · page ", size: 16, color: "808080" }),
        new TextRun({ children: [PageNumber.CURRENT], size: 16, color: "808080" })] })] }) },
    children,
  }],
});

Packer.toBuffer(doc).then((buf) => {
  const out = path.join(ROOT, "docs/Skylark-Challenges-and-Solutions.docx");
  fs.writeFileSync(out, buf);
  console.log("wrote", out);
});
