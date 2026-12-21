"""The traditional loop the task asks us to beat:
   wait for the whole request -> screenshot -> model -> wait for full reply -> act -> repeat (verify)."""
from __future__ import annotations

import asyncio

from ..nlu import Step, parse_steps
from ..trace import Recorder
from .config import Config
from ..providers.base import image_space
from .parser import JsonlStream, to_command


async def run_sequential(env, provider, intent, cfg: Config, rec: Recorder) -> None:
    text = ""
    async for ev in intent:               # nothing can start before the user finishes + endpointing
        text = ev.text
        if ev.final:
            break
    all_steps = parse_steps(text)
    history: list[Step] = []
    for turn in range(cfg.max_steps):
        frame = await asyncio.to_thread(env.capture)
        rec.mark("infer_start", speculative=False, session=turn, frame_age_ms=0.0)
        rec.inc("model_calls")
        stream, parser, cmds, first = provider.stream(
            frame, text, history, single_step=not cfg.batch, scale=cfg.scale,
            persistent=cfg.persistent), JsonlStream(), [], False
        async for chunk in stream:        # full reply is awaited before anything is executed
            if not first:
                first = True
                rec.mark("first_chunk", session=turn)
            for d in parser.feed(chunk):
                c = to_command(d, frame, rec.t(), image_space(provider, frame, cfg.scale))
                if c:
                    cmds.append(c)
                    if c.action != "done":
                        rec.mark("cmd", session=turn, action=c.action, via="model")
        rec.mark("infer_end", session=turn)
        acts = [c for c in cmds if c.action != "done"]
        if not acts:
            return
        for c in acts:
            res = await asyncio.to_thread(env.execute, c)
            rec.mark("exec", action=c.action, target=c.target, hit=res.hit, ok=res.ok, via="model",
                     ready=round(c.t_parsed, 1), session=turn)
            history.append(all_steps[len(history)] if len(history) < len(all_steps) else Step(c.action, c.target, c.text))
        if cfg.batch:
            return                         # batched mode trusts the plan; no verification screenshot
