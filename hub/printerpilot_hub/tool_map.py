"""Which physical head prints which of a file's tools -- and the refusal when nobody knows.

THE DEFECT THIS EXISTS FOR (measured on a Snapmaker U1). A two-colour file was started with a bare `POST
/printer/print/start`, which carries a filename and nothing else. A multi-tool G-code file addresses its colours
as `T0`, `T1`, ... -- indices into a MAPPING, not head numbers. With no mapping the printer falls back to the
identity, so the file's `T0` went to head 0. Head 0 held black; the file wanted yellow. It printed for 2 h 49 m in
the wrong colour before the user cancelled it.

MEASURED, on the correctly-started run of the same file (read-only queries, printer mid-print):

    print_task_config.extruders_used     = [false, true, false, true]
    print_task_config.extruder_map_table = [3, 1, 2, 3, 0, 0, ...]   # file tool -> physical head

so the file's T0 belongs on head 3 and its T1 on head 1. The printer's own console store holds both
starts side by side, which is where the command below comes from verbatim:

    SDCARD_PRINT_FILE FILENAME="10x_Owl_Beacon_U1_5h48m.gcode"                         <- the bad one
    SDCARD_PRINT_FILE_WITH_PARAMETERS FILENAME="..." MAP_TABLE="[[0, 3], [1, 1]]" ...  <- the screen's

ALSO MEASURED, AND THE REASON THIS MODULE REFUSES RATHER THAN REPAIRS: `SET_PRINT_TASK_PARAMETERS`, which
was once noted as the setup command, is **not listed by
`/printer/gcode/help`** (all 220 entries were read), whereas `SDCARD_PRINT_FILE_WITH_PARAMETERS` is. (This used to
say it "does not exist on this firmware". That was an inference from the help list, and it overreached:
Snapmaker's `print_task_config.py` registers the command, and Klipper's help lists only commands registered with a
description. What is certain is that the command this module builds, `SDCARD_PRINT_FILE_WITH_PARAMETERS`, is
listed and WORKED on the real firmware. Whether the bare `SET_PRINT_TASK_PARAMETERS` is accepted by the installed
firmware was not tested, and must not be: sending it to a printer is not ours to try.) Nor does
`/server/history/list` carry a job's `print_task_config`, so there is no stored setup to replay from history
either. Writing a 24-argument start command that has never been executed (true until then, see
`drivers/moonraker.py`) is exactly the stub-the-firmware-refuses mistake that has already cost this project a day,
so the hub refuses the mapless start and names the route instead. See `docs/HUB-API-EXTENSIONS.md` section 6.

WHAT IS PURE HERE. Everything. The driver supplies the file's metadata dict (Moonraker
`/server/files/metadata`) and the printer's `print_task_config`; this module decides.
"""
from __future__ import annotations

import re
from typing import Any

# Per-FILE-TOOL metadata lists, as OrcaSlicer writes them and Moonraker parses them. Measured on the
# real two-colour file: every one of these has exactly 2 entries.
#
# `nozzle_diameter_list` is DELIBERATELY ABSENT and must stay absent: it is per PHYSICAL HEAD, and on
# the same two-tool file it reads `[0.4, 0.4, 0.4, 0.4]`. Counting tools with it would call every U1
# file four-tool. `filament_name` is absent too -- its separator is the three characters `";"`, not
# `;`, so splitting it the obvious way over-counts.
_PER_TOOL_LISTS = ("filament_used_mm", "filament_weight", "nozzle_temp", "filament_diameter",
                   "filament_flow_ratio", "filament_max_volumetric_speed")
# Semicolon-joined per-file-tool strings: `"#FCEF01;#012BF2"`, `"PLA;PLA"`.
_PER_TOOL_JOINED = ("filament_colour", "filament_color", "filament_type")

_HEX_RE = re.compile(r"^#?([0-9A-Fa-f]{6})([0-9A-Fa-f]{2})?$")

# G-code command forms that START A PRINT on a Klipper printer. `SDCARD_PRINT_FILE` is the bare form
# the Moonraker `/printer/print/start` endpoint issues; the `_WITH_PARAMETERS` form is the one the
# Snapmaker touchscreen issues and is the only one that can carry a mapping.
_START_FORM_RE = re.compile(r"^\s*(SDCARD_PRINT_FILE_WITH_PARAMETERS|SDCARD_PRINT_FILE)\b(.*)$",
                            re.IGNORECASE | re.DOTALL)
_MAP_TABLE_RE = re.compile(r"\bMAP_TABLE\s*=", re.IGNORECASE)
_FILENAME_RE = re.compile(r"\bFILENAME\s*=\s*(?:\"([^\"]*)\"|'([^']*)'|(\S+))", re.IGNORECASE)


def file_tool_count(meta: dict[str, Any] | None) -> int | None:
    """How many TOOLS the file declares, or None when its metadata says nothing about tools.

    The MAXIMUM across the per-tool fields, not the minimum: a field that is short or missing must not
    be able to talk a four-colour file down to one. None means "unknown", which the caller treats as
    "cannot prove this is single-tool" -- never as 1.
    """
    meta = meta or {}
    counts: list[int] = []
    for key in _PER_TOOL_LISTS:
        v = meta.get(key)
        if isinstance(v, (list, tuple)) and v:
            counts.append(len(v))
    for key in _PER_TOOL_JOINED:
        v = meta.get(key)
        if isinstance(v, str) and v.strip():
            counts.append(len([p for p in v.split(";") if p.strip()]))
    return max(counts) if counts else None


def file_tools_in_use(meta: dict[str, Any] | None) -> list[int]:
    """Which of the file's declared tools actually PUT PLASTIC DOWN, in order.

    MEASURED ON A LIVE PRINT (`Blocky Paddle_PLA_5h35m.gcode`). That file declares TWELVE tools and
    twelve colours, and extrudes through exactly three of them:

        filament_used_mm = [0.0, 9181.37, 0.0, 0.0, 10010.24, 0.0, 0.0, 0.0, 2439.34, 0.0, 0.0, 0.0]

    so tools 1, 4 and 8 are real and the other nine are a slicer's full palette carried along for the
    ride. Treating all twelve as tools to be mapped would ask the user to assign twelve heads for a
    three-colour print, and -- because twelve is more than four -- would report the suggestion as not
    one-to-one when it comfortably is.

    THE TEST IS THE FIRMWARE'S OWN. `cmd_SET_PRINT_TASK_PARAMETERS` derives `extruders_used` with
    exactly this condition (`filament_used_g[i] > 0.0001 or filament_used_mm[i] > 0.0001`), so a tool
    this function calls unused is a tool the printer also treats as unused. The threshold is copied
    rather than rounded for the same reason.

    FALLS BACK TO EVERY DECLARED TOOL when the file states no usage figures at all -- a tool that
    might extrude has to be mapped, and "it said nothing" is not evidence of zero.
    """
    meta = meta or {}
    count = file_tool_count(meta)
    if not count:
        return []
    mm = meta.get("filament_used_mm")
    g = meta.get("filament_weight")
    if not isinstance(mm, (list, tuple)) and not isinstance(g, (list, tuple)):
        return list(range(count))

    def used(seq: Any, i: int) -> bool:
        if not isinstance(seq, (list, tuple)) or i >= len(seq):
            return False
        v = seq[i]
        return isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0.0001

    hits = [i for i in range(count) if used(mm, i) or used(g, i)]
    # Every figure zero is not a twelve-colour print with nothing in it -- it is a file whose usage
    # figures say nothing useful, so fall back rather than offer an empty mapping screen.
    return hits or list(range(count))


def file_tool_colours(meta: dict[str, Any] | None) -> list[str | None]:
    """`#RRGGBB` per file tool, from the slicer's own `filament_colour`. `None` for a tool whose colour
    the file did not state. Empty list when the file states no colours at all."""
    meta = meta or {}
    raw = meta.get("filament_colour")
    if not isinstance(raw, str) or not raw.strip():
        raw = meta.get("filament_color")
    if not isinstance(raw, str) or not raw.strip():
        return []
    return [hex6(p) for p in raw.split(";")]


def head_colours(print_task_config: dict[str, Any] | None) -> list[str | None]:
    """`#RRGGBB` per physical head, from the printer's live `print_task_config.filament_color_rgba`.

    The printer ALREADY KNOWS what is loaded where -- that is the whole point of exposing this. A head
    whose colour the printer does not state comes back None rather than a grey stand-in, because a
    made-up swatch in a colour-matching screen is worse than a gap.
    """
    ptc = print_task_config or {}
    rgba = ptc.get("filament_color_rgba")
    if not isinstance(rgba, (list, tuple)):
        return []
    return [hex6(v) if isinstance(v, str) else None for v in rgba]


def printer_tool_map(print_task_config: dict[str, Any] | None,
                     tool_count: int | None = None) -> dict[str, Any] | None:
    """The printer's live mapping, as the app needs it, or None when this printer has no such concept.

    `extruder_map_table` arrives 32 entries long and mostly zeros (measured), so it is cut to the
    file's declared tool count when that is known, and otherwise to the number of heads the printer
    reports. Carrying the raw 32 would have the app render 30 phantom tools all claiming head 0. When
    NEITHER is known this returns None rather than guess a length -- a block nobody can size honestly
    is worth less than no block, and nothing that decides a start reads this function.

    POSITION IS THE MEANING, so an entry that is not a head number becomes None IN PLACE and is never
    dropped. Dropping it would slide every later tool down one and hand the app a mapping that is
    wrong rather than incomplete -- the same class of mistake as having no mapping at all.
    """
    ptc = print_task_config or {}
    table = ptc.get("extruder_map_table")
    used = ptc.get("extruders_used")
    if not isinstance(table, (list, tuple)) or not table:
        return None
    heads = len(used) if isinstance(used, (list, tuple)) and used else len(head_colours(ptc))
    want = tool_count if isinstance(tool_count, int) and tool_count > 0 else heads
    if not want:
        return None
    keep = max(1, min(int(want), len(table)))
    out: dict[str, Any] = {
        "file_tool_to_head": [h if isinstance(h, int) and not isinstance(h, bool) else None
                              for h in table[:keep]]}
    if isinstance(used, (list, tuple)):
        out["heads_used"] = [i for i, u in enumerate(used) if u]
    return out


def start_form(line: str) -> dict[str, Any] | None:
    """Classify a raw G-code line as a print start. None when it is not one.

    `{"carries_map": bool}`. This is how the G-code console door is held to the same rule as the
    `start` action: a bare `SDCARD_PRINT_FILE` typed into the console starts a print with no mapping
    just as effectively as the HTTP endpoint did.
    """
    m = _START_FORM_RE.match(line or "")
    if not m:
        return None
    return {"carries_map": bool(_MAP_TABLE_RE.search(m.group(2) or ""))}


def start_filename(line: str) -> str | None:
    """The `FILENAME=` argument of a start line, so a refusal can name the file the customer picked
    rather than a generic noun. Quoted or bare; None when the line does not state one."""
    m = _FILENAME_RE.search(line or "")
    if not m:
        return None
    return (m.group(1) or m.group(2) or m.group(3) or "").strip() or None


def needs_a_map(*, multi_head_printer: bool, tool_count: int | None,
                tools_in_use: list[int] | None = None) -> bool:
    """Would starting this file without a mapping risk printing in the wrong head's filament?

    * **The printer has more than one head.** On a single-extruder printer there is no mapping to get
      wrong, so nothing here applies and `start` behaves exactly as it always has. This is what keeps
      the SV08 Max, and every other one-head Klipper printer, completely untouched by this change.
    * **An unreadable `tool_count` fails CLOSED** on a multi-head printer: three hours of
      wrong-colour printing is a far worse outcome than being asked a question.
    * **One tool, and it is tool 0: no mapping, no screen.** An unmapped start sends `T0` to head 0,
      and so would a mapped one unless the customer said otherwise -- so there is nothing to ask and
      a single-colour print must not pay for any of this. (That this leaves a one-colour file able to
      print from a head holding the wrong filament is a DIFFERENT and deliberately unchecked problem,
      recorded in `docs/HUB-API-EXTENSIONS.md` §6 and in `preflight.py`. Nothing here widens or
      narrows it.)
    * **One tool that is NOT tool 0 still needs a map.** Measured: the default table is
      `[0, 1, 2, 3, 0, 0, ...]`, so a lone `T4` identity-maps to head 0 and a lone `T2` to head 2 --
      neither of which the customer chose. This case used to be refused outright; it is now a
      one-row question, which is strictly less obstructive and no less safe.
    """
    if not multi_head_printer:
        return False
    if tool_count is None:
        return True
    if tools_in_use is not None:
        if len(tools_in_use) == 1:
            return tools_in_use[0] != 0
        return len(tools_in_use) > 1
    return tool_count > 1


def refusal(filename: str, *, tool_count: int | None, wanted: list[str | None],
            loaded: list[str | None]) -> tuple[str, str]:
    """`(reason, fix)` when a multi-tool start arrives WITHOUT a mapping, in the user's own terms.

    THIS IS NO LONGER A DEAD END, AND THAT IS THE POINT OF THE CHANGE. It used to end "start it from
    the printer's own screen", which is a "computer says no" wearing a help string: it told the
    customer their own app could not do the one thing they asked for. The app now has the screen, so
    this text names the in-app route instead. It survives only as the answer to a start that genuinely
    carries no mapping -- something no PrinterPilot screen sends any more, and which must still never
    silently become the identity mapping that printed black for 2 h 49 m.
    """
    tools = ("an unknown number of colours" if tool_count is None
             else "1 colour" if tool_count == 1 else f"{tool_count} colours")
    reason = (f"{filename} prints in {tools}, and this start did not say which head holds which. "
              f"Started like this the file's first colour goes to the first head, whatever is loaded "
              f"there, so it could print hours in the wrong colour. Nothing was sent.")
    bits: list[str] = []
    if any(wanted):
        bits.append("The file asks for " + ", ".join(c or "a colour it did not state" for c in wanted) + ".")
    if any(loaded):
        bits.append("Your heads are holding, in order, "
                    + ", ".join(c or "nothing it could name" for c in loaded) + ".")
    bits.append("Choose which head prints which colour and start it again -- "
                "PrinterPilot suggests a match from the colours above.")
    return reason, " ".join(bits)


# ---- STARTING A MAPPED PRINT -------------------------------------------------------------------
# Read out of Snapmaker's own firmware (`Snapmaker/u1-klipper`, `klippy/extras/print_task_config.py`
# and `klippy/gcode.py`), not inferred:
#
# * `SDCARD_PRINT_FILE_WITH_PARAMETERS` is literally `SET_PRINT_TASK_PARAMETERS` followed by
#   `SDCARD_PRINT_FILE`: its handler calls `print_task_config.cmd_SET_PRINT_TASK_PARAMETERS(gcmd)` and
#   then the ordinary load-and-resume. So `SET_PRINT_TASK_PARAMETERS` is not missing from this
#   firmware as a CAPABILITY. Its absence from `/printer/gcode/help` says nothing about whether it is registered
#   (Klipper lists only commands registered with a description; Snapmaker's source registers this one), which is
#   why reading all 220 entries of that list was right about the listing and wrong about the conclusion.
# * `print_task_config`'s live fields are RESET when a print finishes; a finished run's mapping survives only in
#   `print_task_config.reprint_info`. Read it from there.
# * **EVERY ARGUMENT EXCEPT `FILENAME` IS OPTIONAL.** Each is read as `gcmd.get(NAME, None)` and
#   applied only `if ... is not None`. The touchscreen's 24-argument line is the touchscreen being
#   thorough, NOT the firmware being demanding -- so the "assembling a 24-argument command" objection
#   that held this work back was measuring the wrong thing.
# * `MAP_TABLE` is a list of `[file_tool, physical_head]` PAIRS, parsed with `ast.literal_eval`.
#   Firmware checks: at most `LOGICAL_EXTRUDER_NUM` pairs, each exactly 2 ints, `file_tool < 32`,
#   `head < 4`. It does NOT check for negatives, and a negative head would index the map table from
#   the end -- so `validate_mapping` rejects them here.
# * **A PARTIAL MAP RE-CREATES THE DEFECT.** The handler resets `extruder_map_table` to
#   `DEFAULT_PRINT_TASK_CONFIG`'s value -- `[0, 1, 2, 3, 0, 0, ...]`, the IDENTITY -- before applying
#   the pairs. Any tool the map omits therefore falls back to "tool N on head N", which is exactly
#   what printed black for 2 h 49 m. The map must name EVERY tool the file has.
# * `extruders_used` is DERIVED, never sent: the firmware sets it from `FILAMENT_USED_G` /
#   `FILAMENT_USED_MM` being non-zero, indexed THROUGH the map table. Omit those two and it comes
#   back all-false, so they are not optional in practice for a start we intend to verify.
LOGICAL_TOOL_LIMIT = 32     # LOGICAL_EXTRUDER_NUM in the firmware
PHYSICAL_HEAD_LIMIT = 8     # the hub's ceiling (moonraker.MAX_EXTRUDERS). The U1 firmware's own
                            # PHYSICAL_EXTRUDER_NUM is 4, but the head count passed in comes from what the printer
                            # reports, so a U1 still has 4; the Sovol M1D has 7.

# Klipper's extended-command regex ends the argument list at `#`, `*` or `;` (`[^#*;]*?` in
# `gcode.py`), and `_split_gcode_params` has NO escape for a quote inside a quoted value. So a
# filename carrying any of these does not produce a bad print -- it produces a DIFFERENT, truncated
# command. Refusing to assemble the line is the only honest answer; there is nothing to escape it to.
_GCODE_HOSTILE = ("#", "*", ";", '"', "'", "\n", "\r", "\x00")


class MappingProblem(ValueError):
    """A mapping that must not be sent, with a sentence the customer can act on."""

    def __init__(self, reason: str, fix: str) -> None:
        super().__init__(reason)
        self.reason = reason
        self.fix = fix


def validate_mapping(mapping: Any, *, tools: list[int], head_count: int) -> list[tuple[int, int]]:
    """`[(file_tool, physical_head), ...]` from the heads the customer chose, or `MappingProblem`.

    `mapping[i]` is the head for `tools[i]` -- the i-th row the hub ASKED about, in the order it asked.
    The tool index is never inferred from the position in `mapping`, because a file's used tools are
    not always `0, 1, 2, …`: the measured twelve-tool paddle file uses tools 1, 4 and 8, and reading
    its three chosen heads as tools 0, 1 and 2 would map every colour to the wrong one. See
    `file_tools_in_use`.

    FAILS CLOSED ON EVERYTHING. A mapping is the one input on this path whose being wrong costs hours
    of filament, so every way of being wrong is refused rather than repaired: a short map (the
    firmware would quietly identity-map the rest), a negative head (the firmware does not check it and
    would index from the end), a head this printer does not have, a bool where an int belongs.
    """
    if not isinstance(mapping, (list, tuple)) or not mapping:
        raise MappingProblem("No head mapping was given for a file that needs one.",
                             "Choose which head prints which colour.")
    if not tools:
        raise MappingProblem("The printer could not say which colours this file uses.",
                             "Give the printer a moment to finish reading the file, then try again.")
    if len(mapping) != len(tools):
        raise MappingProblem(
            f"The mapping covers {len(mapping)} of the file's {len(tools)} colours.",
            "Every colour in the file needs a head, or the rest print from the wrong one.")
    if len(mapping) > LOGICAL_TOOL_LIMIT:
        raise MappingProblem(f"This file has more than {LOGICAL_TOOL_LIMIT} colours, which is more "
                             f"than the printer can map.",
                             "Re-slice the plate with fewer colours.")
    heads = max(1, min(int(head_count or 1), PHYSICAL_HEAD_LIMIT))
    out: list[tuple[int, int]] = []
    for i, head in enumerate(mapping):
        tool = tools[i]
        if isinstance(head, bool) or not isinstance(head, int):
            raise MappingProblem(f"Colour {i + 1} was not given a head number.",
                                 "Pick a head for every colour in the file.")
        if head < 0 or head >= heads:
            raise MappingProblem(
                f"Colour {i + 1} was mapped to head {head}, and this printer has "
                f"{heads} head{'s' if heads != 1 else ''}.",
                f"Pick a head between 1 and {heads}.")
        if isinstance(tool, bool) or not isinstance(tool, int) or not 0 <= tool < LOGICAL_TOOL_LIMIT:
            raise MappingProblem("The printer gave a colour number it cannot map.",
                                 "Try again in a moment.")
        out.append((tool, head))
    return out


def check_tools_match(claimed: Any, actual: list[int]) -> None:
    """Refuse when the rows the app answered about are no longer the rows this file has.

    The `mapping` contract is POSITIONAL: answer `i` belongs to row `i` of what `files/tools`
    offered. That holds only while both ends are looking at the same file. A file REPLACED under the
    same name in between -- the print queue uploads files, so this is ordinary use rather than a
    contrived race -- can have different tools in use, and pairing the old answers against the new
    rows would send every colour to a head the customer never chose. That is the defect this whole
    change exists to prevent, so it is refused rather than reconciled.

    `claimed` being absent is NOT an error: an older app does not send it, and the positional
    contract still holds for the overwhelmingly common case. This is corroboration when it is
    offered, not a new requirement.
    """
    if claimed is None:
        return
    # A MALFORMED LIST IS A MISMATCH, NOT SOMETHING TO TIDY UP. Raised in review: filtering the
    # non-integers out before comparing would let `[0, "x", 1]` match rows `[0, 1]`, so a claim
    # nobody can read would pass the very check that exists to catch a claim that does not fit.
    if not isinstance(claimed, (list, tuple)) or \
            any(isinstance(t, bool) or not isinstance(t, int) for t in claimed) or \
            list(claimed) != list(actual):
        raise MappingProblem(
            "This file's colours are not the ones you were shown, so the heads you picked may no "
            "longer line up. Nothing was sent.",
            "Open the file again and check which head prints which colour.")


def map_table_arg(pairs: list[tuple[int, int]]) -> str:
    """`"[[0, 3], [1, 1]]"` from `[(0, 3), (1, 1)]` -- byte-for-byte the touchscreen's shape.

    `ast.literal_eval` parses it firmware-side, and Python's own `repr` of a list of int pairs is
    already that syntax, spaces included. The spaces survive because Klipper's `_split_gcode_params`
    honours the surrounding quotes.
    """
    return repr([[int(t), int(h)] for t, h in pairs])


def _first(value: Any) -> Any:
    """OrcaSlicer 2.5 writes speeds and accelerations once per extruder AND nozzle kind (`outer_wall_speed =
    220,500,220,500,...`), where 2.4.2 wrote one number. The single figure the touchscreen's start command carries is the
    first: extruder 1's standard nozzle, which is what 2.4.2's one value was. A list (or the comma text Moonraker may
    pass through) gives its first number; anything else is returned unchanged."""
    if isinstance(value, (list, tuple)) and value:
        return value[0]
    if isinstance(value, str) and "," in value:
        head = value.split(",", 1)[0].strip()
        try:
            return float(head) if "." in head else int(head)
        except ValueError:
            return value
    return value


def _num(value: Any) -> str | None:
    """A float or int as the touchscreen writes it (`0.42`, `150.0`, `3000.0`), or None."""
    value = _first(value)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if isinstance(value, float) and (value != value or value in (float("inf"), float("-inf"))):
        return None
    return repr(float(value)) if isinstance(value, float) else str(value)


def _num_list(value: Any) -> str | None:
    """`"[0.4, 0.4]"` from a list of numbers, or None when it is not one. Rejects the whole list on
    one bad entry: a list with a hole in it would shift every later tool's figure."""
    if not isinstance(value, (list, tuple)) or not value:
        return None
    out: list[float] = []
    for v in value:
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            return None
        out.append(float(v))
    return repr(out)


def _str_list(value: Any) -> str | None:
    """`"['PLA', 'PLA']"` from `"PLA;PLA"` -- the touchscreen's own spelling for a per-tool string
    list. None when the field is absent or says nothing."""
    if not isinstance(value, str) or not value.strip():
        return None
    parts = [p.strip() for p in value.split(";")]
    if not any(parts) or any(("'" in p or '"' in p or "\\" in p) for p in parts):
        return None
    return repr(parts)


def start_with_parameters(filename: str, pairs: list[tuple[int, int]],
                          meta: dict[str, Any] | None) -> str:
    """The one G-code line that starts `filename` with `mapping`, mirroring the touchscreen's.

    EVERY ARGUMENT IS SOURCED OR OMITTED, NEVER INVENTED. The spellings, the order and the value
    formats are the captured touchscreen line's (`tests/fixtures/u1_tool_map_measured.json`,
    `console_store.the_touchscreens_start`); the values come from Moonraker's own
    `/server/files/metadata` for the same file, field by field. A field the file does not state is
    LEFT OUT rather than defaulted, which the firmware reads as "do not change it".

    THE FIVE PREFERENCE ARGUMENTS ARE DELIBERATELY OMITTED. `BED_LEVEL`, `TIME_LAPSE_CAMERA`,
    `FLOW_CALIBRATE`, `FLOW_CALIBRATE_EXTRUDERS` and `END_UNLOAD_FILAMENT` are the customer's own
    settings, already held in `print_task_config`, and the firmware only overwrites one it is sent.
    Echoing them back would risk changing a setting on their printer to serve our fidelity to a
    captured line; omitting them leaves whatever they last chose on their own machine. It is their
    printer.
    """
    name = (filename or "").strip()
    if not name:
        raise MappingProblem("No file was named.", "Pick a file from the list.")
    bad = [c for c in _GCODE_HOSTILE if c in name]
    if bad:
        raise MappingProblem(
            "This file's name has characters the printer's command line cannot carry "
            f"({' '.join(repr(c) for c in bad)}), so a mapped start cannot be sent for it.",
            "Rename the file without those characters and upload it again.")
    meta = meta or {}
    args: list[tuple[str, str | None]] = [
        ("FILENAME", name),
        ("MAP_TABLE", map_table_arg(pairs)),
        # From the file, in the touchscreen's order. `FILAMENT_USED_G`/`_MM` are what the firmware
        # derives `extruders_used` from, so they carry more weight than their position suggests.
        ("LINE_WIDTH", _num(meta.get("line_width"))),
        ("LAYER_HEIGHT", _num(meta.get("layer_height"))),
        ("OUTER_WALL_SPEED", _num(meta.get("outer_wall_speed"))),
        ("NOZZLE_DIAMETER_LIST", _num_list(meta.get("nozzle_diameter_list"))),
        ("NOZZLE_TEMP", _num_list(meta.get("nozzle_temp"))),
        ("FILAMENT_TYPE", _str_list(meta.get("filament_type"))),
        ("FILAMENT_FLOW_RATIO", _num_list(meta.get("filament_flow_ratio"))),
        ("FILAMENT_DIAMETER", _num_list(meta.get("filament_diameter"))),
        ("FILAMENT_MAX_VOLUMETRIC_SPEED", _num_list(meta.get("filament_max_volumetric_speed"))),
        ("FILAMENT_USED_G", _num_list(meta.get("filament_weight"))),
        ("FILAMENT_USED_MM", _num_list(meta.get("filament_used_mm"))),
        ("OUTER_WALL_ACCELERATION", _num(meta.get("outer_wall_acceleration"))),
        ("PRINT_SEQUENCE", _plain(meta.get("print_sequence"))),
        ("OUTER_WALL_SPEED_LIST", _num_list(meta.get("outer_wall_speed_list"))),
        ("OUTER_WALL_ACCELERATION_LIST", _num_list(meta.get("outer_wall_acceleration_list"))),
        ("SLICER", _plain(meta.get("slicer"))),
        ("SLICER_VERSION", _plain(meta.get("slicer_version"))),
    ]
    body = " ".join(f'{k}="{v}"' for k, v in args if v is not None)
    return f"SDCARD_PRINT_FILE_WITH_PARAMETERS {body}"


def _plain(value: Any) -> str | None:
    """A free-text metadata value (`by layer`, `OrcaSlicer`, `2.4.2`) safe to put inside quotes on a
    Klipper command line, or None. Spaces are fine -- the quotes are honoured; the hostile characters
    are not escapable, so a value carrying one is dropped rather than mangled."""
    if not isinstance(value, str):
        return None
    s = value.strip()
    if not s or any(c in s for c in _GCODE_HOSTILE):
        return None
    return s


def hex6(value: str | None) -> str | None:
    """`"#RRGGBB"` upper-case from `"1E88E5FF"`, `"#1e88e5"` or `"E72F1D"`; None from anything else."""
    m = _HEX_RE.match((value or "").strip())
    return "#" + m.group(1).upper() if m else None
