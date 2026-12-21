"""Perception: decide which captured frames matter, without any model.

The screen is captured ~30 times a second; a vision model handles ~1-2 frames a second at best. Two cheap
filters sit between them:

  ChangeDetector  compares a 64x40 grey thumbnail cell by cell. A frame is *meaningful* only if enough cells
                  changed against the last kept frame (a blinking caret or a spinner flips one or two cells; a
                  moved button, a dialog or a page load flips dozens). Cells that keep changing on their own
                  (a video, a ticker, an animated ad) are learned as *volatile* and masked, so a busy screen does
                  not look permanently "new" - which is what would otherwise burn inference credits.
  LatestFrame     a one-slot mailbox: a newer frame replaces an unread older one. Back-pressure is handled by
                  dropping, never by queueing, so the model always sees the newest picture.

The mask only affects *whether a frame triggers work*. The staleness guard (guard.py) compares raw pixels around
every model-aimed click and ignores the mask, so a click inside an animated area is still checked.
"""
from __future__ import annotations

from collections import deque

import numpy as np

from ..env.base import Frame

CELL_THR = 25.0      # grey-level change that counts as "this cell changed"
CELL_COUNT = 8       # cells that must change for a frame to be meaningful (of 64x40 = 2560)
VOLATILE_WINDOW = 60   # captured frames of history (~2 s at 30 fps)
VOLATILE_FRAMES = 3    # a neighbourhood that changed in at least this many of them is volatile
VOLATILE_MIN = 15      # frames of history before anything can be called volatile


def _dilate(a: np.ndarray, r: int = 1) -> np.ndarray:
    p = np.pad(a, r)
    out = np.zeros_like(a)
    for dy in range(2 * r + 1):
        for dx in range(2 * r + 1):
            out |= p[dy:dy + a.shape[0], dx:dx + a.shape[1]]
    return out


class ChangeDetector:
    """Volatility is a property of a *region over time*: an animated band changes some cell on every frame,
    but any single cell only when an edge crosses it. So each frame's change map is dilated by one cell, and a
    neighbourhood that changed in VOLATILE_FRAMES separate frames of the last ~2 s is masked. A real UI change
    (a moved button, an opened menu) changes its cells once, so it is never masked by its own appearance - the
    mask is computed from history *before* the current frame."""

    def __init__(self, mask_volatile: bool = True):
        self.mask_volatile = mask_volatile
        self.kept: np.ndarray | None = None
        self.prev: np.ndarray | None = None
        self.hist: deque[np.ndarray] = deque(maxlen=VOLATILE_WINDOW)
        self.mask: np.ndarray | None = None  # True = volatile cell, ignored

    def update(self, small: np.ndarray) -> bool:
        """Feed one thumbnail; True when this frame should be kept (it changed meaningfully)."""
        keep = False
        if self.kept is None:
            self.kept, keep = small, True
        else:
            changed = np.abs(small - self.kept) > CELL_THR
            if self.mask is not None:
                changed &= ~self.mask
            if int(changed.sum()) >= CELL_COUNT:
                self.kept, keep = small, True
        if self.prev is not None and self.mask_volatile:
            self.hist.append(_dilate(np.abs(small - self.prev) > CELL_THR))
            if len(self.hist) >= VOLATILE_MIN:
                self.mask = np.sum(self.hist, axis=0) >= VOLATILE_FRAMES
        self.prev = small
        return keep

    @property
    def volatile_cells(self) -> int:
        return 0 if self.mask is None else int(self.mask.sum())


def meaningful_change(prev: np.ndarray | None, cur: np.ndarray) -> bool:
    """Stateless version (no volatility learning), kept for tests and one-off checks."""
    if prev is None:
        return True
    return int((np.abs(cur - prev) > CELL_THR).sum()) >= CELL_COUNT


class LatestFrame:
    def __init__(self) -> None:
        self.frame: Frame | None = None
        self.unread = False
        self.dropped = 0
        self.seq = 0  # bumps on every kept frame: "has the screen meaningfully changed since X?"

    def put(self, f: Frame) -> None:
        if self.unread:
            self.dropped += 1
        self.frame, self.unread = f, True
        self.seq += 1

    def take(self) -> Frame | None:
        self.unread = False
        return self.frame
