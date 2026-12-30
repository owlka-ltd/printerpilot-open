"""Check a prepared file against the printer it is about to be sent to, BEFORE it is sent.

THE ONE IDEA. Every check here compares something IN THE FILE against something THE PRINTER SAID ABOUT ITSELF,
read live, moments before the send. Not against a table of printer models, not against the brand name, not
against what the slicer profile was called. A table goes stale the first time a customer changes a nozzle or
flashes new firmware, and a stale table is worse than no check: it refuses prints that would have worked.

THE BAR FOR SHIPPING A CHECK, which is stricter than "is it useful". A check earns its place only if a clean
file passes it silently. A check that fires on good prints gets switched off by its own output and then
protects nothing, so where the honest answer was "this is probabilistic" the check is a WORTH-A-LOOK that never
blocks, and where the honest answer was "I cannot tell" there is no check at all -- there is a named skip.

THREE SEVERITIES, and they mean exactly what they say:

* STOP     -- this will not print. Not "might": the machine's own numbers say it refuses. Blocks the send until
              the customer says send anyway, and says why in one sentence a person can act on.
              ONE DELIBERATE EXCEPTION: a prime tower too tall for how thin it is
              (`check_tower`). It would print, and probably come loose.
* LOOK     -- likely to go wrong, and a reasonable person might do it anyway. Shown, never blocks.
* FINE     -- nothing to say. One line, and out of the way.

AND A FOURTH THING THAT IS NOT A SEVERITY: SKIPPED. A check whose input was missing did not pass. It did not run, and the
report says so by name. **The send always goes ahead when a check could not run** -- a hub that cannot reach a printer's
config must not become a hub that cannot print.

WHAT IS DELIBERATELY NOT CHECKED HERE, and why, because an absent check reads as an oversight otherwise:

* **Whether the printer is idle.**. Sending a file to a busy printer is ordinary. The separate refusal in
  `print_queue.QueueService.start` is about STARTING a print, which genuinely cannot happen on a machine that is already
  printing; that is not this module's business and this module says nothing about it.
* **Whether the loaded filament matches the file.** The user, same message. The customer changes spools between queueing
  and printing, so at upload time this is noise. It is a fair check at the moment a print STARTS, which is a different
  place in the code and a different change. **A NEIGHBOUR OF IT NOW EXISTS THERE**: `tool_map.py`, called from
  `MoonrakerDriver.send`, refuses to START a multi-tool file whose head mapping nobody knows. That is NOT a
  filament-match check and does not reopen this one -- it fires on "which head gets which colour has not been stated",
  never on "the colour loaded is not the colour asked for", which stays the user's call and stays unchecked here and
  there.
* **Whether the bed is clear.** No camera frame supports this honestly. There is no check; there is a standing
  skip that says plainly that nobody looked.
**WHETHER THERE IS ENOUGH FILAMENT LEFT IS CHECKED, and this file used to say it could not be.** The old reasoning was
that a printer reports a PERCENTAGE per reel, which cannot be turned into grams without the reel's full weight, and that
guessing the weight would warn on good prints. Every leg of that has since been removed by `filament.py`: the full weight
is stated by the customer or read from the reel's own RFID tag (a 500 g Snapmaker reel on a Snapmaker U1 was being treated
as 1 kg), and on a Moonraker printer the percentage is not needed at all because grams are counted from what was actually
extruded (plan against actual agreed to within 0.25% across 17 finished U1 jobs).

`check_filament` CALLS that service and does no arithmetic of its own. It is a WORTH-A-LOOK and never a stop, which is
not a preference: `fit()` returns `never_blocks` in its own payload, so a stop here would contradict the contract of the
thing being called. It is also the same judgement the user made about filament TYPE and about the printer being idle --
the customer changes reels between queueing and printing, and being newly short of filament is a thing to be told, not a
thing to be stopped for.

**On two of the user's three printers this check is honestly `unknown`**, and that reads as "I could not check" rather
than "you are fine". The Sovol SV08 Max reports no loaded-reel slots at all -- `print_task_config` and `filament_detect`
both come back empty, queried on it directly. The Bambu A1 reports no per-job filament figure, which is the filament
branch's measurement rather than one taken here.
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .adapt.source import read_origin
from .nozzle_text import NOZZLE_SLACK_MM, mismatch_sentence
from .drivers.base import DriverError, Unsupported
from .gcode_scan import Scan, scan_gcode

log = logging.getLogger("printerpilot.preflight")

STOP, LOOK, FINE, SKIPPED = "stop", "look", "fine", "skipped"

# A named command is a word, not a numbered code. `G1`, `M104`, `T0` are numbered and universal; `PRINT_START`
# is named and specific to one machine's configuration. See `drivers.moonraker.named_commands` for the measured
# reason this distinction has to be made: Klipper does not list its numbered codes at all.
_NUMBERED = re.compile(r"^[A-Za-z]\d+(\.\d+)?$")

# How far outside a printer's travel limits a file has to reach before it is called a STOP.
#
# Slack exists because the coordinates in the file are not quite the coordinates the machine moves to. A
# `SET_GCODE_OFFSET Z=` babystep shifts every Z by a fraction of a millimetre, and a TOOLCHANGER carries a
# per-tool X/Y offset -- the Snapmaker U1 reports X max 271 on a 270mm bed and has an `xyz_offset_calibrate`
# routine, so a full-bed U1 print can sit a millimetre or two from the limit through no fault of its own.
#
# 2mm is chosen to be larger than any of those and far smaller than a real overflow. The violation this check
# exists to catch is not marginal: the SV08 Max's file overshoots the U1's X limit by 213mm.
TRAVEL_SLACK_MM = 2.0

# How far apart two nozzle diameters have to be to be worth mentioning. 0.4 against 0.42 is one profile naming
# the same nozzle differently; 0.4 against 0.6 is a real mismatch.

# The start-up macro names worth asking a printer about, in the order they are tried.
START_MACROS = ("PRINT_START", "START_PRINT")

# How long a send waits for the shape check, which runs in its own process while the file and the printer are read. Every
# second here is a second between the tap and the print. When it runs out the check is reported unfinished and the send goes on;
# the check itself carries on, so a file put on its printer when it was queued usually has its answer by the time of Start.
GEOMETRY_WAIT_S = 6.0

# How long ALL the questions to the printer may take together. Each driver read is patient on its own (20s, so
# a mid-print printer still answers), but the whole pre-flight runs before the phone's tap gets a reply, so the
# total is capped here rather than being the sum. Whatever is unanswered when it runs out is reported skipped.
PRINTER_BUDGET_S = 25.0


@dataclass
class Finding:
    """One thing to say. `sentence` says what IS wrong; `fix` says what to do about it. Never one without the
    other: a refusal that does not name the remedy is the "computer says no" this module exists to avoid."""

    check: str
    severity: str
    sentence: str
    fix: str = ""
    measurement: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {"check": self.check, "severity": self.severity, "sentence": self.sentence,
                "fix": self.fix, "measurement": self.measurement}


@dataclass
class Report:
    findings: list[Finding] = field(default_factory=list)

    @property
    def stops(self) -> list[Finding]:
        return [f for f in self.findings if f.severity == STOP]

    @property
    def looks(self) -> list[Finding]:
        return [f for f in self.findings if f.severity == LOOK]

    @property
    def skips(self) -> list[Finding]:
        return [f for f in self.findings if f.severity == SKIPPED]

    @property
    def blocked(self) -> bool:
        return bool(self.stops)

    def headline(self) -> str:
        """One line. A clean file gets one short sentence and nothing else to read.

        A count of checks that COULD NOT RUN is carried on every line that is not itself a refusal, because
        "we checked and it is fine" and "we could not check" are different things and only one of them is
        reassuring. It is a count and not a list: the names are in `skipped`, one tap away."""
        if self.stops:
            first = self.stops[0].sentence
            more = len(self.stops) - 1
            return first if not more else f"{first} And {more} other thing{'s' if more > 1 else ''} will stop it."
        unrun = len(self.skips)
        tail = "" if not unrun else f" {unrun} check{'s' if unrun > 1 else ''} could not run."
        if self.looks:
            n = len(self.looks)
            return f"This should print. {n} thing{'s are' if n > 1 else ' is'} worth a look first.{tail}"
        if unrun and not self.findings_ran:
            return "Nothing could be checked before sending this. The reasons are listed."
        return f"Nothing wrong found.{tail}"

    @property
    def findings_ran(self) -> bool:
        return any(f.severity != SKIPPED for f in self.findings)

    def to_dict(self) -> dict[str, Any]:
        return {"blocked": self.blocked, "headline": self.headline(),
                "stop": [f.to_dict() for f in self.stops],
                "look": [f.to_dict() for f in self.looks],
                "skipped": [f.to_dict() for f in self.skips]}


# -------------------------------------------------------------------------------------- what the printer says
@dataclass
class PrinterFacts:
    """What the printer told us about itself, just now. A field is None when the printer did not say, and
    `missing` then holds the plain-English reason, which becomes the skip line in the report. There is no
    default for anything here: "assume 0.4" is how a check starts refusing good files."""

    name: str
    brand: str = ""
    model: str = ""
    travel: dict[str, Any] | None = None
    temps: dict[str, Any] | None = None
    commands: set[str] | None = None
    nozzle_mm: float | None = None
    start_macro: str | None = None
    start_macro_params: dict[str, Any] | None = None
    missing: dict[str, str] = field(default_factory=dict)


async def gather_printer_facts(drv: Any, printer: dict[str, Any], *,
                               budget_s: float = PRINTER_BUDGET_S) -> PrinterFacts:
    """Ask the printer about itself. Read-only throughout: nothing here sends a command, so this is safe to
    call against a machine that is mid-print.

    Every question is asked independently and a refusal is recorded rather than raised, because one fact the
    printer will not give up must not cost us the checks that the other facts support.

    `budget_s` caps the LOT. The driver gives each read 20 seconds of patience, deliberately, because a printer
    that is mid-print answers slowly and that is exactly when the next file gets queued -- but four patient
    reads in a row could leave a thumb on the phone waiting over a minute. Once the budget is gone the
    remaining questions are not asked and are reported as skipped, which is the same honest outcome as a
    printer that would not answer them."""
    name = printer.get("name") or printer.get("id") or "the printer"
    f = PrinterFacts(name=name, brand=str(printer.get("brand") or ""), model=str(printer.get("model") or ""))
    deadline = time.monotonic() + budget_s

    async def ask(key: str, coro, describe: str):
        left = deadline - time.monotonic()
        if left <= 0:
            coro.close()                    # never started, so nothing is left pending
            f.missing[key] = (f"The hub ran out of time asking {name} about itself before it could ask about "
                              f"{describe}.")
            return None
        try:
            return await asyncio.wait_for(coro, timeout=left)
        except asyncio.TimeoutError:
            f.missing[key] = f"{name} did not answer in time when asked about {describe}."
        except Unsupported as e:
            f.missing[key] = e.fix or f"{name} does not report {describe}."
        except DriverError as e:
            f.missing[key] = f"{name} could not be asked about {describe} ({e.reason})."
        except (OSError, ValueError, KeyError, TypeError) as e:
            log.warning("preflight could not read %s from %s: %s", key, name, e)
            f.missing[key] = f"{name} could not be asked about {describe}."
        return None

    f.travel = await ask("travel", drv.travel_limits(), "how far its head can travel")
    f.temps = await ask("temperature", drv.temperature_limits(), "how hot its heaters may get")
    f.commands = await ask("commands", drv.known_commands(), "which commands it accepts")
    noz = await ask("nozzle", drv.nozzle(), "which nozzle is fitted")
    if isinstance(noz, dict):
        d = noz.get("diameter_mm")
        f.nozzle_mm = float(d) if isinstance(d, (int, float)) and not isinstance(d, bool) else None
        if f.nozzle_mm is None:
            f.missing["nozzle"] = f"{name} did not say which nozzle is fitted."

    # The start-up macro is only asked about when the printer has already listed its commands, so we ask about
    # a macro we know exists rather than guessing a name.
    if f.commands:
        for candidate in START_MACROS:
            if candidate in f.commands:
                params = await ask("macro_parameters", drv.macro_parameters(candidate), f"how {candidate} is written")
                if isinstance(params, dict):
                    f.start_macro, f.start_macro_params = candidate, params
                break
    return f


# ------------------------------------------------------------------------------------------------- the checks
def _named(commands: set[str]) -> set[str]:
    """The word-style commands only. A one-character word is dropped too: a file whose last line was cut off
    mid-write leaves a bare `G`, and reporting that the printer cannot run `G` would be nonsense."""
    return {c.upper() for c in commands if len(c) > 1 and not _NUMBERED.match(c)}


def _call_params(path: Path, macro: str, *, limit: int = 2 * 1024 * 1024) -> dict[str, str] | None:
    """The parameters the file passes to `macro`, from its first call. None when the file never calls it.

    Only the head of the file is read: a slicer puts its start-up call in the first few hundred lines, and a
    call appearing a megabyte in is not the start-up call."""
    want = macro.upper().encode()
    try:
        with open(path, "rb") as fh:
            blob = fh.read(limit)
    except OSError:
        return None
    for raw in blob.splitlines():
        line = raw.split(b";", 1)[0].strip()
        if not line:
            continue
        parts = line.split()
        if parts[0].upper() != want:
            continue
        out: dict[str, str] = {}
        for p in parts[1:]:
            if b"=" in p:
                k, _, v = p.partition(b"=")
                out[k.decode("ascii", "replace").upper()] = v.decode("ascii", "replace")
        return out
    return None


def _model_matches(facts: PrinterFacts, origin: Any) -> bool | None:
    """Does the file's own header name the printer it is being sent to? None when the file does not say, or
    when the hub does not know what the target is -- which is "cannot tell", never "no"."""
    made_for = getattr(origin, "printer_model", None) if origin is not None else None
    target = " ".join(x for x in (facts.brand, facts.model) if x).strip()
    if not made_for or not target:
        return None
    a, b = _loose(made_for), _loose(target)
    return a in b or b in a


def check_commands(scan: Scan, facts: PrinterFacts, origin: Any) -> Finding:
    """THE HEADLINE CHECK. Is this file's start-up G-code written for a different machine?

    A sliced file opens by calling its machine's own start-up macro, and that macro belongs to the printer's
    configuration rather than to G-code. Klipper answers a command it does not have with `Unknown command` and
    stops the print, so the file dies on its first line having heated and moved nothing. Catching it before the
    send turns a confusing abort into a sentence naming the problem.

    **IT TAKES TWO SIGNALS TO REFUSE, and the second one is not padding -- it is the fix for a false positive
    this check actually produced.** The signals are:

      1. the file calls a named command the printer did not list, AND
      2. the file's own header names a different printer from the one it is going to.

    Signal 1 alone is not enough, because a printer's command list is a FLOOR and not a census (see
    `drivers.moonraker.named_commands`). The Snapmaker U1 does not list `SET_PURIFIER_MODE` or eight other
    commands that its own files call, so an earlier cut of this check blocked the U1's own file from the U1
    while the U1 was printing it. Signal 2 alone is not enough either, because profiles get renamed and a model
    string can be spelt a dozen ways; on its own it is the WORTH-A-LOOK that `check_prepared_for` reports.

    Together they are strong, and measured on the user's two machines they separate the real case from the false one
    exactly: the SV08 Max's file sent to the U1 trips both signals (`START_PRINT` and `END_PRINT` unlisted, and the header
    says Sovol SV08 MAX), while the U1's own file sent to the U1 trips only the first and passes.

    When the file does not say what it was made for, signal 2 cannot be evaluated and the check is SKIPPED and
    said to be skipped. Refusing on signal 1 alone is what this docstring exists to prevent."""
    if facts.commands is None:
        return Finding("commands", SKIPPED,
                       f"The hub did not check whether {facts.name} knows the commands in this file.",
                       facts.missing.get("commands", f"{facts.name} would not list the commands it accepts."))
    used = _named(scan.commands)
    if not used:
        return Finding("commands", FINE, "This file only uses standard G-code commands.")
    unlisted = sorted(c for c in used if c not in facts.commands)
    if not unlisted:
        return Finding("commands", FINE, f"{facts.name} knows every command in this file.")

    same_machine = _model_matches(facts, origin)
    made_for = getattr(origin, "printer_model", None) if origin is not None else None
    if same_machine is None:
        return Finding("commands", SKIPPED,
                       f"The hub did not check whether this file's start-up commands suit {facts.name}.",
                       f"{facts.name} does not list every command it accepts, and this file does not say which "
                       f"printer it was prepared for, so the hub could not tell a real mismatch from a command "
                       f"the printer simply does not advertise.",
                       {"unlisted": unlisted})
    if same_machine:
        # The file says it is for this machine and the machine agrees it is this machine. The unlisted commands
        # are almost certainly the vendor's own extras, which Klipper does not advertise. Nothing to say.
        return Finding("commands", FINE,
                       f"This file's start-up commands are the ones {facts.name} uses.", "",
                       {"unlisted_but_expected": unlisted})

    shown = ", ".join(unlisted[:3]) + (f" and {len(unlisted) - 3} more" if len(unlisted) > 3 else "")
    return Finding("commands", STOP,
                   f"This file was prepared for {made_for}, and it starts the print with {shown}, which "
                   f"{facts.name} does not have -- so the print would stop on its first line.",
                   f"Slice the file again with {facts.name} chosen as the printer. The file was not sent and "
                   f"nothing on {facts.name} was changed.",
                   {"unlisted": unlisted, "count": len(unlisted), "prepared_for": made_for})


def check_travel(scan: Scan, facts: PrinterFacts) -> Finding:
    """Does every move in the file land somewhere the machine can actually reach?

    Checked against the printer's TRAVEL LIMITS, not its bed size, and the difference is the whole reason this
    check does not cry wolf. The SV08 Max's plate is 500 x 500 but its head travels from X -11 to X 502,
    because it primes off the front-left corner -- it was sitting at X -2 while this was being written. A check
    against the plate would refuse a file for doing something correct. The travel limits are the numbers
    Klipper itself range-checks every move against, so a file inside them is a file it will accept."""
    if facts.travel is None:
        return Finding("travel", SKIPPED, f"The hub did not check whether this fits on {facts.name}.",
                       facts.missing.get("travel", f"{facts.name} did not say how far its head can travel."))
    if not scan.moves_trustworthy:
        return Finding("travel", SKIPPED, f"The hub did not check whether this fits on {facts.name}.",
                       f"The size of this print could not be measured because {scan.untrustworthy_because}.")
    if not scan.has_box:
        return Finding("travel", SKIPPED, f"The hub did not check whether this fits on {facts.name}.",
                       "No movement commands were found in this file, so there was nothing to measure.")

    lo, hi = facts.travel.get("min") or [], facts.travel.get("max") or []
    over: list[dict[str, Any]] = []
    for i, (axis, f_lo, f_hi) in enumerate((("X", scan.min_x, scan.max_x), ("Y", scan.min_y, scan.max_y),
                                            ("Z", scan.min_z, scan.max_z))):
        p_lo = lo[i] if i < len(lo) else None
        p_hi = hi[i] if i < len(hi) else None
        if f_hi is not None and isinstance(p_hi, (int, float)) and f_hi > p_hi + TRAVEL_SLACK_MM:
            over.append({"axis": axis, "needs_mm": round(f_hi, 1), "limit_mm": round(float(p_hi), 1), "end": "max"})
        if f_lo is not None and isinstance(p_lo, (int, float)) and f_lo < p_lo - TRAVEL_SLACK_MM:
            over.append({"axis": axis, "needs_mm": round(f_lo, 1), "limit_mm": round(float(p_lo), 1), "end": "min"})

    span = {"x_mm": _span(scan.min_x, scan.max_x), "y_mm": _span(scan.min_y, scan.max_y),
            "z_mm": _span(scan.min_z, scan.max_z)}
    if not over:
        note = " Only part of the file was measured, so a later move could still be outside." if scan.truncated else ""
        return Finding("travel", FINE, f"This fits on {facts.name}.{note}", "", span)

    worst = over[0]
    axis, needs, limit = worst["axis"], worst["needs_mm"], worst["limit_mm"]
    reach = (f"reaches {axis} {needs}mm, past the {limit}mm it can reach" if worst["end"] == "max"
             else f"reaches {axis} {needs}mm, outside the {limit}mm it can reach")
    return Finding("travel", STOP,
                   f"This print does not fit on {facts.name}: it {reach}.",
                   "Make it smaller, move it on the plate, or send it to a bigger printer. If you scaled it up, "
                   "scale it back. The file was not sent.",
                   {"outside": over, **span})


def _span(lo: float | None, hi: float | None) -> float | None:
    return None if lo is None or hi is None else round(hi - lo, 1)


def check_temperatures(scan: Scan, facts: PrinterFacts) -> list[Finding]:
    """Does the file ask for a temperature the printer will refuse?

    Read from the M104/M109/M140/M190 commands in the file, which is what the printer will actually be told, and
    compared with the machine's own `max_temp`. These differ between the user's two machines -- the SV08 Max allows a
    110C bed and the U1 100C -- so a file that is fine on one is refused by the other. The firmware rejects an
    out-of-range target and aborts, so this is a STOP and not a warning."""
    if facts.temps is None:
        return [Finding("temperature", SKIPPED,
                        f"The hub did not check this file's temperatures against {facts.name}.",
                        facts.missing.get("temperature", f"{facts.name} did not say how hot its heaters may get."))]
    out: list[Finding] = []
    for label, asked, cap, part in (("bed", scan.bed_target_c, facts.temps.get("bed_max_c"), "bed"),
                                    ("nozzle", scan.nozzle_target_c, facts.temps.get("nozzle_max_c"), "nozzle")):
        if asked is None or not isinstance(cap, (int, float)):
            continue
        if asked > cap:
            out.append(Finding(f"{label}_temperature", STOP,
                               f"This file heats the {part} to {asked:g}C, and {facts.name} will not go above "
                               f"{cap:g}C, so it would stop before printing.",
                               f"Slice the file again with a {part} temperature of {cap:g}C or less. "
                               f"The file was not sent.",
                               {"asked_c": asked, "limit_c": float(cap)}))
    if out:
        return out
    if scan.bed_target_c is None and scan.nozzle_target_c is None:
        return [Finding("temperature", SKIPPED,
                        f"The hub did not check this file's temperatures against {facts.name}.",
                        "This file does not set a bed or nozzle temperature of its own.")]
    return [Finding("temperature", FINE, f"The temperatures in this file are within what {facts.name} allows.",
                    "", {"bed_c": scan.bed_target_c, "nozzle_c": scan.nozzle_target_c})]


def check_start_macro(path: Path, facts: PrinterFacts) -> Finding:
    """The confusing failure, rather than the clean one: the start-up macro EXISTS on the target but is written
    to take different parameters.

    Two directions, and they fail differently, so they are reported differently:

    * The macro reads a parameter the file does not pass, and has no fallback for it -- the macro raises on its
      first line and the print stops. STOP.
    * The file passes a parameter the macro never reads -- the firmware ignores it in silence. The print runs
      and the bed may simply never heat, with nothing anywhere saying why. LOOK, naming the parameter.

    NOT EXERCISED ON THE USER'S HARDWARE, and that is stated here rather than in a commit message: both his Klipper
    machines have start-up macros that take no parameters at all (the SV08 Max reads its temperatures out of
    `printer.heater_bed.target` instead), so there is nothing for this to find on either. It is unit-tested against the
    real shape of a Klipper macro body and is honest about being quiet on this box."""
    if facts.start_macro is None or not isinstance(facts.start_macro_params, dict):
        return Finding("start_macro", SKIPPED,
                       f"The hub did not check how this file starts the print on {facts.name}.",
                       facts.missing.get("macro_parameters",
                                         f"{facts.name} did not describe how its start-up macro is written."))
    macro = facts.start_macro
    passed = _call_params(Path(path), macro)
    if passed is None:
        return Finding("start_macro", SKIPPED,
                       f"The hub did not check how this file starts the print on {facts.name}.",
                       f"This file does not call {macro}, so there were no settings to compare.")

    reads = {str(x).upper() for x in (facts.start_macro_params.get("reads") or [])}
    required = {str(x).upper() for x in (facts.start_macro_params.get("required") or [])}
    missing = sorted(required - set(passed))
    if missing:
        return Finding("start_macro", STOP,
                       f"{facts.name} starts a print with {macro}, which needs "
                       f"{' and '.join(missing)}, and this file does not pass "
                       f"{'them' if len(missing) > 1 else 'it'} -- so the print would stop on its first line.",
                       f"Slice the file again with {facts.name} chosen as the printer, so its own start-up "
                       f"settings are written in. The file was not sent.",
                       {"macro": macro, "missing": missing, "passed": sorted(passed)})
    ignored = sorted(set(passed) - reads)
    if ignored:
        return Finding("start_macro", LOOK,
                       f"This file passes {' and '.join(ignored)} to {macro}, and {facts.name} ignores "
                       f"{'those' if len(ignored) > 1 else 'that'}. The print will run, but whatever "
                       f"{'they were' if len(ignored) > 1 else 'it was'} meant to set will not happen.",
                       f"If a temperature is in that list, set it in the slicer's own start G-code instead, or "
                       f"slice again with {facts.name} chosen as the printer.",
                       {"macro": macro, "ignored": ignored, "reads": sorted(reads)})
    return Finding("start_macro", FINE, f"This file starts the print the way {facts.name} expects.")


def check_nozzle(facts: PrinterFacts, origin: Any) -> Finding:
    """The nozzle the file was sliced for against the nozzle the printer says is fitted.

    WORTH A LOOK, NOT A STOP, and that was the user's correction: the customer may have changed the nozzle since, and
    the printer's config is only as fresh as the last time it was told. A 0.4 file on a 0.6 nozzle prints badly rather
    than not at all, so refusing it would be this module overruling the person who owns the machine."""
    file_mm = getattr(origin, "nozzle_mm", None) if origin is not None else None
    if not isinstance(file_mm, (int, float)):
        return Finding("nozzle", SKIPPED, "The hub did not check this file's nozzle size.",
                       "This file does not say which nozzle it was sliced for.")
    if facts.nozzle_mm is None:
        return Finding("nozzle", SKIPPED, "The hub did not check this file's nozzle size.",
                       facts.missing.get("nozzle", f"{facts.name} did not say which nozzle is fitted."))
    said = mismatch_sentence(float(file_mm), [facts.nozzle_mm], facts.name)
    if said is None:
        return Finding("nozzle", FINE, f"This file was sliced for the {file_mm:g}mm nozzle {facts.name} has fitted.")
    return Finding("nozzle", LOOK, said,
                   "If you have changed the nozzle and not told the printer, this is nothing. If you have not, "
                   "slice the file again for the nozzle that is fitted.",
                   {"file_mm": float(file_mm), "printer_mm": facts.nozzle_mm})


def check_prepared_for(facts: PrinterFacts, origin: Any, *, already_said: bool = False) -> Finding:
    """What the file says it was prepared for, against the printer it is going to.

    This is the EXPLANATION, not the enforcement: a profile can be renamed and a model string can be spelt a
    dozen ways, so a name that does not match is worth a look and never a stop. What blocks is `check_commands`,
    which asks the machine rather than reading a label.

    `already_said` is set when `check_commands` has ALREADY refused the send on this exact mismatch, and it
    turns this finding into a quiet FINE. Without it the customer reads the same fact twice in two registers --
    a stop naming the printer the file was made for, then a warning naming it again."""
    made_for = getattr(origin, "printer_model", None) if origin is not None else None
    if not made_for:
        return Finding("prepared_for", SKIPPED, "The hub did not check which printer this file was made for.",
                       "This file does not say which printer it was prepared for.")
    target = " ".join(x for x in (facts.brand, facts.model) if x).strip()
    if not target:
        return Finding("prepared_for", SKIPPED, "The hub did not check which printer this file was made for.",
                       f"The hub does not know what make and model {facts.name} is.")
    if _model_matches(facts, origin):
        return Finding("prepared_for", FINE, f"This file was prepared for {made_for}.")
    if already_said:
        return Finding("prepared_for", FINE, f"This file was prepared for {made_for}.", "",
                       {"mismatch_reported_by": "commands"})
    # "sending it to SV08 Max, which is a Sovol SV08 Max" reads as a stutter. The make and model are only
    # worth adding when the printer's name is not already them.
    also = "" if _loose(target) == _loose(facts.name) else f", which is a {target}"
    return Finding("prepared_for", LOOK,
                   f"This file says it was prepared for {made_for}, and you are sending it to "
                   f"{facts.name}{also}.",
                   f"If that is deliberate, carry on. If not, slice it again with {facts.name} chosen.",
                   {"file_says": made_for, "target": target})


def _loose(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(s).lower())


def check_tower(path: Path) -> Finding:
    """Is the prime tower too tall for how thin it is?

    Measured from the file's own lines (``slicer/tower_shape.py``). What the hub slices has been put right already, so this is
    for a file sliced somewhere else. A STOP, the only one here about how a print goes rather than whether it
    starts. Like every stop, "send anyway" passes it."""
    from .slicer import tower_shape
    try:
        shape = tower_shape.worst_in(path)
    except (OSError, ValueError, KeyError, zipfile.BadZipFile) as e:
        log.warning("preflight could not measure the prime tower in %s: %s", path, e)
        return Finding("prime_tower", SKIPPED, "The hub did not check this file's prime tower.", "The file could not be read.")
    if shape is None:
        return Finding("prime_tower", FINE, "This print has no prime tower.")
    if not shape.too_thin:
        return Finding("prime_tower", FINE, "The prime tower is sturdy enough for its height.", "", shape.to_dict())
    return Finding("prime_tower", STOP, f"{tower_shape.sentence(shape)}.",
                   "Prepare it again from the model in PrinterPilot, which makes the tower sturdy enough, or send it anyway "
                   "and keep an eye on the tower. The file was not sent.", shape.to_dict())


async def check_geometry(path: Path, wait_s: float = GEOMETRY_WAIT_S) -> list[Finding]:
    """Shapes likely to come off the plate or print into air: a tiny footprint under a tall object, a thin tall
    wall, a long unsupported bridge, a steep overhang.

    This is not new work: it is the plan card's own check (`slicer/plan_check.py`), in its own low-priority process
    and never in the hub, and a file that was already checked is not read again. Every one of them is a judgement
    about how a print will behave, not a number the machine will refuse, so they are all WORTH A LOOK and none of
    them ever blocks a send. A check that did not run or did not finish is SKIPPED, never fine."""
    from .slicer import plan_check
    doc = await plan_check.shared().check(path, wait_s=wait_s)
    if doc is None:
        return [Finding("geometry", SKIPPED, "The hub did not finish checking this print for overhangs or thin parts.",
                        "It is a big file and the check takes longer than a send waits.")]
    if doc.get("error"):
        log.warning("preflight could not check the shape of %s: %s", path, doc["error"])
        return [Finding("geometry", SKIPPED, "The hub did not check this print for overhangs or thin parts.",
                        "It could not make out the printed parts in this file, or the check could not run.")]
    out = []
    for fl in [f for f in doc["flags"] if f.get("kind") != "check_incomplete"][:5]:
        out.append(Finding(f"geometry.{fl.get('kind') or 'risk'}", LOOK,
                           str(fl.get("message") or "Part of this print looks risky."),
                           "Supports, a brim, or turning the part on the plate usually fix this. "
                           "It is only a warning -- the print will still start.",
                           {k: fl.get(k) for k in ("kind", "object", "layer", "z_mm", "measurement")}))
    if not doc["complete"]:
        out.append(Finding("geometry", SKIPPED, "The hub did not finish checking this print for overhangs or thin parts.",
                           "It only got part way through the file, so there may be more than is listed here."))
    return out or [Finding("geometry", FINE, "Nothing about this shape looks risky.")]


async def check_filament(path: Path, scan: Scan, printer: dict[str, Any], filament: Any) -> Finding:
    """Will this print finish on what is left on the reel?

    EVERY NUMBER HERE COMES FROM `filament.FilamentService.fit`, which owns reels, densities, RFID tags and the
    grams-from-extrusion arithmetic. This function supplies the two facts that are properties of the FILE --
    how much filament it needs, and which slots it uses -- and translates the verdict into a severity. It
    deliberately does no arithmetic: a second opinion on the same question computed a different way is how the
    two disagree in front of a customer.

    `fit()` takes either a `path` ON THE PRINTER or a length in `need_mm`. Pre-flight runs BEFORE the upload, so
    the file is not on the printer yet and the path form is not available here. `need_mm` is read from the local
    file by `slicer/runner.parse_gcode_metrics`, which is the slicer's own figure out of the file's footer.

    SEVERITY MAPPING, and why none of them stops a send:
      * `fits`     -> FINE
      * `tight`    -> LOOK. It might finish and it might not; that is worth a sentence and not a refusal.
      * `wont_fit` -> LOOK. `fit()` states `never_blocks` in its own return value, so blocking here would
                      contradict the contract of the thing being called -- and the customer can change the reel
                      between queueing this and printing it, which is exactly why the user removed the
                      filament-TYPE and printer-idle checks.
      * `unknown`  -> SKIPPED, carrying the service's own sentence as the reason. This is the ordinary answer on
                      a Bambu A1 and on the SV08 Max, and it must never read as "you have enough".

    A MULTI-COLOUR PRINT IS SENT ITS PER-FILAMENT BREAKDOWN, not just a total. A multi-filament file carries
    one length per filament -- the Snapmaker U1's own two-colour job reads
    `; filament used [mm] = 74218.50, 3890.88` -- and `fit()` takes them as `need_mm_per_tool`. Collapsing them
    to a single total would charge the whole print to whichever reel was asked about, which is a false "not
    enough" and the cry-wolf this module exists to avoid. On those real numbers it is the difference between
    knowing one slot needs 221 g and the other 12 g, and asserting 78.1 m against one reel.

    This parameter did not exist when the check was first written; the gap was reported rather than worked
    around with arithmetic here, and it was then closed on the filament branch. That is the order these two
    things have to happen in: a second opinion on the same question, computed a different way, is how the two
    end up disagreeing in front of a customer.

    **THE SLOT MAPPING IS AN ASSUMPTION AND IS PASSED ON AS ONE.** `fit()` lines the file's filaments up with
    the slots in order, lowest first, and says so in its `notes` -- the printer does not confirm which filament
    goes in which slot. Those notes are appended to the advice whenever a verdict is shown, so a per-reel figure
    never reaches the customer looking like a fact the printer vouched for.
    """
    pid = printer.get("id")
    if filament is None or not pid:
        return Finding("filament", SKIPPED, "The hub did not check whether there is enough filament left.",
                       "This hub does not keep track of what is left on your reels.")
    metrics = await asyncio.to_thread(_file_metrics, path)
    metrics = metrics if isinstance(metrics, dict) else {}
    need_mm = metrics.get("filament_mm")
    if not isinstance(need_mm, (int, float)) or isinstance(need_mm, bool) or need_mm <= 0:
        return Finding("filament", SKIPPED, "The hub did not check whether there is enough filament left.",
                       "This file does not say how much filament it needs.")
    # The per-filament split when the file has one, so a two-colour print is judged reel by reel.
    #
    # ONE OR THE OTHER IS SENT, NEVER BOTH, and that is deliberate. `fit()` refuses a list whose sum disagrees
    # with a total it was also given -- a good guard for a caller holding two independent figures, but here
    # both come out of the SAME line of the file, so the total carries no extra information and would only
    # introduce a way to fail. The two are rounded separately (the sum of rounded parts is not the rounded
    # sum), so sending both could 422 on a hundredth of a millimetre and cost the check for nothing.
    #
    # ZERO-LENGTH ENTRIES ARE DROPPED FIRST, and that is not tidying. How many entries the line carries is a
    # property of the PROFILE, not of the print: the SV08 Max fixture reads `22137.97, 0.00, 0.00, 0.00` for a
    # single-colour print, while a real two-colour U1 job reads `74218.50, 3890.88`. Sent as it stands, the
    # first gives `fit()` four lengths against one slot, which it cannot line up, so a file with exactly one
    # real filament gets the weakest answer instead of the exact one.
    #
    # WHY COMPACTING CANNOT MISATTRIBUTE A LENGTH TO THE WRONG REEL, which is the thing worth being sure of.
    # Dropping zeros preserves order, and `tools` is sorted ascending, so an unused filament and the unused
    # tool beside it both disappear and the survivors stay in step -- under exactly the lowest-first assumption
    # `fit()` already makes and already declares in its notes. And where that breaks down it breaks SAFELY:
    # `fit()` only uses a breakdown when `len(per_filament) == len(tools)`, so a count that does not line up
    # falls back to comparing against all the reels together rather than charging the wrong reel.
    raw = metrics.get("filament_mm_per_filament")
    used = [float(x) for x in raw if isinstance(x, (int, float)) and not isinstance(x, bool) and float(x) > 0] \
        if isinstance(raw, list) else []
    per_tool = used if len(used) > 1 else None
    ask: dict[str, Any] = ({"need_mm_per_tool": per_tool} if per_tool else {"need_mm": float(need_mm)})
    try:
        doc = await filament.fit(pid, tools=sorted(scan.tools) or None, **ask)
    except Exception as e:                   # FilamentError and anything else: the reel is never worth a refusal
        reason = getattr(e, "reason", None) or "The hub could not work out what is left on your reels."
        log.warning("preflight could not check filament for %s: %s", pid, e)
        return Finding("filament", SKIPPED, "The hub did not check whether there is enough filament left.",
                       str(reason))

    verdict = str((doc or {}).get("verdict") or "unknown")
    headline = str((doc or {}).get("headline") or "").strip()
    measurement = {k: (doc or {}).get(k) for k in ("verdict", "needed", "reels", "notes")}
    # `fit()`'s own notes include the one caveat a per-reel figure must never be shown without: the file's
    # filaments were lined up with the slots in order, and the printer did not confirm that order. Carrying it
    # through is the difference between a figure and a figure the customer can weigh.
    notes = " ".join(str(n).strip() for n in ((doc or {}).get("notes") or []) if str(n).strip())
    if verdict == "fits":
        return Finding("filament", FINE, headline or "There is enough filament left for this print.", "", measurement)
    if verdict in ("tight", "wont_fit"):
        fix = ("Put a fuller reel on before you start it, or weigh this one and tell PrinterPilot, which makes "
               "the estimate firmer. The print will still start.")
        return Finding("filament", LOOK, headline or "There may not be enough filament left for this print.",
                       f"{fix} {notes}".strip(), measurement)
    return Finding("filament", SKIPPED, "The hub did not check whether there is enough filament left.",
                   f"{headline or 'The hub could not tell how much is left on your reels.'} {notes}".strip(),
                   measurement)


def _file_metrics(path: Path) -> dict[str, Any]:
    """The slicer's own figures from the file's footer. Never raises: an unreadable file has no figures."""
    try:
        from .slicer.runner import parse_gcode_metrics
        return parse_gcode_metrics(Path(path)) or {}
    except (OSError, ValueError, KeyError, TypeError, ImportError) as e:
        log.warning("preflight could not read the slicer's figures from %s: %s", path, e)
        return {}


def bed_clear_skip(printer: dict[str, Any]) -> Finding:
    """A standing, deliberate skip. The hub has camera frames for some printers and cannot read a bed from one,
    so there is no check -- and saying nothing at all would let the customer assume someone looked."""
    has_cam = bool(printer.get("cameras"))
    why = ("The hub cannot tell from a camera picture whether a bed is clear, so nobody checked."
           if has_cam else "This printer has no camera, so nobody could look.")
    return Finding("bed_clear", SKIPPED, "The hub did not check whether the bed is clear.", why)


# ------------------------------------------------------------------------------------------------ the whole run
async def run(path: str | Path, drv: Any, printer: dict[str, Any], *,
              want_geometry: bool = True, printer_budget_s: float = PRINTER_BUDGET_S,
              filament: Any = None) -> Report:
    """Everything, against one printer, for one file. Read-only: nothing here sends a command to a printer and
    nothing writes to the file, so it is safe against a machine that is mid-print.

    Never raises. A check whose input is missing becomes a named skip, because the caller's next move on an
    exception would have to be to send the file anyway, and a report that says which check was skipped is
    strictly better than a traceback in a log."""
    p = Path(path)
    r = Report()

    def read_the_file() -> tuple[Scan, Any]:
        """The file's commands and header, in one worker thread. Its shape is measured in another process."""
        sc = scan_gcode(p)
        try:
            org = read_origin(p)
        except (OSError, ValueError, KeyError, TypeError) as e:
            log.warning("preflight could not read the header of %s: %s", p, e)
            org = None
        return sc, org

    async def shape() -> list[Finding]:
        return await check_geometry(p) if want_geometry else []

    # The file and the printer are read at the same time: neither depends on the other, and a send should not
    # wait for them in series.
    (scan, origin), facts, geometry = await asyncio.gather(
        asyncio.to_thread(read_the_file), gather_printer_facts(drv, printer, budget_s=printer_budget_s), shape())

    commands = check_commands(scan, facts, origin)
    r.findings.append(commands)
    r.findings.append(check_travel(scan, facts))
    r.findings.extend(check_temperatures(scan, facts))
    r.findings.append(await asyncio.to_thread(check_start_macro, p, facts))
    r.findings.append(check_nozzle(facts, origin))
    r.findings.append(check_prepared_for(facts, origin, already_said=commands.severity == STOP))
    r.findings.append(await asyncio.to_thread(check_tower, p))
    r.findings.extend(geometry)
    r.findings.append(await check_filament(p, scan, printer, filament))
    r.findings.append(bed_clear_skip(printer))
    return r
