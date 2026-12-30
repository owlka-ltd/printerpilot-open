"""The AI's one job in the design flow, through the typed seam only: change the NUMBERS of an existing part.

DOES: read "make the pot a bit taller and the walls thicker" and propose new values for numbers that already exist
in the part, each inside the range the schema allows for that field.
MUST NOT: write code, add or remove steps, name a file, or choose the words that go on a part. The seam
(``llm.propose``) returns only validated scalars for keys in the allowed set; this module then applies them to the
document and runs the WHOLE document back through ``schema.parse``, so a change that is fine alone and wrong beside
another (walls thicker than the pot is wide) is refused with the schema's own sentence.

Adding a feature ("emboss the school logo on the back") is not done here. It arrives as a typed step from the app,
because the words and the picture are the customer's and must reach the part exactly as supplied; a model that
could write them could also change them.

Returns None when no provider is set up or the provider fails; the typed route works without any AI.
"""
from __future__ import annotations

import copy
from typing import Any

from ..llm import AllowedSpec, Context, propose
from . import formula, schema
from .schema import Part
from .shapes.catalogue import CATALOGUE

MAX_EDITS = 12


def allowed_specs(part: Part) -> dict[str, AllowedSpec]:
    out: dict[str, AllowedSpec] = {}
    for o in part.ops:
        for f in schema.OPS[o["op"]]:
            if f.kind == "params" and f.name in o:
                for sp in CATALOGUE.by_id[o["kind"]].params:           # a shape's own numbers, each with its own range
                    k = f"{o['id']}.params.{sp.name}"
                    if sp.kind == "bool":
                        out[k] = AllowedSpec("bool")
                    elif sp.kind == "choice":
                        out[k] = AllowedSpec("choice", choices=tuple(c[0] for c in sp.choices))
                    elif sp.kind in ("num", "int"):
                        out[k] = AllowedSpec("int" if sp.kind == "int" else "number", sp.lo, sp.hi)
                continue
            if f.name not in o or f.name in ("mode", "kind"):
                continue
            k = f"{o['id']}.{f.name}"
            if f.kind == "bool":
                out[k] = AllowedSpec("bool")
            elif f.kind == "choice":
                out[k] = AllowedSpec("choice", choices=f.choices)
            elif f.kind in ("num", "int"):
                out[k] = AllowedSpec("int" if f.kind == "int" else "number", f.lo, f.hi)
            elif f.kind in ("vec3", "vec2"):
                for i in range(len(o[f.name])):
                    out[f"{k}.{i}"] = AllowedSpec("number", f.lo, f.hi)
    for v in part.variables:                # change one and everything that follows it moves; the parse checks the result
        out[f"{schema.VAR_PREFIX}.{v['name']}"] = AllowedSpec("number", -formula.MAX_ABS, formula.MAX_ABS)
    return out


def _labels(part: Part) -> dict[str, tuple[str, str]]:
    """{"<step>.<field>[.<i>]": (what a customer calls it, unit)} for every number the AI may change."""
    out: dict[str, tuple[str, str]] = {}
    for o in part.ops:
        for f in schema.OPS[o["op"]]:
            if f.kind == "params" and f.name in o:
                for sp in CATALOGUE.by_id[o["kind"]].params:
                    out[f"{o['id']}.params.{sp.name}"] = (sp.label, sp.unit)
            elif f.kind in ("vec3", "vec2"):
                for i, axis in enumerate("xyz"[: 3 if f.kind == "vec3" else 2]):
                    out[f"{o['id']}.{f.name}.{i}"] = (f"{f.label} ({axis})", f.unit)
            else:
                out[f"{o['id']}.{f.name}"] = (f.label, f.unit)
    for v in part.variables:
        out[f"{schema.VAR_PREFIX}.{v['name']}"] = (f"the variable '{v['name']}'" + (f" (now {v['formula']})" if v.get("formula")
                                                                                  else ""), "")
    return out


def describe_changes(part: Part, edits: dict[str, Any], why: dict[str, str] | None = None) -> list[dict[str, Any]]:
    """What a set of edits does to THIS part, for the customer: each number's name, what it was, what it becomes and
    the reason the AI gave. Computed from the part and the validated edits, never from the model's own account."""
    before, labels = schema.editable_values(part), _labels(part)
    return [{"key": k, "label": labels.get(k, (k, ""))[0], "unit": labels.get(k, (k, ""))[1], "from": before.get(k),
             "to": v, "why": (why or {}).get(k, "")} for k, v in sorted(edits.items()) if before.get(k) != v]


async def propose_changes(provider: Any, part: Part, instruction: str, *, printer: dict[str, Any] | None = None,
                          bed: dict[str, Any] | None = None, size_mm: list[float] | None = None
                          ) -> tuple[dict[str, Any], dict[str, Any]] | None:
    """-> ({key: value}, info) or None. ``info`` carries the model's rationale and anything the seam refused."""
    if provider is None:
        return None
    ctx = Context(printer={"name": (printer or {}).get("name"), "bed_mm": bed},
                  settings=schema.editable_values(part), allowed=allowed_specs(part),
                  risk_findings=[{"kind": "part", "name": part.name, "size_mm": size_mm,
                                  "steps": [{"id": o["id"], "what": schema.OP_LABELS[o["op"]]} for o in part.ops]}])
    goal = ("Change this 3D-printable part as the customer asks, using ONLY the numbers listed under 'allowed'. "
            "Units are millimetres. Keep the part inside the printer's bed when one is given. If the request "
            "needs something other than changing those numbers (adding or removing a feature, other words), "
            "return no edits and say so in 'refused'. The customer asked: " + instruction.strip()[:500])
    try:
        prop = await propose(ctx, goal, provider=provider)
    except Exception:
        return None
    edits = {e.key: e.value for e in prop.edits[:MAX_EDITS]}
    return edits, {"rationale": prop.rationale, "confidence": prop.confidence, "refused": prop.refused,
                   "dropped": [d.__dict__ for d in prop.dropped], "applied": sorted(edits),
                   "changes": describe_changes(part, edits, {e.key: e.why for e in prop.edits})}


def apply_edits(part: Part, edits: dict[str, Any], released: list[str] | None = None) -> Part:
    """The part with every edit applied and the whole thing validated. Raises ``schema.PartError``.

    An edit to a number that follows a variable drops that link (``schema.release_overridden_links``), or the variable
    would put the old number straight back; ``released`` collects the sentence about each one."""
    doc = copy.deepcopy(part.to_dict())        # to_dict copies each step one level deep; a shape's params would be shared
    for k, v in edits.items():
        schema.set_in(doc, k, v)
    dropped = schema.release_overridden_links(part, doc)
    if released is not None:
        released.extend(dropped)
    return schema.parse(doc)
