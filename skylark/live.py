"""`skylark live`: the same concurrent agent on your real Mac desktop."""
from __future__ import annotations

import asyncio

from .env.mac import MacEnv
from .intent import ScriptedIntent, make_speech
from .pipeline.concurrent import ConcurrentAgent
from .pipeline.config import HEADLINE, LADDER, variant
from .trace import Recorder


class NullProvider:
    """Used with --provider tree: anything the AX tree cannot resolve is simply reported."""
    name, calls, wait_ms, image_tokens = "none", 0, 0.0, 0

    async def prepare(self, n):  # noqa: D401
        return None

    async def stream(self, *a, **k):
        if False:
            yield ""

    async def index(self, *a, **k):
        return []


def _ax_trusted() -> bool:
    try:
        from ApplicationServices import AXIsProcessTrusted
        return bool(AXIsProcessTrusted())
    except Exception:  # noqa: BLE001
        return False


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
        # typed utterances are "spoken" after a short look at the screen, like a person would, so the screen
        # index (built by the model in the background) is ready when the words arrive
        intent = ScriptedIntent(make_speech(a.utterance, preroll_ms=0 if a.provider == "tree" else 2500), rec)
    if a.provider != "tree":
        from .providers.base import make_provider
        provider = make_provider(a.provider)
        # full pipeline: screen index + speculation + guard, with the accessibility tree tried first
        cfg = variant(LADDER[HEADLINE], tree=_ax_trusted(), confirm_ms=a.confirm_ms)
    else:
        provider = NullProvider()
        cfg = variant(LADDER[HEADLINE], tree=True, index=False, speculate=False, confirm_ms=a.confirm_ms)
    agent = ConcurrentAgent(env, provider, intent, cfg, rec)

    async def go():
        await agent.run()
        if hasattr(provider, "aclose"):
            await provider.aclose()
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
