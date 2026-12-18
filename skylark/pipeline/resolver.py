"""Accessibility-tree fast path: for requests whose targets exist as labelled UI elements,
no vision model call is needed at all - resolve against the live element tree and act.
Anything it cannot resolve confidently falls through to the model."""
from __future__ import annotations

import time

from ..nlu import Step, match_label
from .types import Command

MIN_SCORE = 0.8


class TreeResolver:
    def __init__(self, env):
        self.env = env

    def plausible(self, step: Step) -> bool:
        if step.kind == "type":
            return bool(step.text)
        nodes = self.env.tree()
        if nodes is None:
            return False
        _, s = match_label(step.target, [n.label for n in nodes if n.enabled])
        return s >= MIN_SCORE

    def resolve_one(self, step: Step, nodes=None) -> Command | None:
        if step.kind == "type":
            return Command("type", text=step.text, target=step.target, via="tree", t_parsed=time.perf_counter())
        nodes = nodes if nodes is not None else self.env.tree()
        if not nodes:
            return None
        labels = [n.label for n in nodes if n.enabled]
        lab, s = match_label(step.target, labels)
        if lab is None or s < MIN_SCORE:
            return None
        node = next(n for n in nodes if n.label == lab)
        x, y = node.center
        return Command("click", x, y, target=lab, via="tree", t_parsed=time.perf_counter())

    def resolve(self, steps: list[Step]) -> list[Command] | None:
        cmds = []
        nodes = self.env.tree()  # one tree walk per resolution (AX walks are expensive on a real Mac)
        for st in steps:
            c = self.resolve_one(st, nodes)
            if c is None:
                return None
            cmds.append(c)
        return cmds
