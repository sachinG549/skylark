#!/usr/bin/env python
"""Builds Skylark.app: a real macOS app bundle around this checkout.

    make app        # builds build/Skylark.app and installs it to ~/Applications/Skylark.app

The bundle's executable is a tiny native launcher (compiled here with clang) that runs the app's Python process
as its child and answers "open again" for it, so macOS attributes Screen Recording, Accessibility and Microphone permissions to "Skylark", not to
Terminal or Python. The Python code and its virtualenv stay in this folder (the app points at it), so `git pull`
updates the app without rebuilding it.
"""
from __future__ import annotations

import plistlib
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parent.parent
BUILD = Path(tempfile.mkdtemp(prefix="skylark-app-")) / "Skylark.app"  # outside iCloud-synced folders: no xattrs
DEST = Path.home() / "Applications" / "Skylark.app"
BUNDLE_ID = "ai.skylark.agent"

LAUNCHER_C = r'''
// Skylark.app's executable: a minimal Cocoa app that owns the "Skylark" identity (so macOS attributes Screen
// Recording, Accessibility and Microphone to Skylark), runs the Python app as its child, answers "open again"
// from Finder / Spotlight / the Dock by telling the child to show its panel, and quits when the child quits.
#import <Cocoa/Cocoa.h>
static NSString *REPO = @"@REPO@";
@interface L : NSObject <NSApplicationDelegate>
@property (strong) NSTask *task;
@end
@implementation L
- (void)applicationDidFinishLaunching:(NSNotification *)n {
    NSString *log = [NSHomeDirectory() stringByAppendingPathComponent:@"Library/Logs/Skylark.log"];
    [[NSFileManager defaultManager] createDirectoryAtPath:[log stringByDeletingLastPathComponent]
                              withIntermediateDirectories:YES attributes:nil error:nil];
    if (![[NSFileManager defaultManager] fileExistsAtPath:log])
        [[NSFileManager defaultManager] createFileAtPath:log contents:nil attributes:nil];
    NSFileHandle *out = [NSFileHandle fileHandleForWritingAtPath:log];
    [out seekToEndOfFile];
    NSMutableDictionary *env = [[[NSProcessInfo processInfo] environment] mutableCopy];
    env[@"PYTHONPATH"] = REPO;
    env[@"SKYLARK_LAUNCHER"] = @"1";
    self.task = [NSTask new];
    self.task.executableURL = [NSURL fileURLWithPath:[REPO stringByAppendingPathComponent:@".venv/bin/python"]];
    self.task.arguments = @[@"-m", @"skylark.app"];
    self.task.currentDirectoryURL = [NSURL fileURLWithPath:REPO];
    self.task.environment = env;
    self.task.standardOutput = out;
    self.task.standardError = out;
    self.task.terminationHandler = ^(NSTask *t) {
        dispatch_async(dispatch_get_main_queue(), ^{ [NSApp terminate:nil]; });
    };
    NSError *err = nil;
    if (![self.task launchAndReturnError:&err]) {
        NSAlert *a = [NSAlert new];
        a.messageText = @"Skylark could not start";
        a.informativeText = [NSString stringWithFormat:@"%@\n\nRun ./install-app.sh again in %@.", err.localizedDescription, REPO];
        [a runModal];
        [NSApp terminate:nil];
    }
}
- (BOOL)applicationShouldHandleReopen:(NSApplication *)app hasVisibleWindows:(BOOL)flag {
    [[NSDistributedNotificationCenter defaultCenter] postNotificationName:@"ai.skylark.show" object:nil
                                                                 userInfo:nil deliverImmediately:YES];
    return NO;
}
- (void)applicationWillTerminate:(NSNotification *)n {
    if (self.task.running) [self.task terminate];
}
@end
int main(void) {
    @autoreleasepool {
        NSApplication *app = [NSApplication sharedApplication];
        [app setActivationPolicy:NSApplicationActivationPolicyAccessory];
        L *d = [L new];
        app.delegate = d;
        [app run];
    }
    return 0;
}
'''


def icon_png(size: int = 1024) -> Image.Image:
    s = size
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    # rounded-square background with a vertical gradient (macOS icon grid: ~10% margin)
    m, r = int(s * 0.1), int(s * 0.18)
    grad = Image.new("RGBA", (s, s))
    gd = ImageDraw.Draw(grad)
    for y in range(s):
        k = y / s
        gd.line([(0, y), (s, y)], fill=(int(28 + 30 * k), int(64 + 20 * k), int(200 - 60 * k), 255))
    mask = Image.new("L", (s, s), 0)
    ImageDraw.Draw(mask).rounded_rectangle([m, m, s - m, s - m], radius=r, fill=255)
    shadow = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    ImageDraw.Draw(shadow).rounded_rectangle([m, m + s * 0.012, s - m, s - m + s * 0.012], radius=r, fill=(0, 0, 0, 110))
    img.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(s * 0.015)))
    img.paste(grad, (0, 0), mask)
    d = ImageDraw.Draw(img)
    cx, cy = s * 0.47, s * 0.47
    for rr, w, a in ((0.25, 0.022, 90), (0.17, 0.026, 150)):  # rings: "where it acts"
        R = s * rr
        d.ellipse([cx - R, cy - R, cx + R, cy + R], outline=(255, 255, 255, a), width=int(s * w))
    p = [(0.40, 0.36), (0.40, 0.70), (0.485, 0.615), (0.545, 0.745), (0.60, 0.72), (0.54, 0.59), (0.66, 0.585)]
    d.polygon([(x * s, y * s) for x, y in p], fill=(255, 255, 255, 255))  # cursor
    return img


def build_icns(dst: Path) -> None:
    base = icon_png()
    with tempfile.TemporaryDirectory() as td:
        iset = Path(td) / "Skylark.iconset"
        iset.mkdir()
        for px in (16, 32, 128, 256, 512):
            base.resize((px, px), Image.LANCZOS).save(iset / f"icon_{px}x{px}.png")
            base.resize((px * 2, px * 2), Image.LANCZOS).save(iset / f"icon_{px}x{px}@2x.png")
        subprocess.run(["iconutil", "-c", "icns", str(iset), "-o", str(dst)], check=True)


def main() -> int:
    if not (ROOT / ".venv/bin/python").exists():
        print("Run `make setup` first (it creates .venv).")
        return 1
    if BUILD.exists():
        shutil.rmtree(BUILD)
    macos, res = BUILD / "Contents/MacOS", BUILD / "Contents/Resources"
    macos.mkdir(parents=True)
    res.mkdir(parents=True)
    with tempfile.TemporaryDirectory() as td:
        c = Path(td) / "launcher.m"
        c.write_text(LAUNCHER_C.replace("@REPO@", str(ROOT).replace('"', '\\"')))
        subprocess.run(["clang", "-O2", "-fobjc-arc", "-framework", "Cocoa", "-o", str(macos / "Skylark"), str(c)],
                       check=True)
    build_icns(res / "Skylark.icns")
    (Path.home() / ".skylark").mkdir(exist_ok=True)
    shutil.copy(res / "Skylark.icns", Path.home() / ".skylark/Skylark.icns")
    plistlib.dump({
        "CFBundleName": "Skylark", "CFBundleDisplayName": "Skylark", "CFBundleIdentifier": BUNDLE_ID,
        "CFBundleExecutable": "Skylark", "CFBundleIconFile": "Skylark", "CFBundlePackageType": "APPL",
        "CFBundleShortVersionString": "1.0", "CFBundleVersion": "1", "LSMinimumSystemVersion": "13.0",
        "LSUIElement": True, "NSHighResolutionCapable": True,
        "NSMicrophoneUsageDescription": "Skylark listens while you talk to it (⌃Space), turns your words into text on "
                                        "this Mac, and acts on them.",
        "NSAppleEventsUsageDescription": "Skylark opens System Settings for you when a permission is missing.",
    }, open(BUILD / "Contents/Info.plist", "wb"))
    subprocess.run(["xattr", "-cr", str(BUILD)], check=True)
    subprocess.run(["codesign", "--force", "--deep", "--sign", "-", "--identifier", BUNDLE_ID, str(BUILD)],
                   check=True, capture_output=True)
    if "--no-install" not in sys.argv:
        DEST.parent.mkdir(parents=True, exist_ok=True)
        if DEST.exists():
            shutil.rmtree(DEST)
        subprocess.run(["ditto", "--noextattr", "--noqtn", str(BUILD), str(DEST)], check=True)
        print(f"installed {DEST}  (open it from Finder > Applications, Spotlight, or: open '{DEST}')")
    else:
        print(f"built {BUILD}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
