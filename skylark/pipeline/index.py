"""Screen index: move the model's grounding work *before* the user speaks.

Measured on the real model, one call takes 1-9 s (median ~2 s) and almost all of it is time-to-first-token;
decoding the actual command adds ~50 ms. No amount of streaming hides that. What does hide it is noticing that
the expensive part - "where is everything on this screen?" - does not depend on what the user is about to say.

So whenever the screen settles after a meaningful change, the agent asks the *same model* for an index of what
is on screen: one line per clickable or typeable element, with its centre. When the user finishes speaking,
their steps are resolved against that index locally, in microseconds, and the click goes out after the usual
staleness check. If the index is missing, out of date (the screen changed since) or does not contain a target,
the agent falls back to the normal model call - started speculatively during speech, as before.

Cost is bounded by screen changes, not by time or frame rate: one call per settled screen. A busy region that
never stops changing (video, ticker) is masked by perception.ChangeDetector, so it does not keep re-triggering.
"""
from __future__ import annotations

import time
from dataclasses import dataclass

from ..env.base import Frame
from ..nlu import Step, match_label
from .types import Command

MIN_SCORE = 0.8


@dataclass
class IndexEntry:
    label: str
    x: float  # frame pixels
    y: float


@dataclass
class ScreenIndex:
    frame: Frame
    seq: int  # LatestFrame.seq of the frame it was built from
    entries: list[IndexEntry]
    built_ms: float  # how long the model took

    def labels(self) -> list[str]:
        return [e.label for e in self.entries]

    def has(self, target: str) -> bool:
        return match_label(target, self.labels())[1] >= MIN_SCORE

    def resolve_prefix(self, steps: list[Step]) -> list[Command]:
        """Commands for the leading steps the index can place. Stops at the first target it cannot find
        (it may be hidden behind a menu that an earlier step opens - the agent handles that closed-loop)."""
        out: list[Command] = []
        labels = self.labels()
        for st in steps:
            now = time.perf_counter()
            if st.kind == "type":
                out.append(Command("type", text=st.text, target=st.target, via="index", t_parsed=now))
                continue
            lab, s = match_label(st.target, labels)
            if lab is None or s < MIN_SCORE:
                break
            e = next(e for e in self.entries if e.label == lab)
            out.append(Command("click", e.x, e.y, target=lab, via="index", frame_id=self.frame.id,
                               src_crop=self.frame.crop_gray(e.x, e.y), t_parsed=now))
        return out


def entries_from_dicts(items: list[dict], frame: Frame, space: tuple[int, int] | None = None) -> list[IndexEntry]:
    """Model output (0-1000 grid, or pixels of the sent image) -> frame pixels. Junk lines are skipped."""
    w, h = frame.size
    sw, sh = space or (1000.0, 1000.0)
    out = []
    for d in items:
        try:
            label = str(d["label"]).strip()
            x, y = float(d["x"]) / sw * w, float(d["y"]) / sh * h
        except (KeyError, TypeError, ValueError):
            continue
        if label and 0 <= x <= w and 0 <= y <= h:
            out.append(IndexEntry(label, x, y))
    return out
