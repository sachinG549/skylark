"""Streaming speech-to-text, free and on-device (faster-whisper). Whisper is not a streaming model, so
partials are produced by re-decoding the growing utterance buffer every ~500 ms; end-of-turn is
energy-based silence. The same class reads a microphone or a WAV file (paced in real time) so the exact
live code path can be tested without speaking."""
from __future__ import annotations

import asyncio
import queue
import wave

import numpy as np

from .intent import IntentEvent
from .trace import Recorder, now_ms

SR, CHUNK = 16000, 1600  # 100 ms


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


class MicIntent:
    def __init__(self, rec: Recorder, source=None, model: str = "tiny.en", endpoint_ms: float = 600,
                 partial_every_ms: float = 450, energy_thr: float = 0.012):
        from faster_whisper import WhisperModel
        self.rec, self.src = rec, source or MicSource()
        self.model = WhisperModel(model, device="cpu", compute_type="int8")
        self.endpoint_ms, self.every, self.thr = endpoint_ms, partial_every_ms, energy_thr
        self._warm()

    def _warm(self) -> None:  # first decode is slow; pay it before the user speaks
        self._decode(np.zeros(SR, np.float32))

    def _decode(self, audio: np.ndarray) -> str:
        segs, _ = self.model.transcribe(audio, language="en", beam_size=1, without_timestamps=True,
                                        condition_on_previous_text=False, vad_filter=False)
        return " ".join(s.text.strip() for s in segs).strip().lower().strip(".")

    async def __aiter__(self):
        buf: list[np.ndarray] = []
        speaking, last_voice, last_dec, last_text = False, 0.0, 0.0, ""
        async for chunk in self.src:
            now = now_ms()
            voiced = float(np.sqrt(np.mean(chunk ** 2))) > self.thr
            if voiced:
                last_voice = now
                if not speaking:
                    speaking = True
                    self.rec.mark("speech_start")
            if not speaking:
                continue
            buf.append(chunk)
            if now - last_dec > self.every:
                last_dec = now
                text = await asyncio.to_thread(self._decode, np.concatenate(buf))
                if text and text != last_text:
                    last_text = text
                    yield IntentEvent(text, False)
            if now - last_voice > self.endpoint_ms:
                self.rec.mark_at("speech_end", self.rec.t() - (now - last_voice))
                text = await asyncio.to_thread(self._decode, np.concatenate(buf))
                self.rec.mark("final")
                yield IntentEvent(text, True)
                return
