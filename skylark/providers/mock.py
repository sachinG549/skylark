"""SIMULATED vision-language model.

It "perceives" by reading the ground-truth scene attached to the frame (perfect grounding) and "understands"
with the tiny rule-based NLU. What it models is TIME, in one of two ways:

  mock:fast|medium|slow   an ASSUMED profile: time-to-first-token grows with image tokens, shrinks with a
                          persistent connection; then token-by-token decode. Validates the pipeline design only.
  mock:zero               the model answers instantly: what is left is the pipeline's own overhead.
  replay:<profile.json>   latencies SAMPLED from a profile measured on a real model (`skylark profile
                          results/<dir>`): every call draws a real time-to-first-token and decode time from
                          that run's distribution, tail included. Scale/keep-alive are not modelled here;
                          their effect is measured on the real model instead.
"""
from __future__ import annotations

import asyncio
import json
import math
import random
from dataclasses import dataclass
from pathlib import Path
from typing import AsyncIterator

from ..env.base import Frame
from ..nlu import Step, match_label, parse_steps

PX_PER_IMAGE_TOKEN = 750.0


@dataclass(frozen=True)
class Profile:
    name: str
    base_ttft_ms: float       # server queue + prefill of text
    ms_per_image_token: float
    connect_ms: float         # new TLS connection per call when not persistent
    decode_tok_s: float
    jitter_sigma: float = 0.12


PROFILES = {
    "zero": Profile("zero", 0, 0, 0, 1e9, 0),
    "fast": Profile("fast", 180, 0.08, 80, 180),
    "medium": Profile("medium", 320, 0.15, 90, 110),
    "slow": Profile("slow", 600, 0.25, 100, 60),
}


class MockProvider:
    def __init__(self, profile: str = "medium", seed: int | None = None, samples: dict | None = None):
        self.rng = random.Random(seed)
        self.samples = samples
        if samples is not None:
            self.p = None
            self.name = f"replay:{samples.get('source', 'profile')}"
        else:
            if profile not in PROFILES:
                raise SystemExit(f"unknown mock profile {profile!r}: {', '.join(PROFILES)}")
            self.p = PROFILES[profile]
            self.name = f"mock-{profile}"
        self.calls = 0
        self.image_tokens = 0
        self.in_tokens = self.out_tokens = 0
        self.wait_ms = 0.0

    @classmethod
    def from_profile(cls, path: str, seed: int | None = None) -> "MockProvider":
        p = Path(path)
        if p.is_dir():
            p = p / "latency_profile.json"
        return cls(seed=seed, samples=json.loads(p.read_text()))

    async def prepare(self, n_calls: int) -> None:
        return None

    def cost_usd(self) -> float:
        return 0.0

    def _jit(self) -> float:
        return math.exp(self.rng.gauss(0, self.p.jitter_sigma)) if self.p.jitter_sigma else 1.0

    def _ttft_ms(self, frame: Frame, scale: float, persistent: bool, kind: str = "plan") -> float:
        w, h = frame.size
        img_tokens = (w * scale) * (h * scale) / PX_PER_IMAGE_TOKEN
        self.image_tokens += img_tokens
        if self.samples is not None:
            pool = self.samples.get(f"{kind}_ttft_ms") or self.samples["ttft_ms"]
            return self.rng.choice(pool)
        ttft = self.p.base_ttft_ms + self.p.ms_per_image_token * img_tokens
        if not persistent:
            ttft += self.p.connect_ms
        return ttft * self._jit()

    def _line_ms(self, line: str, kind: str = "plan") -> float:
        if self.samples is not None:
            pool = self.samples.get(f"{kind}_line_ms") or self.samples["line_ms"]
            return self.rng.choice(pool)
        return (len(line) / 3.5) / self.p.decode_tok_s * 1000 * self._jit()

    async def stream(self, frame: Frame, text: str, history: list[Step], *, single_step: bool = False,
                     scale: float = 1.0, persistent: bool = True, limit: int | None = None) -> AsyncIterator[str]:
        self.calls += 1
        await asyncio.sleep(self._ttft_ms(frame, scale, persistent) / 1000.0)
        remaining = parse_steps(text)[len(history):]
        if single_step:
            remaining = remaining[:1]
        if limit is not None:
            remaining = remaining[:limit]
        w, h = frame.size
        labels = {n.label: n for n in (frame.scene or [])}
        lines: list[str] = []
        for st in remaining:
            if st.kind == "click":
                lab, s = match_label(st.target, list(labels))
                if lab is None or s < 0.7:
                    break  # not on this screen (yet): stop here, like the prompt asks a real model to
                cx, cy = labels[lab].center
                lines.append(json.dumps({"action": "click", "x": round(cx / w * 1000), "y": round(cy / h * 1000), "target": lab}))
            else:
                lines.append(json.dumps({"action": "type", "text": st.text}))
        if not single_step or not remaining:
            lines.append(json.dumps({"action": "done"}))
        for line in lines:
            line += "\n"
            # emit in 3 chunks so the incremental parser is genuinely exercised
            ms = self._line_ms(line)
            third = max(1, len(line) // 3)
            for chunk in (line[:third], line[third:2 * third], line[2 * third:]):
                await asyncio.sleep(ms / 3 / 1000.0)
                yield chunk

    async def index(self, frame: Frame, *, scale: float = 1.0, persistent: bool = True) -> list[dict]:
        self.calls += 1
        whole = self.samples.get("index_total_ms") if self.samples is not None else None
        if whole:  # measured index calls: sleep a real one, end to end
            await asyncio.sleep(self.rng.choice(whole) / 1000.0)
        else:
            await asyncio.sleep(self._ttft_ms(frame, scale, persistent, "index") / 1000.0)
        w, h = frame.size
        out = []
        for n in frame.scene or []:
            cx, cy = n.center
            d = {"label": n.label, "x": round(cx / w * 1000), "y": round(cy / h * 1000)}
            if not whole:
                await asyncio.sleep(self._line_ms(json.dumps(d), "index") / 1000.0)
            out.append(d)
        return out
