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
    restart: bool = False           # restart an in-flight model call when the UI changes under it
    index: bool = False             # screen index built by the same model before the user speaks
    adaptive_endpoint: bool = False  # short end-of-turn wait when the transcript is already a complete command
    tree: bool = False              # accessibility-tree fast path (no model call when resolvable)
    mask_volatile: bool = True      # ignore screen regions that keep changing on their own
    scale: float = 1.0              # screenshot downscale sent to the model
    persistent: bool = True         # keep-alive connection (False = new connection per call)
    fps: int = 30
    endpoint_ms: float = 450.0      # fixed end-of-turn silence
    spec_stable_ms: float = 150.0   # transcript must be unchanged this long to speculate
    spec_max: int = 2               # max speculative model calls per utterance
    max_regrounds: int = 2
    max_restarts: int = 2
    max_continuations: int = 2      # closed-loop follow-ups for steps that were not visible yet
    index_settle_ms: float = 150.0  # screen must be still this long before the index is rebuilt
    max_steps: int = 8
    timeout_s: float = 30.0
    confirm_ms: float = 0.0         # pause before risky actions (Delete...)
    risky: tuple[str, ...] = ("delete",)


_S = dict(persistent=False)  # rungs before the tuning rung pay a fresh connection per call
# The ablation ladder: each rung adds exactly one idea on top of the previous one.
LADDER: list[Config] = [
    Config("0 sequential baseline", mode="sequential", batch=False, stream_exec=False, **_S),
    Config("1 +batched actions", mode="sequential", batch=True, stream_exec=False, **_S),
    Config("2 +concurrent loops, streamed exec", **_S),
    Config("3 +speculative start on partial speech", speculate=True, **_S),
    Config("4 +staleness guard", speculate=True, guard=True, **_S),
    Config("5 +restart calls when the UI changes", speculate=True, guard=True, restart=True, **_S),
    Config("6 +half-size frames, keep-alive", speculate=True, guard=True, restart=True, scale=0.5),
    Config("7 +screen index (same model, before you speak)", speculate=True, guard=True, restart=True, scale=0.5,
           index=True),
    Config("8 +adaptive endpointing", speculate=True, guard=True, restart=True, scale=0.5, index=True,
           adaptive_endpoint=True),
    # Rung 9 is a HYBRID, reported separately: it removes the model from the loop where the AX tree suffices.
    Config("9 hybrid: +accessibility-tree fast path (no model call)", speculate=True, guard=True, restart=True,
           scale=0.5, index=False, tree=True),
]
HEADLINE = 7       # best rung with no accuracy trade-off that still uses the model for every request
TRADEOFF = 8       # faster, but measured to cut off some hesitations
HYBRID = 9


def by_number(n: int) -> Config:
    return LADDER[n]


def variant(cfg: Config, **kw) -> Config:
    return replace(cfg, **kw)
