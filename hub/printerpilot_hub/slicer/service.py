"""Job layer between the HTTP routes and the slicer pieces.

Slicing takes seconds to minutes, so a request returns a job id at once and the caller polls. One slice runs at
a time (it is CPU-heavy and the hub shares the machine with printers); the rest wait their turn. Jobs live in
memory (the last ``KEEP_JOBS``); their working directories are hub-owned and pruned with them.

Nothing here talks to a printer. The only side effects are files under the hub's own data directory.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .. import limits, paths
from .. import prepared_maps as _prepared_maps
from ..gcode_scan import scan_gcode
from . import intent as intent_mod
from . import mixing
from . import object_settings as objset
from . import bambu_cli
from . import bambu_projects
from . import compare as compare_mod
from . import heavy_guard
from . import orca_choice, orca_preview
from . import orca_version
from . import paint as paint_mod
from . import plan as plan_mod
from . import plan_check
from . import plates
from . import runner
from . import text as text_mod
from .manifest import ManifestStore, _vkey
from .profiles import KINDS, ProfileError, ProfileStore, ResolvedPreset, value_fix_keys
from .schema import Schema, load_schema
from .schema import untrusted_reason as schema_untrusted_reason

KEEP_JOBS = 50


def _mix_words(text: str, bambu: Any) -> str:
    """mixing.py speaks of OrcaSlicer; on a printer Bambu Studio slices, the same rule is Bambu Studio's (same keys)."""
    return text.replace("OrcaSlicer", "Bambu Studio") if bambu is not None and text else text


def _f0(v: Any) -> float | None:
    v = v[0] if isinstance(v, list) and v else v
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


class RequestError(Exception):
    def __init__(self, status: int, reason: str, fix: str = "", **extra: Any):
        super().__init__(reason)
        self.status, self.reason, self.fix, self.extra = status, reason, fix, extra


@dataclass
class Job:
    id: str
    created: float
    state: str = "queued"                 # queued | running | done | done_with_violations | failed
    stage: str = "queued"
    percent: float | None = None
    message: str = ""
    phase: str = "candidate"              # baseline | candidate
    result: runner.SliceResult | None = None
    baseline: runner.SliceResult | None = None
    plan: dict[str, Any] | None = None
    plan_error: str | None = None
    summary: dict[str, Any] = field(default_factory=dict)
    workdirs: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    # What the destination printer will and will not accept (limits.py): the worth-a-look items found before the
    # slice, any fixes the caller asked to have applied, and anything the FINISHED file turned out to break.
    limit_issues: list[dict[str, Any]] = field(default_factory=list)
    limit_fixes: list[dict[str, Any]] = field(default_factory=list)
    # The per-object settings and height ranges this slice wrote into its own copy of the model (object_settings.py).
    object_settings: dict[str, Any] | None = None
    # What was painted on this slice's own copy of the model (paint.py): strokes, triangles painted, settings set, notes.
    paint: dict[str, Any] | None = None
    # The OrcaSlicer preview this job slices with (orca_preview.py), or None for every ordinary slice.
    engine: "PreviewEngine | None" = None
    # Colour mixing (mixing.py): the mixed colours, their slots, the estimate made before slicing and, once sliced, what
    # the finished file really carries. None for a slice without mixing.
    mix: dict[str, Any] | None = None
    # A slice made by Bambu Studio's command line (bambu_cli.py) for a printer no Orca can slice: the engine block, the
    # store, the install, and the trays the customer chose (filament number -> tray slot). None for every Orca slice.
    bambu: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {"job_id": self.id, "state": self.state, "phase": self.phase,
                             "progress": {"stage": self.stage, "percent": self.percent, "message": self.message,
                                          "elapsed_s": round(time.time() - self.created, 1)},
                             "request": self.summary, "has_plan": self.plan is not None}
        if self.result is not None:
            d["result"] = self.result.to_dict()
        if self.baseline is not None:
            d["baseline"] = self.baseline.to_dict()
        if self.plan_error:
            d["plan_error"] = self.plan_error
        if self.limit_issues:
            d["limit_issues"] = list(self.limit_issues)
        if self.limit_fixes:
            d["limit_fixes"] = list(self.limit_fixes)
        if self.object_settings is not None:
            d["object_settings"] = self.object_settings
        if self.paint is not None:
            d["paint"] = self.paint
        if self.mix is not None:
            d["mix"] = self.mix
        if self.bambu is not None:
            d["engine"] = bambu_cli.ENGINE
            d["trays"] = {str(k): v for k, v in (self.bambu.get("trays") or {}).items()}
        if self.warnings:
            # Surfaced on the JOB, not only inside the slice result, so a caller
            # that polls the job sees "this did not go entirely cleanly" without
            # having to dig into two nested objects.
            d["warnings"] = list(self.warnings)
        return d


BUNDLED_SCHEMA_DIR = Path(__file__).with_name("data")


@dataclass(frozen=True)
class PreviewEngine:
    """What a slice on ANOTHER OrcaSlicer runs with: the PREVIEW (orca_preview.py, ``preview`` set) or, for Compare, the
    other installed OrcaSlicer (orca_choice.other, ``release`` set). An ordinary slice has none, and its calls to
    ``runner.slice`` / ``runner.export_3mf`` are made with exactly the arguments they had before either existed."""
    preview: orca_preview.Preview | None
    store: ProfileStore
    release: orca_choice.Release | None = None
    # Compare only: the other OrcaSlicer's own library has no presets for this request (2.4.2 ships no Snapmaker U1), so
    # it slices with the presets of the OrcaSlicer the hub uses, read through ITS OWN settings list.
    borrowed: bool = False

    @property
    def binary(self) -> str:
        return self.release.binary if self.release is not None else self.preview.binary

    @property
    def settings_for(self) -> str | None:
        return self.release.tag if self.release is not None else self.preview.settings_for

    @property
    def kind(self) -> str:
        """``"other"`` (Compare's second OrcaSlicer) or ``"preview"``: what a job's ``request.orca`` says."""
        return "other" if self.release is not None else "preview"

    def datadir(self) -> Path:
        return self.release.datadir() if self.release is not None else orca_preview.datadir()

    def kw(self) -> dict[str, Any]:
        return {"orca_path": self.binary, "datadir": self.datadir(), "settings_for": self.settings_for}


#: On a slice made by the other OrcaSlicer for a comparison. It is a real release, but it is not what the hub prints with.
OTHER_NOT_FOR_PRINTING = ("This slice was made with OrcaSlicer {version} to compare with the normal slice. PrinterPilot "
                          "slices with OrcaSlicer {normal}; slice again normally to print.")


def bundled_schema_path() -> Path | None:
    """The facts-only schema that ships with the hub FOR THE ORCASLICER IT SLICES WITH (``orca_choice.active()``: 2.5.1,
    or 2.4.2 while the way-back flag is set), or None if the install is damaged."""
    p = BUNDLED_SCHEMA_DIR / orca_choice.active().schema_file
    return p if p.is_file() else None


def _generated_tag(p: Path) -> str | None:
    try:
        st = p.stat()
        key = (str(p), st.st_mtime_ns, st.st_size)
        if key not in _gen_tags:
            tag = json.loads(p.read_text(encoding="utf-8")).get("orca_tag")
            _gen_tags[key] = str(tag) if tag else None
        return _gen_tags[key]
    except (OSError, ValueError, AttributeError):
        return None


_gen_tags: dict[tuple, str | None] = {}


_log = logging.getLogger(__name__)
_verdicts: dict[tuple, str | None] = {}          # (path, mtime_ns, size) -> why untrusted, or None; the file is read once
_warned: set[tuple] = set()


def _untrusted_reason(p: Path) -> str | None:
    try:
        st = p.stat()
        key = (str(p), st.st_mtime_ns, st.st_size)
        if key not in _verdicts:
            _verdicts[key] = schema_untrusted_reason(json.loads(p.read_text(encoding="utf-8")))
        return _verdicts[key]
    except (OSError, ValueError) as e:
        return f"it cannot be read ({e.__class__.__name__})"


# OPERATIONAL NOTE. A running hub keeps the schema it loaded in memory (SlicerService._schema), so a hub that started
# before this check existed keeps serving a stale generated list until it is restarted. Do NOT restart the hub while a
# print is being recorded: the hub captures the frames, pauses and errors of that print, and a restart cuts the recording
# in half. Restart between prints.
def schema_choice() -> tuple[Path | None, list[dict[str, str]]]:
    """-> (the schema file to use, the generated files that were passed over and why).

    First match wins: an operator's ``PRINTERPILOT_ORCA_SCHEMA``, then a schema generated into the data directory
    (it may carry more than the bundled one, so it wins), then the one bundled with the hub.

    A generated file is used only if ``schema.untrusted_reason`` clears it. One from an older generator is
    skipped, NOT served and NOT regenerated: the hub has no PrintConfig.cpp to regenerate from, and the bundled
    file is the known-good answer for the same Orca version. The skip is never quiet: it is logged once and returned
    here so ``GET /v1/slicer/schema`` reports it as ``ignored_schemas``. Skipping falls to FEWER settable keys, never
    more."""
    skipped: list[dict[str, str]] = []

    want = orca_choice.active().version

    def usable(p: Path, generated: bool = False) -> bool:
        why = _untrusted_reason(p)
        if why is None and generated:
            # A generated list is for ONE OrcaSlicer. One made for another version than the hub slices with (a 2.4.2 list
            # left in the data folder after the move to 2.5.1, orca_choice.py) would make the version guard refuse every
            # slice, so it is passed over, and said so.
            tag = _generated_tag(p)
            if orca_version.normalise(tag) != orca_version.normalise(want):
                why = (f"it is for OrcaSlicer {orca_version.shown(tag) or 'an unknown version'}, and this hub slices "
                       f"with OrcaSlicer {want}")
        if why is None:
            return True
        if why is None:
            return True
        skipped.append({"path": str(p), "reason": why})
        if (str(p), why) not in _warned:
            _warned.add((str(p), why))
            _log.warning("ignoring generated settings list %s because %s; using the one bundled with the hub", p, why)
        return False

    env = os.environ.get("PRINTERPILOT_ORCA_SCHEMA")
    if env:
        p = Path(env)
        if not p.is_file() or usable(p):          # a missing file stays a visible 404, never a silent swap
            return p, skipped
    d = paths.data_dir() / "slicer"
    files = sorted(d.glob("orca-schema-*.json"), key=lambda f: _tag_key(f.stem)) if d.is_dir() else []
    for f in reversed(files):
        if usable(f, generated=True):
            return f, skipped
    return bundled_schema_path(), skipped


def _tag_key(stem: str) -> tuple:
    return _vkey(stem[len("orca-schema-"):])


def newest_schema_path() -> Path | None:
    return schema_choice()[0]


class SlicerService:
    def __init__(self, *, profiles: ProfileStore | None = None, intent: intent_mod.IntentMap | None = None,
                 manifests: ManifestStore | None = None, orca_path: str | None = None,
                 timeout_s: float = runner.DEFAULT_TIMEOUT_S, slice_fn=None, prepared_maps=None, bambu_slice_fn=None,
                 bambu_install=None):
        self._schema: Schema | None = None
        # Where a sliced ADAPTED project's colour answer is recorded against the finished file (prepared_maps.py).
        self.prepared_maps = prepared_maps if prepared_maps is not None else _prepared_maps.PreparedMaps()
        self._schema_path: Path | None = None
        self._profiles = profiles
        self._profiles_given = profiles is not None
        self._profiles_tag: str | None = None
        self._manifests_given = manifests is not None
        self.intent = intent or intent_mod.load()
        self._manifests = manifests
        self.orca_path = orca_path
        self.timeout_s = timeout_s
        self._slice = slice_fn or runner.slice
        self._bambu_slice = bambu_slice_fn or bambu_cli.slice
        self._bambu_install = bambu_install          # tests hand one in; otherwise found on first use
        # ONE HEAVY SLICE AT A TIME, STOPPED BEFORE MEMORY RUNS OUT (heavy_guard.py): every slice of a Bambu Studio
        # colour-mixing job holds it. Three at once crashed the Mac mini.
        self.heavy_guard = heavy_guard.HeavyGuard()
        self.jobs: dict[str, Job] = {}
        self._defaults_cache: dict[tuple, dict[str, Any]] = {}
        self._defaults_inflight: dict[tuple, asyncio.Future] = {}
        self._sem = asyncio.Semaphore(1)
        self._tasks: set[asyncio.Task] = set()
        # The running task of each job, so `cancel` can stop it (and with it the OrcaSlicer process group: the runner kills
        # the whole group when its task is cancelled).
        self._job_tasks: dict[str, asyncio.Task] = {}
        self._preview_schema: tuple[Path, Schema] | None = None
        self._preview_store: tuple[Path, ProfileStore] | None = None
        self._other: tuple[tuple[str, str, str], Schema, ProfileStore, ProfileStore] | None = None
        self.compares: dict[str, dict[str, Any]] = {}

    # -- shared pieces, built lazily so importing the hub never touches Orca
    def schema(self) -> Schema | None:
        p = newest_schema_path()
        if p is None or not p.is_file():
            return None
        if self._schema is None or p != self._schema_path:
            self._schema, self._schema_path = text_mod.apply_labels(load_schema(p), self._our_names()), p
        return self._schema

    def schema_rejections(self) -> list[dict[str, str]]:
        """Generated settings lists this hub passed over, and why. Empty when nothing was skipped."""
        return schema_choice()[1]

    def _our_names(self) -> dict[str, str]:
        try:
            return {k: self.intent.entry(k)["label"] for k in self.intent.keys()}
        except Exception:                      # a name is a nicety; never let it stop the schema loading
            return {}

    def reach(self):
        """What the assistant may change: the schema's own settings (``ask/reach.py``), the same ones the app's All
        settings screen draws. Built per call because the schema file can change under a running hub."""
        from ..ask.reach import Reach               # local: ask imports the slicer, so avoid a cycle at import time
        return Reach(self.schema(), self.intent)

    def profiles(self) -> ProfileStore:
        s = self.schema()
        if self._profiles is not None and not self._profiles_given:
            # The hub's own store follows the OrcaSlicer it slices with (orca_choice.py): setting or clearing the way-back
            # flag changes the app, so its presets and its list's renames, with no restart.
            from .profiles import default_root
            if (self._profiles.root, self._profiles_tag) != (default_root(), getattr(s, "tag", None)):
                self._profiles = None
                self._manifests = None if not self._manifests_given else self._manifests
        if self._profiles is None:
            self._profiles = ProfileStore(rename_map=s.rename_map if s else None,
                                          value_fix=value_fix_keys(s.conditional_rules) if s else None)
            self._profiles_tag = getattr(s, "tag", None)
        if s is not None and isinstance(getattr(s, "keys", None), dict) and self._profiles.scopes_from != getattr(s, "tag", None):
            # The schema says which preset file holds each setting. A store handed in by a caller gets it too, so a
            # change to a setting the chosen preset never mentioned is written to the right file instead of refused.
            self._profiles.scopes = {k: d.scope for k, d in s.keys.items() if d.scope}
            self._profiles.list_keys = {k for k, d in s.keys.items() if d.type.endswith("s") and d.type != "coPointsGroups"}
            self._profiles.scopes_from = getattr(s, "tag", None)
        return self._profiles

    def manifests(self) -> ManifestStore:
        if self._manifests is None:
            self._manifests = ManifestStore(profiles=self.profiles(), schema_dir=paths.data_dir() / "slicer")
        return self._manifests

    def labels(self) -> dict[str, str]:
        s = self.schema()
        return {k: d.label for k, d in s.keys.items() if d.label} if s else {}

    # -- the OrcaSlicer preview (orca_preview.py): only ever used when the flag is on AND a request asks for it
    def preview_schema(self, preview: orca_preview.Preview) -> Schema | None:
        """The preview's settings list, named the same way as the normal one (``text.apply_labels``)."""
        p = preview.schema_path
        if p is None or not p.is_file():
            return None
        if self._preview_schema is None or self._preview_schema[0] != p:
            self._preview_schema = (p, text_mod.apply_labels(load_schema(p), self._our_names()))
        return self._preview_schema[1]

    def preview_profiles(self, preview: orca_preview.Preview) -> ProfileStore:
        """A SEPARATE store for preview slices: the normal profile folder (the hub cannot read 2.5's ``.opc`` presets),
        read with the preview list's renames, value fixes and scopes. The normal store is never changed by it."""
        p = preview.schema_path
        if self._preview_store is None or self._preview_store[0] != p:
            s = self.preview_schema(preview)
            st = ProfileStore(root=self.profiles().root, rename_map=s.rename_map if s else None,
                              value_fix=value_fix_keys(s.conditional_rules) if s else None)
            if s is not None:
                st.scopes = {k: d.scope for k, d in s.keys.items() if d.scope}
                st.list_keys = {k for k, d in s.keys.items() if d.type.endswith("s") and d.type != "coPointsGroups"}
                st.scopes_from = s.tag
            self._preview_store = (p, st)
        return self._preview_store[1]

    def preview_engine(self, body: dict[str, Any]) -> PreviewEngine | None:
        """None for an ordinary request. For ``"orca": "preview"``: the engine, or a plain-English refusal when the
        flag is off (``orca_preview.refusal_off``)."""
        try:
            want = orca_preview.wants_preview(body.get("orca"))
        except ValueError as e:
            raise RequestError(422, str(e), 'Send "orca": "preview" to slice with the OrcaSlicer preview, or leave it out.') from None
        if not want:
            return None
        try:
            pv = orca_preview.require()
        except orca_preview.PreviewOff as e:
            raise RequestError(orca_preview.REFUSAL_STATUS, e.reason, e.fix) from None
        return PreviewEngine(pv, self.preview_profiles(pv))

    # -- the OTHER installed OrcaSlicer (orca_choice.other), for Compare
    @staticmethod
    def other_profiles_root(release: orca_choice.Release) -> Path:
        """The presets of the other OrcaSlicer: the ones inside ITS app, as ``profiles.default_root`` does for the active one."""
        return Path(release.app).expanduser() / "Contents" / "Resources" / "profiles"

    def _other_stores(self) -> tuple[orca_choice.Release, Schema, ProfileStore, ProfileStore]:
        """(the other release, its settings list, ITS OWN presets, the hub's presets read through ITS list). Refuses in
        words when the other version cannot be used (``orca_choice.compare_capability``)."""
        from . import orca_install
        cap = orca_choice.compare_capability(windows=orca_install.on_windows())
        if not cap["can_compare"]:
            raise RequestError(409, cap["can_compare_reason"] + " Nothing was sliced.", cap["can_compare_fix"] or "")
        o = orca_choice.other()
        sp = BUNDLED_SCHEMA_DIR / o.schema_file
        if not sp.is_file():
            raise RequestError(409, f"OrcaSlicer {o.version}'s settings list is missing from this install, so nothing "
                               "was sliced to compare.", "Reinstall or update PrinterPilot on the computer that runs the hub.")
        key = (o.version, o.app, str(self.profiles().root))
        if self._other is None or self._other[0] != key:
            sch = text_mod.apply_labels(load_schema(sp), self._our_names())

            def store(root: Path) -> ProfileStore:
                st = ProfileStore(root=root, rename_map=sch.rename_map, value_fix=value_fix_keys(sch.conditional_rules))
                st.scopes = {k: d.scope for k, d in sch.keys.items() if d.scope}
                st.list_keys = {k for k, d in sch.keys.items() if d.type.endswith("s") and d.type != "coPointsGroups"}
                st.scopes_from = sch.tag
                return st
            self._other = (key, sch, store(self.other_profiles_root(o)), store(self.profiles().root))
        return o, self._other[1], self._other[2], self._other[3]

    def other_engine(self, body: dict[str, Any] | None = None, printer: dict[str, Any] | None = None) -> PreviewEngine:
        """The engine a comparison's second slice runs with: the other OrcaSlicer's program, its OWN settings list
        (``slicer/data/<its schema_file>``), its OWN ``--datadir`` and, when its own library has the presets this request
        names, its OWN presets: what a slice would be if the hub were switched to that version. When its library lacks
        them (OrcaSlicer 2.4.2 ships no Snapmaker U1), the presets of the OrcaSlicer the hub uses are LENT to it, read
        through its own list, so the comparison isolates the slicer (measured: 2.4.2 slices the U1 with 2.5.1's presets).
        The normal store and list are never changed by it."""
        o, _sch, own, lent = self._other_stores()
        if printer is not None and self.lends_presets_for(printer):
            return PreviewEngine(None, lent, release=o, borrowed=True)
        if body is not None:
            try:
                self._resolve(body, printer, own)
            except RequestError:
                try:
                    self._resolve(body, printer, lent)
                except RequestError:
                    pass                      # neither knows it: the ordinary refusal comes from submit, in words
                else:
                    return PreviewEngine(None, lent, release=o, borrowed=True)
        return PreviewEngine(None, own, release=o)

    def lends_presets_for(self, printer: dict[str, Any] | None) -> bool:
        """True when the other OrcaSlicer's own library lacks ANY of the machine, process or filament presets the hub's
        library offers for this printer, so a comparison of this printer is always made with the hub's presets lent to it
        (said on the Compare row BEFORE the click, never discovered after it). Per PRINTER, not per request, because the
        row is drawn before presets are final; measured: OrcaSlicer 2.4.2 has the Snapmaker U1 MACHINE but none of its U1
        filaments, so a machine-only check said "own presets" and the slice failed after the click."""
        if printer is None:
            return False
        try:
            _o, _sch, own, lent = self._other_stores()
            theirs = lent.presets_for(printer)
            if not theirs.get("matched_models"):
                return False                  # the hub's library does not know it either: nothing to lend
            try:
                mine = own.presets_for(printer)
            except (ProfileError, OSError, ValueError):
                return True
            for kind in KINDS:
                have = {str(x.get("name")) for x in mine.get(kind) or [] if isinstance(x, dict)}
                if any(str(x.get("name")) not in have for x in theirs.get(kind) or [] if isinstance(x, dict)):
                    return True
            return False
        except (RequestError, ProfileError, OSError, ValueError):
            return False

    def _one_filament_per_colour(self, body: dict[str, Any]) -> dict[str, Any]:
        """The other OrcaSlicer's request with one filament preset per colour of the file. The apps send one filament for
        a multi-colour project and OrcaSlicer 2.5.1 fills the rest from the project; 2.4.2 refuses that
        ("filament_is_support's count 1 not equal to filament_colour's size 2", the two-colour dragon). So the last
        filament given is repeated up to the project's colour count. The hub's own slice is never changed."""
        try:
            mp = self._model_file(body)
        except RequestError:
            return body
        n = len(paint_mod.project_colours(mp))   # [] for anything that is not a 3MF with project settings
        fils = body.get("filament")
        fils = list(fils) if isinstance(fils, list) else ([fils] if fils else [])
        if not fils or len(fils) >= n:
            return body
        return {**body, "filament": fils + [fils[-1]] * (n - len(fils))}

    async def compare_capability_for(self, printer: dict[str, Any] | None) -> dict[str, Any]:
        """``can_compare`` (+ reason, fix, ``compare_with``, ``compare_name``) for THIS printer: what the apps gate Compare
        on. A printer Bambu Studio slices (the H3C) has no second slicer: OrcaSlicer has no profile for it, and only one
        Bambu Studio that knows it is installed. For an OrcaSlicer printer: the other OrcaSlicer is installed AND matches
        its own settings list (the same version guard every slice passes). Reads app versions only; no slicer runs."""
        from . import orca_install
        if bambu_cli.engine_for(printer) is not None:
            return {"can_compare": False, "compare_engine": bambu_cli.ENGINE, "compare_with": None, "compare_name": None,
                    "can_compare_reason": ("Compare slices a file on two versions of OrcaSlicer, and this printer is "
                                           "sliced only by Bambu Studio, so there is no second slicer to compare with."),
                    "can_compare_fix": None}
        cap = orca_choice.compare_capability(windows=orca_install.on_windows())
        if not cap["can_compare"]:
            return cap
        o = orca_choice.other()
        vc = await asyncio.to_thread(orca_version.check_binary, o.binary, o.tag)
        if vc.matches is False:
            return {**cap, "can_compare": False, "can_compare_reason": vc.message, "can_compare_fix": vc.fix or None}
        if await asyncio.to_thread(self.lends_presets_for, printer):
            a = orca_choice.active()
            cap = {**cap, "compare_note": (f"OrcaSlicer {o.version} has no presets for this printer, so it slices with the "
                                           f"OrcaSlicer {a.version} presets. The comparison shows what the slicer itself "
                                           "changes.")}
        return cap

    # -- which Orca, against which settings list (orca_version.py)
    async def orca_version_check(self, wait_s: float | None = None,
                                 engine: PreviewEngine | None = None) -> orca_version.VersionCheck:
        """The installed Orca against the served settings list. Off the event loop: on Windows the first read can start
        Orca. ``wait_s`` bounds how long a REPORT waits for that first read; the read carries on and is cached, and the
        answer meanwhile is "still checking" (``matches: None``). A slice never passes ``wait_s``: it waits for the answer."""
        if engine is not None:                 # the preview / other binary against ITS OWN list
            work = asyncio.to_thread(orca_version.check_binary, engine.binary, engine.settings_for)
        else:
            work = asyncio.to_thread(orca_version.check_binary, self.orca_path or runner.orca_binary())
        if wait_s is None:
            return await work
        try:
            return await asyncio.wait_for(work, wait_s)
        except asyncio.TimeoutError:
            want = (engine.settings_for if engine is not None
                    else await asyncio.to_thread(orca_version.served_settings_version))
            return orca_version.VersionCheck(
                None, orca_version.shown(want) or None, None,
                "PrinterPilot is still checking which version of OrcaSlicer is installed. Ask again in a moment.", "")

    async def _refuse_mismatched_orca(self, engine: PreviewEngine | None = None) -> orca_version.VersionCheck:
        """Raise a 409 when the installed Orca is not the one the settings list is for. -> the check otherwise, so an
        "unknown" answer can be carried on the job as a warning. ``runner.slice`` / ``runner.export_3mf`` refuse the same
        way before Orca starts; this is so a caller gets the refusal now instead of as a failed job."""
        vc = await self.orca_version_check(engine=engine)
        if vc.refuses:
            raise RequestError(orca_version.REFUSAL_STATUS, vc.message, vc.fix, orca_version_check=vc.to_dict())
        return vc

    # -- the second engine: Bambu Studio, for printers the catalogue says Orca cannot slice (bambu_cli.py)
    def bambu_install(self) -> "bambu_cli.Install":
        if self._bambu_install is None:
            self._bambu_install = bambu_cli.find_install()
        return self._bambu_install

    def profiles_for(self, printer: dict[str, Any] | None) -> ProfileStore:
        """The profiles a slice for this printer is made from: Bambu Studio's for a Bambu-Studio printer, else Orca's."""
        if bambu_cli.engine_for(printer) is not None:
            try:
                return bambu_cli.store_for(self.bambu_install())
            except bambu_cli.BambuStudioMissing as e:
                raise RequestError(409, e.reason, e.fix) from None
        return self.profiles()

    # -- requests
    def presets_for(self, printer: dict[str, Any]) -> dict[str, Any]:
        eng = bambu_cli.engine_for(printer)
        if eng is not None:
            return bambu_cli.presets_for(self.profiles_for(printer), printer, eng)
        return self.profiles().presets_for(printer)

    def _resolve(self, body: dict[str, Any], printer: dict[str, Any] | None,
                 store: ProfileStore | None = None) -> tuple[ResolvedPreset, ResolvedPreset, list[ResolvedPreset]]:
        store = store or self.profiles()
        vendor = body.get("vendor")
        if not vendor and printer is not None:
            m = store.machine_models_matching(printer)
            vendor = m[0][0] if m else None
        if not vendor:
            raise RequestError(422, "Say which vendor's profiles to use (vendor), or name a printer the profile "
                               "library knows.", "Pass printer or vendor.")
        names = {k: body.get(k) for k in KINDS}
        missing = [k for k, v in names.items() if not v]
        if missing:
            raise RequestError(422, f"Missing preset name(s): {', '.join(missing)}.",
                               "Pick them from GET /v1/slicer/presets.")
        fils = names["filament"] if isinstance(names["filament"], list) else [names["filament"]]
        try:
            return (store.resolve(vendor, "machine", str(names["machine"])),
                    store.resolve(vendor, "process", str(names["process"])),
                    [store.resolve(vendor, "filament", str(f)) for f in fils])
        except ProfileError as e:
            raise RequestError(422, e.reason, "Pick presets from GET /v1/slicer/presets.") from None

    # -- what Orca uses for the settings a preset does not mention
    PROBE_KEEP = 16

    async def defaults_for(self, machine: ResolvedPreset, process: ResolvedPreset,
                           fils: list[ResolvedPreset]) -> tuple[dict[str, Any], str | None]:
        """Orca's own value for EVERY setting under this machine + process + filament, as ``--export-settings`` reports
        it after a real run: -> (resolved settings, None) or ({}, why not).

        A preset file lists only the settings it overrides; the rest are Orca's built-in defaults, which exist nowhere
        on disk. The customer asked to see and change every setting, so the only honest source of "what is it now" for a
        setting the preset is silent about is Orca itself. One slice of a 20 mm cube answers it for all of them, and
        the answer is kept per combination (about a second on the real Orca, then free). It is deliberately not behind
        the one-slice-at-a-time gate: it is a cube, and the customer is waiting on a screen."""
        s = self.schema()
        # The schema tag is in the key so a new Orca (a new schema) is never answered from the old one's check run.
        key = (getattr(s, "tag", None), machine.vendor, machine.name, process.name, tuple(f.name for f in fils))
        hit = self._defaults_cache.get(key)
        if hit is not None:
            return hit, None
        # Two first looks at once share ONE run. The run is its own task and each caller waits on it through a shield,
        # so a caller that backs out does not cancel the run, and the run always cleans up after itself.
        task = self._defaults_inflight.get(key)
        if task is None:
            task = asyncio.ensure_future(self._defaults_run(key, machine, process, fils))
            self._defaults_inflight[key] = task
            task.add_done_callback(lambda _t, k=key: self._defaults_inflight.pop(k, None))
        return await asyncio.shield(task)

    async def _defaults_run(self, key: tuple, machine: ResolvedPreset, process: ResolvedPreset,
                            fils: list[ResolvedPreset]) -> tuple[dict[str, Any], str | None]:
        work = runner.jobs_root() / f"defaults-{uuid.uuid4().hex[:10]}"
        try:                                    # BEFORE the await: a cancelled run must still remove its directory
            cube = await asyncio.to_thread(runner.probe_cube)
            res = await self._slice(cube, machine, process, fils, {}, {}, store=self.profiles(), workdir=work,
                                    orca_path=self.orca_path, timeout_s=min(self.timeout_s, 120.0), on_progress=None,
                                    settings_probe=True)
            if not res.ok:
                return {}, (res.error.message if res.error else "OrcaSlicer did not finish the check run.")
            if not res.resolved_settings:
                return {}, "OrcaSlicer did not report its settings."
            self._defaults_cache[key] = dict(res.resolved_settings)
            while len(self._defaults_cache) > self.PROBE_KEEP:
                self._defaults_cache.pop(next(iter(self._defaults_cache)))
            return dict(res.resolved_settings), None
        finally:
            shutil.rmtree(work, ignore_errors=True)

    @staticmethod
    def _model_file(body: dict[str, Any]) -> Path:
        model = body.get("model_path")
        if not isinstance(model, str) or not model:
            raise RequestError(422, "model_path is required.", "Give the path of an STL or 3MF on the hub.")
        mp = Path(model).expanduser()
        if not mp.is_file() or mp.suffix.lower() not in runner.MODEL_EXTS:
            raise RequestError(422, f"{model} is not a model file the hub can read.",
                               f"Use one of: {', '.join(runner.MODEL_EXTS)}.")
        return mp

    async def submit(self, body: dict[str, Any], printer: dict[str, Any] | None = None,
                     owned: list[dict[str, Any]] | None = None, loaded: list[str | None] | None = None,
                     materials: list[dict[str, Any]] | None = None, other: PreviewEngine | None = None) -> Job:
        """``other``: slice on that engine (Compare's second slice, ``other_engine``) instead of the hub's OrcaSlicer.

        ``loaded``: the colour in each of the printer's heads now (head 1 first), when the caller knows it; colour
        painting uses it for the slice's filament colours (paint.filament_colours)."""
        mp = self._model_file(body)
        for k in ("overrides", "plate", "locks", "proposals", "confirmed", "objects", "paint"):
            if k in body and body[k] is not None and not isinstance(body[k], (dict if k in ("overrides", "plate") else list)):
                raise RequestError(422, f"{k} has the wrong shape.",
                                   "overrides/plate are objects; locks/proposals/confirmed/objects/paint are lists.")
        # COLOUR MIXING (mixing.py) exists only in OrcaSlicer 2.5. Since the hub moved to 2.5.1 (orca_choice.py) a mix is an
        # ordinary slice; while the hub is set back to 2.4.2 it is refused in plain English (mix_engine).
        wants_mix = body.get("mix") is not None
        bambu_eng = bambu_cli.engine_for(printer)
        bambu: dict[str, Any] | None = None
        if bambu_eng is not None:
            # BAMBU STUDIO SLICES THIS PRINTER (bambu_cli.py). The Orca-only extras are refused in words, not ignored.
            # Colour mixing is NOT one of them: Bambu Studio 02.09 mixes (bambu_cli.py module note). An app that sends a mix
            # with "orca": "preview" (the retired preview, see mix_engine) means an ordinary mixed slice.
            if wants_mix:
                if not isinstance(body.get("mix"), list):
                    raise RequestError(422, "mix must be a list of mixed colours.",
                                       'For example "mix": [{"components": [1, 2], "ratio": [50, 50]}].')
                if body.get("orca") not in (None, "", "preview", "normal"):
                    raise RequestError(422, 'orca must be "preview", "normal" or left out.', "Leave orca out with mix.")
                cap = bambu_cli.mix_capability(self.bambu_install)
                if not cap["can_mix"]:
                    raise RequestError(409, f"{cap['can_mix_reason']} Nothing was sliced.", cap["can_mix_fix"] or "")
            for k, what in (("orca", "The OrcaSlicer preview"), ("objects", "Per-object settings"),
                            ("paint", "Painting on the model")):
                if body.get(k) and not (k == "orca" and wants_mix):
                    raise RequestError(422, f"{what} is not available for this printer yet: it is sliced by Bambu Studio, "
                                       "not OrcaSlicer.", "Slice it without that.")
            store = self.profiles_for(printer)
            body = dict(body)
            body.setdefault("vendor", bambu_cli.VENDOR)
            bambu = await asyncio.to_thread(self._bambu_trays, body, printer, store, bambu_eng, materials)
            engine = None
            orca = orca_version.VersionCheck(None, None, True)
            machine, process, fils = await asyncio.to_thread(self._resolve, body, printer, store)
        else:
            engine = other if other is not None else (self.mix_engine(body) if wants_mix else self.preview_engine(body))
            orca = await self._refuse_mismatched_orca(engine)
            machine, process, fils = await asyncio.to_thread(self._resolve, body, printer,
                                                             engine.store if engine is not None else None)
        locks = {str(k) for k in body.get("locks", [])}
        overrides = dict(body.get("overrides") or {})
        try:
            mixing.refuse_override_keys(overrides)
        except mixing.MixError as e:
            raise RequestError(e.status, e.reason, e.fix) from None
        proposals: list[plan_mod.Proposal] = []
        for p in body.get("proposals") or []:
            if not isinstance(p, dict) or "key" not in p or "value" not in p:
                raise RequestError(422, "Each proposal needs a key and a value (and a why).", "")
            proposals.append(plan_mod.Proposal(str(p["key"]), p["value"], str(p.get("why") or "")))
        ftype = fils[0].settings.get("filament_type")
        fclass = intent_mod.filament_class((ftype[0] if ftype else "") if isinstance(ftype, list) else ftype)
        pclass = (printer or {}).get("shape")
        # WHAT MAY BE PROPOSED IS WHAT THE SCHEMA SAYS (ask/reach.py), the same settings the app's All settings screen
        # reaches. The intent map is the fallback only when this install has no schema at all.
        reach = self.reach()
        current = self._merged(machine, process, fils, overrides)
        if reach.ready:
            accepted, rejected = reach.check_proposals(
                proposals, locks, labels=self.labels(), clamp=bool(body.get("clamp", False)), current=current)
            # A SAFETY CONFIRMATION IS ENFORCED HERE, AT THE DOOR THAT SLICES, not only where the assistant proposes.
            # A change that needs the customer's yes (ask/reach.py GATES) is refused until the same request names it in
            # `confirmed`, so no client can skip the question by calling this route directly.
            if any(not isinstance(e, dict) or "key" not in e or "value" not in e for e in body.get("confirmed") or []):
                raise RequestError(422, "confirmed must list the changes you said yes to as {key, value} pairs.",
                                   "A yes to a setting name alone is not accepted: it would also cover a value you "
                                   "never saw. Send the key and the value shown.")
            confirmed = reach.normalise_confirmations(body.get("confirmed"))
            needs = [(p, g) for p in accepted if not reach.is_confirmed(confirmed, p.key, p.value)
                     for g in [reach.gate(p.key, p.value, current)] if g is not None]
            if needs:
                raise RequestError(
                    422, "Some changes need your yes first, so nothing was sliced.",
                    "Send the same request again with confirmed listing each as {key, value} once you have said yes to that value.",
                    needs_confirmation=[{"key": p.key, "label": self.labels().get(p.key) or p.key, "to": p.value,
                                         "why": p.why, "gate": g.to_dict()} for p, g in needs])
        else:
            accepted, rejected = plan_mod.check_proposals(
                proposals, locks, intent=self.intent, printer_class=pclass, filament_class=fclass,
                labels=self.labels(), clamp=bool(body.get("clamp", False)))
        # LOCKS ARE CHECKED ON THE RENAMED KEY, NOT THE REQUESTED ONE (review of the slicing engine).
        # Upstream renames keys (`enable_wipe_tower` -> `enable_prime_tower` and 39 others) and the runner
        # applies that map before it writes the preset. So an override naming the OLD spelling of a key the
        # customer has locked under its NEW spelling used to sail past this check and only surface afterwards
        # as a plan-card violation, on a job already reported `done`. A lock is a promise to the customer
        # that the AI cannot touch a setting; it has to hold whichever spelling the request arrives in.
        rmap = (self.schema().rename_map if self.schema() else None) or {}
        locks_canon = {rmap.get(k, k) for k in locks}
        direct_locked = [plan_mod.Rejection(k, f"{self.labels().get(rmap.get(k, k)) or k} is locked, "
                                            "so it cannot be changed.", "locked")
                         for k in overrides if rmap.get(k, k) in locks_canon]
        rejected += direct_locked
        # PER-OBJECT SETTINGS AND HEIGHT RANGES (object_settings.py), checked before anything is queued: a key one
        # object cannot carry is refused here by name, never written into a file where Orca would ignore it.
        object_reqs: list[objset.ObjectRequest] = []
        if body.get("objects"):
            try:
                listing = await asyncio.to_thread(objset.list_objects, mp)
                object_reqs = objset.check_request(body["objects"], listing, reach, rename_map=rmap, locks=locks,
                                                   labels=self.labels())
            except objset.ObjectSettingsError as e:
                raise RequestError(e.status, e.reason, e.fix, **e.extra) from None
        # PAINTING ON THE MODEL (paint.py): support and seam enforcers/blockers, checked before anything is queued.
        strokes: list[paint_mod.Stroke] = []
        if body.get("paint"):
            try:
                strokes = paint_mod.check_strokes(body["paint"])
            except paint_mod.PaintError as e:
                raise RequestError(e.status, e.reason, e.fix, **e.extra) from None
        if rejected:
            raise RequestError(422, "Some requested changes were refused.", "Fix or remove them and try again.",
                               rejected=[r.to_dict() for r in rejected])
        for p in accepted:
            overrides[p.key] = p.value
        # Painted support acts only while support is on (measured, paint.py): "support here" with support off switches it
        # on in its MANUAL form, so only the painted places get support. Said in words, refused if those keys are locked.
        paint_settings: dict[str, str] = {}
        paint_notes: list[str] = []
        if strokes:
            try:
                paint_settings, paint_notes = paint_mod.support_plan(
                    strokes, self._merged(machine, process, fils, overrides), locks_canon)
            except paint_mod.PaintError as e:
                raise RequestError(e.status, e.reason, e.fix, **e.extra) from None
            overrides.update(paint_settings)
            # COLOUR painting with filament 3 needs three filaments in the slice (paint.colour_plan); a fuzzy-skin painting
            # needs fuzzy skin to be on in some form (paint.fuzzy_plan). Both are said in words beside the support note.
            try:
                names, colour_notes = paint_mod.colour_plan(strokes, [f.name for f in fils],
                                                            paint_mod.filament_limit(machine.settings))
                fuzzy_settings, fuzzy_notes = paint_mod.fuzzy_plan(
                    strokes, self._merged(machine, process, fils, overrides), locks_canon)
            except paint_mod.PaintError as e:
                raise RequestError(e.status, e.reason, e.fix, **e.extra) from None
            fils = fils + [fils[-1]] * (len(names) - len(fils))
            overrides.update(fuzzy_settings)
            paint_settings.update(fuzzy_settings)
            paint_notes += colour_notes + fuzzy_notes
        # COLOUR MIXING: checked before anything is queued. The mixed slots are added AFTER the physical filaments (so a
        # colour-painted filament keeps its number), and the estimate of what mixing costs is made here, before slicing.
        mix_plan: dict[str, Any] | None = None
        if wants_mix:
            if any(s.kind == "colour" for s in strokes):
                raise RequestError(422, "Colour painting and colour mixing cannot be combined in one slice yet, so nothing "
                                   "was sliced.", "Give the mixed colour to whole objects or parts instead of painting.")
            try:
                mixes, mix_notes = mixing.check_request(body["mix"], len(fils))
                mixing.check_types(mixes, [str(mixing._first(f.settings.get("filament_type")) or "") for f in fils])
            except mixing.MixError as e:
                raise RequestError(e.status, _mix_words(e.reason, bambu), _mix_words(e.fix, bambu), **e.extra) from None
            mix_notes = [_mix_words(n, bambu) for n in mix_notes]
            if mixing.SUBLAYER_KEY in locks_canon:
                raise RequestError(422, "Colour mixing sets fine layers on or off, and that setting is locked, so nothing "
                                   "was sliced.", f"Unlock {self.labels().get(mixing.SUBLAYER_KEY) or mixing.SUBLAYER_KEY}.")
            if bambu is not None and mp.suffix.lower() != ".3mf" and any(m.apply_to != "model" for m in mixes):
                # A loose model is pointed at its filament by --load-filament-ids, which colours the whole of it.
                raise RequestError(422, f"{mp.name} is a single model, so a mixed colour colours all of it. Nothing was "
                                   "sliced.", 'Leave apply_to out (or send "apply_to": "model"), or use a 3MF project '
                                   "with separate objects.")
            # The colour each filament prints in: on a Bambu Studio printer the chosen tray's reel; otherwise what the
            # printer says is loaded, else the project's own colour for that filament, else the preset's. Only used to
            # PREDICT the mixed colour; it never changes what is printed.
            own = paint_mod.project_colours(mp) if objset.is_orca_project(mp) else []
            heads = (bambu or {}).get("colours") or loaded
            colours = [(heads[i] if heads and i < len(heads) and heads[i] else None)
                       or (own[i] if i < len(own) and own[i] else None)
                       or mixing._first(f.settings.get("filament_colour")) for i, f in enumerate(fils)]
            phys = list(fils)
            fils = mixing.with_slots(phys, mixes, colours)
            if bambu is not None:
                # THE MIXED SLOTS ON BAMBU STUDIO (measured, bambu_cli.py module note): each needs an entry in the nozzle
                # map (its first component's tool) and a colour (its predicted one, for the preview); a loose model is
                # pointed at its slot with --load-filament-ids. slice_info still lists only the physical filaments.
                n = len(phys)
                if bambu.get("tools") is not None:
                    bambu["tools"] = list(bambu["tools"])[:n] + [bambu["tools"][m.components[0] - 1] for m in mixes]
                bambu["colours"] = [*(list(bambu.get("colours") or [None] * n)[:n]),
                                    *(mixing._first(f.settings.get("filament_colour")) for f in fils[n:])]
                bambu["n_phys"] = n
                if mp.suffix.lower() != ".3mf":
                    bambu["filament_ids"] = mixes[0].slot
            mix_overrides = {mixing.SUBLAYER_KEY: "1" if any(m.fine_layers for m in mixes) else "0"}
            merged_now = self._merged(machine, process, phys, overrides)
            est = await asyncio.to_thread(self._mix_estimate, mp, mixes, merged_now, machine)
            mix_plan = {"mixes": mixes, "phys": phys, "overrides": mix_overrides,
                        "compare": bool(body.get("mix_compare", False)),
                        "filament_keys": sorted(k for k, sc in (engine.store if engine is not None else self.profiles())
                                                .scopes.items() if sc == "filament")}
            slots = []
            for m in mixes:
                d = m.to_dict()
                d["colours"] = [colours[c - 1] for c in m.components]
                cols = [c or "" for c in d["colours"]]
                if m.gradient is not None:            # a gradient has a colour at the bottom and one at the top
                    d["predicted_colour"] = None
                    d["predicted_gradient"] = {"bottom": mixing.predict(cols, [m.gradient[0], 100 - m.gradient[0]]),
                                               "top": mixing.predict(cols, [m.gradient[1], 100 - m.gradient[1]])}
                else:
                    d["predicted_colour"] = mixing.predict(cols, d["printed_ratio"])
                slots.append(d)
            mix_summary = {"slots": slots, "notes": mix_notes, "estimate": est, "assumption": mixing.ASSUMPTION,
                           "filaments": len(fils)}
        # WHAT THE DESTINATION PRINTER WILL ACCEPT (limits.py), checked on the settings this slice will really use.
        # A value that printer cannot take is refused HERE, in plain English with the fix, rather than producing a file
        # that dies on the bed. `limits: "fix"` is the customer saying yes to the fix that was offered.
        mode = body.get("limits")
        if mode not in (None, "fix"):
            raise RequestError(422, "limits has the wrong value.", 'Leave it out, or send "fix" to accept the offered fixes.')
        # WHICH BUILD PLATE THIS SLICE IS FOR (plates.py). Orca's CLI slices for the Cool Plate whatever the printer, which
        # on the SV08 is a 35 C bed under PLA. The plate is chosen per printer from data, never overwrites a plate the
        # customer or their preset named, and joins the settings the limits check and the slice both see.
        preset_view = self._merged(machine, process, fils)
        plate_choice = plates.choose(printer, machine.settings, preset_view, overrides,
                                     can_set=bambu is not None or plates.KEY in self.profiles().scopes
                                     or plates.KEY in preset_view)
        # NO BRIM UNLESS HE ASKED (plates.brim): the preset's brim is not his choice; his own Brim setting is.
        brim_choice = plates.brim(preset_view, overrides,
                                  can_set=bambu is not None or plates.BRIM_KEY in self.profiles().scopes
                                  or plates.BRIM_KEY in preset_view)
        base_overrides = {**plate_choice.set_to, **brim_choice.set_to}
        overrides = {**base_overrides, **overrides}
        rep = self._check_limits(machine, process, fils, overrides, printer, owned)
        fixes: list[dict[str, Any]] = []
        if rep.stops:
            if mode != "fix":
                first = rep.stops[0]
                more = len(rep.stops) - 1
                tail = f" And {more} other setting{'s' if more > 1 else ''} will stop it too." if more else ""
                # The fix is OFFERED only when at least one stop has one to apply: a button that cannot clear the
                # problem is a promise in a sentence.
                raise RequestError(422, first.sentence + tail, first.fix, limit_issues=[i.to_dict() for i in rep.issues],
                                   options=["use_nearest_legal"] if any(i.set_to for i in rep.stops) else [])
            for i in rep.stops:
                overrides.update(i.set_to)
                fixes.append({"key": i.key, "was": i.value, "now": i.set_to, "why": i.sentence})
            again = self._check_limits(machine, process, fils, overrides, printer, owned)
            if again.stops:                  # a fix that did not clear the problem is not a fix: say so, change nothing
                first = again.stops[0]
                raise RequestError(422, first.sentence, first.fix, limit_issues=[i.to_dict() for i in again.issues])
            rep = again
        job = Job(id=uuid.uuid4().hex[:12], created=time.time(),
                  summary={"model": mp.name, "machine": machine.name, "process": process.name,
                           "filament": [f.name for f in fils],
                           # The customer's own changes. The plate this module chose is reported beside them, not as one.
                           "overrides": {k: v for k, v in overrides.items() if base_overrides.get(k) != v or k not in base_overrides},
                           "bed_plate": plate_choice.plate, "locks": sorted(locks),
                           **({"objects": [r.to_dict() for r in object_reqs]} if object_reqs else {}),
                           **({"paint": [s.to_dict() for s in strokes]} if strokes else {}),
                           **({"orca": engine.kind, "orca_version": orca_version.shown(engine.settings_for)}
                              if engine is not None else {})})
        job.engine = engine
        job.bambu = bambu
        if bambu is not None:
            job.summary["engine"] = bambu_cli.ENGINE
            if bambu.get("trays"):
                job.summary["trays"] = {str(k): v for k, v in bambu["trays"].items()}
            job.warnings.extend(bambu.get("notes") or [])
        if engine is not None and engine.release is not None:
            job.warnings.append(OTHER_NOT_FOR_PRINTING.format(version=engine.release.version,
                                                              normal=orca_choice.active().version))
        elif engine is not None:
            job.warnings.append(orca_preview.NOT_FOR_PRINTING)
            job.warnings.append(orca_preview.PROFILES_NOTE)
        if mix_plan is not None:
            job.mix = mix_summary
            job.summary["mix"] = [d for d in mix_summary["slots"]]
            job.warnings.extend(mix_summary["notes"])
        job.limit_issues = [i.to_dict() for i in rep.looks]
        job.limit_fixes = fixes
        job.warnings.extend(f"{i.sentence} {i.fix}".strip() for i in rep.looks)
        job.warnings.extend(plate_choice.notes)
        job.warnings.extend(brim_choice.notes)
        if orca.matches is None and orca.settings_for:
            job.warnings.append(orca.message)
        self.jobs[job.id] = job
        self._prune()
        # A plan card is for the customer's own changes. The plate this module added is not one, so a slice with nothing
        # else asked of it still skips the baseline run, and when there IS a baseline it carries the same plate (below).
        want_plan = (any(k not in base_overrides or overrides[k] != base_overrides[k] for k in overrides)
                     or bool(object_reqs) or bool(strokes))
        layer_height = self._merged(machine, process, fils, overrides).get("layer_height")
        t = asyncio.create_task(self._run(job, mp, machine, process, fils, overrides, accepted, locks,
                                          self._plate_for(mp, body.get("plate")), want_plan,
                                          limit_target=(printer, list(owned or []), dict(machine.settings)),
                                          base_overrides=base_overrides,
                                          objects=(object_reqs, layer_height) if object_reqs else None,
                                          paint=(strokes, paint_settings, paint_notes, list(loaded or []))
                                          if strokes else None, mix=mix_plan))
        self._track(job, t)
        return job

    def _track(self, job: Job, t: asyncio.Task) -> None:
        self._tasks.add(t)
        t.add_done_callback(self._tasks.discard)
        self._job_tasks[job.id] = t
        t.add_done_callback(lambda _t, jid=job.id: self._job_tasks.pop(jid, None))

    async def cancel(self, job_id: str) -> Job | None:
        """STOP A SLICE (the model page's "Cancel slicing", redesign). Cancels the job's task, which kills the whole OrcaSlicer
        process group (runner), and marks the job `cancelled` with NO result: a cancelled slice can never be queued or
        printed. A job that already finished is left exactly as it is. -> the job, or None when there is none."""
        job = self.jobs.get(job_id)
        if job is None:
            return None
        if job.state not in ("queued", "running"):
            return job
        t = self._job_tasks.get(job_id)
        if t is not None and not t.done():
            t.cancel()
            try:
                await t
            except asyncio.CancelledError:
                pass
            except Exception:                                    # noqa: BLE001 -- it is being stopped either way
                _log.exception("slice %s raised while being cancelled", job_id)
        job.state, job.stage, job.percent = "cancelled", "cancelled", None
        job.message = "Cancelled. Nothing was kept from this slice."
        job.result, job.baseline, job.plan = None, None, None
        return job

    def _bambu_trays(self, body: dict[str, Any], printer: dict[str, Any] | None, store: ProfileStore,
                     eng: dict[str, Any], materials: list[dict[str, Any]] | None) -> dict[str, Any]:
        """The Bambu Studio part of a request. ``body["trays"]``: one loaded tray ``slot`` per filament of the slice (as
        ``materials[]`` numbers them), the customer's choice. Given, each filament's preset is chosen to MATCH its
        tray's reel (Bambu's own preset for the reel's code, else the Generic one of its material), its colour is the
        reel's, and its PrintTool is the one the tray feeds. Sets ``body["filament"]`` (and ``machine`` if absent)."""
        out: dict[str, Any] = {"engine": eng, "store": store, "install": self.bambu_install(),
                               "printer_id": (printer or {}).get("id"), "notes": []}
        trays = body.get("trays")
        if trays is None:
            return out
        if not isinstance(trays, list) or not trays or any(isinstance(t, bool) or not isinstance(t, int) for t in trays):
            raise RequestError(422, "trays must list one loaded tray (its slot number) for each colour of the slice.",
                               "Pick a tray for each colour.")
        by_slot = {m.get("slot"): m for m in (materials or []) if isinstance(m, dict)}
        if not by_slot:
            raise RequestError(409, "The hub cannot see which reels are loaded on this printer right now, so it cannot "
                               "match the slice to them.", "Check the printer is on and connected, then try again.")
        mname = str(body.get("machine") or "")
        if not mname:
            listed = self.presets_for(printer or {})
            mname = next((m["name"] for m in listed.get("machine") or [] if m["name"].endswith(" 0.4 nozzle")),
                         (listed.get("machine") or [{}])[0].get("name", ""))
            body["machine"] = mname
        names, colours, tools, chosen = [], [], [], {}
        for i, slot in enumerate(trays, start=1):
            m = by_slot.get(slot)
            if m is None:
                raise RequestError(422, f"Tray {slot} chosen for colour {i} is empty or not reported by the printer.",
                                   "Pick a loaded tray.")
            if m.get("tool") is None:
                raise RequestError(422, f"The printer did not say which PrintTool tray {slot} feeds, so the slice cannot "
                                   "be told which tool to use.", "Start it from Bambu Studio for now.")
            try:
                name, how = bambu_cli.choose_filament(store, mname, ftype=str(m.get("type") or ""),
                                                      tray_info_idx=m.get("filament_id"),
                                                      printer_label=(printer or {}).get("name") or "this printer")
            except bambu_cli.FilamentChoiceError as e:
                raise RequestError(422, e.reason, e.fix) from None
            if how != "bambu_preset":
                out["notes"].append(f"Colour {i} uses the {name} profile: Bambu Studio has no profile for that exact "
                                    "reel, so the closest one of the same material was used.")
            names.append(name)
            colours.append(m.get("colour_hex"))
            tools.append(int(m["tool"]))
            chosen[i] = slot
        body["filament"] = names
        out.update(trays=chosen, tools=tools, colours=colours)
        return out

    def _engine_kw(self, job: Job, n_filaments: int | None = None, mixed: bool = True) -> dict[str, Any]:
        """The Orca-choosing arguments of a slice or export. An ordinary job gets exactly what it always got
        (``store`` + ``orca_path``); a preview job gets the preview's binary, store, ``--datadir`` and list tag; a
        Bambu Studio job gets its install, store, the printer's engine block and the chosen tools and colours.

        A Bambu Studio colour-mixing job also gets the heavy-slice guard, on every one of its slices. Its slices without the
        mix (``mixed`` False: the baseline, the unmixed comparison) load only the physical filaments, so the tools and
        colours are cut to ``n_filaments`` and the loose model prints in filament 1."""
        if job.bambu is not None:
            b = job.bambu
            tools, colours = b.get("tools"), b.get("colours")
            if n_filaments is not None:
                tools = None if tools is None else list(tools)[:n_filaments]
                colours = None if colours is None else list(colours)[:n_filaments]
            kw = {"store": b["store"], "install": b.get("install"), "engine": b["engine"], "tools": tools,
                  "colours": colours, "scopes": dict(self.profiles().scopes)}
            if job.mix is not None:
                kw["guard"] = self.heavy_guard
                if mixed and b.get("filament_ids"):
                    kw["filament_ids"] = b["filament_ids"]
            return kw
        if job.engine is None:
            return {"store": self.profiles(), "orca_path": self.orca_path}
        return {"store": job.engine.store, **job.engine.kw()}

    # -- Compare: the same request sliced twice (compare.py)
    KEEP_COMPARES = 20

    async def compare(self, body: dict[str, Any], printer: dict[str, Any] | None = None,
                      owned: list[dict[str, Any]] | None = None, loaded: list[str | None] | None = None) -> dict[str, Any]:
        """Queue the same slice twice: on the OrcaSlicer the hub slices with and on a second one. -> the comparison's
        status (poll ``compare_status``). The second is the OTHER installed OrcaSlicer (``other_engine``: 2.4.2 while the
        hub slices with 2.5.1) or, when a request asks for ``"orca": "preview"`` and a preview ships, the preview. Both
        version checks must pass before either is queued. Nothing is sent to any printer."""
        if bambu_cli.engine_for(printer) is not None:
            cap = await self.compare_capability_for(printer)
            raise RequestError(409, cap["can_compare_reason"] + " Nothing was sliced.", "Slice it normally.")
        if body.get("mix") is not None:
            raise RequestError(422, "A slice with colour mixing cannot be compared, because OrcaSlicer "
                               f"{orca_choice.PREVIOUS.version} cannot mix colours.",
                               'Slice it with POST /v1/slicer/slice and "mix_compare": true to see what mixing adds.')
        try:
            want_preview = orca_preview.wants_preview(body.get("orca"))
        except ValueError as e:
            raise RequestError(422, str(e), 'Leave orca out to compare with the other OrcaSlicer.') from None
        normal_body = {k: v for k, v in body.items() if k != "orca"}
        if want_preview:
            engine = self.preview_engine({**normal_body, "orca": "preview"})
        else:
            engine = self.other_engine(normal_body, printer)
        await self._refuse_mismatched_orca()
        await self._refuse_mismatched_orca(engine)
        a = await self.submit(normal_body, printer, owned=owned, loaded=loaded)
        if want_preview:
            b = await self.submit({**normal_body, "orca": "preview"}, printer, owned=owned, loaded=loaded)
        else:
            b = await self.submit(self._one_filament_per_colour(normal_body), printer, owned=owned, loaded=loaded,
                                  other=engine)
        cid = uuid.uuid4().hex[:12]
        self.compares[cid] = {"created": time.time(), "normal": a.id, "preview": b.id, "summary": None}
        while len(self.compares) > self.KEEP_COMPARES:
            self.compares.pop(next(iter(self.compares)))
        return await self.compare_status(cid)

    async def compare_status(self, cid: str) -> dict[str, Any] | None:
        """The comparison now. On the wire the second slice keeps its old name, ``preview`` (``preview_job``,
        ``summary.preview_orca``, each row's ``preview``), so older apps read it unchanged; ``with`` says what it is
        (``"other"`` or ``"preview"``) and ``compare_with`` its version."""
        rec = self.compares.get(cid)
        if rec is None:
            return None
        ja, jb = self.jobs.get(rec["normal"]), self.jobs.get(rec["preview"])
        eng = jb.engine if jb is not None else None
        kind = eng.kind if eng is not None else "other"
        out: dict[str, Any] = {"compare_id": cid, "normal_job": rec["normal"], "preview_job": rec["preview"],
                               "with": kind, "used_for_normal_slicing": False,
                               "compare_with": orca_version.shown(eng.settings_for) if eng is not None else None,
                               "presets_lent": bool(eng is not None and eng.borrowed),
                               "profiles_note": (orca_preview.PROFILES_NOTE if kind == "preview" else
                                                 f"OrcaSlicer {orca_version.shown(eng.settings_for)} has no presets for "
                                                 f"this printer, so both slices used the OrcaSlicer "
                                                 f"{orca_choice.active().version} presets." if eng is not None and eng.borrowed
                                                 else "Each version sliced with its own presets, as it would if "
                                                 "PrinterPilot used it.")}
        if ja is None or jb is None:
            out.update(state="failed", message="One of the two slices is no longer kept on the hub. Compare again.")
            return out
        out["jobs"] = {"normal": ja.to_dict(), "preview": jb.to_dict()}
        normal_v = orca_version.shown(await asyncio.to_thread(orca_version.served_settings_version)) or "normal"
        other_v = out["compare_with"] or "preview"
        if ja.state in ("queued", "running") or jb.state in ("queued", "running"):
            out.update(state="running", message=f"Slicing on OrcaSlicer {normal_v} and on {other_v}, one after the other.")
            return out
        bad = [(n, j) for n, j in ((normal_v, ja), (other_v, jb))
               if j.state == "failed" or j.result is None or not j.result.gcode_path]
        if bad:
            out.update(state="failed", message="; ".join(
                f"The slice on OrcaSlicer {n} failed: "
                f"{j.message or (j.result.error.message if j.result and j.result.error else 'no file')}"
                for n, j in bad))
            return out
        if rec["summary"] is None:
            labels = dict(self.labels())
            other_schema = (self.preview_schema(eng.preview) if eng is not None and eng.preview is not None
                            else (self._other[1] if self._other is not None else None))
            for k, d in (other_schema.keys.items() if other_schema else ()):
                labels.setdefault(k, d.label)
            ma = await asyncio.to_thread(compare_mod.measure, ja.result.gcode_path)
            mb = await asyncio.to_thread(compare_mod.measure, jb.result.gcode_path)
            rec["summary"] = compare_mod.summarise(ma, mb, normal_version=normal_v, preview_version=other_v,
                                                   labels=labels)
        out.update(state="done", message="Both slices finished.", summary=rec["summary"])
        return out

    @staticmethod
    def _plate_for(model: Path, plate: Any) -> dict[str, Any]:
        """The plate options for a slice. A plate that ``adapt.copies`` laid out on purpose is sliced as laid out (arrange
        off) unless the caller says otherwise: Orca's own arrange would re-pack the copies and overrule the fit."""
        out = dict(plate or {})
        if "arrange" not in out:
            from ..adapt import copies
            if copies.is_laid_out(model):
                out["arrange"] = False
        return out

    @staticmethod
    def _check_limits(machine, process, fils, overrides, printer, owned) -> "limits.Report":
        """`limits.check_settings` over each filament's merged settings (a multi-colour slice has several), with the
        findings de-duplicated so one bad bed temperature is said once, not once per reel."""
        merged_report = limits.Report()
        seen: set[tuple[str, str, str]] = set()
        for f in fils:
            merged = {**machine.settings, **f.settings, **process.settings, **overrides}
            r = limits.check_settings(merged, printer, owned=owned, machine=machine.settings)
            merged_report.target = r.target
            for i in r.issues:
                k = (i.rule, i.key, str(i.value))
                if k not in seen:
                    seen.add(k)
                    # A FILAMENT setting given as an override applies to EVERY filament in the slice (runner.
                    # build_preset_files). So when several filaments are loaded and the bad value came from ONE
                    # filament's own preset, an automatic fix would also rewrite the others: it would raise a 215 °C
                    # PLA to 300 °C to cure a PETG. No fix is offered then, and the sentence says where to change it.
                    if len(fils) > 1 and i.rule in limits.FILAMENT_RULES and i.key not in overrides and i.set_to:
                        i.set_to = {}
                        i.fix += (f" This comes from {f.name}. Change it on that filament: a change made here would "
                                  "apply to every filament in the slice.")
                    merged_report.issues.append(i)
            for u in r.unchecked:
                if u not in merged_report.unchecked:
                    merged_report.unchecked.append(u)
        return merged_report

    @staticmethod
    def _merged(machine, process, fils, overrides=None) -> dict[str, Any]:
        """The settings in force: machine, then filament, then process (the preset the customer edits), then the
        customer's own overrides."""
        cur: dict[str, Any] = {}
        for src in (machine, *fils, process):
            cur.update(src.settings)
        for k, v in (overrides or {}).items():
            cur[k] = v
        return cur

    def _preset_choices(self, printer: dict[str, Any] | None, body: dict[str, Any]) -> dict[str, dict[str, Any]]:
        """The machine, print and filament presets the assistant may switch to: the ones Orca lists as made for this
        printer's model (``presets_for``), never a preset for another machine. A filament choice is offered only when
        the slice has ONE filament, so choosing never silently drops another."""
        if not printer:
            return {}
        try:
            listed = self.profiles().presets_for(printer)
        except Exception:                              # a missing profile library means no preset choices, not no ask
            return {}
        out: dict[str, dict[str, Any]] = {}
        for kind in KINDS:
            cur = body.get(kind)
            if isinstance(cur, list):
                if len(cur) != 1:
                    continue
                cur = cur[0]
            names = [e["name"] for e in listed.get(kind, []) if e.get("compatible", "yes") == "yes"][:400]
            if cur and names:
                out[kind] = {"current": str(cur), "choices": names}
        return out

    async def ask(self, body: dict[str, Any], printer: dict[str, Any] | None, provider: Any) -> dict[str, Any]:
        """"Make this stronger": the AI proposes typed edits (``ask.slice``), then THIS is an ordinary slice request whose
        ``proposals`` are those edits, so every existing rule (locks, intent map, plan card, baseline run) applies
        unchanged. -> {"started": bool, "job"?: job dict, "ai": {...}, "changes": [...]}."""
        from ..ask import slice as ask_slice          # local: ask imports the slicer, so avoid a cycle at import time
        request = body.get("request")
        if not isinstance(request, str) or not request.strip():
            raise RequestError(422, "Say what you want changed.", 'Pass request, e.g. "make this stronger".')
        self._model_file(body)                               # a bad model is refused before the AI is asked anything
        await self._refuse_mismatched_orca(self.preview_engine(body))   # and so is a slice this Orca would be refused
        locks = {str(k) for k in (body.get("locks") or [])}
        machine, process, fils = await asyncio.to_thread(self._resolve, body, printer)
        current = self._merged(machine, process, fils, body.get("overrides"))
        ftype = fils[0].settings.get("filament_type")
        fclass = intent_mod.filament_class((ftype[0] if ftype else "") if isinstance(ftype, list) else ftype)
        facts: list[dict[str, Any]] = []
        prev = self.jobs.get(str(body.get("job_id") or ""))
        if prev is not None and prev.plan:
            facts.append({"changes": prev.plan.get("changes"), "deltas": prev.plan.get("deltas"),
                          "risks": prev.plan.get("risks")})
        ans = await ask_slice.propose_slice_changes(
            provider, self.reach(), request=request, current=current, locks=locks, printer=printer,
            printer_class=(printer or {}).get("shape"), filament_class=fclass, labels=self.labels(),
            facts=facts, confirmed=self.reach().normalise_confirmations(body.get("confirmed")),
            presets=self._preset_choices(printer, body), im=self.intent)
        if not ans.ok:
            return {"started": False, "message": ans.message, "ai": ans.info(), "changes": []}
        sub = {k: v for k, v in body.items() if k not in ("request", "job_id")}
        sub.update({k: [v] if isinstance(body.get(k), list) else v for k, v in ans.preset_choices.items()})
        sub["proposals"] = [*(body.get("proposals") or []),
                            *({"key": p.key, "value": p.value, "why": p.why} for p in ans.proposals)]
        job = await self.submit(sub, printer)
        return {"started": True, "job": job.to_dict(), "message": ans.message, "ai": ans.info(), "changes": ans.changes}

    async def _project_with_objects(self, job: Job, model: Path, machine, process, fils,
                                    reqs: list[objset.ObjectRequest], layer_height: Any) -> Path:
        """This job's own copy of ``model`` with the per-object settings written in. -> its path. Raises
        ``ObjectSettingsError`` with a sentence when it cannot be made. The customer's file is only ever read."""
        work = runner.jobs_root() / f"{job.id}-project"
        job.workdirs.append(str(work))
        work.mkdir(parents=True, exist_ok=True)
        src = model
        if not objset.is_orca_project(model):
            # An STL (or a plain 3MF): Orca saves it as its own project first, so the settings go into Orca's format.
            src = work / f"{model.stem}-orca.3mf"
            ok, why = await runner.export_3mf(model, src, machine, process, fils, **self._engine_kw(job),
                                              timeout_s=min(self.timeout_s, 300.0))
            if not ok:
                raise objset.ObjectSettingsError(422, why)
            before = await asyncio.to_thread(objset.list_objects, model)
            after = await asyncio.to_thread(objset.list_objects, src)
            if len(before["objects"]) != len(after["objects"]):
                raise objset.ObjectSettingsError(
                    422, f"OrcaSlicer saw {len(after['objects'])} objects in this file where the hub listed "
                    f"{len(before['objects'])}, so I cannot tell which object each setting is for. Nothing was sliced.",
                    "Open the file in OrcaSlicer, save it as a project, and use that file.")
            ids = [o["id"] for o in after["objects"]]
            reqs = [objset.ObjectRequest(ids[r.index - 1], r.index, r.name, r.overrides, r.ranges) for r in reqs]
        dst = work / f"{model.stem}-objects.3mf"
        job.object_settings = await asyncio.to_thread(objset.write_project, src, dst, reqs, layer_height=layer_height)
        return dst

    def paint_filaments(self, body: dict[str, Any], model: Path, printer: dict[str, Any] | None,
                        loaded: list[str | None]) -> dict[str, Any]:
        """What the paint screen's colour picker offers for this slice: ``{filament_limit, filaments: [{number, colour,
        name, preset}]}``, by the same rule the painted copy is written with, or ``{filaments_error}`` in a sentence.
        Read-only. ``body`` carries the slice's own presets (machine, process, filament)."""
        try:
            machine, _process, fils = self._resolve(body, printer)
        except RequestError as e:
            return {"filaments_error": e.reason}
        limit = paint_mod.filament_limit(machine.settings)
        n = limit if limit < paint_mod.MAX_FILAMENT else max(len(fils), len([c for c in loaded if c]), 1)
        names = [f.name for f in fils] + [fils[-1].name] * max(0, n - len(fils))
        own = paint_mod.project_colours(model) if objset.is_orca_project(model) else []
        preset = [paint_mod._first(fils[min(i, len(fils) - 1)].settings.get("filament_colour")) for i in range(n)]
        colours = paint_mod.slice_colours(n, own, loaded, preset, own)
        return {"filament_limit": limit, "filaments": paint_mod.describe_filaments(colours, names)}

    async def _project_with_paint(self, job: Job, model: Path, current: Path, machine, process, fils,
                                  strokes: list[paint_mod.Stroke], settings: dict[str, str], notes: list[str],
                                  loaded: list[str | None] | None = None) -> Path:
        """This job's own copy of ``current`` (the customer's file, or the copy that already carries per-object settings) with
        the painting written onto its triangles. -> its path. Raises ``PaintError``. The customer's file is only ever read."""
        work = runner.jobs_root() / f"{job.id}-project"
        if str(work) not in job.workdirs:
            job.workdirs.append(str(work))
        work.mkdir(parents=True, exist_ok=True)
        src = current
        if not objset.is_orca_project(current):
            src = work / f"{model.stem}-orca.3mf"
            ok, why = await runner.export_3mf(current, src, machine, process, fils, **self._engine_kw(job),
                                              timeout_s=min(self.timeout_s, 300.0))
            if not ok:
                raise paint_mod.PaintError(422, why)
        # The strokes are in the frame of the file the customer looked at. Orca re-centres an STL when it saves it as a
        # project, so the strokes follow each object's move; an Orca project of the customer's own is its own frame.
        moves = None if objset.is_orca_project(model) else await asyncio.to_thread(paint_mod.frame_moves, model, src)
        dst = work / f"{model.stem}-painted.3mf"
        # COLOUR: the copy carries one colour per filament of the slice (Orca refuses a project whose colour list is
        # shorter than its filaments, measured), by the same rule the paint screen's picker shows.
        colours = None
        filaments = None
        if any(s.kind == "colour" for s in strokes):
            own = paint_mod.project_colours(model) if objset.is_orca_project(model) else []
            have = paint_mod.project_colours(src)
            preset = [paint_mod._first(f.settings.get("filament_colour")) for f in fils]
            colours = paint_mod.slice_colours(len(fils), own, list(loaded or []), preset, have)
            filaments = paint_mod.describe_filaments(colours, [f.name for f in fils])
        got = await asyncio.to_thread(paint_mod.write_project, src, dst, strokes, moves=moves, filament_colours=colours)
        if filaments is not None:
            got["filaments"] = filaments
        if not any(got["triangles_painted"].values()):
            raise paint_mod.PaintError(422, "None of your painting touched the model, so nothing was sliced.",
                                       "Paint on the model itself, or clear the painting to slice without it.")
        got.pop("project", None)
        job.paint = {**got, "settings": dict(settings), "notes": [*notes, *got["notes"]]}
        job.warnings.extend(got["notes"])
        return dst

    # -- colour mixing (mixing.py): OrcaSlicer 2.5 and later
    def mix_engine(self, body: dict[str, Any]) -> PreviewEngine | None:
        """None (an ordinary slice) for a slice that carries ``mix`` while the hub slices with OrcaSlicer 2.5.1, or a
        plain-English refusal while it is set back to 2.4.2, which cannot mix (orca_choice.py). Previously, a mix was
        always a preview slice; an app from then still sends ``"orca": "preview"`` with it, which is accepted and means the
        same (the preview is retired). ``"normal"`` is accepted too."""
        if not isinstance(body.get("mix"), list):
            raise RequestError(422, "mix must be a list of mixed colours.",
                               'For example "mix": [{"components": [1, 2], "ratio": [50, 50]}].')
        if body.get("orca") not in (None, "", "preview", "normal"):
            raise RequestError(422, 'orca must be "preview", "normal" or left out.', "Leave orca out with mix.")
        if not orca_choice.active().can_mix:
            raise RequestError(409, orca_choice.MIX_NEEDS_25, orca_choice.MIX_NEEDS_25_FIX)
        return None

    def mix_estimate_request(self, body: dict[str, Any], printer: dict[str, Any] | None) -> dict[str, Any]:
        """``POST /v1/slicer/mix/estimate``: what a mix costs in tool changes and time, before anything is sliced. Pure
        arithmetic plus, when a model is named, reading its height. Works whether or not the preview is on (it says which)."""
        raw = body.get("mix")
        n_phys = body.get("filaments", 4)
        if not isinstance(n_phys, int) or isinstance(n_phys, bool) or n_phys < 2:
            raise RequestError(422, "filaments must be how many filaments the slice loads (2 or more).")
        try:
            mixes, notes = mixing.check_request(raw, n_phys)
        except mixing.MixError as e:
            raise RequestError(e.status, e.reason, e.fix) from None
        height = body.get("height_mm")
        if height is None:
            if not body.get("model_path"):
                raise RequestError(422, "Say how tall the mixed part is (height_mm) or which model it is (model_path).")
            from ..sites.fit import model_height
            height = model_height(self._model_file(body))
            if height is None:
                raise RequestError(422, "The model's height could not be read.", "Send height_mm instead.")
        try:
            height = float(height)
            lh = float(body.get("layer_height", 0.2))
            first = float(body.get("first_layer_height", lh))
        except (TypeError, ValueError):
            raise RequestError(422, "height_mm, layer_height and first_layer_height must be numbers.") from None
        if not (0 < height <= 2000 and 0.02 <= lh <= 1.0 and 0.02 <= first <= 1.0):
            raise RequestError(422, "height_mm, layer_height or first_layer_height is out of range.")
        name = " ".join(str(x) for x in (body.get("machine"), (printer or {}).get("model"), (printer or {}).get("name"),
                                         (printer or {}).get("shape")) if x)
        secs = mixing.seconds_per_change({}, name)
        per = [mixing.estimate(m, height, lh, first, secs) for m in mixes]
        cap = self.mix_capability_for(printer)
        can = cap["can_mix"]
        return {"per_mix": per, "notes": notes, "seconds_per_change": secs,
                "basis": mixing.ESTIMATE_BASIS,
                "slicing_available": can,
                **({} if can else {"slicing_note": cap["can_mix_reason"]})}

    def mix_capability_for(self, printer: dict[str, Any] | None) -> dict[str, Any]:
        """``can_mix`` (+ reason, fix, ``mix_engine``) for THIS printer: Bambu Studio's answer for a printer it slices (the
        H3C), else the hub's OrcaSlicer answer (orca_choice.mix_capability). What the apps gate "Mix a colour" on."""
        if bambu_cli.engine_for(printer) is not None:
            return bambu_cli.mix_capability(self.bambu_install)
        return {**orca_choice.mix_capability(), "mix_engine": "orcaslicer"}

    @staticmethod
    def _mix_estimate(model: Path, mixes: list[mixing.Mix], merged: dict[str, Any], machine) -> dict[str, Any]:
        """The cost of the mix before slicing: extra tool changes and time, whole layers and fine layers, per mix and in
        total. It assumes each mixed object runs the full height of the model; the finished slice says what it really is."""
        from ..sites.fit import model_height
        whole = model_height(model)
        per_object = mixing.object_heights(model)
        lh = _f0(merged.get("layer_height")) or 0.2
        first = _f0(merged.get("initial_layer_print_height")) or lh
        secs = mixing.seconds_per_change(machine.settings, machine.name)
        heights = [mixing.mix_height(m, whole, per_object) for m in mixes]
        if any(h is None for h in heights):
            return {"error": "The model's height could not be read, so the extra tool changes cannot be estimated."}
        per = [mixing.estimate(m, h, lh, first, secs) for m, h in zip(mixes, heights)]
        chosen = [p[p["chosen"]] for p in per]
        total_n = sum(c["tool_changes"] for c in chosen)
        total_t = None if secs is None else sum(c["extra_time_s"] for c in chosen)
        sentence = f"About {mixing._about(total_n)} extra tool changes"
        sentence += f", {mixing._minutes(total_t)}." if total_t is not None else \
            ". How long they take on this printer has not been measured, so no time is given."
        return {"per_mix": per, "tool_changes": total_n, "extra_time_s": total_t, "sentence": sentence,
                "seconds_per_change": secs, "basis": mixing.ESTIMATE_BASIS}

    async def _project_with_mix(self, job: Job, model: Path, current: Path, machine, process,
                                mix: dict[str, Any]) -> Path:
        """This job's own copy of ``current`` with one filament slot per mixed colour and the mixed objects or parts
        pointed at them (mixing.write_project). -> its path. The customer's file is only ever read."""
        work = runner.jobs_root() / f"{job.id}-project"
        if str(work) not in job.workdirs:
            job.workdirs.append(str(work))
        work.mkdir(parents=True, exist_ok=True)
        phys = mix["phys"]
        src = current
        id_map: dict[str, str] | None = None
        if job.bambu is not None:
            # BAMBU STUDIO: a loose model needs no project (it is pointed at its mixed slot with --load-filament-ids,
            # set in submit). A 3MF must be a project Bambu Studio or Orca wrote, which says which object is which.
            if current.suffix.lower() != ".3mf":
                return current
            if not objset.is_orca_project(current):
                raise mixing.MixError(422, f"{model.name} is not a Bambu Studio project, so a mixed colour cannot be "
                                      "given to its objects. Nothing was sliced.",
                                      "Open it in Bambu Studio, save it as a project, and use that file.")
        elif not objset.is_orca_project(current):
            # An STL (or a plain 3MF): Orca saves it as its own project first, with the PHYSICAL filaments only.
            src = work / f"{model.stem}-mix-orca.3mf"
            ok, why = await runner.export_3mf(current, src, machine, process, phys, **self._engine_kw(job),
                                              timeout_s=min(self.timeout_s, 300.0))
            if not ok:
                raise mixing.MixError(422, why)
            before = await asyncio.to_thread(objset.list_objects, current)
            after = await asyncio.to_thread(objset.list_objects, src)
            if len(before["objects"]) == len(after["objects"]):
                id_map = {str(b["id"]): str(a["id"]) for b, a in zip(before["objects"], after["objects"])}
        dst = work / f"{model.stem}-mixed.3mf"
        try:
            got = await asyncio.to_thread(mixing.write_project, src, dst, mix["mixes"], len(phys), mix["filament_keys"],
                                          id_map)
        except mixing.MixError as e:
            raise mixing.MixError(e.status, _mix_words(e.reason, job.bambu), _mix_words(e.fix, job.bambu)) from None
        if job.mix is not None:
            job.mix["project"] = {k: v for k, v in got.items() if k != "grown"}
            if got.get("kept_parts"):
                k = len(got["kept_parts"])
                job.warnings.append(f"{k} part{'s' if k != 1 else ''} of the mixed object{'s' if k != 1 else ''} "
                                    f"{'keep' if k != 1 else 'keeps'} the filament {'they' if k != 1 else 'it'} already "
                                    "had (for example lettering). Give a part its own mixed colour to change that.")
        return dst

    def _mix_actual(self, job: Job, unmixed: runner.SliceResult | None) -> dict[str, Any]:
        mixed = compare_mod.measure(job.result.gcode_path)
        base = compare_mod.measure(unmixed.gcode_path) if unmixed is not None and unmixed.ok and unmixed.gcode_path else None
        est = (job.mix or {}).get("estimate") or {}
        est_total = {"tool_changes": est["tool_changes"], "extra_time_s": est.get("extra_time_s")} \
            if "tool_changes" in est else None
        out = mixing.actual(mixed, base, est_total, mixing.layer_tools(job.result.gcode_path))
        if unmixed is not None and not unmixed.ok:
            out["unmixed_error"] = unmixed.error.message if unmixed.error else "The unmixed slice failed."
        return out

    async def _run(self, job: Job, model: Path, machine, process, fils, overrides, proposals, locks, plate, want_plan,
                   limit_target=None, base_overrides=None, objects=None, paint=None, mix=None):
        async def progress(p: runner.Progress) -> None:
            job.stage, job.percent, job.message = p.stage, p.percent, p.message

        # With colour mixing, everything before the mixed project is made, and every slice WITHOUT the mix (the plan card's
        # baseline, the unmixed comparison), uses only the physical filaments: a project must hold exactly the filaments
        # loaded, or Orca crashes (mixing.py).
        pre_fils = mix["phys"] if mix is not None else fils

        async def one(ov: dict[str, Any], phase: str, what: Path = model, use_fils=None):
            job.phase = phase
            work = runner.jobs_root() / f"{job.id}-{phase}"
            job.workdirs.append(str(work))
            fn = self._bambu_slice if job.bambu is not None else self._slice
            these = use_fils if use_fils is not None else fils
            kw = self._engine_kw(job, len(these), mixed=phase == "candidate") if job.bambu is not None \
                else self._engine_kw(job)
            return await fn(what, machine, process, these, ov, plate,
                            **kw, workdir=work, timeout_s=self.timeout_s, on_progress=progress)
        unmixed = None
        try:
            async with self._sem:
                job.state = "running"
                candidate_model = model
                if objects is not None:
                    job.stage, job.message = "preparing", "writing the per-object settings"
                    try:
                        candidate_model = await self._project_with_objects(job, model, machine, process, pre_fils,
                                                                           *objects)
                    except objset.ObjectSettingsError as e:
                        job.state, job.stage, job.message = "failed", "failed", e.reason
                        return
                if paint is not None:
                    job.stage, job.message = "preparing", "writing the painting onto the model"
                    try:
                        candidate_model = await self._project_with_paint(job, model, candidate_model, machine, process,
                                                                         pre_fils, *paint)
                    except paint_mod.PaintError as e:
                        job.state, job.stage, job.message = "failed", "failed", e.reason
                        return
                unmixed_model = candidate_model
                if mix is not None:
                    job.stage, job.message = "preparing", "adding the mixed colours to the model"
                    try:
                        candidate_model = await self._project_with_mix(job, model, candidate_model, machine, process, mix)
                    except (mixing.MixError, objset.ObjectSettingsError) as e:
                        job.state, job.stage, job.message = "failed", "failed", e.reason
                        return
                if want_plan:
                    job.baseline = await one(dict(base_overrides or {}), "baseline", use_fils=pre_fils)
                    if not job.baseline.ok and job.baseline.error is not None and job.baseline.error.kind == "bed_too_cold":
                        # THE COMPARISON MAY BE COLD; THE FILE MAY NOT. A TPU preset's own bed is 45 C, so a slice that
                        # RAISES it to 50 was failed by its own "before" slice (a real TPU part). There is then
                        # no plan card; the real slice below still meets the same 50 C floor by itself.
                        job.baseline = None
                        job.warnings.append("No before-and-after comparison: with the profile's own bed temperature this "
                                            "would be under 50°C, which PrinterPilot does not slice.")
                    elif not job.baseline.ok:
                        job.result, job.state = job.baseline, "failed"
                        job.stage, job.message = "failed", job.baseline.error.message if job.baseline.error else ""
                        return
                if mix is not None and mix["compare"]:
                    # THE SAME SLICE WITHOUT THE MIX, so the job can say what mixing really added (tool changes, time).
                    unmixed = await one(overrides, "unmixed", unmixed_model, use_fils=pre_fils)
                job.result = await one({**overrides, **(mix["overrides"] if mix is not None else {})}, "candidate",
                                       candidate_model)
            if not job.result.ok:
                job.state, job.stage = "failed", "failed"
                job.message = job.result.error.message if job.result.error else ""
                return
            if mix is not None and job.result.gcode_path and job.mix is not None:
                try:
                    job.mix["actual"] = await asyncio.to_thread(self._mix_actual, job, unmixed)
                except Exception as e:                                # noqa: BLE001 - the slice is still good
                    job.warnings.append(f"The finished file could not be measured for its tool changes: {e}")
            if job.bambu is not None and job.result.project_path:
                # FILE BAMBU STUDIO'S PROJECT where the send will find it from any copy of the G-code (bambu_projects.py),
                # with the trays the customer chose. Without it the printer could only be sent one filament.
                try:
                    await asyncio.to_thread(bambu_projects.remember, job.result.project_path, {
                        "printer_id": job.bambu.get("printer_id"), "engine": bambu_cli.ENGINE,
                        "trays": {str(k): v for k, v in (job.bambu.get("trays") or {}).items()},
                        # the PHYSICAL filaments' tools: a mixed slot is never loaded (slice_info does not list it)
                        "tools": (job.bambu.get("tools") or [])[:job.bambu["n_phys"]] if job.bambu.get("n_phys")
                        else job.bambu.get("tools"), "job_id": job.id})
                except Exception as e:                                # noqa: BLE001
                    job.state, job.stage = "failed", "failed"
                    job.message = f"The slice finished but its Bambu project could not be kept for sending: {e}"
                    return
            if job.result.gcode_path:
                # A sliced ADAPTED project carries the user's colour answer in its sidecar (tool N is head N). Write it down
                # against the finished file so the start can use it. Never costs the slice.
                try:
                    found_map = await asyncio.to_thread(_prepared_maps.heads_from_sidecar, model)
                    if found_map:
                        await asyncio.to_thread(self.prepared_maps.remember_file, job.result.gcode_path, *found_map)
                except Exception as e:                                # noqa: BLE001
                    job.warnings.append(f"Which head each colour goes on could not be saved with this file: {e}")
            if limit_target is not None and job.result.gcode_path:
                # The FINISHED file, against the same limits: what the printer will actually be told. A scan that
                # cannot run costs the extra check and never the slice.
                try:
                    scan = await asyncio.to_thread(scan_gcode, job.result.gcode_path)
                    found = limits.check_gcode(scan, limit_target[0], owned=limit_target[1], machine=limit_target[2])
                except Exception as e:                                # noqa: BLE001
                    found = []
                    job.warnings.append(f"The finished file could not be checked against your printer's limits: {e}")
                job.limit_issues.extend(i.to_dict() for i in found)
                job.warnings.extend(f"{i.sentence} {i.fix}".strip() for i in found)
            if job.baseline is not None:
                job.message = "checking the finished file for thin walls and overhangs"
                try:
                    risks = await plan_check.shared().check(job.result.gcode_path)      # its own process, never this one
                    job.plan = await asyncio.to_thread(
                        plan_mod.build_plan_card, job.baseline, job.result, proposals, locks,
                        labels=self.labels(), model_path=model, risks=risks)
                except Exception as e:                          # the slice is still good; say why there is no card
                    job.plan_error = f"The plan card could not be built: {e}"
            # "LAST GOOD" MEANS THE WHOLE SLICE WAS GOOD, AND A FAILURE TO RECORD IT IS NOT NOTHING (review of
            # the slicing engine). Two defects in four lines: a bare `except: pass` swallowed the error entirely,
            # and a slice whose overrides did not take effect was still blessed as last-good — which is the
            # version customers get pinned to when a canary fails, so blessing a bad one is exactly backwards.
            applied_cleanly = all(e.get("applied") for e in (job.result.override_effects or {}).values())
            # A PREVIEW slice is never "last good": that record is what the NORMAL Orca falls back to.
            if applied_cleanly and job.engine is None and job.bambu is None:
                try:
                    # off the loop: `current()` reads the Orca version, which on Windows may start Orca (up to 30 s)
                    await asyncio.to_thread(lambda: self.manifests().record_good(self.manifests().current()))
                except Exception as e:
                    job.warnings.append(f"This slice was good but could not be recorded as last-good: {e}")
            if job.result.warnings:
                job.warnings.extend(job.result.warnings)
            # A LOCK VIOLATION MUST NOT LEAVE THE JOB LOOKING CLEAN. The plan
            # card carried `ok=False`, but a consumer had to read the card to
            # find out, and the job itself said "done".
            if job.plan is not None and job.plan.get("lock_violations"):
                job.state, job.stage, job.percent = "done_with_violations", "done", 100.0
                job.message = ("Sliced, but a locked setting was changed; see the plan card.")
            else:
                job.state, job.stage, job.percent, job.message = "done", "done", 100.0, "finished"
        except asyncio.CancelledError:
            job.state, job.stage, job.message = "failed", "failed", "The hub stopped before this slice finished."
            raise
        except Exception as e:                                   # never leave a job "running" forever
            job.state, job.stage, job.message = "failed", "failed", f"Unexpected error: {e}"

    # -- calibration prints (calibration.py): Orca's Calibration menu as ordinary slicer jobs
    def _calibration_presets(self, body: dict[str, Any], printer: dict[str, Any] | None) -> tuple[dict[str, Any], list[str]]:
        """``body`` with a machine and a print preset filled in when the caller named only the filament, chosen the way
        the adapt engine chooses them (``adapt.plan.choose_machine`` / ``choose_process``: the printer's 0.4 mm profile
        unless told otherwise, and its standard quality). -> (body, sentences saying what was assumed)."""
        from ..adapt import plan as adapt_plan     # local: adapt imports the slicer
        out, notes = dict(body), []
        if out.get("machine") and out.get("process"):
            return out, notes
        if printer is None:
            raise RequestError(422, "Say which printer this calibration is for.", "Pass printer, or machine and process.")
        listed = dict(self.profiles().presets_for(printer))
        # When a printer's name matches two models ("SV08" and "SV08 MAX"), its own is the most specific one.
        models = sorted((m["model"] for m in listed.get("matched_models") or []), key=len, reverse=True)
        if models:
            own = [e for e in listed.get("machine") or [] if e["name"].startswith(models[0])]
            listed["machine"] = own or listed.get("machine") or []
        try:
            if not out.get("machine"):
                v, out["machine"], note = adapt_plan.choose_machine(listed, None, None,
                                                                    printer.get("name") or "your printer")
                out.setdefault("vendor", v)
                if note:
                    notes.append(note)
            if not out.get("process"):
                m = self.profiles().resolve(out.get("vendor") or listed["machine"][0]["vendor"], "machine", str(out["machine"]))
                nz = _f0(m.settings.get("nozzle_diameter"))
                # Only the print presets made for THIS machine (one made for the SV08 makes Orca refuse an SV08 MAX
                # with exit 239, measured): presets_for lists those made for any machine of the matched models.
                mine = []
                for e in listed.get("process") or []:
                    try:
                        cp = self.profiles().resolve(e["vendor"], "process", e["name"]).settings.get("compatible_printers")
                    except ProfileError:
                        continue
                    if not cp or str(out["machine"]) in cp:
                        mine.append(e)
                _v, out["process"], _how, _note = adapt_plan.choose_process({**listed, "process": mine},
                                                                            str(out["machine"]), nz, None, None)
        except adapt_plan.PlanError as e:
            raise RequestError(422, f"{e} So I cannot make a calibration print for it.",
                               "Pass machine, process and vendor yourself.") from None
        except ProfileError as e:
            raise RequestError(422, e.reason, "Pass machine, process and vendor yourself.") from None
        return out, notes

    def calibration_target(self, body: dict[str, Any], printer: dict[str, Any] | None):
        """-> (machine, process, filaments, calibration.Target) for a calibration request, or raises RequestError."""
        from . import calibration as calib
        if not body.get("filament"):
            raise RequestError(422, "Say which filament to calibrate.", "Pass filament (a name from GET /v1/slicer/presets).")
        full, notes = self._calibration_presets(body, printer)
        machine, process, fils = self._resolve(full, printer)
        if len(fils) != 1:
            raise RequestError(422, "A calibration print is for one filament at a time.", "Pass one filament.")
        target = calib.Target(self._merged(machine, process, fils), vendor=machine.vendor)
        target.notes = notes
        return machine, process, fils, target

    def calibrations(self, printer: dict[str, Any] | None, query: dict[str, Any]) -> dict[str, Any]:
        """``GET /v1/slicer/calibrations``: every test, with its parameters worked out for this printer (and filament,
        when named), whether it can be made here, and the tests deliberately not offered with the reason."""
        from . import calibration as calib
        target, why = None, None
        try:
            if query.get("filament"):
                *_, target = self.calibration_target(query, printer)
            else:
                full, _notes = self._calibration_presets(query, printer)
                m = self.profiles().resolve(full.get("vendor") or self.profiles().machine_models_matching(printer)[0][0],
                                            "machine", str(full["machine"]))
                target = calib.Target(dict(m.settings), vendor=m.vendor)
        except (RequestError, ProfileError, IndexError) as e:
            why = getattr(e, "reason", None) or str(e)
        out = calib.catalogue(target, calib.calib_root(self.orca_path))
        if target is None:
            for t in out["tests"]:
                t["available"], t["why_not"] = False, why or "I have no slicing profile for this printer."
        return out

    async def submit_calibration(self, test_id: str, body: dict[str, Any], printer: dict[str, Any] | None = None,
                                 owned: list[dict[str, Any]] | None = None) -> Job:
        """Start one calibration print as an ordinary slicer job. NEVER sends anything to a printer: the result is a
        G-code file the customer may print through the ordinary routes, by their own choice."""
        from . import calibration as calib
        test = calib.TESTS.get(test_id)
        if test is None:
            known = [t for t in calib.TESTS] + [x["id"] for x in calib.NOT_OFFERED]
            gone = next((x for x in calib.NOT_OFFERED if x["id"] == test_id), None)
            if gone:
                raise RequestError(422, f"{gone['name']} is not offered. {gone['why_not']}")
            raise RequestError(404, f"There is no calibration called {test_id}.", f"Use one of: {', '.join(known)}.")
        if body.get("params") is not None and not isinstance(body.get("params"), dict):
            raise RequestError(422, "params must be an object of setting: value.")
        orca = await self._refuse_mismatched_orca()
        machine, process, fils, target = await asyncio.to_thread(self.calibration_target, body, printer)
        why = test.available(target)
        if why:
            raise RequestError(422, why)
        root = calib.calib_root(self.orca_path)
        if not (root / test.model).is_file():
            raise RequestError(422, test.describe(target, root).get("why_not") or "The calibration model is missing.")
        try:
            params = test.check_params(target, body.get("params"))
            plan = test.plan(target, params)
        except calib.CalibrationError as e:
            raise RequestError(e.status, e.reason, e.fix, **e.extra) from None
        overrides = dict(plan.overrides)
        preset_view = self._merged(machine, process, fils)
        plate_choice = plates.choose(printer, machine.settings, preset_view, overrides,
                                     can_set=plates.KEY in self.profiles().scopes or plates.KEY in preset_view)
        overrides = {**plate_choice.set_to, **overrides}
        rep = self._check_limits(machine, process, fils, overrides, printer, owned)
        if rep.stops:
            first = rep.stops[0]
            raise RequestError(422, first.sentence, first.fix, limit_issues=[i.to_dict() for i in rep.issues])
        job = Job(id=uuid.uuid4().hex[:12], created=time.time(),
                  summary={"model": Path(test.model).name, "machine": machine.name, "process": process.name,
                           "filament": [f.name for f in fils], "overrides": dict(plan.overrides),
                           "bed_plate": plate_choice.plate, "locks": [],
                           "calibration": {"test": test.id, "name": test.name, "params": params,
                                           "how_to_read": test.read, **plan.summary()}})
        job.limit_issues = [i.to_dict() for i in rep.looks]
        job.warnings.extend(f"{i.sentence} {i.fix}".strip() for i in rep.looks)
        job.warnings.extend(plate_choice.notes)
        job.warnings.extend(target.notes)
        if orca.matches is None and orca.settings_for:
            job.warnings.append(orca.message)
        self.jobs[job.id] = job
        self._prune()
        t = asyncio.create_task(self._run_calibration(job, plan, root / test.model, machine, process, fils, overrides,
                                                      target, limit_target=(printer, list(owned or []), dict(machine.settings))))
        self._track(job, t)
        return job

    async def _calibration_project(self, job: Job, plan, model: Path, machine, process, fils, target) -> Path:
        """Orca's calibration model, cut, placed and carrying the test's settings, as an Orca project. -> its path."""
        from . import calibration as calib
        work = runner.jobs_root() / f"{job.id}-calibration"
        job.workdirs.append(str(work))
        work.mkdir(parents=True, exist_ok=True)
        store = self.profiles()
        t_out = min(self.timeout_s, 300.0)

        async def export(src: Path, dst: Path) -> None:
            ok, why = await runner.export_3mf(src, dst, machine, process, fils, store=store, orca_path=self.orca_path,
                                              timeout_s=t_out)
            if not ok:
                raise calib.CalibrationError(500, why)
        centre = target.bed_centre()
        if plan.kind == "tower":
            # Orca opens its own .drc and saves it as a project; we cut that mesh, then Orca imports the result.
            first = work / "orca-model.3mf"
            await export(model, first)
            v, t, _name = await asyncio.to_thread(calib.read_project_mesh, first)
            v, t = await asyncio.to_thread(calib.shape_tower, v, t, plan, centre)
            stl = work / f"{model.stem}.stl"
            await asyncio.to_thread(calib.write_stl, stl, v, t)
            imported = work / "imported.3mf"
            await export(stl, imported)
            scale = (1.0, 1.0, 1.0)
        else:
            imported = work / "imported.3mf"
            await export(model, imported)
            scale = plan.scale
        placed = work / "placed.3mf"
        await asyncio.to_thread(calib.place_objects, imported, placed, scale, centre)
        listing = await asyncio.to_thread(objset.list_objects, placed)
        reqs: list[objset.ObjectRequest] = []
        for o in listing["objects"]:
            ov = dict(plan.object_overrides)
            if plan.flow is not None:
                ratio = calib.flow_ratio_for(o["name"], *plan.flow)
                if ratio is None:
                    raise calib.CalibrationError(500, f"Orca's flow model has a square called {o['name']!r} that the hub "
                                                 "cannot read a flow change from. Nothing was sliced.")
                ov["print_flow_ratio"] = f"{ratio:.6g}"
                plan.per_object[o["name"]] = {"print_flow_ratio": ov["print_flow_ratio"]}
            ranges = None
            if plan.band_setting:
                ranges = [{"from_mm": b.from_mm, "to_mm": b.to_mm,
                           "overrides": {plan.band_setting: f"{b.set_to:g}", "layer_height": f"{plan.layer_height:g}"}}
                          for b in plan.bands]
            reqs.append(objset.ObjectRequest(o["id"], int(o["index"]), o["name"], ov, ranges))
        if plan.kind == "tower" and len(reqs) != 1:
            raise calib.CalibrationError(500, f"OrcaSlicer saw {len(reqs)} objects in the cut tower, not one. Nothing was sliced.")
        final = work / f"{plan.test}.3mf"
        job.object_settings = await asyncio.to_thread(objset.write_project, placed, final, reqs,
                                                      layer_height=plan.layer_height)
        if plan.band_gcode:
            await asyncio.to_thread(calib.add_custom_gcode, final, plan.bands)
        return final

    async def _run_calibration(self, job: Job, plan, model: Path, machine, process, fils, overrides, target,
                               limit_target=None) -> None:
        from . import calibration as calib

        async def progress(p: runner.Progress) -> None:
            job.stage, job.percent, job.message = p.stage, p.percent, p.message
        try:
            async with self._sem:
                job.state, job.stage, job.message = "running", "preparing", "making the calibration model"
                try:
                    project = await self._calibration_project(job, plan, model, machine, process, fils, target)
                except (calib.CalibrationError, objset.ObjectSettingsError) as e:
                    job.state, job.stage, job.message = "failed", "failed", e.reason
                    return
                work = runner.jobs_root() / f"{job.id}-candidate"
                job.workdirs.append(str(work))
                job.result = await self._slice(project, machine, process, fils, overrides, {"arrange": False},
                                               store=self.profiles(), workdir=work, orca_path=self.orca_path,
                                               timeout_s=self.timeout_s, on_progress=progress)
            if not job.result.ok:
                job.state, job.stage = "failed", "failed"
                job.message = job.result.error.message if job.result.error else ""
                return
            job.summary["calibration"]["per_object"] = {k: dict(v) for k, v in plan.per_object.items()}
            ok, sentence, evidence = await asyncio.to_thread(calib.verify, plan, job.result.gcode_path)
            job.summary["calibration"]["verified"] = {"ok": ok, "message": sentence, "evidence": evidence}
            if not ok:
                job.state, job.stage, job.message = "failed", "failed", sentence
                return
            if limit_target is not None and job.result.gcode_path:
                try:
                    scan = await asyncio.to_thread(scan_gcode, job.result.gcode_path)
                    found = limits.check_gcode(scan, limit_target[0], owned=limit_target[1], machine=limit_target[2])
                except Exception as e:                                # noqa: BLE001
                    found = []
                    job.warnings.append(f"The finished file could not be checked against your printer's limits: {e}")
                job.limit_issues.extend(i.to_dict() for i in found)
                job.warnings.extend(f"{i.sentence} {i.fix}".strip() for i in found)
            if job.result.warnings:
                job.warnings.extend(job.result.warnings)
            job.state, job.stage, job.percent, job.message = "done", "done", 100.0, "finished"
        except asyncio.CancelledError:
            job.state, job.stage, job.message = "failed", "failed", "The hub stopped before this slice finished."
            raise
        except Exception as e:                                   # never leave a job "running" forever
            job.state, job.stage, job.message = "failed", "failed", f"Unexpected error: {e}"

    def _prune(self) -> None:
        while len(self.jobs) > KEEP_JOBS:
            old = min((j for j in self.jobs.values() if j.state in ("done", "failed", "cancelled")), key=lambda j: j.created,
                      default=None)
            if old is None:
                return
            del self.jobs[old.id]
            root = runner.jobs_root().resolve()
            for w in old.workdirs:
                try:
                    wp = Path(w).resolve()
                    if root in wp.parents:
                        shutil.rmtree(wp, ignore_errors=True)
                except OSError:
                    pass

    async def close(self) -> None:
        pending = [*self._tasks, *self._defaults_inflight.values()]
        for t in pending:
            t.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
