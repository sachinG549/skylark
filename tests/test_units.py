import numpy as np
from skylark.nlu import parse_steps, match_label, apply_corrections, Step
from skylark.pipeline.parser import JsonlStream, to_command
from skylark.pipeline.guard import is_stale
from skylark.env.sim import SimEnv, Mutation


def test_nlu_basic():
    assert parse_steps("click the save button") == [Step("click", "save")]
    assert parse_steps("click settings then click dark mode") == [Step("click", "settings"), Step("click", "dark mode")]
    assert parse_steps("type hello world into the search box") == [Step("click", "search"), Step("type", "search", "hello world")]


def test_nlu_correction_last_wins():
    assert apply_corrections("click save no wait click cancel").strip() == "click cancel"
    assert parse_steps("click the save button no wait click cancel") == [Step("click", "cancel")]
    assert parse_steps("click the save button no wait") == []


def test_fuzzy_label():
    assert match_label("dark", ["Save", "Dark mode"])[0] == "Dark mode"
    assert match_label("sa", ["Save", "Settings"])[1] < 0.8   # partial word must not look resolved


def test_stream_parser_handles_chunks_fences_and_braces_in_strings():
    p = JsonlStream()
    out = []
    for ch in ['```json\n{"action":"cl', 'ick","x":10,"y":20,"target":"a}b"}\n,', '{"action":"done"}\n```']:
        out += p.feed(ch)
    assert [o["action"] for o in out] == ["click", "done"]
    assert out[0]["target"] == "a}b"


def test_normalized_coordinates_to_pixels():
    f = SimEnv().capture()
    c = to_command({"action": "click", "x": 500, "y": 250, "target": "t"}, f, 0.0)
    assert (c.x, c.y) == (640.0, 200.0)


def test_guard_detects_moved_button_but_not_idle_screen():
    env = SimEnv([Mutation(50, "save", 400, 300)])
    env.start()
    f0 = env.capture()
    cx, cy = env.tree()[0].center
    cmd = to_command({"action": "click", "x": cx / 1280 * 1000, "y": cy / 800 * 1000}, f0, 0.0)
    assert not is_stale(cmd, env.capture())        # nothing moved yet
    import time; time.sleep(0.08)
    assert is_stale(cmd, env.capture())            # button moved -> stale


def test_sim_click_hit_testing_and_toggle():
    from skylark.pipeline.types import Command
    env = SimEnv(); env.start()
    x, y = next(n for n in env.tree() if n.label == "Dark mode").center
    assert env.execute(Command("click", x, y)).hit == "dark" and env.state.toggles["dark"]
    assert env.execute(Command("click", 5, 5)).hit is None
