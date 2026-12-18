#!/usr/bin/env python
"""Builds video/skylark-demo.mp4 from the project's own data: a real run of `skylark demo`, real frames from
the test desktop, the real benchmark charts and numbers (read from results/*/summary.json). Narration uses the
macOS `say` voice; captions are burned in.   pip install imageio-ffmpeg ; python tools/make_video.py"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import imageio_ffmpeg  # noqa: E402

from skylark.env.sim import Mutation, SimEnv  # noqa: E402

W, H, FPS = 1280, 720, 24
BG, INK, INK2 = (14, 17, 24), (245, 245, 247), (160, 165, 178)
BLUE, GREEN, ORANGE, GRAY, RED = (66, 140, 235), (40, 190, 130), (240, 120, 70), (90, 96, 110), (230, 80, 80)
FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
VOICE = "Samantha"


def font(size, bold=False, mono=False):
    if mono:
        return ImageFont.truetype("/System/Library/Fonts/Menlo.ttc", size, index=1 if bold else 0)
    return ImageFont.truetype("/System/Library/Fonts/HelveticaNeue.ttc", size, index=1 if bold else 0)


def ease(p):
    p = max(0.0, min(1.0, p))
    return p * p * (3 - 2 * p)


def wrap(d, text, f, maxw):
    lines, cur = [], ""
    for w in text.split():
        t = (cur + " " + w).strip()
        if d.textlength(t, font=f) <= maxw:
            cur = t
        else:
            lines.append(cur)
            cur = w
    return lines + [cur]


def canvas():
    img = Image.new("RGBA", (W, H), BG + (255,))
    return img, ImageDraw.Draw(img)


def center_text(d, y, text, f, fill=INK, x0=0, x1=W):
    d.text(((x0 + x1) / 2 - d.textlength(text, font=f) / 2, y), text, font=f, fill=fill)


def fade(img, p):
    if p >= 1:
        return img
    base = Image.new("RGBA", img.size, BG + (255,))
    return Image.blend(base, img, max(0.0, p))


# ---------------------------------------------------------------- data
def load_data():
    mock = json.load(open(ROOT / "results/mock-medium/summary.json"))
    gem = json.load(open(ROOT / "results/gemini/summary.json"))
    key = lambda d, p: next(v for k, v in d.items() if k.startswith(p))  # noqa: E731
    return {
        "m0": key(mock, "0")["first_p50"], "m5": key(mock, "5")["first_p50"],
        "ms0": key(mock, "0")["success_rate"], "ms5": key(mock, "5")["success_rate"],
        "g0": key(gem, "0")["first_p50"], "g5": key(gem, "5")["first_p50"],
    }


def run_demo():
    p = subprocess.run([str(ROOT / ".venv/bin/python"), "-m", "skylark", "demo", "--task", "shift_early"],
                       capture_output=True, text=True, cwd=ROOT, timeout=120)
    lines = [l.rstrip() for l in p.stdout.splitlines() if l.strip()]
    firsts = [int(x) for x in re.findall(r"first action (\d+) ms", p.stdout)]
    stale = [int(x) for x in re.findall(r"stale aborts=(\d+)", p.stdout)]
    return lines, firsts, stale


def sim_images():
    a = SimEnv()
    a.start()
    before = a.capture().image.convert("RGBA")
    b = SimEnv([Mutation(0, "submit", 300, 260)])
    b.start()
    after = b.capture().image.convert("RGBA")
    return before, after


# ---------------------------------------------------------------- scenes
class Scene:
    def __init__(self, say, caption=None, min_s=3.0):
        self.say, self.caption, self.min_s = say, caption or say, min_s
        self.dur = min_s

    def draw(self, t):  # -> RGBA image
        raise NotImplementedError


class Title(Scene):
    def draw(self, t):
        img, d = canvas()
        for y in range(H):  # subtle vertical gradient
            c = int(10 + 22 * y / H)
            d.line([(0, y), (W, y)], fill=(c, c + 3, c + 12, 255))
        d.text((90, 210), "Skylark", font=font(150, True), fill=INK)
        d.text((96, 395), "A computer-use agent that watches your screen", font=font(38), fill=INK2)
        d.text((96, 445), "and listens to your voice at the same time", font=font(38), fill=INK2)
        d.rounded_rectangle([96, 530, 560, 574], radius=22, outline=BLUE, width=2)
        d.text((118, 539), "Scogo AI challenge  ·  built for Mac", font=font(24), fill=BLUE)
        return fade(img, t / 0.8)


class Problem(Scene):
    def draw(self, t):
        img, d = canvas()
        center_text(d, 70, "The usual loop", font(54, True))
        steps = [("Screenshot", BLUE), ("Send to model", BLUE), ("Wait for reply", ORANGE), ("Act", GREEN), ("Repeat", GRAY)]
        bw, gap, x0, y0 = 190, 38, 70, 270
        active = int(ease(t / (self.dur - 1.0)) * (len(steps) + 0.99))
        for i, (name, col) in enumerate(steps):
            x = x0 + i * (bw + gap)
            on = i < active
            d.rounded_rectangle([x, y0, x + bw, y0 + 110], radius=14, fill=col if on else (30, 34, 44),
                                outline=col, width=3)
            center_text(d, y0 + 36, name, font(26, True), INK if on else INK2, x, x + bw)
            if i < len(steps) - 1:
                d.polygon([(x + bw + 6, y0 + 55 - 12), (x + bw + gap - 6, y0 + 55), (x + bw + 6, y0 + 55 + 12)],
                          fill=INK2)
        center_text(d, 450, "Every step waits for the one before it.", font(36), INK2)
        return fade(img, t / 0.5)


class Loops(Scene):
    def draw(self, t):
        img, d = canvas()
        center_text(d, 36, "Skylark: four loops at once", font(50, True))
        X0, U = 330, 88  # px per time unit
        lanes = [("observe", 150), ("listen", 235), ("infer", 320), ("execute", 405)]
        for name, y in lanes:
            d.text((70, y + 8), name, font=font(30, True), fill=INK)
            d.line([(X0, y + 25), (W - 50, y + 25)], fill=(40, 44, 56), width=2)
        p = ease(t / (self.dur - 0.8))
        play = X0 + p * 10.5 * U

        def clip(x0, x1):
            return x0 < play, min(x1, play)

        # observe: frame ticks, only changed ones kept
        for k in range(0, 100):
            x = X0 + k * 0.1 * U * 1.0
            if x < play and x < W - 60:
                keep = k % 7 in (0, 3)
                d.rectangle([x, 160 if keep else 168, x + 5, 192], fill=BLUE if keep else (50, 56, 70))
        # listen: word chips
        for i, w in enumerate(["click", "the", "save", "button"]):
            x = X0 + i * 0.95 * U
            if x < play:
                d.rounded_rectangle([x, 238, x + 0.85 * U, 272], radius=8, fill=(60, 66, 84))
                center_text(d, 242, w, font(22), INK, x, x + 0.85 * U)
        # infer: speculative start mid-speech
        a, b = X0 + 2.5 * U, X0 + 6.0 * U
        if play > a:
            d.rounded_rectangle([a, 322, min(b, play), 356], radius=8, fill=ORANGE)
            d.text((a + 10, 326), "model call starts early", font=font(20, True), fill=(20, 10, 5))
        # speech end / final lines
        for xu, lab, col in ((4.1, "you stop talking", INK2), (4.6, "transcript final", INK2)):
            x = X0 + xu * U
            if x < play:
                d.line([(x, 135), (x, 440)], fill=col, width=1)
        # execute
        xe = X0 + 6.0 * U
        if play > xe:
            d.polygon([(xe, 410), (xe + 22, 410), (xe + 11, 436)], fill=GREEN)
            d.text((xe + 30, 408), "act", font=font(24, True), fill=GREEN)
        # comparison row: normal loop
        d.text((70, 500), "normal loop", font=font(28, True), fill=INK2)
        d.line([(X0, 525), (W - 50, 525)], fill=(40, 44, 56), width=2)
        c, e = X0 + 4.6 * U, X0 + 9.4 * U
        if play > c:
            d.rounded_rectangle([c, 509, min(e, play), 543], radius=8, fill=GRAY)
            d.text((c + 10, 513), "waits, then calls the model", font=font(20), fill=INK)
        if play > e:
            d.polygon([(e, 513), (e + 22, 513), (e + 11, 539)], fill=INK2)
        center_text(d, 578, "Same model. Less waiting.", font(34, True), GREEN)
        return fade(img, t / 0.5)


class Safety(Scene):
    def __init__(self, say, imgs, caption=None, min_s=4.0):
        super().__init__(say, caption, min_s)
        self.before, self.after = imgs

    def draw(self, t):
        img, d = canvas()
        center_text(d, 40, "Two checks keep it from doing dumb things", font(46, True))
        # card 1
        d.rounded_rectangle([50, 140, 600, 560], radius=18, fill=(24, 28, 38), outline=(50, 56, 70), width=2)
        d.text((80, 165), "1  Nothing runs until you finish", font=font(30, True), fill=INK)
        d.text((80, 240), "you say:", font=font(24), fill=INK2)
        d.text((80, 280), "“click save, no wait, click cancel”", font=font(30), fill=INK)
        p = ease((t - 1.0) / 1.5)
        if p > 0:
            d.text((80, 370), "save", font=font(40, True), fill=RED if p < 1 else INK2)
            if p > 0.3:
                d.line([(80, 395), (80 + d.textlength("save", font=font(40, True)), 395)], fill=RED, width=4)
        if t > 2.8:
            d.text((200, 370), "cancel", font=font(40, True), fill=GREEN)
            d.text((80, 450), "A guess can be thrown away at any time,", font=font(24), fill=INK2)
            d.text((80, 483), "so Save is never clicked.", font=font(24), fill=INK2)
        # card 2
        d.rounded_rectangle([640, 140, 1230, 560], radius=18, fill=(24, 28, 38), outline=(50, 56, 70), width=2)
        d.text((670, 165), "2  Staleness guard", font=font(30, True), fill=INK)
        s = 0.42
        sz = (int(W * s), int(H * s * 1.0))
        which = self.before if t < 3.5 else self.after
        crop = which.crop((0, 0, 1000, 600)).resize((540, 324))
        img.alpha_composite(crop, (665, 225))
        # old click spot (submit original centre ~ (545,248)) scaled by 0.54
        ox, oy = 665 + 545 * 0.54, 225 + 248 * 0.54
        if t > 1.5:
            d.ellipse([ox - 22, oy - 22, ox + 22, oy + 22], outline=ORANGE, width=4)
            d.text((665, 205), "model aimed here" if t < 3.5 else "UI moved: click dropped, re-aim",
                   font=font(20, True), fill=ORANGE)
        if t > 3.5:
            nx, ny = 665 + (545 + 300) * 0.54, 225 + (248 + 260) * 0.54
            d.rounded_rectangle([nx - 50, ny - 22, nx + 50, ny + 22], radius=8, outline=GREEN, width=4)
        return fade(img, t / 0.5)


class Terminal(Scene):
    def __init__(self, say, lines, caption=None, min_s=6.0):
        super().__init__(say, caption, min_s)
        keep = []
        for l in lines:
            if re.search(r"^Task|^==", l):
                keep.append(re.sub(r"\s{2,}\(.*$", "", l)[:98])
            elif "success=" in l:
                m = re.search(r"success=(\w+)\s+first action (\d+) ms.*?(model calls=\d+).*?(stale aborts=\d+)?$", l)
                keep.append(f"   success={m.group(1)}  first action {m.group(2)} ms  {m.group(3)}" if m else l[:98])
            elif re.search(r"\b(final|infer_start|stale|exec|tree_resolved)\b", l):
                keep.append(l[:98])
        self.lines = ["$ python -m skylark demo --task shift_early", ""] + keep[:27]

    def draw(self, t):
        img, d = canvas()
        d.rounded_rectangle([40, 40, W - 40, H - 110], radius=14, fill=(8, 10, 14), outline=(60, 66, 80), width=2)
        d.rounded_rectangle([40, 40, W - 40, 80], radius=14, fill=(34, 38, 48))
        for i, c in enumerate(((255, 95, 86), (255, 189, 46), (39, 201, 63))):
            d.ellipse([60 + i * 26, 53, 74 + i * 26, 67], fill=c)
        d.text((W / 2 - 60, 50), "skylark demo", font=font(18), fill=INK2)
        f = font(19, mono=True)
        n = int(ease(t / (self.dur - 0.8)) * (len(self.lines) + 1))
        for i, l in enumerate(self.lines[:n]):
            col = INK
            if l.startswith("$"):
                col = GREEN
            elif l.startswith("=="):
                col = (120, 190, 255)
            elif "success=" in l:
                col = (255, 215, 120)
            elif "stale" in l:
                col = ORANGE
            d.text((62, 96 + i * 21), l, font=f, fill=col)
        return fade(img, t / 0.4)


class Chart(Scene):
    def __init__(self, say, png, big, small, tag, tagcol, caption=None, min_s=5.0):
        super().__init__(say, caption, min_s)
        im = Image.open(png).convert("RGBA")
        self.im = im.resize((760, int(im.height * 760 / im.width)))
        self.big, self.small, self.tag, self.tagcol = big, small, tag, tagcol

    def draw(self, t):
        img, d = canvas()
        d.rounded_rectangle([30, 90, 810, 90 + self.im.height + 20], radius=12, fill=(252, 252, 251))
        img.alpha_composite(self.im, (40, 100))
        x = 850
        d.rounded_rectangle([x, 90, W - 30, 150], radius=12, outline=self.tagcol, width=3)
        d.text((x + 16, 102), self.tag, font=font(26, True), fill=self.tagcol)
        y = 190
        for (a, b, unit), small in zip(self.big, self.small):
            fb = font(50, True)
            d.text((x, y), a, font=fb, fill=INK)
            if b:
                ax = x + d.textlength(a, font=fb) + 14
                d.line([(ax, y + 36), (ax + 40, y + 36)], fill=INK2, width=5)
                d.polygon([(ax + 40, y + 24), (ax + 58, y + 36), (ax + 40, y + 48)], fill=INK2)
                d.text((ax + 74, y), b + unit, font=fb, fill=INK)
            for j, ln in enumerate(wrap(d, small, font(22), W - 30 - x)):
                d.text((x, y + 66 + j * 28), ln, font=font(22), fill=INK2)
            y += 175
        return fade(img, t / 0.5)


class Outro(Scene):
    def draw(self, t):
        img, d = canvas()
        center_text(d, 110, "Open source", font(78, True))
        center_text(d, 230, "github.com/sachinG549/skylark", font(46), BLUE)
        d.rounded_rectangle([90, 340, W - 90, 520], radius=14, fill=(8, 10, 14), outline=(60, 66, 80), width=2)
        d.text((120, 365), "$ git clone https://github.com/sachinG549/skylark.git", font=font(24, mono=True), fill=GREEN)
        d.text((120, 405), "    && cd skylark && ./quickstart.sh", font=font(24, mono=True), fill=GREEN)
        d.text((120, 465), "No API key. No permissions. About a minute.", font=font(24), fill=INK2)
        center_text(d, 600, "Real-model numbers, charts and limits are in the README.", font(26), INK2)
        return fade(img, t / 0.5)


# ---------------------------------------------------------------- audio
def synth(text, out_wav):
    with tempfile.TemporaryDirectory() as td:
        aiff = Path(td) / "a.aiff"
        subprocess.run(["say", "-v", VOICE, "-r", "182", "-o", str(aiff), text], check=True)
        subprocess.run(["afconvert", "-f", "WAVE", "-d", "LEI16@44100", "-c", "1", str(aiff), str(out_wav)], check=True)


def wav_len(p):
    with wave.open(str(p)) as w:
        return w.getnframes() / w.getframerate()


def read_pcm(p):
    with wave.open(str(p)) as w:
        return np.frombuffer(w.readframes(w.getnframes()), np.int16)


def captions(img, text, t, dur):
    d = ImageDraw.Draw(img, "RGBA")
    sents = re.split(r"(?<=[.!?])\s+", text.strip())
    total = sum(len(s) for s in sents) or 1
    tt, acc, cur = max(0.0, t - 0.25), 0.0, sents[-1]
    span = max(dur - 0.9, 1.0)
    for s in sents:
        acc += len(s) / total * span
        if tt <= acc:
            cur = s
            break
    f = font(27)
    lines = wrap(d, cur, f, W - 160)
    h = 26 + 36 * len(lines)
    d.rectangle([0, H - h - 14, W, H], fill=(0, 0, 0, 175))
    for i, l in enumerate(lines):
        center_text(d, H - h + 2 + i * 36, l, f, (255, 255, 255, 255))
    return img


def main():
    out_dir = ROOT / "video"
    out_dir.mkdir(exist_ok=True)
    data = load_data()
    print("running a real demo for the terminal scene ...")
    lines, firsts, stale = run_demo()
    before, after = sim_images()
    f = lambda ms: f"{ms / 1000:.1f}"  # noqa: E731
    scenes = [
        Title("This is Skylark: a computer-use agent that watches your screen and listens to your voice at the same time. "
              "I built it for the Scogo AI challenge."),
        Problem("Most agents work in a loop: screenshot, model, wait, act, repeat. Every step waits for the one before."),
        Loops("Skylark runs four loops at once. Observe keeps the latest meaningful frame. Listen follows your words as "
              "you speak. Infer starts the model call before you finish. Execute acts the moment a command streams in."),
        Safety("Two checks keep it safe. Nothing runs until you finish speaking, so changing your mind never clicks the "
               "wrong thing. And before each click, a guard checks that the screen still looks the way the model saw it.",
               (before, after)),
        Terminal(f"Here is a real run where a button moves just before the click. The normal loop takes "
                 f"{f(firsts[0])} seconds. The guarded pipeline notices the move and re-aims. The accessibility shortcut "
                 f"needs no model call: {f(firsts[-1])} seconds, mostly just waiting to hear that you've finished.", lines,
                 min_s=13.0),
        Chart(f"On a simulated model, starting early cuts the first action from {f(data['m0'])} seconds to "
              f"{f(data['m5'])}, and success from {data['ms0']*100:.0f} to {data['ms5']*100:.0f} percent. "
              "It's a simulation with an assumed latency, so it checks the design, not any real model.",
              ROOT / "results/mock-medium/overview.png",
              [(f"{data['m0']:.0f}", f"{data['m5']:.0f}", " ms"), (f"{data['ms0']*100:.0f}%", f"{data['ms5']*100:.0f}%", "")],
              ["median time to first action, after you stop talking", "tasks completed correctly"],
              "SIMULATED MODEL", ORANGE),
        Chart(f"On real Gemini, free tier, I did not get a speed-up: the median went from {f(data['g0'])} to "
              f"{f(data['g5'])} seconds. Model calls took one to six seconds and varied a lot, which swamps what the "
              "design can hide. The early guess matched every time, but that wasn't enough. I'd rather show that honestly.",
              ROOT / "results/gemini/overview.png",
              [("no speed-up", "", ""), ("12 of 12", "", "")],
              ["median first action; model calls take 1\u20136 s on this free tier, so 3 runs per cell is mostly noise",
               "early guesses that matched what was finally said; every sub-second run came from them"],
              "REAL GEMINI, 48 RUNS", GREEN),
        Outro("Everything is open source. One command runs the demo, with no key and no permissions. "
              "The repo is github dot com slash sachin G five four nine slash skylark.",
              "Everything is open source. One command runs the demo, with no key and no permissions. "
              "The repo is github.com/sachinG549/skylark."),
    ]

    wavs, td = [], Path(tempfile.mkdtemp())
    for i, s in enumerate(scenes):
        w = td / f"s{i}.wav"
        synth(s.say, w)
        wavs.append(w)
        s.dur = max(s.min_s, wav_len(w) + 0.7)
        print(f"scene {i}: {s.dur:.1f}s")
    total = sum(s.dur for s in scenes)
    print(f"total {total:.1f}s")

    audio = [np.zeros(int(0.3 * 44100), np.int16)]
    for s, w in zip(scenes, wavs):
        pcm = read_pcm(w)
        pad = int(s.dur * 44100) - len(pcm) - (int(0.3 * 44100) if s is scenes[0] else 0)
        audio += [pcm, np.zeros(max(0, pad), np.int16)]
    full = np.concatenate(audio)
    wavp = td / "all.wav"
    with wave.open(str(wavp), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(44100)
        w.writeframes(full.tobytes())

    out = out_dir / "skylark-demo.mp4"
    cmd = [FFMPEG, "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS),
           "-i", "-", "-i", str(wavp), "-c:v", "libx264", "-preset", "medium", "-crf", "24", "-pix_fmt", "yuv420p",
           "-c:a", "aac", "-b:a", "128k", "-shortest", "-movflags", "+faststart", str(out)]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    for s in scenes:
        n = int(s.dur * FPS)
        for k in range(n):
            t = k / FPS
            img = captions(s.draw(t), s.caption, t, s.dur)
            proc.stdin.write(img.convert("RGB").tobytes())
    proc.stdin.close()
    proc.wait()
    print("wrote", out, f"{out.stat().st_size / 1e6:.1f} MB")


if __name__ == "__main__":
    main()
