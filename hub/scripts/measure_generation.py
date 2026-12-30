"""Run a REAL request through the generation path with the real model and measure what the sandbox limits actually see.

    cd hub && PYTHONPATH=. .venv/bin/python scripts/measure_generation.py "A gear train ..." [more requests]

Uses the Mac's own Claude subscription through the same `claude` command the hub uses (no API key). For each attempt it prints
how long the script ran, its peak resident memory, its outcome, and how long measuring the result took, and keeps every
script it was given under ``$MEASURE_OUT`` (default /tmp/pp-generation-measure), so a failure can be read afterwards.

It exists so the sandbox's caps (``DEFAULT_WALL_S``, ``DEFAULT_MEM_MB``, ``DEFAULT_CPU_S``) are set from what real designs
need, not guessed.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import time
from pathlib import Path

from printerpilot_hub.ask import generate as G
from printerpilot_hub.cad import checks, sandbox
from printerpilot_hub.cad.service import CadService
from printerpilot_hub.cad.worker import InlineKernel
from printerpilot_hub.llm.capabilities import ModelCapabilities
from printerpilot_hub.llm.providers.claude_cli import ClaudeCLIProvider

OUT = Path(os.environ.get("MEASURE_OUT", "/tmp/pp-generation-measure"))
ENTRY = {"id": "a1", "name": "A1", "family": "bambu", "brand": "bambu", "model": "a1", "shape": "bedslinger"}


async def one(request: str, tag: str) -> dict:
    OUT.mkdir(parents=True, exist_ok=True)
    rows: list[dict] = []
    real_run = sandbox.run_script_async

    async def logged(source, **kw):
        t = time.monotonic()
        r = await real_run(source, **kw)
        rows.append({"stage": "sandbox", "kind": r.kind or "ok", "seconds": r.seconds, "peak_mb": round(r.peak_mb),
                     "script_bytes": len(source.encode()), "reason": r.reason[:200]})
        (OUT / f"{tag}-attempt{len(rows)}.py").write_text(source)
        return r
    G.sandbox.run_script_async = logged
    work = Path(tempfile.mkdtemp(prefix="pp-measure-", dir=str(OUT)))
    svc = CadService(work / "cad", InlineKernel(), bed_lookup=lambda e: (checks.Bed(256, 256, 256, "A1"), None))
    real_check = svc.check_generated

    async def timed_check(step, pieces, entry):
        t = time.monotonic()
        try:
            return await real_check(step, pieces, entry)
        finally:
            rows.append({"stage": "measure", "seconds": round(time.monotonic() - t, 2)})
    svc.check_generated = timed_check
    provider = ClaudeCLIProvider(provider_id="claude", base_url="", model="sonnet", key=None,
                                 capabilities=ModelCapabilities())
    t0 = time.monotonic()
    try:
        o = await G.generate_part(provider, svc, request, entry=ENTRY)
    finally:
        G.sandbox.run_script_async = real_run
        await svc.close()
    res = {"request": request, "ok": o.ok, "total_s": round(time.monotonic() - t0, 1), "message": o.message,
           "questions": o.questions, "attempts": [a.__dict__ for a in o.attempts], "rows": rows}
    if o.revision:
        res["pieces"] = o.revision["part"]["generated"]["pieces"]
        res["checks"] = [(c["check"], c["status"]) for c in o.revision["checks"]]
    (OUT / f"{tag}.json").write_text(json.dumps(res, indent=1))
    return res


async def main() -> None:
    for i, req in enumerate(sys.argv[1:], 1):
        r = await one(req, f"req{i}")
        print(json.dumps(r, indent=1), flush=True)


if __name__ == "__main__":
    asyncio.run(main())
