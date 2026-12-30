"""Decide what changes (docs/SPEC-ADAPT-FLOW.md section 3): carry the INTENT, never the settings.

    source "0.20mm Standard @Bambu Lab A1 0.4 nozzle"
        -> intent: layer 0.20, tier "Standard", nozzle 0.4
    target profile chain "0.20 Standard @Snapmaker U1 (0.4 nozzle)"      <- the TARGET's own profile is the base
        -> then re-apply only the author's DELIBERATE departures from the source's own default

The base of every adaptation is the target's own machine, process and filament presets, so a machine-class value
from the source (start G-code, bed, accelerations) has no path into the result: it is not copied and then
overwritten, it is never read. ``carry`` additionally refuses any key the classification calls machine or unknown,
as a second, independent guard.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from ..slicer import intent as intent_mod
from ..slicer.profiles import ProfileError, ProfileStore, ResolvedPreset, apply_renames
from .classes import INTENT, MACHINE, UNKNOWN, Classes
from ..nozzle_text import NOZZLE_SLACK_MM, mismatch_sentence
from .source import SourceOrigin

QUALITY_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*(?:mm)?\s+(.+?)\s*(?:@.*)?$")
NOZZLE_IN_NAME = re.compile(r"\((\d+(?:\.\d+)?)\s*nozzle\)|\b(\d+(?:\.\d+)?)\s*nozzle\b", re.I)


class PlanError(Exception):
    """The adaptation cannot proceed. ``reason`` is one plain sentence naming the thing."""

    def __init__(self, reason: str, measurement: dict[str, Any] | None = None):
        super().__init__(reason)
        self.reason, self.measurement = reason, measurement or {}


# ------------------------------------------------------------------------------------------ value helpers
def canon(v: Any) -> str:
    """A comparable form: lists of one collapse to the scalar, numbers compare as numbers."""
    if isinstance(v, (list, tuple)):
        if len(v) == 1:
            return canon(v[0])
        return "[" + ",".join(canon(x) for x in v) + "]"
    s = str(v).strip()
    pct = s.endswith("%")
    try:
        n = float(s[:-1] if pct else s)
        return (f"{n:g}") + ("%" if pct else "")
    except ValueError:
        return s


def same_value(a: Any, b: Any) -> bool:
    return canon(a) == canon(b)


def brief(v: Any, n: int = 60) -> Any:
    s = v if isinstance(v, (int, float, bool)) or v is None else str(v)
    if isinstance(s, str) and len(s) > n:
        return s[:n] + f"... ({len(s)} characters)"
    return s


# ------------------------------------------------------------------------------------------ quality tier
def parse_quality(name: str | None) -> tuple[float | None, str | None]:
    """"0.20mm Standard @BBL A1" -> (0.20, "Standard"); "0.20 Standard @Snapmaker U1 (0.4 nozzle)" -> same."""
    m = QUALITY_RE.match(name or "")
    if not m:
        return None, None
    return float(m.group(1)), m.group(2).strip()


def _name_nozzle(name: str) -> float | None:
    m = NOZZLE_IN_NAME.search(name)
    return float(m.group(1) or m.group(2)) if m else None


def _first_float(v: Any) -> float | None:
    try:
        return float(v[0] if isinstance(v, list) else v)
    except (TypeError, ValueError, IndexError):
        return None


@dataclass
class TargetChoice:
    vendor: str
    machine: ResolvedPreset
    process: ResolvedPreset
    tier_how: str                     # exact | tier-nearest-layer | layer-standard | nearest | default
    tier_note: str
    nozzle_note: str = ""


def _machine_nozzles(e: dict[str, Any]) -> list[float]:
    """The nozzle each extruder of this machine preset is built for, in order."""
    nd = e.get("nozzle_diameter")
    vals = nd if isinstance(nd, (list, tuple)) else [nd]
    out = [f for f in (_first_float(v) for v in vals) if f is not None]
    if not out:
        v = _first_float(str(e.get("printer_variant") or "") or None)
        out = [v] if v is not None else []
    return out


def _same_nozzles(a: list[float], b: list[float]) -> bool:
    return len(a) == len(b) and all(abs(x - y) <= NOZZLE_SLACK_MM for x, y in zip(a, b))


def choose_machine(presets: dict[str, Any], file_nozzle: float | None, fitted: list[float] | None = None,
                   printer_name: str = "your printer") -> tuple[str, str, str]:
    """-> (vendor, machine preset name, note for the customer).

    THE NOZZLE IS A PROPERTY OF THE PRINTER, NOT OF THE FILE. The profile is chosen from the nozzles the printer says are
    fitted, PER EXTRUDER (a toolchanger can carry different ones: the `0.4+0.6` profile exists for that). The nozzle the
    file was authored for is a hint about what the designer intended and is only mentioned, in the note, when it differs.
    Previously, this went the other way round, so a file made for a 0.6 nozzle was sliced with the 0.6 profile (0.6 line
    widths, 0.6 layer limits) for a printer fitted with 0.4: every line over-extruded and nothing said why.

    NOT A REFUSAL (it is the customer's printer): a mismatch, a missing profile and an unreadable printer all proceed,
    each with a sentence. When the printer will not say what is fitted we fall back to the file's nozzle, then to 0.4,
    and SAY that we did; falling back silently is the original bug.
    """
    ms = presets.get("machine") or []
    if not ms:
        raise PlanError("I do not have slicing profiles for this printer yet.")
    if fitted:
        exact = [e for e in ms if _same_nozzles(_machine_nozzles(e), fitted)]
        if exact:
            pick, note = exact[0], ""
            if file_nozzle is not None:
                note = mismatch_sentence(file_nozzle, fitted, printer_name) or ""
                if note:
                    note += " I used the profile for the nozzles your printer has."
            return pick["vendor"], pick["name"], note
        def score(e: dict[str, Any]) -> int:
            m = _machine_nozzles(e)
            return sum(1 for x, y in zip(m, fitted) if abs(x - y) <= NOZZLE_SLACK_MM)
        pick = max(ms, key=score)
        have = ", ".join(f"{f:g}mm" for f in fitted)
        return pick["vendor"], pick["name"], (
            f"{printer_name} says it has {have} nozzles fitted and I have no profile for exactly that, so I used the "
            f"closest one ({pick['name']}). Check the line widths before you print.")
    def n(e: dict[str, Any]) -> float | None:
        m = _machine_nozzles(e)
        return m[0] if m and all(abs(x - m[0]) <= NOZZLE_SLACK_MM for x in m) else None
    if file_nozzle is not None:
        hit = [e for e in ms if n(e) is not None and abs(n(e) - file_nozzle) <= NOZZLE_SLACK_MM]
        if hit:
            return hit[0]["vendor"], hit[0]["name"], (
                f"I could not read which nozzle {printer_name} has fitted, so I used the {file_nozzle:g}mm nozzle this "
                f"file was made for. If your printer has a different one, tell me and I will use that.")
    pick = next((e for e in ms if n(e) == 0.4), ms[0])
    got = n(pick)
    base = (f"I could not read which nozzle {printer_name} has fitted" +
            (" and this file does not say which it was made for" if file_nozzle is None else
             f", and I have no {file_nozzle:g}mm profile for it"))
    return pick["vendor"], pick["name"], (f"{base}, so I assumed {got:g}mm. If that is wrong, tell me the nozzle and I will "
                                          "use the right profile." if got else f"{base}, so I used the first profile I have.")


def choose_process(presets: dict[str, Any], machine_name: str, machine_nozzle: float | None,
                   layer: float | None, tier: str | None) -> tuple[str, str, str, str]:
    """-> (vendor, process preset name, how, note): the TARGET's own profile for the source's quality tier."""
    cands = []
    for e in presets.get("process") or []:
        nz = _name_nozzle(e["name"])
        if nz is not None and machine_nozzle is not None and nz != machine_nozzle:
            continue
        lh, tr = parse_quality(e["name"])
        cands.append((e, lh, tr))
    if not cands:
        raise PlanError("I do not have a quality profile for this printer yet.")
    yes_first = sorted(cands, key=lambda c: 0 if c[0].get("compatible") == "yes" else 1)
    def pick(pred) -> tuple | None:
        return next((c for c in yes_first if pred(c)), None)
    t = (tier or "").lower()
    def eq(a, b):
        return a is not None and b is not None and abs(a - b) < 1e-9
    c = pick(lambda c: eq(c[1], layer) and (c[2] or "").lower() == t) if layer is not None and tier else None
    if c:
        return c[0]["vendor"], c[0]["name"], "exact", f"Your printer's own {c[1]:.2f} {c[2]} profile."
    if tier:
        near = sorted((c for c in yes_first if (c[2] or "").lower() == t and c[1] is not None),
                      key=lambda c: abs(c[1] - (layer or 0.2)))
        if near:
            c = near[0]
            return (c[0]["vendor"], c[0]["name"], "tier-nearest-layer",
                    f"Your printer has no {layer:.2f} {tier} profile, so I used its {c[1]:.2f} {c[2]} one.")
    if layer is not None:
        c = pick(lambda c: eq(c[1], layer) and (c[2] or "").lower() == "standard") or pick(lambda c: eq(c[1], layer))
        if c:
            return (c[0]["vendor"], c[0]["name"], "layer-standard",
                    f"Your printer has no '{tier or 'matching'}' quality tier at {layer:.2f}, so I used its "
                    f"{c[1]:.2f} {c[2]} profile.")
    std = sorted((c for c in yes_first if (c[2] or "").lower() == "standard" and c[1] is not None),
                 key=lambda c: abs(c[1] - (layer or 0.2)))
    c = std[0] if std else yes_first[0]
    why = ("This file does not say which quality it was prepared at, so I started from your printer's standard one."
           if layer is None and not tier else f"No close quality match, so I used {c[0]['name']}.")
    return c[0]["vendor"], c[0]["name"], "default" if layer is None and not tier else "nearest", why


def resolve_target(store: ProfileStore, presets: dict[str, Any], origin: SourceOrigin | None,
                   fitted: list[float] | None = None, printer_name: str = "your printer",
                   process_name: str | None = None) -> TargetChoice:
    """``process_name``: the print profile the CUSTOMER chose (the model page's preset search). It must be one this
    printer lists; then it is used as it is and said to be his choice. None: the target's own profile for the source's
    quality tier, as before."""
    nozzle = origin.nozzle_mm if origin else None
    v, mname, nz_note = choose_machine(presets, nozzle, fitted, printer_name)
    try:
        machine = store.resolve(v, "machine", mname)
    except ProfileError as e:
        raise PlanError(f"The profile for your printer could not be read: {e.reason}") from None
    layer, tier = parse_quality(origin.quality_id) if origin else (None, None)
    if process_name:
        chosen = chosen_preset(presets, "process", process_name, printer_name)
        pv, pname, how, note = chosen["vendor"], chosen["name"], "chosen", f"The {chosen['name']} profile you chose."
    else:
        pv, pname, how, note = choose_process(presets, mname, _first_float(machine.settings.get("nozzle_diameter")),
                                              layer, tier)
    try:
        process = store.resolve(pv, "process", pname)
    except ProfileError as e:
        raise PlanError(f"The quality profile for your printer could not be read: {e.reason}") from None
    return TargetChoice(v, machine, process, how, note, nz_note)


def chosen_preset(presets: dict[str, Any], kind: str, name: str, printer_name: str = "your printer") -> dict[str, Any]:
    """The listed preset entry he named. A name this printer does not list is a plain refusal, never a near guess."""
    for e in presets.get(kind) or []:
        if e.get("name") == name:
            return e
    word = "print profile" if kind == "process" else "filament profile"
    raise PlanError(f"{name} is not a {word} your {printer_name} can use, so nothing was prepared. Choose another.")


def _first_float(v: Any) -> float | None:
    v = v[0] if isinstance(v, list) and v else v
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _names_other_nozzle(name: str, nozzle: float | None) -> bool:
    """True when a preset's name says it is for a nozzle other than ``nozzle`` ("... @U1 0.2 nozzle" on 0.4)."""
    m = re.search(r"(\d+(?:\.\d+)?)\s*nozzle", name.lower())
    return bool(m and nozzle and abs(float(m.group(1)) - nozzle) > 1e-6)


def choose_filament(store: ProfileStore, presets: dict[str, Any], machine: ResolvedPreset,
                    want_type: str | None, want_name: str | None) -> ResolvedPreset:
    """The target's own filament preset for what is loaded (or, failing that, for the type the file asked for)."""
    from .materials import same_type
    want_type = want_type or "PLA"                     # a plain STL says nothing: PLA is the safe default
    ents = [e for e in presets.get("filament") or [] if e.get("compatible") in ("yes", "unverified")]
    ents.sort(key=lambda e: 0 if e.get("compatible") == "yes" else 1)
    resolved: list[tuple[dict[str, Any], ResolvedPreset]] = []
    for e in ents:
        try:
            resolved.append((e, store.resolve(e["vendor"], "filament", e["name"])))
        except ProfileError:
            continue
    def ftype(p: ResolvedPreset) -> str:
        t = p.settings.get("filament_type")
        return str(t[0] if isinstance(t, list) and t else t or "")
    typed = [(e, p) for e, p in resolved if want_type and same_type(want_type, ftype(p))]
    if want_name:
        wn = re.sub(r"[^a-z0-9]", "", want_name.lower())
        for e, p in typed or resolved:
            if re.sub(r"[^a-z0-9]", "", e["name"].lower()).endswith(wn) or wn in re.sub(r"[^a-z0-9]", "", e["name"].lower()):
                return p
    if typed:
        # A preset NAMED for another nozzle ("Generic PLA @U1 0.2 nozzle" on a 0.4 nozzle) is a last resort: its flow and
        # temperatures are tuned for that nozzle, and the screen then showed "0.2 nozzle" beside "Nozzle 0.4 mm"
        # (real-maker check). Stable sort, so the existing order still decides among the fitting ones.
        nozzle = _first_float(machine.settings.get("nozzle_diameter"))
        typed = sorted(typed, key=lambda ep: 1 if _names_other_nozzle(ep[1].name, nozzle) else 0)
        generic = [p for _e, p in typed if p.name.lower().startswith("generic")]
        fits = [p for p in generic if not _names_other_nozzle(p.name, nozzle)]
        return (fits or generic or [typed[0][1]])[0]
    raise PlanError(f"I do not have a {want_type or 'filament'} profile for your printer yet.")


# ------------------------------------------------------------------------------------------ departures
def declared_departures(cfg: dict[str, Any]) -> set[str] | None:
    """Keys the author changed from their own system profile, when the file says so (Bambu/Orca projects)."""
    d = cfg.get("different_settings_to_system")
    if d is None:
        return None
    parts = d if isinstance(d, list) else [d]
    keys: set[str] = set()
    for p in parts:
        keys |= {k for k in str(p).split(";") if k}
    return keys


@dataclass
class Departures:
    values: dict[str, Any] = field(default_factory=dict)        # intent key -> source value
    basis: str = ""                                              # how "deliberate" was decided
    dropped: list[dict[str, Any]] = field(default_factory=list)
    clamped: list[dict[str, Any]] = field(default_factory=list)


def author_departures(cfg: dict[str, Any], classes: Classes, store: ProfileStore, process: ResolvedPreset,
                      printer_class: str | None, filament_class: str | None, im: intent_mod.IntentMap,
                      target_keys: set[str]) -> Departures:
    """Intent-class values the author set deliberately. Order of evidence, strongest first:
    1. the file's own ``different_settings_to_system`` list;
    2. the source process preset, when the profile library has it: keys whose value differs from it;
    3. the target's tier profile: intent keys whose value differs from the base we start from.
    Whichever is used is stated in ``basis``."""
    flat, _renamed, _w = apply_renames(cfg, store.rename_map or {}, set())
    intent_vals = {k: v for k, v in flat.items() if classes.classify(k).cls == INTENT}
    dep = Departures()
    declared = declared_departures(flat)
    src_preset: ResolvedPreset | None = None
    if declared is None:
        sid = str(flat.get("print_settings_id") or "")
        if sid:
            try:
                src_preset = store.resolve("", "process", sid)
            except ProfileError:
                src_preset = None
    if declared is not None:
        chosen = {k: v for k, v in intent_vals.items() if k in declared}
        dep.basis = "the file lists which settings its author changed"
    elif src_preset is not None:
        chosen = {k: v for k, v in intent_vals.items() if k in src_preset.settings and not same_value(v, src_preset.settings[k])}
        dep.basis = f"compared with the source's own profile, {src_preset.name}"
    else:
        chosen = {k: v for k, v in intent_vals.items()
                  if k in process.settings and not same_value(v, process.settings[k])}
        dep.basis = ("the file does not say what its author changed, so I compared it with your printer's own "
                     "profile for the same quality")
    for k, v in sorted(chosen.items()):
        if classes.classify(k).cls != INTENT:                 # second, independent guard
            continue
        if k not in target_keys:
            dep.dropped.append({"key": k, "reason": "your printer's profile has no such setting"})
            continue
        if im.allows(k):
            verdict = im.check(k, v, printer_class, filament_class, clamp=True)
            if not verdict.ok:
                dep.dropped.append({"key": k, "reason": verdict.reason})
                continue
            if verdict.clamped:
                dep.clamped.append({"key": k, "from_value": brief(v), "to_value": verdict.value,
                                    "ceiling": verdict.allowed})
            dep.values[k] = verdict.value
        else:
            dep.values[k] = v if not isinstance(v, list) else (v[0] if len(v) == 1 else v)
    return dep
