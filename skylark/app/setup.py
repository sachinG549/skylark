"""The Setup window: shown on first launch (and whenever something required is missing), reopenable from the menu.

  Model        pop-up: Claude Haiku 5.5 / Claude Sonnet 5.5 / Gemini / accessibility only
  API key      a secure field with Save, a "Get a key" link, and whether a key is already in the Keychain
  Permissions  one row each for Screen Recording, Accessibility and Microphone: live status and its own button
  Mode         Dry run (safe: shows where it would act) or Live (really clicks and types)
"""
from __future__ import annotations

import os
import subprocess
import threading
from pathlib import Path

import objc
from AppKit import (
    NSApp, NSBackingStoreBuffered, NSButton, NSColor, NSFont, NSImageView, NSMakeRect, NSPopUpButton,
    NSSecureTextField, NSSegmentedControl, NSTextField, NSTimer, NSView, NSWindow, NSWindowStyleMaskClosable,
    NSWindowStyleMaskTitled, NSWorkspace,
)
from Foundation import NSObject, NSURL
from PyObjCTools import AppHelper

from .settings import ENV, MODELS, Settings, get_key, set_key

SETTINGS_URL = "x-apple.systempreferences:com.apple.preference.security?Privacy_{}"
KEY_INFO = {
    "anthropic": ("Claude (Anthropic) API key", "sk-ant-…", "https://console.anthropic.com/settings/keys"),
    "gemini": ("Gemini API key (free)", "AIza…", "https://aistudio.google.com/apikey"),
}
GREEN, ORANGE, GRAY = (0.20, 0.72, 0.42), (0.95, 0.55, 0.15), (0.55, 0.57, 0.62)
WW, WH = 560, 706


def rgb(c):
    return NSColor.colorWithSRGBRed_green_blue_alpha_(c[0], c[1], c[2], 1.0)


def text(s, size=13, weight=0.0, color=None, wrap=False, width=None):
    f = NSTextField.wrappingLabelWithString_(s) if wrap else NSTextField.labelWithString_(s)
    f.setFont_(NSFont.systemFontOfSize_weight_(size, weight))
    f.setTextColor_(color or NSColor.labelColor())
    f.setSelectable_(False)
    return f


def screen_ok() -> bool:
    try:
        import Quartz
        return bool(Quartz.CGPreflightScreenCaptureAccess())
    except Exception:  # noqa: BLE001
        return True


def ax_ok() -> bool:
    try:
        from ApplicationServices import AXIsProcessTrusted
        return bool(AXIsProcessTrusted())
    except Exception:  # noqa: BLE001
        return False


def mic_status() -> str:
    """'granted' | 'denied' | 'ask'"""
    try:
        import AVFoundation as AV
        s = AV.AVCaptureDevice.authorizationStatusForMediaType_(AV.AVMediaTypeAudio)
        return {3: "granted", 2: "denied", 1: "denied"}.get(int(s), "ask")
    except Exception:  # noqa: BLE001
        return "ask"


def key_format_problem(vendor: str, key: str) -> str | None:
    """A plain-language reason when the pasted text is clearly not an API key (checked before saving)."""
    if vendor == "anthropic":
        if key.startswith("wrkspc_"):
            return ("That is a workspace ID, not an API key. Create a key at console.anthropic.com > "
                    "API Keys: it starts with sk-ant-.")
        if not key.startswith("sk-ant-") or len(key) < 40:
            return "That doesn't look like a Claude API key: it should start with sk-ant- and be about 100 characters."
    if vendor == "gemini" and (not key.startswith("AIza") or len(key) < 30):
        return "That doesn't look like a Gemini API key: it should start with AIza."
    return None


def verify_key(vendor: str, key: str) -> tuple[bool, str]:
    """(works, message) from a free request (list models). Runs on a worker thread."""
    try:
        if vendor == "anthropic":
            import anthropic
            anthropic.Anthropic(api_key=key, max_retries=0, timeout=15).models.list(limit=1)
        else:
            import httpx
            r = httpx.get("https://generativelanguage.googleapis.com/v1beta/models", params={"key": key, "pageSize": 1},
                          timeout=15)
            if r.status_code in (400, 401, 403):
                return False, "✗ Gemini rejected this key. Check that you copied all of it."
            r.raise_for_status()
        return True, "✓ Key works. Saved in your Mac's Keychain."
    except Exception as e:  # noqa: BLE001
        name = type(e).__name__
        if "Authentication" in name or "PermissionDenied" in name:
            return False, "✗ Anthropic rejected this key (401). Create a new one at console.anthropic.com > API Keys."
        return True, f"Saved. Couldn't verify it right now ({name}); it will be checked on first use."


def usable_key(vendor: str) -> str | None:
    """The key the app would use (environment first, then Keychain), if it at least looks like a key."""
    key = os.environ.get(ENV.get(vendor, ""), "") or get_key(vendor) or ""
    return key if key and key_format_problem(vendor, key) is None else None


def needs_setup(s: Settings) -> bool:
    vendor_needs_key = s.vendor in ENV and not usable_key(s.vendor)
    return (not s.welcomed) or vendor_needs_key or not screen_ok()


def open_pane(pane: str) -> None:
    NSWorkspace.sharedWorkspace().openURL_(NSURL.URLWithString_(SETTINGS_URL.format(pane)))


class Flipped(NSView):
    def isFlipped(self):
        return True


class SetupController(NSObject):
    def initWithOwner_(self, owner):
        self = objc.super(SetupController, self).init()
        if self is None:
            return None
        self.owner = owner
        self.window = None
        self.timer = None
        self.asked_screen = False
        return self

    # ------------------------------------------------------------------ build
    @objc.python_method
    def show(self):
        if self.window is None:
            self.build()
        self.load_state()
        NSApp.activateIgnoringOtherApps_(True)
        self.window.center()
        self.window.makeKeyAndOrderFront_(None)
        if self.timer is None:
            self.timer = NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
                1.0, self, "refresh:", None, True)
        self.refresh_(None)

    @objc.python_method
    def build(self):
        w = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            NSMakeRect(0, 0, WW, WH), NSWindowStyleMaskTitled | NSWindowStyleMaskClosable, NSBackingStoreBuffered, False)
        w.setTitle_("Skylark Setup")
        w.setReleasedWhenClosed_(False)
        w.setDelegate_(self)
        v = Flipped.alloc().initWithFrame_(NSMakeRect(0, 0, WW, WH))
        w.setContentView_(v)
        L, R = 32, WW - 32
        y = 24
        icon = NSImageView.alloc().initWithFrame_(NSMakeRect(L, y, 56, 56))
        if NSApp.applicationIconImage() is not None:
            icon.setImage_(NSApp.applicationIconImage())
        v.addSubview_(icon)
        t = text("Welcome to Skylark", 22, 0.6)
        t.setFrame_(NSMakeRect(L + 72, y + 4, 400, 28))
        v.addSubview_(t)
        sub = text("Talk to your Mac. It sees the screen and clicks for you.", 13, 0.0,
                   NSColor.secondaryLabelColor())
        sub.setFrame_(NSMakeRect(L + 72, y + 34, 420, 18))
        v.addSubview_(sub)
        y += 84

        # 1 model
        y = self.section(v, y, "1", "Choose a model")
        self.model = NSPopUpButton.alloc().initWithFrame_pullsDown_(NSMakeRect(L, y, R - L, 28), False)
        for _, title in MODELS:
            self.model.addItemWithTitle_(title)
        self.model.setTarget_(self)
        self.model.setAction_("modelChanged:")
        v.addSubview_(self.model)
        y += 42

        # 2 key
        y = self.section(v, y, "2", "Add your API key")
        self.key_label = text("", 12, 0.0, NSColor.secondaryLabelColor())
        self.key_label.setFrame_(NSMakeRect(L, y, 300, 16))
        v.addSubview_(self.key_label)
        self.get_key_btn = NSButton.alloc().initWithFrame_(NSMakeRect(R - 130, y - 6, 130, 24))
        self.get_key_btn.setTitle_("Get a key ↗")
        self.get_key_btn.setBezelStyle_(1)
        self.get_key_btn.setControlSize_(1)  # small
        self.get_key_btn.setTarget_(self)
        self.get_key_btn.setAction_("getKey:")
        v.addSubview_(self.get_key_btn)
        y += 22
        self.key_field = NSSecureTextField.alloc().initWithFrame_(NSMakeRect(L, y, R - L - 92, 28))
        self.key_field.setFont_(NSFont.systemFontOfSize_(13))
        self.key_field.setTarget_(self)
        self.key_field.setAction_("saveKey:")
        v.addSubview_(self.key_field)
        self.save_btn = NSButton.alloc().initWithFrame_(NSMakeRect(R - 84, y - 1, 84, 30))
        self.save_btn.setTitle_("Save")
        self.save_btn.setBezelStyle_(1)
        self.save_btn.setTarget_(self)
        self.save_btn.setAction_("saveKey:")
        v.addSubview_(self.save_btn)
        y += 34
        self.key_status = text("", 12, 0.0, wrap=True)
        self.key_status.setFrame_(NSMakeRect(L, y, R - L, 32))
        self.key_status.setMaximumNumberOfLines_(2)
        v.addSubview_(self.key_status)
        y += 46

        # 3 permissions
        y = self.section(v, y, "3", "Allow access")
        self.rows = {}
        for key, sym, title, desc in (
            ("screen", "rectangle.dashed.badge.record", "Screen Recording", "So Skylark can see the screen."),
            ("ax", "hand.point.up.left", "Accessibility", "So it can click, type, and hear ⌃Space."),
            ("mic", "mic", "Microphone", "So you can talk to it (speech stays on this Mac)."),
        ):
            img = NSImageView.alloc().initWithFrame_(NSMakeRect(L, y + 2, 26, 26))
            from AppKit import NSImage
            im = NSImage.imageWithSystemSymbolName_accessibilityDescription_(sym, title)
            if im is not None:
                img.setImage_(im)
            v.addSubview_(img)
            tl = text(title, 13, 0.5)
            tl.setFrame_(NSMakeRect(L + 38, y, 140, 18))
            v.addSubview_(tl)
            st = text("", 11.5, 0.5)
            st.setFrame_(NSMakeRect(L + 38 + 140, y + 1, 120, 16))
            v.addSubview_(st)
            dl = text(desc, 11.5, 0.0, NSColor.secondaryLabelColor())
            dl.setFrame_(NSMakeRect(L + 38, y + 18, R - L - 38 - 142, 16))
            dl.setLineBreakMode_(4)
            v.addSubview_(dl)
            b = NSButton.alloc().initWithFrame_(NSMakeRect(R - 130, y + 2, 130, 30))
            b.setBezelStyle_(1)
            b.setTarget_(self)
            b.setAction_(f"grant{key.capitalize()}:")
            v.addSubview_(b)
            self.rows[key] = (st, b)
            y += 46
        self.reopen_hint = text("", 11.5, 0.0, NSColor.secondaryLabelColor(), wrap=True)
        self.reopen_hint.setFrame_(NSMakeRect(L, y - 4, R - L - 150, 30))
        v.addSubview_(self.reopen_hint)
        self.reopen_btn = NSButton.alloc().initWithFrame_(NSMakeRect(R - 150, y - 6, 150, 30))
        self.reopen_btn.setTitle_("Quit & Reopen")
        self.reopen_btn.setBezelStyle_(1)
        self.reopen_btn.setTarget_(self)
        self.reopen_btn.setAction_("reopen:")
        v.addSubview_(self.reopen_btn)
        y += 40

        # 4 mode
        y = self.section(v, y, "4", "How it should act")
        self.mode = NSSegmentedControl.segmentedControlWithLabels_trackingMode_target_action_(
            ["Dry run (safe)", "Live"], 0, self, "modeChanged:")
        self.mode.setFrame_(NSMakeRect(L, y, 240, 28))
        v.addSubview_(self.mode)
        self.mode_desc = text("", 11.5, 0.0, NSColor.secondaryLabelColor(), wrap=True)
        self.mode_desc.setFrame_(NSMakeRect(L, y + 36, R - L, 32))
        v.addSubview_(self.mode_desc)
        y += 72

        self.hint = text("", 12, 0.0, rgb(ORANGE))
        self.hint.setFrame_(NSMakeRect(L, WH - 52, R - L - 170, 18))
        v.addSubview_(self.hint)
        self.start_btn = NSButton.alloc().initWithFrame_(NSMakeRect(R - 160, WH - 58, 160, 32))
        self.start_btn.setTitle_("Start Skylark")
        self.start_btn.setBezelStyle_(1)
        self.start_btn.setKeyEquivalent_("\r")
        self.start_btn.setTarget_(self)
        self.start_btn.setAction_("start:")
        v.addSubview_(self.start_btn)
        self.window = w

    @objc.python_method
    def section(self, v, y, num, title):
        n = text(num, 11, 0.7, NSColor.whiteColor())
        n.setAlignment_(1)
        n.setWantsLayer_(True)
        n.layer().setCornerRadius_(9)
        n.layer().setBackgroundColor_(NSColor.controlAccentColor().CGColor())
        n.setFrame_(NSMakeRect(32, y, 18, 18))
        v.addSubview_(n)
        t = text(title, 14, 0.6)
        t.setFrame_(NSMakeRect(58, y, 400, 20))
        v.addSubview_(t)
        return y + 30

    # ------------------------------------------------------------------ state
    @objc.python_method
    def load_state(self):
        s = Settings.load()
        idx = next((i for i, (p, _) in enumerate(MODELS) if p == s.provider), 0)
        self.model.selectItemAtIndex_(idx)
        self.mode.setSelectedSegment_(1 if s.live else 0)
        self.update_key_ui()
        self.update_mode_desc()

    @objc.python_method
    def vendor(self):
        return MODELS[self.model.indexOfSelectedItem()][0].split(":", 1)[0]

    @objc.python_method
    def has_key(self, vendor):
        return usable_key(vendor) is not None

    @objc.python_method
    def update_key_ui(self):
        vendor = self.vendor()
        need = vendor in KEY_INFO
        for c in (self.key_field, self.save_btn, self.get_key_btn):
            c.setHidden_(not need)
        if not need:
            self.key_label.setStringValue_("No key needed: Skylark uses the accessibility tree only (no AI model).")
            self.key_status.setStringValue_("")
            return
        title, placeholder, _ = KEY_INFO[vendor]
        self.key_label.setStringValue_(title)
        self.key_field.setPlaceholderString_(f"Paste your key ({placeholder})")
        saved = get_key(vendor)
        if self.has_key(vendor):
            self.key_status.setStringValue_("✓ Saved in your Mac's Keychain. Paste a new one to replace it.")
            self.key_status.setTextColor_(rgb(GREEN))
        elif saved:
            self.key_status.setStringValue_("Saved value is not usable. "
                                            + (key_format_problem(vendor, saved) or "Paste a new key."))
            self.key_status.setTextColor_(rgb(ORANGE))
        else:
            self.key_status.setStringValue_("Needed to use this model. It stays in your Keychain, never in a file.")
            self.key_status.setTextColor_(NSColor.secondaryLabelColor())

    @objc.python_method
    def update_mode_desc(self):
        live = self.mode.selectedSegment() == 1
        self.mode_desc.setStringValue_(
            "Really clicks and types. Move the mouse or press Esc to stop it." if live else
            "Safe for trying it out: shows a ring where it would click and touches nothing. Switch to Live any time "
            "from the panel.")

    def refresh_(self, timer):
        if self.window is None or not self.window.isVisible():
            return
        states = {"screen": screen_ok(), "ax": ax_ok(), "mic": mic_status()}
        for key, (st, b) in self.rows.items():
            val = states[key]
            ok = val is True or val == "granted"
            if ok:
                st.setStringValue_("✓ allowed")
                st.setTextColor_(rgb(GREEN))
                b.setTitle_("Allowed")
                b.setEnabled_(False)
            else:
                st.setStringValue_("not asked yet" if val == "ask" else "not allowed yet")
                st.setTextColor_(rgb(ORANGE))
                b.setTitle_("Open Settings" if (key != "mic" or val == "denied") else "Allow…")
                b.setEnabled_(True)
        show_reopen = self.asked_screen and not states["screen"]
        self.reopen_hint.setStringValue_("After you switch Skylark on under Screen Recording, macOS needs it reopened."
                                         if show_reopen else "")
        self.reopen_btn.setHidden_(not show_reopen)
        self.owner.permissions_changed()
        vendor = self.vendor()
        missing = []
        if vendor in KEY_INFO and not self.has_key(vendor):
            missing.append("an API key")
        if not states["screen"]:
            missing.append("Screen Recording")
        self.hint.setStringValue_(("Still needed: " + " and ".join(missing)) if missing else "")
        self.start_btn.setTitle_("Start Skylark" if not missing else "Start anyway")

    # ------------------------------------------------------------------ actions
    def modelChanged_(self, sender):
        s = Settings.load()
        s.provider = MODELS[self.model.indexOfSelectedItem()][0]
        s.save()
        self.update_key_ui()
        self.owner.settings_changed()

    def getKey_(self, sender):
        url = KEY_INFO[self.vendor()][2]
        NSWorkspace.sharedWorkspace().openURL_(NSURL.URLWithString_(url))

    def saveKey_(self, sender):
        key = "".join(self.key_field.stringValue().split())  # pasted keys sometimes carry spaces or newlines
        vendor = self.vendor()
        if not key or vendor not in KEY_INFO:
            return
        problem = key_format_problem(vendor, key)
        if problem:
            self.key_status.setStringValue_(problem)
            self.key_status.setTextColor_(rgb(ORANGE))
            return
        self.key_status.setStringValue_("Checking the key with the provider…")
        self.key_status.setTextColor_(NSColor.secondaryLabelColor())
        self.save_btn.setEnabled_(False)

        def work():
            ok, msg = verify_key(vendor, key)
            AppHelper.callAfter(self.key_checked, vendor, key, ok, msg)
        threading.Thread(target=work, daemon=True).start()

    @objc.python_method
    def key_checked(self, vendor, key, ok, msg):
        self.save_btn.setEnabled_(True)
        if ok:
            if not set_key(vendor, key):
                ok, msg = False, "Could not save to the Keychain."
            else:
                os.environ[ENV[vendor]] = key
                self.key_field.setStringValue_("")
                self.owner.settings_changed()
        self.update_key_ui()
        self.key_status.setStringValue_(msg)
        self.key_status.setTextColor_(rgb(GREEN if ok else ORANGE))
        self.refresh_(None)

    def grantScreen_(self, sender):
        self.asked_screen = True
        try:
            import Quartz
            Quartz.CGRequestScreenCaptureAccess()
        except Exception:  # noqa: BLE001
            pass
        open_pane("ScreenCapture")

    def grantAx_(self, sender):
        try:
            from ApplicationServices import AXIsProcessTrustedWithOptions
            AXIsProcessTrustedWithOptions({"AXTrustedCheckOptionPrompt": True})
        except Exception:  # noqa: BLE001
            pass
        open_pane("Accessibility")

    def grantMic_(self, sender):
        if mic_status() == "denied":
            open_pane("Microphone")
            return
        try:
            import AVFoundation as AV
            AV.AVCaptureDevice.requestAccessForMediaType_completionHandler_(AV.AVMediaTypeAudio, lambda ok: None)
        except Exception:  # noqa: BLE001
            open_pane("Microphone")

    def reopen_(self, sender):
        app = Path.home() / "Applications/Skylark.app"
        if app.exists():
            subprocess.Popen(["/bin/sh", "-c", f"sleep 1; /usr/bin/open '{app}'"])
        NSApp.terminate_(None)

    def modeChanged_(self, sender):
        s = Settings.load()
        live = self.mode.selectedSegment() == 1
        if live and not ax_ok():
            self.mode.setSelectedSegment_(0)
            self.hint.setStringValue_("Live needs Accessibility: allow it above first.")
            self.grantAx_(None)
            return
        s.live = live
        s.save()
        self.update_mode_desc()
        self.owner.settings_changed()

    def start_(self, sender):
        s = Settings.load()
        s.welcomed = True
        s.save()
        self.window.orderOut_(None)
        self.owner.setup_closed()

    def windowWillClose_(self, note):
        s = Settings.load()
        s.welcomed = True
        s.save()
        self.owner.setup_closed()
