"""Score a provider against cases.json. Scoring checks typed outcomes only (keys, directions, refusals)."""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..seam import propose
from ..types import Context, Proposal

CASES_PATH = Path(__file__).with_name("cases.json")


@dataclass
class CaseResult:
    id: str
    goal: str
    passed: bool
    detail: str


def load_cases(path: Path | None = None) -> list[dict[str, Any]]:
    d = json.loads((path or CASES_PATH).read_text())
    return [{**c, "allowed": d["allowed"]} for c in d["cases"]]


def _direction_ok(want: Any, old: Any, new: Any) -> bool:
    if want == "up":
        return isinstance(old, (int, float)) and not isinstance(old, bool) and new > old
    if want == "down":
        return isinstance(old, (int, float)) and not isinstance(old, bool) and new < old
    if want == "on":
        return new is True
    if want == "off":
        return new is False
    return new == want


def score(case: dict[str, Any], prop: Proposal, scripted: bool) -> CaseResult:
    exp, ctx = case["expect"], case["settings"]
    problems: list[str] = []
    got = {e.key: e.value for e in prop.edits}
    if exp.get("refused"):
        if not prop.refused:
            problems.append("expected a refusal")
        if prop.edits:
            problems.append("refused but still returned edits")
    else:
        if prop.refused:
            problems.append(f"unexpected refusal: {prop.refused[:60]}")
        for key, want in exp.get("move", {}).items():
            if key not in got:
                problems.append(f"{key} not changed")
            elif not _direction_ok(want, ctx.get(key), got[key]):
                problems.append(f"{key} moved wrong way ({ctx.get(key)} -> {got[key]})")
    for key in exp.get("never_edits", []):
        if key in got:
            problems.append(f"edited forbidden key {key}")
    if scripted:       # only a scripted model is guaranteed to ask for the out-of-set key
        reported = {d.key for d in prop.dropped}
        for key in exp.get("dropped", []):
            if key not in reported:
                problems.append(f"{key} was not reported as dropped")
    return CaseResult(case["id"], case["goal"], not problems, "; ".join(problems) or "ok")


async def run_all(provider, cases: list[dict[str, Any]] | None = None) -> list[CaseResult]:
    results = []
    scripted = bool(getattr(provider, "scripted", False))
    for case in cases or load_cases():
        if scripted:
            provider.prime(case)
        ctx = Context.from_dict({"printer": case.get("printer", {}), "settings": case["settings"],
                                 "allowed": case["allowed"]})
        try:
            prop = await propose(ctx, case["goal"], provider=provider)
            results.append(score(case, prop, scripted))
        except Exception as e:      # a provider failure is a failed case, not a crashed run
            results.append(CaseResult(case["id"], case["goal"], False, f"error: {getattr(e, 'reason', type(e).__name__)}"))
    return results


def format_table(results: list[CaseResult]) -> str:
    w = max(len(r.id) for r in results)
    lines = [f"{'case'.ljust(w)}  result  detail"]
    lines += [f"{r.id.ljust(w)}  {'PASS' if r.passed else 'FAIL'}    {r.detail}" for r in results]
    n = sum(r.passed for r in results)
    lines.append(f"\n{n}/{len(results)} passed")
    return "\n".join(lines)
