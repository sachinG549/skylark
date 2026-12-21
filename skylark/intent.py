"""Intent sources: what the user is saying, as a stream of partial transcripts, plus the endpointer that decides
when they have finished.

ScriptedIntent   - reproducible "speech" with word-level timing (used by the benchmark;
                   you cannot speak identically 500 times).
mic.MicIntent    - live microphone -> streaming STT (see skylark/mic.py), same interface.

Endpointing is modelled honestly: the endpointer only ever sees *silence* and the transcript so far. If a pause
inside the sentence is longer than the endpoint it is using, the turn ends there, exactly like a real voice
activity detector would, and the rest of the sentence is lost. That is what makes a shorter endpoint risky.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Callable

from .nlu import CONNECTORS, HOLD_WORDS, parse_steps, words
from .trace import Recorder, now_ms


@dataclass
class IntentEvent:
    text: str
    final: bool


class FixedEndpointer:
    """The usual rule: the turn is over after `ms` of silence, whatever was said."""

    def __init__(self, ms: float = 450.0):
        self.ms = ms

    def __call__(self, text: str) -> float:
        return self.ms


class AdaptiveEndpointer:
    """Semantic endpointing: a short wait when the transcript already reads as a complete command whose target is
    on screen, a long one when it ends mid-thought ("click settings then", "click save no wait").

    `plausible(target)` says whether a spoken target matches something visible (accessibility tree or the screen
    index). Trade-off, measured in the benchmark: a hesitation longer than `short_ms` after a complete-sounding
    command ends the turn early."""

    def __init__(self, plausible: Callable[[str], bool], short_ms: float = 250.0, long_ms: float = 600.0):
        self.plausible, self.short_ms, self.long_ms = plausible, short_ms, long_ms

    def __call__(self, text: str) -> float:
        ws = words(text)
        if not ws or ws[-1] in HOLD_WORDS or ws[-1] in CONNECTORS:
            return self.long_ms
        steps = parse_steps(text)
        if not steps:
            return self.long_ms
        last = steps[-1]
        if last.kind == "type" or self.plausible(last.target):
            return self.short_ms
        return self.long_ms


@dataclass
class Speech:
    """words: (word, ms from the previous word's end to this word's end, silence inside that gap).
    Ordinary words have no silence between them; a `pause` is silence the endpointer can see."""
    words: list[tuple[str, float, float]]
    preroll_ms: float = 0.0  # the user looks at the screen this long before speaking

    @property
    def speech_end_ms(self) -> float:
        return self.preroll_ms + sum(g for _, g, _ in self.words)

    @property
    def text(self) -> str:
        return " ".join(w for w, _, _ in self.words)


def make_speech(utterance: str, wps: float = 3.2, pauses: dict[int, float] | None = None,
                preroll_ms: float = 0.0) -> Speech:
    """pauses: {word_index: silence_ms before that word} to model hesitation / self-correction."""
    gap = 1000.0 / wps
    pauses = pauses or {}
    ws = utterance.split()
    return Speech([(w, gap + pauses.get(i, 0.0), pauses.get(i, 0.0)) for i, w in enumerate(ws)], preroll_ms)


class ScriptedIntent:
    def __init__(self, speech: Speech, rec: Recorder, endpointer: Callable[[str], float] | None = None):
        self.speech, self.rec = speech, rec
        self.endpointer = endpointer or FixedEndpointer()

    async def __aiter__(self):
        t0 = now_ms()
        await _sleep_until(t0 + self.speech.preroll_ms)
        self.rec.mark("speech_start")
        t, spoken = t0 + self.speech.preroll_ms, []
        for w, gap, silence in self.speech.words:
            if spoken and silence > 0:
                ep = self.endpointer(" ".join(spoken))
                if silence >= ep:  # the endpointer fires inside this pause: the rest is never heard
                    self.rec.mark_at("speech_end", t - self.rec.t0)
                    await _sleep_until(t + ep)
                    self.rec.mark("final", endpoint_ms=ep, cut=True)
                    yield IntentEvent(" ".join(spoken), True)
                    return
            t += gap
            await _sleep_until(t)
            spoken.append(w)
            yield IntentEvent(" ".join(spoken), False)
        self.rec.mark("speech_end")
        ep = self.endpointer(" ".join(spoken))
        await _sleep_until(t + ep)
        self.rec.mark("final", endpoint_ms=ep, cut=False)
        yield IntentEvent(" ".join(spoken), True)


class TypedIntent:
    """Keyboard as the "voice": every edit of the command field is a partial transcript (so speculation and the
    screen index get a head start while you type), and Return ends the turn at once - an explicit end of turn
    needs no silence-based endpoint."""

    def __init__(self, rec: Recorder):
        self.rec = rec
        self.q: asyncio.Queue = asyncio.Queue()
        self.started = False

    def edit(self, text: str) -> None:       # call from the event loop thread
        self.q.put_nowait((text, False))

    def submit(self, text: str) -> None:
        self.q.put_nowait((text, True))

    async def __aiter__(self):
        while True:
            text, final = await self.q.get()
            if not self.started and text.strip():
                self.started = True
                self.rec.mark("speech_start")
            if final:
                self.rec.mark("speech_end")
                self.rec.mark("final", endpoint_ms=0.0, cut=False)
                yield IntentEvent(text, True)
                return
            yield IntentEvent(text, False)


class SilentIntent:
    """Nobody speaks. Used to measure what the agent costs while it just watches the screen."""

    async def __aiter__(self):
        await asyncio.Event().wait()
        if False:  # pragma: no cover
            yield IntentEvent("", True)


async def _sleep_until(t_ms: float) -> None:
    d = (t_ms - now_ms()) / 1000.0
    if d > 0:
        await asyncio.sleep(d)
