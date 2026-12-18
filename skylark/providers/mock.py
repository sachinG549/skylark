"""SIMULATED vision-language model.

It "perceives" by reading the ground-truth scene attached to the frame (perfect grounding)
and "understands" with the tiny rule-based NLU. What it models realistically is TIME:
time-to-first-token (grows with image tokens, shrinks with prefix caching and persistent
connections), then token-by-token decode. Parameters below are ASSUMPTIONS, not measurements
of any vendor model - benchmark results from this provider validate the *pipeline
architecture*; real latency numbers come from the Gemini provider.
"""
from __future__ import annotations

import asyncio
import json
import math
import random
from dataclasses import dataclass
from typing import AsyncIterator

from ..env.base import Frame
from ..nlu import Step, match_label, parse_steps

PX_PER_IMAGE_TOKEN = 750.0


@dataclass(frozen=True)
class Profile:
    name: str
    base_ttft_ms: float       # server queue + prefill of text
    ms_per_image_token: float
    uncached_prefix_ms: float  # extra prefill when system prompt is not cached
    connect_ms: float         # new TLS connection per call when not persistent
    decode_tok_s: float
    jitter_sigma: float = 0.12


PROFILES = {
    "fast": Profile("fast", 180, 0.08, 70, 80, 180),
    "medium": Profile("medium", 320, 0.15, 110, 90, 110),
    "slow": Profile("slow", 600, 0.25, 180, 100, 60),
}


class MockProvider:
    def __init__(self, profile: str = "medium", seed: int | None = None):
        self.p = PROFILES[profile]
        self.name = f"mock-{profile}"
        self.rng = random.Random(seed)
        self.calls = 0
        self.image_tokens = 0
        self.wait_ms = 0.0

    async def prepare(self, n_calls: int) -> None:
        return None

    def _jit(self) -> float:
        return math.exp(self.rng.gauss(0, self.p.jitter_sigma))

    async def stream(self, frame: Frame, text: str, history: list[Step], *, single_step: bool = False,
                     scale: float = 1.0, cached: bool = True, persistent: bool = True,
                     limit: int | None = None) -> AsyncIterator[str]:
        self.calls += 1
        w, h = frame.size
        img_tokens = (w * scale) * (h * scale) / PX_PER_IMAGE_TOKEN
        self.image_tokens += img_tokens
        ttft = self.p.base_ttft_ms + self.p.ms_per_image_token * img_tokens
        if not cached:
            ttft += self.p.uncached_prefix_ms
        if not persistent:
            ttft += self.p.connect_ms
        await asyncio.sleep(ttft * self._jit() / 1000.0)

        remaining = parse_steps(text)[len(history):]
        if single_step:
            remaining = remaining[:1]
        if limit is not None:
            remaining = remaining[:limit]
        labels = {n.label: n for n in (frame.scene or [])}
        lines: list[str] = []
        for st in remaining:
            if st.kind == "click":
                lab, s = match_label(st.target, list(labels))
                if lab is None or s < 0.7:
                    continue
                cx, cy = labels[lab].center
                lines.append(json.dumps({"action": "click", "x": round(cx / w * 1000), "y": round(cy / h * 1000), "target": lab}))
            else:
                lines.append(json.dumps({"action": "type", "text": st.text}))
        if not single_step or not remaining:
            lines.append(json.dumps({"action": "done"}))
        for line in lines:
            line += "\n"
            # emit in 3 chunks so the incremental parser is genuinely exercised
            third = max(1, len(line) // 3)
            for chunk in (line[:third], line[third:2 * third], line[2 * third:]):
                await asyncio.sleep((len(chunk) / 3.5) / self.p.decode_tok_s * self._jit())
                yield chunk
