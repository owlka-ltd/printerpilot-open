"""Ask to change a slice: "make this stronger", "use less filament" -> typed edits to slicer settings.

WHAT IT CAN REACH. Every setting the "All settings" screen can reach, because both read the same schema
(``ask/reach.py``). It used to be the 32 in ``slicer/intent_map.json``, and the assistant told the customer it could not
change anything else, which was a limit someone had written and not one that existed. The intent map is no longer a
whitelist here. It still supplies two things it is good at: the plain-English meaning of the settings people ask about
most, and the automatic departures the adapt flow proposes with nobody asking (``adapt/ai.py``).

It may also choose a different machine, print or filament PRESET, from the ones Orca lists for the customer's printer.

Each proposal is checked more ways than the model is trusted:

  * the seam drops anything outside what was offered, of the wrong type, or outside its range (``llm.propose``);
  * ``Reach.check_proposals`` re-checks every survivor against the schema's own type and limits and the customer's
    LOCKS, and refuses a change with no reason a person could read;
  * a change that needs a CONFIRMATION (``Reach.gate``: a script that runs on the printer, a program that runs on the
    computer) is HELD, not applied, and listed in ``needs_confirmation`` with the
    exact lines it would add and remove. It is a safety check and the answer says so. It is applied only when the
    customer's confirmation arrives with the same change.

REFUSED, NOT CLAMPED. A value outside a range is refused with the number and the limit.

PARTIAL IS ALLOWED HERE, UNLIKE A DESIGN. Slicer settings are independent: three good edits and one refused edit still
describe a coherent candidate, and the plan card shows exactly what changed.

NOTHING IS SAVED. The edits become the OVERRIDES of a CANDIDATE slice, next to the BASELINE slice the hub runs first;
the plan card is the diff, including any setting that moved that nobody asked about (``unexplained``). Undo is not using
the candidate; ``info()["undo"]`` also says what every changed setting was, so a client that merged the changes into
its own "only what I changed" list can put each one back exactly.
"""
from __future__ import annotations

import difflib
from dataclasses import dataclass, field
from typing import Any

from ..adapt.ai import _scalar
from ..llm import Context, propose
from ..slicer import intent as intent_mod
from ..slicer import plan as plan_mod
from .reach import MAX_TEXT_CHARS, Reach, explained

MAX_EDITS = 12
MAX_REQUEST = 500
PRESET_PREFIX = "preset:"                      # a pseudo-key: the model chooses a preset the way it sets a setting
PRESET_KINDS = ("machine", "process", "filament")
_PRESET_LABEL = {"machine": "Printer profile", "process": "Print profile", "filament": "Filament"}


@dataclass
class SliceAnswer:
    proposals: list[plan_mod.Proposal] = field(default_factory=list)
    changes: list[dict[str, Any]] = field(default_factory=list)       # what will change, for display
    refused_edits: list[dict[str, Any]] = field(default_factory=list)  # asked for and refused, with the reason
    held: list[dict[str, Any]] = field(default_factory=list)          # needs the customer's yes first, NOT applied
    preset_choices: dict[str, str] = field(default_factory=dict)      # kind -> preset name
    rationale: str = ""
    confidence: float = 0.0
    message: str = ""
    refused: str | None = None

    @property
    def ok(self) -> bool:
        return bool(self.proposals or self.preset_choices)

    def info(self) -> dict[str, Any]:
        # `edits` is the typed form of what was accepted. A client sends it back to REPLAY the same changes with no model
        # call (and with one removed, to undo it): replays go through the same checks again.
        # `needs_confirmation` are the changes NOT applied until the customer says yes; each carries `edit`, the typed
        # form to send back with `confirmed`. `undo.restores` is what each applied setting was before.
        return {"rationale": self.rationale, "confidence": self.confidence, "refused": self.refused,
                "changes": self.changes, "refused_edits": self.refused_edits, "message": self.message,
                "edits": [{"key": p.key, "value": p.value, "why": p.why} for p in self.proposals],
                "presets": dict(self.preset_choices),
                "needs_confirmation": self.held,
                "undo": {"restores": {c["key"]: c["from"] for c in self.changes},
                         "how": "Nothing is saved. Drop these changes and every setting is as it was."}}


# ------------------------------------------------------------------------------------------------ saying it
def _show(d: Any, v: Any, unit: str = "") -> str:
    """A value as a person reads it: on/off for a switch, the unit after a number, a short stand-in for a script."""
    if v is None:
        return "not set"
    s = str(_scalar(v)) if not isinstance(v, str) or len(v) < 60 else v
    if d is not None and d.type in ("coPercent", "coPercents") and not s.endswith("%"):
        s += "%"
    elif d is not None and d.type in ("coFloatOrPercent", "coFloatsOrPercents") and str(v).rstrip().endswith("%"):
        s += "%"
    if d is not None and d.type in ("coBool", "coBools"):
        return "on" if s in ("1", "true", "True") else "off"
    if d is not None and d.type in ("coString", "coStrings"):
        n = len([ln for ln in s.splitlines() if ln.strip()])
        return "empty" if not s.strip() else f"{n} line{'s' if n != 1 else ''}"
    return s + ("" if s.endswith("%") or not unit else f" {unit}")


def _text_diff(before: Any, after: Any) -> dict[str, list[str]]:
    a = _as_str(before).splitlines()
    b = _as_str(after).splitlines()
    added, removed = [], []
    for ln in difflib.ndiff(a, b):
        if ln.startswith("+ "):
            added.append(ln[2:])
        elif ln.startswith("- "):
            removed.append(ln[2:])
    return {"added": added, "removed": removed}


def _as_str(v: Any) -> str:
    return "" if v is None else str(v[0] if isinstance(v, (list, tuple)) and v else v)


def _sentence(label: str, d: Any, before: Any, after: Any, why: str, unit: str) -> str:
    if d is not None and d.type in ("coString", "coStrings"):
        diff = _text_diff(before, after)
        what = f"{label}: {len(diff['added'])} line(s) added, {len(diff['removed'])} removed."
    elif before is None:
        what = f"{label}: set to {_show(d, after, unit)}."
    else:
        what = f"{label}: {_show(d, before, unit)} to {_show(d, after, unit)}."
    return f"{what} {why.strip()}".strip()


def _row(reach: Reach, im: intent_mod.IntentMap | None, key: str, label: str, before: Any, after: Any,
         why: str) -> dict[str, Any]:
    d = reach._def(key)
    unit = (im.entry(key).get("unit", "") if im is not None and im.allows(key) else "")
    row = {"key": key, "label": label, "from": before, "to": after, "unit": unit, "why": why,
           "sentence": _sentence(label, d, before, after, why, unit)}
    if d is not None and d.type in ("coString", "coStrings"):
        row["diff"] = _text_diff(before, after)
    return row


def _label(reach: Reach, im: intent_mod.IntentMap | None, key: str, labels: dict[str, str]) -> str:
    if labels.get(key):
        return labels[key]
    d = reach._def(key)
    if d is not None and d.label:
        return d.label
    if im is not None and im.allows(key):
        return im.entry(key)["label"]
    return key


# ------------------------------------------------------------------------------------------------ checking
def validate(cand: list[plan_mod.Proposal], reach: Reach, *, current: dict[str, Any], locks: set[str],
             labels: dict[str, str] | None = None, has_setting: Any = None, confirmed: set[str] | None = None,
             im: intent_mod.IntentMap | None = None, presets: dict[str, dict[str, Any]] | None = None
             ) -> SliceAnswer:
    """Every candidate edit, checked the same way whoever proposed it (the model, or a replay from the client).
    ``has_setting(key)`` says whether the chosen profile carries the setting at all (None = the schema's scope decides).
    ``confirmed`` are the (key, value) pairs the customer has already said yes to: a yes covers that value only.
    ``presets`` is ``{kind: {"current": name, "choices": [names]}}`` for the preset pseudo-keys."""
    labels = labels or {}
    confirmed = confirmed or set()
    out = SliceAnswer()
    settings = [p for p in cand if not p.key.startswith(PRESET_PREFIX)]
    for p in cand:
        if p.key.startswith(PRESET_PREFIX):
            _validate_preset(out, p, locks, presets or {})
    # THE ASSISTANT'S OWN BAR, higher than the slicing door's (which only wants a reason to exist): a change it cannot
    # explain in words a person can read is worse than one it leaves alone, so it is refused and not shown with a blank.
    unexplained = [p for p in settings if p.key not in locks and not explained(p.why)]
    settings = [p for p in settings if p not in unexplained]
    accepted, rejected = reach.check_proposals(settings, locks, labels=labels, current=current)
    rejected = [plan_mod.Rejection(p.key, f"No reason was given for changing {labels.get(p.key) or p.key}; every "
                                   "change needs one in plain words.", "no_reason") for p in unexplained] + rejected
    out.refused_edits += [{"key": r.key, "label": labels.get(r.key) or r.key, "proposed": None, "reason": r.reason}
                          for r in rejected]
    for p in accepted:
        label = _label(reach, im, p.key, labels)
        before = _scalar(current[p.key]) if p.key in current and not _is_text(reach, p.key) else \
            (_as_str(current.get(p.key)) if p.key in current else None)
        why = None
        if has_setting is not None and not has_setting(p.key):
            why = f"This printer's profile has no {label.lower()} setting to change."
        if why is None and before is not None and str(_scalar(p.value) if not _is_text(reach, p.key) else p.value) \
                == str(before):
            why = f"{label} is already {_show(reach._def(p.key), before)}."
        if why:
            out.refused_edits.append({"key": p.key, "label": label, "proposed": str(p.value)[:60], "reason": why})
            continue
        row = _row(reach, im, p.key, label, before, p.value, p.why)
        gate = None if reach.is_confirmed(confirmed, p.key, p.value) else reach.gate(p.key, p.value, current)
        if gate is not None:
            out.held.append({**row, "gate": gate.to_dict(), "edit": {"key": p.key, "value": p.value, "why": p.why},
                             "confirm": {"key": p.key, "value": p.value}})
            continue
        out.proposals.append(p)
        out.changes.append(row)
    return out


def _is_text(reach: Reach, key: str) -> bool:
    d = reach._def(key)
    return d is not None and d.type in ("coString", "coStrings")


def _validate_preset(out: SliceAnswer, p: plan_mod.Proposal, locks: set[str], presets: dict[str, dict[str, Any]]) -> None:
    kind = p.key[len(PRESET_PREFIX):]
    label = _PRESET_LABEL.get(kind, kind)
    info = presets.get(kind)
    reason = None
    if p.key in locks:
        reason = f"{label} is locked, so it cannot be changed. Unlock it first if you want it to change."
    elif info is None or p.value not in info.get("choices", ()):
        reason = f"{p.value!r} is not a {label.lower()} that is listed for your printer."
    elif not explained(p.why):
        reason = f"No reason was given for changing the {label.lower()}; every change needs one in plain words."
    elif p.value == info.get("current"):
        reason = f"{label} is already {p.value}."
    if reason:
        out.refused_edits.append({"key": p.key, "label": label, "proposed": str(p.value)[:60], "reason": reason})
        return
    out.preset_choices[kind] = str(p.value)
    out.changes.append({"key": p.key, "label": label, "from": info.get("current"), "to": p.value, "unit": "",
                        "why": p.why, "kind": "preset",
                        "sentence": f"{label}: {info.get('current') or 'not chosen'} to {p.value}. {p.why.strip()}".strip()})


# ------------------------------------------------------------------------------------------------ asking
def _filament_facts(current: dict[str, Any]) -> dict[str, Any]:
    def first(k: str) -> Any:
        v = current.get(k)
        return v[0] if isinstance(v, list) and v else v
    return {"kind": "filament_in_use", "type": first("filament_type"),
            "nozzle_temperature_range": [first("nozzle_temperature_range_low"), first("nozzle_temperature_range_high")]}


GOAL = ("Change the slicer settings to do what the customer asks, using ONLY the settings under 'allowed' and values "
        "inside their ranges or choices. Change as little as will do it, and nothing unrelated. List the edit that "
        "matters most for the request FIRST. Give each edit a 'why' of one plain sentence a person who has never used "
        "a slicer would understand: say what it does to their print, and do not use the setting's code name. A "
        "setting of kind 'text' is a script: return the WHOLE new script with your change made and every other line "
        "kept exactly. A key beginning 'preset:' chooses a different profile or filament from the listed choices. "
        "If the request cannot be met with these, return no edits and say so plainly in 'refused'. The customer "
        "asked: ")


async def propose_slice_changes(provider: Any, reach: Reach, *, request: str, current: dict[str, Any],
                                locks: set[str], printer: dict[str, Any] | None, printer_class: str | None = None,
                                filament_class: str | None = None, labels: dict[str, str] | None = None,
                                facts: list[dict[str, Any]] | None = None, has_setting: Any = None,
                                confirmed: set[tuple[str, str]] | None = None, presets: dict[str, dict[str, Any]] | None = None,
                                im: intent_mod.IntentMap | None = None, schema: Any = None) -> SliceAnswer:
    """``schema`` is accepted so the callers of the old signature keep working; the schema inside ``reach`` decides."""
    if not isinstance(request, str) or not request.strip():
        return SliceAnswer(message="Say what you want changed.", refused="Say what you want changed.")
    labels = labels or {}
    if not reach.ready:
        msg = "PrinterPilot's list of slicer settings is missing from this install, so nothing was changed."
        return SliceAnswer(message=msg, refused=msg)
    keys = [k for k in reach.reachable_keys(current) if k not in locks
            and (has_setting is None or has_setting(k))]
    specs = reach.specs(keys)
    for k in [k for k, s in specs.items() if s.kind == "text" and len(_as_str(current.get(k))) > MAX_TEXT_CHARS]:
        del specs[k]          # a script too long to show in full cannot be replaced by something the customer never saw
    presets = presets or {}
    from ..llm import AllowedSpec
    for kind, info in presets.items():
        if f"{PRESET_PREFIX}{kind}" not in locks and info.get("choices"):
            specs[f"{PRESET_PREFIX}{kind}"] = AllowedSpec("choice", choices=tuple(info["choices"]))
    meaning = []
    if im is not None:
        # The intent map's ranges are GUIDANCE here, not a limit: the usual range for this printer and filament, so the
        # model stays sensible on the settings people ask about most. Nothing is refused for being outside it.
        meaning = [{"key": k, "label": im.entry(k)["label"], "meaning": im.entry(k)["meaning"],
                    "unit": im.entry(k).get("unit", ""),
                    "usual_range": im.allowed(k, printer_class, filament_class)} for k in specs if im.allows(k)]
    settings = {k: (_as_str(current[k]) if specs[k].kind == "text" else _scalar(current[k]))
                for k in specs if k in current}
    settings.update({f"{PRESET_PREFIX}{kind}": info.get("current") for kind, info in presets.items()
                     if f"{PRESET_PREFIX}{kind}" in specs})
    ctx = Context(printer={k: (printer or {}).get(k) for k in ("name", "brand", "model", "shape")},
                  settings=settings, allowed=specs,
                  risk_findings=[{"kind": "setting_meanings", "settings": meaning}, _filament_facts(current),
                                 *({"kind": "earlier_slice", **f} for f in (facts or []))])
    prop = await propose(ctx, GOAL + request.strip()[:MAX_REQUEST], provider=provider)
    dropped = [{"key": d.key, "label": labels.get(d.key) or d.key, "proposed": d.proposed, "reason": d.reason}
               for d in prop.dropped]
    if prop.refused:
        return SliceAnswer(rationale=prop.rationale, confidence=prop.confidence, refused=prop.refused,
                           refused_edits=dropped, message=prop.refused.rstrip() + " Nothing was changed.")
    cand = [plan_mod.Proposal(e.key, e.value, e.why) for e in prop.edits[:MAX_EDITS]]
    out = validate(cand, reach, current=current, locks=locks, labels=labels, has_setting=has_setting,
                   confirmed=confirmed, im=im, presets=presets)
    out.rationale, out.confidence = prop.rationale, prop.confidence
    out.refused_edits = dropped + out.refused_edits
    n, h = len(out.changes), len(out.held)
    if not out.ok and not out.held:
        out.message = "I could not find a change to make for that. Nothing was changed."
    elif not out.ok:
        out.message = (f"{h} change{'s need' if h != 1 else ' needs'} your yes first, so nothing has been changed yet.")
    else:
        out.message = f"Tried {n} change{'s' if n != 1 else ''}; the plan below shows what each did."
        if h:
            out.message += f" {h} more need{'s' if h == 1 else ''} your yes first."
    return out


async def run_ask(provider: Any, reach: Reach, *, request: str | None, prior: list[Any] | None,
                  current: dict[str, Any], locks: set[str], printer: dict[str, Any] | None,
                  printer_class: str | None = None, filament_class: str | None = None,
                  labels: dict[str, str] | None = None, schema: Any = None, has_setting: Any = None,
                  confirmed: set[tuple[str, str]] | None = None, im: intent_mod.IntentMap | None = None) -> SliceAnswer:
    """The customer's earlier accepted edits (``prior``, replayed with NO model call and checked again) plus, if
    ``request`` is given, a new ask on top. A new edit to a setting an earlier one set replaces it. ``current`` is the
    state BEFORE any ask, so every ``from`` in the answer is what the customer saw before they asked for anything."""
    kw: dict[str, Any] = dict(reach=reach, locks=locks, labels=labels, has_setting=has_setting, confirmed=confirmed,
                              im=im)
    cand: list[plan_mod.Proposal] = []
    for e in (prior or [])[:MAX_EDITS * 4]:
        if isinstance(e, dict) and isinstance(e.get("key"), str) and "value" in e:
            cand.append(plan_mod.Proposal(e["key"], e["value"], str(e.get("why") or "")))
    out = validate(cand, current=current, **kw)
    msg = ""
    if isinstance(request, str) and request.strip():
        now = {**current, **{p.key: p.value for p in out.proposals}}
        new = await propose_slice_changes(provider, reach, request=request, current=now, printer=printer,
                                          **{k: v for k, v in kw.items() if k not in ("reach", "locks")}, locks=locks)
        replaced = {p.key for p in new.proposals}
        keep = [i for i, p in enumerate(out.proposals) if p.key not in replaced]
        out.proposals = [out.proposals[i] for i in keep] + new.proposals
        out.changes = [out.changes[i] for i in keep] + new.changes
        out.refused_edits += new.refused_edits
        out.held += new.held
        out.rationale, out.confidence, out.refused, msg = new.rationale, new.confidence, new.refused, new.message
        for c in out.changes:                                        # always relative to before any ask
            c["from"] = (_scalar(current[c["key"]]) if c["key"] in current and not _is_text(reach, c["key"])
                         else _as_str(current.get(c["key"])) if c["key"] in current else None)
    if out.held and not (confirmed or set()):
        msg = (msg + " " if msg else "") + (f"{len(out.held)} change{'s' if len(out.held) != 1 else ''} need"
               f"{'' if len(out.held) != 1 else 's'} your yes and {'were' if len(out.held) != 1 else 'was'} left out "
               "here. Ask for it on the Ask screen, where you can say yes.")
    out.message = msg or (f"Kept {len(out.proposals)} earlier change{'s' if len(out.proposals) != 1 else ''}."
                          if out.proposals else "No changes are being made.")
    return out
