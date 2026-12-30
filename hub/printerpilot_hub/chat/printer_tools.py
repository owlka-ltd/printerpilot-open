"""The tools themselves. THIRTEEN reads, ONE gated write and one that only asks a question back, each
one enumerated below with why it is safe. (The sentence used to say "nine reads" and was simply out of
date -- a reviewer counted. A test now checks the number against the table and the table against
`TOOLS`, because a stale count in the one place that claims to be an enumeration is how a reader learns
not to trust the rest of it.)

| tool | reaches a printer | why it is safe |
| ---------------------- | ------------------- | ---------------- |
| list_printers | read | the hub's own list and each printer's live status dict |
| read_printer_state | read | one Moonraker/Bambu status read; this is the re-measure primitive |
| measure_progress | read | repeated status reads over a stated window, rate-limited to one per `SAMPLE_GAP_S` |
| test_against_a_budget | read | one status read, then arithmetic in the hub; it can only ever REFUSE an answer |
| read_machine_limits | read | two Driver-protocol reads (`travel_limits`, `temperature_limits`), both documented read-only |
| list_config_files | read | file names only |
| read_config_file | read | through `redact.py`; credentials hidden by name, never silently |
| read_macros | read | same filter; this is how it learns what a macro would actually send |
| search_running_file | read | the G-code the printer is already printing, downloaded by the driver's own `fetch_job_file` |
| check_stop_early | read | the same downloaded file, counted; it decides nothing and sends nothing |
| read_print_history | read | the hub's own ledger, on this Mac |
| list_files | read | through `FileBrowser`, already confined to the customer's own places |
| read_text_file | read | the same confinement; opened `rb`, never written, and refuses a binary |
| ask_the_customer | neither | a no-op that ends the turn as a question; it touches nothing at all |
| printer_command | **WRITE** | goes through `Executor`, the same object the phone's command route uses, PLUS the denylist below |

**This table is the enumeration, so it must be COMPLETE, and it has been wrong once already**: four
tools were added after it was first written and none of them appeared here, which is an incomplete
safety list presented as a whole one. `test_a_tool_added_later_is_still_in_the_safety_table` now fails
if a registered tool is missing from it, so the next omission is caught rather than noticed.

the card bar §3b -- reading never cards -- is kept exactly: not one read asks anyone anything.

THE WRITE, in detail, because it is the part that has to be right.

`printer_command` builds the SAME body the phone sends to `POST /v1/printers/{id}/commands` and hands it to
`ctx.executor.execute`. Three things make it strictly weaker than that route, not equal to it:

  1. **It never carries a `confirm_token`.** The model therefore cannot approve its own card. When the
     executor answers `428 confirm_required`, the tool returns the card as a PROPOSAL -- text for the model
     plus a structured block the phone renders -- and the customer approves it through the route they
     already have. There is no new approval surface and no second token path.
  2. **An always-confirm list, checked BEFORE the executor and independent of it** (`ALWAYS_CONFIRM_ACTIONS`,
     `ALWAYS_CONFIRM_WORDS`). Nothing is banned, so `FIRMWARE_RESTART`, `M112`, a cancel, a jog and the rest ARE reachable from a
     conversation, but only as a PROPOSAL: this tool never calls the executor for them at all, so they cannot be sent whatever the
     executor would have decided (it passes `stop` unasked on an SV08 mid-print). The customer's tap on the card, which says
     plainly what the action does and its risk, is what sends it, through the phone's own state-bound command path and the
     executor's confirm token. The model never holds or mints that token. Starting a print is a separate route (STEERED_ACTIONS
     below).
  3. **`expect_state` is read by the HUB immediately before the call**, never stated by the model. A model
     that guessed the state would get a `409` and learn nothing; the hub reading it means the mid-print
     check is done against what is actually true.

Everything the executor already does is unchanged and is relied on: the allowlist, the per-model safety
profile, the kill switch, the audit log, the ledger mirror. This module adds no permission and removes
several.

WHY A WRITE AT ALL, rather than proposals only. Ledger W1: "raise the speed, **measure the achieved rate
and re-estimate from that**". `M220` inside 50-150% is already pre-approved mid-print by the allowlist and
is reversible by sending it back -- that is the one lever the worked example actually used, and a
conversation that cannot pull it cannot run the worked example. Everything stiffer than that is a proposal.
"""
from __future__ import annotations

import asyncio
import re
import time
from pathlib import Path
from typing import Any

from .. import executor as executor_mod
from ..drivers.base import BadArgs, DriverError, PrinterOffline, Unsupported
from ..object_names import is_tower
from ..redact import RedactionError, describe_hidden
from ..start_forms import start_word_in
from .facts import SOURCES, Budget, exceeds

# WHICH INSTRUMENT `job.progress` ACTUALLY IS. Checked against the driver, not assumed
# (`drivers/moonraker.py`, where the job dict is built): `m73 = ds.get("progress")` off
# `display_status` -- the slicer's M73 time-percent marker -- `else sd.get("progress")` off
# `virtual_sdcard`, which is the BYTE POSITION.
#
# So this one field is the 1.35%-median instrument or the 1.92% one, by TWO separate routes, and from
# outside it is the same number either way: the hub's own fallback when `display_status` carries
# nothing, and Klipper mirroring the byte position into `display_status` itself for a file with no M73.
# The ambiguity is carried in the source's `caveat` rather than resolved, because resolving it would
# mean claiming the better of two instruments without knowing which was read. Naming it is the honest
# answer AND the observability gap worth exposing: an assistant that cannot say which source it used
# cannot be audited by the customer.
PROGRESS_SOURCE = "slicer_time_percent"
from .tools import ChatTool, ChatToolContext, ChatToolResult

# ---- what always needs the customer's own yes, whatever anyone says -------------------------------------
# NOT a ban: nothing is banned, dangerous things are protected. The model may PROPOSE any of these; none runs from the
# conversation. Actions whose cheapest failure is a lost print: `stop` cancels; `calibrate` moves the head;
# `exclude_object` is "cannot be undone for this print".
ALWAYS_CONFIRM_ACTIONS = {"stop", "calibrate", "exclude_object", "home", "jog", "extrude"}
# STARTING A PRINT IS NOT BANNED. It is STEERED: `printer_command` never sends it, whatever its spelling, and routes it
# to `start_tool.propose_start`, which sends nothing and offers the customer the app's own start screen. These are the
# actions that route.
STEERED_ACTIONS = {"start"}
# Command words that always need the customer's yes inside a raw G-code line. The first three are the executor's own
# always-confirm words; the rest each end or wreck a running print (`M0`/`M1` wait forever, `M81` cuts power, `M30`
# deletes a file, `M502` resets the EEPROM, `SAVE_CONFIG` rewrites the printer's own config file and restarts it).
ALWAYS_CONFIRM_WORDS = {"FIRMWARE_RESTART", "RESTART", "M112", "CANCEL_PRINT", "CANCEL_PRINT_CONFIRMED",
                        "M0", "M1", "M81", "M30", "M502", "SAVE_CONFIG", "M999"}
# What each one DOES, in the customer's words: the card must say so plainly (it is what they are agreeing to).
ACTION_RISK = {
    "stop": ("Cancel the print", "The print is cancelled and thrown away. A cancelled print cannot be resumed."),
    "calibrate": ("Run a calibration", "The print head moves on its own, and a calibration during a print can ruin it."),
    "exclude_object": ("Skip objects in this print", "Skipping an object cannot be undone for this print, and "
                                                      "picking the wrong one throws away good work."),
    "home": ("Home the axes", "The print head and bed move to their end stops. Mid-print that ruins the print."),
    "jog": ("Move an axis", "The print head or bed moves by hand. Mid-print that can crash into the part."),
    "extrude": ("Push or pull filament", "Filament is pushed or pulled through the nozzle. Mid-print that "
                                         "spoils the part."),
}
WORD_RISK = {
    "FIRMWARE_RESTART": ("Restart the printer's firmware", "Any print in progress stops, and the printer "
                                                           "reconnects from scratch."),
    "RESTART": ("Restart the printer's software", "Any print in progress stops while the software restarts."),
    "M112": ("Emergency stop", "The printer halts everything at once and needs a firmware restart before it "
                               "works again. Any print in progress is lost."),
    "CANCEL_PRINT": ("Cancel the print", "The print is cancelled and thrown away. A cancelled print cannot be "
                                         "resumed."),
    "CANCEL_PRINT_CONFIRMED": ("Cancel the print", "The print is cancelled and thrown away. A cancelled print "
                                                   "cannot be resumed."),
    "M0": ("Stop and wait", "The printer stops and waits for someone at the machine. A print in progress "
                            "stalls."),
    "M1": ("Stop and wait", "The printer stops and waits for someone at the machine. A print in progress "
                            "stalls."),
    "M81": ("Power the printer off", "The power supply is switched off. Any print in progress is lost."),
    "M30": ("Delete a file from the printer", "The file is deleted from the printer's own storage and cannot "
                                              "be brought back from here."),
    "M502": ("Reset the printer's settings", "Stored settings go back to factory values, which can change how "
                                             "the printer behaves."),
    "SAVE_CONFIG": ("Save the printer's configuration", "The printer rewrites its own config file and "
                                                        "restarts. The printer refuses this during a print."),
    "M999": ("Reset after an emergency stop", "The printer restarts from an emergency halt."),
}
# Print-start forms are never SENT from a conversation, but they are not a dead end: they are steered to
# `propose_print_start`. They live in `start_forms.py`, derived from the drivers, NOT in FORBIDDEN_WORDS: that set
# is pinned literal-for-literal by the tests and these are matched by family (prefix / fragment), which a set of
# whole words cannot express.
START_NOTE = ("{word} would start a print straight from a conversation, which PrinterPilot never does: a print "
              "is started from its own start screen, where the customer sees the file, the printer and the "
              "colours and presses Start. Nothing was sent. Use propose_print_start with the printer and the "
              "file name, and tell the customer in plain words that a card will open that screen.")
HEATER_NOTE = ("I will not do that from a conversation: it puts the running print down. Say so plainly and "
               "offer something else, such as a lower but still hot target.")

# A heater target of zero mid-print puts the print down. The executor would card it; this refuses it, because
# "the customer approved the card" is not a good enough reason to turn a hotend off under a live print.
MIN_LIVE_TARGET_C = 150

ACTIVE = ("printing", "paused")

SAMPLE_GAP_S = 10.0          # the printer timed out twice under concurrent readers; one read per 10 s
MIN_WINDOW_S = 120.0         # a 2-minute sample said 06:06 and a 4-minute one said 08:10 (ledger W)
MAX_WINDOW_S = 900.0
# The arithmetic floor, separate from the policy floor above. A window under this is division by nearly
# zero; `MIN_WINDOW_S` is the judgement about what is worth REPORTING. A constant rather than a literal so
# a test can shrink it without also shrinking the judgement it is not testing.
MIN_RATE_WINDOW_S = 1.0
MAX_FILE_SCAN_BYTES = 4 * 1024 * 1024
# The model supplies the search pattern, so a pathological one would run its backtracking on the event
# loop and stall the whole hub. Two cheap bounds: a short pattern, and the scan itself runs off the loop
# in a worker thread (see `_scan`). Not evasion-proof and not meant to be -- it keeps an ORDINARY clumsy
# pattern from taking the hub's status updates and cameras down with it.
MAX_PATTERN = 200
MAX_MATCHES = 40
MAX_TEXT_BYTES = 200_000
HISTORY_LIMIT = 20

# The handful of `configfile.settings` keys that decide whether a printer can go faster. Named here so the
# primer can carry them without the model having to ask, and so the list is reviewable.
LIMIT_KEYS = ("max_velocity", "max_accel", "max_z_velocity", "square_corner_velocity",
              "minimum_cruise_ratio", "max_accel_to_decel")


def _num(v: Any) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f == f and abs(f) != float("inf") else None


async def _driver(ctx: ChatToolContext, pid: Any) -> tuple[Any, ChatToolResult | None]:
    if not isinstance(pid, str) or not pid:
        return None, ChatToolResult(False, "printer_id is required. Call list_printers to see the ids.")
    d = ctx.printers.get_driver(pid)
    if d is None:
        known = ", ".join(sorted(ctx.printers.entries)) or "none"
        return None, ChatToolResult(False, f"There is no connected printer called {pid!r}. "
                                           f"The printers the hub can see are: {known}.")
    return d, None


def _driver_said_no(pid: str, e: DriverError) -> ChatToolResult:
    """A driver failure, in words the model can act on -- and it matters WHICH failure.

    "This printer cannot do that" and "I could not reach this printer" lead to different next moves and
    different honest sentences to the customer. Collapsing them into one message was the first version and
    it would have had the model telling someone their printer was offline when it was simply a Bambu.
    """
    reason = getattr(e, "reason", None) or type(e).__name__
    if isinstance(e, Unsupported):
        return ChatToolResult(False, f"{pid} does not offer that: {reason}. It is a limit of this printer, "
                                     f"not a fault and not a refusal by PrinterPilot. Find the answer "
                                     f"another way or say it cannot be known on this machine.")
    if isinstance(e, BadArgs):
        return ChatToolResult(False, f"{pid} rejected that request: {reason}. "
                                     f"{getattr(e, 'fix', '') or 'Try different arguments.'}")
    if isinstance(e, PrinterOffline):
        return ChatToolResult(False, f"{pid} is not reachable right now: {reason}. Do not guess what it is "
                                     f"doing; say you could not read it.")
    return ChatToolResult(False, f"Reading {pid} failed: {reason}. Do not guess the answer; say you could "
                                 f"not read it.")


# ---- reads ----------------------------------------------------------------------------------------------
async def _list_printers(ctx: ChatToolContext, args: dict) -> ChatToolResult:
    rows = await ctx.printers.printers()
    thin = [{"id": p.get("id"), "name": p.get("name"), "brand": p.get("brand"), "model": p.get("model"),
             "state": p.get("state"), "job": (p.get("job") or {}).get("file"),
             "progress_pct": (p.get("job") or {}).get("progress")} for p in rows]
    return ChatToolResult(True, f"{len(thin)} printer(s).", {"printers": thin})


def _pct(fraction: Any) -> float | None:
    """The contract carries `job.progress` and `speed_factor` as FRACTIONS (0-1 and 1.0 = 100%). Converted
    once, here, with the unit in the key name -- a bare `progress` has been read as a percentage before."""
    f = _num(fraction)
    return None if f is None else round(f * 100.0, 3)


def _state_facts(p: dict[str, Any]) -> dict[str, Any]:
    job = p.get("job") or {}
    out = {"state": p.get("state"), "online": p.get("online"), "file": job.get("file"),
           "progress_pct": _pct(job.get("progress")),
           # WHERE THAT PERCENTAGE CAME FROM, and how wrong it gets. A number without its instrument
           # cannot be audited: see the SOURCES comment in facts.py and the 229-instant measurement.
           "progress_source": SOURCES[PROGRESS_SOURCE].about,
           "progress_typical_error_pct": SOURCES[PROGRESS_SOURCE].median_error_pct,
           "progress_source_caveat": SOURCES[PROGRESS_SOURCE].caveat,
           "layer": job.get("layer"), "total_layers": job.get("total_layers"),
           "started_at": job.get("started_at"), "eta_at": job.get("eta_at"),
           "eta_confidence": job.get("eta_confidence"),
           "speed_factor_pct": _pct(p.get("speed_factor")),
           "live_velocity_mm_s": p.get("live_velocity"),
           "temps": p.get("temps"), "fans": p.get("fans"), "alerts": p.get("alerts"),
           "capabilities": p.get("capabilities")}
    # The driver's OWN account of how it built its finish time, when it gives one (Moonraker does,
    # conditionally; Bambu does not). Passed through rather than summarised: it is the only thing that
    # says which inputs the hub's own ETA rests on, and absent is better than invented.
    for k in ("eta_basis", "eta_sources"):
        if job.get(k) is not None:
            out[k] = job[k]
    return out


async def _read_printer_state(ctx: ChatToolContext, args: dict) -> ChatToolResult:
    pid = args.get("printer_id")
    d, err = await _driver(ctx, pid)
    if err is not None:
        return err
    try:
        p = await d.status()
    except DriverError as e:
        return _driver_said_no(str(pid), e)
    facts = _state_facts(p)
    obs = []
    if ctx.observe is not None:
        obs.append(ctx.observe(f"{pid} status", facts, "read once from the printer just now"))
    return ChatToolResult(True, f"{pid} is {facts['state']}.", {"status": facts}, obs)


async def _measure_progress(ctx: ChatToolContext, args: dict) -> ChatToolResult:
    """Watch for a stated window and report the ACHIEVED rate. The answer to "measuring beat multiplying"."""
    pid = args.get("printer_id")
    d, err = await _driver(ctx, pid)
    if err is not None:
        return err
    want = _num(args.get("seconds")) or MIN_WINDOW_S
    if want < MIN_WINDOW_S:
        return ChatToolResult(False, f"A window shorter than {MIN_WINDOW_S:.0f} seconds is not worth "
                                     f"reporting: on a real print a 2-minute sample and a 4-minute sample "
                                     f"gave finish times two hours apart. Ask for at least "
                                     f"{MIN_WINDOW_S:.0f}.")
    want = min(want, MAX_WINDOW_S)
    samples: list[dict[str, Any]] = []
    started = time.monotonic()
    while True:
        try:
            p = await d.status()
        except DriverError as e:
            if samples:
                break
            return _driver_said_no(str(pid), e)
        job = p.get("job") or {}
        samples.append({"t": round(time.monotonic() - started, 1), "progress_pct": _pct(job.get("progress")),
                        "layer": job.get("layer"), "state": p.get("state")})
        if p.get("state") not in ACTIVE:
            return ChatToolResult(False, f"{pid} is {p.get('state')}, not printing, so there is no rate to "
                                         f"measure.")
        if time.monotonic() - started >= want:
            break
        await asyncio.sleep(min(SAMPLE_GAP_S, max(1.0, want - (time.monotonic() - started))))
    window = samples[-1]["t"] - samples[0]["t"]
    a, b = samples[0]["progress_pct"], samples[-1]["progress_pct"]
    # THE WINDOW ACTUALLY ACHIEVED HAS TO CLEAR THE BAR TOO, not just the window asked for. The loop
    # `break`s out on a driver error mid-window, so a request for 240 s could come back having watched
    # 12 s -- and it would report a rate, stamped with that 12 s, which `ground` would then accept as
    # backing a finish time. A reviewer found it. Refusing is right: the caller asked for a measurement
    # and there is not one, and a short sample of this exact print is what produced six wrong ETAs.
    if window + 1.0 < min(want, MIN_WINDOW_S):
        return ChatToolResult(False, f"I only managed to watch {pid} for {window:.0f} s before it "
                                     f"stopped answering, which is too short to turn into a rate. Say "
                                     f"you could not measure it; do not quote a figure from that.")
    if a is None or b is None or window < MIN_RATE_WINDOW_S:
        return ChatToolResult(False, f"{pid} did not report progress over that window, so I cannot work out "
                                     f"a rate. Do not estimate one from the slicer's figure and call it "
                                     f"measured.")
    rate = (b - a) / (window / 3600.0)
    remaining_h = (100.0 - b) / rate if rate > 0 else None
    data = {"window_s": round(window, 1), "samples": len(samples), "from_pct": a, "to_pct": b,
            "achieved_pct_per_hour": round(rate, 3),
            "hours_left_at_this_rate": None if remaining_h is None else round(remaining_h, 2),
            "caveat": "This is the rate over the window just watched. It is not a promise about the rest "
                      "of the print, which can slow down or speed up.",
            # THE RATE IS WATCHED HERE, but it is watched THROUGH an instrument, and the instrument's
            # own error is the floor under this figure. Both are stated so neither can be quoted alone.
            "read_through": SOURCES[PROGRESS_SOURCE].about,
            "read_through_typical_error_pct": SOURCES[PROGRESS_SOURCE].median_error_pct,
            "read_through_caveat": SOURCES[PROGRESS_SOURCE].caveat}
    obs = []
    if ctx.observe is not None:
        obs.append(ctx.observe(f"{pid} achieved progress rate", round(rate, 3),
                               f"watched for {window:.0f} s across {len(samples)} reads, through "
                               f"{SOURCES[PROGRESS_SOURCE].about}", window_s=window,
                               source="measured_here"))
    msg = (f"Over {window:.0f} s, {pid} went from {a:.2f}% to {b:.2f}%: {rate:.2f} %/h."
           + (f" At that rate about {remaining_h:.1f} h are left." if remaining_h is not None else ""))
    return ChatToolResult(True, msg, data, obs)


async def _read_machine_limits(ctx: ChatToolContext, args: dict) -> ChatToolResult:
    """The ceilings the hub can get from the Driver PROTOCOL: travel and temperature.

    Deliberately NOT max_velocity / max_accel / square_corner_velocity. Those live in the printer's own
    config and only one of the two drivers can produce them, so a tool promising them would be answering
    for a Bambu out of thin air. The model is told, in the primer and in this tool's own refusal note,
    which file to read for them instead -- which is also the honest route, because ledger W's sixth
    finding is that a velocity limit read from LIVE state is a sample of a sawtooth, not a setting.
    """
    pid = args.get("printer_id")
    d, err = await _driver(ctx, pid)
    if err is not None:
        return err
    out: dict[str, Any] = {}
    missing: list[str] = []
    for name, call in (("travel", d.travel_limits), ("temperature", d.temperature_limits)):
        try:
            out[name] = await call()
        except DriverError as e:
            missing.append(f"{name} ({getattr(e, 'reason', None) or type(e).__name__})")
        except Exception:
            missing.append(name)
    if not out:
        return ChatToolResult(False, f"{pid} does not report its travel or temperature limits. Read its "
                                     f"configuration file instead, and say that is where the figure came "
                                     f"from.")
    out["not_here"] = ("Speed and acceleration ceilings (" + ", ".join(LIMIT_KEYS) + ") are NOT in this "
                       "answer. Read them from the printer's configuration with read_config_file. A value "
                       "for them read from live status is a sample of something the slicer keeps changing, "
                       "not a setting.")
    if missing:
        out["could_not_read"] = missing
    obs = []
    if ctx.observe is not None:
        obs.append(ctx.observe(f"{pid} machine limits", {k: v for k, v in out.items() if k in
                                                         ("travel", "temperature")},
                               "read from the printer's own configuration"))
    return ChatToolResult(True, f"{pid}'s reported limits.", {"limits": out}, obs)


# ---- budgets: the quantities a claim cannot exceed ------------------------------------------------------
FILE_REMAINING = "file_remaining_pct"


async def measure_budgets(ctx: ChatToolContext, pid: str) -> dict[str, Budget]:
    """What the hub can honestly say is LEFT, as quantities nothing may spend more of than exists.

    ONE ROW TODAY, and it is the one that settled the argument: how much of the running file is left.
    Twenty-nine layers at 1.8% of the file each needs 52%, and only 25% remained, so every layer-based
    finish time that night was impossible rather than merely optimistic.

    DELIBERATELY NOT INVENTED HERE: filament left (`FilamentService` is not wired into this context) and
    the machine's velocity ceiling (not on the Driver protocol, and a live read of it is a sample of a
    sawtooth -- see `_read_machine_limits`). `Budget` is general and `ground` takes a dict, so either can
    be added as one row by whoever wires the service, with no change to the checking.
    """
    d = ctx.printers.get_driver(pid)
    if d is None:
        return {}
    try:
        p = await d.status()
    except DriverError:
        return {}                     # no budget is better than a guessed one: `exceeds` then refutes nothing
    if p.get("state") not in ACTIVE:
        return {}
    pct = _pct((p.get("job") or {}).get("progress"))
    if pct is None:
        return {}
    return {FILE_REMAINING: Budget(FILE_REMAINING, max(0.0, 100.0 - pct), "% of the file",
                                   f"{pid} reported {pct:g}% done, read just now", time.time())}


async def _test_against_a_budget(ctx: ChatToolContext, args: dict) -> ChatToolResult:
    """Ask the HUB to do the arithmetic that can refute an answer before it is given.

    The model states what its answer would have to spend; the hub compares that against what it measured
    and says plainly whether it is possible. This is the cheap, decisive check: it needs no judgement
    about which source to trust, which is exactly why it beat four rounds of better judgement.
    """
    pid, budget = args.get("printer_id"), args.get("budget")
    _, err = await _driver(ctx, pid)
    if err is not None:
        return err
    per = _num(args.get("per_unit"))
    units = _num(args.get("units"))
    if per is None or units is None or units < 0:
        return ChatToolResult(False, "Send per_unit (what one of them costs) and units (how many there "
                                     "are) as numbers, e.g. per_unit 1.8 and units 29.")
    budgets = await measure_budgets(ctx, str(pid))
    if not budgets:
        return ChatToolResult(False, f"I cannot measure what is left on {pid} right now, so I cannot test "
                                     f"your figure against it. Say the answer is untested rather than "
                                     f"implying it was checked.")
    if budget not in budgets:
        return ChatToolResult(False, f"I do not hold a budget called {str(budget)[:60]!r}. "
                                     f"I hold: {', '.join(sorted(budgets))}.")
    b = budgets[budget]
    needed = per * units
    broke = exceeds({"budget": budget, "amount": needed}, budgets)
    obs = []
    if ctx.observe is not None:
        obs.append(ctx.observe(f"{b.name} left on {pid}", round(b.remaining, 3), b.how))
    data = {"budget": b.to_dict(), "needed": round(needed, 3), "possible": broke is None,
            "working": f"{units:g} x {per:g} = {needed:g} {b.unit}; {b.remaining:g} {b.unit} remain"}
    if broke:
        return ChatToolResult(False, broke + " Do not give that answer. Find the unit that fits the "
                                             "budget, or say the unit you were using does not work here.",
                              data, obs)
    return ChatToolResult(True, f"That fits: it needs {needed:g} of the {b.remaining:g} {b.unit} left. "
                                f"Fitting is not the same as being right -- it only means it is not "
                                f"impossible.", data, obs)


async def _list_config_files(ctx: ChatToolContext, args: dict) -> ChatToolResult:
    d, err = await _driver(ctx, args.get("printer_id"))
    if err is not None:
        return err
    try:
        files = await d.config_files()
    except DriverError as e:
        return _driver_said_no(str(args.get("printer_id")), e)
    return ChatToolResult(True, f"{len(files)} configuration file(s).", {"files": files})


async def _read_config_file(ctx: ChatToolContext, args: dict) -> ChatToolResult:
    pid, path = args.get("printer_id"), args.get("path")
    d, err = await _driver(ctx, pid)
    if err is not None:
        return err
    if not isinstance(path, str) or not path:
        return ChatToolResult(False, "path is required. Call list_config_files first.")
    try:
        out = await d.read_config_file(path, False)
    except RedactionError:
        return ChatToolResult(False, f"{path} could not be checked for passwords, so none of it was read. "
                                     f"Say that rather than guessing what is in it.")
    except DriverError as e:
        return _driver_said_no(str(pid), e)
    note = describe_hidden(out.get("hidden") or [])
    obs = []
    if ctx.observe is not None:
        obs.append(ctx.observe(f"{pid} {path}", f"{len(out.get('text') or '')} characters read",
                               "read from the printer's own configuration"))
    return ChatToolResult(True, f"Read {path}." + (f" {note}" if note else ""), {"config": out}, obs)


async def _read_macros(ctx: ChatToolContext, args: dict) -> ChatToolResult:
    pid = args.get("printer_id")
    d, err = await _driver(ctx, pid)
    if err is not None:
        return err
    try:
        out = await d.macros(False)
    except RedactionError:
        return ChatToolResult(False, f"{pid}'s macros could not be checked for passwords, so none were "
                                     f"read. Say that rather than guessing what they do.")
    except DriverError as e:
        return _driver_said_no(str(pid), e)
    return ChatToolResult(True, f"{out.get('count', 0)} macro(s).", {"macros": out})


def job_file_dir(pid: str) -> Path:
    """One directory per printer, under the hub's own data directory."""
    from .. import paths
    safe = re.sub(r"[^a-z0-9_-]", "_", pid.lower())[:64] or "unknown"
    return paths.data_dir() / "chat" / "jobfiles" / safe


def _sweep(keep: Path) -> None:
    """Leave exactly one file in the directory. Best effort: failing to tidy must not fail the read."""
    try:
        for other in keep.parent.iterdir():
            if other != keep and other.is_file():
                other.unlink()
    except OSError:
        pass


async def _job_file(ctx: ChatToolContext, d: Any, pid: str) -> tuple[Path | None, ChatToolResult | None]:
    """The G-code the printer is printing now, kept as ONE file per printer and reused across turns.

    THE FIRST VERSION LEAKED, AND ITS DOCSTRING SAID OTHERWISE. It downloaded into a fresh
    `tempfile.mkdtemp()` recorded on `ctx.cache` -- but `ctx` is rebuilt for every TURN, so "downloaded
    once per conversation" was false: a ten-turn conversation about a 2 GB plate meant ten downloads and
    20 GB left in `/tmp`, deleted by nobody. This Mac has been filled to zero bytes by scratch files
    before, and a comment claiming a cache that does not exist is the cheapest possible way to be wrong.

    So the file now lives at `<data>/chat/jobfiles/<printer>/<name>` and is reused when the printer is
    still printing the same file. The bound is ONE file per printer, enforced by `_sweep` after every
    successful fetch, which also clears the previous print's file the first time the next one is read.
    """
    key = f"jobfile:{pid}"
    hit = ctx.cache.get(key)
    if isinstance(hit, Path) and hit.is_file():
        return hit, None
    if isinstance(hit, str):                 # a previous failure, remembered so it is not retried per step
        return None, ChatToolResult(False, hit)

    # WHICH file, so a cached one can be recognised without downloading it again.
    try:
        wanted = str(((await d.status()).get("job") or {}).get("file") or "")
    except DriverError as e:
        return None, _driver_said_no(pid, e)
    if wanted:
        cached = job_file_dir(pid) / Path(wanted).name
        if cached.is_file():
            ctx.cache[key] = cached
            return cached, None

    try:
        p = await d.fetch_job_file(job_file_dir(pid))
    except Unsupported as e:
        # Remembered, like the other failure below: this printer will not start supporting it mid-
        # conversation, and without the memo every search in the turn re-spawns the download attempt.
        res = _driver_said_no(pid, e)
        ctx.cache[key] = res.message
        return None, res
    except DriverError as e:
        return None, _driver_said_no(pid, e)      # transient: the next step may genuinely succeed
    if p is None or not Path(p).is_file():
        msg = (f"{pid} would not give me the file it is printing, so I cannot look inside it. Anything I "
               f"said about what the slicer put in that file would be a guess.")
        ctx.cache[key] = msg
        return None, ChatToolResult(False, msg)
    _sweep(Path(p))
    ctx.cache[key] = Path(p)
    return Path(p), None


def _windows(size: int, cap: int) -> list[tuple[int, int]]:
    """Head, middle and tail rather than the first N bytes: a start-up block is not representative, and the
    sixth and seventh findings in ledger W both came out of a sample from the MIDDLE."""
    if size <= cap:
        return [(0, size)]
    each = cap // 3
    return [(0, each), (max(0, size // 2 - each // 2), each), (max(0, size - each), each)]


def _scan(path: Path, rx: Any, spans: list[tuple[int, int]]
          ) -> tuple[int, list[str], int, list[int]]:
    """The file read and the matching, as one blocking function so it can be handed to a thread."""
    hits, lines, scanned, offsets = 0, [], 0, []
    with path.open("rb") as fh:
        for start, length in spans:
            fh.seek(start)
            chunk = fh.read(length)
            scanned += len(chunk)
            for m in rx.finditer(chunk.decode("utf-8", "replace")):
                hits += 1
                if len(lines) < MAX_MATCHES:
                    ls = chunk.rfind(b"\n", 0, m.start()) + 1
                    le = chunk.find(b"\n", m.start())
                    lines.append(chunk[ls:le if le >= 0 else len(chunk)].decode("utf-8", "replace")[:200])
                offsets.append(start + m.start())
    return hits, lines, scanned, offsets


async def _search_running_file(ctx: ChatToolContext, args: dict) -> ChatToolResult:
    """Grep the running G-code. Ledger W, findings 6 and 7: nothing short of reading the file tells you
    whether a setting the slicer re-asserts can be changed mid-print, or whether stopping early yields
    anything at all."""
    pid, pattern = args.get("printer_id"), args.get("pattern")
    d, err = await _driver(ctx, pid)
    if err is not None:
        return err
    if not isinstance(pattern, str) or not pattern.strip():
        return ChatToolResult(False, "pattern is required: a plain word or a regular expression, e.g. "
                                     "SET_VELOCITY_LIMIT or ^M204 or print_sequence.")
    if len(pattern) > MAX_PATTERN:
        return ChatToolResult(False, f"That pattern is longer than {MAX_PATTERN} characters. Search for "
                                     f"the command name on its own.")
    try:
        # re.M, and it is not cosmetic: this tool's own description tells the model to try `^M204`, and
        # without MULTILINE `^` matches only the very start of a sampled chunk. A reviewer measured it --
        # `^M204` on a file containing two `M204` lines returned ZERO matches, and this tool reads zero
        # matches out loud as "the file never sets it, so a change to it persists". That is a confidently
        # wrong answer to the exact question the tool exists to answer.
        rx = re.compile(pattern, re.I | re.M)
    except re.error as e:
        return ChatToolResult(False, f"That is not a valid pattern ({e}). Try a plain word instead.")
    path, err = await _job_file(ctx, d, str(pid))
    if err is not None:
        return err
    assert path is not None
    size = path.stat().st_size
    spans = _windows(size, MAX_FILE_SCAN_BYTES)
    # OFF THE EVENT LOOP. The pattern came from the model and the read is up to 4 MB, so running both
    # here would block the hub's status polling and camera streams for as long as they take.
    hits, lines, scanned, offsets = await asyncio.to_thread(_scan, path, rx, spans)
    gaps = sorted(b - a for a, b in zip(offsets, offsets[1:]) if b > a)
    median_gap = gaps[len(gaps) // 2] if gaps else None
    whole = scanned >= size
    data = {"pattern": pattern, "file_bytes": size, "scanned_bytes": scanned, "whole_file": whole,
            "windows": "the whole file" if whole else "head, middle and tail",
            "matches_in_scanned": hits, "median_bytes_between_matches": median_gap,
            "examples": lines,
            # HONEST ABOUT THE SAMPLE. The earlier wording said zero matches "means the file never sets
            # it", which is only true when the whole file was read -- on a 100 MB plate this reads 4 MB,
            # and a reviewer was right that stating it that way overclaims. The two sentences now differ.
            "reading": ("A command that appears often is re-asserted by the slicer, so changing it "
                        "mid-print does not persist." +
                        (" Zero matches here means the file never sets it, so a change to it does "
                         "persist for the rest of the print." if whole else
                         f" Zero matches means it was absent from the {scanned} bytes sampled out of "
                         f"{size}, which is strong but is NOT proof the whole file never sets it. Say "
                         f"which of the two you have."))}
    obs = []
    if ctx.observe is not None:
        obs.append(ctx.observe(f"occurrences of {pattern!r} in {pid}'s running file", hits,
                               f"searched {scanned} of {size} bytes ({data['windows']})"))
    return ChatToolResult(True, f"{hits} match(es) for {pattern!r} in {scanned} of {size} bytes.", data, obs)


_LAYER_RE = re.compile(rb"^(?:;\s*(?:LAYER_CHANGE|CHANGE_LAYER|LAYER:)|;LAYER\b|SET_PRINT_STATS_INFO[^\n]*"
                       rb"CURRENT_LAYER)", re.I | re.M)
# Every object the file mentions, including the header's EXCLUDE_OBJECT_DEFINE block.
_OBJECT_RE = re.compile(rb"(?:EXCLUDE_OBJECT_START\s+NAME=|;\s*printing object\s+|"
                        rb"EXCLUDE_OBJECT_DEFINE\s+NAME=)([^\s\n]+)", re.I)
# Objects actually VISITED, which is a different question and the one that decides this. `DEFINE` is
# excluded deliberately: it lists every object once, in the header, so counting it per layer would say
# a by-object plate visits forty parts on its first layer.
_VISIT_RE = re.compile(rb"(?:EXCLUDE_OBJECT_START\s+NAME=|;\s*printing object\s+)([^\s\n]+)", re.I)
# More than one object on a typical layer means the slicer interleaves them. 1.5 rather than 1 so a
# by-object file whose layers occasionally straddle a part change is not misread.
BY_LAYER_RATIO = 1.5


async def _check_stop_early(ctx: ChatToolContext, args: dict) -> ChatToolResult:
    """Would stopping now leave any FINISHED parts? One measurement, from the running file.

    LEDGER W, THE SEVENTH FINDING, and the reason this is a tool rather than something the model is trusted to work
    out: "stop and keep what is done" is the first thing anyone reaches for against a deadline, it is right about
    half the time, and the half where it is wrong destroys the whole plate. A 2 MB window of the user's plate held 5
    layer changes and 41 distinct objects -- every layer visits every part, so at 72% all forty were 72% tall and
    NONE was finished. Sliced by object the answer reverses completely. Measured from the file (objects per layer
    change), never from a profile setting, because the profile may not be what was actually sliced.
    """
    pid = args.get("printer_id")
    d, err = await _driver(ctx, pid)
    if err is not None:
        return err
    path, err = await _job_file(ctx, d, str(pid))
    if err is not None:
        return err
    assert path is not None
    size = path.stat().st_size
    layers, objects, scanned, per_layer_counts = 0, set(), 0, []
    with path.open("rb") as fh:
        for start, length in _windows(size, MAX_FILE_SCAN_BYTES):
            fh.seek(start)
            chunk = fh.read(length)
            scanned += len(chunk)
            marks = [m.start() for m in _LAYER_RE.finditer(chunk)]
            layers += len(marks)
            objects.update(m[:120] for m in _OBJECT_RE.findall(chunk) if not is_tower(m))
            # HOW MANY OBJECTS DOES ONE LAYER VISIT. Counted BETWEEN consecutive layer changes, which is
            # the only form of this that is independent of how much file was sampled. The first version
            # divided total distinct objects by total layer changes, and a reviewer's probe killed it:
            # four objects visited on every one of two hundred layers gives 4/200 = 0.02, which read as
            # "sliced by object, stopping leaves finished parts" -- the permissive answer, on the plate
            # where it destroys everything. It only ever answered correctly when the sample happened to
            # hold few layers, which the original fixture (five layers) did.
            for a, b in zip(marks, marks[1:]):
                per_layer_counts.append(len({m[:120] for m in _VISIT_RE.findall(chunk[a:b]) if not is_tower(m)}))
    if not layers and not objects:
        return ChatToolResult(False, f"I could not find either layer changes or object names in "
                                     f"{scanned} bytes of {pid}'s file, so I cannot tell whether stopping "
                                     f"early would leave anything finished. Say that you do not know. Do "
                                     f"not offer to stop the print on the assumption that it would.")
    visited = sorted(c for c in per_layer_counts if c)
    per_layer = (visited[len(visited) // 2]) if visited else None       # the MEDIAN layer, not the mean
    by_layer = bool(per_layer is not None and per_layer > BY_LAYER_RATIO)
    # UNKNOWN IS A REAL ANSWER AND IS CHECKED FIRST. With no per-layer evidence there is nothing to
    # judge, and the permissive answer is the one that throws the plate away, so it is never the default.
    if per_layer is None:
        verdict = ("I found layer changes but could not see which objects each layer visits, so I cannot "
                   "tell which way this was sliced. Say so rather than choosing the permissive answer, "
                   "and do not offer to stop the print.")
    elif by_layer:
        verdict = (f"Sliced BY LAYER: a typical layer visits {per_layer} objects. Every layer visits every "
                   f"object, so each part is only as tall as the progress figure and NONE of them is "
                   f"finished. Stopping now yields zero usable parts, not a share of them.")
    else:
        verdict = ("Sliced BY OBJECT: a typical layer visits one object. Parts are finished one at a "
                   "time, so the ones printed so far are complete and stopping now does leave a real, "
                   "countable subset.")
    data = {"scanned_bytes": scanned, "file_bytes": size, "whole_file": scanned >= size,
            "layer_changes_seen": layers, "distinct_objects_seen": len(objects),
            "layers_measured": len(visited), "objects_on_a_typical_layer": per_layer,
            "sliced_by_layer": by_layer if per_layer is not None else None, "verdict": verdict}
    obs = []
    if ctx.observe is not None:
        obs.append(ctx.observe(f"objects visited by a typical layer in {pid}'s running file", per_layer,
                               f"median over {len(visited)} layers, from {scanned} of {size} bytes"))
    return ChatToolResult(per_layer is not None, verdict, data, obs)


async def _read_print_history(ctx: ChatToolContext, args: dict) -> ChatToolResult:
    if ctx.ledger is None:
        return ChatToolResult(False, "This hub has no print history store.")
    pid = args.get("printer_id") if isinstance(args.get("printer_id"), str) else None
    rows = ctx.ledger.attempts(pid, limit=HISTORY_LIMIT)
    thin = [{"attempt_id": a.get("attempt_id"), "printer_id": a.get("printer_id"),
             "started_at": a.get("started_at"), "outcome": a.get("outcome"),
             "failure_class": a.get("failure_class"), "failed_at_layer": a.get("failed_at_layer"),
             "usable_objects": a.get("usable_objects"), "attempted_objects": a.get("attempted_objects"),
             "model": a.get("model"), "interventions": a.get("interventions")} for a in rows]
    return ChatToolResult(True, f"{len(thin)} recorded print attempt(s).", {"attempts": thin})


async def _list_files(ctx: ChatToolContext, args: dict) -> ChatToolResult:
    if ctx.files is None:
        return ChatToolResult(False, "This hub cannot browse the Mac's folders.")
    where = args.get("path")
    try:
        if not isinstance(where, str) or not where:
            return ChatToolResult(True, "The places on this Mac.", {"places": ctx.files.places()})
        return ChatToolResult(True, f"Listed {where}.", {"listing": ctx.files.list_dir(where)})
    except Exception as e:
        return ChatToolResult(False, f"I could not list that: {getattr(e, 'reason', None) or e}. "
                                     f"Call list_files with no path to see where I may look.")


async def _read_text_file(ctx: ChatToolContext, args: dict) -> ChatToolResult:
    if ctx.files is None:
        return ChatToolResult(False, "This hub cannot read the Mac's files.")
    raw = args.get("path")
    try:
        real = ctx.files.resolve(raw)
    except Exception as e:
        return ChatToolResult(False, f"I may not read that: {getattr(e, 'reason', None) or e}.")
    p = Path(real)
    if not p.is_file():
        return ChatToolResult(False, f"There is no file at {raw!r}.")
    try:
        data = p.open("rb").read(MAX_TEXT_BYTES + 1)
    except OSError as e:
        return ChatToolResult(False, f"I could not read that file ({e.strerror or 'unreadable'}).")
    if b"\x00" in data[:4096]:
        return ChatToolResult(False, f"{p.name} is not a text file, so I cannot read it as text.")
    truncated = len(data) > MAX_TEXT_BYTES
    return ChatToolResult(True, f"Read {p.name}" + (" (first part only)." if truncated else "."),
                          {"path": str(p), "truncated": truncated,
                           "text": data[:MAX_TEXT_BYTES].decode("utf-8", "replace")})


# ---- the one write --------------------------------------------------------------------------------------
def forbidden_reason(action: Any, args: Any) -> str | None:
    """-> why this must not be SENT from a conversation at all, or None. That is only a print START, which
    is steered to the app's own start screen (see `START_NOTE`). Everything dangerous is
    `confirm_needed` below: proposable, never sent. Pure, and checked before the printer is touched."""
    act = str(action or "").strip().lower()
    if act in STEERED_ACTIONS:
        return START_NOTE.format(word=act)
    # Print-start forms (`start_forms.py`): an action NAMED like one, however it is spelled.
    hit = start_word_in(act)
    if hit:
        return START_NOTE.format(word=hit)
    a = args if isinstance(args, dict) else {}
    if act == "gcode":
        # Every word of every line, not just the first: a start is a start wherever it sits on the line.
        hit = start_word_in(str(a.get("line", "")))
        if hit:
            return START_NOTE.format(word=hit)
    return None


def confirm_needed(action: Any, args: Any) -> tuple[str, str] | None:
    """-> (what it does, its risk) in the customer's words if this action ALWAYS needs their own yes, else None.

    State-independent and pure. A gcode line is matched on the first word of each line, any case, so
    `m112`, `  restart` and `G1 X1\nM112` are all caught. When several lines qualify, every one is named."""
    act = str(action or "").strip().lower()
    if act in ALWAYS_CONFIRM_ACTIONS:
        return ACTION_RISK[act]
    a = args if isinstance(args, dict) else {}
    if act == "gcode":
        hits: list[tuple[str, str]] = []
        for line in re.split(r"[\r\n]+", str(a.get("line", ""))):
            words = line.strip().split()
            w = words[0].upper().lstrip(";") if words else ""
            if w in ALWAYS_CONFIRM_WORDS and WORD_RISK[w] not in hits:
                hits.append(WORD_RISK[w])
        if hits:
            return " and ".join(h[0] for h in hits), " ".join(h[1] for h in hits)
    return None


def unsafe_while(action: Any, args: Any, state: str | None) -> str | None:
    """-> why this must not be sent WHILE THE PRINTER IS IN THIS STATE, or None.

    Separate from `forbidden_reason` because it is a different question, and keeping them together got
    it wrong in both directions at once. Folded in, the state-independent pass had to assume the worst
    and so refused turning a heater down on an IDLE printer -- with a message about a running print,
    which was untrue as well as over-blocking, and the phone has always allowed it. Split, the
    never-send list still runs before the printer is touched and this runs after the state is read.

    `state` of None means unknown, and then the answer is the cautious one: a caller that cannot say
    what the printer is doing does not get the permissive branch.
    """
    act = str(action or "").strip().lower()
    a = args if isinstance(args, dict) else {}
    if act == "temp" and (state is None or state in ACTIVE):
        t = _num(a.get("target"))
        if t is not None and 0 <= t < MIN_LIVE_TARGET_C:
            where = f"while it is {state}" if state else "while a print may be running"
            return (f"I will not set a heater to {t:g} degrees {where}: it puts the print down. "
                    f"{HEATER_NOTE}")
    return None


_FILE_ARG = re.compile(r"""\b(?:FILENAME|FILE)\s*=\s*(?:"([^"]+)"|'([^']+)'|(\S+))""", re.I)
_M_CODE_FILE = re.compile(r"""\bM(?:23|32)\s+("[^"]+"|\S+)""", re.I)


def start_file_in(action: Any, args: Any) -> tuple[bool, str | None]:
    """-> (is_a_start, the file it names or None). A start is the `start` action, an action NAMED like a start
    form, or a gcode line with a start word anywhere on it. The file is read off the request only so the SAME
    request can be turned into a proposal; the raw line itself is never sent."""
    act = str(action or "").strip().lower()
    a = args if isinstance(args, dict) else {}
    if act in STEERED_ACTIONS:
        f = a.get("file") or a.get("filename")
        return True, f.strip() if isinstance(f, str) and f.strip() else None
    if start_word_in(act):
        return True, None
    if act == "gcode":
        raw = str(a.get("line", ""))
        if start_word_in(raw):
            m = _FILE_ARG.search(raw)
            if m:
                return True, (m.group(1) or m.group(2) or m.group(3)).strip()
            m = _M_CODE_FILE.search(raw)
            if m:
                return True, m.group(1).strip('"')
            return True, None
    return False, None


async def _printer_command(ctx: ChatToolContext, args: dict) -> ChatToolResult:
    pid, action = args.get("printer_id"), args.get("action")
    cmd_args = args.get("args") if isinstance(args.get("args"), dict) else {}
    # A START is routed, never sent: it becomes a proposal for the customer's own start screen. Checked BEFORE
    # the never-send pass, which stays the backstop for every spelling this routing cannot read a file from.
    is_start, wanted = start_file_in(action, cmd_args)
    if is_start and wanted:
        from .start_tool import propose_start          # lazy: start_tool imports this module
        res = await propose_start(ctx, pid, wanted)
        res.message = ("That would have started the print directly, which I never do from a conversation. "
                       "I offered it as a start the customer confirms instead. " + res.message)
        return res
    # Checked TWICE, before and after the state read, and both are deliberate. The first pass refuses
    # everything that is never allowed whatever the printer is doing, without touching the printer at
    # all. The second adds the one rule that depends on the state. Refusing early matters: a command on
    # the never-send list must not even cause a query to a machine that is mid-print.
    why = forbidden_reason(action, cmd_args)
    if why:
        return ChatToolResult(False, why)
    d, err = await _driver(ctx, pid)
    if err is not None:
        return err
    try:
        state = await d.current_state()          # THE HUB reads it; the model never states it
    except DriverError as e:
        return _driver_said_no(str(pid), e)
    why = unsafe_while(action, cmd_args, state)
    if why:
        return ChatToolResult(False, why)
    # ALWAYS-CONFIRM: proposed, never sent. The executor is deliberately NOT called -- it passes some of these
    # unasked (`stop` on an SV08 mid-print), so only skipping it makes "never runs without the customer" true.
    # The customer's tap runs it through the phone's own state-bound command path and the executor's token.
    risk = confirm_needed(action, cmd_args)
    if risk is not None:
        try:
            executor_mod.validate(str(action), cmd_args, getattr(ctx.executor.profiles, "universal", None))
        except BadArgs as e:
            return ChatToolResult(False, f"Not sent. {e.reason} {e.fix} Nothing reached the printer.".strip(),
                                  {"sent": False})
        card = executor_mod.describe_card(str(pid), str(action), cmd_args, state, "always_confirm")
        what, danger = risk
        proposal = {"printer_id": pid, "action": str(action), "args": cmd_args, "state": state,
                    "title": what, "what_happens": f"{what}. {card['what_happens']}",
                    "why_risky": f"{danger} {pid} is {state} right now."}
        return ChatToolResult(False, f"Not sent. {what}: this always needs the customer's own confirmation, "
                                     f"which I cannot give. Nothing reached the printer. Offer it as a choice "
                                     f"and say plainly what it does: {card['what_happens']} -- {danger}",
                              {"sent": False, "needs_confirmation": True}, proposal=proposal)
    res = await ctx.executor.execute(str(pid), {"action": str(action), "args": cmd_args,
                                                "expect_state": state})
    body = res.body or {}
    if res.status == 200:
        obs = []
        if ctx.observe is not None:
            obs.append(ctx.observe(f"{action} sent to {pid}", cmd_args,
                                   f"accepted by the printer while it was {state}"))
        return ChatToolResult(True, f"Sent. {pid} accepted {action} while {state}. Measure the effect "
                                    f"before saying it helped.", {"sent": True, "state": state}, obs)
    if res.status == 428:
        card = body.get("card") or {}
        proposal = {"printer_id": pid, "action": str(action), "args": cmd_args, "state": state,
                    "title": card.get("title", ""), "what_happens": card.get("what_happens", ""),
                    "why_risky": card.get("why_risky", "")}
        return ChatToolResult(False, f"Not sent. {pid} is {state} and this needs the customer's own "
                                     f"confirmation, which I cannot give. Nothing reached the printer. "
                                     f"Offer it as a choice and say what it would do: "
                                     f"{card.get('what_happens', action)} -- "
                                     f"{card.get('why_risky', 'it is not pre-approved mid-print')}",
                              {"sent": False, "needs_confirmation": True}, proposal=proposal)
    reason = body.get("reason") or f"the hub refused it (HTTP {res.status})"
    fix = body.get("fix") or ""
    return ChatToolResult(False, f"Not sent. {reason} {fix}".strip()
                                 + " Nothing reached the printer. Say what you cannot do and what you can.",
                          {"sent": False, "http_status": res.status})


# ---- asking the customer a question back ----------------------------------------------------------------
async def _ask_the_customer(ctx: ChatToolContext, args: dict) -> ChatToolResult:
    """Deliberately a NO-OP tool. It exists so the model has a named way to say "I need to know X", and the
    runner recognises it and ends the turn as a question rather than an answer. Doing it as a tool rather
    than only as a response field means it can be reached mid-reasoning, which is when the need appears --
    a fact that changes the plan (everything is on supports, so it can go fast) often comes up in the middle."""
    return ChatToolResult(True, "Ask it. The conversation will pause until the customer answers.")


TOOLS: tuple[ChatTool, ...] = (
    ChatTool("list_printers", "Which printers this hub can see, and what each is doing right now. Start "
                              "here if the customer did not say which printer.",
             {"type": "object", "properties": {}}, _list_printers),
    ChatTool("read_printer_state", "Read one printer's live state once: state, file, progress, layer, "
                                   "temperatures and targets, speed and flow factors, and the machine's "
                                   "own limits. Call it again after changing anything -- that is how you "
                                   "measure instead of assuming.",
             {"type": "object", "properties": {"printer_id": {"type": "string"}},
              "required": ["printer_id"]}, _read_printer_state),
    ChatTool("measure_progress", "Watch a printing printer for a number of seconds and report the rate it "
                                 "ACHIEVED, with the window stated. Use this for anything about speed or "
                                 "finish time. Never multiply a figure and call it measured. Minimum 120 "
                                 "seconds; a shorter sample has been wrong by two hours.",
             {"type": "object", "properties": {"printer_id": {"type": "string"},
                                               "seconds": {"type": "number"}},
              "required": ["printer_id"]}, _measure_progress),
    ChatTool("test_against_a_budget", "BEFORE giving any answer of the form 'N of them at X each', ask me "
                                      "to check it. I do the arithmetic against what I measured is left, "
                                      "and tell you if your answer is impossible. This settles a question "
                                      "that no amount of comparing sources can: 29 layers at 1.8% of the "
                                      "file each needs 52%, and if only 25% is left the answer is wrong "
                                      "however it was derived.",
             {"type": "object", "properties": {"printer_id": {"type": "string"},
                                               "budget": {"type": "string"},
                                               "per_unit": {"type": "number"},
                                               "units": {"type": "number"}},
              "required": ["printer_id", "budget", "per_unit", "units"]}, _test_against_a_budget),
    ChatTool("read_machine_limits", "How far and how hot this printer may go, from its own configuration. "
                                    "Does NOT include speed or acceleration ceilings -- read those from "
                                    "the configuration file itself.",
             {"type": "object", "properties": {"printer_id": {"type": "string"}},
              "required": ["printer_id"]}, _read_machine_limits),
    ChatTool("list_config_files", "The names of a printer's own configuration files.",
             {"type": "object", "properties": {"printer_id": {"type": "string"}},
              "required": ["printer_id"]}, _list_config_files),
    ChatTool("read_config_file", "Read one of the printer's configuration files. This is where the real "
                                 "limits live -- a value read from live status can be a sample of "
                                 "something the slicer keeps changing, not a setting.",
             {"type": "object", "properties": {"printer_id": {"type": "string"},
                                               "path": {"type": "string"}},
              "required": ["printer_id", "path"]}, _read_config_file),
    ChatTool("read_macros", "The printer's own macros and what each would actually send. Use it before "
                            "claiming a command exists on this machine.",
             {"type": "object", "properties": {"printer_id": {"type": "string"}},
              "required": ["printer_id"]}, _read_macros),
    ChatTool("search_running_file", "Search the G-code the printer is printing right now for a pattern, "
                                    "and get back how many times it appears and how far apart. Essential "
                                    "before offering any mid-print setting change: a setting the slicer "
                                    "re-asserts cannot be changed mid-print, and one it never mentions "
                                    "can. Also how to tell whether stopping early would yield finished "
                                    "parts -- search for layer changes and object names.",
             {"type": "object", "properties": {"printer_id": {"type": "string"},
                                               "pattern": {"type": "string"}},
              "required": ["printer_id", "pattern"]}, _search_running_file),
    ChatTool("check_stop_early", "Whether stopping the running print now would leave any FINISHED parts. "
                                 "Call this BEFORE ever offering to stop a print early: on a plate sliced "
                                 "by layer the answer is zero parts, and getting that wrong throws the "
                                 "whole plate away.",
             {"type": "object", "properties": {"printer_id": {"type": "string"}},
              "required": ["printer_id"]}, _check_stop_early),
    ChatTool("read_print_history", "What this hub has recorded about recent prints: outcome, failure "
                                   "class, layer it failed at, how many objects were usable.",
             {"type": "object", "properties": {"printer_id": {"type": "string"}}}, _read_print_history),
    ChatTool("list_files", "Browse the customer's own folders on this Mac. Call with no path for the list "
                           "of places you may look in.",
             {"type": "object", "properties": {"path": {"type": "string"}}}, _list_files),
    ChatTool("read_text_file", "Read a text file from the customer's own folders.",
             {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]},
             _read_text_file),
    ChatTool("printer_command", "Send a command to a printer. It goes through PrinterPilot's safety gate, "
                                "which may refuse it or require the customer's confirmation -- you will be "
                                "told which, in words, and nothing reaches the printer unless it passes. "
                                "Mid-print the gate pre-approves very little: speed, flow, fans, lights, "
                                "pause and resume. Do not state the printer's state; the hub reads it. "
                                "To START a print use propose_print_start, not this: a start sent here is "
                                "turned into that proposal and nothing is sent.",
             {"type": "object", "properties": {"printer_id": {"type": "string"},
                                               "action": {"type": "string"},
                                               "args": {"type": "object"}},
              "required": ["printer_id", "action", "args"]}, _printer_command, writes=True),
    ChatTool("ask_the_customer", "Use this when the answer genuinely depends on something only the "
                                 "customer knows -- a deadline, how much quality matters, whether the "
                                 "parts are on supports. Asking is better than guessing and better than "
                                 "refusing.",
             {"type": "object", "properties": {"question": {"type": "string"},
                                               "why_i_need_it": {"type": "string"},
                                               "options": {"type": "array"}},
              "required": ["question", "why_i_need_it"]}, _ask_the_customer),
)

ASK_TOOL = "ask_the_customer"
