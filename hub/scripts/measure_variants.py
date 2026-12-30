"""Run REAL briefs through the several-options path with the real model and measure how different the options really are.

    cd hub && PYTHONPATH=. .venv/bin/python scripts/measure_variants.py            # the three stock briefs
    cd hub && PYTHONPATH=. .venv/bin/python scripts/measure_variants.py "..." ...  # your own

Uses the Mac's own Claude subscription through the same `claude` command the hub uses (NO API key), exactly as
``measure_generation.py`` does. For each brief it prints the options that survived the printability checks, the
measured distance between every pair, the CLOSEST pair, what was dropped and why, and the questions the model asked
about the brief.

It exists because "3 to 5 genuinely different options" is a claim, and the only honest way to make it is to generate
them and measure. If one model call comes back with five rescalings of one part, the closest-pair number says so.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import time
from pathlib import Path

from printerpilot_hub.ask import variants as V
from printerpilot_hub.cad import checks
from printerpilot_hub.cad.service import CadService
from printerpilot_hub.cad.worker import InlineKernel
from printerpilot_hub.llm.capabilities import ModelCapabilities
from printerpilot_hub.llm.providers.claude_cli import ClaudeCLIProvider

OUT = Path(os.environ.get("MEASURE_OUT", "/tmp/pp-variants-measure"))
ENTRY = {"id": "a1", "name": "A1", "family": "bambu", "brand": "bambu", "model": "a1", "shape": "bedslinger"}

# Three briefs of DIFFERENT KINDS on purpose: a mechanism, a moving figure, and a container.
BRIEFS = [
    "A compound gear reducer for a small hobby motor, around 16 to 1, that I can turn by hand to see it work.",
    "An articulated dragon about 15 cm long whose body segments move, printed in one piece with no supports.",
    "A desk tidy that holds a few pens, a stack of 2 inch sticky notes, and leans A4 paper upright.",
]


async def one(request: str, tag: str, count: int) -> dict:
    OUT.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="pp-variants-", dir=str(OUT)))
    svc = CadService(work / "cad", InlineKernel(), bed_lookup=lambda e: (checks.Bed(256, 256, 256, "A1"), None))
    provider = ClaudeCLIProvider(provider_id="claude", base_url="", model="sonnet", key=None,
                                 capabilities=ModelCapabilities())
    t0 = time.monotonic()
    try:
        o = await V.generate_options(provider, svc, request, entry=ENTRY, count=count)
        res = {"brief": request, "ok": o.ok, "total_s": round(time.monotonic() - t0, 1), "rounds": o.rounds,
               "message": o.message, "questions": o.questions, "notes": o.notes,
               "dropped": [{"title": d["title"], "reason": d.get("reason") or d["problem"][:160]} for d in o.dropped],
               "options": [{"n": i, "title": x.title, "approach": x.approach, "pieces": x.pieces,
                            "size_mm": x.chk.res["metrics"]["size_mm"],
                            "volume_cm3": round(x.chk.res["metrics"]["volume_mm3"] / 1000, 1),
                            "measured": {k: round(v, 3) for k, v in x.profile.items()}}
                           for i, x in enumerate(o.options, 1)],
               "spread": o.spread()}
        for i, x in enumerate(o.options, 1):
            (OUT / f"{tag}-option{i}.py").write_text(x.script)
        o.discard_all()
    finally:
        await svc.close()
    (OUT / f"{tag}.json").write_text(json.dumps(res, indent=1))
    return res


def report(r: dict) -> str:
    lines = [f"\n=== {r['brief']}", f"    {r['message']}  [{r['total_s']}s, {r['rounds']} round(s)]"]
    for o in r["options"]:
        x, y, z = o["size_mm"]
        lines.append(f"    {o['n']}. {o['title']}: {x:.0f} x {y:.0f} x {z:.0f} mm, {o['pieces']} piece(s), "
                     f"{o['volume_cm3']} cm3  shape_factor={o['measured']['shape_factor']}")
    for d in r["dropped"]:
        lines.append(f"    dropped: {d['title']} -- {d['reason']}")
    s = r["spread"]
    if s["closest"]:
        lines.append(f"    SPREAD: closest pair {s['closest']['a']}/{s['closest']['b']} = "
                     f"{s['closest']['distance']}, mean = {s['mean']} (twin threshold {s['near_identical_below']})")
        lines.append("    pairs: " + ", ".join(f"{p['a']}/{p['b']}={p['distance']}" for p in s["pairs"]))
    for q in r["questions"]:
        lines.append(f"    asked: {q}")
    for n in r["notes"]:
        lines.append(f"    note: {n}")
    return "\n".join(lines)


async def one_single(request: str, tag: str) -> dict:
    """The SINGLE-part route (`POST /v1/ask/design` -> ``ask/make.make_part``), end to end, for its own sake: the phone
    has to put a timeout on it and that number must come from a measurement, not from a guess. Reports where the time
    went, so a timeout can be set against the worst case rather than the average."""
    OUT.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="pp-single-", dir=str(OUT)))
    svc = CadService(work / "cad", InlineKernel(), bed_lookup=lambda e: (checks.Bed(256, 256, 256, "A1"), None))
    provider = ClaudeCLIProvider(provider_id="claude", base_url="", model="sonnet", key=None,
                                 capabilities=ModelCapabilities())
    from printerpilot_hub.ask import make as M
    t0 = time.monotonic()
    try:
        o = await M.make_part(provider, svc, request, entry=ENTRY,
                              bed={"width_mm": 256, "depth_mm": 256, "height_mm": 256})
        res = {"brief": request, "route": o.route, "created": o.created,
               "total_s": round(time.monotonic() - t0, 1), "message": o.message,
               "attempts": o.info.get("generator", o.info).get("attempts")}
        if o.revision:
            res["size_mm"] = o.revision["dimensions_mm"]
            (OUT / f"{tag}.py").write_text(o.revision["part"]["generated"]["script"])
    finally:
        await svc.close()
    (OUT / f"{tag}.json").write_text(json.dumps(res, indent=1))
    return res


async def main() -> None:
    count = int(os.environ.get("MEASURE_COUNT", "4"))
    args = sys.argv[1:]
    single = "--single" in args
    briefs = [a for a in args if a != "--single"] or BRIEFS
    for i, req in enumerate(briefs, 1):
        if single:
            r = await one_single(req, f"single{i}")
            print(f"\n=== {r['brief']}\n    route={r['route']} created={r['created']} "
                  f"[{r['total_s']}s, {len(r['attempts'] or [])} failed attempt(s)]\n    {r['message'][:200]}",
                  flush=True)
        else:
            print(report(await one(req, f"brief{i}", count)), flush=True)


if __name__ == "__main__":
    asyncio.run(main())
