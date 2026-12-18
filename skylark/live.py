"""`skylark live`: the same concurrent agent on your real Mac desktop."""
from __future__ import annotations

import asyncio
import sys

from .env.mac import MacEnv
from .intent import ScriptedIntent, make_speech
from .pipeline.concurrent import ConcurrentAgent
from .pipeline.config import LADDER, variant
from .trace import Recorder


class NullProvider:
    """Used with --provider tree: anything the AX tree cannot resolve is simply reported."""
    name, calls, wait_ms, image_tokens = "none", 0, 0.0, 0

    async def prepare(self, n):  # noqa: D401
        return None

    async def stream(self, *a, **k):
        if False:
            yield ""


def run_live(a) -> int:
    if not a.live:
        print("DRY RUN: nothing will be clicked. Add --live to act for real (move the mouse to take over at any time).")
    env = MacEnv(live=a.live)
    rec = Recorder()
    if a.mic or a.wav:
        from .mic import MicIntent, WavSource
        intent = MicIntent(rec, WavSource(a.wav) if a.wav else None)
        print(f"Transcribing {a.wav}..." if a.wav else "Listening... speak a command (e.g. 'click Safari'), then pause.")
    else:
        if not a.utterance:
            print('give an utterance, e.g.  skylark live "click the apple menu"   (or use --mic)')
            return 2
        intent = ScriptedIntent(make_speech(a.utterance), rec)
    if a.provider == "gemini":
        from .providers.gemini import GeminiProvider
        provider = GeminiProvider()
        cfg = variant(LADDER[-1], tree=True, confirm_ms=a.confirm_ms)
    else:
        provider = NullProvider()
        cfg = variant(LADDER[-1], tree=True, speculate=False, confirm_ms=a.confirm_ms)
    agent = ConcurrentAgent(env, provider, intent, cfg, rec)

    async def go():
        await agent.run()
    asyncio.run(go())
    for line in env.log:
        print("  ->", line)
    if not env.log:
        print("nothing executed (couldn't resolve the target; is Accessibility granted? try `skylark check`)")
    se, ex = rec.first("speech_end"), rec.all("exec")
    if se and ex:
        print(f"first action {ex[0]['t'] - se['t']:.0f} ms after you stopped speaking")
    print(f"frames captured={rec.counters['frames_captured']:.0f} kept={rec.counters['frames_kept']:.0f}")
    return 0
