"""What every model adapter implements, the shared prompts, and the `vendor:model` provider string.

Provider strings (CLI `--provider`, or SKYLARK_PROVIDER):
    anthropic[:<model>]   Claude via the official SDK; key from ANTHROPIC_API_KEY  (default model claude-haiku-5-5)
    gemini[:<model>]      Google Gemini over HTTPS+SSE; key from GEMINI_API_KEY    (default: auto-pick a flash model)
    replay:<profile.json> simulated model whose latency is sampled from a *measured* profile (skylark profile ...)
    mock[:fast|medium|slow|zero]   simulated model with an assumed latency profile; zero = pipeline overhead only
Keys are only ever read from the environment, never from files or flags.
"""
from __future__ import annotations

import asyncio
import json
import time
from collections import deque
from typing import AsyncIterator, Protocol

from ..env.base import Frame
from ..nlu import Step

NORM = "normalised to the image: 0,0 top-left, 1000,1000 bottom-right"


def coord_note(space: tuple[int, int] | None) -> str:
    """How the model should write coordinates. None = a 0-1000 grid (Gemini's convention); (w, h) = pixels of
    the image actually sent (what Claude models are trained to point in)."""
    return NORM if space is None else f"in pixels of this {space[0]}x{space[1]} image: 0,0 top-left"


def image_space(provider, frame: Frame, scale: float) -> tuple[int, int] | None:
    if not getattr(provider, "pixel_coords", False):
        return None
    w, h = frame.size
    return (max(1, int(w * scale)), max(1, int(h * scale))) if scale != 1.0 else (w, h)


def system_prompt(space: tuple[int, int] | None = None) -> str:
    lim = "0-1000" if space is None else "px"
    return SYSTEM_PROMPT.replace("<0-1000>", f"<{lim}>").replace(NORM, coord_note(space))


def index_prompt(space: tuple[int, int] | None = None) -> str:
    lim = "0-1000" if space is None else "px"
    return INDEX_PROMPT.replace("<0-1000>", f"<{lim}>").replace(NORM, coord_note(space))


SYSTEM_PROMPT = (
    "You control a computer by looking at a screenshot. Output ONLY JSON objects, one per line, "
    "no prose, no code fences. Actions:\n"
    '{"action":"click","x":<0-1000>,"y":<0-1000>,"target":"<label>"}  (x,y = centre of the element, '
    "normalised to the image: 0,0 top-left, 1000,1000 bottom-right)\n"
    '{"action":"type","text":"<text>"}  (types into the focused field; click the field first)\n'
    '{"action":"done"}\n'
    "Emit every remaining action needed, in order, then done. Only emit actions whose target is visible in this "
    "screenshot; if a target is not visible yet (for example it is inside a menu an earlier action opens), stop "
    "before it and emit done - you will get a fresh screenshot. If the user corrects themselves ('no wait...'), "
    "obey only the final correction. If actions were already handled they are listed; do not repeat them."
)

INDEX_PROMPT = (
    "List every clickable or typeable element visible in this screenshot (buttons, toggles, menu items, links, "
    "text fields). Output ONLY JSON objects, one per line, no prose, no code fences:\n"
    '{"label":"<visible text or name>","x":<0-1000>,"y":<0-1000>}\n'
    "x,y = centre of the element, normalised to the image: 0,0 top-left, 1000,1000 bottom-right. "
    "For a text field use its label as the name."
)

# USD per million tokens (input, output). Only used to print a cost estimate; check current pricing yourself.
PRICES = {
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-sonnet-5": (2.00, 10.00),
    "claude-haiku-4-5": (1.00, 5.00),
}


def history_text(history: list[Step]) -> str:
    return json.dumps([s.describe() for s in history]) if history else "[]"


def user_prompt(text: str, history: list[Step], single_step: bool, limit: int | None) -> str:
    note = ("Emit ONLY the next single action." if single_step else
            f"Emit ONLY the next {limit} action(s)." if limit else "Emit all remaining actions.")
    return (f"User request (may be partial, still being spoken): {text}\n"
            f"Already handled (do NOT repeat these): {history_text(history)}\n{note}\n"
            "If every part of the request is already handled, output only {\"action\":\"done\"}.")


class FatalProviderError(RuntimeError):
    """Retrying is pointless (daily quota gone, no credit, bad key). Benchmarks stop cleanly, keep partial results."""


QuotaExhausted = FatalProviderError  # old name


class RateLimiter:
    """Sliding 60 s window. prepare() waits OUTSIDE the timed region so waits never count as latency."""

    def __init__(self, rpm: int):
        self.rpm, self.win = max(1, rpm), deque()

    def _prune(self) -> None:
        now = time.monotonic()
        while self.win and now - self.win[0] > 60:
            self.win.popleft()

    async def free(self, n: int) -> float:
        n = min(n, self.rpm)
        waited = 0.0
        while True:
            self._prune()
            if self.rpm - len(self.win) >= n:
                return waited
            d = 60 - (time.monotonic() - self.win[0]) + 0.05
            await asyncio.sleep(d)
            waited += d

    async def acquire(self) -> float:
        waited = await self.free(1)
        self.win.append(time.monotonic())
        return waited


class Provider(Protocol):
    name: str
    calls: int

    def stream(self, frame: Frame, text: str, history: list[Step], *, single_step: bool = False,
               scale: float = 1.0, persistent: bool = True, limit: int | None = None) -> AsyncIterator[str]: ...

    async def index(self, frame: Frame, *, scale: float = 1.0, persistent: bool = True) -> list[dict]:
        """Every actionable element on screen as {"label", "x", "y"} (0-1000 coordinates)."""

    async def prepare(self, n_calls: int) -> None:
        """Called before a timed run so rate-limit waits never pollute latency numbers."""


def make_provider(spec: str, seed: int | None = None):
    vendor, _, rest = spec.partition(":")
    if vendor == "mock":
        from .mock import MockProvider
        return MockProvider(rest or "medium", seed)
    if vendor == "replay":
        from .mock import MockProvider
        return MockProvider.from_profile(rest, seed)
    if vendor == "gemini":
        from .gemini import GeminiProvider
        return GeminiProvider(model=rest or None)
    if vendor in ("anthropic", "claude"):
        from .anthropic import AnthropicProvider
        return AnthropicProvider(model=rest or None)
    raise SystemExit(f"unknown provider {spec!r}: use anthropic[:model], gemini[:model], replay:<profile.json> "
                     "or mock[:fast|medium|slow|zero]")


def is_real(spec: str) -> bool:
    return spec.split(":", 1)[0] in ("anthropic", "claude", "gemini")
