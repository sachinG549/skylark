"""Exercises the real streaming-STT -> agent path using macOS `say` audio. Needs `pip install -r requirements-mic.txt`
and downloads the ~75 MB tiny.en model on first run, so it is skipped when faster-whisper is absent."""
import asyncio
from pathlib import Path

import pytest

pytest.importorskip("faster_whisper")
from skylark.mic import MicIntent, WavSource  # noqa: E402
from skylark.trace import Recorder  # noqa: E402

WAV = str(Path(__file__).parent / "audio" / "two_step.wav")


async def test_wav_through_streaming_stt_drives_the_agent():
    from skylark.env.sim import SimEnv
    from skylark.pipeline.concurrent import ConcurrentAgent
    from skylark.pipeline.config import LADDER
    from skylark.providers.mock import MockProvider
    rec, env = Recorder(), SimEnv()
    env.start()
    intent = MicIntent(rec, WavSource(WAV))
    partials = []

    async def tap():
        async for ev in intent:
            partials.append(ev.text)
            yield ev
    class Tap:
        def __aiter__(self): return tap()
    agent = ConcurrentAgent(env, MockProvider("fast", 1), Tap(), LADDER[3], rec)
    await asyncio.wait_for(agent.run(), 40)
    assert len(partials) >= 2, partials                      # genuinely streamed, not one-shot
    assert env.state.hits == ["settings", "dark"], (partials, env.state.hits)
