"""Real model adapter: Google Gemini over plain HTTPS+SSE (httpx, one persistent connection).

Free tier: create a key at https://aistudio.google.com/apikey (no card), then
    export GEMINI_API_KEY=...
Model id and requests-per-minute are NOT hard-coded because Google changes free-tier models and
quotas often:  SKYLARK_GEMINI_MODEL=<id>  (default: auto-pick a flash model via `skylark models`)
                SKYLARK_RPM=<n>            (default 5 - the most conservative number reported for free tier)
"""
from __future__ import annotations

import asyncio
import base64
import json
import os
import re
from typing import AsyncIterator

import httpx

from ..env.base import Frame
from ..nlu import Step
from .base import INDEX_PROMPT, SYSTEM_PROMPT, QuotaExhausted, RateLimiter, user_prompt

BASE = os.environ.get("SKYLARK_GEMINI_BASE", "https://generativelanguage.googleapis.com")


_LIMITERS: dict[int, "RateLimiter"] = {}   # process-wide: every run/provider instance shares one quota window
_MODEL_CACHE: dict[str, str] = {}
_NO_THINKING_CFG: set[str] = set()   # models that returned 400 for thinkingConfig


class GeminiProvider:
    def __init__(self, model: str | None = None, api_key: str | None = None, rpm: int | None = None):
        self.key = api_key or os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
        if not self.key:
            raise RuntimeError(
                "No Gemini key. Free: https://aistudio.google.com/apikey  then  export GEMINI_API_KEY=...")
        self.model = model or os.environ.get("SKYLARK_GEMINI_MODEL")
        n = rpm or int(os.environ.get("SKYLARK_RPM", "5"))
        self.limiter = _LIMITERS.setdefault(n, RateLimiter(n))
        self.client = httpx.AsyncClient(base_url=BASE, timeout=60, http2=False)
        self.calls = 0
        self.wait_ms = 0.0  # rate-limit waits that leaked into a timed run (should stay 0)
        self.in_tokens = self.out_tokens = 0
        self.image_tokens = 0
        self.name = "gemini"

    async def aclose(self) -> None:
        await self.client.aclose()

    async def list_models(self) -> list[dict]:
        r = await self.client.get("/v1beta/models", params={"key": self.key, "pageSize": 200})
        r.raise_for_status()
        return [m for m in r.json().get("models", []) if "generateContent" in m.get("supportedGenerationMethods", [])]

    async def _ensure_model(self) -> str:
        if self.model:
            return self.model
        if "m" in _MODEL_CACHE:
            self.model = _MODEL_CACHE["m"]
            return self.model
        ms = [m["name"].split("/", 1)[1] for m in await self.list_models()]
        bad = ("image", "tts", "live", "audio", "embedding", "robotics", "computer-use")
        flash = [m for m in ms if "flash" in m and not any(x in m for x in bad)]
        lite = [m for m in flash if "lite" in m]
        pool = lite or flash
        if not pool:
            raise RuntimeError(f"No flash model available to this key. Models: {ms[:10]}")
        self.model = sorted(pool, key=lambda m: [int(t) if t.isdigit() else t for t in re.split(r'(\d+)', m)])[-1]
        _MODEL_CACHE["m"] = self.model
        return self.model

    async def prepare(self, n_calls: int) -> None:
        await self._ensure_model()
        await self.limiter.free(n_calls)

    def cost_usd(self) -> float:
        return 0.0  # free tier

    async def stream(self, frame: Frame, text: str, history: list[Step], *, single_step: bool = False,
                     scale: float = 1.0, persistent: bool = True, limit: int | None = None) -> AsyncIterator[str]:
        user = user_prompt(text, history, single_step, limit)
        async for t in self._sse(SYSTEM_PROMPT, user, frame, scale, persistent, 256):
            yield t

    async def index(self, frame: Frame, *, scale: float = 1.0, persistent: bool = True) -> list[dict]:
        from ..pipeline.parser import JsonlStream
        parser, out = JsonlStream(), []
        async for t in self._sse(INDEX_PROMPT, "Index this screen.", frame, scale, persistent, 1024):
            out += parser.feed(t)
        return out

    async def _sse(self, system: str, user: str, frame: Frame, scale: float, persistent: bool,
                   max_tokens: int) -> AsyncIterator[str]:
        model = await self._ensure_model()
        self.wait_ms += await self.limiter.acquire() * 1000
        self.calls += 1
        b64 = base64.b64encode(frame.jpeg(scale)).decode()
        body = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": user}, {"inlineData": {"mimeType": "image/jpeg", "data": b64}}]}],
            "generationConfig": {"temperature": 0, "maxOutputTokens": max_tokens,
                                 "thinkingConfig": {"thinkingBudget": 0}},
        }
        if model in _NO_THINKING_CFG:
            body["generationConfig"].pop("thinkingConfig", None)
        url = f"/v1beta/models/{model}:streamGenerateContent"
        # persistent=False: a fresh client per call pays TCP+TLS setup, which is what keep-alive saves
        client = self.client if persistent else httpx.AsyncClient(base_url=self.client.base_url, timeout=60)
        try:
            for attempt in range(3):
                async with client.stream("POST", url, params={"alt": "sse", "key": self.key}, json=body) as r:
                    if r.status_code == 400 and "thinkingConfig" in body["generationConfig"]:
                        await r.aread()
                        body["generationConfig"].pop("thinkingConfig", None)  # this model rejects the knob
                        _NO_THINKING_CFG.add(model)
                        continue
                    if r.status_code == 429:
                        body429 = (await r.aread()).decode(errors="replace")
                        if re.search(r"per ?day|daily|PerDay", body429, re.I):
                            raise QuotaExhausted("Gemini daily quota exhausted: " + body429[:200])
                        await asyncio.sleep(2 ** attempt * 5)
                        self.wait_ms += 2 ** attempt * 5000
                        continue
                    if r.status_code in (401, 403):
                        raise QuotaExhausted(f"Gemini key rejected ({r.status_code})")
                    if r.status_code >= 400:
                        raise RuntimeError(f"Gemini {r.status_code}: {(await r.aread()).decode()[:300]}")
                    async for line in r.aiter_lines():
                        if not line.startswith("data:"):
                            continue
                        try:
                            obj = json.loads(line[5:].strip())
                        except json.JSONDecodeError:
                            continue
                        um = obj.get("usageMetadata")
                        if um:
                            self._usage = um
                        for cand in obj.get("candidates", []):
                            for part in cand.get("content", {}).get("parts", []):
                                if part.get("text"):
                                    yield part["text"]
                    um = getattr(self, "_usage", None) or {}
                    self.in_tokens += int(um.get("promptTokenCount", 0))
                    self.out_tokens += int(um.get("candidatesTokenCount", 0))
                    self._usage = None
                    return
            raise RuntimeError("Gemini: exhausted retries (429/400)")
        finally:
            if not persistent:
                await client.aclose()
