"""Staleness guard: the model aimed at pixels from frame N; before clicking, verify those
pixels still look the same in a fresh capture. If not, the UI moved - abort and re-ground."""
from __future__ import annotations

import numpy as np

from ..env.base import Frame
from .types import Command

STALE_THRESHOLD = 8.0  # mean abs gray-level difference (0-255) inside the click neighbourhood


def stale_score(cmd: Command, fresh: Frame) -> float:
    if cmd.src_crop is None:
        return 0.0
    now = fresh.crop_gray(cmd.x, cmd.y)
    if now.shape != cmd.src_crop.shape:
        return 255.0
    return float(np.abs(now - cmd.src_crop).mean())


def is_stale(cmd: Command, fresh: Frame, thr: float = STALE_THRESHOLD) -> bool:
    return cmd.action == "click" and cmd.via == "model" and stale_score(cmd, fresh) > thr
