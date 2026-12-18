"""Benchmark tasks. Scripted speech with word timing + scripted UI mutations relative to the end of
speech, so adversarial cases ("button moves while the model is thinking") are exactly reproducible."""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Task:
    id: str
    utterance: str
    expect_hits: tuple[str, ...]
    expect_fields: dict = field(default_factory=dict)
    expect_toggles: tuple[str, ...] = ()
    pauses: dict = field(default_factory=dict)          # {word_index: extra_ms}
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
    Task("shift_early", "click the submit button", ("submit",), tag="adversarial",
         mutations=((200, "submit", 300, 260),),
         note="UI moves AFTER the frame a speculative call used but BEFORE the click -> needs the guard"),
    Task("shift_mid", "click the cancel button", ("cancel",), tag="adversarial",
         mutations=((1000, "cancel", -150, 420),),
         note="UI moves at +1s: a slow loop is still thinking, a fast one has already clicked"),
    Task("correction", "click the save button no wait click cancel", ("cancel",), tag="adversarial",
         pauses={5: 650}, note="mid-sentence self-correction: Save must NEVER be clicked"),
    Task("heavy_anim", "click refresh then click cancel", ("refresh", "cancel"), tag="adversarial",
         animation="heavy", note="screen changes every frame (30fps) while model is slower: back-pressure"),
]
TASK_BY_ID = {t.id: t for t in TASKS}
