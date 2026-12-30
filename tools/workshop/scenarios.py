"""OPT-IN SCENES for the made-up workshop: things that happened to a printer's print BEFORE the sweep looked, which a script
asks for by name when it resets the workshop (`POST /__reset?scenario=<kind>:<printer id>`). A plain reset never has one,
so no other script sees them.

  recording:<pid>    the printer's running print has been watched by the hub for the last 50 minutes: a recording of
                     ~600 camera pictures, with a pause and resume 30 minutes ago (flags on the timeline). The printer
                     reports the print's own job id (an `in_progress` row in its history), so the real hub, starting,
                     carries on that same recording, exactly as after a hub restart mid-print.
  plate-empty:<pid>  the same, and the printer's camera NOW shows a bare plate while it still says printing, as when a
                     part has come off the bed. The hub's own plate watch (`plate_watch.py`, unmodified) sees ~40 s of
                     empty pictures against the 40-minute baseline and raises its "plate looks empty" alert, so the
                     apps get a real Check needed card.
  orca-file:library  a G-code in the Library with NO picture inside it, whose settings name only Orca's stock filament
                     colour #F2754E, and which carries a skirt, a brim, a support pillar and a start purge line beside a
                     plain 20 mm block. The hub draws it itself (`gcode_preview.py`): the picture must be the block alone,
                     in neutral grey.
  calm:workshop      a quiet workshop with nothing to report: the Ender is ready (no heater fault), the garage SV08 is
                     printing (no run-out) and the offline Prusa is not configured, so nothing needs anybody and the
                     bell can be truly empty once its notes are cleared.

  four-colour-3mf:library  a four-colour 3MF project in the Library (Four_colour_newt_model.3mf: green, white, black, orange)
                     a one-colour one (One_colour_cube.3mf) and a six-colour one (Six_colour_badge.3mf: more colours than the
                     U1's four heads, so the hub offers Merge).
  blank-heads:<pid>  the printer (a multi-head one, the U1) is idle and its four heads report opaque white and no identity (untagged
                     spools) and no per-head reel record, so the hub cannot know what is loaded and must ask.

Only the PRINTER (its history and camera) and the hub's PAST (a recording written through the hub's own RecordingStore,
before the hub starts) are faked. The hub's code is not touched.
"""
from __future__ import annotations

import io
import time
from datetime import datetime, timezone
from typing import Any

KINDS = ("recording", "plate-empty", "orca-file", "calm", "four-colour-3mf", "blank-heads")
JOB_ID = "00D0A1"                 # the printer's id for its running print in a scenario
SPAN_S = 50 * 60                  # how long the hub has been recording it
GAP_S = 5                         # the recorder's normal picture interval
PAUSE_AGO_S = (30 * 60, 28 * 60)  # paused from 30 to 28 minutes ago


def parse(text: str | None) -> dict[str, str]:
    """`"plate-empty:sv08-max"` -> {"sv08-max": "plate-empty"}. Anything else is refused with ValueError."""
    out: dict[str, str] = {}
    for part in (text or "").split(","):
        part = part.strip()
        if not part:
            continue
        kind, _, pid = part.partition(":")
        if kind not in KINDS or not pid:
            raise ValueError(f"unknown scenario {part!r}: use one of {', '.join(KINDS)} as <kind>:<printer id>")
        out[pid] = kind
    return out


def busy_still(spec: dict[str, Any], at: float, frac: float, state: str = "printing") -> bytes:
    """A camera picture of the print going well: the model, large, on the bed, printed up to `frac`."""
    from PIL import Image, ImageDraw
    from . import art
    w, h = 640, 480
    img = Image.new("RGB", (w, h), (32, 34, 40))
    d = ImageDraw.Draw(img)
    d.rectangle([60, 400, 580, 440], fill=(70, 72, 80))
    f = next((x for x in spec.get("files", []) if x["name"] == (spec.get("job") or {}).get("file")), None) or {}
    size = 380
    sub = Image.open(io.BytesIO(art.thumbnail(f.get("art", "cube"), f.get("colours", ["#2E7D32"]), size, plate=False)))
    # Most of the model in view whatever the progress, so the plate watch has a clear baseline (about 10% colourful).
    cut = int(size * (1 - max(0.8, frac)))
    part = sub.crop((0, cut, size, size))
    img.paste(part, ((w - size) // 2, 400 - (size - cut)), part)
    d.rectangle([0, 0, w, 34], fill=(0, 0, 0))
    d.text((10, 10), f"{spec['name']}  |  {state.upper()}  |  {time.strftime('%H:%M:%S', time.localtime(at))}  (made-up workshop)",
           fill=(255, 255, 255))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=80)
    return buf.getvalue()


def seed_recording(spec: dict[str, Any], now: float | None = None) -> str:
    """Write the last 50 minutes of the hub watching `spec`'s running print, through the hub's own RecordingStore.
    Returns the recording's job id. Run in the seed process, before the hub starts."""
    from printerpilot_hub.recorder import RecordingStore
    now = now or time.time()
    store = RecordingStore(min_free_bytes=1)
    try:
        start = now - SPAN_S
        started = datetime.fromtimestamp(start, timezone.utc)
        job_file = (spec.get("job") or {}).get("file") or ""
        jid = store.start_job(spec["id"], spec["id"], job_file, started, printer_job_id=f"moonraker:{JOB_ID}",
                              observed_from="made-up workshop scenario")
        f = next((x for x in spec.get("files", []) if x["name"] == job_file), {}) or {}
        layers = int(f.get("layers", 300))
        prog_now = float((spec.get("job") or {}).get("progress", 0.4))
        t = start
        while t < now - 20:
            frac = prog_now - (now - t) / max(float(f.get("estimated_time", 36000)), 1.0)
            paused = PAUSE_AGO_S[1] <= now - t <= PAUSE_AGO_S[0]
            st = "paused" if paused else "printing"
            store.write_frame(jid, spec["id"], datetime.fromtimestamp(t, timezone.utc), max(1, int(layers * frac)), st,
                              busy_still(spec, t, frac, st))
            t += GAP_S
        # The newest FINISHED print of this printer (already in its history) gets the pictures the hub took of it too:
        # ten minutes at its end, so the Recording picker has an older recording that plays.
        done = [r for r in store.list_recordings(spec["id"]) if r.get("outcome") == "complete" and r.get("ended_at")]
        if done:
            old = done[0]
            ended = datetime.fromisoformat(str(old["ended_at"]).replace("Z", "+00:00")).timestamp()
            ospec = {**spec, "job": {"file": old.get("file")}}
            for k in range(120):
                at = ended - 600 + k * GAP_S
                store.write_frame(old["job_id"], spec["id"], datetime.fromtimestamp(at, timezone.utc), 200 + k, "printing",
                                  busy_still(ospec, at, 1.0))
        for ago, kind, text in ((PAUSE_AGO_S[0], "pause", "printing -> paused"),
                                (PAUSE_AGO_S[1], "state", "paused -> printing")):
            frac = prog_now - ago / max(float(f.get("estimated_time", 36000)), 1.0)
            store.add_flag(jid, datetime.fromtimestamp(now - ago, timezone.utc), max(1, int(layers * frac)), kind, text)
        return jid
    finally:
        store.close()


ORCA_FILE = "Orca_default_block.gcode"
BROKEN_FILE = "Broken_export.gcode"


def orca_default_gcode() -> str:
    """A small G-code as Orca writes it for a filament nobody coloured: a 20 x 20 x 10 mm block at (100, 100), with a
    skirt ring 30 mm out, a brim, a support pillar 45 mm to the right and a purge line along the front edge. No
    thumbnail. Bed 60 C (never under 50)."""
    out = ["; generated by OrcaSlicer (made-up workshop)", "M140 S60", "M190 S60", "M104 S220", "M109 S220", "G90", "M83",
           ";TYPE:Custom", "G1 Z0.3 F600", "G1 X10 Y5 F6000", "G1 X190 Y5 E15 F1500"]
    def loop(cx, cy, r, z, kind, e=0.6):
        out.append(f";TYPE:{kind}")
        out.append(f"G1 X{cx - r:.2f} Y{cy - r:.2f} Z{z:.2f} F6000")
        for x, y in ((cx + r, cy - r), (cx + r, cy + r), (cx - r, cy + r), (cx - r, cy - r)):
            out.append(f"G1 X{x:.2f} Y{y:.2f} E{e:.3f} F1800")
    z = 0.2
    loop(100, 100, 40, z, "Skirt")
    for k in range(3):
        loop(100, 100, 11 + k * 0.5, z, "Brim")
    while z <= 10.0001:
        loop(100, 100, 10, z, "Outer wall")
        for i in range(-9, 10, 2):
            out.append(";TYPE:Sparse infill" if i == -9 else "")
            out.append(f"G1 X{100 + i} Y91 Z{z:.2f} F6000")
            out.append(f"G1 X{100 + i} Y109 E0.8 F3000")
        for r in (2, 1):
            loop(145, 100, r, z, "Support")
        z = round(z + 0.2, 2)
    out += ["M140 S0", "M104 S0", "; filament_colour = #F2754E", "; extruder_colour = #F2754E", "; layer_height = 0.2",
            "; first_layer_bed_temperature = 60", "; bed_temperature = 60", "; filament_type = PLA"]
    return "\n".join(x for x in out if x != "") + "\n"


def seed_orca_file() -> str:
    """Put `ORCA_FILE` in the Library (the PrinterPilot folder, registered through the hub's own LibraryStore)."""
    import hashlib
    from printerpilot_hub import paths
    from printerpilot_hub.library import LOC_FOLDER, LibraryStore
    folder = paths.printerpilot_folder()
    folder.mkdir(parents=True, exist_ok=True)
    p = folder / ORCA_FILE
    data = orca_default_gcode().encode()
    p.write_bytes(data)
    lib = LibraryStore()
    made = lib.register(hashlib.sha256(data).hexdigest(), p, LOC_FOLDER, "Orca default block")["id"]
    # And a G-code that is not one (an export that went wrong: no moves, no picture), so a file with NO picture at all
    # is in the Library and the screen has to say why rather than show a blank tile.
    bad = folder / BROKEN_FILE
    junk = b"; this export was interrupted\nM140 S60\n"
    bad.write_bytes(junk)
    import os
    import time as _t
    old = _t.time() - 30 * 86400           # older than the Orca file, so the hub's drawing sweep reaches the Orca file first
    os.utime(bad, (old, old))
    lib.register(hashlib.sha256(junk).hexdigest(), bad, LOC_FOLDER, "Broken export")
    return made


FOUR_COLOUR_3MF = "Four_colour_newt_model.3mf"
ONE_COLOUR_3MF = "One_colour_cube.3mf"
SIX_COLOUR_3MF = "Six_colour_badge.3mf"
NAMELESS_3MF = "Four_colour_nameless.3mf"


def seed_four_colour_3mf() -> str:
    """A four-colour 3MF in the Library (the PrinterPilot folder, through the hub's own LibraryStore). Only in this scene, so the
    folder's file count is unchanged everywhere else."""
    import hashlib
    from printerpilot_hub import paths
    from printerpilot_hub.library import LOC_FOLDER, LibraryStore
    from . import world
    folder = paths.printerpilot_folder()
    folder.mkdir(parents=True, exist_ok=True)
    p = folder / FOUR_COLOUR_3MF
    data = world.model_3mf("Four-colour newt", "newt", ["#7CB342", "#FFFFFF", "#000000", "#FB8C00"], (80.0, 30.0, 20.0), typed=True)
    p.write_bytes(data)
    # What Printables and other-slicer exports look like: four colours, and NO printer named anywhere in the project settings.
    nameless = folder / NAMELESS_3MF
    nameless_data = world.model_3mf("Four-colour nameless", "newt", ["#7CB342", "#FFFFFF", "#000000", "#FB8C00"],
                                    (70.0, 30.0, 20.0), typed=True, named=False)
    nameless.write_bytes(nameless_data)
    LibraryStore().register(hashlib.sha256(nameless_data).hexdigest(), nameless, LOC_FOLDER, "Four-colour nameless")
    six = folder / SIX_COLOUR_3MF
    six_data = world.model_3mf("Six-colour badge", "newt", ["#7CB342", "#FFFFFF", "#000000", "#FB8C00", "#1565C0", "#C62828"],
                               (60.0, 30.0, 10.0), typed=True)
    six.write_bytes(six_data)
    LibraryStore().register(hashlib.sha256(six_data).hexdigest(), six, LOC_FOLDER, "Six-colour badge")
    one = folder / ONE_COLOUR_3MF
    one_data = world.model_3mf("One-colour cube", "cube", ["#9E9E9E"], (30.0, 30.0, 30.0), typed=True)
    one.write_bytes(one_data)
    LibraryStore().register(hashlib.sha256(one_data).hexdigest(), one, LOC_FOLDER, "One-colour cube")
    return LibraryStore().register(hashlib.sha256(data).hexdigest(), p, LOC_FOLDER, "Four-colour newt model")["id"]


def blank_heads(spec: dict[str, Any]) -> dict[str, Any]:
    """The printer idle with four untagged heads that each report opaque white and no identity, which is what a printer that cannot
    say what is loaded looks like to the hub (`adapt/engine.py` `_colour_mapping`: source "unknown").

    On a U1 the report must ALSO carry no per-head reel record (`filament_official`): where it does, the hub takes the U1's white as a
    white reel (the printer's head report is the truth; `adapt/materials.colour_reported`, #514), so four white heads WITH that record
    are four known white reels and are matched, never asked about."""
    spec = dict(spec)
    spec["state"] = "idle"
    spec.pop("job", None)
    spec["heads"] = [{"rgba": "FFFFFFFF", "type": "PLA"} for _ in range(4)]
    spec["no_reel_records"] = True
    return spec


def calm(printers: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The "calm" scene's printers: every printer that is not offline, none of them faulted or paused."""
    out = []
    for p in printers:
        if p.get("state") == "offline":
            continue
        p = dict(p)
        if p.get("state") == "error":
            p["state"] = "idle"
            p.pop("error_text", None)
        if p.get("state") == "paused":
            p["state"] = "printing"
            p["job"] = {k: v for k, v in (p.get("job") or {}).items() if k != "pause"}
        if p.get("kind") == "u1" and p.get("state") == "printing":
            # The U1 idles too, with its four heads still reporting their colours, so a file can be started on it.
            p["state"] = "idle"
            p.pop("job", None)
        out.append(p)
    return out


def is_calm(text: str | None) -> bool:
    return "calm" in parse(text).values()
