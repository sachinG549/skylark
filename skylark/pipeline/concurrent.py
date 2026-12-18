"""The concurrent agent: perception, hearing, inference and execution run as four independent
asyncio loops joined by latest-wins slots and an ordered action queue.

  observe : capture ~30fps, keep a frame only if it *meaningfully* changed; newest replaces unread
            older ones (back-pressure = drop, never queue).
  listen  : consume partial transcripts; the transcript is the single source of truth for intent.
  infer   : speculate on a stable partial transcript, commit on the final one; reuse speculation if
            it still matches, else cancel it and start fresh. Never executes anything uncommitted.
  execute : run commands the moment they are fully streamed; before any model-aimed click, check the
            pixels under the cursor still match what the model saw (else abort and re-ground).
"""
from __future__ import annotations

import asyncio
import time

import numpy as np

from ..env.base import Frame
from ..nlu import Step, match_label, parse_steps, words
from ..trace import Recorder
from ..providers.base import QuotaExhausted
from .config import Config
from .guard import STALE_THRESHOLD, stale_score
from .parser import JsonlStream, to_command
from .resolver import TreeResolver
from .types import Session

CELL_THR, CELL_COUNT = 25.0, 8
HOLD_WORDS = {"no", "wait", "scratch", "that", "sorry", "actually", "i", "mean", "never", "mind", "uh", "um"}


def meaningful_change(prev: np.ndarray | None, cur: np.ndarray) -> bool:
    """Count thumbnail cells that changed a lot. A spinner flips a few cells; a moved button, an
    opened dialog or a page load flips dozens."""
    if prev is None:
        return True
    return int((np.abs(cur - prev) > CELL_THR).sum()) >= CELL_COUNT


class LatestFrame:
    def __init__(self) -> None:
        self.frame: Frame | None = None
        self.unread = False
        self.dropped = 0

    def put(self, f: Frame) -> None:
        if self.unread:
            self.dropped += 1
        self.frame, self.unread = f, True

    def take(self) -> Frame | None:
        self.unread = False
        return self.frame


class ConcurrentAgent:
    def __init__(self, env, provider, intent, cfg: Config, rec: Recorder):
        self.env, self.provider, self.intent, self.cfg, self.rec = env, provider, intent, cfg, rec
        self.slot = LatestFrame()
        self.text, self.final = "", False
        self.text_event = asyncio.Event()
        self.q: asyncio.Queue = asyncio.Queue()
        self.sessions: list[Session] = []
        self.final_steps: list[Step] = []
        self.n_exec = 0
        self.exec_busy = False
        self.committed = False
        self.regrounds = 0
        self.spec_calls = 0
        self.done = asyncio.Event()
        self.resolver = TreeResolver(env)
        self.fatal: Exception | None = None

    # ------------------------------------------------------------------ run
    async def run(self) -> None:
        loops = [asyncio.create_task(c) for c in (self._observe(), self._listen(), self._infer(), self._execute())]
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
        if self.fatal:
            raise self.fatal

    # -------------------------------------------------------------- perceive
    async def _observe(self) -> None:
        prev, period = None, 1.0 / self.cfg.fps
        while True:
            t = time.perf_counter()
            f = await asyncio.to_thread(self.env.capture)
            self.rec.inc("frames_captured")
            small = f.small()
            if meaningful_change(prev, small):
                prev = small
                self.slot.put(f)
                self.rec.inc("frames_kept")
            else:
                self.rec.inc("frames_ignored")
            await asyncio.sleep(max(0.0, period - (time.perf_counter() - t)))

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
        return st.kind == "click" and self.resolver.plausible(st)

    def _canon(self, steps: list[Step]) -> list[tuple]:
        """Compare steps by the UI element they resolve to, so partial 'click dark' == final 'click dark mode'."""
        nodes = self.env.tree() or []
        out = []
        for st in steps:
            if st.kind == "click":
                lab, sc = match_label(st.target, [n.label for n in nodes])
                out.append(("click", lab if lab and sc >= 0.8 else st.target))
            else:
                out.append(("type", st.text))
        return out

    def _covered(self) -> list[Step]:
        return [s for ses in self.sessions for s in ses.steps]

    def _speculate(self) -> None:
        ws = words(self.text)
        if not ws or ws[-1] in HOLD_WORDS:  # might be the start of "no wait..."
            return
        steps = parse_steps(self.text)
        cand = steps if (steps and self._plausible(steps[-1])) else steps[:-1]
        covered = self._covered()
        if self._canon(cand[: len(covered)]) != self._canon(covered):  # user revised something we speculated on
            self._cancel_all(reason="revised")
            covered = []
        new = cand[len(covered):]
        if new and self.spec_calls < self.cfg.spec_max:
            self._start_session(new, len(covered), speculative=True)

    async def _commit(self) -> None:
        self.final_steps = parse_steps(self.text)
        self.rec.mark("commit", steps=len(self.final_steps))
        if not self.final_steps:
            self.committed = True
            self.done.set()
            return
        if self.cfg.tree:
            cmds = self.resolver.resolve(self.final_steps)
            if cmds:
                self._cancel_all(reason="tree")
                ses = Session(self.final_steps, 0, False)
                ses.buf, ses.done, ses.committed = cmds, True, True
                for c in cmds:
                    c.session = ses
                self.sessions = [ses]
                self.rec.mark("tree_resolved")
                self.committed = True
                self._pump()
                return
        covered = self._covered()
        if covered and self._canon(covered) == self._canon(self.final_steps[: len(covered)]):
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
        ses = Session(steps, offset, speculative)
        ses.committed = committed
        if history is None:
            history = self._covered() if offset else []
        if speculative:
            self.spec_calls += 1
        self.sessions.append(ses)
        frame = frame or self.slot.take() or self.slot.frame
        ses.task = asyncio.create_task(self._run_session(ses, frame, self.text, history))
        return ses

    async def _run_session(self, ses: Session, frame: Frame, text: str, history: list[Step]) -> None:
        self.rec.mark("infer_start", speculative=ses.speculative, session=ses.id)
        self.rec.inc("model_calls")
        parser, first = JsonlStream(), False
        try:
            n_cmds = 0
            stream = self.provider.stream(frame, text, history, single_step=False, scale=self.cfg.scale,
                                          cached=self.cfg.cached, persistent=self.cfg.persistent,
                                          limit=len(ses.steps))
            async for chunk in stream:
                if not first:
                    first = True
                    self.rec.mark("first_chunk", session=ses.id)
                for d in parser.feed(chunk):
                    c = to_command(d, frame, self.rec.t())
                    if c and c.action != "done" and n_cmds < len(ses.steps):
                        c.session = ses
                        ses.buf.append(c)
                        n_cmds += 1
                        if self.cfg.stream_exec:
                            self._pump()
                if n_cmds >= len(ses.steps):  # this session owns exactly its steps: stop reading, free the call
                    break
            await stream.aclose()
            self.rec.mark("infer_end", session=ses.id)
        except asyncio.CancelledError:
            self.rec.mark("infer_cancel", session=ses.id)
            raise
        except QuotaExhausted as e:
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
        if not self.committed or self.exec_busy or not self.q.empty():
            return
        if all(s.done and s.released >= len(s.buf) for s in self.sessions):
            self.done.set()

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
                    if time.perf_counter() - cmd.t_parsed > 0.2:  # resolved a while ago: re-resolve just-in-time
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
                res = await asyncio.to_thread(self.env.execute, cmd)
                self.n_exec += 1
                self.rec.mark("exec", action=cmd.action, target=cmd.target, hit=res.hit, ok=res.ok, via=cmd.via)
            finally:
                self.exec_busy = False
                self._check_done()

    async def _reground(self, fresh: Frame) -> None:
        self.regrounds += 1
        self.rec.inc("stale_aborts")
        self.rec.mark("stale", n=self.regrounds)
        self._cancel_all("stale", drain=True)
        remaining = self.final_steps[self.n_exec:]
        if self.regrounds > self.cfg.max_regrounds or not remaining:
            self.rec.mark("give_up")
            self.done.set()
            return
        if self.cfg.tree:
            cmds = self.resolver.resolve(remaining)
            if cmds:
                ses = Session(remaining, self.n_exec, False)
                ses.buf, ses.done, ses.committed = cmds, True, True
                for c in cmds:
                    c.session = ses
                self.sessions = [ses]
                self._pump()
                return
        self._start_session(remaining, self.n_exec, speculative=False, committed=True, frame=fresh,
                            history=self.final_steps[: self.n_exec])
