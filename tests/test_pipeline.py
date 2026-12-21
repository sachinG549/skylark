import asyncio
from skylark.bench.run import run_once
from skylark.bench.tasks import TASK_BY_ID
from skylark.pipeline.config import LADDER, variant

P = "mock:fast"
SEQ, BATCH, CONC, SPEC, GUARD, RESTART, TUNED, INDEX, ADAPTIVE, TREE = range(10)


async def go(task, cfg, seed=1, provider=P):
    return await asyncio.wait_for(run_once(TASK_BY_ID[task], cfg, provider, seed, preroll_ms=1200), 40)


async def test_every_rung_completes_basic_tasks():
    for cfg in LADDER:
        for t in ("save", "two_step", "type"):
            r = await go(t, cfg)
            assert r["success"] and not r["timeout"], (cfg.name, t)


async def test_pipeline_beats_sequential_baseline_on_first_action():
    a = await go("two_step", LADDER[SEQ])
    b = await go("two_step", LADDER[SPEC])
    assert b["first_ms"] < a["first_ms"]


async def test_guard_rescues_ui_shift_that_breaks_unguarded_pipeline():
    assert not (await go("shift_early", LADDER[SPEC]))["success"]    # speculative click lands on old position
    r = await go("shift_early", LADDER[GUARD])
    assert r["success"] and r["stale_aborts"] >= 1


async def test_restart_replans_on_the_new_screen_instead_of_aborting_at_click_time():
    r = await go("shift_early", LADDER[RESTART], provider="mock:medium")
    assert r["success"] and r["restarts"] >= 1


async def test_self_correction_never_clicks_the_retracted_target():
    for cfg in (LADDER[SPEC], LADDER[GUARD], LADDER[INDEX], LADDER[TREE]):
        r = await go("correction", cfg)
        assert r["success"] and r["wrong_clicks"] == 0, cfg.name


async def test_adaptive_endpointing_trades_hesitations_for_speed():
    r = await go("save", LADDER[ADAPTIVE])
    assert r["success"] and r["bd_endpoint"] < 300          # complete command, target in the index: short wait
    r = await go("correction", LADDER[ADAPTIVE])
    assert r["endpoint_cut"] and not r["success"]           # the 350 ms hesitation ends the turn: measured cost


async def test_tree_path_makes_no_model_calls():
    r = await go("workflow", LADDER[TREE])
    assert r["success"] and r["model_calls"] == 0


async def test_heavy_animation_does_not_trigger_extra_inference():
    r = await go("heavy_anim", LADDER[CONC])
    assert r["success"] and r["model_calls"] == 1
    r = await go("heavy_anim", LADDER[INDEX])
    assert r["success"] and r["model_calls"] <= 2 and r["restarts"] == 0   # animated band is masked


async def test_dependent_step_needs_the_closed_loop():
    assert not (await go("menu", LADDER[BATCH]))["success"]   # a batched plan cannot see Export yet
    for cfg in (LADDER[CONC], LADDER[INDEX], LADDER[TREE]):
        r = await go("menu", cfg)
        assert r["success"] and r["continuations"] >= 1, cfg.name


async def test_screen_index_takes_the_model_off_the_critical_path():
    r = await go("save", LADDER[INDEX], provider="mock:medium")
    assert r["success"] and r["via_first"] == "index" and r["index_ready_at_final"]
    assert r["model_calls"] == 1 and r["bd_model"] < 5      # the one call happened before the user spoke


async def test_stale_index_is_not_used_after_the_screen_changed():
    r = await go("late_change", LADDER[INDEX], provider="mock:medium")
    assert r["success"] and r["wrong_clicks"] == 0


async def test_zero_latency_model_shows_pipeline_overhead():
    r = await go("save", variant(LADDER[SPEC], speculate=False), provider="mock:zero")
    assert r["success"] and r["bd_dispatch"] < 60


async def test_request_outside_the_grammar_still_goes_to_the_model():
    from skylark.env.sim import SimEnv
    from skylark.intent import ScriptedIntent, make_speech
    from skylark.pipeline.concurrent import ConcurrentAgent
    from skylark.providers.mock import MockProvider
    from skylark.trace import Recorder
    rec, env, prov = Recorder(), SimEnv(), MockProvider("fast", 1)
    env.start()
    agent = ConcurrentAgent(env, prov, ScriptedIntent(make_speech("make the screen darker"), rec), LADDER[INDEX], rec)
    await asyncio.wait_for(agent.run(), 20)
    assert rec.first("freeform") and rec.first("infer_start")  # the model was asked, not silently skipped
