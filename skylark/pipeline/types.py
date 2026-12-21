from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from ..nlu import Step


@dataclass
class Command:
    action: str  # click | type | key | done
    x: float = 0.0  # env pixels
    y: float = 0.0
    text: str = ""
    target: str = ""
    via: str = "model"  # model | tree | index
    src_crop: np.ndarray | None = field(default=None, repr=False)  # pixels around (x,y) in the frame the model saw
    frame_id: int = 0
    session: "Session | None" = field(default=None, repr=False)
    t_parsed: float = 0.0  # Recorder ms when this command was complete (parsed, or resolved locally)


class Session:
    """One model call (or tree resolution) covering a contiguous slice of the user's steps."""
    _n = 0

    def __init__(self, steps: list[Step], offset: int, speculative: bool, frame=None):
        Session._n += 1
        self.id = Session._n
        self.steps, self.offset, self.speculative = steps, offset, speculative
        self.buf: list[Command] = []
        self.released = 0
        self.committed = False
        self.dead = False
        self.done = False
        self.task = None
        self.frame = frame          # the frame the model was shown (None for local resolutions)
        self.history: list[Step] = []
