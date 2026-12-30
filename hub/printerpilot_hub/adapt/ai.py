"""The AI's two jobs in the adapt flow (docs/SPEC-ADAPT-FLOW.md section 4), through the typed seam only.

DOES: write the explanation in the customer's words, and propose DEPARTURES as typed edits to the intent map.
MUST NOT: write G-code, a config or a command. The seam returns only validated scalar edits for keys in the
caller's allowed set; this module re-checks each against the intent map and the customer's locks, and applies
them through the same path as any other carried value.

Both functions return None when no provider is set up or the provider fails. The adaptation never depends on
them: with no AI the flow is the same deterministic one with plainer wording.
"""
from __future__ import annotations

from typing import Any

from ..llm import AllowedSpec, Context, explain, propose
from ..slicer import intent as intent_mod


def allowed_specs(im: intent_mod.IntentMap, keys: list[str], printer_class: str | None,
                  filament_class: str | None) -> dict[str, AllowedSpec]:
    out: dict[str, AllowedSpec] = {}
    for k in keys:
        if not im.allows(k):
            continue
        e, a = im.entry(k), im.allowed(k, printer_class, filament_class)
        t = e["type"]
        if t == "bool":
            out[k] = AllowedSpec("bool")
        elif t == "enum":
            out[k] = AllowedSpec("choice", choices=tuple(a["values"]))
        else:
            out[k] = AllowedSpec("int" if t == "int" else "number", a["min"], a["max"])
    return out


def _scalar(v: Any) -> Any:
    s = str(v[0] if isinstance(v, list) and v else v).rstrip("%")
    for conv in (int, float):
        try:
            return conv(s)
        except ValueError:
            pass
    return s


async def propose_departures(provider: Any, im: intent_mod.IntentMap, *, printer: dict[str, Any],
                             current: dict[str, Any], model_facts: dict[str, Any], locks: set[str],
                             printer_class: str | None, filament_class: str | None
                             ) -> tuple[dict[str, Any], dict[str, Any]] | None:
    """-> ({key: normalised value}, info) or None. Locked keys are never offered to the model at all."""
    if provider is None:
        return None
    keys = [k for k in im.keys() if k not in locks]
    ctx = Context(printer={k: printer.get(k) for k in ("name", "brand", "model", "shape")},
                  settings={k: _scalar(current[k]) for k in keys if k in current},
                  allowed=allowed_specs(im, keys, printer_class, filament_class),
                  risk_findings=[{"kind": "model_size", **model_facts}])
    goal = ("This model was prepared for a different printer and is being adapted to this one. Propose changes "
            "ONLY where the model's size suggests the defaults would fail (for example very thin or tall parts). "
            "If the defaults are fine, return no edits.")
    try:
        prop = await propose(ctx, goal, provider=provider)
    except Exception:
        return None
    out: dict[str, Any] = {}
    for e in prop.edits:
        if e.key in locks:
            continue
        v = im.check(e.key, e.value, printer_class, filament_class)
        if v.ok:
            out[e.key] = v.value
    return out, {"rationale": prop.rationale, "confidence": prop.confidence, "refused": prop.refused,
                 "dropped": [d.__dict__ for d in prop.dropped], "applied": sorted(out)}


async def explain_result(provider: Any, facts: dict[str, Any]) -> str | None:
    """Two or three plain sentences about the result, or None."""
    if provider is None:
        return None
    ctx = Context(printer={"name": facts.get("printer_name")}, settings={}, allowed={},
                  risk_findings=[{"kind": "adaptation", **{k: v for k, v in facts.items() if k != "printer_name"}}])
    try:
        text = await explain(ctx, "In two short plain-English sentences for a hobbyist, say what was changed to "
                                  "adapt this model to their printer and what to watch for. Use only the facts given.",
                             provider=provider)
    except Exception:
        return None
    return text.strip() or None
