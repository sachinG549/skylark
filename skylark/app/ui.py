"""Skylark for Mac: a native menu-bar app (AppKit through PyObjC) around the same agent the benchmark measures.

  Orb            a small floating circle with wavy rings in one colour. Hold it (or ⌃Space) to talk and release
                 to run; tap it for hands-free listening (ends after 2.5 s of quiet, or tap again). The rings
                 follow your voice while it listens, shimmer while it thinks. Drag to move, right-click for more.
  Bubble         appears beside the orb only when there is something to say: what it heard, what it did, how
                 fast. Also holds the command field when you choose "Type a command".
  Click ring     drawn exactly where it acts (blue = dry run, orange = live)
  Setup window   model, API key, one row per permission, Dry run / Live            -> setup.py
  Menu bar icon  talk, type, show, Dry run / Live, model, Setup…, log, quit

Our own windows are blanked out of every frame the agent captures (MacEnv mask), so the model never sees them and
they never count as "the screen changed".
"""
from __future__ import annotations

import math
import os
import subprocess
import threading
import time
from pathlib import Path

import objc
import Quartz  # noqa: F401 - registers CGColorRef so layer colours bridge correctly
from AppKit import (
    NSAlert, NSAlertFirstButtonReturn, NSApp, NSAppearance, NSApplication, NSApplicationActivationPolicyAccessory,
    NSBackingStoreBuffered, NSBezierPath, NSButton, NSColor, NSEvent, NSEventMaskKeyDown, NSEventMaskKeyUp,
    NSEventModifierFlagCommand, NSEventModifierFlagControl, NSEventModifierFlagOption, NSEventModifierFlagShift,
    NSFloatingWindowLevel, NSFocusRingTypeNone, NSFont, NSFontAttributeName, NSForegroundColorAttributeName,
    NSGradient, NSImage, NSImageSymbolConfiguration, NSMakeRect, NSMenu, NSMenuItem, NSPanel, NSScreen,
    NSStatusBar, NSStatusWindowLevel, NSTextField, NSTimer, NSVariableStatusItemLength, NSView, NSVisualEffectView,
    NSWindow, NSWindowCollectionBehaviorCanJoinAllSpaces, NSWindowCollectionBehaviorFullScreenAuxiliary,
    NSWindowCollectionBehaviorStationary, NSWindowStyleMaskBorderless, NSWindowStyleMaskNonactivatingPanel,
    NSWorkspace,
)
from Foundation import NSDistributedNotificationCenter, NSObject, NSString
from PyObjCTools import AppHelper

from .runner import AgentRunner
from .settings import MODELS, Settings
from .setup import SetupController, ax_ok, needs_setup, screen_ok

ORB = 132            # orb window size (the circle itself is ~48 px; the rest is room for the waves)
BW = 340             # bubble width
BH, BH_FIELD = 104, 148
HOLD_S = 0.28        # pressed at least this long = push to talk; shorter = tap (hands-free)
BLUE = (0.27, 0.56, 1.0)
LOG = Path.home() / "Library" / "Logs" / "Skylark.log"
DRY_HELP = "Dry run: it shows a ring where it would click and touches nothing."
LIVE_HELP = "Live: it really clicks and types. Move the mouse or press Esc to stop it."
HOW = "Hold the orb (or ⌃Space) and talk, release to run. Tap for hands-free."


def rgb(r, g, b, a=1.0):
    return NSColor.colorWithSRGBRed_green_blue_alpha_(r, g, b, a)


def symbol(name: str, desc: str = ""):
    img = NSImage.imageWithSystemSymbolName_accessibilityDescription_(name, desc)
    if img is not None:
        img.setTemplate_(True)
    return img


def white_symbol(name: str, size: float):
    img = NSImage.imageWithSystemSymbolName_accessibilityDescription_(name, name)
    if img is None:
        return None
    cfg = NSImageSymbolConfiguration.configurationWithPointSize_weight_(size, 0.4)
    cfg = cfg.configurationByApplyingConfiguration_(
        NSImageSymbolConfiguration.configurationWithPaletteColors_([NSColor.whiteColor()]))
    return img.imageWithSymbolConfiguration_(cfg)


def label(text, size=12, weight=0.0, color=None, wrap=False):
    f = NSTextField.wrappingLabelWithString_(text) if wrap else NSTextField.labelWithString_(text)
    f.setFont_(NSFont.systemFontOfSize_weight_(size, weight))
    f.setTextColor_(color or NSColor.labelColor())
    f.setSelectable_(False)
    return f


def panel(rect, level=NSFloatingWindowLevel):
    p = KeyPanel.alloc().initWithContentRect_styleMask_backing_defer_(
        rect, NSWindowStyleMaskBorderless | NSWindowStyleMaskNonactivatingPanel, NSBackingStoreBuffered, False)
    p.setLevel_(level)
    p.setOpaque_(False)
    p.setBackgroundColor_(NSColor.clearColor())
    p.setHidesOnDeactivate_(False)
    p.setCollectionBehavior_(NSWindowCollectionBehaviorCanJoinAllSpaces | NSWindowCollectionBehaviorFullScreenAuxiliary)
    return p


class KeyPanel(NSPanel):
    def canBecomeKeyWindow(self):
        return True


class FlippedFX(NSVisualEffectView):
    def isFlipped(self):
        return True


class OrbView(NSView):
    """The orb: a soft blue core with three wavy rings. Owner handles presses (hold / tap / drag)."""

    def initWithFrame_(self, frame):
        self = objc.super(OrbView, self).initWithFrame_(frame)
        if self is None:
            return None
        self.state, self.level, self.target, self.t = "idle", 0.0, 0.0, 0.0
        self.owner = None
        self.down = None  # (mouse x, y, window x, y, time)
        self.dragged = False
        self.icons = {}
        return self

    def acceptsFirstMouse_(self, event):
        return True

    @objc.python_method
    def tick(self):
        self.t += 1 / 60
        self.target *= 0.92
        self.level += (self.target - self.level) * 0.25
        self.setNeedsDisplay_(True)

    @objc.python_method
    def icon(self, name):
        if name not in self.icons:
            self.icons[name] = white_symbol(name, 17)
        return self.icons[name]

    def drawRect_(self, rect):
        w = self.bounds().size.width
        cx = cy = w / 2
        st, t, lvl = self.state, self.t, self.level
        listening = st == "listening"
        thinking = st in ("thinking", "loading", "watching")
        for i in range(3):
            R = 29 + 8 * i
            if listening:
                amp = (1.6 + 10 * lvl) * (1 - 0.25 * i)
            elif thinking:
                amp = 2.6 - 0.5 * i
            else:
                amp = 1.1 + 0.6 * math.sin(t * 1.4 + i)
            k = 3 + 2 * i
            ph = t * (1.6 - 0.35 * i) * (1 if i % 2 == 0 else -1) + (t * 3.5 if thinking else 0)
            path = NSBezierPath.bezierPath()
            for j in range(97):
                a = 2 * math.pi * j / 96
                r = R + amp * math.sin(k * a + ph) + 0.45 * amp * math.sin((k + 3) * a - 1.3 * ph)
                pt = (cx + r * math.cos(a), cy + r * math.sin(a))
                if j == 0:
                    path.moveToPoint_(pt)
                else:
                    path.lineToPoint_(pt)
            path.closePath()
            path.setLineWidth_(2.2 - 0.5 * i)
            alpha = (0.9, 0.55, 0.3)[i] * (0.75 if st == "idle" else 1.0)
            rgb(*BLUE, alpha).setStroke()
            path.stroke()
        core = 22 + (3.5 * lvl if listening else 0) + (1.5 * math.sin(t * 6) if st == "acting" else 0)
        disc = NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(cx - core, cy - core, 2 * core, 2 * core))
        g = NSGradient.alloc().initWithStartingColor_endingColor_(rgb(0.45, 0.70, 1.0), rgb(0.16, 0.42, 0.95))
        g.drawInBezierPath_angle_(disc, -90)
        name = {"thinking": "ellipsis", "loading": "ellipsis", "watching": "ellipsis", "acting": "cursorarrow.rays",
                "done": "checkmark", "error": "exclamationmark", "setup": "gearshape.fill"}.get(st, "mic.fill")
        img = self.icon(name)
        if img is not None:
            s = img.size()
            img.drawInRect_(NSMakeRect(cx - s.width / 2, cy - s.height / 2, s.width, s.height))

    # --- presses: hold = push to talk, tap = hands-free, drag = move
    def mouseDown_(self, event):
        m = NSEvent.mouseLocation()
        o = self.window().frame().origin
        self.down = (m.x, m.y, o.x, o.y, time.monotonic())
        self.dragged = False
        self.owner.orb_pressed()

    def mouseDragged_(self, event):
        if self.down is None:
            return
        m = NSEvent.mouseLocation()
        dx, dy = m.x - self.down[0], m.y - self.down[1]
        if abs(dx) + abs(dy) > 4:
            self.dragged = True
        if self.dragged:
            self.window().setFrameOrigin_((self.down[2] + dx, self.down[3] + dy))
            self.owner.orb_moved()

    def mouseUp_(self, event):
        held = self.down is not None and time.monotonic() - self.down[4] >= HOLD_S
        self.down = None
        self.owner.orb_released(self.dragged, held)

    def rightMouseDown_(self, event):
        NSMenu.popUpContextMenu_withEvent_forView_(self.owner.orb_menu(), event, self)


class RingView(NSView):
    def initWithFrame_(self, frame):
        self = objc.super(RingView, self).initWithFrame_(frame)
        if self is None:
            return None
        self.p, self.text, self.live = 0.0, "", False
        return self

    def drawRect_(self, rect):
        c = (1.0, 0.55, 0.2) if self.live else (0.25, 0.6, 1.0)
        a = max(0.0, 1.0 - self.p)
        cx, cy = 130.0, 74.0
        for k, (r0, w) in enumerate(((16.0, 4.0), (8.0, 2.0))):
            r = r0 + (22.0 if k == 0 else 8.0) * self.p
            path = NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(cx - r, cy - r, 2 * r, 2 * r))
            path.setLineWidth_(w)
            rgb(*c, a).setStroke()
            path.stroke()
        dot = NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(cx - 3, cy - 3, 6, 6))
        rgb(*c, a).setFill()
        dot.fill()
        if self.text:
            attrs = {NSFontAttributeName: NSFont.systemFontOfSize_weight_(12, 0.4),
                     NSForegroundColorAttributeName: rgb(1, 1, 1, a)}
            s = NSString.stringWithString_(self.text[:34])
            size = s.sizeWithAttributes_(attrs)
            bg = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
                NSMakeRect(cx - size.width / 2 - 6, 8, size.width + 12, size.height + 6), 7, 7)
            rgb(0.1, 0.1, 0.12, 0.85 * a).setFill()
            bg.fill()
            s.drawAtPoint_withAttributes_((cx - size.width / 2, 11), attrs)


class AppDelegate(NSObject):
    # ------------------------------------------------------------------ launch
    def applicationDidFinishLaunching_(self, note):
        self.app_icon = None
        for icon in (Path.home() / "Applications/Skylark.app/Contents/Resources/Skylark.icns",
                     Path.home() / ".skylark/Skylark.icns"):
            if icon.exists():
                img = NSImage.alloc().initWithContentsOfFile_(str(icon))
                if img is not None:
                    NSApp.setApplicationIconImage_(img)
                    self.app_icon = img
                break
        self.settings = Settings.load()
        self.mask_rects: list[tuple] = []
        self.se_t = None
        self.kind = None          # None | "mic" | "typed"
        self.hold = False         # this mic turn is push to talk
        self.pressing = False
        self.press_token = 0
        self.key_down_t = None
        self.hide_token = 0
        self.typing = False
        self.ax_was = ax_ok()
        self.runner = AgentRunner(self.emit, self.mask, self.on_action)
        self.setup = SetupController.alloc().initWithOwner_(self)
        self.build_main_menu()
        self.build_status_item()
        self.build_orb()
        self.build_bubble()
        self.build_ring()
        self.install_hotkeys()
        self.orb_win.orderFrontRegardless()
        self.anim = NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
            1 / 60, self, "animate:", None, True)
        self.show_idle(announce=True)
        NSDistributedNotificationCenter.defaultCenter().addObserver_selector_name_object_(
            self, "reopened:", "ai.skylark.show", None)
        threading.Thread(target=self.preload_speech, daemon=True).start()
        if os.environ.get("SKYLARK_AUTOTEST_SAVEKEY"):  # self-test: save a key through the Setup window
            def save():
                self.setup.show()
                self.setup.key_field.setStringValue_(os.environ["SKYLARK_AUTOTEST_SAVEKEY"])
                self.setup.saveKey_(None)
            AppHelper.callLater(1.5, save)
        elif os.environ.get("SKYLARK_AUTOTEST_HOLD"):  # self-test: press and hold the orb, release after 1.5 s
            def press():
                self.orb.dragged = False
                self.orb_pressed()
                AppHelper.callLater(1.5, lambda: self.orb_released(False, True))
            AppHelper.callLater(2.0, press)
        elif os.environ.get("SKYLARK_AUTOTEST_PASTE"):  # self-test: a real ⌘V keystroke into both text fields
            AppHelper.callLater(1.5, self.paste_test)
        elif os.environ.get("SKYLARK_AUTOTEST_WAV"):  # self-test of the voice path with a recording
            AppHelper.callLater(2.0, lambda: self.start_mic(hold=False))
        elif os.environ.get("SKYLARK_AUTOTEST"):  # self-test: type a command like a user would
            AppHelper.callLater(2.0, self.autotest, os.environ["SKYLARK_AUTOTEST"])
        elif os.environ.get("SKYLARK_SHOW_SETUP") or needs_setup(self.settings):
            AppHelper.callLater(0.3, self.setup.show)

    @objc.python_method
    def preload_speech(self):
        try:
            from ..mic import preload
            preload()
        except Exception:  # noqa: BLE001 - voice is optional; the bubble explains when it is missing
            pass

    def reopened_(self, note):
        """Opened again from Finder / Spotlight / the Dock while running: bring the orb (or Setup) forward."""
        self.orb_win.orderFrontRegardless()
        self.show_idle(announce=True)
        self.update_mask()
        if needs_setup(self.settings):
            self.setup.show()

    def applicationShouldHandleReopen_hasVisibleWindows_(self, app, visible):
        self.reopened_(None)
        return True

    # ------------------------------------------------------------------ menus
    @objc.python_method
    def build_main_menu(self):
        """A menu-bar-only app still needs an Edit menu: ⌘V / ⌘C / ⌘X / ⌘A / ⌘Z in text fields are that menu's
        key equivalents, so without it paste silently does nothing."""
        main = NSMenu.alloc().init()
        app_item = NSMenuItem.alloc().init()
        main.addItem_(app_item)
        app_menu = NSMenu.alloc().init()
        app_menu.addItemWithTitle_action_keyEquivalent_("Quit Skylark", "terminate:", "q")
        app_item.setSubmenu_(app_menu)
        edit_item = NSMenuItem.alloc().init()
        main.addItem_(edit_item)
        edit = NSMenu.alloc().initWithTitle_("Edit")
        for title, action, key in (("Undo", "undo:", "z"), ("Redo", "redo:", "Z"), (None, None, None),
                                   ("Cut", "cut:", "x"), ("Copy", "copy:", "c"), ("Paste", "paste:", "v"),
                                   ("Select All", "selectAll:", "a")):
            if title is None:
                edit.addItem_(NSMenuItem.separatorItem())
            else:
                edit.addItemWithTitle_action_keyEquivalent_(title, action, key)
        edit_item.setSubmenu_(edit)
        NSApp.setMainMenu_(main)

    @objc.python_method
    def build_status_item(self):
        self.item = NSStatusBar.systemStatusBar().statusItemWithLength_(NSVariableStatusItemLength)
        self.item.button().setImage_(symbol("waveform.circle", "Skylark"))
        self.item.button().setToolTip_("Skylark")
        self.menu = NSMenu.alloc().init()
        self.menu.setAutoenablesItems_(False)
        self.item.setMenu_(self.menu)
        self.rebuild_menu()

    @objc.python_method
    def add(self, menu, title, action, key="", state=None):
        it = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(title, action, key)
        it.setTarget_(self)
        if state is not None:
            it.setState_(1 if state else 0)
        menu.addItem_(it)
        return it

    @objc.python_method
    def fill_menu(self, m, full=True):
        m.removeAllItems()
        self.add(m, "Talk (tap ⌃Space, or hold it)", "talkMenu:")
        self.add(m, "Type a command…", "typeCommand:")
        self.add(m, "Stop (Esc)", "stop:")
        m.addItem_(NSMenuItem.separatorItem())
        self.add(m, "Dry run (safe: only shows where it would click)", "setDry:", state=not self.settings.live)
        self.add(m, "Live (really clicks and types)", "setLive:", state=self.settings.live)
        if full:
            models = NSMenu.alloc().init()
            for i, (prov, title) in enumerate(MODELS):
                self.add(models, title, "pickModel:", state=(prov == self.settings.provider)).setTag_(i)
            mi = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_("Model", None, "")
            mi.setSubmenu_(models)
            m.addItem_(mi)
        m.addItem_(NSMenuItem.separatorItem())
        self.add(m, "Setup: API key and permissions…", "openSetup:", ",")
        if full:
            self.add(m, "Show Skylark", "showOrb:")
            self.add(m, "Open log", "openLog:")
        else:
            self.add(m, "Hide Skylark", "hideOrb:")
        m.addItem_(NSMenuItem.separatorItem())
        self.add(m, "Quit Skylark", "quit:", "q" if full else "")

    @objc.python_method
    def rebuild_menu(self):
        self.fill_menu(self.menu, full=True)

    @objc.python_method
    def orb_menu(self):
        m = NSMenu.alloc().init()
        m.setAutoenablesItems_(False)
        self.fill_menu(m, full=False)
        return m

    # ------------------------------------------------------------------ windows
    @objc.python_method
    def build_orb(self):
        sf = NSScreen.mainScreen().visibleFrame()
        rect = NSMakeRect(sf.origin.x + sf.size.width - ORB - 8, sf.origin.y + sf.size.height - ORB - 90, ORB, ORB)
        w = panel(rect, NSStatusWindowLevel)
        w.setHasShadow_(False)
        w.setDelegate_(self)
        v = OrbView.alloc().initWithFrame_(NSMakeRect(0, 0, ORB, ORB))
        v.owner = self
        v.setToolTip_(HOW)
        w.setContentView_(v)
        self.orb_win, self.orb = w, v

    @objc.python_method
    def build_bubble(self):
        p = panel(NSMakeRect(0, 0, BW, BH), NSStatusWindowLevel)
        p.setHasShadow_(True)
        p.setAppearance_(NSAppearance.appearanceNamed_("NSAppearanceNameVibrantDark"))
        fx = FlippedFX.alloc().initWithFrame_(NSMakeRect(0, 0, BW, BH))
        fx.setMaterial_(13)
        fx.setBlendingMode_(0)
        fx.setState_(1)
        fx.setWantsLayer_(True)
        fx.layer().setCornerRadius_(14)
        fx.layer().setMasksToBounds_(True)
        fx.setAutoresizingMask_(2 | 16)  # width + height sizable
        p.setContentView_(fx)
        self.state_lbl = label("", 13, 0.6)
        self.state_lbl.setFrame_(NSMakeRect(16, 12, BW - 32, 18))
        self.state_lbl.setLineBreakMode_(4)
        fx.addSubview_(self.state_lbl)
        self.transcript = label("", 14, 0.0, NSColor.labelColor(), wrap=True)
        self.transcript.setFrame_(NSMakeRect(16, 33, BW - 32, 36))
        self.transcript.setMaximumNumberOfLines_(2)
        fx.addSubview_(self.transcript)
        self.detail = label("", 11.5, 0.0, NSColor.secondaryLabelColor(), wrap=True)
        self.detail.setFrame_(NSMakeRect(16, 68, BW - 32, 30))
        self.detail.setMaximumNumberOfLines_(2)
        fx.addSubview_(self.detail)
        self.field = NSTextField.alloc().initWithFrame_(NSMakeRect(14, 104, BW - 28 - 70, 30))
        self.field.setPlaceholderString_("Type a command, e.g. click Save")
        self.field.setFont_(NSFont.systemFontOfSize_(13.5))
        self.field.setBezelStyle_(1)
        self.field.setFocusRingType_(NSFocusRingTypeNone)
        self.field.setDelegate_(self)
        self.field.setTarget_(self)
        self.field.setAction_("submitField:")
        fx.addSubview_(self.field)
        self.run_btn = NSButton.alloc().initWithFrame_(NSMakeRect(BW - 14 - 64, 102, 64, 34))
        self.run_btn.setBezelStyle_(1)
        self.run_btn.setTitle_("Run")
        self.run_btn.setImage_(symbol("return", "Run"))
        self.run_btn.setImagePosition_(2)
        self.run_btn.setTarget_(self)
        self.run_btn.setAction_("submitField:")
        fx.addSubview_(self.run_btn)
        self.bubble = p
        self.set_typing(False)

    @objc.python_method
    def build_ring(self):
        w = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            NSMakeRect(0, 0, 260, 120), NSWindowStyleMaskBorderless, NSBackingStoreBuffered, False)
        w.setOpaque_(False)
        w.setBackgroundColor_(NSColor.clearColor())
        w.setIgnoresMouseEvents_(True)
        w.setHasShadow_(False)
        w.setLevel_(NSStatusWindowLevel + 1)
        w.setCollectionBehavior_(NSWindowCollectionBehaviorCanJoinAllSpaces | NSWindowCollectionBehaviorStationary
                                 | NSWindowCollectionBehaviorFullScreenAuxiliary)
        self.ring_view = RingView.alloc().initWithFrame_(NSMakeRect(0, 0, 260, 120))
        w.setContentView_(self.ring_view)
        self.ring = w
        self.ring_timer = None

    def animate_(self, timer):
        if self.orb_win.isVisible():
            self.orb.tick()

    # ------------------------------------------------------------------ bubble
    @objc.python_method
    def set_typing(self, on: bool):
        self.typing = on
        self.field.setHidden_(not on)
        self.run_btn.setHidden_(not on)
        self.place_bubble(BH_FIELD if on else BH)

    @objc.python_method
    def place_bubble(self, h=None):
        h = h or self.bubble.frame().size.height
        o = self.orb_win.frame()
        sf = (self.orb_win.screen() or NSScreen.mainScreen()).visibleFrame()
        gap = ORB / 2 - 54  # the outer ring reaches ~48 px from the centre
        x = o.origin.x + gap - BW if o.origin.x + gap - BW > sf.origin.x else o.origin.x + ORB - gap
        y = min(max(o.origin.y + ORB / 2 - h / 2, sf.origin.y + 4), sf.origin.y + sf.size.height - h - 4)
        self.bubble.setFrame_display_(NSMakeRect(x, y, BW, h), True)
        self.update_mask()

    @objc.python_method
    def say(self, title=None, body=None, detail=None, linger=None):
        """Show the bubble with these lines. linger: seconds before it hides itself (None = stays)."""
        if title is not None:
            self.state_lbl.setStringValue_(title)
        if body is not None:
            self.transcript.setStringValue_(body)
        if detail is not None:
            self.detail.setStringValue_(detail)
        if not self.bubble.isVisible():
            self.place_bubble()
            self.bubble.orderFrontRegardless()
            self.update_mask()
        self.hide_token += 1
        if linger:
            tok = self.hide_token
            AppHelper.callLater(linger, lambda: self.hide_bubble(tok))

    @objc.python_method
    def hide_bubble(self, token=None):
        if token is not None and token != self.hide_token:
            return
        if self.typing or self.kind is not None:
            return
        self.bubble.orderOut_(None)
        self.update_mask()

    @objc.python_method
    def set_state(self, state, text, **kw):
        self.orb.state = state
        mode = "" if state in ("setup",) else ("  ·  Live" if self.settings.live else "  ·  Dry run")
        self.say(title=text + mode, **kw)

    @objc.python_method
    def show_idle(self, announce=False):
        self.orb.state = "idle"
        if needs_setup(self.settings) and self.settings.welcomed:
            self.orb.state = "setup"
            self.say("Finish setup to start", "Add your API key and allow screen access.",
                     "Right-click the orb ▸ Setup…  (or tap the orb)")
            return
        if announce:
            self.say("Skylark  ·  " + ("Live" if self.settings.live else "Dry run"), HOW,
                     LIVE_HELP if self.settings.live else DRY_HELP, linger=6)

    # ------------------------------------------------------------------ hotkeys
    @objc.python_method
    def install_hotkeys(self):
        def down(ev):
            flags = ev.modifierFlags()
            ctrl = bool(flags & NSEventModifierFlagControl)
            others = flags & (NSEventModifierFlagCommand | NSEventModifierFlagOption | NSEventModifierFlagShift)
            if ev.keyCode() == 49 and ctrl and not others:      # ⌃Space
                if not ev.isARepeat():
                    AppHelper.callAfter(self.key_pressed)
                return True
            if ev.keyCode() == 53 and (self.runner.busy or self.typing):  # Esc
                AppHelper.callAfter(self.stop_, None)
                return True
            return False

        def up(ev):
            if ev.keyCode() == 49 and self.key_down_t is not None:
                AppHelper.callAfter(self.key_released)
                return True
            return False
        for mon in getattr(self, "monitors", []):
            NSEvent.removeMonitor_(mon)
        self.monitors = [
            NSEvent.addGlobalMonitorForEventsMatchingMask_handler_(NSEventMaskKeyDown, lambda e: down(e) and None),
            NSEvent.addGlobalMonitorForEventsMatchingMask_handler_(NSEventMaskKeyUp, lambda e: up(e) and None),
            NSEvent.addLocalMonitorForEventsMatchingMask_handler_(NSEventMaskKeyDown, lambda e: None if down(e) else e),
            NSEvent.addLocalMonitorForEventsMatchingMask_handler_(NSEventMaskKeyUp, lambda e: None if up(e) else e),
        ]

    @objc.python_method
    def key_pressed(self):
        if not self.orb_win.isVisible():
            self.orb_win.orderFrontRegardless()
        if self.kind == "mic":          # already listening: this press ends the turn
            self.runner.end_speech()
            self.key_down_t = None
            return
        self.key_down_t = time.monotonic()
        self.start_mic(hold=True)       # becomes hands-free if the key is released quickly

    @objc.python_method
    def key_released(self):
        t0, self.key_down_t = self.key_down_t, None
        if t0 is None or self.kind != "mic":
            return
        if time.monotonic() - t0 >= HOLD_S:
            self.runner.end_speech()    # push to talk: released = run
        else:
            self.go_hands_free()

    # ------------------------------------------------------------------ orb presses
    @objc.python_method
    def orb_pressed(self):
        self.pressing = True
        self.press_token += 1
        tok = self.press_token
        AppHelper.callLater(HOLD_S, lambda: self.orb_hold_check(tok))

    @objc.python_method
    def orb_hold_check(self, tok):
        if self.pressing and tok == self.press_token and not self.orb.dragged and self.kind is None:
            self.start_mic(hold=True)

    @objc.python_method
    def orb_released(self, dragged, held):
        self.pressing = False
        if dragged:
            return
        if held and self.kind == "mic" and self.hold:
            self.runner.end_speech()        # push to talk: released = run
        elif not held:
            if self.kind == "mic":
                self.runner.end_speech()    # tap while listening = done talking
            elif self.kind is None:
                self.start_mic(hold=False)  # tap = hands-free listening

    @objc.python_method
    def orb_moved(self):
        self.place_bubble()

    def windowDidMove_(self, note):
        self.place_bubble()

    # ------------------------------------------------------------------ talking / typing
    @objc.python_method
    def level(self, v):
        AppHelper.callAfter(self.set_level, v)

    @objc.python_method
    def set_level(self, v):
        self.orb.target = max(self.orb.target, v)

    @objc.python_method
    def start_mic(self, hold: bool):
        if self.runner.busy or not self.ready_to_run():
            return
        self.kind, self.hold = "mic", hold
        self.se_t = None
        self.set_typing(False)
        self.set_state("listening", "Listening…" if hold else "Listening (hands-free)…", body="…",
                       detail="Release to run." if hold else "Pause for 2.5 s or tap the orb when you're done.")
        if not self.runner.start("mic", hold=hold, on_level=self.level):
            self.kind = None

    @objc.python_method
    def go_hands_free(self):
        """A quick tap of ⌃Space: keep listening until a pause, instead of until release."""
        self.hold = False
        self.runner.set_hands_free()
        self.say(detail="Pause for 2.5 s or press ⌃Space again when you're done.")

    def talkMenu_(self, sender):
        if self.kind == "mic":
            self.runner.end_speech()
        else:
            self.start_mic(hold=False)

    def typeCommand_(self, sender):
        if not self.orb_win.isVisible():
            self.orb_win.orderFrontRegardless()
        self.set_typing(True)
        self.say(title="Type a command" + ("  ·  Live" if self.settings.live else "  ·  Dry run"),
                 body="", detail="e.g. “click Save”, “open Chrome”, “type hello into search”")
        self.bubble.makeKeyAndOrderFront_(None)
        self.bubble.makeFirstResponder_(self.field)

    def stop_(self, sender):
        self.runner.stop()
        if self.typing and not self.runner.busy:
            self.set_typing(False)
            self.hide_bubble()

    @objc.python_method
    def ready_to_run(self) -> bool:
        testing = any(os.environ.get(k) for k in ("SKYLARK_AUTOTEST", "SKYLARK_AUTOTEST_WAV"))
        if needs_setup(self.settings) and not testing:
            self.show_idle()
            self.setup.show()
            return False
        if not screen_ok():
            self.set_state("setup", "Skylark can't see the screen yet",
                           detail="Allow Screen Recording in Setup, then quit and reopen Skylark.")
            self.setup.show()
            return False
        return True

    def controlTextDidChange_(self, note):
        text = self.field.stringValue()
        if self.kind == "mic":
            return
        if not self.runner.busy and text.strip():
            if not self.ready_to_run():
                return
            self.kind = "typed"
            self.se_t = None
            if not self.runner.start("typed"):
                self.kind = None
                return
        self.runner.edit(text)

    def submitField_(self, sender):
        text = self.field.stringValue().strip()
        if not text:
            return
        if not self.runner.busy:
            if not self.ready_to_run():
                return
            self.kind = "typed"
            self.se_t = None
            if not self.runner.start("typed"):
                self.kind = None
                return
            self.runner.edit(text)
        self.runner.submit(text)
        self.set_typing(False)
        self.say(body=f"“{text}”", detail="")
        self.bubble.makeFirstResponder_(None)
        front = NSWorkspace.sharedWorkspace().frontmostApplication()  # keyboard focus back to the target app
        if front is not None and front.processIdentifier() != os.getpid():
            front.activateWithOptions_(0)

    # ------------------------------------------------------------------ owner hooks (setup window)
    @objc.python_method
    def settings_changed(self):
        self.settings = Settings.load()
        self.rebuild_menu()
        if not self.runner.busy:
            self.show_idle()

    @objc.python_method
    def permissions_changed(self):
        ax = ax_ok()
        if ax != self.ax_was:  # Accessibility just granted: re-arm the global ⌃Space / Esc monitors
            self.ax_was = ax
            self.install_hotkeys()

    @objc.python_method
    def setup_closed(self):
        self.settings_changed()
        self.orb_win.orderFrontRegardless()
        self.show_idle(announce=True)

    # ------------------------------------------------------------------ mask / ring
    @objc.python_method
    def mask(self):
        return list(self.mask_rects)

    @objc.python_method
    def update_mask(self):
        rects = []
        full_h = NSScreen.screens()[0].frame().size.height
        for win in (getattr(self, "orb_win", None), getattr(self, "bubble", None), getattr(self, "ring", None)):
            if win is not None and win.isVisible():
                f = win.frame()
                rects.append((f.origin.x - 4, full_h - f.origin.y - f.size.height - 4, f.size.width + 8, f.size.height + 8))
        self.mask_rects = rects

    @objc.python_method
    def on_action(self, x, y, text, kind):
        AppHelper.callAfter(self.show_ring, x, y, text, kind)

    @objc.python_method
    def show_ring(self, x, y, text, kind):
        if kind != "click" or x is None:
            return
        full_h = NSScreen.screens()[0].frame().size.height
        self.ring.setFrameOrigin_((x - 130, full_h - y - 74))
        self.ring_view.p, self.ring_view.live = 0.0, self.settings.live
        self.ring_view.text = ("" if self.settings.live else "would click: ") + (text or "")
        self.ring_view.setNeedsDisplay_(True)
        self.ring.orderFrontRegardless()
        self.update_mask()
        if self.ring_timer:
            self.ring_timer.invalidate()
        self.ring_t = 0
        self.ring_timer = NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
            1 / 60, self, "tickRing:", None, True)

    def tickRing_(self, timer):
        self.ring_t += 1
        self.ring_view.p = 0.0 if self.ring_t < 50 else min(1.0, (self.ring_t - 50) / 45)
        self.ring_view.setNeedsDisplay_(True)
        if self.ring_view.p >= 1.0:
            timer.invalidate()
            self.ring_timer = None
            self.ring.orderOut_(None)
            self.update_mask()

    # ------------------------------------------------------------------ agent events (worker thread -> main)
    @objc.python_method
    def emit(self, name, data):
        AppHelper.callAfter(self.on_event, name, data)

    @objc.python_method
    def on_event(self, name, d):
        if os.environ.get("SKYLARK_TRACE"):
            print("EVENT", name, {k: v for k, v in d.items() if k in ("state", "text", "actions", "transcript")},
                  "| bubble:", self.state_lbl.stringValue(), flush=True)
        if name == "status":
            if d["state"] == "loading":
                self.set_state("loading", d["text"])
            elif d["state"] == "listening":
                self.set_state("listening", "Listening…" if self.hold else "Listening (hands-free)…",
                               detail="Release to run." if self.hold else
                               "Pause for 2.5 s or tap the orb when you're done.")
            elif d["state"] == "watching":
                self.orb.state = "watching"
        elif name == "transcript":
            if d["text"]:
                self.say(body=f"“{d['text']}”")
        elif name == "speech_end":
            self.se_t = d["t"]
        elif name == "final":
            self.set_state("thinking", "Thinking…", detail="")
        elif name == "restart":
            self.say(detail="The screen changed, so it is re-planning on the new screen…")
        elif name == "stale":
            self.say(detail="The target moved: re-aiming before clicking…")
        elif name == "confirm_wait":
            self.say(detail=f"“{d.get('target', '')}” looks risky: waiting 2.5 s. Press Esc to cancel.")
        elif name == "continue":
            self.set_state("thinking", "Waiting for the screen, then the next step…")
        elif name == "exec":
            ms = d["t"] - self.se_t if self.se_t is not None else None
            via = {"index": "from the screen map", "tree": "via accessibility", "model": "from the model",
                   "instant": "instant, no model"}.get(d.get("via"), "")
            verb = {"click": "Clicked" if self.settings.live else "Would click",
                    "type": "Typed" if self.settings.live else "Would type",
                    "open": "Opened" if self.settings.live else "Would open"}.get(d.get("action"), d.get("action"))
            self.set_state("acting", f"{verb} “{(d.get('target') or '')[:28]}”",
                           detail=f"{ms:.0f} ms after you finished  ·  {via}" if ms is not None else via)
        elif name == "user_override":
            self.set_state("stopped", "You moved the mouse, so it stopped", linger=5)
        elif name == "finished":
            self.finished(d)
        elif name == "error":
            self.kind = None
            t = d["text"]
            if "rejected" in t.lower() or "401" in t:
                self.set_state("error", "Your API key was rejected",
                               detail="Paste a new one in Setup (a Claude key starts with sk-ant-).")
                self.setup.show()
            elif "api key" in t.lower():
                self.set_state("setup", "Add your API key first", detail="Setup is open: paste it and press Save.")
                self.setup.show()
            elif "speech package" in t.lower() or "faster_whisper" in t.lower():
                self.set_state("error", "Voice isn't installed", detail="Run ./install-app.sh, or type a command.")
            else:
                self.set_state("error", "Something went wrong", detail=t[:200], linger=10)
        elif name == "stopped":
            self.kind = None
            self.set_state("idle", "Stopped", linger=3)

    @objc.python_method
    def finished(self, d):
        self.kind = None
        self.field.setStringValue_("")
        n = d["calls"]
        cost = f" · ${d['cost']:.4f}" if d.get("cost") else ""
        if d["actions"]:
            first = f"first {d['first_ms']:.0f} ms after you finished" if d.get("first_ms") is not None else ""
            self.set_state("done", "Done" if self.settings.live else "Done (dry run: nothing was touched)",
                           detail=f"{d['actions']} action{'s' if d['actions'] > 1 else ''}"
                                  + (f", {first}" if first else "") + f" · {n} model call{'' if n == 1 else 's'}{cost}",
                           linger=7)
        elif d.get("error"):
            self.set_state("error", "The model call failed", detail=d["error"][:160], linger=10)
        elif not d.get("transcript"):
            self.set_state("idle", "Didn't hear anything", body="",
                           detail="Hold the orb (or ⌃Space) while you talk, then let go.", linger=6)
        elif d["gave_up"] or d["steps"]:
            self.set_state("error", "Couldn't find that on the screen",
                           detail="Make sure it is visible, and name it as written (e.g. “click Save”).", linger=10)
        else:
            self.set_state("error", "Not sure what to do",
                           detail="Try “click <button>”, “type <text> into <field>” or “open <app>”.", linger=10)
        AppHelper.callLater(1.2, lambda: setattr(self.orb, "state", "idle") if self.kind is None else None)

    # ------------------------------------------------------------------ menu actions
    def hideOrb_(self, sender):
        self.orb_win.orderOut_(None)
        self.bubble.orderOut_(None)
        self.update_mask()

    def showOrb_(self, sender):
        self.orb_win.orderFrontRegardless()
        self.show_idle(announce=True)
        self.update_mask()

    def setDry_(self, sender):
        self.settings.live = False
        self.settings.save()
        self.settings_changed()
        self.show_idle(announce=True)

    def setLive_(self, sender):
        if not ax_ok():
            self.set_state("setup", "Live needs Accessibility", detail="Allow it in Setup, then switch to Live.")
            self.setup.show()
            return
        if self.alert("Switch to Live?", "Skylark will really move the mouse and type. Move the mouse or press Esc "
                      "to stop it at any time. Risky targets (Delete…) wait 2.5 s first.", ["Go Live", "Cancel"]) != 0:
            return
        self.settings.live = True
        self.settings.save()
        self.settings_changed()
        self.show_idle(announce=True)

    def pickModel_(self, sender):
        self.settings.provider = MODELS[sender.tag()][0]
        self.settings.save()
        self.settings_changed()
        if needs_setup(self.settings):
            self.setup.show()

    def openSetup_(self, sender):
        self.setup.show()

    def openLog_(self, sender):
        LOG.parent.mkdir(parents=True, exist_ok=True)
        LOG.touch()
        subprocess.run(["/usr/bin/open", "-a", "Console", str(LOG)])

    def quit_(self, sender):
        self.runner.stop()
        NSApp.terminate_(None)

    @objc.python_method
    def alert(self, title, text, buttons) -> int:
        NSApp.activateIgnoringOtherApps_(True)
        a = NSAlert.alloc().init()
        if self.app_icon is not None:
            a.setIcon_(self.app_icon)
        a.setMessageText_(title)
        a.setInformativeText_(text)
        for b in buttons:
            a.addButtonWithTitle_(b)
        return 0 if a.runModal() == NSAlertFirstButtonReturn else 1

    # ------------------------------------------------------------------ self-tests (environment variables)
    @objc.python_method
    def paste_test(self):
        from AppKit import NSEventTypeKeyDown

        def cmd_v(window):
            ev = NSEvent.keyEventWithType_location_modifierFlags_timestamp_windowNumber_context_characters_charactersIgnoringModifiers_isARepeat_keyCode_(
                NSEventTypeKeyDown, (0, 0), NSEventModifierFlagCommand, 0, window.windowNumber(), None, "v", "v", False, 9)
            NSApp.sendEvent_(ev)

        self.setup.show()
        w = self.setup.window
        w.makeFirstResponder_(self.setup.key_field)
        cmd_v(w)

        def check():
            n1 = len(self.setup.key_field.stringValue())
            w.orderOut_(None)
            self.typeCommand_(None)
            cmd_v(self.bubble)
            AppHelper.callLater(0.5, lambda: (print(f"PASTE_TEST key_field={n1} command_field="
                                                    f"{len(self.field.stringValue())}", flush=True), NSApp.terminate_(None)))
        AppHelper.callLater(0.6, check)

    @objc.python_method
    def autotest(self, text):
        self.typeCommand_(None)
        self.field.setStringValue_(text[: len(text) // 2])
        self.controlTextDidChange_(None)
        AppHelper.callLater(1.0, lambda: (self.field.setStringValue_(text), self.controlTextDidChange_(None)))
        AppHelper.callLater(2.5, lambda: self.submitField_(None))


_delegate = None


def main() -> int:
    global _delegate
    app = NSApplication.sharedApplication()
    app.setActivationPolicy_(NSApplicationActivationPolicyAccessory)
    _delegate = AppDelegate.alloc().init()
    app.setDelegate_(_delegate)
    AppHelper.runEventLoop(installInterrupt=True)
    return 0
