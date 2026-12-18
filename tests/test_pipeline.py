import asyncio
from skylark.bench.run import run_once
from skylark.bench.tasks import TASK_BY_ID
from skylark.pipeline.config import LADDER, variant

P = "mock:fast"


async def go(task, cfg, seed=1):
    return await asyncio.wait_for(run_once(TASK_BY_ID[task], cfg, P, seed), 30)


async def test_every_rung_completes_basic_tasks():
    for cfg in LADDER:
        for t in ("save", "two_step", "type"):
            r = await go(t, cfg)
            assert r["success"] and not r["timeout"], (cfg.name, t)


async def test_pipeline_beats_sequential_baseline_on_first_action():
    a = await go("two_step", LADDER[0])
    b = await go("two_step", LADDER[3])
    assert b["first_ms"] < a["first_ms"]


async def test_guard_rescues_ui_shift_that_breaks_unguarded_pipeline():
    assert not (await go("shift_early", LADDER[3]))["success"]    # speculative click lands on old position
    r = await go("shift_early", LADDER[4])
    assert r["success"] and r["stale_aborts"] >= 1


async def test_self_correction_never_clicks_the_retracted_target():
    for cfg in (LADDER[3], LADDER[4], LADDER[6]):
        r = await go("correction", cfg)
        assert r["success"] and r["wrong_clicks"] == 0


async def test_tree_path_makes_no_model_calls():
    r = await go("workflow", LADDER[6])
    assert r["success"] and r["model_calls"] == 0


async def test_heavy_animation_does_not_trigger_extra_inference():
    r = await go("heavy_anim", variant(LADDER[2]))
    assert r["success"] and r["model_calls"] == 1 and r["frames_dropped_backpressure"] >= 0
