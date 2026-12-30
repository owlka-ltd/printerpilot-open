"""The one-click operation: ``adapt(source, target_printer) -> AdaptResult`` (docs/SPEC-ADAPT-FLOW.md).

Reads the origin, checks the model FITS, picks the target's own profiles, maps colours to what is loaded, applies
learned fixes, slices through ``SlicerService`` and returns real numbers plus a structured diff in
``u1_prep.py``'s shape.

FAILURE IS FIRST-CLASS. A target that cannot take the model returns ONE plain sentence naming the measurement and
the other printers still get their own answers (``adapt_many`` isolates each). There is no path that returns a
partial adaptation as a success: ``ok`` is True only for a real slice that finished with nothing violated.

Nothing here talks to a printer. A ``PrinterTarget`` is a snapshot handed in by the caller.
"""
from __future__ import annotations

import asyncio
from functools import partial
import re
import shutil
import time
import uuid
from dataclasses import dataclass, field
from types import SimpleNamespace
from pathlib import Path
from typing import Any

from .. import paths
from ..slicer import intent as intent_mod
from ..slicer import compare as compare_mod
from ..slicer import prime_tower, tower_shape
from ..slicer import schema as schema_mod
from ..slicer.plan import fmt_duration
from ..slicer.profiles import ProfileError, identity_names, _norm
from ..slicer.service import RequestError, SlicerService
from ..ask import slice as ask_slice
from ..llm.errors import LLMError
from . import ai as ai_mod
from . import classes as classes_mod
from . import materials as mat
from . import copies as copies_mod
from . import layout as layout_mod
from . import memory, plan as plan_mod, rewrite, source, tower
from .slot_memory import SlotMemory
from .classes import INTENT, MACHINE, UNKNOWN

KEEP_JOBS = 50
ADAPTABLE = (".3mf", ".stl")
INSPECTABLE = (".3mf", ".stl", ".gcode", ".gco", ".gc")
EXCLUSION_NOTE = ("Bed exclusion zones are not checked here. The slicer respects them only when it arranges the plate; "
                  "a layout kept as authored is not checked against them (see adapt/layout.py).")
CONFLICT_WARNING = "slicing-conflict message"       # the runner's wording for a conflict Orca reported while exiting 0


# ------------------------------------------------------------------------------------------ inputs and outputs
def _options(option: str | None) -> set[str]:
    """The options the customer took, from the comma-joined string the API carries (see ``ADAPT_OPTIONS``)."""
    return {o for o in (option or "").split(",") if o}


def slot_word(t: Any) -> str:
    """One plain name for a printer's colour slot, the one its own screens use: a Bambu's AMS "Tray", any other printer's
    "Head" (Make said "Tool 2" for the head the U1 page calls "Head 2"; real-maker check). Numbered from 1."""
    return "Tray" if str((getattr(t, "identity", None) or {}).get("family") or "").lower() == "bambu" else "Head"


@dataclass
class PrinterTarget:
    """One paired printer, as a snapshot. ``loaded`` is the printer's ``materials`` list (slot, tool, colour_hex,
    type, name, ...), or None when it is not known (printer offline)."""
    id: str
    name: str
    identity: dict[str, Any]
    loaded: list[dict[str, Any]] | None = None
    # The nozzle the PRINTER says is fitted on each extruder, in order, or None when it would not say (offline, or a
    # printer that reports no nozzle). Never defaulted: None means unknown and plan.choose_machine says so aloud.
    nozzles: list[float] | None = None

    def entry(self) -> dict[str, Any]:
        i = self.identity
        return {"id": self.id, "name": self.name, "brand": i.get("brand", ""), "model": i.get("model", ""),
                "family": i.get("family", ""), "shape": i.get("shape", "")}

    @property
    def shape(self) -> str | None:
        return self.identity.get("shape") or None


@dataclass
class AdaptResult:
    ok: bool
    status: str                                   # ready | cannot | failed
    printer_id: str
    printer_name: str
    source_name: str
    headline: str
    reason: str | None = None
    measurement: dict[str, Any] = field(default_factory=dict)
    options: list[str] = field(default_factory=list)
    origin: dict[str, Any] | None = None
    numbers: dict[str, Any] | None = None
    changes: list[dict[str, Any]] = field(default_factory=list)
    diff: dict[str, Any] | None = None
    unknown_settings: dict[str, Any] = field(default_factory=dict)
    materials: dict[str, Any] | None = None
    learned: dict[str, Any] | None = None
    ai: dict[str, Any] = field(default_factory=lambda: {"used": False})
    warnings: list[str] = field(default_factory=list)
    steps: list[dict[str, Any]] = field(default_factory=list)
    adapted_path: str | None = None
    gcode_path: str | None = None
    slice_job_id: str | None = None
    slice_plan: dict[str, Any] | None = None
    layout: dict[str, Any] | None = None          # was the plate kept as authored or rearranged, and why
    # Set only on a PREPARED (not sliced) result: the exact presets and overrides the engine chose, so the app can open
    # the slicer settings on THIS file seeded with them and the customer's edits layer on top.
    slice_setup: dict[str, Any] | None = None
    # Set only when the customer asked for copies on a PREPARED file (adapt/copies.py): how many, how they sit, what was kept
    # clear. Omitted otherwise, like ``slice_setup``, so no other answer's shape changes.
    copies: dict[str, Any] | None = None
    _stage: Any = field(default=None, repr=False, compare=False)   # in-memory only: what slicing later needs

    def to_dict(self) -> dict[str, Any]:
        # `slice_setup` exists only on a prepared result; leaving it out otherwise keeps every sliced answer's shape unchanged.
        return {k: v for k, v in self.__dict__.items() if k != "_stage" and not (k in ("slice_setup", "copies") and v is None)}


@dataclass
class Fit:
    status: str                                   # fits | cannot | unknown
    sentence: str = ""
    measurement: dict[str, Any] = field(default_factory=dict)


@dataclass
class Job:
    id: str
    created: float
    printer_id: str
    state: str = "queued"                         # queued | running | done | failed
    stage: str = "queued"
    message: str = ""
    result: AdaptResult | None = None
    steps: list[dict[str, Any]] = field(default_factory=list)
    workdir: str | None = None

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {"job_id": self.id, "state": self.state, "printer": self.printer_id,
                             "progress": {"stage": self.stage, "message": self.message,
                                          "elapsed_s": round(time.time() - self.created, 1)}, "steps": list(self.steps)}
        if self.result is not None:
            d["result"] = self.result.to_dict()
        return d


# ------------------------------------------------------------------------------------------ fit
def check_fit(ext: source.Extents | None, bed_poly: list[source.Pt], height_mm: float | None,
              name: str) -> Fit:
    """Will the model fit this printer? "unknown" when it cannot be measured, never a guess in either direction."""
    if ext is None:
        return Fit("unknown", f"I could not measure this model, so I cannot say whether it fits your {name}.")
    if height_mm is not None and ext.tallest_mm > height_mm + 1e-6:
        return Fit("cannot", f"This is {ext.tallest_mm:g} mm tall and your {name} tops out at {height_mm:g} mm.",
                   {"kind": "height", "model_mm": ext.tallest_mm, "printer_mm": height_mm})
    size = source.polygon_size(bed_poly)
    if size:
        bw, bd = size
        for hull in ext.footprints:
            if not source.fits_rect(hull, bw, bd):
                xs, ys = [p[0] for p in hull], [p[1] for p in hull]
                w, d = round(max(xs) - min(xs), 1), round(max(ys) - min(ys), 1)
                return Fit("cannot", f"One part is {w:g} x {d:g} mm and your {name}'s bed is {bw:g} x {bd:g} mm.",
                           {"kind": "footprint", "model_mm": [w, d], "printer_mm": [bw, bd]})
    return Fit("fits")


# ------------------------------------------------------------------------------------------ helpers
def _first(v: Any) -> Any:
    return v[0] if isinstance(v, list) and v else v


def _fnum(v: Any) -> float | None:
    try:
        return float(_first(v))
    except (TypeError, ValueError):
        return None


def count_objects(gcode: str | None) -> int | None:
    """How many objects Orca printed on this plate, from its '; printing object' markers. None if it wrote none."""
    if not gcode:
        return None
    seen: set[str] = set()
    try:
        with open(gcode, "r", errors="replace") as f:
            for line in f:
                if line.startswith("; printing object"):
                    seen.add(line.split("printing object", 1)[1].strip())
    except OSError:
        return None
    return len(seen) or None


def _article(name: str) -> str:
    return "an" if name[:1].lower() in "aeiou" else "a"


def _bambu_trays_for(target: Any, mp: Any) -> list[int] | None:
    """One tray slot per source colour, from the material mapping, for a printer Bambu Studio slices; else None (and
    None when any colour has no tray, which the slice then reports rather than guessing one)."""
    from ..slicer import bambu_cli
    if bambu_cli.engine_for(target.entry()) is None or mp is None:
        return None
    rows = sorted(mp.assignments, key=lambda a: a.source_slot)
    if not rows or any(a.target_slot is None for a in rows):
        return None
    return [int(a.target_slot) for a in rows]


def target_extruders(machine_settings: dict[str, Any]) -> int:
    nd = machine_settings.get("nozzle_diameter")
    return len(nd) if isinstance(nd, list) and nd else 1


@dataclass
class Prepared:
    """Everything decided before slicing. Built by ``prepare``; the slicer is not involved."""
    origin: source.SourceOrigin | None
    cfg: dict[str, Any] | None
    choice: plan_mod.TargetChoice
    presets: dict[str, Any]
    fit: Fit
    materials: mat.MaterialPlan
    painted: bool
    ext: source.Extents | None
    bed_poly: list[source.Pt]
    height_mm: float | None


# ------------------------------------------------------------------------------------------ the engine
class AdaptEngine:
    def __init__(self, slicer: SlicerService, *, ledger: Any = None, classes: classes_mod.Classes | None = None,
                 intent: intent_mod.IntentMap | None = None, poll_s: float = 0.05, owned=None,
                 slot_memory: SlotMemory | None = None):
        self.slicer = slicer
        self.owned = owned or (lambda: [])      # the paired printers, for "your other printer would take this as it is"
        self.ledger = ledger
        self.classes = classes or classes_mod.load()
        self.slot_memory = slot_memory or SlotMemory()
        self.im = intent or slicer.intent
        self.poll_s = poll_s

    # -- shared first half: no slicing
    def prepare(self, path: Path, target: PrinterTarget, *, note=None,
                option: str | None = None, colour_map: dict[int, int] | None = None,
                process: str | None = None) -> Prepared:
        """Raises ``plan_mod.PlanError`` (one plain sentence) for anything that stops the adaptation."""
        def add(step: str, detail: str) -> None:
            if note:
                note(step, detail)
        origin = source.read_origin(path)
        cfg = source.read_project_settings(path) if path.suffix.lower() == ".3mf" else None
        if origin is not None and origin.kind == "gcode":
            raise plan_mod.PlanError(f"This is already sliced G-code for {origin.printer_name or 'another printer'}. "
                                     "To adapt it I need the original 3MF or STL.")
        add("read_origin", origin.sentence() if origin else source.why_no_origin(path))
        store = self.slicer.profiles_for(target.entry())
        presets = store.presets_for(target.entry())
        if not presets.get("machine"):
            raise plan_mod.PlanError(f"I do not have slicing profiles for your {target.name} yet.")
        choice = plan_mod.resolve_target(store, presets, origin, target.nozzles, target.name, process_name=process)
        ms = choice.machine.settings
        bed_poly = source.parse_polygon(ms.get("printable_area"))
        height = _fnum(ms.get("printable_height"))
        ext = source.read_extents(path)
        fit = check_fit(ext, bed_poly, height, target.name)
        add("fit", fit.sentence or "fits")
        if fit.status == "cannot":
            raise plan_mod.PlanError(fit.sentence, fit.measurement)
        painted = rewrite.has_painting(path) if path.suffix.lower() == ".3mf" else False
        cap = mat.capacity(target_extruders(ms), target.loaded, target.identity.get("family", ""))
        # The file's origin when it names a printer; its own filament list when it does not (`source.read_filaments`).
        if origin:
            types, cols, n_fil = list(origin.filament_types), list(origin.filament_colours), origin.filament_count
        else:
            types, cols, n_fil = (list(x) if isinstance(x, list) else x for x in source.read_filaments(path))
            # ...but only when the model USES more than one of them. Orca and Bambu projects list every filament of the
            # project (an AMS's four) while each object prints on one; a file that names no printer, is not painted and
            # puts everything on one filament is ONE colour, and asking which head each listed colour goes on is a false
            # question (the Mac sweep's one-colour Corkscrew tree was asked it).
            if max(n_fil, len(types), len(cols)) > 1 and not painted and len(source.used_extruders(path)) <= 1:
                types, cols, n_fil = [], [], 0
        if n_fil > max(len(types), len(cols)):
            types += [""] * (n_fil - len(types))
        # AN ONLINE PRINTER THAT REPORTS NO FILAMENT (offline is None, and says so), AND A MODEL THAT PRINTS IN ONE OF THE
        # FILAMENTS ITS PROJECT LISTS: there is nothing to ask, and it is sliced as THAT filament. Every listed slot gets its
        # type and colour, because the slice takes one filament per head and would otherwise use whichever was listed last
        # (a PETG part prepared as PLA).
        lone = None
        if not colour_map and not option and not painted and len(types) > 1 and path.suffix.lower() == ".3mf" \
                and target.loaded is not None and not [m for m in target.loaded if m.get("loaded", True)]:
            used = tower.used_filaments(path)
            lone = next(iter(used)) - 1 if used and len(used) == 1 else None
        if lone is not None and lone < len(types):
            colour = cols[lone] if lone < len(cols) else ""
            mp = mat.map_one_colour([types[lone]] * len(types), [colour] * len(types), cap, target.loaded, painted=painted)
        elif colour_map:
            # The customer sorted the colours out themselves (`colour_map`): their assignment, checked, never guessed.
            mp = mat.map_by_hand(types, cols, cap, target.loaded, colour_map, painted=painted)
        elif "merge_colours" in _options(option):
            mp = mat.map_merge(types, cols, cap, target.loaded, painted=painted)
        elif "one_colour" in _options(option):
            # The customer took the option the refusal offered. Honouring it is the whole reason the option is
            # advertised (review): an offer the API cannot accept is a promise in a sentence and nothing more.
            mp = mat.map_one_colour(types, cols, cap, target.loaded, painted=painted)
        else:
            mp = mat.map_materials(types, cols, cap, target.loaded, painted=painted)
        add("materials", mp.refusal.reason if mp.refusal else f"{len(mp.assignments)} colour(s) mapped")
        if mp.refusal:
            raise _Refused(mp)
        return Prepared(origin, cfg, choice, presets, fit, mp, painted, ext, bed_poly, height)

    async def adapt(self, path: str | Path, target: PrinterTarget, *, model_ref: str | None = None,
                    locks: set[str] | frozenset[str] = frozenset(), provider: Any = None,
                    workdir: Path | None = None, on_step=None,
                    option: str | None = None, request: str | None = None,
                    asked: list[dict[str, Any]] | None = None,
                    colour_map: dict[int, int] | None = None, do_slice: bool = True,
                    told: bool = False, process: str | None = None, filament: str | None = None) -> AdaptResult:
        """Never raises. ``ok`` is True only for a finished, un-violated real slice, or, with ``do_slice=False``, for a
        file that was converted and written but deliberately NOT sliced (status ``prepared``)."""
        p = Path(path).expanduser()
        steps: list[dict[str, Any]] = []
        base = dict(printer_id=target.id, printer_name=target.name, source_name=p.name)

        def note(step: str, detail: str = "") -> None:
            steps.append({"step": step, "detail": detail})
            if on_step:
                on_step(step, detail)
        try:
            return await self._adapt(p, target, base, steps, note, model_ref, set(locks), provider, workdir,
                                     option, request, asked, colour_map, do_slice, told, process, filament)
        except plan_mod.PlanError as e:
            return AdaptResult(False, "cannot", headline=e.reason, reason=e.reason, measurement=e.measurement,
                               steps=steps, **base)
        except _AskFailed as f:
            return AdaptResult(False, "failed", headline=str(f), reason=str(f), steps=steps, **base)
        except _Refused as r:
            return AdaptResult(False, "cannot", headline=r.plan.refusal.reason, reason=r.plan.refusal.reason,
                               measurement=r.plan.refusal.measurement, options=r.plan.refusal.options,
                               materials=r.plan.to_dict(), steps=steps, **base)
        except asyncio.CancelledError:
            raise
        except Exception as e:          # one printer's bug must never take the others down
            msg = f"Something went wrong adapting this for your {target.name}: {e}"
            return AdaptResult(False, "failed", headline=msg, reason=msg, steps=steps, **base)

    async def _adapt(self, p: Path, target: PrinterTarget, base: dict[str, Any], steps: list[dict[str, Any]], note,
                     model_ref: str | None, locks: set[str], provider: Any, workdir: Path | None,
                     option: str | None = None, request: str | None = None,
                     asked: list[dict[str, Any]] | None = None,
                     colour_map: dict[int, int] | None = None, do_slice: bool = True,
                     told: bool = False, process: str | None = None, filament: str | None = None) -> AdaptResult:
        if not p.is_file():
            raise plan_mod.PlanError(f"I cannot find {p.name}.")
        if p.suffix.lower() in (".gcode", ".gco", ".gc"):
            o = source.read_origin(p)
            raise plan_mod.PlanError(f"This is already sliced G-code{' for ' + o.printer_name if o and o.printer_name else ''}. "
                                     "To adapt it I need the original 3MF or STL.")
        if p.suffix.lower() not in ADAPTABLE:
            raise plan_mod.PlanError(f"I can adapt 3MF and STL files, not {p.suffix or 'this kind of file'}.")
        note("start", p.name)
        prep = await asyncio.to_thread(partial(self.prepare, note=note, option=option, colour_map=colour_map,
                                               process=process), p, target)
        origin, cfg, choice, mp = prep.origin, prep.cfg, prep.choice, prep.materials
        if told and colour_map:
            self._remember_told(target, mp)
        store = self.slicer.profiles_for(target.entry())
        machine, process = choice.machine, choice.process
        warnings: list[str] = []
        if choice.nozzle_note:
            warnings.append(choice.nozzle_note)
        warnings += mp.warnings

        # -- filaments, one per project slot, in slot order
        m = max(mp.capacity.slots, max((a.target_slot or 0) + 1 for a in mp.assignments), 1) \
            if mp.capacity.kind in ("tools", "ams") else 1
        by_slot = {a.target_slot: a for a in mp.assignments if a.target_slot is not None}
        filaments, colours = [], []
        # The filament profile he CHOSE (the model page's preset search) is used for every slot; otherwise each slot gets
        # the target's own profile for what is loaded, as before.
        his_filament = None
        if filament:
            fe = plan_mod.chosen_preset(prep.presets, "filament", filament, target.name)
            try:
                his_filament = store.resolve(fe["vendor"], "filament", fe["name"])
            except ProfileError as e:
                raise plan_mod.PlanError(f"The filament profile {filament} could not be read: {e.reason}") from None
        loaded_colour = {x.get("slot"): x.get("colour_hex") for x in (target.loaded or [])}
        for i in range(m):
            a = by_slot.get(i) or (mp.assignments[0] if mp.assignments else None)
            want_type = (a.target_type or a.source_type) if a else None
            want_name = a.target_name if a else None
            filaments.append(his_filament or plan_mod.choose_filament(store, prep.presets, machine, want_type, want_name))
            own = by_slot.get(i)
            colours.append((own.target_colour or own.source_colour) if own else
                           (loaded_colour.get(i) or (a.target_colour or a.source_colour if a else None) or "#FFFFFF"))
        fclass = intent_mod.filament_class(str(_first(filaments[0].settings.get("filament_type")) or ""))
        pclass = target.shape

        # -- intent: carry the author's departures, never machine values
        current = {**{k: v for k, v in process.settings.items()}}
        deps = plan_mod.Departures(basis="this file carries no settings (it is a plain model)")
        classes_split: dict[str, dict[str, Any]] = {INTENT: {}, MACHINE: {}, UNKNOWN: {}}
        if cfg is not None:
            deps = plan_mod.author_departures(cfg, self.classes, store, process, pclass, fclass, self.im,
                                              set(process.settings) | set(machine.settings) |
                                              {k for f in filaments for k in f.settings})
            classes_split = self.classes.split(cfg)
        overrides: dict[str, Any] = {}
        for k, v in deps.values.items():
            if k in locks:
                deps.dropped.append({"key": k, "reason": "you locked this setting"})
            elif not plan_mod.same_value(v, current.get(k)):
                overrides[k] = v
        note("intent", f"{len(overrides)} setting(s) carried ({deps.basis})")

        # -- learned fixes from print memory, then AI departures (typed, clamped, lockable)
        sch = self.slicer.schema()
        lf = memory.learned_fixes(self.ledger, model_ref, target.identity.get("model") or None, self.im, pclass,
                                  fclass, locks,
                                  migrate=(lambda d: schema_mod.migrate_stored(d, sch)) if sch is not None else None)
        overrides.update(lf.overrides)
        note("memory", lf.summary or lf.why_none)
        ai_info: dict[str, Any] = {"used": False}
        # An ask re-runs the same file, and the model's own departures are not guaranteed to come out the same twice. So
        # an ask run does not ask for them again: otherwise "what did my change do to the time" would also contain
        # whatever the model happened to decide differently this time.
        if provider is not None and prep.ext is not None and not (request or asked):
            got = await ai_mod.propose_departures(
                provider, self.im, printer=target.entry(), current={**current, **overrides},
                model_facts={"objects": prep.ext.objects, "tallest_mm": prep.ext.tallest_mm,
                             "widest_mm": prep.ext.widest_mm}, locks=locks, printer_class=pclass,
                filament_class=fclass)
            if got is not None:
                edits, info = got
                overrides.update({k: v for k, v in edits.items() if k in process.settings or k in machine.settings})
                ai_info = {"used": True, **info}
        note("ai", "used" if ai_info["used"] else "not used")

        # -- what the customer ASKED for (ask/slice.py): earlier accepted edits replayed with no model call, plus a new
        # ask if there is one. Same checks as any proposal: the intent map, the locks, the slicer schema, and the
        # setting must exist in the chosen profile. Applied last, so an ask wins over an automatic departure.
        asked_info: dict[str, Any] | None = None
        if request or asked:
            try:
                got = await ask_slice.run_ask(
                    provider, self.slicer.reach(), request=request, prior=asked, current={**current}, locks=locks,
                    printer=target.entry(), printer_class=pclass, filament_class=fclass,
                    labels=self.slicer.labels(), im=self.im,
                    # A filament setting (nozzle temperature, flow, cooling) is a setting of this slice too: the project
                    # carries one per filament (rewrite.assemble_config). Leaving filaments out refused every filament edit
                    # from the model page as "no such setting" (Mac UX sweep).
                    has_setting=lambda k: (k in process.settings or k in machine.settings
                                           or any(k in f.settings for f in filaments)))
            except LLMError as e:                      # the AI's own sentence, not "something went wrong"
                raise _AskFailed(f"{e.reason} {e.fix} Nothing was changed.".replace("  ", " ").strip()) from None
            for pr in got.proposals:
                overrides[pr.key] = pr.value
            asked_info = {**got.info(), "request": (request or "").strip()[:500] or None}
            note("asked", got.message)
        ai_info["asked"] = asked_info

        # -- the adapted project
        n_src = origin.filament_count if origin else max(1, len(mp.assignments))
        flush, flush_info = mat.target_flush_matrix(
            m, machine.settings.get("flush_volumes_matrix") or process.settings.get("flush_volumes_matrix"),
            cfg.get("flush_volumes_matrix") if cfg else None, n_src, mp.assignments)
        out_cfg, cfg_diag = rewrite.assemble_config(machine, process, filaments, overrides=overrides, colours=colours,
                                                    flush_matrix=flush,
                                                    source_version=str(cfg.get("version")) if cfg and cfg.get("version") else None)
        work = Path(workdir) if workdir else paths.data_dir() / "adapt" / uuid.uuid4().hex[:12]
        work.mkdir(parents=True, exist_ok=True)
        stripped: list[str] = []
        obj_dropped: dict[str, int] = {}
        if p.suffix.lower() == ".3mf":
            adapted = work / f"{p.stem}-{_norm(target.name) or 'target'}.3mf"
            # `a.target_slot or 0` would turn an UNASSIGNED slot (None) into slot 1 silently, printing an object
            # in a colour nobody chose. map_materials always sets one, so this is latent — which is exactly when
            # it is cheap to make impossible rather than to rely on (review NIT).
            unassigned = [a.source_slot for a in mp.assignments if a.target_slot is None]
            if unassigned:
                raise _Refused(mat.MaterialPlan(
                    capacity=mp.capacity,
                    refusal=mat.Refusal(
                        "I could not decide which loaded filament to use for every colour in this model, "
                        "so I have not guessed.", ["one_colour"],
                        {"unassigned_source_slots": unassigned})))
            remap = {a.source_slot: a.target_slot + 1 for a in mp.assignments}
            sidecar = {"adapt_classes_version": self.classes.version, "origin": origin.to_dict() if origin else None,
                       "target": target.entry(), "unknown_settings_verbatim": classes_split[UNKNOWN],
                       "machine_keys_replaced": sorted(classes_split[MACHINE]),
                       "intent_carried": overrides,
                       # WHICH HEAD EACH COLOUR GOES ON, as the customer answered it (or accepted it) here. `remap` makes
                       # the adapted file's tool N physical head N, so this is that fact written down: slicing records
                       # it against the finished G-code and the start uses it (prepared_maps.py). Without it the start
                       # re-guessed by colour and, on untagged spools, handed out heads 0, 1, 2 in order.
                       "printer_id": target.id,
                       "tool_heads": {str(a.target_slot): a.target_slot for a in mp.assignments}}
            try:
                written = await asyncio.to_thread(
                    rewrite.write_adapted, p, adapted, out_cfg, remap=remap, sidecar=sidecar,
                    orca_version=await asyncio.to_thread(self._orca_version), drop_object_key=self._is_machine_setting)
            except rewrite.PaintUnreadable:
                # Nothing is written and nothing is guessed: a painted colour left on a head the printer does not have is
                # worse than saying no. (Any change of colour has to move the paint, so one colour needs it readable too.)
                raise plan_mod.PlanError("This file's paint data couldn't be read, so I can't change its colours for "
                                         "your printer.") from None
            stripped, obj_dropped = written["slice_artifacts_stripped"], written["object_settings_dropped"]
        else:
            adapted = p                                          # an STL has no settings to rewrite
        note("project", adapted.name)

        # -- does the slicer get to rearrange the plate? Only when there is no position to respect (layout.py).
        verdict = await asyncio.to_thread(layout_mod.judge, p, prep.bed_poly)
        # ... and is there room for the prime tower this print will have? Said now, not after a wait for the slicer.
        verdict, no_room = await asyncio.to_thread(self._room_for_tower, adapted, out_cfg, len(filaments), machine, target,
                                                   verdict)
        if no_room and not do_slice:
            warnings.append(no_room)
        note("layout", f"{verdict.action}: {verdict.why}")

        # -- slice, through the merged engine; only real numbers come back
        applicable = {k: v for k, v in overrides.items() if k in cfg_diag["applied"]}
        st = SimpleNamespace(applicable=applicable, overrides=overrides, choice=choice, machine=machine, process=process, filaments=filaments, locks=locks, verdict=verdict, option=option, target=target, base=base, steps=steps, note=note, adapted=adapted, prep=prep, warnings=warnings, cfg=cfg, out_cfg=out_cfg, origin=origin, classes_split=classes_split, deps=deps, lf=lf, mp=mp, flush_info=flush_info, stripped=stripped, obj_dropped=obj_dropped, ai_info=ai_info, provider=provider)
        if not do_slice:
            # PREPARED, NOT SLICED. Everything above is the conversion; nothing below this block runs, so no Orca process is started
            # and no time/filament is invented. The checks that need a real slice (height of the sliced object, plate count,
            # locked-setting violations and the printer-limits check) happen when he slices.
            shown = warnings + ([verdict.why] if verdict.announce else [])     # `warnings` itself stays as slicing expects it
            diff = self._diff(cfg, out_cfg, machine, process, origin, classes_split, deps, overrides, lf, choice, mp,
                              flush_info, stripped, target, obj_dropped,
                              {c["key"] for c in (ai_info.get("asked") or {}).get("changes") or []})
            changes = self._changes(diff, origin, target, deps, lf, ai_info, mp, choice, overrides)
            note("prepared", "not sliced")
            result = AdaptResult(True, "prepared", headline="", origin=origin.to_dict() if origin else None, numbers=None,
                                 changes=changes, diff=diff, unknown_settings=classes_split[UNKNOWN],
                                 materials=mp.to_dict(), learned=lf.to_dict(), ai=ai_info, warnings=shown, steps=steps,
                                 adapted_path=str(adapted), layout=verdict.to_dict(),
                                 slice_setup={"vendor": choice.vendor, "machine": machine.name, "process": process.name,
                                              "filament": [f.name for f in filaments],
                                              # A LIST of pairs, not an object: the phone decodes with snake-case key conversion,
                                              # which would rewrite a setting named outer_wall_speed into outerWallSpeed.
                                              "overrides": [{"key": k, "value": v} for k, v in applicable.items()],
                                              "arrange": verdict.arrange},
                                 **base)
            result.headline = f"Prepared for your {target.name}. Not sliced yet."
            result._stage = st
            return result
        return await self._slice_stage(st)

    async def _slice_stage(self, st: Any) -> AdaptResult:
        """The slice and everything judged from it. Split from ``_adapt`` so a file can be PREPARED now and sliced when
        the customer says so (``slice_prepared``). ``st`` is exactly the locals the conversion left behind."""
        (applicable, overrides, choice, machine, process, filaments, locks, verdict, option, target, base, steps, note, adapted, prep, warnings, cfg, out_cfg, origin, classes_split, deps, lf, mp, flush_info, stripped, obj_dropped, ai_info, provider) = (st.applicable, st.overrides, st.choice, st.machine, st.process, st.filaments, st.locks, st.verdict, st.option, st.target, st.base, st.steps, st.note, st.adapted, st.prep, st.warnings, st.cfg, st.out_cfg, st.origin, st.classes_split, st.deps, st.lf, st.mp, st.flush_info, st.stripped, st.obj_dropped, st.ai_info, st.provider)
        body = {"model_path": str(adapted), "vendor": choice.vendor, "machine": machine.name, "process": process.name,
                "filament": [f.name for f in filaments], "overrides": applicable, "locks": sorted(locks),
                "plate": {"arrange": verdict.arrange}}
        trays = _bambu_trays_for(target, mp)
        if trays is not None:
            # A BAMBU STUDIO PRINTER (the H3C, slicer/bambu_cli.py): slice each colour for the tray the mapping chose,
            # so its preset, colour and PrintTool are that reel's. The customer confirms them again before the start.
            body["trays"] = trays
        if "use_nearest_legal" in _options(option):
            body["limits"] = "fix"          # the customer said yes to the fix the last refusal offered
        try:
            job = await self.slicer.submit(body, target.entry(), owned=list(self.owned()), materials=target.loaded)
            # THE SLICER JOB, named on the adapt job's steps, so an app's Cancel can stop the real slicer
            # (`POST /v1/slicer/jobs/{id}/cancel`). The model page on the Mac reads it from here.
            note("slicer_job", job.id)
        except RequestError as e:
            issues = e.extra.get("limit_issues")
            if issues:
                # THE PRINTER CANNOT TAKE A VALUE IN THIS SLICE. Say which, say the fix, and OFFER it: the customer
                # answers with `use_nearest_legal` and this runs again with the values brought into range. A refusal
                # that stated the problem and offered nowhere to go is the "computer says no" this exists to avoid.
                note("limits", e.reason)
                said = f"{e.reason} {e.fix}".strip()      # the problem AND the fix in `reason` too: clients show `reason`
                return AdaptResult(False, "cannot", headline=said, reason=said,
                                   measurement={"kind": "limits", "issues": issues},
                                   options=list(e.extra.get("options") or []),
                                   steps=steps, adapted_path=str(adapted), **base)
            raise plan_mod.PlanError(f"{e.reason} {e.fix}".strip()) from None
        while job.state in ("queued", "running"):
            await asyncio.sleep(self.poll_s)
        note("slice", job.state)
        res = job.result
        # A multi-plate file is NEVER retried with arrange: measured, arrange folds the plates into one, `plate_count`
        # then reads 1 and the multi-plate refusal below is skipped. Its failure is reported as it is.
        if not verdict.arrange and verdict.reason != "multi_plate" and self._layout_unusable(job, res):
            # THE KEPT LAYOUT DID NOT SLICE (an object collides with the prime tower, or sits where Orca cannot print
            # it). Falling back to arrange is better than refusing, but it must not be silent.
            why = (res.error.message if res and res.error else job.message) or "Orca did not accept it."
            note("layout", f"kept layout did not slice ({why}); trying again with the plate arranged")
            body["plate"] = {"arrange": True}
            try:
                job = await self.slicer.submit(body, target.entry(), owned=list(self.owned()), materials=target.loaded)
                note("slicer_job", job.id)
            except RequestError as e:
                raise plan_mod.PlanError(f"{e.reason} {e.fix}".strip()) from None
            while job.state in ("queued", "running"):
                await asyncio.sleep(self.poll_s)
            note("slice", job.state)
            res = job.result
            verdict = layout_mod.LayoutVerdict(
                True, "arranged", "Your layout could not be sliced as placed, so I rearranged the plate.",
                "kept_failed", verdict.objects, announce=True, detail={"first_attempt": why})
        if job.state == "done_with_violations":
            msg = f"The slice changed a setting you locked, so I am not offering it. {job.message}".strip()
            return AdaptResult(False, "failed", headline=msg, reason=msg, steps=steps, slice_job_id=job.id,
                               adapted_path=str(adapted), **base)
        if job.state != "done" or res is None or not res.ok:
            why = (res.error.message if res and res.error else job.message) or "The slicer did not finish."
            if res and res.error and res.error.kind == "invalid_setting" and res.error.recognised:
                # The generic message says Orca's own words "are attached", and the customer never sees the attachment.
                # Put the part that names the setting in the sentence itself.
                said = re.sub(r"^Param values in 3mf/config error:\s*", "", res.error.recognised).strip()
                why = f"{why.split(' Orca')[0]} Orca said: {said}"
            msg = f"I could not slice this for your {target.name}. {why}"
            return AdaptResult(False, "failed", headline=msg, reason=msg, steps=steps, slice_job_id=job.id,
                               adapted_path=str(adapted), **base)
        broken = [i for i in (job.limit_issues or []) if i.get("severity") == "stop"]
        if broken:
            # The settings were fine and the FINISHED file is not (limits.check_gcode). There is nothing to patch
            # on a finished file, so the way forward is in the sentence: slice it again with the named value.
            msg = f"{broken[0]['sentence']} {broken[0]['fix']}".strip()
            return AdaptResult(False, "cannot", headline=msg, reason=msg,
                               measurement={"kind": "limits", "issues": broken}, steps=steps,
                               slice_job_id=job.id, adapted_path=str(adapted), **base)
        if prep.height_mm is not None and res.object_height_mm and res.object_height_mm > prep.height_mm + 1e-6:
            msg = (f"This sliced to {res.object_height_mm:g} mm tall and your {target.name} tops out at "
                   f"{prep.height_mm:g} mm.")
            return AdaptResult(False, "cannot", headline=msg, reason=msg,
                               measurement={"kind": "height", "model_mm": res.object_height_mm,
                                            "printer_mm": prep.height_mm}, steps=steps, slice_job_id=job.id, **base)
        # MORE THAN ONE BUILD PLATE IS A REFUSAL, NOT A WARNING (refuse a multi-plate file rather than dropping the
        # objects on the other plates). The slicer reports plate 1 and used to add a warning, and the engine returned
        # `ready` with the time and weight of plate 1 only. The customer prints it and finds out the rest of their
        # model is missing when it comes off the bed. Nobody here chose a plate -- the request above asks for the
        # arrange flag and no plate index -- so there is no plate this can honestly report. (Multi-plate files are
        # never arranged: arrange folds all plates into one, which made this refusal unreachable. See layout.py.)
        plates = res.plate_count or 1
        if plates > 1:
            msg = (f"This file has {plates} separate build plates in it, and I will not guess which one "
                   f"you want. Printing just the first would leave the rest of your model unmade.")
            return AdaptResult(False, "cannot", headline=msg, reason=msg,
                               measurement={"kind": "plates", "plates": plates},
                               options=["pick_plate"], steps=steps, slice_job_id=job.id,
                               adapted_path=str(adapted), **base)
        warnings += [w for w in (job.warnings or []) if w not in warnings]
        if verdict.announce:
            warnings.append(verdict.why)
        # A fix the customer said yes to (`use_nearest_legal`) is SAID in the result, value by value. The slicer records
        # it on the job; without this the plan card would show a changed value the customer was never told about.
        for fx in (getattr(job, "limit_fixes", None) or []):
            for key, now in (fx.get("now") or {}).items():
                warnings.append(f"I changed {key} from {fx.get('was')} to {now}. {fx.get('why', '')}".strip())

        # `grams_per_filament` (Orca's own, in the slice's filament order) and `bed_c` (the lowest bed temperature the
        # file sets) are for the model page's Preview: grams per colour, and "Bed is 60°, above the 50° minimum".
        numbers = {"time_s": res.predicted_time_s, "time_text": fmt_duration(res.predicted_time_s),
                   "filament_g": res.filament_g, "layers": res.layer_count, "height_mm": res.object_height_mm,
                   "objects_on_plate": count_objects(res.gcode_path), "plates": plates,
                   "grams_per_filament": compare_mod.grams_per_filament(res.gcode_path),
                   "bed_c": compare_mod.lowest_bed_c(res.gcode_path)}
        diff = self._diff(cfg, out_cfg, machine, process, origin, classes_split, deps, overrides, lf, choice, mp,
                          flush_info, stripped, target, obj_dropped,
                          {c["key"] for c in (ai_info.get("asked") or {}).get("changes") or []})
        changes = self._changes(diff, origin, target, deps, lf, ai_info, mp, choice, overrides)
        result = AdaptResult(True, "ready", headline="", origin=origin.to_dict() if origin else None, numbers=numbers,
                             changes=changes, diff=diff, unknown_settings=classes_split[UNKNOWN],
                             materials=mp.to_dict(), learned=lf.to_dict(), ai=ai_info, warnings=warnings, steps=steps,
                             adapted_path=str(adapted), gcode_path=res.gcode_path, slice_job_id=job.id,
                             slice_plan=job.plan, layout=verdict.to_dict(), **base)
        result.headline = self._headline(result, target)
        if provider is not None:
            prose = await ai_mod.explain_result(provider, {"printer_name": target.name, "numbers": numbers,
                                                           "changes": [c["text"] for c in changes[:6]]})
            if prose:
                result.ai["explanation"] = prose
        return result

    @staticmethod
    def _room_for_tower(adapted: Path, out_cfg: dict[str, Any], loaded: int, machine: Any, target: PrinterTarget,
                        verdict: Any) -> tuple[Any, str | None]:
        """-> (the layout decision, why there is no room at all or None). A kept layout with nowhere for the prime tower is
        rearranged, and said so, when that makes room: the same ``prime_tower.plan`` the slice itself runs."""
        if verdict.reason == "multi_plate":
            return verdict, None
        bed = copies_mod.bed_from_settings(machine.settings, target.name)
        got = prime_tower.plan(adapted, out_cfg, loaded, bed, arrange=verdict.arrange)
        if got.refusal and not verdict.arrange and not prime_tower.plan(adapted, out_cfg, loaded, bed, arrange=True).refusal:
            return layout_mod.LayoutVerdict(
                True, "arranged", "Your layout leaves no room for the prime tower a multi-colour print needs, so I rearranged "
                "the plate.", "no_room_for_tower", verdict.objects, announce=True), None
        return verdict, got.refusal

    @staticmethod
    def _layout_unusable(job: Any, res: Any) -> bool:
        """Did the slice of a KEPT layout fail in a way arranging could cure? Timeouts, bad settings and a missing Orca
        are not about the layout and are not retried (a retry would only double a long wait)."""
        if job.state == "done" and res is not None and res.ok:
            return any(CONFLICT_WARNING in w for w in (res.warnings or []))
        err = res.error if res is not None else None
        return bool(err and err.kind in ("conflict", "nonzero_exit", prime_tower.NO_ROOM, tower_shape.TOO_THIN))

    # -- the diff, in u1_prep.py's shape
    def _orca_version(self) -> str | None:
        """The installed Orca's version, for the 3MF stamp. None when it cannot be read (then nothing is stamped)."""
        try:
            v = self.slicer.manifests().installed_orca_version()
        except Exception:
            return None
        return None if v in ("", "unknown") else v

    def _is_machine_setting(self, key: str) -> bool:
        """Is this per-object override a fact about the SOURCE printer (speed, acceleration, ...)? Identity keys are
        not: ``name`` on an object is structure, and dropping it would unname the model."""
        c = self.classes.classify(key)
        return c.cls == MACHINE and c.group != "identity"

    def _diff(self, cfg, out_cfg, machine, process, origin, split, deps, overrides, lf, choice, mp, flush_info,
              stripped, target, obj_dropped=None, asked_keys=frozenset()) -> dict[str, Any]:
        src = cfg or {}
        identity_swaps, gcode_swaps, replaced, dropped = [], [], [], []
        classes = self.classes
        for k, v in sorted(src.items()):
            c = classes.classify(k)
            if c.cls != MACHINE or k not in out_cfg:
                continue
            new = out_cfg[k]
            if plan_mod.same_value(v, new):
                continue
            if c.group == "identity":
                identity_swaps.append({"key": k, "from_value": plan_mod.brief(v), "to_value": plan_mod.brief(new)})
            elif c.group == "gcode":
                gcode_swaps.append({"key": k, "from_bytes": len(str(v)), "to_bytes": len(str(new))})
            else:
                replaced.append({"key": k, "group": c.group, "from_value": plan_mod.brief(v),
                                 "to_value": plan_mod.brief(new)})
        for k in sorted(split[MACHINE]):
            if k not in out_cfg and classes.classify(k).group != "identity":
                dropped.append({"key": k, "reason": "not in your printer's profile"})
        dropped += deps.dropped
        dropped += [{"key": k, "reason": f"set on {n} object(s) for the original printer; not carried"}
                    for k, n in sorted((obj_dropped or {}).items())]
        rules = [{"rule_name": "quality_tier", "priority": 0,
                  "matched_on": {"source": origin.quality_id if origin else None, "target": process.name},
                  "overrides_applied": {"how": choice.tier_how, "note": choice.tier_note}}]
        if lf.overrides:
            rules.append({"rule_name": "learned_fix", "priority": 10, "matched_on": lf.evidence or {},
                          "overrides_applied": dict(lf.overrides)})
        carried = {k: v for k, v in overrides.items() if k not in lf.overrides and k not in asked_keys}
        if asked_keys:
            rules.append({"rule_name": "asked_change", "priority": 20, "matched_on": {"basis": "you asked for it"},
                          "overrides_applied": {k: overrides[k] for k in sorted(asked_keys) if k in overrides}})
        if carried:
            rules.append({"rule_name": "author_departures", "priority": 5, "matched_on": {"basis": deps.basis},
                          "overrides_applied": carried})
        return {"identity_swaps": identity_swaps, "gcode_swaps": gcode_swaps, "keys_dropped": dropped,
                "values_clamped": list(deps.clamped), "rules_matched": rules,
                "machine_values_replaced": replaced, "unknown_preserved": sorted(split[UNKNOWN]),
                "intent_carried": carried, "slot_remaps": [a.to_dict() for a in mp.assignments],
                "flush_matrix": flush_info, "slice_artifacts_stripped": stripped,
                "reference_profile": {"machine": machine.name, "process": process.name},
                "classes_version": classes.version}

    def _changes(self, diff, origin, target, deps, lf, ai_info, mp, choice, overrides) -> list[dict[str, Any]]:
        ch: list[dict[str, Any]] = []
        src_name = origin.printer_name if origin and origin.printer_name else "original printer"
        if diff["gcode_swaps"]:
            ch.append({"kind": "gcode", "weight": 100,
                       "text": f"your {target.name}'s start and end G-code instead of the {src_name}'s"})
        if lf.overrides:
            ch.append({"kind": "learned", "weight": 95, "text": lf.summary})
        if len(mp.assignments) > 1:
            ch.append({"kind": "colours", "weight": 90,
                       "text": f"{len(mp.assignments)} colours mapped to your loaded spools"})
        if choice.tier_how not in ("exact", "default") or choice.tier_note and choice.tier_how != "exact":
            ch.append({"kind": "quality", "weight": 70, "text": choice.tier_note})
        elif choice.tier_how == "exact":
            ch.append({"kind": "quality", "weight": 40, "text": choice.tier_note})
        asked = (ai_info.get("asked") or {}).get("changes") or []
        asked_keys = {c["key"] for c in asked}
        if asked:
            bits = [f"{c['label'].lower()} {c['from'] if c['from'] is not None else 'unset'} to {c['to']}" for c in asked]
            ch.append({"kind": "asked", "weight": 85, "text": "changed " + ", ".join(bits) + " as you asked"})
        carried = {k: v for k, v in overrides.items() if k not in lf.overrides and k not in asked_keys}
        if carried:
            labels = [self.im.entry(k)["label"].lower() if self.im.allows(k) else k for k in sorted(carried)]
            ch.append({"kind": "intent", "weight": 60, "text": "kept the designer's " + ", ".join(labels)})
        if ai_info.get("applied"):
            ch.append({"kind": "ai", "weight": 80, "text": "the assistant adjusted " + ", ".join(ai_info["applied"])})
        if diff["values_clamped"]:
            ch.append({"kind": "clamped", "weight": 55,
                       "text": f"{len(diff['values_clamped'])} value(s) pulled inside what your printer allows"})
        if choice.nozzle_note:
            ch.append({"kind": "nozzle", "weight": 65, "text": choice.nozzle_note})
        if diff["machine_values_replaced"]:
            ch.append({"kind": "machine", "weight": 50,
                       "text": f"{len(diff['machine_values_replaced'])} speed, motion and temperature settings "
                               f"replaced with your {target.name}'s own"})
        return sorted(ch, key=lambda c: -c["weight"])

    def _headline(self, r: AdaptResult, target: PrinterTarget) -> str:
        n = r.numbers or {}
        bits = [n.get("time_text")] if n.get("time_s") is not None else []
        if n.get("objects_on_plate"):
            bits.append(f"{n['objects_on_plate']} on the plate")
        if n.get("filament_g") is not None:
            bits.append(f"{n['filament_g']:g} g")
        head = f"Ready for your {target.name}" + (": " + ", ".join(bits) + "." if bits else ".")
        k = len(r.changes)
        if k:
            big = "; ".join(c["text"].rstrip(".") for c in r.changes[:3])
            head += f" I changed {k} thing{'s' if k != 1 else ''}. The big ones: {big}."
        return head

    async def set_copies(self, r: AdaptResult | None, count: int | None, *, gap_mm: float | None = None,
                         scale: float = 1.0) -> dict[str, Any] | None:
        """Put ``count`` copies (None = as many as fit) on the plate of a file that was PREPARED and not sliced. Nothing is
        sliced: the file the later slice will use is swapped for the one with the copies, so the slice, its estimate and
        its object count all reflect every copy. ``count`` of 1 puts the plate back as prepared. Always starts from the
        prepared file, never from an earlier copies file, so asking again does not multiply the multiples.

        Returns the answer for the route, or None when this hub no longer holds that prepared file. Raises
        ``CopiesError`` (nothing changed) when the copies do not fit."""
        st = getattr(r, "_stage", None)
        if r is None or r.status != "prepared" or st is None or not Path(str(r.adapted_path)).is_file():
            return None
        base = Path(getattr(st, "copies_base", None) or st.adapted)
        if not hasattr(st, "copies_base"):
            st.copies_base, st.verdict_base = base, st.verdict
        if count == 1 and scale == 1.0:
            st.adapted, st.verdict = base, st.verdict_base
            r.adapted_path, r.copies, r.layout = str(base), None, st.verdict_base.to_dict()
            r.slice_setup = {**(r.slice_setup or {}), "arrange": st.verdict_base.arrange}
            return {"ok": True, "path": str(base), "placed": 1, "requested": 1, "reset": True,
                    "headline": "Back to one copy, laid out as prepared."}
        bed = copies_mod.bed_from_settings(st.choice.machine.settings, st.target.name)
        if bed is None:
            raise copies_mod.CopiesError(f"I do not know the shape of {st.target.name}'s bed, so I cannot say how many fit.",
                                         "Update the hub, then try again.")
        stem = re.sub(r"-x\d+$", "", base.stem)
        dst = base.with_name(f"{stem}-copies-{uuid.uuid4().hex[:6]}.3mf")
        info = await asyncio.to_thread(copies_mod.make_copies, base, dst, bed, count, cfg=st.out_cfg, gap_mm=gap_mm, scale=scale)
        old = Path(str(r.adapted_path))
        if old != base:
            old.unlink(missing_ok=True)              # the previous copies file; the prepared one is never deleted
        verdict = layout_mod.LayoutVerdict(False, "kept", info["headline"], "copies", info["placed"] * info["objects_per_copy"])
        st.adapted, st.verdict = dst, verdict
        r.adapted_path, r.layout, r.copies = str(dst), verdict.to_dict(), {k: v for k, v in info.items() if k != "path"}
        r.slice_setup = {**(r.slice_setup or {}), "arrange": False}
        return info


    async def adapt_many(self, path: str | Path, targets: list[PrinterTarget], **kw: Any) -> list[AdaptResult]:
        """Each printer gets its own answer. A failure for one never stops, or alters, another's."""
        return [await self.adapt(path, t, **kw) for t in targets]

    # -- inspect: the one sentence, and per printer what would happen (no slicing)
    def inspect(self, path: str | Path, targets: list[PrinterTarget]) -> dict[str, Any]:
        p = Path(path).expanduser()
        origin = source.read_origin(p)
        ext = source.read_extents(p) if p.suffix.lower() in (".3mf", ".stl") else None
        printers = [self._inspect_one(p, origin, t) for t in targets]
        names = [t.name for t in targets]
        you = ("You have " + (", ".join(names[:-1]) + " and " + names[-1] if len(names) > 1 else names[0]) + "."
               if names else "You have no printers paired yet.")
        sentence = (origin.sentence() if origin else source.why_no_origin(p)) + " " + you
        used = tower.used_filaments(p) if p.suffix.lower() == ".3mf" else None
        return {"path": str(p), "name": p.name, "kind": p.suffix.lower().lstrip("."),
                # the filament numbers the model really prints in (a project can list four and use one); null: not known
                "colours_used": sorted(used) if used else None,
                "origin": origin.to_dict() if origin else None,
                "origin_known": origin is not None,
                "why_no_origin": None if origin else source.why_no_origin(p),
                "model": ext.to_dict() if ext else None, "sentence": sentence, "printers": printers}

    def _inspect_one(self, p: Path, origin: source.SourceOrigin | None, t: PrinterTarget) -> dict[str, Any]:
        out: dict[str, Any] = {"id": t.id, "name": t.name, "status": "ready_to_adapt", "reason": None,
                               "measurement": {}, "options": [], "would_change": {}, "already_native": False,
                               # what this printer calls one of its colour slots, for the app's own menus
                               "slot_word": slot_word(t)}
        try:
            prep = self.prepare(p, t)
        except plan_mod.PlanError as e:
            out.update(status="cannot", reason=e.reason, measurement=e.measurement)
            return out
        except _Refused as r:
            out.update(status="cannot", reason=r.plan.refusal.reason, options=r.plan.refusal.options,
                       measurement=r.plan.refusal.measurement)
            return out
        except Exception as e:
            out.update(status="cannot", reason=f"I could not check this against your {t.name}: {e}")
            return out
        if prep.fit.status == "unknown":
            out["status"] = "unknown_fit"
            out["reason"] = prep.fit.sentence
        if origin and origin.printer_model:
            want = {_norm(origin.printer_model)} | ({_norm(origin.printer_name)} if origin.printer_name else set())
            have = identity_names(t.entry())
            out["already_native"] = bool(want & have)
        split = self.classes.split(prep.cfg) if prep.cfg else None
        out["would_change"] = {
            "quality": prep.choice.tier_note, "quality_how": prep.choice.tier_how,
            "profile": {"machine": prep.choice.machine.name, "process": prep.choice.process.name},
            "colours": len(prep.materials.assignments), "colour_warnings": prep.materials.warnings,
            "nozzle": prep.choice.nozzle_note or None,
            "machine_settings_replaced": len(split[MACHINE]) if split else 0,
            "intent_settings_in_file": len(split[INTENT]) if split else 0,
            "unknown_settings_kept": len(split[UNKNOWN]) if split else 0}
        out["colour_mapping"] = self._colour_mapping(prep, t, self.slot_memory.slots(t.id))
        if out["already_native"]:
            out["offer"] = f"Already prepared for your {t.name}."
        else:
            src = origin.printer_name if origin and origin.printer_name else "another printer"
            out["offer"] = (f"Adapt it for your {t.name}: made for {_article(src)} {src}, so I swap in your "
                            f"{t.name}'s own settings.")
        return out


    def _remember_told(self, target: PrinterTarget, mp: mat.MaterialPlan) -> None:
        """The customer mapped the colours BY HAND, which is a statement of what he has in those tools. Keep it for every tool
        the printer could not describe itself; never for one it reported (the printer outranks him there, and a tag is exact)."""
        by_slot = {m.get("slot"): m for m in mat._merge_tools(target.loaded)}
        said: dict[int, str] = {}
        for a in mp.assignments:
            m = by_slot.get(a.target_slot) or {}
            if a.source_colour and a.target_slot is not None and not mat.colour_reported(m):
                said[a.target_slot] = a.source_colour
        if said:
            try:
                self.slot_memory.remember(target.id, said)
            except OSError:
                pass                      # remembering is a convenience; the adaptation itself must not fail on it

    @staticmethod
    def _colour_mapping(prep: Prepared, t: PrinterTarget, told: dict[int, dict[str, Any]] | None = None) -> dict[str, Any] | None:
        """THE COLOUR QUESTION. It fires when there is a real decision and ONLY then:

          the file uses two or more colours, AND it is not painted (painted colours cannot be moved), AND the printer
          reports two or more tools, AND the file does not use MORE colours than the printer has (that has its own
          merge / one-colour question).

        It does NOT fire for a one-colour file, a one-colour printer, a painted model, a printer that is offline (the
        result already says "not reachable, kept in file order"), or a refused file.

        WHAT IS KNOWN ABOUT EACH TOOL is stated per tool in ``targets[].source``: ``tag`` (an RFID tag read it), ``printer``
        (a colour set on the printer's own screen), ``you_said`` (the customer told us, ``told_at``) or ``unknown`` (it
        reports opaque white and no identity, which is what an untagged spool looks like, NOT a white spool; a U1 head's
        own white is a white reel, `materials.colour_reported`). If ANY tool
        is unknown, the suggestion is the FILE'S OWN ORDER and ``basis`` says so, because a nearest-colour match against
        a guessed white would be a confident wrong answer. ``reasons`` is per colour and says which it is."""
        mp = prep.materials
        tools = mat._merge_tools(t.loaded)
        k = len(mp.assignments)
        if prep.painted or mp.one_colour or k < 2 or len(tools) < 2 or k > len(tools) or any(a.target_slot is None for a in mp.assignments):
            return None
        told = told or {}
        targets: list[dict[str, Any]] = []
        for m in tools:
            slot, col = m.get("slot", 0), (m.get("colour_hex") or "").upper()
            name = m.get("name") or m.get("type")
            entry = {"slot": slot, "name": name, "colour": m.get("colour_hex"), "type": m.get("type")}
            if m.get("spool_id"):
                entry["source"] = "tag"
            elif mat.colour_reported(m):
                entry["source"] = "printer"
            elif slot in told:
                entry.update(source="you_said", colour=told[slot]["colour"], told_at=told[slot].get("at"))
            else:
                entry.update(source="unknown", colour=None)
            targets.append(entry)
        unknown = [e for e in targets if e["source"] == "unknown"]
        # One plain, 1-based name per printer, the one its own screens use: a Bambu's AMS "Tray N", any other printer's
        # "Head N" (Make said "Tool 2" for the head the U1 page calls "Head 2"; real-maker check).
        word = slot_word(t)
        sources = [{"slot": a.source_slot, "colour": a.source_colour, "type": a.source_type} for a in mp.assignments]
        if unknown:
            basis = "file_order"
            names = ", ".join(f"{word} {e['slot'] + 1}" for e in unknown)
            basis_sentence = (f"I can't tell what is loaded in {names}: the printer doesn't report it. So I kept the order the "
                              "designer used. Check each one, or tell me.")
            suggested = {str(a.source_slot): targets[i]["slot"] for i, a in enumerate(mp.assignments)}
            reasons = {str(a.source_slot): f"Kept the file's order, so {word} {targets[i]['slot'] + 1}. I don't know what is in it."
                       for i, a in enumerate(mp.assignments)}
        else:
            basis = "matched"
            basis_sentence = "I matched each colour to the closest one you have loaded."
            suggested = {str(a.source_slot): a.target_slot for a in mp.assignments}
            reasons = {}
            for a in mp.assignments:
                who = f"{word} {a.target_slot + 1}, {a.target_name or a.target_type or 'that spool'}"
                said = {"exact": f"It matches {who} exactly.",
                        "close": f"{who} is the closest colour you have loaded.",
                        "poor": f"Nothing loaded is close to it. {who} is the nearest, so it will look different.",
                        "order": f"I kept the file's order: {who}."}.get(a.match, f"Nothing loaded matched it ({who}).")
                reasons[str(a.source_slot)] = (said + (" " + a.note if a.note and a.note not in said else "")).strip()
        return {"sources": sources, "targets": targets, "suggested": suggested, "reasons": reasons,
                "basis": basis, "basis_sentence": basis_sentence, "warnings": list(mp.warnings)}


class _AskFailed(Exception):
    """The AI could not answer an ask; the message is its own plain sentence."""


class _Refused(Exception):
    """Internal: the material plan refused. Carries the plan so the caller can return its options."""

    def __init__(self, plan: mat.MaterialPlan):
        super().__init__(plan.refusal.reason if plan.refusal else "")
        self.plan = plan


# ------------------------------------------------------------------------------------------ jobs for the routes
class AdaptService:
    """Job layer between the HTTP routes and the engine (same shape as ``SlicerService``)."""

    def __init__(self, engine_factory):
        self._factory = engine_factory
        self.jobs: dict[str, Job] = {}
        self._tasks: set[asyncio.Task] = set()
        self._engine: AdaptEngine | None = None

    def engine(self) -> AdaptEngine:
        if self._engine is None:
            self._engine = self._factory()
        return self._engine

    async def start(self, path: str, target: PrinterTarget, **kw: Any) -> Job:
        job = Job(id=uuid.uuid4().hex[:12], created=time.time(), printer_id=target.id)
        job.workdir = str(paths.data_dir() / "adapt" / job.id)
        self.jobs[job.id] = job
        self._prune()

        def on_step(step: str, detail: str) -> None:
            job.stage, job.message = step, detail
            job.steps = job.steps + [{"step": step, "detail": detail}]
        t = asyncio.create_task(self._run(job, path, target, kw, on_step))
        self._tasks.add(t)
        t.add_done_callback(self._tasks.discard)
        return job

    async def _run(self, job: Job, path: str, target: PrinterTarget, kw: dict[str, Any], on_step) -> None:
        job.state = "running"
        try:
            job.result = await self.engine().adapt(path, target, workdir=Path(job.workdir), on_step=on_step, **kw)
            job.state = "done" if job.result.ok else "failed"
            job.stage, job.message = job.state, job.result.headline
        except asyncio.CancelledError:
            job.state, job.stage, job.message = "failed", "failed", "The hub stopped before this finished."
            raise
        except Exception as e:                                   # never leave a job "running" forever
            job.state, job.stage, job.message = "failed", "failed", f"Unexpected error: {e}"

    async def slice_prepared(self, job_id: str) -> Job | None:
        """Slice a file that was PREPARED and not sliced (``do_slice=False``), exactly as prepared: the same presets, the same
        overrides, the same plate decision, with no AI asked again. The answer is a NEW job whose result is an ordinary
        sliced one (numbers, G-code, the post-slice checks), which is what the queue accepts. None when this hub no longer
        holds that prepared file (restart, or pruned)."""
        src = self.jobs.get(job_id)
        r = src.result if src else None
        st = getattr(r, "_stage", None)
        if r is None or r.status != "prepared" or st is None or not Path(str(r.adapted_path)).is_file():
            return None
        job = Job(id=uuid.uuid4().hex[:12], created=time.time(), printer_id=src.printer_id)
        job.workdir = src.workdir
        self.jobs[job.id] = job
        self._prune()

        def note(step: str, detail: str = "") -> None:
            job.stage, job.message = step, detail
            job.steps = job.steps + [{"step": step, "detail": detail}]
        fresh = SimpleNamespace(**{**st.__dict__, "note": note, "steps": list(job.steps)})

        async def run() -> None:
            job.state = "running"
            try:
                job.result = await self.engine()._slice_stage(fresh)
                job.state = "done" if job.result.ok else "failed"
                job.stage, job.message = job.state, job.result.headline
            except asyncio.CancelledError:
                job.state, job.stage, job.message = "failed", "failed", "The hub stopped before this finished."
                raise
            except Exception as e:
                job.state, job.stage, job.message = "failed", "failed", f"Unexpected error: {e}"
        t = asyncio.create_task(run())
        self._tasks.add(t)
        t.add_done_callback(self._tasks.discard)
        return job

    async def set_copies(self, job_id: str, count: int | None, *, gap_mm: float | None = None,
                         scale: float = 1.0) -> dict[str, Any] | None:
        """``AdaptEngine.set_copies`` for the prepared result of a job. None when this hub no longer holds that file."""
        job = self.jobs.get(job_id)
        return await self.engine().set_copies(job.result if job else None, count, gap_mm=gap_mm, scale=scale)

    def _prune(self) -> None:
        while len(self.jobs) > KEEP_JOBS:
            old = min((j for j in self.jobs.values() if j.state in ("done", "failed")), key=lambda j: j.created,
                      default=None)
            if old is None:
                return
            del self.jobs[old.id]
            root = (paths.data_dir() / "adapt").resolve()
            if old.workdir:
                wp = Path(old.workdir).resolve()
                if root in wp.parents:
                    shutil.rmtree(wp, ignore_errors=True)

    async def close(self) -> None:
        for t in list(self._tasks):
            t.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
