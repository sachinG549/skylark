"""Deliberately small, deterministic language layer.

Used by (a) the simulated model, (b) the accessibility-tree fast path and
(c) the speculation logic to decide whether a *partial* transcript already
pins down a step. Real models do their own understanding; this exists so the
pipeline can be exercised and benchmarked without any API key.
"""
from __future__ import annotations

import difflib
import re
from dataclasses import dataclass

CORRECTION = re.compile(
    r"\b(?:no,? wait|wait,? no|scratch that|i mean|sorry|actually|never ?mind that)\b[\s,.:;-]*",
    re.I,
)
SPLIT = re.compile(r"\s*(?:,|;|\.|\band then\b|\bthen\b|\band\b)\s*", re.I)
TYPE = re.compile(
    r"^(?:please\s+)?(?:type|enter|write)\s+(?P<text>.+?)\s+(?:into|in|on|to)\s+(?:the\s+)?(?P<target>.+)$",
    re.I,
)
CLICK = re.compile(
    r"^(?:please\s+)?(?:click|press|tap|hit|select|choose|toggle|open|check|enable|turn on|switch on)\s+(?:on\s+)?(?:the\s+)?(?P<target>.+)$",
    re.I,
)
OPEN_APP = re.compile(
    r"^(?:please\s+)?(?:open|launch|start|run)\s+(?:up\s+)?(?:the\s+)?(?P<app>[\w .&+'-]+?)(?:\s+app(?:lication)?)?$", re.I)
SUFFIX = re.compile(r"\s+(?:button|toggle|switch|link|icon|box|field|input|option|menu|item|tab)$", re.I)
# Words that, at the end of a partial transcript, mean the sentence is not finished yet.
HOLD_WORDS = {"no", "wait", "scratch", "that", "sorry", "actually", "i", "mean", "never", "mind", "uh", "um"}
CONNECTORS = {"then", "and", "into", "in", "on", "to", "the", "a", "click", "type", "press", "open", "select",
              "tap", "hit", "choose", "toggle", "enter", "write", "check", "enable", "turn", "switch", "please"}


@dataclass(frozen=True)
class Step:
    kind: str  # "click" | "type"
    target: str
    text: str = ""

    def describe(self) -> dict:
        d = {"action": self.kind, "target": self.target}
        if self.kind == "type":
            d["text"] = self.text
        return d


def norm(s: str) -> str:
    return re.sub(r"[^a-z0-9 ]+", "", s.lower()).strip()


def apply_corrections(text: str) -> str:
    """'click save no wait click cancel' -> 'click cancel' (last correction wins)."""
    last = None
    for m in CORRECTION.finditer(text):
        last = m
    return text[last.end():] if last else text


def parse_steps(text: str) -> list[Step]:
    steps: list[Step] = []
    for chunk in SPLIT.split(apply_corrections(text)):
        chunk = chunk.strip()
        if not chunk:
            continue
        m = TYPE.match(chunk)
        if m:
            target = norm(SUFFIX.sub("", m.group("target").strip()))
            steps.append(Step("click", target))
            steps.append(Step("type", target, m.group("text").strip().strip("\"'")))
            continue
        m = CLICK.match(chunk)
        if m:
            target = norm(SUFFIX.sub("", m.group("target").strip()))
            if target:
                steps.append(Step("click", target))
    return steps


def match_label(target: str, labels: list[str]) -> tuple[str | None, float]:
    """Best fuzzy match of a spoken target against UI labels."""
    t = norm(target)
    best, best_s = None, 0.0
    for lab in labels:
        l = norm(lab)
        if not l or not t:
            continue
        if t == l:
            s = 1.0
        else:
            tt, lt = set(t.split()), set(l.split())
            s = 0.9 if (tt <= lt or lt <= tt) else difflib.SequenceMatcher(None, t, l).ratio()
        if s > best_s:
            best, best_s = lab, s
    return best, best_s


def words(text: str) -> list[str]:
    return norm(text).split()
