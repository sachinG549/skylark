"""Incremental parser: turns a token stream into commands the instant each one is
complete, so the executor can act before the model has finished talking."""
from __future__ import annotations

import json

from ..env.base import Frame
from .types import Command


class JsonlStream:
    """Extracts complete top-level {...} objects from arbitrary chunks. Tolerates code fences,
    commas, brackets and prose around the objects (models do all of these)."""

    def __init__(self) -> None:
        self.buf, self.depth, self.in_str, self.esc, self.start = "", 0, False, False, -1

    def feed(self, chunk: str) -> list[dict]:
        out: list[dict] = []
        for ch in chunk:
            if self.depth > 0:
                self.buf += ch
            if self.in_str:
                if self.esc:
                    self.esc = False
                elif ch == "\\":
                    self.esc = True
                elif ch == '"':
                    self.in_str = False
                continue
            if ch == '"' and self.depth > 0:
                self.in_str = True
            elif ch == "{":
                if self.depth == 0:
                    self.buf = "{"
                self.depth += 1
            elif ch == "}" and self.depth > 0:
                self.depth -= 1
                if self.depth == 0:
                    try:
                        out.append(json.loads(self.buf))
                    except json.JSONDecodeError:
                        pass
                    self.buf = ""
        return out


def to_command(d: dict, frame: Frame | None, now: float, space: tuple[int, int] | None = None) -> Command | None:
    """`space` = the (w, h) the model's coordinates are in: None for the 0-1000 grid, else the sent image's pixels."""
    a = str(d.get("action", "")).lower()
    if a == "click" and frame is not None:
        try:
            nx, ny = float(d["x"]), float(d["y"])
        except (KeyError, TypeError, ValueError):
            return None
        w, h = frame.size
        sw, sh = space or (1000.0, 1000.0)
        px, py = nx / sw * w, ny / sh * h
        return Command("click", px, py, target=str(d.get("target", "")), frame_id=frame.id,
                       src_crop=frame.crop_gray(px, py), t_parsed=now)
    if a == "type":
        return Command("type", text=str(d.get("text", "")), target=str(d.get("target", "")), t_parsed=now)
    if a in ("key", "done"):
        return Command(a, text=str(d.get("text", "")), t_parsed=now)
    return None
