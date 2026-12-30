"""Job layer between the HTTP routes and the CAD pieces: options, designs, revisions, exports, print time.

Nothing here imports the kernel (``worker.py`` hosts it) and nothing here talks to a printer. A "printer" is a hub
printer ENTRY used only to find its bed and its slicer profiles. The only side effects are files under the hub's own
data directory and, for print time, a slice through ``SlicerService`` (which writes under its own).

PRINT TIME COMES FROM THE SLICER OR NOT AT ALL. There is no formula in this file. With no slicer, no profile for the
printer, or a failed slice, the answer is "unknown" with the reason; an invented time is worse than none.
"""
from __future__ import annotations

import asyncio
import base64
import io
import json
import logging
import math
import re
import shutil
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Awaitable, Any, Callable

from .. import hostos
from ..slicer import runner
from ..slicer.service import RequestError
from . import ai as ai_mod
from . import checks, options as opt, schema
from .schema import Part, PartError
from .shapes.catalogue import CATALOGUE
from .store import GEOMETRY_FILES, MESH_GEOMETRY_FILES, DesignStore, StoreError, now_iso
from .worker import KernelUnavailable

log = logging.getLogger("printerpilot.cad")

KEEP_JOBS = 50
THUMB_BUDGET_BYTES = 450_000      # the relay closes a connection on a message over 1 MB, and the answer is sealed and wrapped
MAX_REPICKS = 4          # build, drop failures, re-pick: at most this many rounds
GEOMETRY = {"step": "geometry.step", "stl": "geometry.stl", "3mf": "geometry.3mf", "glb": "geometry.glb"}
LIMITS = checks.Limits()


def kernel_status() -> dict[str, Any]:
    """For /v1/health. Deliberately does NOT import the kernel (seconds, hundreds of MB): it reads the package metadata of the
    environment the hub will actually USE (the kernel the installer placed, a developer's override, or the hub's own), which are
    different environments on every real install. ``ok`` means "installed and the tested version". ``install`` is what a
    customer may be told about getting it (see ``kernel_pack.status``)."""
    from . import interpreter, kernel_pack
    python, how = interpreter.resolve()
    if how == "fallback":
        v: str | None = kernel_pack.hub_env_kernel_version()
    else:
        v = kernel_pack.kernel_version_at(python)
    return {"ok": v == schema.KERNEL_PIN, "kernel": v, "pinned": schema.KERNEL_PIN, "install": kernel_pack.status()}


class CadError(RequestError):
    """Same shape as the slicer's, so one handler in the server covers both."""


def _time_from_gcode_header(gcode_path: str | None) -> int | None:
    """The total the slicer itself wrote at the top of its G-code, for when ``SliceResult.predicted_time_s`` is empty.

    WHY THIS EXISTS. ``runner.parse_gcode_metrics`` reads only the footer line ``; estimated printing time (normal mode)``.
    OrcaSlicer 2.4.2 does not write that line; it writes ``; model printing time: 6h 29m 54s; total estimated time: 6h 36m
    11s`` in the HEADER, so against the real binary ``predicted_time_s`` is always None (found running the user's desk-tidy
    brief through the real Orca; the slicer's own tests use a fake that writes the footer form). This reads the slicer's own
    number rather than estimating one. Once the runner reads the header too, this function is never reached and can be
    deleted."""
    if not gcode_path:
        return None
    try:
        with open(gcode_path, "rb") as f:
            head = f.read(8192).decode("utf-8", "replace")
    except OSError:
        return None
    m = re.search(r"^; (?:model printing time:[^;\n]*; )?total estimated time:\s*([^\n]+)$", head, re.M)
    return runner.parse_time_s(m.group(1)) if m else None


def _released_words(released: list[str]) -> str:
    """" The wall thickness of 'tray1' no longer follows 'wall'." for the history, or nothing."""
    return "".join(f" {w[:1].upper()}{w[1:]}." for w in released)


def _variables_extra(doc: Any, problems: list[dict[str, str]]) -> dict[str, Any]:
    """On a refusal, the design's variables with the sentence about each one, so the editor can mark the one at fault."""
    view = schema.variables_view(doc, problems) if isinstance(doc, dict) else []
    return {"variables": view} if view else {}


def _fmt(x: float) -> str:
    return f"{x:g}"


@dataclass
class GeneratedCheck:
    res: dict[str, Any]          # the worker's answer: metrics, files, stamp
    ev: dict[str, Any]           # checks.evaluate of those metrics: ready, checks, summary
    scratch: Path                # where the printable files are until they are stored or thrown away
    bed_why: str | None = None

    def discard(self) -> None:
        hostos.rmtree(self.scratch, ignore_errors=True)


@dataclass
class CadJob:
    id: str
    created: float
    kind: str = "print_time"
    state: str = "queued"                 # queued | running | done | failed
    message: str = ""
    items: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {"job_id": self.id, "kind": self.kind, "state": self.state, "message": self.message,
                "elapsed_s": round(time.time() - self.created, 1), "items": self.items}


class CadService:
    def __init__(self, root: Path, kernel: Any, *, slicer: Callable[[], Any] | None = None,
                 bed_lookup: Callable[[dict[str, Any]], tuple[checks.Bed | None, str | None]] | None = None,
                 preset_choice: Callable[[dict[str, Any]], tuple[dict[str, Any] | None, str | None]] | None = None,
                 mirror: Callable[[str, str, Path], None] | None = None,
                 model_file: Callable[[str], tuple[Path, str]] | None = None,
                 loaded: Callable[[dict[str, Any]], Awaitable[list[dict[str, Any]]]] | None = None,
                 poll_s: float = 0.5):
        self.root = Path(root)
        # A Library model's id -> (its file, its name in the Library), for a design that STARTS FROM A MODEL ("Change this model").
        # Raises an error with ``status``/``reason``/``fix`` for a model that is not there. None: this hub cannot start from one.
        self._model_file = model_file
        # A printer's loaded reels right now (``Printer.materials``), for a LOGO to put each colour on the head whose reel is
        # nearest. Read only, never sent anything. None (tests, scripts): a logo numbers its colours 1, 2, 3 and says so.
        self._loaded = loaded
        self.kernel = kernel
        self.store = DesignStore(self.root / "designs")
        self._slicer = slicer
        # WHERE A DESIGN GOES SO THE CUSTOMER CAN SEE IT. A design's geometry lives in this store, under `~/.local/share`,
        # which is hidden -- so until this callback existed, the one model the customer made themselves was the one model
        # missing from the folder they look in. `server._cad` wires it to `folder.place_design`.
        #
        # OPTIONAL, AND THE DEFAULT IS OFF, deliberately: this service is constructed directly by many tests and
        # by the CAD scripts, none of which has a customer folder, and a design that fails to build because a
        # folder could not be written would be the mirror breaking the thing it mirrors.
        self._mirror = mirror
        self._bed_lookup = bed_lookup or self._default_bed
        self._preset_choice = preset_choice or self._default_presets
        self.poll_s = poll_s
        self.jobs: dict[str, CadJob] = {}
        self._tasks: set[asyncio.Task] = set()
        self._thumb_task: asyncio.Task | None = None

    # --------------------------------------------------------------------------- into the customer's own folder
    async def _mirror_revision(self, design_id: str, name: str, rev_id: str) -> None:
        """Put the 3MF this revision just built into the customer's PrinterPilot folder.

        AFTER the commit, never instead of part of it: the revision is already published and immutable by the
        time this runs, so the design exists whatever happens here.

        A FAILURE IS LOGGED AND DOES NOT PROPAGATE, and that is the one judgement in this method. The design is
        safely in the store; raising would turn "your design is built but is not in your folder yet" into "your
        design failed", which is a worse and less true answer. It is not swallowed silently -- the hub log names
        the design and the reason -- and the next revision tries again, because `place_design` publishes when the
        folder has no file for this design.
        """
        if self._mirror is None:
            return
        try:
            src = self.store.file(design_id, rev_id, "3mf")
        except StoreError as e:
            log.warning("design %s: no 3MF to put in your PrinterPilot folder (%s)", design_id, e)
            return
        try:
            await asyncio.to_thread(self._mirror, design_id, name, src)
        except Exception as e:                       # noqa: BLE001 -- see the docstring: never fail the build
            log.warning("design %s: could not be put in your PrinterPilot folder (%s: %s)",
                        design_id, type(e).__name__, e)

    # ------------------------------------------------------------------------------------------ the printer
    def _default_bed(self, entry: dict[str, Any]) -> tuple[checks.Bed | None, str | None]:
        """The bed from the slicer's own machine profile for this printer: the same source the adapt flow uses."""
        name = entry.get("name") or entry.get("id") or "printer"
        sl = self._slicer() if self._slicer else None
        if sl is None:
            return None, f"I have no slicer profiles to read the {name}'s bed from."
        try:
            store = sl.profiles()
            machines = store.presets_for(entry).get("machine") or []
            if not machines:
                return None, f"I do not have slicing profiles for the {name} yet, so I do not know its bed."
            pick = next((m for m in machines if str(m.get("printer_variant")) == "0.4"), machines[0])
            bed = checks.bed_from_settings(store.resolve(pick["vendor"], "machine", pick["name"]).settings, name)
        except Exception as e:
            return None, f"I could not read the {name}'s bed from the slicer profiles ({type(e).__name__})."
        return (bed, None) if bed else (None, f"The slicer profile for the {name} does not say how big its bed is.")

    def _default_presets(self, entry: dict[str, Any]) -> tuple[dict[str, Any] | None, str | None]:
        sl = self._slicer() if self._slicer else None
        if sl is None:
            return None, "I cannot tell you the print time without the slicer."
        name = entry.get("name") or "printer"
        try:
            p = sl.presets_for(entry)
        except Exception as e:
            return None, f"I could not read the slicer profiles for the {name} ({type(e).__name__})."
        machines = p.get("machine") or []
        if not machines:
            return None, f"I do not have slicing profiles for the {name}, so I cannot tell you the print time."
        m = next((x for x in machines if str(x.get("printer_variant")) == "0.4"), machines[0])
        proc = [x for x in p.get("process", []) if x.get("compatible") == "yes"]
        process = next((x for x in proc if re.match(r"^0\.20\s*(mm)?\s*Standard", x["name"])), None) or \
            next((x for x in proc if "0.20" in x["name"]), None)
        fil = [x for x in p.get("filament", []) if x.get("compatible") == "yes"]
        fil = sorted(fil, key=lambda x: (0 if "Generic PLA" in x["name"] else 1, x["name"]))
        filament = next((x for x in fil if "PLA" in x["name"]), None)
        if not process or not filament:
            return None, (f"I could not find a standard 0.2 mm profile and a PLA filament for the {name} in the "
                          "slicer, so I cannot tell you the print time.")
        return {"vendor": m["vendor"], "machine": m["name"], "process": process["name"],
                "filament": filament["name"]}, None

    def bed_for(self, entry: dict[str, Any] | None) -> tuple[checks.Bed | None, str | None]:
        if entry is None:
            return None, "No printer was named, so I do not know the bed size."
        return self._bed_lookup(entry)

    # ------------------------------------------------------------------------------------------ the kernel
    async def _build(self, part_doc: dict[str, Any], assets_dir: Path | None, out: dict[str, str],
                     heads: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        req = {"cmd": "build", "part": part_doc, "assets_dir": str(assets_dir) if assets_dir else None,
               "min_wall": LIMITS.measure_wall_mm, "out": out}
        if heads:
            req["heads"] = heads
        try:
            res = await self.kernel.run(req)
        except KernelUnavailable as e:
            raise CadError(503, e.reason, e.fix) from None
        if res.get("ok"):
            return res
        err = res.get("error") or {}
        if res.get("unavailable"):
            raise CadError(503, err.get("reason", "The design engine is not available."), err.get("fix", ""))
        if res.get("internal"):
            raise CadError(500, err.get("reason", "The design engine failed."), "", detail=err.get("detail"))
        extra = {"problems": err["problems"]} if err.get("problems") else {}
        if err.get("step"):
            extra["step"] = err["step"]
        raise CadError(422, err.get("reason", "This part could not be built."),
                       "Change the step named above and try again.", **extra)

    def status(self) -> dict[str, Any]:
        return {**kernel_status(), "designs": self.store.count()}

    # ------------------------------------------------------------------------------------------ the shape catalogue
    def shapes(self) -> dict[str, Any]:
        """Every shape the hub can start a design from, with each one's settings, units and ranges. Pure data: it never
        loads the kernel, so the picker works even while the engine is busy or being installed."""
        return CATALOGUE.describe()

    @staticmethod
    def shape_part(kind: str, params: Any, name: str = "Preview") -> dict[str, Any]:
        return {"schema": schema.SCHEMA_VERSION, "name": name,
                "ops": [{"id": "body", "op": "shape", "kind": kind, "params": params if params is not None else {}}]}

    async def preview(self, kind: Any, params: Any) -> tuple[bytes, dict[str, Any]]:
        """A light mesh of one shape with the given settings, for the live view while a customer drags a slider. Nothing is
        saved and nothing is measured: the answer is a picture, not a verdict. A setting out of range, or a combination the
        shape cannot take, is refused in plain English by the same checks a real build uses."""
        if not isinstance(kind, str) or kind not in CATALOGUE:
            raise CadError(404, "I do not have a shape by that name.", "Pick one from the shape list.")
        doc = self.shape_part(kind, params)
        try:
            schema.parse(doc)                                  # pure, quick, and the same words as a real build
        except PartError as e:
            raise CadError(422, e.reason, "Change the setting named above.", problems=e.problems) from None
        out = self.root / "previews" / f"{uuid.uuid4().hex}.stl"
        try:
            try:
                res = await self.kernel.run({"cmd": "preview", "part": doc, "out": str(out)})
            except KernelUnavailable as e:
                raise CadError(503, e.reason, e.fix) from None
            if not res.get("ok"):
                err = res.get("error") or {}
                if res.get("unavailable"):
                    raise CadError(503, err.get("reason", "The design engine is not available."), err.get("fix", ""))
                raise CadError(500 if res.get("internal") else 422, err.get("reason", "This could not be built."),
                               "Try different numbers.")
            return out.read_bytes(), res["preview"]
        finally:
            await asyncio.to_thread(hostos.unlink, out, missing_ok=True)

    async def preview_part(self, part_doc: Any, design_id: Any = None) -> tuple[bytes, dict[str, Any]]:
        """A light mesh of a WHOLE step list, built but not saved: the live view while a customer edits the steps of a
        design (plan slice E1). Nothing is stored, measured or checked for printability; that is what "Build it" (a
        revision) is for. ``design_id`` lends the design's uploaded pictures to an emboss-a-picture step.

        A step that cannot be built is refused in plain English with the step's id in ``step``, so the editor can point
        at the one that broke."""
        if not isinstance(part_doc, dict):
            raise CadError(422, "Send the steps to preview as a part.", "Pass part: {schema, name, ops}.")
        try:
            schema.parse(part_doc)
        except PartError as e:
            raise CadError(422, e.reason, "Fix the steps named above.", problems=e.problems,
                           **_variables_extra(part_doc, e.problems)) from None
        assets: Path | None = None
        if design_id is not None:
            try:
                assets = self.store.assets_dir(design_id) if isinstance(design_id, str) else None
            except StoreError:
                assets = None
            if assets is None:
                raise CadError(404, "There is no design by that id.", "Open the design again.")
        out = self.root / "previews" / f"{uuid.uuid4().hex}.stl"
        out.parent.mkdir(parents=True, exist_ok=True)
        try:
            try:
                res = await self.kernel.run({"cmd": "preview", "part": part_doc, "out": str(out),
                                             "assets_dir": str(assets) if assets else None})
            except KernelUnavailable as e:
                raise CadError(503, e.reason, e.fix) from None
            if not res.get("ok"):
                err = res.get("error") or {}
                if res.get("unavailable"):
                    raise CadError(503, err.get("reason", "The design engine is not available."), err.get("fix", ""))
                extra = {"step": err["step"]} if err.get("step") else {}
                raise CadError(500 if res.get("internal") else 422, err.get("reason", "This could not be built."),
                               "Change the step named above.", **extra)
            return out.read_bytes(), {**res["preview"], "variables": schema.variables_view(part_doc)}
        finally:
            await asyncio.to_thread(hostos.unlink, out, missing_ok=True)

    def _thumb_dir(self) -> Path:
        return self.root / "shape-thumbs" / f"{CATALOGUE.describe()['version']}-{kernel_status().get('kernel') or 'none'}"

    async def thumbnails(self, ids: list[str] | None = None) -> dict[str, Any]:
        """The pictures for the shape picker: each shape at its defaults, as a light STL. They are built once per catalogue
        and kernel version, in the background, and cached on disk; until they are all there this returns what is ready and
        how many are still coming, and the app asks again. A shape that cannot be built is listed under ``failed`` with the
        reason, never silently left out.

        ONE ANSWER MUST FIT THROUGH THE RELAY. A phone away from home reaches the Mac through a relay that closes the
        connection on any message over 1 MB, so an answer is capped at ``THUMB_BUDGET_BYTES`` of text. Ask for the shapes
        you want by ``ids``; what is ready but did not fit is named in ``more``, and the app asks for it next."""
        d = self._thumb_dir()
        failed_file = d / "failed.json"
        failed = json.loads(failed_file.read_text()) if failed_file.is_file() else {}
        have = {s.id for s in CATALOGUE.shapes if (d / f"{s.id}.stl").is_file()}
        todo = [s.id for s in CATALOGUE.shapes if s.id not in have and s.id not in failed]
        if todo and (self._thumb_task is None or self._thumb_task.done()):
            self._thumb_task = asyncio.create_task(self._build_thumbnails(d, todo))
            self._tasks.add(self._thumb_task)
            self._thumb_task.add_done_callback(self._tasks.discard)
        wanted = [s.id for s in CATALOGUE.shapes if s.id in have and (ids is None or s.id in ids)]
        thumbs: list[dict[str, str]] = []
        more: list[str] = []
        used = 0
        for sid in wanted:
            text = base64.b64encode((d / f"{sid}.stl").read_bytes()).decode("ascii")
            if thumbs and used + len(text) > THUMB_BUDGET_BYTES:
                more.append(sid)
                continue
            thumbs.append({"id": sid, "stl": text})
            used += len(text)
        # Lists of {id, ...}, never an object keyed by shape id: a client that converts snake_case keys to camelCase
        # (the app does, for every other answer) would also rewrite "spur_gear" into "spurGear" and lose the shape.
        return {"version": CATALOGUE.describe()["version"], "pending": len(todo),
                "failed": [{"id": sid, "reason": why} for sid, why in sorted(failed.items())], "thumbs": thumbs, "more": more}

    async def _build_thumbnails(self, d: Path, todo: list[str]) -> None:
        d.mkdir(parents=True, exist_ok=True)
        failed_file = d / "failed.json"
        failed = json.loads(failed_file.read_text()) if failed_file.is_file() else {}
        for i in range(0, len(todo), 6):                       # small batches, so a live preview is never kept waiting long
            batch = todo[i:i + 6]
            items = [{"id": sid, "part": self.shape_part(sid, {}, CATALOGUE.by_id[sid].name),
                      "out": str(d / f"{sid}.stl")} for sid in batch]
            try:
                res = await self.kernel.run({"cmd": "thumbnails", "items": items})
            except KernelUnavailable:
                return                                         # no engine installed: nothing is wrong with the shapes, ask again later
            except Exception as e:
                res = {"ok": False, "error": {"reason": f"The design engine failed while drawing this ({type(e).__name__})."}}
            if res.get("unavailable"):
                return
            if not res.get("ok"):
                # A batch that timed out or killed the worker. Recorded as failed for THIS version, so a shape that hangs the
                # engine costs one wait, not one on every poll for ever. The picker shows its category symbol instead.
                why = (res.get("error") or {}).get("reason") or "The design engine could not draw this."
                for sid in batch:
                    failed[sid] = why
                failed_file.write_text(json.dumps(failed))
                continue
            for sid, r in res["results"].items():
                if not r.get("ok"):
                    failed[sid] = r.get("reason", "It could not be built.")
            failed_file.write_text(json.dumps(failed))

    # ------------------------------------------------------------------------------------------ options
    def _option_dir(self) -> Path:
        p = self.root / "option-sets"
        p.mkdir(parents=True, exist_ok=True)
        return p

    async def options(self, brief_doc: Any, entry: dict[str, Any] | None) -> dict[str, Any]:
        try:
            brief = opt.parse_brief(brief_doc)
        except opt.BriefError as e:
            raise CadError(422, e.reason, "Fix the brief and ask again.") from None
        bed, bed_note = self.bed_for(entry)          # (None, why) when no printer was named or its bed is unreadable
        bed_t = (bed.width_mm, bed.depth_mm, bed.height_mm) if bed else None
        # THE GENERATOR CHOOSES FROM ESTIMATES AND NEVER SEES A BUILD, so a design can come back that the checker then
        # fails (it did, and the variety rule favoured the odd shape because it is the "different" one). An option that
        # cannot be printed is not an option: build what was picked, drop anything with a failed check, and pick again
        # from what is left, until every one offered passes or the choices run out.
        banned: set[tuple] = set()
        kept: dict[tuple, tuple[Any, dict[str, Any], dict[str, Any]]] = {}
        for _ in range(MAX_REPICKS):
            gen = opt.generate(brief, bed_t, banned)
            failed = False
            for c in gen.candidates:
                k = opt.axes_key(c.axes)
                if k in kept:
                    continue
                res = await self._build(c.doc, None, {})
                ev = checks.evaluate(res["metrics"], bed)
                if any(x["status"] == checks.FAIL for x in ev["checks"]):
                    banned.add(k)
                    failed = True
                else:
                    kept[k] = (c, res["metrics"], ev)
            if not failed:
                break
        else:                                                            # ran out of tries: offer only what passed
            gen = opt.generate(brief, bed_t, banned)
            gen.candidates = [c for c in gen.candidates if opt.axes_key(c.axes) in kept]
        if banned:
            gen.notes = gen.notes + [f"I dropped {len(banned)} design{'s' if len(banned) != 1 else ''} that I built and "
                                     "found would not print, and chose others instead."]
        built: list[dict[str, Any]] = []
        for n, c in enumerate(gen.candidates, 1):
            _, m, ev = kept[opt.axes_key(c.axes)]
            built.append({"n": n, "title": c.doc["name"], "part": c.doc, "axes": c.axes,
                          "match_score": round(c.quality, 3), "dimensions_mm": [round(x, 1) for x in m["size_mm"]],
                          "volume_cm3": round(m["volume_mm3"] / 1000, 2), "ready": ev["ready"],
                          "summary": ev["summary"], "checks": ev["checks"], "metrics": m,
                          "matches": self._matches(brief, c.doc),
                          "print_time": checks.time_answer(None, brief.max_print_hours,
                                                           "Not measured yet. Ask for the print time and the slicer "
                                                           "will work it out for this design.")})
        self._highlights(built)
        sid = "os-" + uuid.uuid4().hex[:10]
        out = {"option_set": sid, "created_at": now_iso(), "brief": brief.to_dict(), "printer": (entry or {}).get("id"),
               "bed": bed.to_dict() if bed else None, "notes": gen.notes + ([bed_note] if bed_note else []),
               "designs_considered": gen.considered, "options": built}
        (self._option_dir() / f"{sid}.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
        return out

    def get_options(self, sid: str) -> dict[str, Any]:
        if not re.fullmatch(r"os-[0-9a-f]{10}", sid or ""):
            raise CadError(404, "No such set of options.")
        p = self._option_dir() / f"{sid}.json"
        if not p.is_file():
            raise CadError(404, "No such set of options.")
        return json.loads(p.read_text(encoding="utf-8"))

    # ------------------------------------------------------- several GENERATED designs, held until one is chosen
    # A generated option has no part description to rebuild it from -- it is a script's output, measured. So the
    # geometry that was CHECKED is the geometry that is kept, and the one the customer picks is stored from exactly
    # those bytes. Re-running the script when they choose would mean storing something that was never the thing
    # they were shown.
    def _generated_option_dir(self, sid: str, n: int) -> Path:
        return self._option_dir() / sid / f"option-{int(n)}"

    async def save_generated_options(self, items: list[dict[str, Any]], *, request: str, entry: dict[str, Any] | None,
                                     info: dict[str, Any], notes: list[str]) -> dict[str, Any]:
        """Hold several CHECKED generated designs as a set the customer can choose from. Refuses any that failed its
        checks, for the same reason ``commit_generated`` does: the gate is here as well as in the caller."""
        bad = next((it for it in items if not it["chk"].ev["ready"]), None)
        if bad is not None:
            raise CadError(500, "A design that failed its printability checks was about to be offered as an option.",
                           "", detail=bad["chk"].ev["summary"])
        bed, bed_note = self.bed_for(entry) if entry else (None, None)
        sid = "os-" + uuid.uuid4().hex[:10]
        (self._option_dir() / sid).mkdir(parents=True)
        built: list[dict[str, Any]] = []
        try:
            for n, it in enumerate(items, 1):
                chk, m = it["chk"], it["chk"].res["metrics"]
                await asyncio.to_thread(hostos.move, chk.scratch, self._generated_option_dir(sid, n))
                built.append({"n": n, "title": it["title"], "approach": it["approach"], "pieces": it["pieces"],
                              "script": it["script"], "dimensions_mm": [round(x, 1) for x in m["size_mm"]],
                              "volume_cm3": round(m["volume_mm3"] / 1000, 2), "ready": chk.ev["ready"],
                              "summary": chk.ev["summary"], "checks": chk.ev["checks"], "metrics": m,
                              "measured": it["profile"], "stamp": chk.res["stamp"],
                              "print_time": checks.time_answer(None, None, "Not measured yet. Ask for the print time "
                                                               "and the slicer will work it out for this design.")})
        except BaseException:
            await asyncio.to_thread(hostos.rmtree, self._option_dir() / sid, ignore_errors=True)
            raise
        out = {"option_set": sid, "kind": "generated", "created_at": now_iso(), "request": request[:300],
               "printer": (entry or {}).get("id"), "bed": bed.to_dict() if bed else None, "bed_note": bed_note,
               "notes": notes + ([bed_note] if bed_note else []), "ai": info, "options": built}
        try:
            (self._option_dir() / f"{sid}.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
        except BaseException:
            # Geometry with no record of what it is cannot be offered or chosen; it would just sit on the disk.
            await asyncio.to_thread(hostos.rmtree, self._option_dir() / sid, ignore_errors=True)
            raise
        return out

    def _generated_option(self, sid: str, n: Any) -> tuple[dict[str, Any], dict[str, Any]]:
        sets = self.get_options(sid)
        if sets.get("kind") != "generated":
            raise CadError(409, "Those options are catalogue shapes, not designs I wrote.",
                           "Start one with option_set and option instead.")
        row = next((o for o in sets["options"] if o["n"] == n), None)
        if row is None:
            raise CadError(404, f"That set of options has no option {n!r}.",
                           f"Choose a number from 1 to {len(sets['options'])}.")
        if not self._generated_option_dir(sid, row["n"]).is_dir():
            raise CadError(409, "That option has already been used or cleared away, so I no longer have the exact "
                           "part you were shown.", "Ask for designs again.")
        return sets, row

    async def commit_generated_option(self, sid: str, n: Any, entry: dict[str, Any] | None) -> dict[str, Any]:
        """Store the option the customer chose, from the bytes that were checked. The rest of the set is thrown away:
        they were never designs, and keeping them would grow without bound."""
        sets, row = self._generated_option(sid, n)
        chk = GeneratedCheck({"metrics": row["metrics"], "stamp": row["stamp"]}, {"ready": row["ready"],
                             "checks": row["checks"], "summary": row["summary"]},
                             self._generated_option_dir(sid, row["n"]), sets.get("bed_note"))
        ai = {"route": "generated", "title": row["title"], "summary": row["approach"],
              "chosen_from": {"option_set": sid, "option": row["n"], "of": len(sets["options"])}}
        view = await self.commit_generated(chk, name=row["title"], script=row["script"], pieces=row["pieces"],
                                          intent=str(sets.get("request") or "")[:300], ai=ai, entry=entry)
        self.discard_generated_options(sid)
        return view

    def generated_option_model(self, sid: str, n: Any) -> Path:
        """The STL of one held option, so a screen can SHOW the choice before it is made. Read-only: the bytes that were
        checked, exactly as they will be stored if this one is chosen. Gone once the set is chosen from or discarded."""
        _, row = self._generated_option(sid, n)
        stl = self._generated_option_dir(sid, row["n"]) / GEOMETRY["stl"]
        if not stl.is_file():
            raise CadError(409, "That option has already been used or cleared away, so I no longer have its model.",
                           "Ask for designs again.")
        return stl

    def discard_generated_options(self, sid: str) -> dict[str, Any]:
        """Throw away the staged geometry of a generated set. The record of what was offered stays, so a later reader
        can see what the customer was shown; only the parts nobody chose go."""
        if not re.fullmatch(r"os-[0-9a-f]{10}", sid or ""):
            raise CadError(404, "No such set of options.")
        hostos.rmtree(self._option_dir() / sid, ignore_errors=True)
        return {"discarded": sid}

    @staticmethod
    def _matches(brief: opt.Brief, doc: dict[str, Any]) -> list[str]:
        """How each thing asked for is met, from the part's own numbers."""
        out: list[str] = []
        by_id = {o["id"]: o for o in doc["ops"]}
        slot = by_id.get("slot")
        if slot and brief.paper:
            ix, iy = slot["size"][0] - 2 * slot["wall"], slot["size"][1] - 2 * slot["wall"]
            out.append(f"{brief.paper} paper is {_fmt(opt.PAPER_MM[brief.paper][0])} mm wide and stands in a "
                       f"{_fmt(round(ix, 1))} mm slot that is {_fmt(round(iy, 1))} mm deep, room for up to about "
                       f"{int(iy / opt.SHEET_MM // 10 * 10)} sheets.")
        pot = by_id.get("pot")
        if pot and brief.pens:
            n = pot["sides"]
            r = pot["outer_diameter"] / 2 - (pot["wall"] if n == 0 else pot["wall"] / math.cos(math.pi / n))
            area = math.pi * r * r if n == 0 else 0.5 * n * r * r * math.sin(2 * math.pi / n)
            if "pot_divider" in by_id:
                area *= 0.87
            fits = int(area * opt.PEN_PACKING / (math.pi * (brief.pen_diameter_mm / 2) ** 2))
            out.append(f"The pen pot is {_fmt(round(pot['outer_diameter'], 1))} mm across and "
                       f"{_fmt(pot['height'])} mm tall"
                       + (" with two sections" if "pot_divider" in by_id else "")
                       + f", and holds about {fits} pens {_fmt(brief.pen_diameter_mm)} mm wide (you asked for "
                       f"{brief.pens}).")
        notes = by_id.get("notes")
        if notes and brief.note_mm:
            ix, iy = notes["size"][0] - 2 * notes["wall"], notes["size"][1] - 2 * notes["wall"]
            out.append(f"The note tray is {_fmt(round(ix, 1))} x {_fmt(round(iy, 1))} mm inside for "
                       f"{_fmt(brief.note_mm[0])} x {_fmt(brief.note_mm[1])} mm notes"
                       + (", with a finger scoop at the front." if "notes_scoop" in by_id else "."))
        return out

    @staticmethod
    def _highlights(built: list[dict[str, Any]]) -> None:
        """What each option is best at, from the measured numbers. Only claimed where it is actually the extreme."""
        if len(built) < 2:
            return
        def area(o): return o["dimensions_mm"][0] * o["dimensions_mm"][1]
        for key, label, fmt in (
                ("volume_cm3", "Uses the least plastic", lambda o: f"{o['volume_cm3']:g} cm³"),
                ("area", "Takes the least desk space", lambda o: f"{o['dimensions_mm'][0]:g} x {o['dimensions_mm'][1]:g} mm"),
                ("height", "Is the lowest", lambda o: f"{o['dimensions_mm'][2]:g} mm tall")):
            val = {"volume_cm3": lambda o: o["volume_cm3"], "area": area, "height": lambda o: o["dimensions_mm"][2]}[key]
            best = min(built, key=lambda o: (val(o), o["n"]))
            if sum(1 for o in built if val(o) == val(best)) == 1:
                best.setdefault("highlights", []).append(f"{label}: {fmt(best)}.")
        for o in built:
            o.setdefault("highlights", [])

    # ------------------------------------------------------------------------------------------ designs
    def _revision_view(self, design_id: str, rev_id: str, entry: dict[str, Any] | None = None) -> dict[str, Any]:
        r = self.store.revision(design_id, rev_id)
        head, _ = self.store.head(design_id)
        rec, ck = r["record"], r.get("checks") or {}
        m = ck.get("metrics")
        bed_note = None
        pieces = (r["features"].get("generated") or {}).get("pieces")      # a generated design that is several pieces by design
        if entry is not None and m:
            bed, bed_note = self.bed_for(entry)
            ev = checks.evaluate(m, bed, expect_pieces=pieces)
        else:
            ev = ck.get("evaluation") or {"ready": False, "checks": [], "summary": "Not checked."}
            bed = None
        base = f"/v1/cad/designs/{design_id}/revisions/{rev_id}/export?format="
        log = ck.get("build_log") or []
        notes = list((log[0].get("notes") if log and isinstance(log[0], dict) else None) or [])
        return {"design": design_id, "revision": rev_id, "seq": rec.get("seq"), "parent": rec.get("parent"),
                "notes": notes,
                "created_at": rec.get("created_at"), "source": rec.get("source"), "intent": rec.get("intent"),
                "is_head": rev_id == head, "name": r["features"].get("name"), "part": r["features"],
                "dimensions_mm": [round(x, 1) for x in m["size_mm"]] if m else None,
                "volume_cm3": round(m["volume_mm3"] / 1000, 2) if m else None,
                "ready": ev["ready"], "summary": ev["summary"] + (f" {bed_note}" if bed_note else ""),
                "checks": ev["checks"], "printer": rec.get("printer") if entry is None else entry.get("id"),
                "bed": bed.to_dict() if bed else None,
                "ai": rec.get("ai"), "stamp": r.get("stamp"),
                "variables": schema.variables_view(r["features"]),
                **({"logo": self._logo_view(m["logo"])} if m and m.get("logo") else {}),
                "files": {f: base + f for f in GEOMETRY if GEOMETRY[f] in r["files"]}}

    @staticmethod
    def _logo_view(info: dict[str, Any]) -> dict[str, Any]:
        """What a logo revision says about its colours: one row per colour (which head prints it, the reel it was matched
        to and how near), the parts and their volumes, and the notes (specks dropped, the smallest printable feature)."""
        return {k: info.get(k) for k in ("source", "mode", "min_feature_mm", "dropped", "colours", "parts", "notes")}

    async def loaded_heads(self, entry: dict[str, Any] | None) -> list[dict[str, Any]] | None:
        """The named printer's loaded reels, as plain dicts, or None when there is no printer or it cannot be read."""
        if entry is None or self._loaded is None:
            return None
        try:
            mats = await self._loaded(entry)
        except Exception as e:                       # noqa: BLE001 -- a printer we cannot read is "not matched", not a failed design
            log.warning("could not read the loaded reels of %s for a logo (%s: %s)", entry.get("id"), type(e).__name__, e)
            return None
        return [{k: m.get(k) for k in ("slot", "tool", "colour_hex", "type", "name")} for m in mats or [] if isinstance(m, dict)]

    async def logo_colours(self, design_id: str, rev: str | None, entry: dict[str, Any] | None) -> dict[str, Any]:
        """A logo revision's colours, which head each was BUILT for, and, when a printer is named, which head each would go
        to on that printer NOW (its reels may have changed). Changing it is a revision: set the step's ``heads``."""
        from . import logo as lg
        view = self.get_revision(design_id, rev)
        info = view.get("logo")
        if not info:
            raise CadError(422, "This design is not a multicolour logo, so it has no colours to match.", "")
        out: dict[str, Any] = {"design": design_id, "revision": view["revision"], "colours": info["colours"],
                               "parts": info["parts"], "notes": info["notes"], "min_feature_mm": info["min_feature_mm"],
                               "change_with": {"type": "set", "values": {f"{view['part']['ops'][0]['id']}.heads":
                                                                     ",".join(str(c["extruder"]) for c in info["colours"])},
                                               "what": "head numbers in colour order, or auto"}}
        if entry is not None:
            heads = await self.loaded_heads(entry)
            rows = lg.plan_heads([c["hex"] for c in info["colours"]], lg.heads_from_materials(heads or []), None) \
                if heads else None
            out["printer"] = entry.get("id")
            out["now"] = rows
            out["now_note"] = (None if heads else
                               f"{entry.get('name') or 'That printer'} has not said what is loaded, so the colours could not "
                               "be matched to its reels.")
            out["differs"] = bool(rows) and [r["extruder"] for r in rows] != [c["extruder"] for c in info["colours"]]
        return out

    def last_printer(self, design_id: str, rev: str | None = None) -> str | None:
        """The printer a revision was last checked against, so an edit that does not name one keeps the same bed."""
        try:
            if rev in (None, "head"):
                rev, _ = self.store.head(design_id)
            return self.store.revision(design_id, rev)["record"].get("printer") if rev else None
        except StoreError:
            return None

    def list_designs(self) -> list[dict[str, Any]]:
        return self.store.summaries()

    def get_design(self, design_id: str) -> dict[str, Any]:
        try:
            m = self.store.manifest(design_id)
            head, note = self.store.head(design_id)
            revs = self.store.revisions(design_id)
        except StoreError as e:
            raise CadError(e.status, e.reason, e.fix) from None
        slim = [{k: r.get(k) for k in ("id", "seq", "parent", "created_at", "source", "intent", "name", "size_mm",
                                       "volume_mm3", "ok", "problem") if k in r} for r in revs]
        return {"id": design_id, "name": m.get("name"), "created_at": m.get("created_at"), "head": head,
                "head_note": note, "revisions": slim}

    def get_revision(self, design_id: str, rev: str | None, entry: dict[str, Any] | None = None) -> dict[str, Any]:
        try:
            if rev in (None, "head"):
                rev, _ = self.store.head(design_id)
                if rev is None:
                    raise StoreError(404, "This design has no revisions yet.")
            return self._revision_view(design_id, rev, entry)
        except StoreError as e:
            raise CadError(e.status, e.reason, e.fix) from None

    def export_file(self, design_id: str, rev: str, fmt: str) -> tuple[Path, str]:
        try:
            p = self.store.file(design_id, rev, fmt)
            name = self.store.manifest(design_id).get("name", design_id)
            seq = self.store.revision(design_id, rev)["record"].get("seq", 0)
        except StoreError as e:
            raise CadError(e.status, e.reason, e.fix) from None
        slug = re.sub(r"[^A-Za-z0-9]+", "-", str(name)).strip("-")[:40] or "design"
        return p, f"{slug}-r{seq}.{fmt}"

    async def add_asset(self, design_id: str, data: bytes) -> dict[str, Any]:
        if not data:
            raise CadError(422, "That file is empty.", "Send the picture again.")
        kind = self._sniff(data)
        try:
            sha = self.store.put_asset(design_id, data)
        except StoreError as e:
            raise CadError(e.status, e.reason, e.fix) from None
        return {"asset": sha, "kind": kind, "bytes": len(data)}

    @staticmethod
    def _sniff(data: bytes) -> str:
        if data[:8] == b"\x89PNG\r\n\x1a\n":
            kind = "png"
        elif data[:3] == b"\xff\xd8\xff":
            kind = "jpeg"
        elif b"<svg" in data[:4096].lower():
            return "svg"
        else:
            raise CadError(422, "I can use PNG, JPEG or SVG pictures, and that file is none of those.",
                           "Send the logo as a PNG, JPEG or SVG.")
        try:
            from PIL import Image
            Image.open(io.BytesIO(data)).load()
        except Exception:
            raise CadError(422, f"That {kind.upper()} picture is damaged or cannot be read.", "Send it again.") from None
        return kind

    async def create_design(self, body: dict[str, Any], entry: dict[str, Any] | None) -> dict[str, Any]:
        part_doc, intent, source = None, body.get("intent"), "customer"
        if body.get("option_set") is not None:
            sets = self.get_options(str(body["option_set"]))
            n = body.get("option")
            opts_ = [o for o in sets["options"] if o["n"] == n]
            if not opts_:
                raise CadError(404, f"That set of options has no option {n!r}.",
                               f"Choose a number from 1 to {len(sets['options'])}.")
            part_doc, source = opts_[0]["part"], "generator"
            intent = intent or f"Started from option {n}: {opts_[0]['title']}."
            entry = entry or None
        elif body.get("from_model") is not None:
            return await self._create_from_model(body, entry)
        elif isinstance(body.get("part"), dict):
            part_doc = body["part"]
            intent = intent or "Started from a part description."
        else:
            raise CadError(422, "Say what to start from: an option (option_set and option), a part, or a model from your "
                           "Library (from_model).", "Pass option_set and option, part, or from_model.")
        try:
            part = schema.parse(part_doc)
        except PartError as e:
            raise CadError(422, e.reason, "Fix the steps named above.", problems=e.problems,
                           **_variables_extra(part_doc, e.problems)) from None
        did = self.store.create(part.name)
        try:
            return await self._commit(did, None, part, intent=str(intent)[:300], source=source,
                                      change={"type": "start"}, entry=entry)
        except BaseException:
            await asyncio.to_thread(hostos.rmtree, self.store.dir(did), ignore_errors=True)       # a design with no revision is not a design
            raise

    async def _create_from_model(self, body: dict[str, Any], entry: dict[str, Any] | None) -> dict[str, Any]:
        """A NEW design whose first step is a model from the customer's Library ("Change this model"). The model's file is
        COPIED into the design (stored by its fingerprint, like a picture), so the design keeps building if the Library file is
        later moved or deleted, and the Library file is only ever read. The first version is built and checked like any other."""
        mid = body.get("from_model")
        if not isinstance(mid, str) or not 0 < len(mid) <= 128:
            raise CadError(422, "Say which model to start from, by its id in your Library.", 'Pass "from_model": <id>.')
        if self._model_file is None:
            raise CadError(503, "This hub cannot start a design from a model you already have.", "Update PrinterPilot on your Mac.")
        try:
            path, lib_name = self._model_file(mid)
        except CadError:
            raise
        except Exception as e:                       # the Library's own plain error, passed through
            raise CadError(getattr(e, "status", 404), getattr(e, "reason", "I cannot find that model in your Library."),
                           getattr(e, "fix", "")) from None
        stem = re.sub(r"\.(stl|3mf)$", "", str(lib_name), flags=re.I).strip() or "Model"
        wanted = body.get("name")
        name = (wanted.strip() if isinstance(wanted, str) and wanted.strip() else stem)[:80]
        data = await asyncio.to_thread(Path(path).read_bytes)
        did = self.store.create(name)
        try:
            try:
                sha = self.store.put_asset(did, data, model=True)
            except StoreError as e:
                raise CadError(e.status, e.reason, e.fix) from None
            doc = {"schema": schema.SCHEMA_VERSION, "name": name,
                   "ops": [{"id": "model", "op": "mesh", "model": sha, "name": stem[:schema.MAX_TEXT], "at": [0.0, 0.0, 0.0],
                            "rotate_z": 0.0, "scale": 1.0}]}
            try:
                part = schema.parse(doc)
            except PartError as e:
                raise CadError(422, e.reason, "", problems=e.problems) from None
            out = await self._commit(did, None, part, intent=f"Started from {stem}, a model in your Library.",
                                     source="customer", change={"type": "start", "from_model": mid}, entry=entry)
            out["from_model"] = mid
            return out
        except BaseException:
            await asyncio.to_thread(hostos.rmtree, self.store.dir(did), ignore_errors=True)       # a design with no revision is not a design
            raise

    async def create_ai_design(self, part: Part, request: str, ai: dict[str, Any], entry: dict[str, Any] | None
                               ) -> dict[str, Any]:
        """A design the AI chose from the catalogue (``ask.design``). Built and checked exactly like a hand-made one;
        the only difference is the record, which says ``source: "ai"`` and carries what the AI chose and why, so the
        customer can see it and ``discard_ai_design`` can tell it apart from work they did themselves."""
        did = self.store.create(part.name)
        try:
            return await self._commit(did, None, part, intent=request.strip()[:300], source="ai",
                                      change={"type": "start"}, entry=entry, ai=ai)
        except BaseException:
            await asyncio.to_thread(hostos.rmtree, self.store.dir(did), ignore_errors=True)       # a design with no revision is not a design
            raise

    # ------------------------------------------------------------------------------------------ generated designs
    async def check_generated(self, step_path: str, pieces: int, entry: dict[str, Any] | None) -> "GeneratedCheck":
        """Measure and check a STEP the sandbox produced, writing the printable files to a scratch directory.

        NOTHING IS STORED HERE. The caller decides, from ``ready``, whether this is shown at all; a part that failed a check
        is handed back to the model to fix and is never a design. Raises ``CadError`` if the engine cannot measure it."""
        scratch = self.root / "generated-scratch" / uuid.uuid4().hex
        scratch.mkdir(parents=True)
        try:
            req = {"cmd": "generated", "step": step_path, "min_wall": LIMITS.measure_wall_mm,
                   "out": {f: str(scratch / name) for f, name in GEOMETRY.items()}}
            try:
                res = await self.kernel.run(req)
            except KernelUnavailable as e:
                raise CadError(503, e.reason, e.fix) from None
            if not res.get("ok"):
                err = res.get("error") or {}
                raise CadError(503 if res.get("unavailable") else 422,
                               err.get("reason", "The design engine could not measure this part."), "")
            bed, bed_why = self.bed_for(entry) if entry else (None, None)
            return GeneratedCheck(res, checks.evaluate(res["metrics"], bed, expect_pieces=pieces), scratch, bed_why)
        except BaseException:
            await asyncio.to_thread(hostos.rmtree, scratch, ignore_errors=True)
            raise

    async def commit_generated(self, chk: "GeneratedCheck", *, name: str, script: str, pieces: int, intent: str,
                               ai: dict[str, Any], entry: dict[str, Any] | None) -> dict[str, Any]:
        """Store a part that PASSED its checks as a design. Refuses one that did not: the gate is here as well as in the
        caller, so no later caller can show a part that failed by forgetting to test ``ready``."""
        if not chk.ev["ready"]:
            raise CadError(500, "A part that failed its printability checks was about to be saved.", "", detail=chk.ev["summary"])
        m = chk.res["metrics"]
        did = self.store.create(name)
        try:
            record = {"name": name, "source": "ai", "intent": intent[:300], "change": {"type": "start"},
                      "printer": (entry or {}).get("id"), "size_mm": m["size_mm"], "volume_mm3": m["volume_mm3"],
                      "ai": ai}
            features = {"schema": schema.SCHEMA_VERSION, "name": name, "ops": [],
                        "generated": {"script": script, "pieces": pieces}}
            rec = self.store.commit(did, parent=None, features=features, record=record,
                                    checks={"metrics": m, "evaluation": chk.ev, "bed_note": chk.bed_why, "build_log": []},
                                    stamp={**chk.res["stamp"], "created_at": now_iso()}, staged=chk.scratch)
        except StoreError as e:
            await asyncio.to_thread(hostos.rmtree, self.store.dir(did), ignore_errors=True)
            raise CadError(e.status, e.reason, e.fix) from None
        except BaseException:
            await asyncio.to_thread(hostos.rmtree, self.store.dir(did), ignore_errors=True)
            raise
        finally:
            await asyncio.to_thread(hostos.rmtree, chk.scratch, ignore_errors=True)
        await self._mirror_revision(did, name, rec["id"])
        view = self._revision_view(did, rec["id"], entry)
        view["previous"] = None
        return view

    def discard_ai_design(self, design_id: str) -> dict[str, Any]:
        """Undo for "ask for a design". Allowed ONLY while the design is still exactly what the AI made: one revision,
        and that revision's source is ``ai``. Once the customer has changed it, it is their work and this refuses."""
        try:
            revs = self.store.revisions(design_id)
            ok = len(revs) == 1 and revs[0].get("ok") and revs[0].get("source") == "ai"
            if not ok:
                raise CadError(409, "That design is not an untouched AI design any more, so I will not delete it from "
                               "here.", "Delete it from your Library if you no longer want it.")
            self.store.discard(design_id)
        except StoreError as e:
            raise CadError(e.status, e.reason, e.fix) from None
        return {"discarded": design_id}

    async def revert(self, design_id: str, to: Any, entry: dict[str, Any] | None) -> dict[str, Any]:
        """Undo for a change: a NEW revision with the older one's steps. History is kept, nothing is deleted, and the
        undo can itself be undone."""
        try:
            head, _ = self.store.head(design_id)
            if head is None:
                raise StoreError(404, "This design has no revisions to go back to.")
            old = self.store.revision(design_id, str(to))
        except StoreError as e:
            raise CadError(e.status, e.reason, e.fix) from None
        try:
            part = schema.parse(old["features"])
        except PartError:
            raise CadError(409, "That version uses steps this version of PrinterPilot does not know, so I cannot go "
                           "back to it.", "Update PrinterPilot first.") from None
        out = await self._commit(design_id, head, part, intent="Went back to an earlier version.", source="customer",
                                 change={"type": "revert", "to": str(to)}, entry=entry)
        out["changed"] = True
        return out

    # ------------------------------------------------------------------------------------------ revising
    @staticmethod
    def _step_words(o: Any) -> str:
        """What a step is, for the history: a catalogue shape by its own name, anything else by its kind of step."""
        if not isinstance(o, dict):
            return "something"
        if o.get("op") == "shape" and o.get("kind") in CATALOGUE:
            return f"the {CATALOGUE.by_id[o['kind']].name.lower()}"
        return schema.OP_LABELS.get(o.get("op"), "something")

    @staticmethod
    def apply_change(part: Part, change: Any) -> tuple[dict[str, Any], str]:
        """-> (new document, a plain sentence for the history). The document is NOT yet validated."""
        if not isinstance(change, dict) or change.get("type") not in ("add", "set", "remove", "replace"):
            raise CadError(422, "A change must say what it is: add steps, set numbers, remove steps, or replace them.",
                           'Use {"type": "add", "ops": [...]}, {"type": "set", "values": {...}}, '
                           '{"type": "remove", "ids": [...]} or {"type": "replace", "ops": [...]}.')
        doc = part.to_dict()
        t = change["type"]
        if t == "replace":
            # THE WHOLE STEP LIST, as the editor now has it (plan E2). A step inserted in the middle, steps reordered,
            # a step's kind changed: all a new VERSION of the same design, where add/set/remove could only express
            # changes at the end and the app had to start a new design for anything else.
            ops = change.get("ops")
            if not isinstance(ops, list) or not ops:
                raise CadError(422, "Replacing the steps needs the new list of steps.", "")
            old = {o["id"]: o for o in doc["ops"]}
            new_ids = [o.get("id") for o in ops if isinstance(o, dict)]
            added = [i for i in new_ids if i not in old]
            removed = [i for i in old if i not in new_ids]
            kept_old = [i for i in old if i in new_ids]
            kept_new = [i for i in new_ids if i in old]
            try:        # compared in the schema's own normal form, so a default left out is not a "change"
                norm = {o["id"]: o for o in schema.parse({**doc, "ops": ops}).to_dict()["ops"]}
            except PartError:
                norm = {o.get("id"): o for o in ops if isinstance(o, dict)}
            changed = [i for i in kept_new if norm.get(i) != old[i]]
            words = []
            if added:
                words.append("added " + ", ".join(map(str, added)))
            if removed:
                words.append("removed " + ", ".join(map(str, removed)))
            if kept_old != kept_new:
                words.append("put the steps in a new order")
            if changed:
                words.append("changed " + ", ".join(map(str, changed)))
            doc["ops"] = ops
            if isinstance(change.get("name"), str) and change["name"].strip():
                doc["name"] = change["name"].strip()[:80]
            for key in ("variables", "links"):          # M4-1: a newer editor sends its variables and links with the steps
                if key in change:
                    if change[key] != doc.get(key):
                        words.append(f"changed the {key}")
                    doc[key] = change[key]
            return doc, ((("; ".join(words)) or "Saved the steps unchanged").capitalize() + ".")
        if t == "add":
            ops = change.get("ops")
            if not isinstance(ops, list) or not ops:
                raise CadError(422, "Adding steps needs a list of steps.", "")
            doc["ops"] = doc["ops"] + ops
            what = ", ".join(CadService._step_words(o) for o in ops)
            return doc, f"Added {what}."
        if t == "set":
            vals = change.get("values")
            if not isinstance(vals, dict) or not vals:
                raise CadError(422, "Setting numbers needs the numbers to set.", 'Use {"values": {"pot.height": 110}}.')
            for k, v in vals.items():
                schema.set_in(doc, str(k), v)
            return doc, "Changed " + ", ".join(sorted(map(str, vals))) + "."
        ids = change.get("ids")
        if not isinstance(ids, list) or not ids:
            raise CadError(422, "Removing steps needs the ids of the steps to remove.", "")
        have = {o["id"] for o in part.ops}
        unknown = [i for i in ids if i not in have]
        if unknown:
            raise CadError(422, f"There is no step called '{unknown[0]}' in this part to remove.", "")
        doc["ops"] = [o for o in doc["ops"] if o["id"] not in ids]
        return doc, "Removed " + ", ".join(map(str, ids)) + "."

    async def revise(self, design_id: str, body: dict[str, Any], entry: dict[str, Any] | None,
                     provider: Any = None) -> dict[str, Any]:
        try:
            parent = body.get("parent")
            if parent in (None, "head"):
                parent, _ = self.store.head(design_id)
            if parent is None:
                raise StoreError(404, "This design has no revisions to build on.")
            rev = self.store.revision(design_id, parent)
        except StoreError as e:
            raise CadError(e.status, e.reason, e.fix) from None
        try:
            part = schema.parse(rev["features"])
        except PartError:
            raise CadError(409, "This design uses steps this version of PrinterPilot does not know, so I can show it "
                           "and print it but not change it.", "Update PrinterPilot, then edit it.") from None
        source, ai_info, doc = "customer", None, None
        try:
            if body.get("instruction") is not None:
                new_part, intent, ai_info = await self._ai_change(part, str(body["instruction"]), rev, entry, provider)
                released = ai_info.get("released_links") or [] if ai_info else []
                if new_part is None:
                    return {"changed": False, "design": design_id, "parent": parent, "message": intent, "ai": ai_info}
                source = "ai"
                change: dict[str, Any] = {"type": "set", "values": ai_info["applied_values"]}
            else:
                change = body.get("change")
                doc, sentence = self.apply_change(part, change)
                released = schema.release_overridden_links(part, doc)
                new_part, intent = schema.parse(doc), sentence + _released_words(released)
        except PartError as e:
            raise CadError(422, e.reason, "Adjust the change and try again. Nothing was saved.",
                           problems=e.problems, **_variables_extra(doc, e.problems)) from None
        if body.get("intent"):
            intent = (str(body["intent"])[:300] + _released_words(released))[:600]
        out = await self._commit(design_id, parent, new_part, intent=intent, source=source, change=change,
                                 entry=entry, ai=ai_info)
        out["changed"] = True
        return out

    async def _ai_change(self, part: Part, instruction: str, rev: dict[str, Any], entry: dict[str, Any] | None,
                         provider: Any) -> tuple[Part | None, str, dict[str, Any]]:
        if provider is None:
            raise CadError(422, "No AI is set up on this hub, so I cannot work out that change from a description.",
                           "Set one up under Settings, or give the exact change instead.")
        bed, _ = self.bed_for(entry) if entry else (None, None)
        res = await ai_mod.propose_changes(provider, part, instruction, printer=entry,
                                           bed=bed.to_dict() if bed else None,
                                           size_mm=(rev.get("checks") or {}).get("metrics", {}).get("size_mm"))
        if res is None:
            raise CadError(502, "The AI did not answer, so nothing was changed.", "Try again in a moment.")
        edits, info = res
        if not edits:
            why = info.get("refused") or "I could not turn that into a change to the existing sizes."
            return None, why + " Nothing was changed.", info
        released: list[str] = []
        new_part = ai_mod.apply_edits(part, edits, released)   # PartError propagates, with the schema's own sentence
        info["applied_values"] = edits
        if released:
            info["released_links"] = released
        return new_part, (f"{instruction.strip()[:200]} (worked out by the AI: changed {', '.join(sorted(edits))})"
                          + _released_words(released)), info

    async def _commit(self, design_id: str, parent: str | None, part: Part, *, intent: str, source: str,
                      change: dict[str, Any], entry: dict[str, Any] | None, ai: dict[str, Any] | None = None
                      ) -> dict[str, Any]:
        staged = self.store.staging(design_id)
        heads = await self.loaded_heads(entry) if part.ops and part.ops[0]["op"] == "logo" else None
        try:
            res = await self._build(part.to_dict(), self.store.assets_dir(design_id),
                                    {f: str(staged / name) for f, name in GEOMETRY.items()}, heads=heads)
            bed, bed_why = self.bed_for(entry) if entry else (None, None)
            ev = checks.evaluate(res["metrics"], bed)
            m = res["metrics"]
            record = {"name": part.name, "source": source, "intent": intent, "change": change,
                      "printer": (entry or {}).get("id"), "size_mm": m["size_mm"], "volume_mm3": m["volume_mm3"]}
            if heads is not None:
                record["heads_seen"] = heads           # the reels the colours were matched against, as they were then
            if ai:
                record["ai"] = {k: v for k, v in ai.items() if k != "applied_values"}
            files = MESH_GEOMETRY_FILES if part.ops and part.ops[0]["op"] == "mesh" else GEOMETRY_FILES
            rec = self.store.commit(design_id, parent=parent, features=part.to_dict(), record=record,
                                    checks={"metrics": m, "evaluation": ev, "bed_note": bed_why, "build_log": res["log"]},
                                    stamp={**res["stamp"], "created_at": now_iso()}, staged=staged, files=files)
        except StoreError as e:
            raise CadError(e.status, e.reason, e.fix) from None
        finally:
            await asyncio.to_thread(hostos.rmtree, staged, ignore_errors=True)
        await self._mirror_revision(design_id, part.name, rec["id"])
        view = self._revision_view(design_id, rec["id"], entry)
        view["previous"] = parent
        return view

    # ------------------------------------------------------------------------------------------ print time
    def _slicer_ready(self) -> str | None:
        """None if a slice could run, else the plain reason it cannot."""
        sl = self._slicer() if self._slicer else None
        if sl is None:
            return "I cannot tell you the print time without the slicer."
        binary = Path(getattr(sl, "orca_path", None) or runner.orca_binary())
        if not binary.is_file():
            return "I cannot tell you the print time without the slicer (OrcaSlicer is not installed on this hub)."
        return None

    async def start_print_time(self, items: list[dict[str, Any]], entry: dict[str, Any] | None,
                               limit_hours: float | None) -> CadJob:
        """``items``: [{"label", "stl": path}]. Returns at once; poll ``jobs[id]``."""
        if entry is None:
            raise CadError(422, "Say which printer to measure for.", "Pass printer.")
        job = CadJob(id=uuid.uuid4().hex[:12], created=time.time(),
                     items=[{"label": i["label"], "print_time": {"status": "queued"}} for i in items])
        self.jobs[job.id] = job
        while len(self.jobs) > KEEP_JOBS:
            old = min((j for j in self.jobs.values() if j.state in ("done", "failed")), key=lambda j: j.created,
                      default=None)
            if old is None:
                break
            del self.jobs[old.id]
        t = asyncio.create_task(self._time_job(job, items, entry, limit_hours))
        self._tasks.add(t)
        t.add_done_callback(self._tasks.discard)
        return job

    async def print_time_for_options(self, sid: str, entry: dict[str, Any] | None,
                                     limit_hours: float | None) -> CadJob:
        sets = self.get_options(sid)
        d = self._option_dir() / sid
        d.mkdir(parents=True, exist_ok=True)
        generated = sets.get("kind") == "generated"
        items = []
        for o in sets["options"]:
            stl = d / f"option-{o['n']}.stl"
            if generated:
                # There is no part description to rebuild from: the STL that was CHECKED is the one sliced, so the
                # time quoted is the time for the part the customer is looking at.
                _, row = self._generated_option(sid, o["n"])
                shutil.copyfile(self._generated_option_dir(sid, row["n"]) / GEOMETRY["stl"], stl)
            else:
                await self._build(o["part"], None, {"stl": str(stl)})    # same part, same bytes as when it was shown
            items.append({"label": f"Option {o['n']}: {o['title']}", "stl": str(stl), "n": o["n"]})
        limit = limit_hours if limit_hours is not None else (sets.get("brief") or {}).get("max_print_hours")
        job = await self.start_print_time(items, entry, limit)
        for out, it in zip(job.items, items):
            out["n"] = it["n"]
        return job

    async def print_time_for_revision(self, design_id: str, rev: str | None, entry: dict[str, Any] | None,
                                      limit_hours: float | None) -> CadJob:
        try:
            if rev in (None, "head"):
                rev, _ = self.store.head(design_id)
            stl = self.store.file(design_id, rev, "stl")
            seq = self.store.revision(design_id, rev)["record"].get("seq")
        except StoreError as e:
            raise CadError(e.status, e.reason, e.fix) from None
        job = await self.start_print_time([{"label": f"Revision {seq}", "stl": str(stl)}], entry, limit_hours)
        job.items[0]["revision"] = rev
        return job

    def get_job(self, job_id: str) -> CadJob:
        job = self.jobs.get(job_id)
        if job is None:
            raise CadError(404, "No such print-time job.")
        return job

    async def _time_job(self, job: CadJob, items: list[dict[str, Any]], entry: dict[str, Any],
                        limit: float | None) -> None:
        try:
            job.state = "running"
            why = self._slicer_ready()
            presets = None
            if why is None:
                presets, why = await asyncio.to_thread(self._preset_choice, entry)
            for it, out in zip(items, job.items):
                if presets is None:
                    out["print_time"] = checks.time_answer(None, limit, why)
                    continue
                out["print_time"] = await self._slice_one(it["stl"], entry, presets, limit)
                out["profile"] = {k: presets[k] for k in ("machine", "process", "filament")}
            job.state = "done"
        except asyncio.CancelledError:
            job.state, job.message = "failed", "The hub stopped before this finished."
            raise
        except Exception as e:
            job.state, job.message = "failed", f"Something went wrong measuring the print time: {e}"
            for out in job.items:
                if out["print_time"].get("status") == "queued":
                    out["print_time"] = checks.time_answer(None, limit, f"I could not measure it: {e}")

    async def _slice_one(self, stl: str, entry: dict[str, Any], presets: dict[str, Any],
                         limit: float | None) -> dict[str, Any]:
        sl = self._slicer()
        try:
            sj = await sl.submit({"model_path": stl, **presets}, entry)
        except RequestError as e:
            return checks.time_answer(None, limit, f"The slicer would not take it: {e.reason}")
        while sj.state in ("queued", "running"):
            await asyncio.sleep(self.poll_s)
        seconds, source = None, "slicer"
        if sj.state in ("done", "done_with_violations") and sj.result is not None:
            seconds = sj.result.predicted_time_s
            if seconds is None:
                seconds, source = _time_from_gcode_header(sj.result.gcode_path), "gcode_header"
        if seconds is None:
            reason = sj.message if sj.state not in ("done", "done_with_violations") else ""
            reason = reason or (sj.result.error.message if sj.result and sj.result.error else "")
            return checks.time_answer(None, limit, "The slicer finished but did not report a time for this"
                                      if sj.state in ("done", "done_with_violations") else
                                      "The slicer could not give a time for this" + (f": {reason}" if reason else "."))
        ans = checks.time_answer(int(seconds), limit)
        ans["slicer_job"] = sj.id
        ans["source"] = source
        if sj.result.filament_g is not None:
            ans["filament_g"] = sj.result.filament_g
        return ans

    async def close(self) -> None:
        for t in list(self._tasks):
            t.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        close = getattr(self.kernel, "close", None)
        if close:
            await close()
