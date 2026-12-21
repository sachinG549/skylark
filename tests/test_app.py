"""The Mac app's pieces that can be tested without a display: the typed intent, settings, and that every AppKit
class registers (PyObjC rejects malformed selector methods at import time)."""
import asyncio
import sys

import pytest

from skylark.intent import TypedIntent
from skylark.trace import Recorder


async def test_typed_intent_streams_edits_and_return_ends_the_turn():
    rec = Recorder()
    ti = TypedIntent(rec)
    out = []

    async def consume():
        async for ev in ti:
            out.append((ev.text, ev.final))
    task = asyncio.create_task(consume())
    for t in ("click", "click co", "click code review"):
        ti.edit(t)
    ti.submit("click code review")
    await asyncio.wait_for(task, 2)
    assert out[-1] == ("click code review", True) and len(out) == 4
    assert rec.first("speech_end")["t"] <= rec.first("final")["t"]   # Return is an explicit end of turn: no wait


def test_settings_round_trip(tmp_path, monkeypatch):
    from skylark.app import settings as S
    monkeypatch.setattr(S, "PATH", tmp_path / "settings.json")
    s = S.Settings.load()
    assert s.provider.startswith("anthropic") and not s.live
    s.provider, s.live = "gemini", True
    s.save()
    t = S.Settings.load()
    assert (t.provider, t.live, t.vendor) == ("gemini", True, "gemini")


@pytest.mark.skipif(sys.platform != "darwin", reason="AppKit")
def test_app_classes_register():
    from skylark.app import ui
    assert ui.AppDelegate and ui.KeyPanel and ui.RingView and ui.OrbView
