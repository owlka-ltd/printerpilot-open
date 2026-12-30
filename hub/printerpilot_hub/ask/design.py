"""One catalogue shape, its numbers, built and checked -- the FALLBACK path, not the answer to a description.

NOT THE DOOR ANY MORE. ``/v1/ask/design`` asks ``ask/make.py``, which asks the GENERATOR first; this is reached only
when the generator could not get a printable design through the checks, and the customer is then told that what they are
looking at is not the thing they described. Nothing here changed, and it stays deliberately narrow: it is the honest
"closest thing I already know how to make", not an attempt at the brief.

TWO TYPED STEPS, both through the llm seam, neither able to say anything the catalogue does not already contain:

  1. CHOOSE   the allowed set is one key, ``shape``, a choice among the catalogue ids the AI may pick.
  2. SIZE     the allowed set is that shape's own declared numbers (``body.params.<name>``), each with its range.

Between and after them everything is ours: the chosen part is assembled from the catalogue's defaults, the model's
numbers are applied with ``cad.ai.apply_edits``, and the WHOLE document goes back through ``schema.parse`` (every range
plus the shape's own cross-parameter rule, e.g. "a 20 mm hole leaves no wall"). The service then builds and runs the
printability checks exactly as it does for a hand-made design.

STRICT, NOT FORGIVING. If the model asks for any value the seam has to drop (out of range, wrong type, unknown name) the
whole design is REFUSED and nothing is built. Building the shape at its defaults instead would quietly make a different
part from the one described, which is the thing this feature must not do.

NOT CHOSEN BY THE AI: the "draw your own" shapes (a drawn outline is the customer's), anything combining shapes, text,
pictures, position and rotation. Those are refused in words, and the menu route for each remains.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ..cad import ai as cad_ai
from ..cad import schema
from ..cad.schema import Part, PartError
from ..cad.shapes.catalogue import CATALOGUE
from ..llm import AllowedSpec, Context, propose
from . import capabilities

STEP_ID = "body"
PARAM_PREFIX = f"{STEP_ID}.params."
MAX_REQUEST = 500


@dataclass
class DesignAnswer:
    part: Part | None = None
    shape_id: str | None = None
    shape_name: str | None = None
    message: str = ""                 # one plain sentence: what was made, or why not
    rationale: str = ""               # the model's own words, shown as "why", never acted on
    changes: list[dict[str, Any]] = field(default_factory=list)   # what the AI chose, vs the shape's standard sizes
    dropped: list[dict[str, Any]] = field(default_factory=list)
    refused: bool = False

    @property
    def ok(self) -> bool:
        return self.part is not None

    def info(self) -> dict[str, Any]:
        return {"shape": self.shape_id, "shape_name": self.shape_name, "rationale": self.rationale,
                "changes": self.changes, "dropped": self.dropped, "refused": self.message if self.refused else None}


def _refuse(msg: str, **kw: Any) -> DesignAnswer:
    return DesignAnswer(message=msg + " Nothing was made.", refused=True, **kw)


def _catalogue_view() -> list[dict[str, str]]:
    return [{"id": s.id, "name": s.name, "category": s.category, "blurb": s.blurb, "keywords": s.keywords}
            for s in CATALOGUE.shapes if s.id in set(capabilities.design_shape_ids())]


def _start_part(shape_id: str) -> Part:
    shape = CATALOGUE.by_id[shape_id]
    return schema.parse({"schema": schema.SCHEMA_VERSION, "name": shape.name,
                         "ops": [{"id": STEP_ID, "op": "shape", "kind": shape_id, "params": {}}]})


def _size_specs(part: Part) -> dict[str, AllowedSpec]:
    """Only the shape's own numbers. Position, turn and mode of the step are ours to fix, not the model's."""
    return {k: v for k, v in cad_ai.allowed_specs(part).items() if k.startswith(PARAM_PREFIX)}


def _setting_help(shape_id: str) -> list[dict[str, Any]]:
    out = []
    for p in CATALOGUE.by_id[shape_id].params:
        if p.kind not in ("num", "int", "bool", "choice"):
            continue
        d = p.to_dict()
        row = {"key": PARAM_PREFIX + p.name, "label": p.label, "unit": d.get("unit", ""), "help": p.help,
               "default": p.default}
        if p.kind in ("num", "int"):
            row["min"], row["max"] = p.lo, p.hi
        if p.choices:
            row["choices"] = [{"value": v, "label": lab} for v, lab in p.choices]
        if p.when is not None:
            row["only_matters_when"] = {"setting": PARAM_PREFIX + p.when[0], "equals": p.when[1]}
        out.append(row)
    return out


async def choose_shape(provider: Any, request: str, *, printer: dict[str, Any] | None = None) -> tuple[str | None, str, DesignAnswer | None]:
    """-> (shape id, rationale, None) or (None, "", a refusal)."""
    ids = capabilities.design_shape_ids()
    ctx = Context(printer={"name": (printer or {}).get("name")}, settings={},
                  allowed={"shape": AllowedSpec("choice", choices=tuple(ids))},
                  risk_findings=[{"kind": "catalogue", "shapes": _catalogue_view()}])
    goal = ("A customer describes something they want 3D printed. Choose the ONE shape from the catalogue (risk_findings) "
            "that best matches, and return it as a single edit: key 'shape', value the shape's id exactly as listed, "
            "why one short sentence. If nothing in the catalogue fits, or the request needs several shapes joined, "
            "a freehand outline, lettering or a picture, return no edits and say so plainly in 'refused'. "
            "Do not pick an adjacent shape just to give an answer. The customer asked: " + request.strip()[:MAX_REQUEST])
    prop = await propose(ctx, goal, provider=provider)
    if prop.refused:
        return None, "", _refuse(prop.refused, dropped=[d.__dict__ for d in prop.dropped])
    pick = next((e for e in prop.edits if e.key == "shape"), None)
    if pick is None:
        return None, "", _refuse("I could not match that to one of the shapes I can build, and I would rather say so "
                                 "than make something different.", dropped=[d.__dict__ for d in prop.dropped])
    return str(pick.value), pick.why or prop.rationale, None


async def propose_design(provider: Any, request: str, *, printer: dict[str, Any] | None = None,
                         bed: dict[str, Any] | None = None) -> DesignAnswer:
    if not isinstance(request, str) or not request.strip():
        return _refuse("Say what you want made.")
    shape_id, why_shape, refusal = await choose_shape(provider, request, printer=printer)
    if refusal is not None:
        return refusal
    shape = CATALOGUE.by_id[shape_id]
    part = _start_part(shape_id)
    specs = _size_specs(part)
    ctx = Context(printer={"name": (printer or {}).get("name"), "bed_mm": bed},
                  settings={k: v for k, v in schema.editable_values(part).items() if k in specs}, allowed=specs,
                  risk_findings=[{"kind": "shape", "id": shape.id, "name": shape.name, "blurb": shape.blurb,
                                  "settings": _setting_help(shape.id)}])
    goal = (f"Size this {shape.name.lower()} for the customer's request using ONLY the settings under 'allowed'. "
            "Units are millimetres unless a setting says otherwise. Work out sizes from what the customer says (a "
            "handle that is 25 mm across needs a hole a little bigger than 25 mm). Change only what the request "
            "implies; leave the rest at the standard value. Keep the part inside the printer's bed when one is given. "
            "If the request cannot be met with these settings, return no edits and say why in 'refused'. "
            "The customer asked: " + request.strip()[:MAX_REQUEST])
    prop = await propose(ctx, goal, provider=provider)
    base = dict(shape_id=shape.id, shape_name=shape.name, rationale=prop.rationale or why_shape)
    if prop.refused:
        return _refuse(f"I picked the {shape.name.lower()}, but {prop.refused.rstrip('.')}.", **base)
    if prop.dropped:
        d = prop.dropped[0]
        extra = f" (and {len(prop.dropped) - 1} more)" if len(prop.dropped) > 1 else ""
        label = d.key[len(PARAM_PREFIX):] if d.key.startswith(PARAM_PREFIX) else d.key
        return _refuse(f"I picked the {shape.name.lower()}, but the sizes I worked out were not acceptable: "
                       f"{label} = {d.proposed} {d.reason}{extra}.",
                       dropped=[x.__dict__ for x in prop.dropped], **base)
    edits = {e.key: e.value for e in prop.edits[:cad_ai.MAX_EDITS]}
    try:
        built = cad_ai.apply_edits(part, edits)
    except PartError as e:                                  # the schema's own sentence, including the shape's rule
        return _refuse(f"I picked the {shape.name.lower()}, but these sizes do not work together: {e.reason}", **base)
    changes = cad_ai.describe_changes(part, edits, {e.key: e.why for e in prop.edits})
    msg = (f"Made a {shape.name.lower()}: {shape.blurb.rstrip('.')}." if changes else
           f"Made a {shape.name.lower()} at its standard sizes, because nothing in the request called for other sizes.")
    return DesignAnswer(part=built, shape_id=shape.id, shape_name=shape.name, message=msg,
                        rationale=base["rationale"], changes=changes)
