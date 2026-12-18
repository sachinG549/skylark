from __future__ import annotations

from dataclasses import dataclass, replace


@dataclass(frozen=True)
class Config:
    name: str
    mode: str = "concurrent"        # "sequential" | "concurrent"
    batch: bool = True              # sequential only: one call returns all actions, no verify loop
    stream_exec: bool = True        # execute each command as soon as it is fully streamed
    speculate: bool = False         # start inference on a stable partial transcript
    guard: bool = False             # staleness check + re-ground before every model-aimed click
    tree: bool = False              # accessibility-tree fast path (no model call when resolvable)
    scale: float = 1.0              # screenshot downscale sent to the model
    cached: bool = True             # static prompt prefix is cached
    persistent: bool = True         # keep-alive connection
    fps: int = 30
    change_thr: float = 1.2         # mean abs diff on 64x40 gray thumbnail that counts as "changed"
    spec_stable_ms: float = 150.0   # transcript must be unchanged this long to speculate
    spec_max: int = 2               # max speculative model calls per utterance
    max_regrounds: int = 2
    max_steps: int = 8
    timeout_s: float = 25.0
    confirm_ms: float = 0.0         # pause before risky actions (Delete...)
    risky: tuple[str, ...] = ("delete",)


# The ablation ladder: each rung adds exactly one idea on top of the previous one.
LADDER: list[Config] = [
    Config("0 sequential baseline", mode="sequential", batch=False, stream_exec=False, cached=False, persistent=False),
    Config("1 +batched actions", mode="sequential", batch=True, stream_exec=False, cached=False, persistent=False),
    Config("2 +concurrent loops, streamed exec", mode="concurrent", cached=False, persistent=False),
    Config("3 +speculative start on partial speech", mode="concurrent", speculate=True, cached=False, persistent=False),
    Config("4 +staleness guard", mode="concurrent", speculate=True, guard=True, cached=False, persistent=False),
    Config("5 +inference tuning (prefix cache, keep-alive, half-res)", mode="concurrent", speculate=True, guard=True,
           cached=True, persistent=True, scale=0.5),
    # Rung 6 is a HYBRID, reported separately: it removes the model from the loop where the AX tree suffices.
    Config("6 hybrid: +accessibility-tree fast path (no model call)", mode="concurrent", speculate=True, guard=True,
           cached=True, persistent=True, scale=0.5, tree=True),
]
SAME_MODEL_BEST = 5  # best rung that still calls the model on every request


def variant(cfg: Config, **kw) -> Config:
    return replace(cfg, **kw)
