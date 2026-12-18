"""Intent sources: what the user is saying, as a stream of partial transcripts.

ScriptedIntent  - reproducible "speech" with word-level timing (used by the benchmark;
                  you cannot speak identically 200 times).
mic.MicIntent   - live microphone -> streaming STT (see skylark/mic.py), same interface.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass

from .trace import Recorder, now_ms


@dataclass
class IntentEvent:
    text: str
    final: bool


@dataclass
class Speech:
    """words: list of (word, gap_before_ms). Final transcript lands endpoint_ms after the last word."""
    words: list[tuple[str, float]]
    endpoint_ms: float = 450.0

    @property
    def speech_end_ms(self) -> float:
        return sum(g for _, g in self.words)

    @property
    def final_ms(self) -> float:
        return self.speech_end_ms + self.endpoint_ms

    @property
    def text(self) -> str:
        return " ".join(w for w, _ in self.words)


def make_speech(utterance: str, wps: float = 3.2, pauses: dict[int, float] | None = None,
                endpoint_ms: float = 450.0) -> Speech:
    """pauses: {word_index: extra_ms_before_that_word} to model hesitation / self-correction."""
    gap = 1000.0 / wps
    pauses = pauses or {}
    ws = utterance.split()
    return Speech([(w, gap + pauses.get(i, 0.0)) for i, w in enumerate(ws)], endpoint_ms)


class ScriptedIntent:
    def __init__(self, speech: Speech, rec: Recorder):
        self.speech, self.rec = speech, rec

    async def __aiter__(self):
        t0 = now_ms()
        self.rec.mark("speech_start")
        t_target, spoken = 0.0, []
        for w, gap in self.speech.words:
            t_target += gap
            await _sleep_until(t0 + t_target)
            spoken.append(w)
            yield IntentEvent(" ".join(spoken), False)
        self.rec.mark("speech_end")
        await _sleep_until(t0 + self.speech.final_ms)
        self.rec.mark("final")
        yield IntentEvent(" ".join(spoken), True)


async def _sleep_until(t_ms: float) -> None:
    d = (t_ms - now_ms()) / 1000.0
    if d > 0:
        await asyncio.sleep(d)
