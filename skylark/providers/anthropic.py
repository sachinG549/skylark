"""Claude adapter, through the official Anthropic Python SDK (streaming, async, one persistent connection).

    export ANTHROPIC_API_KEY=...                       # never put it in a file in this repo
    python -m skylark bench --provider anthropic        # default model: claude-haiku-5-5 (fast, cheapest)
    python -m skylark bench --provider anthropic:claude-sonnet-5-5
    SKYLARK_ANTHROPIC_MODEL=<id>                        # same thing via the environment
    SKYLARK_RPM=<n>                                     # your requests-per-minute limit (default 40)

Latency settings: thinking off where the model allows it (effort low otherwise), small max_tokens, half-size
JPEG when the config asks for it. `persistent=False` opens a fresh client (new TCP+TLS) for that call, which is
how the benchmark measures what keep-alive is worth.
"""
from __future__ import annotations

import base64
import os
from typing import AsyncIterator

import anthropic

from ..env.base import Frame
from ..nlu import Step
from .base import PRICES, FatalProviderError, RateLimiter, image_space, index_prompt, system_prompt, user_prompt

DEFAULT_MODEL = "claude-haiku-5-5"
_LIMITERS: dict[int, RateLimiter] = {}
_THINKING_REJECTED: set[str] = set()  # models that refused thinking={"type": "disabled"}


class AnthropicProvider:
    pixel_coords = True  # Claude points in the pixels of the image it was shown

    def __init__(self, model: str | None = None, rpm: int | None = None):
        if not os.environ.get("ANTHROPIC_API_KEY"):
            raise RuntimeError("No Anthropic key. Create one at https://console.anthropic.com/  then  "
                               "export ANTHROPIC_API_KEY=...")
        self.model = model or os.environ.get("SKYLARK_ANTHROPIC_MODEL") or DEFAULT_MODEL
        n = rpm or int(os.environ.get("SKYLARK_RPM", "40"))
        self.limiter = _LIMITERS.setdefault(n, RateLimiter(n))
        self.client = anthropic.AsyncAnthropic(max_retries=2, timeout=30.0)
        self.name = f"anthropic:{self.model}"
        self.calls = 0
        self.wait_ms = 0.0
        self.in_tokens = self.out_tokens = 0
        self.image_tokens = 0

    async def aclose(self) -> None:
        await self.client.close()

    async def prepare(self, n_calls: int) -> None:
        await self.limiter.free(n_calls)

    async def list_models(self) -> list[str]:
        return [m.id async for m in self.client.models.list()]

    def cost_usd(self) -> float:
        pin, pout = PRICES.get(self.model, (0.0, 0.0))
        return (self.in_tokens * pin + self.out_tokens * pout) / 1e6

    def _params(self, system: str, content: list, max_tokens: int) -> dict:
        p = dict(model=self.model, max_tokens=max_tokens, system=system,
                 messages=[{"role": "user", "content": content}], output_config={"effort": "low"})
        if self.model not in _THINKING_REJECTED:
            p["thinking"] = {"type": "disabled"}
        return p

    @staticmethod
    def _image(frame: Frame, scale: float) -> dict:
        data = base64.standard_b64encode(frame.jpeg(scale)).decode()
        return {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": data}}

    async def _text_stream(self, params: dict, persistent: bool) -> AsyncIterator[str]:
        self.wait_ms += await self.limiter.acquire() * 1000
        self.calls += 1
        client = self.client if persistent else anthropic.AsyncAnthropic(max_retries=2, timeout=30.0)
        try:
            for attempt in range(2):
                try:
                    out_seen = 0
                    async with client.messages.stream(**params) as stream:
                        async for ev in stream:  # usage from the events, so a call we cut short is still counted
                            if ev.type == "message_start":
                                self.in_tokens += ev.message.usage.input_tokens
                            elif ev.type == "message_delta" and ev.usage is not None:
                                self.out_tokens += ev.usage.output_tokens - out_seen
                                out_seen = ev.usage.output_tokens
                            elif ev.type == "content_block_delta" and ev.delta.type == "text_delta":
                                yield ev.delta.text
                    return
                except anthropic.BadRequestError as e:
                    msg = str(e).lower()
                    if "credit balance" in msg:
                        raise FatalProviderError(f"Anthropic: {str(e)[:200]}") from e
                    if attempt == 0 and "thinking" in params and "thinking" in msg:
                        _THINKING_REJECTED.add(self.model)  # this model wants thinking on; keep effort low
                        params = {k: v for k, v in params.items() if k != "thinking"}
                        continue
                    raise
                except (anthropic.AuthenticationError, anthropic.PermissionDeniedError) as e:
                    raise FatalProviderError(f"Anthropic key rejected: {str(e)[:200]}") from e
        finally:
            if not persistent:
                await client.close()

    async def stream(self, frame: Frame, text: str, history: list[Step], *, single_step: bool = False,
                     scale: float = 1.0, persistent: bool = True, limit: int | None = None) -> AsyncIterator[str]:
        content = [self._image(frame, scale), {"type": "text", "text": user_prompt(text, history, single_step, limit)}]
        sysp = system_prompt(image_space(self, frame, scale))
        async for t in self._text_stream(self._params(sysp, content, 256), persistent):
            yield t

    async def index(self, frame: Frame, *, scale: float = 1.0, persistent: bool = True) -> list[dict]:
        from ..pipeline.parser import JsonlStream
        parser, out = JsonlStream(), []
        content = [self._image(frame, scale), {"type": "text", "text": "Index this screen."}]
        sysp = index_prompt(image_space(self, frame, scale))
        async for t in self._text_stream(self._params(sysp, content, 1024), persistent):
            out += parser.feed(t)
        return out
