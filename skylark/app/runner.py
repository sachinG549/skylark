"""Runs the same concurrent agent the benchmark measures, one request at a time, on a background thread with its
own asyncio loop, and reports what happens to the UI through a callback."""
from __future__ import annotations

import asyncio
import threading
import traceback
from typing import Callable

from ..intent import IntentEvent, TypedIntent
from ..pipeline.config import HEADLINE, LADDER, variant
from ..trace import Recorder
from .settings import Settings, export_key


class UIRecorder(Recorder):
    def __init__(self, emit: Callable[[str, dict], None]):
        super().__init__()
        self.emit = emit

    def mark(self, name: str, **kw) -> float:
        t = super().mark(name, **kw)
        self.emit(name, {**kw, "t": t})
        return t

    def mark_at(self, name: str, t_ms: float, **kw) -> float:
        super().mark_at(name, t_ms, **kw)
        self.emit(name, {**kw, "t": t_ms})
        return t_ms


class Tap:
    """Forwards transcript events to the UI as they arrive."""

    def __init__(self, intent, emit):
        self.intent, self.emit = intent, emit

    async def __aiter__(self):
        async for ev in self.intent:
            self.emit("transcript", {"text": ev.text, "final": ev.final})
            yield ev


class NullProvider:
    name, calls, wait_ms, image_tokens = "none", 0, 0.0, 0

    async def prepare(self, n):
        return None

    async def stream(self, *a, **k):
        if False:
            yield ""

    async def index(self, *a, **k):
        return []


def ax_trusted() -> bool:
    try:
        from ApplicationServices import AXIsProcessTrusted
        return bool(AXIsProcessTrusted())
    except Exception:  # noqa: BLE001
        return False


class AgentRunner:
    def __init__(self, emit: Callable[[str, dict], None], mask, on_action):
        self.emit, self.mask, self.on_action = emit, mask, on_action
        self.thread: threading.Thread | None = None
        self.loop: asyncio.AbstractEventLoop | None = None
        self.task: asyncio.Task | None = None
        self.typed: TypedIntent | None = None
        self.last_index = None  # reused by the next request if the screen has not changed
        self.end_event = threading.Event()

    @property
    def busy(self) -> bool:
        return self.thread is not None and self.thread.is_alive()

    # ------------------------------------------------------------- control (UI thread)
    def start(self, kind: str, hold: bool = False, on_level=None) -> bool:
        """kind: 'mic' or 'typed' (the command field; Return ends the turn). For the mic, hold=True is push to
        talk (only end_speech() ends the turn); otherwise hands-free: 2.5 s of silence, or end_speech()."""
        if self.busy:
            return False
        s = Settings.load()
        if s.vendor in ("anthropic", "gemini") and not export_key(s.vendor):
            self.emit("error", {"text": f"Add your {s.vendor.title()} API key first (menu bar > API keys)."})
            return False
        ready = threading.Event()
        self.end_event = threading.Event()
        self.hold, self.on_level = hold, on_level
        self.thread = threading.Thread(target=self._thread, args=(kind, s, ready), daemon=True, name="skylark-agent")
        self.thread.start()
        ready.wait(2.0)
        return True

    def edit(self, text: str) -> None:
        if self.loop and self.typed:
            self.loop.call_soon_threadsafe(self.typed.edit, text)

    def submit(self, text: str) -> None:
        if self.loop and self.typed:
            self.loop.call_soon_threadsafe(self.typed.submit, text)

    def set_hands_free(self) -> None:
        """The talk key was only tapped: keep listening until a pause instead of until release."""
        self.hold = False
        m = getattr(self, "mic_intent", None)
        if m is not None:
            m.endpoint_ms, m.max_s, m.give_up_s = 2500.0, 60.0, 10.0

    def end_speech(self) -> None:
        """The talk key or button was released, or tapped again: the turn is over, run what was said."""
        self.end_event.set()

    def stop(self) -> None:
        if self.loop and self.task:
            self.loop.call_soon_threadsafe(self.task.cancel)

    # ------------------------------------------------------------- agent (worker thread)
    def _thread(self, kind: str, s: Settings, ready: threading.Event) -> None:
        self.loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self.loop)
        try:
            self.task = self.loop.create_task(self._go(kind, s, ready))
            self.loop.run_until_complete(self.task)
        except asyncio.CancelledError:
            self.emit("stopped", {})
        except Exception as e:  # noqa: BLE001
            self.emit("error", {"text": f"{type(e).__name__}: {str(e)[:160]}"})
            traceback.print_exc()
        finally:
            ready.set()
            self.typed = None
            self.loop.close()
            self.loop = None

    async def _go(self, kind: str, s: Settings, ready: threading.Event) -> None:
        from ..env.mac import MacEnv
        from ..pipeline.concurrent import ConcurrentAgent
        rec = UIRecorder(self.emit)
        tree = ax_trusted()
        if s.provider == "tree":
            provider = NullProvider()
            cfg = variant(LADDER[HEADLINE], tree=True, index=False, speculate=False)
        else:
            from ..providers.base import make_provider
            provider = make_provider(s.provider)
            cfg = variant(LADDER[HEADLINE], tree=tree)
        cfg = variant(cfg, timeout_s=120.0, confirm_ms=2500.0, endpoint_ms=600.0)
        env = MacEnv(live=s.live, mask=self.mask, on_action=self.on_action)
        if kind == "mic":
            from .. import mic as _mic
            if not getattr(_mic, "_MODELS", {}):  # preloaded at launch; only say "loading" when it really is
                self.emit("status", {"state": "loading", "text": "Loading speech-to-text…"})
            try:
                from ..mic import MicIntent
            except ImportError:
                raise RuntimeError("Voice needs the speech package: .venv/bin/pip install -r requirements-mic.txt")
            import os
            wav = os.environ.get("SKYLARK_AUTOTEST_WAV")  # self-test: a recording instead of the microphone
            kw = dict(endpoint_ms=None if self.hold else 2500.0, end=self.end_event, on_level=self.on_level,
                      max_s=120.0 if self.hold else 60.0, give_up_s=120.0 if self.hold else 10.0)
            if wav:
                from ..mic import WavSource
                intent = await asyncio.to_thread(lambda: MicIntent(rec, WavSource(wav), **kw))
            else:
                intent = await asyncio.to_thread(lambda: MicIntent(rec, **kw))
            self.mic_intent = intent
            if not self.hold:  # a quick tap may have arrived while the model was loading
                self.set_hands_free()
            self.emit("status", {"state": "listening", "text": "Listening… release to run" if self.hold
                                 else "Listening… tap again or pause to run"})
        else:
            intent = self.typed = TypedIntent(rec)
            self.emit("status", {"state": "watching", "text": "Watching the screen… press Return to run"})
        ready.set()
        agent = ConcurrentAgent(env, provider, Tap(intent, self.emit), cfg, rec, seed_index=self.last_index)
        try:
            await agent.run()
        finally:
            if agent.index is not None:
                self.last_index = agent.index
            if hasattr(provider, "aclose"):
                await provider.aclose()
        ex = rec.all("exec")
        se = rec.first("speech_end")
        self.emit("finished", {
            "actions": len(ex), "log": env.log,
            "first_ms": (ex[0]["t"] - se["t"]) if ex and se else None,
            "steps": len(agent.final_steps), "gave_up": bool(rec.first("give_up")),
            "timeout": bool(rec.first("timeout")), "calls": getattr(provider, "calls", 0),
            "cost": provider.cost_usd() if hasattr(provider, "cost_usd") else 0.0,
            "transcript": agent.text, "error": (rec.first("infer_error") or {}).get("error"),
        })


__all__ = ["AgentRunner", "IntentEvent", "ax_trusted"]
