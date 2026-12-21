"""The concurrent agent: perception, hearing, inference and execution run as independent asyncio loops joined
by latest-wins slots and one ordered action queue.

  observe : capture ~30 fps; keep a frame only if it *meaningfully* changed (volatile regions masked); a newer
            frame replaces an unread older one (back-pressure = drop, never queue).
  index   : (rung 7+) when the screen settles, ask the same model for an index of what is on screen, so the
            expensive grounding happens before the user has finished - often before they start - speaking.
  listen  : consume partial transcripts; the transcript is the single source of truth for intent.
  infer   : speculate on a stable partial transcript, commit on the final one; reuse speculation if it still
            matches, else cancel it and start fresh. If the screen changes under an in-flight call, restart it on
            the new frame instead of waiting to find out at click time. Never executes anything uncommitted.
  execute : run commands the moment they are fully streamed; before any model-aimed click, check the pixels
            under the target still match what the model saw (else abort and re-ground). Steps whose target was
            not on screen yet (inside a menu an earlier step opens) are re-planned on a fresh frame once the
            screen has reacted - a closed loop without the sequential baseline's per-step round trip.
"""
from __future__ import annotations

import asyncio
import time

from ..env.base import Frame
from ..nlu import HOLD_WORDS, OPEN_APP, Step, apply_corrections, match_label, parse_steps, words
from ..providers.base import FatalProviderError, image_space
from ..trace import Recorder
from .config import Config
from .guard import STALE_THRESHOLD, stale_score
from .index import ScreenIndex, entries_from_dicts
from .parser import JsonlStream, to_command
from .perception import ChangeDetector, LatestFrame, meaningful_change
from .resolver import TreeResolver
from .types import Command, Session

OWN_ACTION_S = 0.5  # a screen change this soon after our own click is the click's effect, not "the UI moved"


class ConcurrentAgent:
    def __init__(self, env, provider, intent, cfg: Config, rec: Recorder, seed_index: ScreenIndex | None = None):
        """seed_index: an index from an earlier request (a long-running app). It is adopted only if the first
        frame this agent sees has not meaningfully changed since that index was built."""
        self.env, self.provider, self.intent, self.cfg, self.rec = env, provider, intent, cfg, rec
        self.seed_index = seed_index
        self.slot = LatestFrame()
        self.detector = ChangeDetector(cfg.mask_volatile)
        self.text, self.final = "", False
        self.text_event = asyncio.Event()
        self.frame_event = asyncio.Event()   # any kept frame
        self.change_event = asyncio.Event()  # kept frame, consumed by the index loop
        self.q: asyncio.Queue = asyncio.Queue()
        self.sessions: list[Session] = []
        self.final_steps: list[Step] = []
        self.n_exec = 0
        self.exec_busy = False
        self.committed = False
        self.regrounds = self.restarts = self.continuations = 0
        self.continuing = False
        self.spec_calls = 0
        self.index: ScreenIndex | None = None
        self.last_exec_perf: float | None = None
        self.seq_at_exec: int | None = None  # kept-frame count when the last input was posted
        self.await_response: float | None = None
        self.done = asyncio.Event()
        self.resolver = TreeResolver(env)
        self.fatal: Exception | None = None

    # ------------------------------------------------------------------ run
    async def run(self) -> None:
        coros = [self._observe(), self._listen(), self._infer(), self._execute()]
        if self.cfg.index:
            coros.append(self._index_loop())
        loops = [asyncio.create_task(c) for c in coros]
        try:
            await asyncio.wait_for(self.done.wait(), self.cfg.timeout_s)
        except asyncio.TimeoutError:
            self.rec.mark("timeout")
        finally:
            for s in self.sessions:
                if s.task:
                    s.task.cancel()
            for t in loops:
                t.cancel()
            await asyncio.gather(*loops, *[s.task for s in self.sessions if s.task], return_exceptions=True)
            self.rec.inc("frames_dropped_backpressure", self.slot.dropped)
            self.rec.counters["volatile_cells"] = self.detector.volatile_cells
        if self.fatal:
            raise self.fatal

    # -------------------------------------------------------------- perceive
    async def _observe(self) -> None:
        period = 1.0 / self.cfg.fps
        while True:
            t = time.perf_counter()
            f = await asyncio.to_thread(self.env.capture)
            self.rec.inc("frames_captured")
            if self.detector.update(f.small()):
                self.slot.put(f)
                self.rec.inc("frames_kept")
                if self.seed_index is not None:
                    seed, self.seed_index = self.seed_index, None
                    if self.cfg.index and seed.frame.size == f.size and not meaningful_change(seed.frame.small(), f.small()):
                        self.index = ScreenIndex(f, self.slot.seq, seed.entries, 0.0)
                        self.rec.mark("index_ready", seq=self.slot.seq, n=len(seed.entries), ms=0, reused=True)
                self.frame_event.set()
                self.change_event.set()
                if self.await_response is not None:
                    self.rec.mark("app_response", ms=round(self.rec.t() - self.await_response, 1))
                    self.await_response = None
                if self.cfg.restart:
                    self._on_ui_change(f)
            else:
                self.rec.inc("frames_ignored")
            await asyncio.sleep(max(0.0, period - (time.perf_counter() - t)))

    def _frame_ms(self, f: Frame) -> float:
        return f.t * 1000.0 - self.rec.t0

    def _on_ui_change(self, f: Frame) -> None:
        """The screen changed and it was not our own click: any call still thinking about an older frame is
        aiming at a screen that no longer exists. Restart it now rather than discover it at click time."""
        if self.last_exec_perf is not None and f.t - self.last_exec_perf < OWN_ACTION_S:
            return
        for ses in list(self.sessions):
            if (ses.dead or ses.done or ses.frame is None or ses.buf or ses.frame.id >= f.id
                    or self.restarts >= self.cfg.max_restarts):
                continue
            self.restarts += 1
            self.rec.inc("restarts")
            self.rec.mark("restart", session=ses.id)
            ses.dead = True
            if ses.task and not ses.task.done():
                ses.task.cancel()
            new = Session(ses.steps, ses.offset, ses.speculative, frame=f)
            new.committed, new.history = ses.committed, ses.history
            self.sessions[self.sessions.index(ses)] = new
            new.task = asyncio.create_task(self._run_session(new, f, self.text, new.history))

    # ----------------------------------------------------------------- index
    def _index_fresh(self) -> bool:
        return self.index is not None and self.index.seq == self.slot.seq

    async def _index_loop(self) -> None:
        settle = self.cfg.index_settle_ms / 1000
        while True:
            await self.change_event.wait()
            while True:  # debounce: wait for the screen to stop changing
                self.change_event.clear()
                try:
                    await asyncio.wait_for(self.change_event.wait(), settle)
                except asyncio.TimeoutError:
                    break
            if self.committed or self._index_fresh() or self.slot.frame is None:
                continue  # acting on a request, or nothing new to index
            seq, frame = self.slot.seq, self.slot.frame
            build = asyncio.create_task(self._build_index(frame, seq))
            changed = asyncio.create_task(self.change_event.wait())
            try:
                finished, _ = await asyncio.wait({build, changed}, return_when=asyncio.FIRST_COMPLETED)
                if build not in finished:  # the screen moved on: this index would be stale on arrival
                    self.rec.inc("index_cancelled")
            finally:
                for t in (build, changed):
                    t.cancel()
                await asyncio.gather(build, changed, return_exceptions=True)

    async def _build_index(self, frame: Frame, seq: int) -> None:
        t0 = self.rec.mark("index_start", seq=seq)
        self.rec.inc("model_calls")
        self.rec.inc("index_calls")
        try:
            items = await self.provider.index(frame, scale=self.cfg.scale, persistent=self.cfg.persistent)
        except asyncio.CancelledError:
            raise
        except FatalProviderError as e:
            self.fatal = e
            self.done.set()
            return
        except Exception as e:  # noqa: BLE001 - an index is an optimisation; failing it must not stop the agent
            self.rec.mark("index_error", error=repr(e)[:200])
            return
        entries = entries_from_dicts(items, frame, image_space(self.provider, frame, self.cfg.scale))
        ms = self.rec.t() - t0
        if seq == self.slot.seq:
            self.index = ScreenIndex(frame, seq, entries, ms)
            self.rec.mark("index_ready", seq=seq, n=len(entries), ms=round(ms))
        else:
            self.rec.mark("index_stale", seq=seq)

    # ------------------------------------------------------------------ hear
    async def _listen(self) -> None:
        async for ev in self.intent:
            self.text = ev.text
            if ev.final:
                self.final = True
            self.text_event.set()

    # ----------------------------------------------------------------- think
    async def _infer(self) -> None:
        while True:
            await self.text_event.wait()
            self.text_event.clear()
            while not self.final:  # debounce: act only on a transcript that has stopped changing
                try:
                    await asyncio.wait_for(self.text_event.wait(), self.cfg.spec_stable_ms / 1000)
                    self.text_event.clear()
                except asyncio.TimeoutError:
                    break
            if self.final:
                await self._commit()
                return
            if self.cfg.speculate and not self.cfg.tree:
                self._speculate()

    def _plausible(self, st: Step) -> bool:
        if st.kind != "click":
            return False
        if self._index_fresh() and self.index.has(st.target):
            return True
        return self.resolver.plausible(st)

    def _canon(self, steps: list[Step]) -> list[tuple]:
        """Compare steps by the UI element they resolve to, so partial 'click dark' == final 'click dark mode'."""
        labels = [n.label for n in (self.env.tree() or [])]
        if self._index_fresh():
            labels += self.index.labels()
        out = []
        for st in steps:
            if st.kind == "click":
                lab, sc = match_label(st.target, labels)
                out.append(("click", lab if lab and sc >= 0.8 else st.target))
            else:
                out.append(("type", st.text))
        return out

    def _covered(self) -> list[Step]:
        return [s for ses in self.sessions for s in ses.steps]

    def _local_plan(self, steps: list[Step]) -> list[Command]:
        """Commands for the leading steps that need no model call now: accessibility tree (hybrid rung) or the
        screen index the model already built for the current screen."""
        best: list[Command] = []
        if self.cfg.tree:
            best = self.resolver.resolve_prefix(steps)
        if self.cfg.index and self._index_fresh() and len(best) < len(steps):
            idx = self.index.resolve_prefix(steps)
            if len(idx) > len(best):
                best = idx
        for c in best:
            c.t_parsed = self.rec.t()
        return best

    def _speculate(self) -> None:
        ws = words(self.text)
        if not ws or ws[-1] in HOLD_WORDS:  # might be the start of "no wait..."
            return
        steps = parse_steps(self.text)
        cand = steps if (steps and self._plausible(steps[-1])) else steps[:-1]
        if self.cfg.index and cand and self._index_fresh() and len(self.index.resolve_prefix(cand)) == len(cand):
            return  # the index already answers this; a speculative model call would only cost money
        covered = self._covered()
        if self._canon(cand[: len(covered)]) != self._canon(covered):  # user revised something we speculated on
            self._cancel_all(reason="revised")
            covered = []
        new = cand[len(covered):]
        if new and self.spec_calls < self.cfg.spec_max:
            self._start_session(new, len(covered), speculative=True)

    def _adopt_local(self, cmds: list[Command], steps: list[Step], offset: int) -> None:
        ses = Session(steps[: len(cmds)], offset, False)
        ses.buf, ses.done, ses.committed = cmds, True, True
        for c in cmds:
            c.session = ses
        self.sessions = [ses]
        self.rec.mark(f"{cmds[0].via}_resolved", steps=len(cmds))
        for c in cmds:
            self.rec.mark("cmd", session=ses.id, action=c.action, via=c.via)

    def _open_app(self) -> Command | None:
        """"open chrome" -> launch the app directly: an instant command, no model call (real desktop only)."""
        find = getattr(self.env, "find_app", None)
        m = OPEN_APP.match(apply_corrections(self.text).strip(" .")) if find else None
        if not m:
            return None
        path = find(m.group("app"))
        if not path:
            return None
        name = path.rsplit("/", 1)[-1][:-4]
        return Command("open", text=name, target=path, via="instant", t_parsed=self.rec.t())

    async def _commit(self) -> None:
        app = self._open_app()
        if app is not None:
            self.final_steps = [Step("open", app.text)]
            self.rec.mark("commit", steps=1)
            self._cancel_all(reason="instant")
            self._adopt_local([app], self.final_steps, 0)
            self.committed = True
            self._pump()
            return
        self.final_steps = parse_steps(self.text)
        self.rec.mark("commit", steps=len(self.final_steps))
        if not self.final_steps:
            self.committed = True
            if not words(self.text):
                self.done.set()
                return
            # Free-form request the local grammar cannot split into steps ("go back", "make it dark"): hand the
            # raw words to the model on the newest frame, up to max_steps actions, streamed and guarded as usual.
            self._cancel_all(reason="freeform")
            self.rec.mark("freeform")
            self._start_session([Step("free", "")] * self.cfg.max_steps, 0, speculative=False, committed=True)
            return
        local = self._local_plan(self.final_steps)
        covered = self._covered()
        spec_ok = bool(covered) and self._canon(covered) == self._canon(self.final_steps[: len(covered)])
        if local and (len(local) >= len(covered) or not spec_ok):
            self._cancel_all(reason="local")
            self._adopt_local(local, self.final_steps, 0)
            self.committed = True
            self._pump()  # steps the local plan could not place are handled closed-loop after these run
            return
        if spec_ok:
            self.rec.inc("spec_hits")
            self.rec.mark("spec_hit", steps=len(covered))
        else:
            self._cancel_all(reason="mismatch")
            covered = []
        for ses in self.sessions:
            ses.committed = True
        rest = self.final_steps[len(covered):]
        if rest:
            self._start_session(rest, len(covered), speculative=False, committed=True)
        self.committed = True
        self._pump()

    def _start_session(self, steps: list[Step], offset: int, speculative: bool,
                       committed: bool = False, frame: Frame | None = None,
                       history: list[Step] | None = None) -> Session:
        frame = frame or self.slot.take() or self.slot.frame
        ses = Session(steps, offset, speculative, frame=frame)
        ses.committed = committed
        ses.history = history if history is not None else (self._covered() if offset else [])
        if speculative:
            self.spec_calls += 1
        self.sessions.append(ses)
        ses.task = asyncio.create_task(self._run_session(ses, frame, self.text, ses.history))
        return ses

    async def _run_session(self, ses: Session, frame: Frame, text: str, history: list[Step]) -> None:
        self.rec.mark("infer_start", speculative=ses.speculative, session=ses.id,
                      frame_age_ms=round(self.rec.t() - self._frame_ms(frame), 1))
        self.rec.inc("model_calls")
        parser, first = JsonlStream(), False
        space = image_space(self.provider, frame, self.cfg.scale)
        try:
            n_cmds = 0
            stream = self.provider.stream(frame, text, history, single_step=False, scale=self.cfg.scale,
                                          persistent=self.cfg.persistent, limit=len(ses.steps))
            async for chunk in stream:
                if not first:
                    first = True
                    self.rec.mark("first_chunk", session=ses.id)
                for d in parser.feed(chunk):
                    c = to_command(d, frame, self.rec.t(), space)
                    if c and c.action != "done" and n_cmds < len(ses.steps):
                        c.session = ses
                        ses.buf.append(c)
                        n_cmds += 1
                        self.rec.mark("cmd", session=ses.id, action=c.action, via="model")
                        if self.cfg.stream_exec:
                            self._pump()
                if n_cmds >= len(ses.steps):  # this session owns exactly its steps: stop reading, free the call
                    break
            await stream.aclose()
            self.rec.mark("infer_end", session=ses.id)
        except asyncio.CancelledError:
            self.rec.mark("infer_cancel", session=ses.id)
            raise
        except FatalProviderError as e:
            self.fatal = e
            self.done.set()
        except Exception as e:  # provider/network failure must not hang the run
            self.rec.mark("infer_error", session=ses.id, error=repr(e)[:200])
        ses.done = True
        self._pump()

    def _cancel_all(self, reason: str, drain: bool = False) -> None:
        for ses in self.sessions:
            ses.dead = True
            if ses.task and not ses.task.done():
                ses.task.cancel()
            if ses.speculative and reason in ("revised", "mismatch"):
                self.rec.inc("spec_wasted")
        self.sessions = []
        if drain:
            while not self.q.empty():
                self.q.get_nowait()

    # ------------------------------------------------------------------- act
    def _pump(self) -> None:
        """Release commands to the executor strictly in order, only once committed."""
        for ses in self.sessions:
            if ses.dead:
                continue
            if not ses.committed:
                return
            if not self.cfg.stream_exec and not ses.done:
                return
            while ses.released < len(ses.buf):
                self.q.put_nowait(ses.buf[ses.released])
                ses.released += 1
            if not ses.done:
                return
        self._check_done()

    def _check_done(self) -> None:
        if not self.committed or self.exec_busy or not self.q.empty() or self.continuing:
            return
        if all(s.done and s.released >= len(s.buf) for s in self.sessions):
            if self.final_steps and self.n_exec < len(self.final_steps):
                self.continuing = True
                asyncio.get_running_loop().create_task(self._continue())
                return
            self.done.set()

    async def _wait_frame_after(self, seq: int, timeout: float) -> None:
        """Wait (bounded) for a kept frame newer than `seq`. Counted, not timed: the capture thread can render a
        frame while the input is being posted, so a timestamp comparison can reject the very frame that shows
        the effect and then wait for a change that already happened."""
        end = time.perf_counter() + timeout
        while self.slot.seq <= seq:
            left = end - time.perf_counter()
            if left <= 0:
                return
            self.frame_event.clear()
            try:
                await asyncio.wait_for(self.frame_event.wait(), left)
            except asyncio.TimeoutError:
                return

    async def _continue(self) -> None:
        """Some steps were not placed (their target was not on the screen the model saw). Wait for the screen
        to react to what already ran, then plan the rest on a fresh frame."""
        self.continuations += 1
        if self.continuations > self.cfg.max_continuations:
            self.rec.mark("give_up", why="steps never became visible")
            self.done.set()
            return
        self.rec.inc("continuations")
        self.rec.mark("continue", remaining=len(self.final_steps) - self.n_exec)
        if self.seq_at_exec is not None:
            await self._wait_frame_after(self.seq_at_exec, 1.0)
        remaining = self.final_steps[self.n_exec:]
        local = self._local_plan(remaining)
        self.continuing = False
        if local:
            self._adopt_local(local, remaining, self.n_exec)
            self._pump()
            return
        self.sessions = []
        self._start_session(remaining, self.n_exec, speculative=False, committed=True, frame=self.slot.frame,
                            history=self.final_steps[: self.n_exec])

    async def _execute(self) -> None:
        while True:
            cmd = await self.q.get()
            self.exec_busy = True
            try:
                if cmd.session is not None and cmd.session.dead:
                    continue
                if self.env.user_active():
                    self.rec.mark("user_override")
                    self._cancel_all("user", drain=True)
                    self.done.set()
                    continue
                if cmd.action == "click" and cmd.target.lower() in self.cfg.risky and self.cfg.confirm_ms:
                    self.rec.mark("confirm_wait", target=cmd.target)
                    await asyncio.sleep(self.cfg.confirm_ms / 1000)
                if cmd.action == "click" and cmd.via == "tree":
                    if self.rec.t() - cmd.t_parsed > 200:  # resolved a while ago: re-resolve just-in-time
                        fresh = self.resolver.resolve_one(Step("click", cmd.target))
                        if fresh:
                            cmd.x, cmd.y = fresh.x, fresh.y
                elif cmd.action == "click" and self.cfg.guard:
                    t0 = self.rec.t()
                    fresh_frame = await asyncio.to_thread(self.env.capture)
                    score = stale_score(cmd, fresh_frame)
                    self.rec.mark("guard", score=round(score, 1), ms=round(self.rec.t() - t0, 1))
                    if score > STALE_THRESHOLD:
                        await self._reground(fresh_frame)
                        continue
                self.seq_at_exec = self.slot.seq
                res = await asyncio.to_thread(self.env.execute, cmd)
                self.n_exec += 1
                self.last_exec_perf = time.perf_counter()
                self.await_response = self.rec.t()
                self.rec.mark("exec", action=cmd.action, target=cmd.target, hit=res.hit, ok=res.ok, via=cmd.via,
                              ready=round(cmd.t_parsed, 1), session=cmd.session.id if cmd.session else None)
            finally:
                self.exec_busy = False
                self._check_done()

    async def _reground(self, fresh: Frame) -> None:
        self.regrounds += 1
        self.rec.inc("stale_aborts")
        self.rec.mark("stale", n=self.regrounds)
        self._cancel_all("stale", drain=True)
        self.index = None  # the screen moved under it
        remaining = self.final_steps[self.n_exec:]
        if self.regrounds > self.cfg.max_regrounds or not remaining:
            self.rec.mark("give_up")
            self.done.set()
            return
        local = self._local_plan(remaining)
        if local:
            self._adopt_local(local, remaining, self.n_exec)
            self._pump()
            return
        self._start_session(remaining, self.n_exec, speculative=False, committed=True, frame=fresh,
                            history=self.final_steps[: self.n_exec])
