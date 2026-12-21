import json
import time
from pathlib import Path

from skylark.env.sim import Mutation, SimEnv
from skylark.intent import AdaptiveEndpointer
from skylark.pipeline.perception import ChangeDetector
from skylark.pipeline.types import Command

ROOT = Path(__file__).resolve().parent.parent


def _feed(env, det, seconds, actions=()):
    kept, t0 = [], time.perf_counter()
    while (now := time.perf_counter() - t0) < seconds:
        for at, fn in actions:
            if at <= now and not getattr(fn, "done", False):
                fn(); fn.done = True
        if det.update(env.capture().small()):
            kept.append(now)
        time.sleep(1 / 30)
    return kept


def test_animated_band_is_learned_and_masked_but_real_changes_still_count():
    env = SimEnv([Mutation(1800, "save", 400, 300)], "heavy")
    env.start()
    det = ChangeDetector()
    kept = _feed(env, det, 2.4)
    late = [k for k in kept if k > 1.0]
    assert det.volatile_cells > 100
    assert len(late) <= 2 and any(k > 1.75 for k in late), kept   # only the moved button after warm-up


def test_spinner_alone_never_counts_as_a_change():
    env = SimEnv([], "ticker")
    env.start()
    assert len(_feed(env, ChangeDetector(), 1.0)) == 1          # just the first frame


def test_adaptive_endpointer():
    ep = AdaptiveEndpointer(lambda t: t in ("save", "settings"), 250, 600)
    assert ep("click the save button") == 250
    assert ep("click settings then") == 600          # sentence obviously continues
    assert ep("click the save button no wait") == 600
    assert ep("click the frobnicator") == 600        # target not on screen: wait longer


def test_menu_items_only_exist_while_open():
    env = SimEnv()
    env.start()
    assert "Export" not in [n.label for n in env.tree()]
    x, y = next(n for n in env.tree() if n.label == "File").center
    env.execute(Command("click", x, y))
    assert "Export" in [n.label for n in env.tree()]


def test_profile_from_real_runs_and_replay_samples_from_it():
    from skylark.bench.profile import build_profile
    from skylark.providers.mock import MockProvider
    prof = build_profile(ROOT / "results/gemini-free-tier")
    assert prof["n_calls"] > 50 and prof["ttft_ms"][0] > 500
    p = MockProvider(seed=1, samples=prof)
    f = SimEnv().capture()
    assert p._ttft_ms(f, 1.0, True) in prof["ttft_ms"]
    json.dumps(prof)
