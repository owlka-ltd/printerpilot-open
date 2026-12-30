"""Learned fixes from the Print Ledger (docs/SPEC-ADAPT-FLOW.md section 6, docs/SPEC-PRINT-LEDGER.md section 4).

A fix is the settings difference between a known-bad attempt of THIS model on THIS printer model and the best
attempt, where "known" means a human said how many came out usable. The good attempt must be clearly good
(80% or better usable) and the bad one clearly worse (20 points or more). With no such pair nothing is applied
and the answer says why: no evidence is not a fix.

Every learned value then goes through the intent map like any other proposal: a key outside the map, or a value
outside its range, is DROPPED AND REPORTED, never applied and never clamped silently.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

from ..slicer import intent as intent_mod

GOOD_RATIO, GAP = 0.80, 0.20


@dataclass
class LearnedFixes:
    overrides: dict[str, Any] = field(default_factory=dict)
    evidence: dict[str, Any] | None = None
    why_none: str = ""
    dropped: list[dict[str, Any]] = field(default_factory=list)
    summary: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"applied": dict(self.overrides), "evidence": self.evidence, "why_none": self.why_none,
                "dropped": list(self.dropped), "summary": self.summary}


def learned_fixes(ledger: Any, model_ref: str | None, printer_model: str | None, im: intent_mod.IntentMap,
                  printer_class: str | None = None, filament_class: str | None = None,
                  locks: set[str] | frozenset[str] = frozenset(),
                  migrate: Callable[[dict[str, Any]], Any] | None = None) -> LearnedFixes:
    """``migrate`` (``schema.migrate_stored`` bound to the list in use) reads the two past prints' settings for the
    OrcaSlicer that slices now: renamed settings under their new names, on/off values that became choices as the
    choice. A setting that differs between the two but that this OrcaSlicer no longer has is reported in ``dropped``."""
    out = LearnedFixes()
    if ledger is None:
        out.why_none = "print memory is not available"
        return out
    if not model_ref:
        out.why_none = "this file has no public model identity, so print memory cannot be matched to it"
        return out
    if not printer_model:
        out.why_none = "this printer's model is not known, so print memory cannot be matched to it"
        return out
    rows = ledger.memory_for(model_ref=model_ref, printer_model=printer_model)
    scored = []
    for r in rows:
        u, a = r.get("usable_objects"), r.get("attempted_objects")
        if r.get("settings_sha256") and isinstance(u, int) and isinstance(a, int) and a > 0:
            scored.append((u / a, r))
    if not scored:
        out.why_none = "no earlier print of this model on this printer has a usable count recorded"
        return out
    best_ratio, best = max(scored, key=lambda t: (t[0], t[1]["started_at"]))
    worse = [t for t in scored if t[0] <= best_ratio - GAP and t[1]["settings_sha256"] != best["settings_sha256"]]
    if best_ratio < GOOD_RATIO:
        out.why_none = "no earlier print of this model on this printer came out well enough to learn from"
        return out
    if not worse:
        out.why_none = "print memory has no known-bad attempt to compare a good one against"
        return out
    _bad_ratio, bad = max(worse, key=lambda t: t[1]["started_at"])
    gb, gw = ledger.settings_blob(best["settings_sha256"]), ledger.settings_blob(bad["settings_sha256"])
    if not gb or not gw:
        out.why_none = "the settings of those earlier prints are no longer stored"
        return out
    if migrate is not None:
        mb, mw = migrate(gb), migrate(gw)
        for k, note in zip(mb.removed, mb.notes):
            if k in gw and gb.get(k) != gw.get(k):
                out.dropped.append({"key": k, "reason": note})
        gb, gw = mb.settings, mw.settings
    delta = {k: gb[k] for k in gb if k in gw and gb[k] != gw[k]}
    taken: dict[str, Any] = {}
    shown: dict[str, Any] = {}
    for k in sorted(delta):
        if k in locks:
            out.dropped.append({"key": k, "reason": "you locked this setting"})
            continue
        if not im.allows(k):
            continue          # free text, G-code, identity and anything else outside the map: never learned
        v = im.check(k, delta[k], printer_class, filament_class)
        if not v.ok:
            out.dropped.append({"key": k, "reason": v.reason})
            continue
        taken[k], shown[k] = v.value, gw[k]
    if not taken:
        out.why_none = ("the good and bad earlier prints differ in no setting that can be applied automatically"
                        if not out.dropped else "every setting that differed was outside what can be applied safely")
        return out
    out.overrides = taken
    out.evidence = {"good_attempt": best["attempt_id"], "bad_attempt": bad["attempt_id"],
                    "good": {"usable": best["usable_objects"], "attempted": best["attempted_objects"]},
                    "bad": {"usable": bad["usable_objects"], "attempted": bad["attempted_objects"]}}
    changes = ", ".join(f"{k} {shown[k]} -> {taken[k]}" for k in sorted(taken))
    out.summary = (f"Applied what worked before on this printer: {bad['usable_objects']} of {bad['attempted_objects']} "
                   f"usable before, {best['usable_objects']} of {best['attempted_objects']} after ({changes}).")
    return out
