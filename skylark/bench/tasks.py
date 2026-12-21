"""Benchmark tasks. Scripted speech with word timing + scripted UI mutations relative to the end of speech, so
adversarial cases ("button moves while the model is thinking") are exactly reproducible.

Every run starts with PREROLL_MS of the user looking at the screen before speaking (people look, then talk).
All configurations get the same pre-roll; only the screen index (rung 7+) can use it.

Silence is modelled explicitly (intent.py): a pause longer than the endpoint ends the turn there, so the
`correction` hesitation is 350 ms - long enough to matter, shorter than the fixed 450 ms endpoint.
"""
from __future__ import annotations

from dataclasses import dataclass, field

PREROLL_MS = 2000.0


@dataclass(frozen=True)
class Task:
    id: str
    utterance: str
    expect_hits: tuple[str, ...]
    expect_fields: dict = field(default_factory=dict)
    expect_toggles: tuple[str, ...] = ()
    pauses: dict = field(default_factory=dict)          # {word_index: silence_ms before that word}
    mutations: tuple = ()                               # ((ms_after_speech_end, widget, dx, dy), ...)
    animation: str = "ticker"
    tag: str = "basic"
    note: str = ""


TASKS: list[Task] = [
    Task("save", "click the save button", ("save",), note="single action"),
    Task("two_step", "click settings then click dark mode", ("settings", "dark"), expect_toggles=("dark",),
         note="two actions, second must be streamed/executed early"),
    Task("type", "type hello world into the search box", ("search",), {"search": "hello world"},
         note="focus + text entry"),
    Task("workflow", "type quarterly report into the notes field then click save then click submit",
         ("notes", "save", "submit"), {"notes": "quarterly report"}, note="long 3-target utterance"),
    Task("menu", "open the file menu then click export", ("file", "export"), tag="dependent",
         note="Export only exists after File opens: needs a closed loop, not a batched plan"),
    Task("shift_early", "click the submit button", ("submit",), tag="adversarial",
         mutations=((200, "submit", 300, 260),),
         note="UI moves AFTER the frame a speculative call used but BEFORE the click -> needs the guard"),
    Task("shift_mid", "click the cancel button", ("cancel",), tag="adversarial",
         mutations=((1000, "cancel", -150, 420),),
         note="UI moves at +1s: a slow loop is still thinking, a fast one has already clicked"),
    Task("late_change", "click the refresh button", ("refresh",), tag="adversarial",
         mutations=((-700, "refresh", 0, 400),),
         note="UI moves while the user is still talking: the pre-built index is stale and must not be used"),
    Task("correction", "click the save button no wait click cancel", ("cancel",), tag="adversarial",
         pauses={4: 350}, note="mid-sentence self-correction after a 350 ms hesitation: Save must NEVER be clicked"),
    Task("heavy_anim", "click refresh then click cancel", ("refresh", "cancel"), tag="adversarial",
         animation="heavy", note="screen changes every frame (30fps) while model is slower: back-pressure"),
]
TASK_BY_ID = {t.id: t for t in TASKS}
