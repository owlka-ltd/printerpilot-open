"""Filament reels: how much is left on a reel, and will this print finish on it (docs/HUB-API-CONTRACT.md,
"Filament").

READ-ONLY TOWARD THE PRINTER. This module sends nothing to any printer: it reads the printer's own job history,
its live status and a file's slicer estimate, and keeps its own books. Nothing here is on the printer-safety
allowlist's side of the line.

THE ARITHMETIC. A reel's remaining filament is a starting figure minus what the printer says each print used:

    remaining = anchor - sum(grams of every print that STARTED after the anchor was set)

`filament_used` (mm of filament the printer pushed, Klipper's own count) comes from the printer's job history, and is
converted to grams with THAT REEL's density and diameter, never a global constant. PETG, ABS and TPU are not PLA. On the
user's U1 the printer's count agreed with the slicer's plan to within 0.009-0.249% across 17 completed jobs (measured
live; the three in the test fixture happen to sit in 0.03-0.14%, so do NOT read that tighter range as the ceiling). That
is the per-print error, and `PER_PRINT_MARGIN_FRAC` (1%) is deliberately several times it. The reel-level error is
dominated by two things the printer does not count: the starting weight (a stated figure, real reels vary) and any
filament moved by hand (loading, unloading, purging).

EVERY NUMBER SAYS WHAT IT IS. Each reel carries a `confidence`:

    weighed           the customer weighed it; as good as their scale
    label             a new reel at its label weight: a stated figure, not a measurement
    spoolman          imported from the customer's own Spoolman, at Spoolman's figure: somebody else's count
    counted           an anchor minus N prints: drifts as prints add up
    printer_reported  a printer that reports its own percentage (Bambu AMS RFID spools): not measured by us
    empty             the printer ran out on this reel: known, and exactly zero usable filament
    unknown           we think the reel was changed, or the count has gone negative: NO figure is shown

The `margin_g` beside a figure is ASSUMED, not measured: see the constants below, and `margin_basis` says so on
the wire. Grams are a calculation from length with an assumed density, and the density used is on every reel.

NEVER SILENTLY GUESS A REEL CHANGE. When the printer's own report of a slot changes (material, colour, RFID id, or
the slot was emptied and refilled) the reel gets an open `question` and its confidence becomes `unknown`. While the
question is open, further prints are HELD, not counted. The customer answers (same reel / replaced / empty) or
weighs it; nothing is reset behind his back. A runout is the one change we are TOLD about by the printer, so it is
recorded as a fact (the reel is empty) and the slot is left waiting for the new reel.

SPOOLMAN: PrinterPilot OWNS THE RECORDS AND INTEROPERATES. It does not require, bundle or become Spoolman.
Spoolman (Donkie/Spoolman, MIT, ~2.9k stars) is the de facto filament inventory in the Klipper world, so a
customer who has one must not retype their spools -- `import_spoolman` copies a spool's details into a reel. But
the traffic is ONE WAY, and that is the decision:

  * Moonraker's own `spoolman` component ALREADY tracks extrusion and PUTs `use_length` to
    `/v1/spool/{id}/use` for the active spool. A Spoolman customer's inventory is already being kept up to date.
    If PrinterPilot wrote usage back too, every print would come off their real inventory TWICE, and a wrong
    weight written into their database is not ours to undo. So nothing is ever written to Spoolman.
  * A customer who has never heard of Spoolman is never asked to install anything: with no Spoolman, every Spoolman call
    answers `Unsupported` and the reel is created in PrinterPilot's own store. Measured on all three of the user's
    printers: `/server/spoolman/status` is 404 on each.

The cost of one-way is honest drift: after an import the two keep separate books. The reel says so
(`confidence: spoolman`) and weighing it settles PrinterPilot's copy.

STORAGE follows print_queue.py, not ledger.py: one atomic JSON file, mode 0600, and a damaged file is an ERROR,
never "treat as empty" (that would wipe the customer's reels on the next write).

THE THREAT MODEL is accidents (a hub restart mid-print, a double settle, a reel swapped without telling us). It is
not tamper-proof and does not try to be.
"""
from __future__ import annotations

import asyncio
import copy
import json
import logging
import math
import os
import re
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable

from . import hostos, paths
from .drivers.base import Driver, DriverError, PrinterOffline, Unsupported
from .ledger import new_ulid
from .models import ACTIVE_STATES, iso, now_iso
from . import reel_forecast
from .reel_forecast import ReelSamples

log = logging.getLogger("printerpilot.filament")

# ---- density ------------------------------------------------------------------------------------------------------
# Typical published densities for UNFILLED filament, g/cm3. They are estimates and are labelled as such wherever they
# are used. A carbon-fibre or glass-filled filament is denser than its base polymer: the customer gives the real
# figure (`density_g_cm3`) for those, and a material that is not in this table is REFUSED rather than guessed.
TYPICAL_DENSITY_G_CM3: dict[str, float] = {
    "PLA": 1.24, "PETG": 1.27, "ABS": 1.04, "ASA": 1.07, "TPU": 1.21, "PC": 1.20,
    "PA": 1.14, "NYLON": 1.14, "PVA": 1.23, "HIPS": 1.04,
}
DEFAULT_DIAMETER_MM = 1.75
DEFAULT_START_G = 1000.0

# ---- ASSUMED margins (not measured by us; every response says so) ---------------------------------------------------
LABEL_MARGIN_FRAC = 0.03       # a new reel is within 3% of its label weight (assumption; reels vary)
WEIGH_MARGIN_G = 5.0           # a kitchen scale and a guessed spool weight
PER_PRINT_MARGIN_FRAC = 0.01   # per counted print: covers purge/prime the count may miss; measured plan-vs-actual 0.009-0.249% (17 U1 jobs)
SPLIT_MARGIN_FRAC = 0.10       # a print split between reels using the slicer's plan, with the tool order ASSUMED
PRINTER_PCT_MARGIN_FRAC = 0.05  # a printer-reported percentage, of the starting weight (the printer's accuracy is unverified)
NEED_MARGIN_FRAC = 0.01        # the slicer's estimate of what a file needs (measured 0.009-0.249% on 17 completed U1 jobs)
MARGIN_BASIS = ("Assumed margins, not measured: 3% of the label weight for a new reel, 5 g for a weighed reel, "
                "1% of each counted print, 5% for a printer-reported percentage.")

# ---- "How full is this reel?" (FULLNESS-SPEC chose (b): no forecast until he says; nothing guessed)
FULLNESS_SOURCE = "printer_fullness"   # a reel made by that tap: replaced silently when the printer reports another
FULLNESS_CHOICES = ({"fraction": 1.0, "label": "Full"}, {"fraction": 0.75, "label": "¾"},
                    {"fraction": 0.5, "label": "½"}, {"fraction": 0.25, "label": "¼"})
FULLNESS_LABEL = {c["fraction"]: c["label"] for c in FULLNESS_CHOICES}


def _reports_remaining(m: dict[str, Any]) -> bool:
    """Does the printer say how much is left on this reel? A Bambu tray it did not read by its tag reports a made-up
    percentage with `remaining_known: false`: that is NOT saying."""
    pct = m.get("remaining_pct")
    return isinstance(pct, int) and not isinstance(pct, bool) and 0 <= pct <= 100 and m.get("remaining_known", True) \
        is not False


def _reports_a_reel(m: dict[str, Any] | None) -> bool:
    return bool(m) and bool(m.get("type") or m.get("colour_hex"))


def fullness_ask(m: dict[str, Any] | None, has_reel: bool) -> bool:
    """True exactly when the slot row should ask "How full is this reel?": the printer reports a reel (material or
    colour) but not how much is on it, and the hub keeps no reel for the slot."""
    return not has_reel and _reports_a_reel(m) and not _reports_remaining(m)


MAX_REELS = 200
MAX_OBSERVED = 20
MAX_SETTLED = 500
JOB_MATCH_S = 300.0

RUNOUT_RE = re.compile(r"run(s|ning)?\s*out|runout|\bran out|out of filament|no filament|"
                       r"filament\s+(is\s+|has\s+)?(empty|depleted|exhausted)", re.I)
HEX_RE = re.compile(r"^#?[0-9a-fA-F]{6}$")


class FilamentError(Exception):
    """A refusal, in words the customer can read. `status` is the HTTP status the route returns."""

    def __init__(self, status: int, reason: str, fix: str = "", **extra: Any):
        super().__init__(reason)
        self.status, self.reason, self.fix, self.extra = status, reason, fix, extra


# ---------------------------------------------------------------------------------------------------- pure maths
def normalise_material(material: Any) -> str | None:
    """"pla", "PLA Basic", "PETG-CF" -> the table key of the first word, or None when it is not one we know."""
    if not isinstance(material, str):
        return None
    first = re.split(r"[\s\-_/+,;]+", material.strip().upper())[0]
    return first if first in TYPICAL_DENSITY_G_CM3 else None


def grams_per_mm(diameter_mm: float, density_g_cm3: float) -> float:
    """Mass of one millimetre of filament: cross-section (cm2) x 0.1 cm x density."""
    return math.pi * (diameter_mm / 20.0) ** 2 * 0.1 * density_g_cm3


def _ts(v: Any) -> float | None:
    try:
        return datetime.fromisoformat(str(v).replace("Z", "+00:00")).timestamp()
    except (ValueError, TypeError):
        return None


def _num(v: Any, lo: float, hi: float, what: str, *, required: bool = False) -> float | None:
    if v is None or v == "":
        if required:
            raise FilamentError(422, f"{what} is missing.", f"Give {what} as a number.")
        return None
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(float(v)):
        raise FilamentError(422, f"{what} is not a number.", f"Give {what} as a number, for example 1000.")
    f = float(v)
    if not lo <= f <= hi:
        raise FilamentError(422, f"{what} ({f:g}) is outside the believable range {lo:g} to {hi:g}.",
                            f"Check {what} and try again.")
    return f


def _text(v: Any, what: str, *, required: bool = False, limit: int = 60) -> str | None:
    if v is None or (isinstance(v, str) and not v.strip()):
        if required:
            raise FilamentError(422, f"{what} is missing.", f"Say what {what} is.")
        return None
    if not isinstance(v, str):
        raise FilamentError(422, f"{what} must be text.", "")
    return v.strip()[:limit]


def _finite_num(x: Any) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def _slot(v: Any) -> str:
    try:
        n = int(v)
        if isinstance(v, bool) or n < 0 or n > 999:
            raise ValueError
        return str(n)
    except (TypeError, ValueError):
        raise FilamentError(422, "That is not a filament slot number.", "Use the slot number the printer shows.")


def _hex(v: Any) -> str | None:
    if isinstance(v, str) and HEX_RE.match(v.strip()):
        return "#" + v.strip().lstrip("#").upper()
    return None


def reel_numbers(reel: dict[str, Any]) -> dict[str, Any]:
    """Everything derived about a reel from its stored facts. Pure: the same reel always gives the same answer.

    `grams` is None whenever the figure is not known (a pending question, a negative count): never zero, never the
    last guess. `last_estimate_g` carries the last counted figure so the customer can still see what we thought."""
    gpmm = grams_per_mm(reel["diameter_mm"], reel["density_g_cm3"])
    anchor = reel["anchor"]
    a_ts = _ts(anchor["at"]) or 0.0
    counted = [d for d in reel["draws"] if d.get("state") == "applied" and (_ts(d.get("started_at")) or 0.0) >= a_ts]
    held = [d for d in reel["draws"] if d.get("state") == "held" and (_ts(d.get("started_at")) or 0.0) >= a_ts]
    used_g = sum(d["grams"] for d in counted)
    out: dict[str, Any] = {"grams_per_metre": round(gpmm * 1000, 3), "prints_counted": len(counted),
                           "prints_held": len(held), "used_since_set_g": round(used_g, 1),
                           "grams": None, "metres": None, "margin_g": None, "margin_m": None,
                           "last_estimate_g": None, "question": None}

    def fill(grams: float, margin: float) -> None:
        out.update(grams=round(grams, 1), metres=round(grams / gpmm / 1000, 1), margin_g=round(margin, 1),
                   margin_m=round(margin / gpmm / 1000, 1))

    if reel["state"] == "empty":
        fill(0.0, 0.0)
        out["confidence"] = "empty"
        # WHO said it is empty matters: "the printer ran out" is false for a reel the customer marked empty.
        said = (reel.get("runout") or {}).get("kind")
        out["confidence_text"] = (("You said this reel is empty, so it is. " if said == "customer_said" else
                                   "The printer ran out of filament on this reel, so it is empty. ")
                                  + "Whatever was left on the core is not usable.")
        return out
    if reel["state"] != "active":
        out["confidence"] = "unknown"
        out["confidence_text"] = "This reel is no longer in use."
        return out

    if reel.get("source") == "printer" and reel.get("printer_reported") is not None:
        pct = reel["printer_reported"]["pct"]
        fill(reel["start_g"] * pct / 100.0, reel["start_g"] * PRINTER_PCT_MARGIN_FRAC)
        out["confidence"] = "printer_reported"
        # The PERCENTAGE is the printer's; the GRAMS are that percentage of a reel size which may itself be a
        # guess. Saying only "the printer reports N%" beside a gram figure built on an assumed 1 kg would pass a
        # guess off as the printer's own measurement.
        assumed = (reel.get("start_source") or "").startswith("assumed")
        out["confidence_text"] = (f"The printer reports {pct}% left, in whole percent. PrinterPilot has not measured "
                                  f"it and has not checked how accurate this printer's figure is."
                                  + (f" The grams are {pct}% of a reel ASSUMED to hold {reel['start_g']:g} g, because "
                                     f"nothing said what it started with, so treat the percentage as the real answer "
                                     f"and the grams as a rough guide. Give the reel's starting weight to fix that."
                                     if assumed else
                                     f" The grams are {pct}% of the {reel['start_g']:g} g this reel started with."))
        return out

    raw = anchor["remaining_g"] - used_g
    out["last_estimate_g"] = round(max(raw, 0.0), 1)
    if reel.get("question"):
        out["question"] = reel["question"]
        out["confidence"] = "unknown"
        out["confidence_text"] = ("Not known: " + reel["question"]["text"] + " Nothing has been reset; "
                                  "answer the question or weigh the reel.")
        return out
    if raw < 0:
        out["question"] = {"kind": "count_negative", "since": None,
                           "text": (f"the prints counted on this reel add up to {round(used_g, 1)} g, more than the "
                                    f"{round(anchor['remaining_g'], 1)} g it was set to, so it was probably changed or "
                                    f"started lighter.")}
        out["confidence"] = "unknown"
        out["confidence_text"] = "Not known: " + out["question"]["text"] + " Weigh the reel to set it right."
        return out

    base = WEIGH_MARGIN_G if anchor["kind"] == "weighed" else LABEL_MARGIN_FRAC * reel["start_g"]
    margin = base + sum(d["grams"] * (SPLIT_MARGIN_FRAC if d.get("basis") == "slicer_split_assumed_order"
                                      else PER_PRINT_MARGIN_FRAC) for d in counted)
    fill(raw, margin)
    if not counted:
        if anchor["kind"] == "weighed":
            out["confidence"] = "weighed"
            out["confidence_text"] = "You weighed this reel, so the figure is as good as your scale."
        elif anchor["kind"] == "spoolman":
            out["confidence"] = "spoolman"
            out["confidence_text"] = ("Taken from your own Spoolman when this reel was imported. That is Spoolman's "
                                      "count, not a measurement, and PrinterPilot has not checked it. PrinterPilot "
                                      "does not write anything back to Spoolman, so from here the two keep separate "
                                      "books and can drift apart. Weigh the reel to settle it.")
        else:
            # A starting weight nobody stated must not be described as "the weight on its label": that would put
            # words on a label we never read. Say which of the three it actually was.
            src = reel.get("start_source") or "given by you"
            out["confidence"] = "label"
            if reel.get("source") == FULLNESS_SOURCE:
                said = FULLNESS_LABEL.get(reel.get("fullness"), "")
                out["confidence_text"] = (f"You said this reel was {'full' if said == 'Full' else said + ' full'}, of "
                                          f"a {reel['start_g']:g} g reel"
                                          + (" (assumed, because the printer did not say its size)"
                                             if src.startswith("assumed") else "")
                                          + f". That is your estimate, not a measurement. Weigh it to be exact.")
            elif src.startswith("assumed"):
                out["confidence_text"] = (f"A full reel of {reel['start_g']:g} g. Nothing told PrinterPilot what this "
                                          f"reel started with, so that is an assumption, not a measurement and not even "
                                          f"a label. If it did not start at {reel['start_g']:g} g, correct the starting "
                                          f"weight or weigh it.")
            elif src == "the spool's own tag":
                out["confidence_text"] = (f"A new reel at the {reel['start_g']:g} g the spool's own tag says it started "
                                          f"with. That is a stated figure, not a measurement, and real reels vary a little.")
            else:
                out["confidence_text"] = (f"A new reel at the {reel['start_g']:g} g you gave. That is a stated figure, "
                                          f"not a measurement, and real reels vary a little.")
    else:
        out["confidence"] = "counted"
        n = len(counted)
        # Name the figure the prints were taken OFF, honestly: a reel whose starting weight came from the spool's
        # own tag has no label we read, and one nobody stated has neither.
        src = reel.get("start_source") or "given by you"
        from_what = {"weighed": "weighed figure", "spoolman": "imported Spoolman figure"}.get(anchor["kind"]) or (
            "amount you said was on it" if reel.get("source") == FULLNESS_SOURCE else
            "figure on the spool's own tag" if src == "the spool's own tag" else
            "assumed starting figure" if src.startswith("assumed") else
            "Spoolman figure" if src == "Spoolman" else "starting figure you gave")
        out["confidence_text"] = (f"Worked out by taking {n} print{'s' if n != 1 else ''} off the {from_what}. "
                                  f"It drifts as prints add up and does not see filament moved by hand; weigh the reel "
                                  f"to reset it.")
    return out


# ---------------------------------------------------------------------------------------------------- store
class FilamentStore:
    """One JSON file, atomic writes. The document is cached in memory (this process is its only writer), changed
    only through `mutate`, which writes first and swaps the cache second so a failed write changes nothing."""

    def __init__(self, path: Path | None = None):
        self._path = path
        self._lock = threading.RLock()
        self._doc: dict[str, Any] | None = None

    @property
    def path(self) -> Path:
        return self._path or (paths.data_dir() / "filament.json")

    @staticmethod
    def _empty() -> dict[str, Any]:
        return {"version": 1, "reels": [], "assignments": {}, "observed": {}, "settled": {}, "unattributed": []}

    def _load(self) -> dict[str, Any]:
        if self._doc is not None:
            return self._doc
        try:
            raw = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            self._doc = self._empty()
            return self._doc
        except OSError as e:
            raise FilamentError(503, "The hub could not read the filament records.",
                                "Check the hub's disk and try again.") from e
        except UnicodeDecodeError as e:
            # Not valid UTF-8 at all, so `json.loads` below never gets a chance. Same answer as a damaged file:
            # say so and LEAVE IT ALONE, because overwriting it would throw away the customer's reels.
            raise FilamentError(503, "The filament file on the hub is damaged, so the hub has left it alone.",
                                f"Your reels are still in {self.path.name}. Ask for help rather than adding to it.",
                                detail=str(e)) from e
        try:
            doc = json.loads(raw)
            if not (isinstance(doc, dict) and isinstance(doc.get("reels"), list)
                    and isinstance(doc.get("assignments"), dict)):
                raise ValueError("wrong shape")
            for k, empty in self._empty().items():
                doc.setdefault(k, empty)
        except (ValueError, TypeError) as e:
            raise FilamentError(503, "The filament file on the hub is damaged, so the hub has left it alone.",
                                f"Your reels are still in {self.path.name}. Ask for help rather than adding to it.",
                                detail=str(e)) from e
        self._doc = doc
        return doc

    def _save(self, doc: dict[str, Any]) -> None:
        p = self.path
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_suffix(".tmp")
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(doc, fh, indent=1)
            hostos.make_private(tmp, created_private=True)
            os.replace(tmp, p)
        except OSError as e:
            raise FilamentError(503, "The hub could not save the filament records.",
                                "Check the hub's disk has room and try again. Nothing was changed.") from e

    def read(self) -> dict[str, Any]:
        """The live document. READ ONLY: callers must not change it (use `mutate`)."""
        with self._lock:
            return self._load()

    def mutate(self, fn: Callable[[dict[str, Any]], Any]) -> Any:
        """Run `fn(doc)` on a COPY; if it returns without raising, write the copy and adopt it. Whatever `fn`
        returns is returned. `fn` may set `doc["_unchanged"] = True` to skip the write."""
        with self._lock:
            doc = copy.deepcopy(self._load())
            result = fn(doc)
            if doc.pop("_unchanged", False):
                return result
            self._save(doc)
            self._doc = doc
            return result

    def reel(self, reel_id: str) -> dict[str, Any] | None:
        return next((r for r in self.read()["reels"] if r["id"] == reel_id), None)


def _reel_by_id(doc: dict[str, Any], reel_id: str) -> dict[str, Any]:
    r = next((x for x in doc["reels"] if x["id"] == reel_id), None)
    if r is None:
        raise FilamentError(404, "No such reel.", "Pull down to refresh the list of reels.")
    return r


# ---------------------------------------------------------------------------------------------------- service
class FilamentService:
    def __init__(self, store: FilamentStore, get_driver: Callable[[str], Driver | None],
                 live_printer: Callable[[str], Awaitable[dict[str, Any] | None]] | None = None,
                 clock: Callable[[], str] = now_iso, samples: ReelSamples | None = None):
        self.store = store
        # Daily remaining-percent samples for the usual-rate forecast (reel_forecast.py). Beside the reels file, so a
        # test that points the store at a temp dir gets its own samples too.
        self.samples = samples or ReelSamples(store.path.with_name("reel_samples.json"))
        self._now: Callable[[], float] = time.time       # a test moves it
        self._plans: dict[str, dict[str, Any]] = {}      # printer id -> {key, plan, at} (the running job's slicer plan)
        self._driver = get_driver
        self._live = live_printer
        self._clock = clock
        self._cur: dict[str, dict[str, Any]] = {}       # printer id -> the job we are watching right now
        self._settle_lock = asyncio.Lock()
        self._tasks: set[asyncio.Task] = set()
        self.last_error: str | None = None

    # ---- creating reels ------------------------------------------------------------------------------------
    def _build_reel(self, body: dict[str, Any], live: dict[str, Any] | None = None) -> dict[str, Any]:
        """Validate customer input into a stored reel. `live` is the printer's own report of a slot, which fills
        in whatever the customer left blank (material, brand, colour, the RFID id, a printer percentage)."""
        live = live or {}
        material = _text(body.get("material"), "the material", limit=40) or _text(live.get("type"), "the material",
                                                                                   limit=40)
        if not material:
            raise FilamentError(422, "The material is missing.", "Say what it is, for example PLA or PETG.")
        density = _num(body.get("density_g_cm3"), 0.5, 3.0, "the density")
        if density is None:
            key = normalise_material(material)
            if key is None:
                raise FilamentError(422, f"PrinterPilot does not know the density of {material}.",
                                    "Give its density in g/cm3 (it is on the reel's data sheet). Grams are worked out "
                                    "from length, so a wrong density gives wrong grams.")
            density, dsrc = TYPICAL_DENSITY_G_CM3[key], f"typical for {key}, an estimate"
        else:
            dsrc = "given by you"
        # The starting weight and the diameter: what the customer said, else what the spool's own RFID tag says it started
        # with, else the 1 kg a reel usually is. The tag is preferred over the default because the default is WRONG for a
        # real tagged spool -- a Snapmaker U1 reports a 500 g Snapmaker reel, and counting it down from 1000 g would be
        # twice the filament it ever had, shown with the word as though the label said so.
        diameter = _num(body.get("diameter_mm"), 1.0, 4.0, "the filament diameter")
        if diameter is None:
            diameter = _num(live.get("diameter_mm"), 1.0, 4.0, "the filament diameter") or DEFAULT_DIAMETER_MM
        start = _num(body.get("start_weight_g"), 10, 10000, "the starting weight")
        start_source = "given by you"
        if start is None:
            start = _num(live.get("nominal_weight_g"), 10, 10000, "the starting weight")
            start_source = "the spool's own tag"
        if start is None:
            start, start_source = DEFAULT_START_G, "assumed: a 1 kg reel, because nothing said otherwise"
        spool = _num(body.get("spool_weight_g"), 0, 3000, "the empty spool weight")
        remaining = _num(body.get("remaining_g"), 0, 12000, "the weight left")
        gross = _num(body.get("gross_weight_g"), 0, 15000, "the weight on the scales")
        if remaining is not None and gross is not None:
            raise FilamentError(422, "Give either the filament weight or the whole reel's weight, not both.", "")
        if gross is not None:
            if spool is None:
                raise FilamentError(422, "To work out what is left from the whole reel's weight I need the empty "
                                         "spool's weight.", "Give spool_weight_g, or weigh just the filament.")
            remaining = gross - spool
            if remaining < 0:
                raise FilamentError(422, "The reel weighs less than the empty spool you gave.",
                                    "Check both weights and try again.")
        weighed = remaining is not None
        if weighed and remaining > start + 50:
            raise FilamentError(422, f"That is {round(remaining - start)} g more filament than the {start:g} g this "
                                     f"reel started with.", "Check the weights, or give a bigger starting weight.")
        colour = _text(body.get("colour"), "the colour", limit=40) or _text(live.get("colour_hex"), "the colour",
                                                                            limit=40)
        brand = _text(body.get("brand"), "the brand") or _text(live.get("brand"), "the brand")
        pct = live.get("remaining_pct")
        pct = pct if isinstance(pct, int) and not isinstance(pct, bool) and 0 <= pct <= 100 else None
        use_printer = pct is not None and not weighed
        now = self._clock()
        return {
            "id": new_ulid(), "created_at": now, "state": "active",
            "material": material, "brand": brand, "colour": colour,
            "colour_hex": _hex(colour) or _hex(live.get("colour_hex")),
            "name": _text(body.get("name"), "the name") or " ".join(x for x in (brand, material, colour) if x),
            "start_g": start, "start_source": start_source, "spool_g": spool, "diameter_mm": diameter,
            "density_g_cm3": density, "density_source": dsrc,
            "anchor": {"kind": "weighed" if weighed else "label", "remaining_g": remaining if weighed else start,
                       "at": now},
            "draws": [], "question": None, "source": "printer" if use_printer else "hub",
            "printer_reported": {"pct": pct, "at": now} if use_printer else None,
            "spool_id": live.get("spool_id") or _text(body.get("spool_id"), "the spool id", limit=80),
            "seen": None, "runout": None, "removed_at": None,
        }

    def create_reel(self, body: dict[str, Any], live: dict[str, Any] | None = None) -> dict[str, Any]:
        """One step: material, colour, brand, starting weight (default 1 kg), optionally the printer and slot."""
        if not isinstance(body, dict):
            raise FilamentError(422, "Send the reel's details as a JSON object.", "")
        reel = self._build_reel(body, live)
        pid = body.get("printer_id")
        slot = _slot(body.get("slot")) if pid is not None and body.get("slot") is not None else None
        if pid is not None and slot is None:
            raise FilamentError(422, "Which slot is this reel in?", "Give slot as well as printer_id.")

        def go(doc: dict[str, Any]) -> None:
            if sum(1 for r in doc["reels"] if r["state"] != "retired") >= MAX_REELS:
                raise FilamentError(422, f"You already have {MAX_REELS} reels.", "Retire some before adding more.")
            doc["reels"].append(reel)
            if pid is not None:
                self._assign_in(doc, str(pid), slot, reel["id"], live)
        self.store.mutate(go)
        return self.reel_view(reel["id"])

    HUB_COLOUR_NOTE = "Saved in PrinterPilot. The printer does not store colours."

    @staticmethod
    def _printer_stores_colour(live: dict[str, Any] | None) -> bool:
        """A printer whose own report of the slot carries the wave 3a `colour_settable` flag (a Bambu AMS tray, a U1
        head) has the colour in the PRINTER; the hub's reel record is not where it is changed. A printer that names no
        such slot (SV08 Max, plain Klipper) keeps none, so the hub's reel is the only place the colour lives."""
        return bool(live) and "colour_settable" in live

    async def set_slot_colour(self, pid: str, slot: Any, colour_hex: Any) -> dict[str, Any]:
        """Wave 3a, hub bookkeeping only: save a colour on the reel record in this slot. NOTHING IS SENT TO THE PRINTER
        (no executor, no driver call), so it is allowed at any time, including mid-print. Refused (422/409) for a slot
        whose colour the printer stores, with the sentence saying where to change it."""
        slot = _slot(slot)
        hexv = _hex(colour_hex)
        if hexv is None:
            raise FilamentError(422, "That is not a colour the hub can save.", "Send colour_hex as six hex digits, "
                                                                           "for example #1E90FF.")
        if self._live is None:
            raise FilamentError(409, "The hub cannot read this printer right now.", "Try again in a moment.")
        try:
            printer = await self._live(pid)
        except Exception:   # noqa: BLE001
            printer = None
        if printer is None:
            raise FilamentError(409, "The hub cannot read this printer right now.", "Try again in a moment.")
        live = next((m for m in printer.get("materials") or [] if str(m.get("slot")) == slot), None)
        if self._printer_stores_colour(live):
            raise FilamentError(422, "This printer keeps the colour itself, so it cannot be saved in PrinterPilot.",
                                "Change it with the colour button on the slot, or on the printer's screen.")

        def go(doc: dict[str, Any]) -> str:
            a = doc["assignments"].get(pid, {}).get(slot)
            r = next((x for x in doc["reels"] if x["id"] == a["reel_id"]), None) if a else None
            if r is None or r["state"] != "active":
                raise FilamentError(409, "There is no reel in that slot to give a colour to.",
                                    "Add the reel first, then set its colour.")
            r["colour_hex"], r["colour"] = hexv, hexv
            r["name"] = " ".join(x for x in (r.get("brand"), r["material"], hexv) if x)
            return r["id"]
        return self.reel_view(self.store.mutate(go))

    # ---- assignment --------------------------------------------------------------------------------------------
    def _assign_in(self, doc: dict[str, Any], pid: str, slot: str, reel_id: str, live: dict[str, Any] | None) -> None:
        reel = _reel_by_id(doc, reel_id)
        if reel["state"] != "active":
            raise FilamentError(409, f"{reel['name']} is {'empty' if reel['state'] == 'empty' else 'retired'}, "
                                     f"so it cannot go in a printer.", "Add a new reel instead.")
        # one reel, one place: moving it takes it out of wherever it was.
        for p, slots in doc["assignments"].items():
            for s in [s for s, a in slots.items() if a["reel_id"] == reel_id]:
                del slots[s]
        occupant = doc["assignments"].get(pid, {}).get(slot)
        if occupant and occupant["reel_id"] != reel_id:
            raise FilamentError(409, "Another reel is already in that slot.",
                                "Take it out first, or say it was replaced.", occupant=occupant["reel_id"])
        doc["assignments"].setdefault(pid, {})[slot] = {"reel_id": reel_id, "at": self._clock()}
        reel["question"], reel["removed_at"] = None, None
        if live:
            reel["seen"] = {"type": live.get("type"), "colour_hex": _hex(live.get("colour_hex")),
                            "spool_id": live.get("spool_id")}
            if live.get("spool_id") and not reel.get("spool_id"):
                reel["spool_id"] = live["spool_id"]

    async def _live_slot(self, pid: str, slot: str) -> dict[str, Any] | None:
        if self._live is None:
            return None
        try:
            p = await self._live(pid)
        except Exception:   # noqa: BLE001 - the live view is a convenience, never a reason to refuse
            return None
        return next((m for m in (p or {}).get("materials") or [] if str(m.get("slot")) == slot), None)

    async def assign(self, pid: str, slot: Any, reel_id: str) -> dict[str, Any]:
        slot = _slot(slot)
        live = await self._live_slot(pid, slot)
        self.store.mutate(lambda doc: self._assign_in(doc, pid, slot, reel_id, live))
        return self.reel_view(reel_id)

    def unassign(self, pid: str, slot: Any) -> bool:
        slot = _slot(slot)

        def go(doc: dict[str, Any]) -> bool:
            if slot not in doc["assignments"].get(pid, {}):
                doc["_unchanged"] = True
                return False
            del doc["assignments"][pid][slot]
            return True
        return self.store.mutate(go)

    async def adopt(self, pid: str, slot: Any, body: dict[str, Any] | None = None) -> dict[str, Any]:
        """Make a reel out of what the printer already knows about a slot (AMS tray, U1 RFID/vendor/colour), so
        the customer retypes nothing. What the printer does not say stays blank or is asked for."""
        slot = _slot(slot)
        live = await self._live_slot(pid, slot)
        if not live:
            raise FilamentError(409, "The printer does not report anything loaded in that slot right now.",
                                "Load a spool, or create the reel by hand and say which slot it is in.")
        return self.create_reel({**(body or {}), "printer_id": pid, "slot": slot}, live)

    async def set_fullness(self, pid: str, slot: Any, fraction: Any) -> dict[str, Any]:
        """The customer tapped "How full is this reel?" on a slot the printer reports but does not measure. ADOPTS the
        slot, as `adopt` does (material, colour, brand, tag id from the printer), with grams left = fraction x the reel
        size: the size the printer reports (a Bambu tray's `tray_weight`, a U1 tag's weight) when it gives one, else
        1000 g, said to be assumed. From then the counted-reel forecast works unchanged. Returns the slot row exactly
        as `printer_view` gives it. NOTHING IS SENT TO THE PRINTER.

        Refusals: 422 a fraction that is not one of the four choices; 409 the printer cannot be read, reports nothing
        in the slot, already reports how much is left, or the slot already has a reel."""
        slot = _slot(slot)
        if isinstance(fraction, bool) or not isinstance(fraction, (int, float)) or float(fraction) not in FULLNESS_LABEL:
            raise FilamentError(422, "That is not one of the choices for how full the reel is.",
                                "Pick Full, ¾, ½ or ¼ (send fraction 1.0, 0.75, 0.5 or 0.25).")
        fraction = float(fraction)
        printer = None
        if self._live is not None:
            try:
                printer = await self._live(pid)
            except Exception:   # noqa: BLE001 - an unreadable printer is refused below, in words
                printer = None
        if printer is None or printer.get("online") is False:
            raise FilamentError(409, "The hub cannot read this printer right now, so it cannot see the reel.",
                                "Check the printer is on and connected, then try again.")
        m = next((x for x in printer.get("materials") or [] if str(x.get("slot")) == slot), None)
        if not _reports_a_reel(m):
            raise FilamentError(409, "The printer does not report a reel in that slot right now.",
                                "Load the reel and set it on the printer's screen, then try again.")
        if slot in self.store.read()["assignments"].get(pid, {}):
            raise FilamentError(409, "PrinterPilot is already keeping count of a reel in that slot.",
                                "Take that reel out of the slot first, or weigh it to correct its figure.")
        if _reports_remaining(m):
            raise FilamentError(409, "The printer already reports how much is left on this reel, so there is no need "
                                     "to say.", "Nothing to do: its level follows the printer.")
        # A size the printer gives that is not believable is treated as not given: never a 422 the customer cannot fix.
        size = next((float(w) for w in (m.get("tray_weight_g"), m.get("nominal_weight_g"))
                     if _finite_num(w) and 10 <= float(w) <= 10000), None)
        size_source = "the reel size the printer reports"
        if size is None:
            size, size_source = DEFAULT_START_G, "assumed: a 1 kg reel, because the printer did not say its size"
        live = m
        reel = self._build_reel({"start_weight_g": size}, live)
        # `printer_reported=None`: a made-up percentage on an untagged Bambu tray must not make this a printer-level reel.
        reel.update(source=FULLNESS_SOURCE, printer_reported=None, start_source=size_source, fullness=fraction,
                    anchor={"kind": "label", "remaining_g": round(size * fraction, 1), "at": reel["created_at"]})

        def go(doc: dict[str, Any]) -> None:
            if sum(1 for r in doc["reels"] if r["state"] != "retired") >= MAX_REELS:
                raise FilamentError(422, f"You already have {MAX_REELS} reels.", "Retire some before adding more.")
            if slot in doc["assignments"].get(pid, {}):     # a reel arrived since the check above
                raise FilamentError(409, "PrinterPilot is already keeping count of a reel in that slot.",
                                    "Take that reel out of the slot first, or weigh it to correct its figure.")
            doc["reels"].append(reel)
            self._assign_in(doc, pid, slot, reel["id"], live)
        self.store.mutate(go)
        view = await self.printer_view(pid, printer)
        return next(r for r in view["slots"] if str(r["slot"]) == slot)

    # ---- Spoolman: import, never write back --------------------------------------------------------------------
    async def spoolman_list(self, pid: str) -> dict[str, Any]:
        """What the customer's own Spoolman holds, and which of those spools PrinterPilot has already imported.
        A GET. Unsupported (no Spoolman) is an empty, available=False answer, not an error."""
        doc = self.store.read()
        taken = {str(r.get("spoolman_id")) for r in doc["reels"] if r.get("spoolman_id") and r["state"] != "retired"}
        drv = self._driver(pid)
        if drv is None:
            raise FilamentError(404, "No such printer, or it is not connected.", "")
        try:
            spools = await drv.spoolman_spools()
        except Unsupported:
            return {"printer_id": pid, "available": False, "spools": [],
                    "note": "This printer does not have Spoolman set up. Reels are added in PrinterPilot instead."}
        except (PrinterOffline, DriverError) as e:
            raise FilamentError(503, f"Spoolman could not be read: {e.reason}", "Try again in a moment.") from e
        return {"printer_id": pid, "available": True,
                "spools": [{**s, "imported": str(s["id"]) in taken} for s in spools],
                "note": ("Spoolman's own figures. Importing one copies its details into a PrinterPilot reel so you do "
                         "not retype them. PrinterPilot never writes back to Spoolman.")}

    async def spoolman_spool(self, pid: str, spool_id: Any, *, no_spoolman: str, no_spoolman_fix: str) -> dict[str, Any]:
        """ONE spool from this printer's Spoolman, as `map_spoolman_spools` gives it. A GET only. Refusals: 422 no id,
        404 unknown printer or spool, 409 no Spoolman (worded by the caller) or the spool is archived, 503 unreadable."""
        if not isinstance(spool_id, (int, str)) or isinstance(spool_id, bool) or str(spool_id).strip() == "":
            raise FilamentError(422, "Which Spoolman spool?", "Give the spool's id as Spoolman shows it.")
        drv = self._driver(pid)
        if drv is None:
            raise FilamentError(404, "No such printer, or it is not connected.", "")
        try:
            spools = await drv.spoolman_spools()
        except Unsupported as e:
            raise FilamentError(409, no_spoolman, no_spoolman_fix) from e
        except (PrinterOffline, DriverError) as e:
            raise FilamentError(503, f"Spoolman could not be read: {e.reason}", "Try again in a moment.") from e
        want = str(spool_id).strip()
        sp = next((s for s in spools if str(s["id"]) == want), None)
        if sp is None:
            raise FilamentError(404, f"Spoolman has no spool numbered {want}.",
                                "Pull down to refresh the list of Spoolman spools.")
        if sp.get("archived"):
            raise FilamentError(409, f"Spoolman has spool {want} archived, so it is not in use any more.",
                                "Pick a spool Spoolman still lists, or add the reel in PrinterPilot.")
        return sp

    async def import_spoolman(self, pid: str, spool_id: Any, body: dict[str, Any] | None = None) -> dict[str, Any]:
        """Make a PrinterPilot reel out of a spool the customer ALREADY keeps in Spoolman, so nothing is retyped.

        READ-ONLY TOWARD SPOOLMAN, and that is a decision, not an omission. Moonraker's own `spoolman` component
        already tracks extrusion and PUTs `use_length` to `/v1/spool/{id}/use` for whichever spool is active. A
        customer running Spoolman therefore has their inventory kept up to date ALREADY. If PrinterPilot also wrote
        usage back, every print would be deducted twice from their real inventory, and a wrong weight written into
        Spoolman's database is not something PrinterPilot can undo. So Spoolman's figure is read once, as the
        starting point for PrinterPilot's own count, and nothing is ever sent to it.

        The consequence is stated on the reel (`confidence: spoolman`): from the import onwards the two keep
        separate books and can drift apart. Weighing the reel settles PrinterPilot's copy.

        Anything the customer passes in `body` overrides what Spoolman said, field by field."""
        body = dict(body or {})
        sp = await self.spoolman_spool(pid, spool_id, no_spoolman="This printer does not have Spoolman set up, so "
                                                                  "there is nothing to import.",
                                       no_spoolman_fix="Add the reel in PrinterPilot instead; it keeps its own records.")
        want = str(sp["id"])
        if any(str(r.get("spoolman_id")) == want for r in self.store.read()["reels"] if r["state"] != "retired"):
            raise FilamentError(409, f"Spoolman spool {want} has already been imported.",
                                "Use the reel you already have, or retire it first.")

        # A ZERO is Spoolman not having the figure, not a reel of zero density: `or None` so the reel falls back on
        # its own table rather than being refused for an impossible number. Belt and braces with the same guard in
        # `map_spoolman_spools` -- a 0 reaching `_build_reel` is a 422 the customer can do nothing about.
        from_spoolman = {"material": sp.get("material"), "brand": sp.get("brand"), "colour": sp.get("colour_hex"),
                         "density_g_cm3": sp.get("density_g_cm3") or None, "diameter_mm": sp.get("diameter_mm") or None,
                         "start_weight_g": sp.get("nominal_weight_g") or None,
                         "spool_weight_g": sp.get("spool_weight_g") or None,
                         "name": " ".join(x for x in (sp.get("brand"), sp.get("name")) if x) or None}
        merged = {k: v for k, v in from_spoolman.items() if v is not None}
        merged.update({k: v for k, v in body.items() if v is not None})
        merged.pop("printer_id", None)
        merged.pop("slot", None)
        if not merged.get("material"):
            raise FilamentError(422, f"Spoolman spool {want} does not say what material it is.",
                                "Say what it is (for example PLA), or fill it in in Spoolman and import again.")

        slot = _slot(body["slot"]) if body.get("slot") is not None else None
        live = await self._live_slot(pid, slot) if slot is not None else None
        reel = self._build_reel(merged, live)
        reel["spoolman_id"] = want
        # Spoolman's remaining figure becomes the anchor, UNLESS the customer gave a weight of their own: a
        # measurement they took outranks somebody else's count (`_build_reel` already made that a weighed anchor).
        rem = sp.get("remaining_g")
        if rem is not None and reel["anchor"]["kind"] != "weighed":
            if rem > reel["start_g"]:
                # Spoolman says more is left than we thought the reel held, so the reel held at least that much.
                reel["start_g"], reel["start_source"] = rem, "Spoolman"
            reel["anchor"] = {"kind": "spoolman", "remaining_g": rem, "at": self._clock()}

        def go(doc: dict[str, Any]) -> None:
            if sum(1 for r in doc["reels"] if r["state"] != "retired") >= MAX_REELS:
                raise FilamentError(422, f"You already have {MAX_REELS} reels.", "Retire some before adding more.")
            doc["reels"].append(reel)
            if slot is not None:
                self._assign_in(doc, pid, slot, reel["id"], live)
        self.store.mutate(go)
        return self.reel_view(reel["id"])

    # ---- editing a reel --------------------------------------------------------------------------------------
    def weigh(self, reel_id: str, body: dict[str, Any]) -> dict[str, Any]:
        """The customer weighed it: a MEASUREMENT. Sets a new anchor, clears any open question, and every print
        before now stops counting (they are in the figure already)."""
        r0 = self.store.reel(reel_id)
        if r0 is None:
            raise FilamentError(404, "No such reel.", "Pull down to refresh the list of reels.")
        spool = _num(body.get("spool_weight_g"), 0, 3000, "the empty spool weight")
        spool = r0["spool_g"] if spool is None else spool
        remaining = _num(body.get("remaining_g"), 0, 12000, "the weight left")
        gross = _num(body.get("gross_weight_g"), 0, 15000, "the weight on the scales")
        if (remaining is None) == (gross is None):
            raise FilamentError(422, "Give either remaining_g (the filament alone) or gross_weight_g (the whole reel).", "")
        if gross is not None:
            if spool is None:
                raise FilamentError(422, "To work out what is left from the whole reel's weight I need the empty "
                                         "spool's weight.", "Give spool_weight_g, or weigh just the filament.")
            remaining = gross - spool
            if remaining < 0:
                raise FilamentError(422, "The reel weighs less than the empty spool you gave.", "Check both weights.")
        if remaining > r0["start_g"] + 50:
            raise FilamentError(422, f"That is more filament than the {r0['start_g']:g} g this reel started with.",
                                "Check the weights.")

        def go(doc: dict[str, Any]) -> None:
            r = _reel_by_id(doc, reel_id)
            if r["state"] == "retired":
                raise FilamentError(409, "This reel was retired.", "Add a new reel instead.")
            r["anchor"] = {"kind": "weighed", "remaining_g": remaining, "at": self._clock()}
            r["spool_g"] = spool
            r["question"], r["state"], r["removed_at"] = None, "active", None
            if r["source"] == "printer":
                r["source"], r["printer_reported"] = "hub", None   # a measurement outranks the printer's percentage
        self.store.mutate(go)
        return self.reel_view(reel_id)

    def retire(self, reel_id: str) -> dict[str, Any]:
        def go(doc: dict[str, Any]) -> None:
            r = _reel_by_id(doc, reel_id)
            r["state"] = "retired"
            for slots in doc["assignments"].values():
                for s in [s for s, a in slots.items() if a["reel_id"] == reel_id]:
                    del slots[s]
        self.store.mutate(go)
        return self.reel_view(reel_id)

    async def answer(self, reel_id: str, body: dict[str, Any]) -> dict[str, Any]:
        """The customer's answer to "was this reel changed?". `same_reel`: carry on counting (held prints are
        counted now). `replaced`: this reel is done, optionally with `new_reel` (same fields as create) for the one
        now in the slot; prints held meanwhile are NOT charged to the new reel (we cannot tell which reel they ran
        on). `empty`: it is used up."""
        ans = body.get("answer")
        if ans not in ("same_reel", "replaced", "empty"):
            raise FilamentError(422, "Answer must be same_reel, replaced or empty.", "")
        r0 = self.store.reel(reel_id)
        if r0 is None:
            raise FilamentError(404, "No such reel.", "Pull down to refresh the list of reels.")
        where = next(((p, s) for p, ss in self.store.read()["assignments"].items() for s, a in ss.items()
                      if a["reel_id"] == reel_id), None)
        live = await self._live_slot(*where) if where else None
        new_reel = body.get("new_reel")
        if new_reel is not None and ans != "replaced":
            raise FilamentError(422, "new_reel only goes with the answer replaced.", "")
        built = None
        if ans == "replaced" and new_reel is not None:
            if not where:
                raise FilamentError(409, "That reel is not in a printer slot any more.", "Create the new reel by hand.")
            built = self._build_reel(new_reel, live)

        def go(doc: dict[str, Any]) -> None:
            r = _reel_by_id(doc, reel_id)
            if ans == "same_reel":
                r["question"], r["removed_at"] = None, None
                for d in r["draws"]:
                    if d.get("state") == "held":
                        d["state"] = "applied"
                if live:
                    r["seen"] = {"type": live.get("type"), "colour_hex": _hex(live.get("colour_hex")),
                                 "spool_id": live.get("spool_id")}
                    r["spool_id"] = live.get("spool_id") or r.get("spool_id")
            elif ans == "empty":
                r["state"], r["question"] = "empty", None
                r["runout"] = {"kind": "customer_said", "at": self._clock(), "printer_id": where[0] if where else None,
                               "slot": where[1] if where else None}
                for slots in doc["assignments"].values():
                    for s_ in [s_ for s_, a in slots.items() if a["reel_id"] == reel_id]:
                        del slots[s_]
            else:
                r["state"], r["question"] = "retired", None
                for slots in doc["assignments"].values():
                    for s in [s for s, a in slots.items() if a["reel_id"] == reel_id]:
                        del slots[s]
                if built is not None:
                    doc["reels"].append(built)
                    self._assign_in(doc, where[0], where[1], built["id"], live)
        self.store.mutate(go)
        return self.reel_view(reel_id)

    # ---- views -------------------------------------------------------------------------------------------------
    def reel_view(self, reel_id: str, doc: dict[str, Any] | None = None) -> dict[str, Any]:
        doc = doc or self.store.read()
        r = _reel_by_id(doc, reel_id)
        nums = reel_numbers(r)
        where = next(({"printer_id": p, "slot": int(s), "since": a["at"]} for p, ss in doc["assignments"].items()
                      for s, a in ss.items() if a["reel_id"] == reel_id), None)
        remaining = ({"grams": nums["grams"], "metres": nums["metres"], "margin_g": nums["margin_g"],
                      "margin_m": nums["margin_m"]} if nums["grams"] is not None else None)
        if r.get("source") == "printer":
            tracking = "The printer reports this reel's level itself (whole percent)."
            source = "printer"
        else:
            source = "hub_count"
            tracking = ("PrinterPilot takes each finished print's filament use off the figure it was set to. If you "
                        "weigh the reel, that weight replaces the count.")
        warnings = []
        seen_t = (r.get("seen") or {}).get("type")
        if r["state"] == "active" and where and seen_t and normalise_material(seen_t) != normalise_material(r["material"]) \
                and str(seen_t).upper() != str(r["material"]).upper():
            warnings.append(f"The printer says this slot holds {seen_t} but this reel is {r['material']}. Grams use "
                            f"this reel's density ({r['density_g_cm3']} g/cm3), not the printer's setting.")
        return {
            "warnings": warnings,
            "id": r["id"], "name": r["name"], "state": r["state"], "material": r["material"], "brand": r["brand"],
            "colour": r["colour"], "colour_hex": r["colour_hex"], "diameter_mm": r["diameter_mm"],
            "density_g_cm3": r["density_g_cm3"], "density_source": r["density_source"],
            "start_weight_g": r["start_g"], "start_weight_source": r.get("start_source") or "given by you",
            "spool_weight_g": r["spool_g"],
            "assigned": where, "remaining": remaining, "last_estimate_g": nums["last_estimate_g"],
            "confidence": nums["confidence"], "confidence_text": nums["confidence_text"],
            "source": source, "tracking": tracking, "margin_basis": MARGIN_BASIS,
            "grams_per_metre": nums["grams_per_metre"], "prints_counted": nums["prints_counted"],
            "prints_held": nums["prints_held"], "used_since_set_g": nums["used_since_set_g"],
            "set_by": r["anchor"]["kind"], "set_at": r["anchor"]["at"],
            "question": nums["question"] if r["state"] == "active" else None,
            "runout": r.get("runout"), "created_at": r["created_at"],
            "spoolman_id": r.get("spoolman_id"),
        }

    def questions(self, doc: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        """Everything the customer needs to look at, each with the reel it concerns."""
        doc = doc or self.store.read()
        out = []
        for r in doc["reels"]:
            v = self.reel_view(r["id"], doc)
            if v["question"]:
                out.append({"kind": v["question"]["kind"], "reel_id": r["id"], "reel": r["name"],
                            "text": v["question"]["text"][:1].upper() + v["question"]["text"][1:],
                            "answers": ["same_reel", "replaced", "empty"] if v["question"]["kind"] != "count_negative"
                            else ["weigh"]})
            ru = r.get("runout")
            if r["state"] == "empty" and ru and ru.get("printer_id") and ru.get("slot") is not None and \
                    ru.get("kind") == "printer_runout" and \
                    str(ru["slot"]) not in doc["assignments"].get(ru["printer_id"], {}):
                out.append({"kind": "runout_needs_reel", "reel_id": r["id"], "reel": r["name"],
                            "printer_id": ru["printer_id"], "slot": int(ru["slot"]),
                            "text": f"{r['name']} ran out in slot {ru['slot']}. Which reel did you load in its place?",
                            "answers": ["create_reel"]})
        for u in doc["unattributed"]:
            out.append({"kind": "unattributed_print", "key": u["key"], "printer_id": u["printer_id"],
                        "text": u["text"], "answers": ["assign_to_reel", "dismiss"]})
        return out

    def overview(self) -> dict[str, Any]:
        doc = self.store.read()
        return {"reels": [self.reel_view(r["id"], doc) for r in doc["reels"] if r["state"] != "retired"],
                "questions": self.questions(doc),
                "densities": {"values_g_cm3": TYPICAL_DENSITY_G_CM3,
                              "note": "Typical, estimated densities of unfilled filament. A reel can carry its own."},
                "margin_basis": MARGIN_BASIS}

    async def printer_view(self, pid: str, live: dict[str, Any] | None) -> dict[str, Any]:
        """Per-printer: each slot the printer reports or that has a reel, with what is loaded and what is left.

        A PRINTER THAT NAMES NO SLOTS STILL GETS ONE ROW. Measured on an SV08 Max: both
        ``print_task_config`` and ``filament_detect`` come back ``{}``, so it reports no slots at all, only a binary
        runout sensor. Keying this view on the printer's slot report alone therefore returned NOTHING for it, and
        since the only way to create the first reel is from a row, filament tracking was unreachable on that printer
        FOREVER -- while the hub tracked its usage to 0.0008% of plan, the best of any machine here.

        That is backwards: the machines that tell you least are the ones where our own bookkeeping is worth most. So
        the slot report is an ENRICHMENT, never a precondition. When the printer names nothing and we hold nothing,
        one row is offered with ``slot_unreported``. A single extruder has one reel, and "Slot 0" must not appear on
        screen because the printer never said it -- the 0 in the payload is the storage key the assignment is filed
        under, not a claim about the hardware.

        **The phone does not read that flag today**, and a review caught me claiming otherwise: the iOS side
        reaches the same place by its own logic (`PrinterFilament.rows` keeps only slots with a reel or something to
        adopt, so this synthetic row is filtered out and it draws its own unlabelled "Add one"). The flag is for the
        pre-flight check and anything else that is not the phone. Both layers agree; only one of them is told.

        ``reports_slots`` IS THREE-VALUED, and that is deliberate. ``True`` the printer named slots, ``False`` it
        genuinely names none (a real SV08 Max), ``None`` we could not read it at all. Collapsing the last two was
        the other review finding: a U1 whose live read had simply failed would have reported its four assigned
        reels as "unreported", which is a different and much more alarming thing than a printer that has nothing
        to say."""
        doc = self.store.read()
        assigns = doc["assignments"].get(pid, {})
        unread = live is None                   # could not reach the printer: NOT the same as "it names none"
        mats = {str(m.get("slot")): m for m in (live or {}).get("materials") or []}
        slots = []
        for s in sorted(set(mats) | set(assigns), key=int):
            m = mats.get(s)
            a = assigns.get(s)
            slots.append({
                "slot": int(s),
                # The printer's own name for the slot ("AMS 1, slot 5") when its driver gives one; else None and the
                # apps keep "Slot <n>". `slot` stays the key: it is what reels are filed under.
                "label": (m.get("label") or None) if m else None,
                "loaded": ({k: m.get(k) for k in ("type", "name", "brand", "colour_hex", "remaining_pct", "spool_id")}
                           if m else None),
                "reel": self.reel_view(a["reel_id"], doc) if a else None,
                "can_adopt": bool(m) and not a,
                # "How full is this reel?" (FULLNESS-SPEC): the printer reports a reel but not what is left on it.
                "fullness_ask": fullness_ask(m, a is not None),
                "fullness_choices": [dict(c) for c in FULLNESS_CHOICES] if fullness_ask(m, a is not None) else None,
                # Only the printer SAYING it has no slots makes a row unreported. A failed read says nothing.
                "slot_unreported": not mats and not unread,
            })
        plan = await self._plan_for(pid, live) if live is not None else None
        now_ts = self._now()
        for row in slots:
            self._colour_flags(row, mats.get(str(row["slot"])), unread)
            row["forecast"] = self._forecast(doc, pid, row, live, plan, now_ts)
        if not slots:
            slots.append({"slot": 0, "loaded": None, "reel": None, "can_adopt": False,
                          "fullness_ask": False, "fullness_choices": None,
                          "slot_unreported": not unread, "forecast": None})
        spoolman: dict[str, Any] = {"available": False, "spools": [], "source": "spoolman"}
        drv = self._driver(pid)
        if drv is not None:
            try:
                spoolman = {"available": True, "spools": await drv.spoolman_spools(), "source": "spoolman",
                            "note": "These are Spoolman's own figures. PrinterPilot's reels are counted separately "
                                    "and are not merged with them."}
            except Unsupported:
                pass
            except DriverError as e:
                spoolman["note"] = f"Spoolman could not be read: {e.reason}"
        return {"printer_id": pid, "slots": slots, "spoolman": spoolman,
                # True: the printer named slots. False: it genuinely names none (a real SV08 Max), so no row may
                # print a slot label. None: we could not read it, which is neither -- see the docstring.
                "reports_slots": None if unread else bool(mats),
                "questions": [q for q in self.questions(doc) if q.get("printer_id") in (None, pid)]}

    def _colour_flags(self, row: dict[str, Any], m: dict[str, Any] | None, unread: bool) -> None:
        """`colour_settable` / `colour_not_settable_why` on a slot row, the same shape as the printer's own `materials[]`
        (wave 3a). A slot the printer reports with the flag passes it through unchanged. A slot whose printer keeps no
        colour (it reports nothing for it) is settable on the HUB's reel record when a reel is in it, and says so."""
        if m is not None and "colour_settable" in m:
            row["colour_settable"], row["colour_not_settable_why"] = m["colour_settable"], m.get("colour_not_settable_why")
            row["colour_saved_in"], row["colour_note"] = None, None
            return
        hub = m is None and not unread and row.get("reel") is not None
        row["colour_settable"] = hub
        row["colour_not_settable_why"] = None
        row["colour_saved_in"] = "hub" if hub else None
        row["colour_note"] = self.HUB_COLOUR_NOTE if hub else None

    # ---- when will it run out (reel_forecast.py) ---------------------------------------------------------------
    PLAN_RETRY_S = 120.0

    @staticmethod
    def _plan_key(p: dict[str, Any]) -> str | None:
        job = p.get("job") or {}
        if p.get("state") not in ACTIVE_STATES or not job.get("file"):
            return None
        return f"{job['file']}|{job.get('started_at')}"

    async def _fetch_plan(self, pid: str, p: dict[str, Any]) -> dict[str, dict[str, float]] | None:
        """What the running job's file needs from each slot, per the slicer: {slot: {"mm": .. | "g": ..}}. None when
        the printer cannot say. Klipper: the file's metadata (`filament_estimate`), filaments matched to the heads
        in use lowest first (the same ASSUMPTION `fit` makes). Bambu: the project the hub sliced, with each filament
        on the tray the printer reports (`job.tray_mapping`). Read-only; sends nothing to a printer."""
        drv = self._driver(pid)
        job = p.get("job") or {}
        file = job.get("file")
        if drv is None or not file:
            return None
        try:
            est = await drv.filament_estimate(file)
        except Unsupported:
            est = None
        except (DriverError, PrinterOffline):
            return None
        if est is not None:
            tools = sorted(t for t in job.get("tools_used") or [] if isinstance(t, int) and not isinstance(t, bool))
            per = est.get("per_filament_mm")
            if per and len(per) == len(tools):
                return {str(t): {"mm": float(per[i])} for i, t in enumerate(tools)}
            if len(tools) == 1 and est.get("total_mm"):
                return {str(tools[0]): {"mm": float(est["total_mm"])}}
            return None
        project = getattr(drv, "_project_for", None)      # a Bambu: only for a file the hub itself sliced
        if project is None:
            return None
        rec = project(file) or project(file.rsplit("/", 1)[-1])
        mapping = job.get("tray_mapping")
        if not rec or not mapping:
            return None
        grams = {f.get("id"): f.get("used_g") for f in rec.get("filaments") or []
                 if isinstance(f.get("used_g"), (int, float)) and not isinstance(f.get("used_g"), bool)}
        out: dict[str, dict[str, float]] = {}
        for m in mapping:
            g = grams.get(m.get("filament"))
            if g is not None and m.get("slot") is not None:
                out[str(m["slot"])] = {"g": out.get(str(m["slot"]), {}).get("g", 0.0) + float(g)}
        return out or None

    async def _plan_for(self, pid: str, p: dict[str, Any]) -> dict[str, dict[str, float]] | None:
        """The running job's per-slot plan, fetched once per job and remembered (a failure is retried after
        `PLAN_RETRY_S`, so a printer that cannot say is not asked on every reading)."""
        key = self._plan_key(p)
        if key is None:
            self._plans.pop(pid, None)
            return None
        c = self._plans.get(pid)
        if c and c["key"] == key and (c["plan"] is not None or time.monotonic() - c["at"] < self.PLAN_RETRY_S):
            return c["plan"]
        try:
            plan = await self._fetch_plan(pid, p)
        except Exception as e:   # noqa: BLE001 - a forecast must never break a read
            self.last_error = f"forecast plan {pid}: {type(e).__name__}: {e}"
            plan = None
        self._plans[pid] = {"key": key, "plan": plan, "at": time.monotonic()}
        return plan

    def _forecast(self, doc: dict[str, Any], pid: str, row: dict[str, Any], p: dict[str, Any] | None,
                  plan: dict[str, dict[str, float]] | None, now_ts: float) -> dict[str, Any] | None:
        a = doc["assignments"].get(pid, {}).get(str(row["slot"]))
        r = next((x for x in doc["reels"] if x["id"] == a["reel_id"]), None) if a else None
        if r is None or r["state"] != "active":
            return None
        v = reel_numbers(r)
        usual = None
        if r.get("source") == "printer":
            usual = reel_forecast.usual_from_samples(self.samples.get(pid, row["slot"]), start_g=r.get("start_g"),
                                                     grams_left=v["grams"], now_ts=now_ts)
        else:
            usual = reel_forecast.usual_from_draws(r["draws"], anchor_at=r["anchor"]["at"], grams_left=v["grams"],
                                                   now_ts=now_ts)
        this = self._this_print(pid, r, v, row["slot"], p, plan, now_ts)
        return {"this_print": this, "usual": usual}

    def _this_print(self, pid: str, r: dict[str, Any], v: dict[str, Any], slot: Any, p: dict[str, Any] | None,
                    plan: dict[str, dict[str, float]] | None, now_ts: float) -> dict[str, Any] | None:
        job = (p or {}).get("job") or {}
        need = (plan or {}).get(str(slot))
        if p is None or p.get("state") not in ACTIVE_STATES or not job.get("file") or need is None:
            return None
        plan_g = need.get("g") if need.get("g") is not None else (
            need["mm"] * v["grams_per_metre"] / 1000.0 if need.get("mm") is not None else None)
        progress = job.get("progress")
        mat = next((m for m in p.get("materials") or [] if str(m.get("slot")) == str(slot)), {})
        left, basis = v["grams"], reel_forecast.BASIS_COUNTED
        if v["confidence"] == "printer_reported":
            pct = mat.get("remaining_pct")
            if isinstance(pct, int) and not isinstance(pct, bool) and 0 <= pct <= 100 \
                    and mat.get("remaining_known", True):
                left = r["start_g"] * pct / 100.0
            basis = reel_forecast.BASIS_REPORTED
        elif left is not None and plan_g is not None and _finite_num(progress):
            # A counted reel is drawn down only when a print ENDS, so what this print has already used is still in the
            # figure -- unless the reel was set (weighed, assigned) after the print began, which already saw it.
            began, set_at = _ts(job.get("started_at")), _ts(r["anchor"]["at"])
            if not (began is not None and set_at is not None and set_at > began):
                left = left - plan_g * progress
        this = reel_forecast.judge_this_print(left_now_g=left, margin_g=v["margin_g"], plan_g=plan_g,
                                              progress=progress, remaining_s=job.get("remaining_s"), now_ts=now_ts,
                                              basis=basis)
        if this["verdict"] in ("will_run_out", "tight") and "ams_unit" in mat:
            # Auto refill: another tray holding the same filament, which is not empty. The warning still shows
            # (the H3C refill failed on a loose reel end); this only says who should take over.
            twin = next((m for m in p.get("materials") or [] if m.get("slot") != mat.get("slot")
                         and m.get("type") and m.get("type") == mat.get("type")
                         and m.get("colour_hex") and m.get("colour_hex") == mat.get("colour_hex")
                         and m.get("remaining_pct") != 0), None)
            this["takes_over"] = {"slot": twin["slot"], "label": twin.get("label")} if twin else None
        return this

    def runs_out_for(self, pid: str, p: dict[str, Any]) -> dict[str, dict[str, Any] | None]:
        """{slot: runs_out | None} for the printer's materials, from what is already known: NEVER waits for a printer
        (the manager calls this on every reading). While the job's plan is not yet fetched it starts the fetch in
        the background and answers nothing; the next reading has it. Never raises."""
        try:
            key = self._plan_key(p)
            if key is None:
                self._plans.pop(pid, None)
                return {}
            c = self._plans.get(pid)
            if not (c and c["key"] == key and (c["plan"] is not None or
                                               time.monotonic() - c["at"] < self.PLAN_RETRY_S)):
                self._start_plan_fetch(pid, p)
                return {}
            if c["plan"] is None:
                return {}
            doc, now_ts = self.store.read(), self._now()
            out: dict[str, dict[str, Any] | None] = {}
            for s in sorted(c["plan"]):
                a = doc["assignments"].get(pid, {}).get(s)
                r = next((x for x in doc["reels"] if x["id"] == a["reel_id"]), None) if a else None
                if r is None or r["state"] != "active":
                    continue
                out[s] = reel_forecast.runs_out_of(self._this_print(pid, r, reel_numbers(r), s, p, c["plan"], now_ts))
            return out
        except Exception as e:   # noqa: BLE001 - a forecast must never hide a printer
            self.last_error = f"runs_out {pid}: {type(e).__name__}: {e}"
            return {}

    def _start_plan_fetch(self, pid: str, p: dict[str, Any]) -> None:
        if any(t.get_name() == f"filament-plan-{pid}" for t in self._tasks):
            return
        try:
            t = asyncio.get_running_loop().create_task(self._plan_for(pid, copy.deepcopy(p)), name=f"filament-plan-{pid}")
        except RuntimeError:        # no loop (a sync caller): nothing to fetch with
            return
        self._tasks.add(t)
        t.add_done_callback(self._tasks.discard)

    def _sample_slots(self, p: dict[str, Any], cur: dict[str, Any] | None) -> None:
        """Once a day per slot, remember the percentage the printer reports for a reel that reports one, and the
        job printing on it. Writes only when something is new."""
        doc = self.store.read()
        assigns = doc["assignments"].get(p["id"])
        if not assigns:
            return
        job_key = f"{cur['file']}|{cur.get('started_at') or cur['first_seen']}" if cur else None
        now_ts = self._now()
        for m in p.get("materials") or []:
            a = assigns.get(str(m.get("slot")))
            r = next((x for x in doc["reels"] if x["id"] == a["reel_id"]), None) if a else None
            if r is None or r["state"] != "active" or r.get("source") != "printer":
                continue
            pct = m.get("remaining_pct")
            if not (isinstance(pct, int) and not isinstance(pct, bool) and m.get("remaining_known", True)):
                pct = None
            used_now = bool(m.get("active")) and job_key is not None
            if pct is None and not used_now:
                continue
            try:
                self.samples.record(p["id"], m["slot"], spool_id=m.get("spool_id") or r.get("spool_id"),
                                    reel_id=r["id"], pct=pct, job_key=job_key if used_now else None, now_ts=now_ts)
            except OSError as e:
                self.last_error = f"samples {p['id']}: {e}"

    # ---- watching prints ---------------------------------------------------------------------------------------
    async def observe(self, p: dict[str, Any]) -> None:
        """Called by the recorder once per printer per tick. Cheap and never raises: it must not touch recording or
        printing. When a print ends it starts a settle in the background."""
        try:
            if self._observe(p):
                t = asyncio.create_task(self._settle_quietly(p["id"]), name=f"filament-settle-{p['id']}")
                self._tasks.add(t)
                t.add_done_callback(self._tasks.discard)
        except Exception as e:   # noqa: BLE001
            self.last_error = f"observe {p.get('id')}: {type(e).__name__}: {e}"
            log.warning("filament observe failed: %s", e)

    async def _settle_quietly(self, pid: str) -> None:
        try:
            await self.settle(pid)
        except Exception as e:   # noqa: BLE001
            self.last_error = f"settle {pid}: {type(e).__name__}: {e}"
            log.warning("filament settle failed: %s", e)

    def _observe(self, p: dict[str, Any]) -> bool:
        pid, st = p["id"], p.get("state")
        job = p.get("job") or {}
        file = job.get("file") or ""
        active = st in ACTIVE_STATES and p.get("online", True)
        cur = self._cur.get(pid)
        ended = False
        if cur and (not active or (file and file != cur["file"])):
            self._cur.pop(pid, None)
            cur, ended = None, True
        if active and file:
            changed = False
            if cur is None:
                cur = {"file": file, "started_at": job.get("started_at"), "first_seen": self._clock(),
                       "tools": [], "runout": None}
                self._cur[pid] = cur
                changed = True
            for t in job.get("tools_used") or []:
                if isinstance(t, int) and t not in cur["tools"]:
                    cur["tools"] = sorted(cur["tools"] + [t])
                    changed = True
            if cur["runout"] is None:
                seen_after = (_ts(cur["first_seen"]) or 0) - 15
                for a in p.get("alerts") or []:
                    if RUNOUT_RE.search(str(a.get("text") or "")) and (_ts(a.get("at")) or 0) >= seen_after:
                        act = [m.get("slot") for m in p.get("materials") or [] if m.get("active")]
                        slot = act[0] if len(act) == 1 else (cur["tools"][0] if len(cur["tools"]) == 1 else None)
                        cur["runout"] = {"text": str(a.get("text"))[:200], "at": a.get("at"), "slot": slot}
                        changed = True
                        break
            if changed:
                self._persist_cur(pid, cur)
        self._check_slots(p)
        self._sample_slots(p, cur if active else None)
        return ended

    def _persist_cur(self, pid: str, cur: dict[str, Any]) -> None:
        def go(doc: dict[str, Any]) -> None:
            lst = doc["observed"].setdefault(pid, [])
            if lst and (lst[-1]["first_seen"], lst[-1]["file"], lst[-1]["started_at"]) == \
                    (cur["first_seen"], cur["file"], cur["started_at"]):
                lst[-1] = copy.deepcopy(cur)
            else:
                lst.append(copy.deepcopy(cur))
            del lst[:-MAX_OBSERVED]
        self.store.mutate(go)

    def _check_slots(self, p: dict[str, Any]) -> None:
        """Compare what the printer says is in each assigned slot with what we recorded, and ask (never decide) when
        they differ. Writes only when something changed."""
        doc = self.store.read()
        assigns = doc["assignments"].get(p["id"])
        if not assigns:
            return
        mats = {str(m.get("slot")): m for m in p.get("materials") or []}
        edits: list[tuple[str, dict[str, Any]]] = []
        replaced: list[tuple[str, str]] = []        # (slot, reel id) of "how full" reels the printer says were swapped
        for slot, a in assigns.items():
            r = next((x for x in doc["reels"] if x["id"] == a["reel_id"]), None)
            if r is None or r["state"] != "active":
                continue
            m = mats.get(slot)
            patch: dict[str, Any] = {}
            if m is None:
                if not r.get("removed_at"):
                    patch["removed_at"] = self._clock()
            else:
                pct = m.get("remaining_pct")
                if r.get("source") == "printer" and isinstance(pct, int) and not isinstance(pct, bool) \
                        and 0 <= pct <= 100 and (r.get("printer_reported") or {}).get("pct") != pct:
                    patch["printer_reported"] = {"pct": pct, "at": self._clock()}
                reasons = []
                seen = r.get("seen") or {}
                if r.get("removed_at"):
                    reasons.append("the slot was emptied and then loaded again")
                t_new, t_old = normalise_material(m.get("type")) or str(m.get("type") or "").upper(), \
                    normalise_material(seen.get("type")) or str(seen.get("type") or "").upper()
                if seen.get("type") and m.get("type") and t_new != t_old:
                    reasons.append(f"the printer now says {m.get('type')} where it said {seen.get('type')}")
                c_new, c_old = _hex(m.get("colour_hex")), seen.get("colour_hex")
                if c_old and c_new and c_new != c_old:
                    reasons.append("the colour the printer reports for the slot changed")
                sid_new, sid_old = m.get("spool_id"), r.get("spool_id")
                if sid_new and sid_old and sid_new != sid_old:
                    reasons.append("the spool's own tag is a different one")
                if r.get("source") == FULLNESS_SOURCE:
                    # A reel made by "How full is this reel?" was SET ON THE PRINTER, so the printer is the authority on it. A
                    # different reel there (material, colour or tag changed) means this one was replaced: take it out with no
                    # question, and the slot asks how full the new one is. The same reel back after the slot was emptied
                    # (nothing else differs) carries on counting. (FULLNESS-SPEC.)
                    if [x for x in reasons if x != "the slot was emptied and then loaded again"]:
                        replaced.append((slot, r["id"]))
                        continue
                    if reasons:
                        patch["removed_at"] = None
                        reasons = []
                elif reasons and not r.get("question"):
                    patch["question"] = {"kind": "reel_changed", "since": self._clock(),
                                         "text": f"slot {slot} may have a different reel in it: " + "; ".join(reasons)
                                                 + "."}
                if not seen and not reasons:
                    patch["seen"] = {"type": m.get("type"), "colour_hex": _hex(m.get("colour_hex")),
                                     "spool_id": sid_new}
                if sid_new and not sid_old and not reasons:
                    patch["spool_id"] = sid_new
            if patch:
                edits.append((r["id"], patch))
        if edits or replaced:
            def go(d: dict[str, Any]) -> None:
                for rid, patch in edits:
                    _reel_by_id(d, rid).update(copy.deepcopy(patch))
                for slot, rid in replaced:
                    # The same end state as answering "replaced" (answer()): retired, out of the slot, history kept.
                    r = _reel_by_id(d, rid)
                    r["state"], r["question"] = "retired", None
                    slots = d["assignments"].get(p["id"], {})
                    if (slots.get(slot) or {}).get("reel_id") == rid:
                        del slots[slot]
            self.store.mutate(go)

    # ---- settling finished prints --------------------------------------------------------------------------------
    async def settle(self, pid: str) -> int:
        """Draw finished prints down from the reels that were in the printer, once each. Returns how many prints
        were newly settled. Idempotent (a job is settled once, by its key), safe to call from anywhere, and a
        printer that keeps no filament history is simply skipped.

        WHEN THIS RUNS, because "the count is late" would otherwise look like "the count is lost". Two triggers:
        `observe` starts one in the background the moment a print ends, and **every route whose job is to SHOW a
        reel's figure settles before answering** -- the overview, one reel, a printer's slots, and `fit`. So if
        Moonraker has not yet written its history row when the print ends, the draw lands on the next look
        instead, and no print is ever skipped: it stays unsettled until some read picks it up.

        The write routes (weigh, answer, retire, create, adopt, import, assign) deliberately do NOT settle first.
        For a new reel there is nothing to settle, and for `weigh` not settling is the SAFER order: a weigh-in sets
        a fresh anchor and prints before it stop counting, so drawing them down first and then discarding them
        would be work done only to be thrown away."""
        if not self.store.read()["assignments"].get(pid):
            return 0
        drv = self._driver(pid)
        if drv is None:
            return 0
        async with self._settle_lock:
            try:
                jobs = await drv.filament_history(40)
            except (Unsupported, PrinterOffline):
                return 0
            except DriverError as e:
                self.last_error = f"settle {pid}: {e.reason}"
                return 0
            return self.store.mutate(lambda doc: self._settle_in(doc, pid, list(reversed(jobs))))

    def _match_observed(self, doc: dict[str, Any], pid: str, job: dict[str, Any]) -> dict[str, Any] | None:
        js, je = _ts(job.get("started_at")), _ts(job.get("ended_at"))
        for o in reversed(doc["observed"].get(pid, [])):
            if o["file"] != job["file"]:
                continue
            os_, fs = _ts(o.get("started_at")), _ts(o.get("first_seen"))
            if js is not None and os_ is not None and abs(os_ - js) <= JOB_MATCH_S:
                return o
            if js is not None and je is not None and fs is not None and js - 60 <= fs <= je + 60:
                return o
        return None

    def _settle_in(self, doc: dict[str, Any], pid: str, jobs: list[dict[str, Any]]) -> int:
        assigns = doc["assignments"].get(pid, {})
        settled = 0
        for j in jobs:
            key = f"{pid}:{j['job_id']}"
            if key in doc["settled"]:
                continue
            started = _ts(j.get("started_at"))
            if started is None or not assigns:
                continue
            obs = self._match_observed(doc, pid, j)
            used = j.get("filament_used_mm")
            eligible = {s: a for s, a in assigns.items() if started >= (_ts(a["at"]) or 0)}
            if not eligible:
                continue                        # the print began before any reel was in: not ours to count
            result = self._settle_one(doc, pid, j, key, obs, used, eligible)
            if result is not None:
                doc["settled"][key] = {"result": result, "at": self._clock()}
                settled += 1
        if len(doc["settled"]) > MAX_SETTLED:
            for k in sorted(doc["settled"], key=lambda k: doc["settled"][k]["at"])[:-MAX_SETTLED]:
                del doc["settled"][k]
        if not settled:
            doc["_unchanged"] = True
        return settled

    def _unattributed(self, doc: dict[str, Any], key: str, pid: str, j: dict[str, Any], text: str) -> str:
        if not any(u["key"] == key for u in doc["unattributed"]):
            doc["unattributed"].append({"key": key, "printer_id": pid, "job_id": j["job_id"], "file": j["file"],
                                        "started_at": j.get("started_at"), "ended_at": j.get("ended_at"),
                                        "used_mm": j.get("filament_used_mm"), "text": text})
        return "unattributed"

    def _settle_one(self, doc: dict[str, Any], pid: str, j: dict[str, Any], key: str, obs: dict[str, Any] | None,
                    used: float | None, eligible: dict[str, dict[str, Any]]) -> str | None:
        name = j["file"].rsplit("/", 1)[-1]
        # a runout is recorded as a fact, whatever else is true of the print
        ru = (obs or {}).get("runout")
        if ru:
            slot = None if ru.get("slot") is None else str(ru["slot"])
            if slot is None:
                self._unattributed(doc, key, pid, j, f"{name} stopped for lack of filament but the printer did not say "
                                                     f"which slot ran out. Tell me which reel is empty.")
            elif slot in eligible:
                r = _reel_by_id(doc, eligible[slot]["reel_id"])
                before = reel_numbers(r)
                r["state"] = "empty"
                r["runout"] = {"kind": "printer_runout", "at": ru.get("at") or self._clock(), "printer_id": pid,
                               "slot": int(slot), "job": key, "printer_said": ru.get("text"),
                               "we_thought_g": before["grams"] if before["grams"] is not None else before["last_estimate_g"]}
                del doc["assignments"][pid][slot]
                eligible = {s: a for s, a in eligible.items() if s != slot}
        if used is None:
            return "no_figure"
        tools = (obs or {}).get("tools") or None
        if tools is None:
            if not eligible:
                return "runout_only"
            return self._unattributed(doc, key, pid, j,
                                      f"{name} used {used / 1000:.1f} m of filament but the hub did not see which "
                                      f"slots it printed from. Say which reel it came out of, or dismiss it.")
        targets = [str(t) for t in tools if str(t) in eligible]
        if not targets:
            return "no_reel_on_those_slots"
        shares: dict[str, float]
        basis = "printer_total"
        if len(tools) == 1:
            shares = {targets[0]: used}
        else:
            plan = j.get("plan_mm")
            if not plan or len(plan) != len(tools) or sum(plan) <= 0:
                return self._unattributed(doc, key, pid, j,
                                          f"{name} used filament from {len(tools)} slots but the file does not say how "
                                          f"much from each, so I cannot tell which reels to take it from.")
            total = sum(plan)
            ordered = sorted(tools)       # ASSUMPTION: the file's n-th filament was the n-th lowest tool. Unverified.
            shares = {str(t): used * plan[i] / total for i, t in enumerate(ordered) if str(t) in eligible}
            basis = "slicer_split_assumed_order"
        for slot, mm in shares.items():
            r = _reel_by_id(doc, eligible[slot]["reel_id"])
            if r["state"] != "active":
                continue
            grams = mm * grams_per_mm(r["diameter_mm"], r["density_g_cm3"])
            r["draws"].append({"key": key, "printer_id": pid, "slot": int(slot), "job_id": j["job_id"],
                               "file": j["file"], "started_at": j.get("started_at"), "ended_at": j.get("ended_at"),
                               "outcome": j.get("status"), "used_mm": round(mm, 2), "grams": round(grams, 3),
                               "density_g_cm3": r["density_g_cm3"], "basis": basis,
                               "state": "held" if r.get("question") else "applied"})
        return "applied"

    def resolve_unattributed(self, key: str, reel_id: str | None) -> dict[str, Any]:
        """The customer says which reel an unattributed print came out of (or dismisses it)."""
        def go(doc: dict[str, Any]) -> None:
            u = next((x for x in doc["unattributed"] if x["key"] == key), None)
            if u is None:
                raise FilamentError(404, "That question is already answered.", "Pull down to refresh.")
            if reel_id is not None:
                r = _reel_by_id(doc, reel_id)
                if r["state"] != "active":
                    raise FilamentError(409, "That reel is not in use.", "")
                if u.get("used_mm") is None:
                    raise FilamentError(409, "The printer did not say how much that print used.", "Dismiss it.")
                grams = u["used_mm"] * grams_per_mm(r["diameter_mm"], r["density_g_cm3"])
                r["draws"].append({"key": key, "printer_id": u["printer_id"], "slot": None, "job_id": u["job_id"],
                                   "file": u["file"], "started_at": u.get("started_at"), "ended_at": u.get("ended_at"),
                                   "outcome": None, "used_mm": round(u["used_mm"], 2), "grams": round(grams, 3),
                                   "density_g_cm3": r["density_g_cm3"], "basis": "customer_said",
                                   "state": "held" if r.get("question") else "applied"})
            doc["unattributed"].remove(u)
        self.store.mutate(go)
        return self.overview()

    # ---- will it fit ---------------------------------------------------------------------------------------------
    async def fit(self, pid: str, *, path: str | None = None, need_mm: float | None = None,
                  need_mm_per_tool: list[float] | None = None,
                  tools: list[int] | None = None) -> dict[str, Any]:
        """Will this print finish on what is left? `need_mm` is the slicer's filament length for the file, either
        given directly or read from the file on the printer (`path`). Verdicts: fits / tight / wont_fit / unknown.
        `tight` means the margins overlap: it might finish and it might not. A print is never blocked by this.

        `need_mm_per_tool` IS FOR A CALLER THAT ALREADY PARSED THE FILE. A multi-filament file carries one length
        per filament -- a real U1 job reads `74218.50, 3890.88` -- and before this the only way to get those in
        was `path`, a file sitting on the printer. The pre-flight check parses the G-code itself (it has to, to
        tell what machine the file was sliced for), so it has the numbers and no printer path, and collapsing them
        to a single total would have charged the whole print to one reel. Given a list, it IS the per-filament
        breakdown and `need_mm` is its sum; passing both a list and a total that disagree is refused rather than
        silently preferring one."""
        notes: list[str] = []
        per_filament: list[float] | None = None
        src = "given"
        stated_per_tool = need_mm_per_tool is not None   # the CALLER said which filament needs what, not the file
        if need_mm_per_tool is not None:
            if not need_mm_per_tool or not all(
                    not isinstance(x, bool) and isinstance(x, (int, float)) and math.isfinite(x) and x >= 0
                    for x in need_mm_per_tool):
                raise FilamentError(422, "need_mm_per_tool must be a non-empty list of filament lengths in "
                                         "millimetres, none of them negative.", "")
            total = float(sum(need_mm_per_tool))
            if need_mm is not None and not math.isclose(float(need_mm), total, rel_tol=1e-6, abs_tol=1e-6):
                raise FilamentError(422, "need_mm and need_mm_per_tool disagree about how much this print needs.",
                                    "Send one or the other, or make the total match the sum of the parts.")
            per_filament = [float(x) for x in need_mm_per_tool]
            need_mm, src = total, "the lengths given, one per filament"
        if need_mm is None:
            if not path:
                raise FilamentError(422, "Say which file, or how much filament it needs.",
                                    "Give path (a file on the printer) or need_mm.")
            drv = self._driver(pid)
            if drv is None:
                raise FilamentError(404, "No such printer, or it is not connected.", "")
            try:
                est = await drv.filament_estimate(path)
            except Unsupported:
                return self._unknown(pid, "This printer does not give the hub a filament estimate for that file.")
            except DriverError as e:
                return self._unknown(pid, e.reason)
            need_mm, per_filament, src = est["total_mm"], est["per_filament_mm"], "the slicer's estimate for the file"
            if need_mm is None:
                return self._unknown(pid, "The file carries no filament estimate (it was not sliced with one).")
        elif isinstance(need_mm, bool) or not isinstance(need_mm, (int, float)) or not math.isfinite(need_mm) \
                or need_mm < 0:
            raise FilamentError(422, "need_mm must be a positive number of millimetres.", "")
        doc = self.store.read()
        assigns = doc["assignments"].get(pid, {})
        if tools is None:
            if len(assigns) == 1:
                tools = [int(next(iter(assigns)))]
                notes.append(f"Checked slot {tools[0]}, the only slot with a reel on this printer.")
            else:
                return self._unknown(pid, "This printer has more than one reel assigned and I was not told which "
                                          "slots the print uses.", need_mm=need_mm)
        if not tools:
            return self._unknown(pid, "No slots given.", need_mm=need_mm)
        needs: dict[str, float]
        if len(tools) == 1:
            # ONE SLOT, BUT THE CALLER STATED SEVERAL FILAMENTS: the only silently-wrong answer a review found in
            # the `need_mm_per_tool` change. Charging the whole total to that one reel is a confident figure and a
            # false one, so it is refused.
            #
            # NARROWED TO `need_mm_per_tool` ONLY, and the existing suite is why. My first version keyed on
            # `per_filament` alone and broke `test_fit_says_wont_fit_with_the_density_used_and_never_blocks`: that
            # is a real U1 two-filament FILE against a printer with one reel registered, read via `path`, and
            # charging the total to the single known reel is the best answer available there -- the other filament
            # sits on a slot we know nothing about. A caller that states the breakdown itself and then names one
            # slot is contradicting itself, which is a different thing and worth refusing.
            if stated_per_tool and len(per_filament or ()) > 1:
                raise FilamentError(422, f"This print uses {len(per_filament)} filaments and only slot {tools[0]} "
                                         "was given, so there is no honest way to say which reel needs what.",
                                    "Give one slot per filament, in the order the file lists them.")
            needs = {str(tools[0]): float(need_mm)}
        elif per_filament and len(per_filament) == len(tools):
            needs = {str(t): per_filament[i] for i, t in enumerate(sorted(tools))}
            notes.append("The file's filaments were matched to the slots in order, lowest first. That order is an "
                         "assumption, not something the printer confirmed.")
        else:
            needs = {}
        results = []
        for t in sorted(set(tools)):
            a = assigns.get(str(t))
            if a is None:
                results.append({"slot": t, "reel_id": None, "verdict": "unknown",
                                "text": f"No reel is assigned to slot {t}."})
                continue
            v = self.reel_view(a["reel_id"], doc)
            gpmm = v["grams_per_metre"] / 1000.0
            need = needs.get(str(t))
            if need is None:
                results.append({"slot": t, "reel_id": v["id"], "reel": v["name"], "verdict": "unknown",
                                "text": "The file does not say how much each reel needs, so I cannot check this one "
                                        "on its own.", "remaining": v["remaining"], "confidence": v["confidence"]})
                continue
            results.append(self._judge(t, v, need, gpmm))
        known = [r for r in results if r["verdict"] != "unknown"]
        # several reels and no per-reel split: the whole print still cannot fit if it exceeds ALL of them together
        if not needs and len(tools) > 1 and all(r.get("remaining") for r in results):
            hi = sum((r["remaining"]["grams"] + r["remaining"]["margin_g"]) / (self.reel_view(r["reel_id"], doc)[
                "grams_per_metre"] / 1000.0) for r in results)
            if need_mm * (1 - NEED_MARGIN_FRAC) > hi:
                verdict = "wont_fit"
                headline = "This print needs more filament than all the assigned reels have left between them."
            else:
                verdict, headline = "unknown", ("I cannot tell whether each reel has enough: the file does not say how "
                                                "much of the filament comes from each slot.")
        else:
            order = {"wont_fit": 3, "unknown": 2, "tight": 1, "fits": 0}
            verdict = max((r["verdict"] for r in results), key=lambda v: order[v]) if results else "unknown"
            bad = next((r for r in results if r["verdict"] == verdict), None)
            headline = bad["text"] if bad and verdict != "fits" else "There is enough filament left for this print."
        return {"printer_id": pid, "verdict": verdict, "headline": headline,
                "needed": {"mm": round(need_mm, 1), "metres": round(need_mm / 1000, 2), "source": src},
                "reels": results, "notes": notes,
                "never_blocks": "This is a warning. PrinterPilot never stops a print because of it."}

    def _unknown(self, pid: str, why: str, need_mm: float | None = None) -> dict[str, Any]:
        return {"printer_id": pid, "verdict": "unknown", "headline": why, "needed":
                ({"mm": round(need_mm, 1), "metres": round(need_mm / 1000, 2), "source": "given"} if need_mm else None),
                "reels": [], "notes": [], "never_blocks": "This is a warning. PrinterPilot never stops a print because of it."}

    def _judge(self, slot: int, v: dict[str, Any], need_mm: float, gpmm: float) -> dict[str, Any]:
        need_g = need_mm * gpmm
        base = {"slot": slot, "reel_id": v["id"], "reel": v["name"], "remaining": v["remaining"],
                "confidence": v["confidence"], "need_mm": round(need_mm, 1), "need_g": round(need_g, 1),
                "density_g_cm3": v["density_g_cm3"], "density_source": v["density_source"]}
        if v["state"] == "empty":
            return {**base, "verdict": "wont_fit", "text": f"{v['name']} is marked empty: the printer ran out on it."}
        if v["remaining"] is None:
            return {**base, "verdict": "unknown", "text": f"I do not know how much is left on {v['name']}: "
                                                          f"{v['confidence_text']}"}
        rem_g, marg_g = v["remaining"]["grams"], v["remaining"]["margin_g"]
        lo, hi = (rem_g - marg_g) / gpmm, (rem_g + marg_g) / gpmm
        left = f"about {rem_g:.0f} g ({rem_g / gpmm / 1000:.0f} m) left, give or take {marg_g:.0f} g"
        need_txt = f"needs about {need_g:.0f} g ({need_mm / 1000:.0f} m)"
        if need_mm * (1 + NEED_MARGIN_FRAC) <= lo:
            verdict, text = "fits", f"{v['name']}: this print {need_txt} and there is {left}."
        elif need_mm * (1 - NEED_MARGIN_FRAC) > hi:
            short = max(need_mm - rem_g / gpmm, 0) * gpmm
            verdict = "wont_fit"
            text = (f"Not enough on {v['name']}: this print {need_txt} and there is {left}. "
                    f"It is about {short:.0f} g short.")
        else:
            verdict = "tight"
            text = (f"Close on {v['name']}: this print {need_txt} and there is {left}. It might not finish. "
                    f"Weigh the reel for a firmer answer.")
        text += f" (Grams use {v['density_g_cm3']} g/cm3, {v['density_source']}.)"
        return {**base, "verdict": verdict, "text": text}
