"""Streaming speech-to-text, free and on-device (faster-whisper). Whisper is not a streaming model, so partials
are produced by re-decoding the growing utterance buffer every ~450 ms. The same class reads a microphone or a WAV
file (paced in real time) so the exact live code path can be tested without speaking.

Three things keep it fast and robust:

* Adaptive noise floor. "Voice" means louder than the room by a margin, not louder than a fixed number, so a fan
  or a noisy office does not hold the turn open and a quiet speaker is still heard.
* Decode in the pause. When the speaker has been quiet for `pause_ms`, the audio so far is decoded at once,
  without waiting for the next partial tick.
* Reuse at the endpoint. When the turn ends and nothing voiced arrived after the last decode, that transcript
  *is* the final one: the end of the turn does not wait for one more Whisper pass (~150-400 ms on a laptop CPU).
"""
from __future__ import annotations

import asyncio
import queue
import wave
from typing import Callable

import numpy as np

from .intent import IntentEvent
from .trace import Recorder, now_ms

SR, CHUNK = 16000, 1600  # 100 ms
_MODELS: dict = {}  # loaded Whisper models, shared by every request in a long-running app


class WavSource:
    def __init__(self, path: str, tail_silence_s: float = 2.0):
        with wave.open(path) as w:
            assert w.getframerate() == SR and w.getnchannels() == 1, "need 16 kHz mono wav"
            self.pcm = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32) / 32768
        self.pcm = np.concatenate([np.zeros(SR // 2, np.float32), self.pcm, np.zeros(int(SR * tail_silence_s), np.float32)])

    async def __aiter__(self):
        for i in range(0, len(self.pcm), CHUNK):
            yield self.pcm[i:i + CHUNK]
            await asyncio.sleep(0.1)


class MicSource:
    def __init__(self):
        import sounddevice as sd
        self.q: queue.Queue = queue.Queue()
        self.stream = sd.InputStream(samplerate=SR, channels=1, dtype="float32", blocksize=CHUNK,
                                     callback=lambda d, f, t, s: self.q.put(d[:, 0].copy()))

    async def __aiter__(self):
        self.stream.start()
        try:
            while True:
                yield await asyncio.to_thread(self.q.get)
        finally:
            self.stream.stop()


def preload(model: str = "tiny.en") -> None:
    """Load the speech model ahead of time (an app does this at launch), so the first talk starts instantly."""
    if model not in _MODELS:
        from faster_whisper import WhisperModel
        m = WhisperModel(model, device="cpu", compute_type="int8")
        segs, _ = m.transcribe(np.zeros(SR, np.float32), language="en", beam_size=1, without_timestamps=True)
        list(segs)
        _MODELS[model] = m


class MicIntent:
    """endpoint_ms: silence that ends the turn (None: never; only `end` or max_s ends it - push to talk).
    end: a threading.Event set by the caller to end the turn now (key or button released, or tapped again).
    on_level(0..1): the voice level of every 100 ms chunk, for a waveform. give_up_s: stop if nobody speaks."""

    def __init__(self, rec: Recorder, source=None, model: str = "tiny.en", endpoint_ms: float | None = 600,
                 partial_every_ms: float = 450, pause_ms: float = 200, min_rms: float = 0.006,
                 margin: float = 3.0, endpointer: Callable[[str], float] | None = None, end=None,
                 on_level: Callable[[float], None] | None = None, max_s: float = 60.0, give_up_s: float = 10.0):
        self.rec, self.src = rec, source or MicSource()
        if model not in _MODELS:
            preload(model)
        self.model = _MODELS[model]
        self.endpoint_ms, self.every, self.pause_ms = endpoint_ms, partial_every_ms, pause_ms
        self.min_rms, self.margin = min_rms, margin
        self.endpointer = endpointer  # optional: text -> silence ms that ends the turn (see intent.py)
        self.end, self.on_level, self.max_s, self.give_up_s = end, on_level, max_s, give_up_s
        self.noise = min_rms / margin
        self.reused = 0

    def _decode(self, audio: np.ndarray) -> str:
        segs, _ = self.model.transcribe(audio, language="en", beam_size=1, without_timestamps=True,
                                        condition_on_previous_text=False, vad_filter=False)
        return " ".join(s.text.strip() for s in segs).strip().lower().strip(".")

    def _voiced(self, chunk: np.ndarray, speaking: bool) -> bool:
        rms = float(np.sqrt(np.mean(chunk ** 2)))
        if self.on_level is not None:
            self.on_level(min(1.0, rms / 0.06))
        voiced = rms > max(self.min_rms, self.noise * self.margin)
        if not voiced and not speaking:
            self.noise = 0.95 * self.noise + 0.05 * rms  # the floor follows the room between utterances
        return voiced

    async def __aiter__(self):
        buf: list[np.ndarray] = []
        speaking, last_voice, last_dec, last_text = False, 0.0, 0.0, ""
        dec_covers_voice = False  # the last decode included every voiced chunk so far
        t_start = now_ms()
        async for chunk in self.src:
            now = now_ms()
            if self._voiced(chunk, speaking):
                last_voice = now
                dec_covers_voice = False
                if not speaking:
                    speaking = True
                    self.rec.mark("speech_start")
            ended = self.end is not None and self.end.is_set()
            if not speaking:
                if ended or (now - t_start) / 1000 > self.give_up_s:
                    self.rec.mark("speech_end")
                    self.rec.mark("final", reused=False)
                    yield IntentEvent("", True)
                    return
                continue
            buf.append(chunk)
            quiet = now - last_voice
            long_enough = len(buf) * CHUNK >= 0.4 * SR  # Whisper invents words ("thank you") on tiny clips
            if not ended and long_enough and ((now - last_dec > self.every)
                                              or (quiet >= self.pause_ms and not dec_covers_voice)):
                last_dec = now
                text = await asyncio.to_thread(self._decode, np.concatenate(buf))
                dec_covers_voice = quiet >= 100  # nothing voiced arrived during the last 100 ms of that audio
                if text and text != last_text:
                    last_text = text
                    yield IntentEvent(text, False)
            endpoint = (self.endpointer(last_text) if (self.endpointer and last_text) else self.endpoint_ms)
            too_long = len(buf) * CHUNK / SR >= self.max_s
            if ended or too_long or (endpoint is not None and quiet > endpoint):
                self.rec.mark_at("speech_end", self.rec.t() - (0 if ended else quiet))
                if dec_covers_voice and last_text and not ended:
                    self.reused += 1
                    text = last_text  # already decoded in the pause: no extra Whisper pass
                else:
                    text = await asyncio.to_thread(self._decode, np.concatenate(buf))
                self.rec.mark("final", reused=text is last_text)
                yield IntentEvent(text, True)
                return
        # the audio source ended (a recording ran out, the device stopped): what was said is the request
        self.rec.mark("speech_end")
        text = await asyncio.to_thread(self._decode, np.concatenate(buf)) if buf else ""
        self.rec.mark("final", reused=False)
        yield IntentEvent(text, True)
