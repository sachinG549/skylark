"""A deterministic, permission-free test desktop.

It renders real pixels (so a real vision model can be pointed at it), keeps a
ground-truth widget tree (stand-in for the macOS AX tree), applies *scripted UI
mutations at wall-clock times* (the adversarial "UI moves while the model is
thinking" cases) and records every click it receives so success can be scored
objectively.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field

from PIL import Image, ImageDraw, ImageFont

from .base import ExecResult, Frame, Node

W, H = 1280, 800
FONT_PATHS = ["/System/Library/Fonts/Helvetica.ttc", "/System/Library/Fonts/SFNS.ttf"]


def _font(size: int):
    for p in FONT_PATHS:
        try:
            return ImageFont.truetype(p, size)
        except OSError:
            continue
    return ImageFont.load_default()


FONT, FONT_S, FONT_L = _font(22), _font(15), _font(26)

BASE_WIDGETS = [
    # id, label, kind, x, y, w, h
    ("save", "Save", "button", 60, 120, 170, 56),
    ("cancel", "Cancel", "button", 260, 120, 170, 56),
    ("settings", "Settings", "button", 460, 120, 170, 56),
    ("refresh", "Refresh", "button", 660, 120, 170, 56),
    ("dark", "Dark mode", "toggle", 60, 220, 170, 56),
    ("delete", "Delete", "button", 260, 220, 170, 56),
    ("submit", "Submit", "button", 460, 220, 170, 56),
    ("file", "File", "button", 660, 220, 170, 56),
    ("search", "Search", "field", 60, 320, 500, 50),
    ("notes", "Notes", "field", 60, 420, 500, 50),
]
# Only on screen while the File menu is open: a step that needs an earlier step to finish first.
MENU_ITEMS = [
    ("export", "Export", "menuitem", 660, 282, 170, 44),
    ("print", "Print", "menuitem", 660, 328, 170, 44),
]
ALL_WIDGETS = BASE_WIDGETS + MENU_ITEMS
COLORS = {"button": (52, 120, 246), "toggle": (88, 86, 214), "field": (255, 255, 255), "menuitem": (255, 255, 255)}


@dataclass
class Mutation:
    at_ms: float  # ms since env.start()
    widget: str
    dx: float = 0
    dy: float = 0


@dataclass
class SimState:
    hits: list[str | None] = field(default_factory=list)  # widget id per click (None = missed)
    toggles: dict[str, bool] = field(default_factory=dict)
    fields: dict[str, str] = field(default_factory=dict)
    focus: str | None = None
    menu_open: bool = False
    last_action: str = ""


class SimEnv:
    kind = "sim"
    size = (W, H)

    def __init__(self, mutations: list[Mutation] | None = None, animation: str = "ticker"):
        self.mutations = sorted(mutations or [], key=lambda m: m.at_ms)
        self.animation = animation
        self.state = SimState()
        self._t0 = time.perf_counter()
        self._fid = 0

    # --- clock -----------------------------------------------------------
    def start(self) -> None:
        self._t0 = time.perf_counter()

    def _now_ms(self) -> float:
        return (time.perf_counter() - self._t0) * 1000.0

    # --- scene -----------------------------------------------------------
    def _layout(self, t_ms: float) -> dict[str, list[float]]:
        pos = {i: [x, y, w, h] for i, _, _, x, y, w, h in ALL_WIDGETS}
        for m in self.mutations:
            if m.at_ms <= t_ms:
                pos[m.widget][0] += m.dx
                pos[m.widget][1] += m.dy
        return pos

    def _visible(self) -> list[tuple]:
        return BASE_WIDGETS + (MENU_ITEMS if self.state.menu_open else [])

    def tree(self) -> list[Node]:
        pos = self._layout(self._now_ms())
        out = []
        for i, label, kind, *_ in self._visible():
            x, y, w, h = pos[i]
            out.append(Node(label, kind, (x, y, x + w, y + h)))
        return out

    def _widget_at(self, x: float, y: float) -> str | None:
        pos = self._layout(self._now_ms())
        for i, *_ in reversed(self._visible()):
            px, py, w, h = pos[i]
            if px <= x <= px + w and py <= y <= py + h:
                return i
        return None

    # --- capture ---------------------------------------------------------
    def capture(self) -> Frame:
        t_ms = self._now_ms()
        pos = self._layout(t_ms)
        img = Image.new("RGB", (W, H), (242, 242, 247))
        d = ImageDraw.Draw(img)
        d.rectangle([0, 0, W, 56], fill=(30, 30, 34))
        d.text((24, 14), "Skylark Test App", fill=(255, 255, 255), font=FONT)
        for i, label, kind, *_ in self._visible():
            x, y, w, h = pos[i]
            box = [x, y, x + w, y + h]
            if kind == "menuitem":
                d.rectangle(box, fill=COLORS[kind], outline=(120, 120, 128), width=2)
                d.text((x + 14, y + 10), label, fill=(0, 0, 0), font=FONT)
            elif kind == "field":
                d.rectangle(box, fill=COLORS[kind], outline=(120, 120, 128), width=2)
                d.text((x, y - 24), label, fill=(60, 60, 67), font=FONT_S)
                d.text((x + 10, y + 12), self.state.fields.get(i, ""), fill=(0, 0, 0), font=FONT)
            else:
                on = self.state.toggles.get(i, False)
                fill = (52, 199, 89) if (kind == "toggle" and on) else COLORS[kind]
                if i == "delete":
                    fill = (215, 58, 49)
                d.rounded_rectangle(box, radius=10, fill=fill)
                txt = f"{label}: {'ON' if on else 'OFF'}" if kind == "toggle" else label
                tw = d.textlength(txt, font=FONT)
                d.text((x + (w - tw) / 2, y + 16), txt, fill=(255, 255, 255), font=FONT)
        d.text((60, 520), f"last action: {self.state.last_action}", fill=(60, 60, 67), font=FONT_S)
        if self.state.last_action:  # clear visible confirmation, so a model looking at the screen can tell a step happened
            d.rounded_rectangle([60, 66, 760, 104], radius=8, fill=(222, 245, 230))
            d.text((74, 70), f"Done: {self.state.last_action}", fill=(20, 110, 50), font=FONT_L)
        self._draw_animation(d, t_ms)
        self._fid += 1
        return Frame(self._fid, time.perf_counter(), img, scene=self.tree())

    def _draw_animation(self, d: ImageDraw.ImageDraw, t_ms: float) -> None:
        if self.animation == "heavy":  # every frame differs a lot
            for k in range(14):
                x = (t_ms * (0.3 + 0.07 * k) + 90 * k) % (W - 160)
                y = 560 + 16 * k
                d.rectangle([x, y, x + 140, y + 12], fill=(30 + 14 * k, 90, 200 - 10 * k))
        else:  # tiny spinner: must NOT trigger re-inference
            a = (t_ms / 8) % 360
            cx, cy = 1190, 740
            d.arc([cx - 24, cy - 24, cx + 24, cy + 24], a, a + 270, fill=(120, 120, 128), width=4)

    # --- actions ---------------------------------------------------------
    def execute(self, cmd) -> ExecResult:
        s = self.state
        if cmd.action == "click":
            wid = self._widget_at(cmd.x, cmd.y)
            s.hits.append(wid)
            s.last_action = f"click {wid or 'nothing'}"
            was_open = s.menu_open
            s.menu_open = wid == "file" and not was_open  # File toggles the menu; any other click closes it
            if wid is None:
                return ExecResult(True, None, "miss")
            kind = next(k for i, _, k, *_ in ALL_WIDGETS if i == wid)
            if kind == "field":
                s.focus = wid
            elif kind == "toggle":
                s.toggles[wid] = not s.toggles.get(wid, False)
            return ExecResult(True, wid)
        if cmd.action == "type":
            if s.focus is None:
                s.last_action = "type (no focus)"
                return ExecResult(False, None, "no focus")
            s.fields[s.focus] = s.fields.get(s.focus, "") + cmd.text
            s.last_action = f"type '{cmd.text}'"
            return ExecResult(True, s.focus)
        return ExecResult(True, None, "noop")

    def user_active(self) -> bool:
        return False
