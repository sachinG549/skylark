"""The real Mac desktop. Capture via mss (works with Screen Recording permission), element tree via the
Accessibility API, input via Quartz CGEvents. DRY-RUN BY DEFAULT: actions are logged and drawn into
results/live_last.png, nothing is clicked until you pass --live."""
from __future__ import annotations

import time
from pathlib import Path

from PIL import Image, ImageDraw

from .base import ExecResult, Frame, Node

ROLES = {"AXButton", "AXMenuItem", "AXMenuBarItem", "AXCheckBox", "AXRadioButton", "AXTextField", "AXTextArea",
         "AXLink", "AXPopUpButton", "AXTab", "AXSearchField", "AXComboBox", "AXDockItem", "AXMenuButton"}


class MacEnv:
    kind = "mac"

    def __init__(self, live: bool = False, out_dir: Path | None = None, mask=None, on_action=None):
        """mask(): screen rectangles (x, y, w, h in points, top-left origin) blanked out of every frame, so our own
        overlay never reaches the model or the change detector. on_action(x_pt, y_pt, label, kind): called for
        every action (dry run included), e.g. to draw where it clicks."""
        import mss
        self.live = live
        self.mask, self.on_action = mask, on_action
        self.out_dir = out_dir or Path("results")
        self._sct = mss.MSS() if hasattr(mss, "MSS") else mss.mss()
        self.mon = self._sct.monitors[1]
        self._fid = 0
        self._last = None
        self._agent_pos: tuple[float, float] | None = None
        self.log: list[str] = []
        self.size = (self.mon["width"], self.mon["height"])

    # -- capture -------------------------------------------------------
    def capture(self) -> Frame:
        raw = self._sct.grab(self.mon)
        img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
        if self.mask is not None:
            rects = self.mask() or []
            if rects:
                k = img.width / self.mon["width"]
                d = ImageDraw.Draw(img)
                for x, y, w, h in rects:
                    d.rectangle([x * k, y * k, (x + w) * k, (y + h) * k], fill=(128, 128, 128))
        self._fid += 1
        self._last = img
        self.size = img.size
        return Frame(self._fid, time.perf_counter(), img, scene=None)

    # -- accessibility tree -------------------------------------------
    def tree(self, max_nodes: int = 400, budget_s: float = 0.35) -> list[Node]:
        try:
            from AppKit import NSWorkspace
            from ApplicationServices import (AXIsProcessTrusted, AXUIElementCopyAttributeValue,
                                             AXUIElementCreateApplication, AXValueGetValue, kAXValueCGPointType,
                                             kAXValueCGSizeType)
        except Exception:  # noqa: BLE001
            return []
        if not AXIsProcessTrusted():
            return []
        app = NSWorkspace.sharedWorkspace().frontmostApplication()
        root = AXUIElementCreateApplication(app.processIdentifier())
        out: list[Node] = []
        t_end = time.perf_counter() + budget_s
        scale = self.size[0] / self.mon["width"]

        def attr(el, name):
            err, v = AXUIElementCopyAttributeValue(el, name, None)
            return v if err == 0 else None

        def walk(el, depth):
            if depth > 9 or len(out) >= max_nodes or time.perf_counter() > t_end:
                return
            role = attr(el, "AXRole")
            if role in ROLES:
                label = attr(el, "AXTitle") or attr(el, "AXDescription") or attr(el, "AXValue") or attr(el, "AXHelp")
                pos, sz = attr(el, "AXPosition"), attr(el, "AXSize")
                if label and pos is not None and sz is not None and isinstance(label, str):
                    _, p = AXValueGetValue(pos, kAXValueCGPointType, None)
                    _, s = AXValueGetValue(sz, kAXValueCGSizeType, None)
                    out.append(Node(label, role, (p.x * scale, p.y * scale, (p.x + s.width) * scale, (p.y + s.height) * scale),
                                    bool(attr(el, "AXEnabled") is not False)))
            for ch in attr(el, "AXChildren") or []:
                walk(ch, depth + 1)

        for w in (attr(root, "AXWindows") or []) + ([attr(root, "AXMenuBar")] if attr(root, "AXMenuBar") else []):
            walk(w, 0)
        return out

    # -- apps ------------------------------------------------------------
    APP_DIRS = ("/Applications", "/Applications/Utilities", "/System/Applications", "/System/Applications/Utilities",
                str(Path.home() / "Applications"))

    def find_app(self, name: str) -> str | None:
        """Path of the installed app whose name matches `name` ("chrome" -> Google Chrome.app), or None."""
        from ..nlu import match_label
        apps = {}
        for d in self.APP_DIRS:
            p = Path(d)
            if p.is_dir():
                for a in p.glob("*.app"):
                    apps.setdefault(a.stem, str(a))
        label, score = match_label(name, list(apps))
        return apps[label] if label and score >= 0.8 else None

    # -- input ----------------------------------------------------------
    def execute(self, cmd) -> ExecResult:
        scale = self.mon["width"] / self.size[0]  # image px -> screen points
        if cmd.action == "click":
            x, y = cmd.x * scale, cmd.y * scale
            self.log.append(f"click ({x:.0f},{y:.0f}) {cmd.target!r} via={cmd.via}")
            if self.on_action:
                self.on_action(x, y, cmd.target, "click")
            else:
                self._mark(cmd.x, cmd.y, cmd.target)
            if self.live:
                self._click(x, y)
            return ExecResult(True, cmd.target, "live" if self.live else "dry-run")
        if cmd.action == "type":
            self.log.append(f"type {cmd.text!r}")
            if self.on_action:
                self.on_action(None, None, cmd.text, "type")
            if self.live:
                self._type(cmd.text)
            return ExecResult(True, None, "live" if self.live else "dry-run")
        if cmd.action == "open":
            self.log.append(f"open {cmd.target!r}")
            if self.on_action:
                self.on_action(None, None, cmd.text, "open")
            if self.live:
                import subprocess
                subprocess.run(["/usr/bin/open", cmd.target], check=False)
            return ExecResult(True, cmd.text, "live" if self.live else "dry-run")
        return ExecResult(True, None, "noop")

    def _click(self, x: float, y: float) -> None:
        import Quartz as Q
        pt = (x, y)
        for typ in (Q.kCGEventMouseMoved, Q.kCGEventLeftMouseDown, Q.kCGEventLeftMouseUp):
            ev = Q.CGEventCreateMouseEvent(None, typ, pt, Q.kCGMouseButtonLeft)
            Q.CGEventPost(Q.kCGHIDEventTap, ev)
            time.sleep(0.01)
        self._agent_pos = pt

    def _type(self, text: str) -> None:
        import Quartz as Q
        for ch in text:
            for down in (True, False):
                ev = Q.CGEventCreateKeyboardEvent(None, 0, down)
                Q.CGEventKeyboardSetUnicodeString(ev, len(ch), ch)
                Q.CGEventPost(Q.kCGHIDEventTap, ev)
            time.sleep(0.004)

    def user_active(self) -> bool:
        """Mouse moved by the human since we last moved it -> they take priority (Skydive does the same)."""
        if not self.live or self._agent_pos is None:
            return False
        import Quartz as Q
        loc = Q.CGEventGetLocation(Q.CGEventCreate(None))
        return abs(loc.x - self._agent_pos[0]) + abs(loc.y - self._agent_pos[1]) > 12

    def _mark(self, x: float, y: float, label: str) -> None:
        if self._last is None:
            return
        img = self._last.copy()
        d = ImageDraw.Draw(img)
        r = 28
        d.ellipse([x - r, y - r, x + r, y + r], outline=(235, 104, 52), width=5)
        d.text((x + r + 6, y - 8), label, fill=(235, 104, 52))
        self.out_dir.mkdir(parents=True, exist_ok=True)
        img.save(self.out_dir / "live_last.png")
