from __future__ import annotations

import json
from typing import AsyncIterator, Protocol

from ..env.base import Frame
from ..nlu import Step

SYSTEM_PROMPT = (
    "You control a computer by looking at a screenshot. Output ONLY JSON objects, one per line, "
    "no prose, no code fences. Actions:\n"
    '{"action":"click","x":<0-1000>,"y":<0-1000>,"target":"<label>"}  (x,y = centre of the element, '
    "normalised to the image: 0,0 top-left, 1000,1000 bottom-right)\n"
    '{"action":"type","text":"<text>"}  (types into the focused field; click the field first)\n'
    '{"action":"done"}\n'
    "Emit every remaining action needed, in order, then done. If the user corrects themselves "
    "('no wait...'), obey only the final correction. If actions were already handled they are listed; "
    "do not repeat them."
)


def history_text(history: list[Step]) -> str:
    return json.dumps([s.describe() for s in history]) if history else "[]"


class QuotaExhausted(RuntimeError):
    """A *daily* quota is gone: retrying is pointless. Benchmarks stop cleanly and keep partial results."""


class Provider(Protocol):
    name: str
    calls: int

    def stream(self, frame: Frame, text: str, history: list[Step], *, single_step: bool = False,
               scale: float = 1.0, cached: bool = True, persistent: bool = True,
               limit: int | None = None) -> AsyncIterator[str]: ...

    async def prepare(self, n_calls: int) -> None:
        """Called before a timed run so rate-limit waits never pollute latency numbers."""
