"""Where a Bambu A1 keeps the slicer settings of the print it is running, and how to get them without Moonraker.

MEASURED ON THE USER'S A1 (read-only: LIST, RETR, MQTT subscribe; nothing sent that changes anything):

* The printer's FTPS root is the SD card. When a slicer sends a job, the printer keeps the project as
  `/cache/<name>.3mf` AND extracts the plate it prints as `/cache/<stem>_plate_<n>.gcode`, where `<stem>` is the
  job name CUT AT ITS FIRST DOT ("0.2mm layer, 2 walls.3mf" -> `0_plate_1.gcode`, "Pegs (12 pcs).3mf" ->
  `Pegs (12 pcs)_plate_1.gcode`). Two jobs that share a stem therefore share a file, and the second overwrites the
  first.
* Bambu Studio writes the whole resolved configuration (583 `; key = value` lines, between `; CONFIG_BLOCK_START`
  and `; CONFIG_BLOCK_END`) at the START of that gcode, after a ~3 KB header: lines 19-589 of a 344,000-line file.
  The Klipper printers keep it at the END, which is why `fetch_job_tail` never worked here.
* THE A1's FTPS SERVER ANSWERS `REST` WITH 502. There is no seeking, so the end of a file can only be had by
  downloading all of it. The START can be had by reading until the block ends and closing the data connection:
  ~55 KB, about a second, and the printer carries on (the control connection reports EOF afterwards, harmless).
* The job's own `Metadata/project_settings.config` (JSON, same 583 keys) sits inside the 2 to 39 MB `.3mf`, whose
  zip index is at the END -- unreachable for the same reason -- so it is not used.

WHAT THIS CANNOT DO, and says so rather than guess: a file whose config block is at the END. Orca writes it there
for the files the HUB slices for a Bambu (`slicer_helpers` style "bbl", measured on a real A1 slice). Those are
reported as `tail_only`. A job whose extracted gcode cannot be tied to the running print is `ambiguous`.

THE FILE IS TIED TO THE PRINT BY ITS LAYER COUNT. The printer reports `total_layer_num` over MQTT, and the gcode
header says `; total layer number: N`. A stale `_plate_1.gcode` left by an earlier job with the same stem would be
read as this print's settings without that check -- a wrong answer that looks like a right one.
"""
from __future__ import annotations

import re

#: Plates tried for one job. A project can hold several; the printer names the extract after the plate it printed.
MAX_PLATES = 4
#: A config block is ~55 KB. Reading stops at its end marker; this is only the bound when there is no marker.
HEAD_LIMIT = 256 * 1024
_END = b"; CONFIG_BLOCK_END"
_LAYERS = re.compile(r"^; total layer number: (\d+)\s*$", re.M)


def plate_gcode_names(subtask: str) -> list[str]:
    """The `/cache` file names the printer would extract this job's plates to, plate 1 first. Pure.

    Empty for a name with nothing before its first dot ('.3mf'): there is no stem to look for."""
    name = (subtask or "").strip().rsplit("/", 1)[-1]
    for suffix in (".gcode.3mf", ".3mf", ".gcode"):
        if name.lower().endswith(suffix):
            name = name[: -len(suffix)]
            break
    stem = name.split(".", 1)[0]
    if not stem:
        return []
    return [f"/cache/{stem}_plate_{n}.gcode" for n in range(1, MAX_PLATES + 1)]


def block_complete(buf: bytes | bytearray) -> bool:
    return _END in buf


def header_layers(text: str) -> int | None:
    """`; total layer number: N` from the gcode header, or None. Pure."""
    m = _LAYERS.search(text[:16384])
    return int(m.group(1)) if m else None
