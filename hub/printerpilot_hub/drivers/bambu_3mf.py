"""The ``.gcode.3mf`` project package a Bambu printer prints from, built around a sliced plate.

READ OFF THE MACHINE, NOT OFF A WIKI. Every member name, relationship type and content type below was taken
from ``/model/3DBenchy by Creative Tool.gcode.3mf``, fetched over FTPS from a Bambu A1. That file is
one the printer SHIPS and can print, which makes it the only template on hand that is known to be acceptable
to this firmware. ``tests/fixtures/bambu_a1_benchy_reduced.gcode.3mf`` is that same archive with its 1.4 MB
plate G-code swapped for twelve lines and every other member byte-identical, and ``test_bambu_send.py`` holds
this builder against it member by member. That is the discipline
a stub that accepts what the device refuses requires: the shape under test is the printer's own, not one
this file invented.

THE MODEL PART IS A STUB, AND THAT IS THE FINDING THAT MAKES THIS TRACTABLE. In the real file
``3D/3dmodel.model`` carries ``<resources/>`` and ``<build/>`` BOTH EMPTY -- there is no geometry in
a Bambu project file at all. The printer prints ``Metadata/plate_1.gcode``; the rest of the archive
only tells it what that G-code is. So wrapping a sliced plate needs no mesh, no conversion and no
geometry library. It needs the right member names.

WHY THIS LIVES IN THE DRIVER AND NOT IN THE SLICER. ``slicer/runner.py`` writes ``plate_N.gcode``
for every family and knows nothing about any of them, and the queue's pre-flight checks read that
G-code directly (``preflight.run(path, drv, printer)``). Moving the wrap into the slicer would hand
the queue an archive its own checks cannot read, to serve one family. What a printer wants its file
to LOOK like is the driver's business, so the wrap happens on the way out.

WHAT IS DELIBERATELY NOT COPIED from the real file: ``Metadata/project_settings.config`` (41 KB of
Bambu Studio's own preset dump), ``machine_settings_1.config``, ``filament_settings_1.config``,
``cut_information.xml``, ``top_1.png`` and ``pick_1.png``. None is referenced by
``model_settings.config`` or by either ``.rels``, so nothing in the package points at them. Writing
a plausible-looking ``project_settings.config`` would mean inventing several hundred preset values
and asserting they describe the slice, which is the kind of claim that reads as data and is a guess.
A member this builder cannot fill honestly is left out.

AND NO THUMBNAIL, WHICH WAS WRITTEN AND THEN REMOVED RATHER THAN LEFT IN. The A1's own file carries
``plate_1.png`` and ``plate_1_small.png`` and names them in four relationships, so copying that looked
obviously right. It is unreachable: a Bambu-flavoured G-code embeds NO ``; thumbnail begin`` block, measured
at zero blocks in both a real PrinterPilot A1 slice and Bambu Studio's own A1 G-code read off the printer.
Bambu renders those pictures in its GUI and writes them straight into the archive, and the hub slices
headless. So the branch could never have run, and a branch that cannot run is worse than an absent feature: it
reads as covered. ``thumbnails.from_gcode`` is the function to reach for if a picture ever becomes available
here. The cost is a generic icon on the printer's own screen, and nothing else.
"""
from __future__ import annotations

import hashlib
import json
import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


from ..slicer.runner import parse_gcode_metrics

#: The member the printer runs, and the value `project_file`'s `param` carries. One plate per
#: package: the hub sends a plate, never a multi-plate project, so `plate_1` is not a default that
#: something else might override -- it is the only plate there is.
PLATE_GCODE = "Metadata/plate_1.gcode"

#: Bytes copied verbatim from the A1's own file. `gcode` -> `text/x.gcode` is Bambu's own content
#: type and is not a registered one, which is exactly why it is copied rather than composed.
CONTENT_TYPES = b"""<?xml version="1.0" encoding="UTF-8"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
 <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
 <Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>
 <Default Extension="png" ContentType="image/png"/>
 <Default Extension="gcode" ContentType="text/x.gcode"/>
</Types>"""

#: The relationship that tells the firmware which member is the G-code. Copied verbatim; the type
#: URI is Bambu's own vendor namespace and a typo in it is not something a test of ours would notice.
MODEL_SETTINGS_RELS = b"""<?xml version="1.0" encoding="UTF-8"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
 <Relationship Target="/Metadata/plate_1.gcode" Id="rel-1" Type="http://schemas.bambulab.com/package/2021/gcode"/>
</Relationships>"""

#: Orca's `curr_bed_type` enum (hub's own `slicer/data/orca-schema-v2.4.2.facts.json`) mapped to the
#: token Bambu writes in `plate_1.json`.
#:
#: ONE of these is verified end to end: the A1's own Benchy file pairs
#: `curr_bed_type = Textured PEI Plate` in its G-code with `"bed_type":"textured_plate"` in its
#: `plate_1.json`. The other three token SPELLINGS are corroborated locally rather than guessed --
#: `cool_plate_temp`, `eng_plate_temp` and `hot_plate_temp` are setting keys present in Orca's
#: installed resources, so the stems are Bambu's and not ours.
#:
#: `Textured Cool Plate` and `Supertack Plate` are in Orca's enum and are ABSENT here on purpose.
#: Nothing on this machine says what Bambu calls them, and `bed_type` is read by Bambu Studio when
#: it reopens the project rather than by the printer deciding how to print. A missing key is a thing
#: the reader can see it was not told; a wrong one is a thing it believes. See `plate_json`.
BED_TYPES = {
    "cool plate": "cool_plate",
    "engineering plate": "eng_plate",
    "high temp plate": "hot_plate",
    "textured pei plate": "textured_plate",
}

_HEAD_BYTES = 1 << 16
#: A single-filament package. The A1 is a single-extruder machine and the hub slices it with one
#: filament preset, so this is the shape every PrinterPilot slice of it produces.
MAX_FILAMENTS = 1


class PackageError(Exception):
    """The G-code cannot be wrapped, with a sentence for the customer and one for the log."""

    def __init__(self, reason: str, fix: str = "") -> None:
        super().__init__(reason)
        self.reason, self.fix = reason, fix


@dataclass
class PlateObject:
    """One object on the plate, as Bambu's skip-object feature names it. ``id`` is the G-code's own
    ``unique label id`` (OrcaSlicer ``get_labeled_id()``), which is the number the firmware's
    ``skip_objects`` command and ``s_obj`` report both carry. ``bbox`` is [x0, y0, x1, y1] of every
    extruding move made while that label was open, so it is the footprint over ALL layers."""

    id: int
    name: str
    bbox: list[float] | None = None

    @property
    def area(self) -> float:
        """The bounding box's area. Bambu Studio writes the footprint's real area here; the G-code does not carry
        it, so this is an upper bound, said plainly rather than passed off as the same number."""
        if not self.bbox:
            return 0.0
        return round((self.bbox[2] - self.bbox[0]) * (self.bbox[3] - self.bbox[1]), 3)


@dataclass
class PlateFacts:
    """What the sliced G-code says about itself. Every field is None or empty when the G-code did
    not say, and nothing here is inferred from anything else -- a package built from a file that
    named no colour carries no colour, rather than a black one."""

    nozzle_diameter: float | None = None
    bed_type: str | None = None
    filament_colours: list[str] = field(default_factory=list)
    filament_types: list[str] = field(default_factory=list)
    predicted_time_s: int | None = None
    filament_g: float | None = None
    filament_mm: list[float] = field(default_factory=list)
    layer_count: int | None = None
    layer_height: float | None = None
    #: The plate's labelled objects, in label-id order. Empty when the G-code labels none.
    objects: list[PlateObject] = field(default_factory=list)

    @property
    def skippable(self) -> bool:
        """Whether the printer's skip-object feature can address these objects: more than one, and no more than
        Bambu's 64 (``slicer.object_labels.BAMBU_MAX_SKIPPABLE`` says why)."""
        from ..slicer.object_labels import BAMBU_MAX_SKIPPABLE
        return 1 < len(self.objects) <= BAMBU_MAX_SKIPPABLE

    @property
    def filament_count(self) -> int:
        """How many filaments the plate USES. The G-code's `filament_colour` header lists every slot
        in the profile and not the ones in play -- the A1's own Benchy G-code reads
        `#FFFFFF;#7A7A7A;#000000` for a one-colour print -- so the count comes from the per-filament
        LENGTHS in the footer, which are zero for a slot the plate never touches. With no footer
        (Bambu Studio's own flavour writes none) a plate is taken to use one filament, because that
        is what the hub's slicer produces and a wrong count here is a wrong AMS mapping."""
        used = [mm for mm in self.filament_mm if mm > 0]
        return len(used) or 1


def _header_value(head: str, key: str) -> str | None:
    m = re.search(rf"^;\s*{re.escape(key)}\s*=\s*(.+?)\s*$", head, re.M)
    return m.group(1) if m else None


def _tail_value(gcode: Path, key: str, length: int = 1 << 20) -> str | None:
    """A ``; key = value`` from the config block Orca writes at the END of the file."""
    try:
        with gcode.open("rb") as fh:
            fh.seek(0, 2)
            size = fh.tell()
            fh.seek(max(0, size - length))
            tail = fh.read().decode("utf-8", "replace")
    except OSError:
        return None
    return _header_value(tail, key)


_LABEL_START = b"; start printing object, unique label id: "
_LABEL_STOP = b"; stop printing object, unique label id: "
_PRINTING = re.compile(rb"^; printing object (.+?) id:\d+ copy \d+\s*$")


def read_objects(gcode: Path) -> list[PlateObject]:
    """Every labelled object in a Bambu-flavour G-code: its label id, its name and the footprint of its extrusions.

    ONE STREAMING PASS, line by line, holding nothing but the running boxes: a plate reaches 149 MB on this printer's
    card. Measured on this Mac: 4.4 s for a real 92 MB, 82-object A1 slice and 4.2 s for 127 MB with no labels, so
    roughly 4 s per 100 MB added to `wrap`, with no growth in memory. The name is the ``; printing object NAME id:N
    copy K`` comment Orca writes on the line before each label (it needs ``gcode_label_objects``, which the hub forces
    on for every slice); a label with no such comment is named by its id. Never raises for a bad file: no file, no
    objects."""
    try:
        with gcode.open("rb") as fh:
            return _read_objects(fh)
    except OSError:
        return []


def _read_objects(fh: Any) -> list[PlateObject]:
    boxes: dict[int, list[float]] = {}
    names: dict[int, str] = {}
    order: list[int] = []
    cur: int | None = None
    pending: str | None = None
    x = y = 0.0
    for line in fh:
        c0 = line[:1]
        if c0 == b"G":
            if not (line.startswith(b"G1 ") or line.startswith(b"G0 ") or line.startswith(b"G2 ")
                    or line.startswith(b"G3 ")):
                continue
            nx, ny, e = x, y, 0.0
            for w in line.split(b";", 1)[0].split()[1:]:
                k = w[:1]
                try:
                    if k == b"X":
                        nx = float(w[1:])
                    elif k == b"Y":
                        ny = float(w[1:])
                    elif k == b"E":
                        e = float(w[1:])
                except ValueError:
                    pass
            if cur is not None and e > 0:
                b = boxes.get(cur)
                if b is None:
                    boxes[cur] = [min(x, nx), min(y, ny), max(x, nx), max(y, ny)]
                else:
                    b[0] = min(b[0], x, nx); b[1] = min(b[1], y, ny)
                    b[2] = max(b[2], x, nx); b[3] = max(b[3], y, ny)
            x, y = nx, ny
        elif c0 == b";":
            if line.startswith(_LABEL_START):
                try:
                    cur = int(line[len(_LABEL_START):].strip())
                except ValueError:
                    cur = None
                    continue
                if cur not in names:
                    order.append(cur)
                    names[cur] = pending or str(cur)
                pending = None
            elif line.startswith(_LABEL_STOP):
                cur = None
            elif line.startswith(b"; printing object "):
                m = _PRINTING.match(line.rstrip(b"\r\n"))
                pending = m.group(1).decode("utf-8", "replace") if m else None
    # NOT closed on `M625`: Orca also brackets each layer's timelapse block in M624/M625 while an object is open
    # (seen in a real A1 slice), so only the `; stop printing object` comment ends an object.
    return [PlateObject(i, names[i], [round(v, 3) for v in boxes[i]] if i in boxes else None)
            for i in sorted(order)]


def read_plate_facts(gcode: Path) -> PlateFacts:
    """Read the plate's own description out of a sliced G-code file. Reads the first 64 KB plus what
    `parse_gcode_metrics` reads; never loads the whole file, which can be a gigabyte.

    The four metrics come from `slicer.runner.parse_gcode_metrics` rather than from a second parser
    here. That function already carries a measured fact this one would have to rediscover: a
    Bambu-flavoured G-code writes NO footer time, and its only estimate is the
    `total estimated time:` half of one header line.
    """
    with gcode.open("rb") as fh:
        head = fh.read(_HEAD_BYTES).decode("utf-8", "replace")
    facts = PlateFacts()

    nozzle = _header_value(head, "nozzle_diameter")
    if nozzle:
        try:
            facts.nozzle_diameter = float(nozzle.split(",")[0].split(";")[0])
        except ValueError:
            facts.nozzle_diameter = None
    bed = _header_value(head, "curr_bed_type")
    if bed:
        facts.bed_type = BED_TYPES.get(bed.strip().casefold())
    colours = _header_value(head, "filament_colour")
    if colours:
        facts.filament_colours = [c.strip() for c in colours.split(";") if c.strip()]
    types = _header_value(head, "filament_type")
    if types:
        facts.filament_types = [t.strip() for t in types.split(";") if t.strip()]

    lh = _header_value(head, "layer_height")
    facts.objects = read_objects(gcode)
    if lh is None:
        lh = _tail_value(gcode, "layer_height")
    try:
        facts.layer_height = float(lh) if lh is not None else None
    except ValueError:
        facts.layer_height = None

    metrics = parse_gcode_metrics(gcode)
    facts.predicted_time_s = metrics.get("predicted_time_s")
    facts.filament_g = metrics.get("filament_g")
    facts.layer_count = metrics.get("layer_count")
    facts.filament_mm = list(metrics.get("filament_mm_per_filament") or [])
    return facts


def plate_json(facts: PlateFacts) -> bytes:
    """`Metadata/plate_1.json`, in the shape of the A1's own.

    `bbox_all` and `bbox_objects` -- the footprint of each object, which the skip-objects picker
    draws over -- are written when the G-code labels its objects (`read_objects` measures them from
    the extrusions). `is_seq_print` is absent rather than asserted false.
    """
    n = facts.filament_count
    out: dict[str, Any] = {
        "filament_colors": facts.filament_colours[:n],
        "filament_ids": list(range(n)),
        "first_extruder": 0,
        "version": 2,
    }
    # THE SKIP-OBJECT MAP. `bbox_objects` in the shape of a Bambu Studio file
    # (`~/Documents/PrinterPilot/bambu_plate_cute_macaroon_no_key_plate_1.gcode.3mf`): id, name, bbox
    # [x0, y0, x1, y1], area, layer_height. The id is the G-code's label id, the same number `slice_info`
    # writes as `identify_id`, so the two members and the G-code agree by construction.
    boxed = [o for o in facts.objects if o.bbox]
    if boxed:
        out["bbox_objects"] = [{"id": o.id, "name": o.name, "bbox": o.bbox, "area": o.area,
                                **({"layer_height": facts.layer_height} if facts.layer_height else {})}
                               for o in boxed]
        out["bbox_all"] = [min(o.bbox[0] for o in boxed), min(o.bbox[1] for o in boxed),
                           max(o.bbox[2] for o in boxed), max(o.bbox[3] for o in boxed)]
    if facts.bed_type:
        out["bed_type"] = facts.bed_type
    if facts.nozzle_diameter is not None:
        out["nozzle_diameter"] = facts.nozzle_diameter
    return json.dumps(out, separators=(",", ":"), sort_keys=True).encode()


def _xml_attr(value: str) -> str:
    return (value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;"))


def slice_info(facts: PlateFacts) -> bytes:
    """`Metadata/slice_info.config`, in the shape of the A1's own: a `prediction` in SECONDS, a
    `weight` in grams and one `<filament>` per filament the plate uses.

    `X-BBL-Client-Type` is `slicer` in the A1's own file and stays `slicer` here, because that is
    what produced the G-code. The VERSION is PrinterPilot's own rather than a Bambu Studio version
    copied from the template: claiming to be a Bambu Studio build we are not is the kind of small
    lie that makes a later bug report unreadable.
    """
    rows = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        "<config>",
        "  <header>",
        '    <header_item key="X-BBL-Client-Type" value="slicer"/>',
        '    <header_item key="X-BBL-Client-Name" value="PrinterPilot"/>',
        "  </header>",
        "  <plate>",
        '    <metadata key="index" value="1"/>',
        '    <metadata key="timelapse_type" value="0"/>',
    ]
    if facts.predicted_time_s is not None:
        rows.append(f'    <metadata key="prediction" value="{int(facts.predicted_time_s)}"/>')
    if facts.filament_g is not None:
        rows.append(f'    <metadata key="weight" value="{facts.filament_g}"/>')
    # One `<object>` per labelled object, as Bambu Studio writes them: the firmware's skip-object
    # list. `label_object_enabled` says whether the plate can be skipped at all -- true only for
    # 2..64 objects (`PlateFacts.skippable`); the reference file says "false" for its one object.
    if facts.objects:
        rows.append(f'    <metadata key="label_object_enabled" value="{"true" if facts.skippable else "false"}"/>')
    for o in facts.objects:
        rows.append(f'    <object identify_id="{o.id}" name="{_xml_attr(o.name)}" skipped="false" />')
    for i in range(facts.filament_count):
        colour = facts.filament_colours[i] if i < len(facts.filament_colours) else ""
        ftype = facts.filament_types[i] if i < len(facts.filament_types) else ""
        used = facts.filament_mm[i] if i < len(facts.filament_mm) else None
        bits = [f'id="{i + 1}"', f'type="{_xml_attr(ftype)}"', f'color="{_xml_attr(colour)}"']
        if used is not None:
            bits.append(f'used_m="{round(used / 1000, 2)}"')
        if facts.filament_g is not None and facts.filament_count == 1:
            bits.append(f'used_g="{facts.filament_g}"')
        rows.append("    <filament " + " ".join(bits) + " />")
    rows += ["  </plate>", "</config>", ""]
    return "\n".join(rows).encode()


#: `Metadata/model_settings.config`: the member that names the G-code, and the only one the
#: firmware needs in order to find it.
#:
#: `thumbnail_file`, `top_file` and `pick_file` are in the A1's own copy and are absent here, each
#: because it points at a member this builder does not write (see the module docstring on
#: thumbnails): a pointer to a member that is not in the archive is worse than no pointer.
#: `pattern_bbox_file` IS kept, because `plate_1.json` IS written -- it is the one of the four whose
#: target exists. What that JSON omits is the bounding boxes themselves, which is `plate_json`'s
#: business and not this pointer's.
MODEL_SETTINGS = b"""<?xml version="1.0" encoding="UTF-8"?>
<config>
  <plate>
    <metadata key="plater_id" value="1"/>
    <metadata key="plater_name" value=""/>
    <metadata key="locked" value="false"/>
    <metadata key="gcode_file" value="Metadata/plate_1.gcode"/>
    <metadata key="pattern_bbox_file" value="Metadata/plate_1.json"/>
  </plate>
</config>
"""

#: `3D/3dmodel.model`. Empty `<resources/>` and `<build/>`, exactly as the A1's own file has them:
#: a Bambu project file carries no geometry, and this member is what proves it. `Application` says
#: PrinterPilot rather than a Bambu Studio version copied off the template -- claiming to be a
#: build we are not is the small lie that makes a later bug report unreadable.
MODEL_PART = b"""<?xml version="1.0" encoding="UTF-8"?>
<model unit="millimeter" xml:lang="en-US" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02" xmlns:slic3rpe="http://schemas.slic3r.org/3mf/2017/06" xmlns:p="http://schemas.microsoft.com/3dmanufacturing/production/2015/06" requiredextensions="p">
 <metadata name="Application">PrinterPilot</metadata>
 <metadata name="BambuStudio:3mfVersion">1</metadata>
 <resources>
 </resources>
 <build/>
</model>
"""

#: `_rels/.rels`. The A1's own file names `/Metadata/plate_1.png` in three further relationships;
#: those are absent because the picture is (module docstring). Pointing a relationship at a member
#: we did not write would make the package internally inconsistent, which is a defect a printer is
#: entitled to refuse over.
PACKAGE_RELS = b"""<?xml version="1.0" encoding="UTF-8"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
 <Relationship Target="/3D/3dmodel.model" Id="rel-1" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>
</Relationships>
"""


def printer_model_id(path: Path) -> str | None:
    """``printer_model_id`` from a project's ``Metadata/slice_info.config``: the value ("" when blank), or None when the
    project has no such key (the hub's own wrapper writes none, and the A1 prints those). Unreadable -> None."""
    try:
        with zipfile.ZipFile(path) as z:
            info = z.read("Metadata/slice_info.config")
    except (KeyError, zipfile.BadZipFile, OSError):
        return None
    m = re.search(rb'<metadata\s+key="printer_model_id"\s+value="([^"]*)"', info)
    return m.group(1).decode("utf-8", "replace").strip() if m else None


def model_id_problem(path: Path, expected: set[str], printer_name: str) -> PackageError | None:
    """WHY THE PRINTER WOULD REFUSE THIS PROJECT FOR ITS MODEL ID, or None (H3C).

    A Bambu Studio 2.09 CLI slice of a project first set up for another printer came out with ``printer_model_id`` ""
    and the H3C refused it at the start: 0502-4014, "The slice file is incomplete ... please re-slice". Setting it to
    N10 fixed it. So a project that NAMES a model id must name this printer's (``expected``, its Bambu Studio codes);
    a blank one is refused outright. A project with no such key at all is the hub's own wrapper and is left alone."""
    got = printer_model_id(path)
    if got is None:
        return None
    if not got:
        return PackageError(f"This file does not say which printer it was sliced for, so the {printer_name} would "
                            "refuse it at the start (\"the slice file is incomplete\").",
                            "Slice it again for this printer. Nothing was sent.")
    if expected and got not in expected:
        return PackageError(f"This file was sliced for a different printer (model {got}), so the {printer_name} would "
                            "refuse it.", "Slice it again for this printer. Nothing was sent.")
    return None


def looks_like_a_bambu_project(path: Path) -> bool:
    """Whether this file is ALREADY a Bambu project with a plate G-code inside it.

    Asked of the contents and never of the name, because a name is what the customer typed. A file the user
    exported from Bambu Studio and dropped in the queue must be sent as it is: re-wrapping an archive in
    another archive would send the printer a project whose `plate_1.gcode` is a zip. A file that is not a
    readable zip is not a project, which is an answer and not an error -- `wrap` then treats it as plain
    G-code, and the printer is the one that judges it.
    """
    try:
        with zipfile.ZipFile(path) as z:
            names = set(z.namelist())
    except (zipfile.BadZipFile, OSError):
        return False
    return any(n.startswith("Metadata/plate_") and n.endswith(".gcode") for n in names)


def wrap(gcode: Path, dest: Path, *, facts: PlateFacts | None = None) -> PlateFacts:
    """Write `gcode` into `dest` as a Bambu `.gcode.3mf`. Returns the facts the package was built
    from, so the caller can say what it sent without reading the archive back.

    Refuses a plate using more than `MAX_FILAMENTS` filaments. That is NOT a judgement about what the
    printer can do -- an A1 with an AMS prints four colours and the user's does -- it is this builder
    declining to GUESS which spool each colour should come from. Getting that wrong prints the whole
    plate in the wrong colour for hours (a wrong-colour print
    can cost hours). The refusal
    names the route that works today.
    """
    facts = facts or read_plate_facts(gcode)
    if facts.filament_count > MAX_FILAMENTS:
        raise PackageError(
            f"This plate uses {facts.filament_count} filaments, and PrinterPilot can only tell the "
            f"printer which spool to use when there is one.",
            "Send a single-colour plate from here, or start this one from Bambu Studio or Bambu "
            "Handy, which choose the spools themselves. Nothing was sent.")
    try:
        with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("[Content_Types].xml", CONTENT_TYPES)
            z.writestr("_rels/.rels", PACKAGE_RELS)
            z.writestr("3D/3dmodel.model", MODEL_PART)
            z.writestr("Metadata/model_settings.config", MODEL_SETTINGS)
            z.writestr("Metadata/_rels/model_settings.config.rels", MODEL_SETTINGS_RELS)
            z.writestr("Metadata/plate_1.json", plate_json(facts))
            z.writestr("Metadata/slice_info.config", slice_info(facts))
            # Streamed a megabyte at a time and hashed on the way past: a sliced plate reaches 149 MB on this
            # printer's own card, and reading one into memory to checksum it would make the hub's footprint a
            # function of the customer's model. Measured on a 158 MB plate: 1.9 s, and peak RSS 4 MB above the
            # baseline before the call, so the cost does not scale with the file. Anything here that grows that
            # -- a `read()`, a second pass to checksum -- is the regression this comment exists to prevent.
            digest = hashlib.md5()  # noqa: S324 -- Bambu's own checksum member, not a security claim
            with z.open(PLATE_GCODE, "w") as out, gcode.open("rb") as src:
                while chunk := src.read(1 << 20):
                    digest.update(chunk)
                    out.write(chunk)
            z.writestr(PLATE_GCODE + ".md5", digest.hexdigest().upper().encode())
    except OSError as e:
        dest.unlink(missing_ok=True)
        raise PackageError(f"The hub could not build the project file for this print: {e}",
                           "Check the hub's disk has room and try again. Nothing was sent.") from e
    return facts


# ---- READING A PROJECT BACK: the object map of a job the A1 is printing ---------------------------------
_SI_PLATE = re.compile(rb"<plate>(.*?)</plate>", re.S)
_SI_INDEX = re.compile(rb'<metadata\s+key="index"\s+value="(\d+)"')
_SI_OBJECT = re.compile(rb"<object\b([^>]*?)/?>")
_ATTR = re.compile(rb'(\w+)="([^"]*)"')


def _unxml(b: bytes) -> str:
    return (b.decode("utf-8", "replace").replace("&quot;", '"').replace("&lt;", "<").replace("&gt;", ">")
            .replace("&amp;", "&"))


class ObjectMapError(Exception):
    """The project's own descriptions of its objects disagree, so no object map can be trusted. ``reason`` is a
    sentence for the customer: the app shows it instead of a skip picker."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def _listed_objects(info: bytes, plate: int) -> list[PlateObject]:
    listed: list[PlateObject] = []
    for block in _SI_PLATE.findall(info):
        m = _SI_INDEX.search(block)
        if m and int(m.group(1)) != plate:
            continue
        for attrs in _SI_OBJECT.findall(block):
            a = {k.decode(): _unxml(v) for k, v in _ATTR.findall(attrs)}
            try:
                listed.append(PlateObject(int(a["identify_id"]), a.get("name") or a["identify_id"]))
            except (KeyError, ValueError):
                continue
    return listed


def _plate_boxes(pj: Any) -> dict[int, list[float]]:
    boxes: dict[int, list[float]] = {}
    for o in (pj.get("bbox_objects") or []) if isinstance(pj, dict) else []:
        try:
            boxes[int(o["id"])] = [float(v) for v in o["bbox"]][:4]
        except (KeyError, TypeError, ValueError):
            continue
    return boxes


def _rebuild_from_labels(listed: list[PlateObject], from_gcode: list[PlateObject]) -> list[PlateObject]:
    """The slice_info objects, each given the footprint the G-code's own label for that id extruded.

    ONE PLATE MAP FOOTPRINT FOR TWELVE STOCKINGS (A1). The user's Xmas_Slippers_94pc_x12_A1 was 12 build items of ONE object,
    sliced by Bambu Studio 02.09.01.70: `slice_info` lists 12 objects (identify_id 85, 9..19) and the G-code labels 12, each with
    its own M624 bit, but `plate_1.json` has ONE `bbox_objects` entry (id 48, the whole plate), so Bambu Handy said "Skipping
    objects is unavailable". The label ids ARE the identify_ids the firmware skips by, so when the two sets agree exactly, each
    object's footprint is measured from its own extrusions. When they do NOT agree there is no telling which part is which, and
    that is a refusal in words, never a guessed map."""
    want = {o.id for o in listed}
    got = {o.id: o for o in from_gcode if o.bbox}
    if set(got) != want:
        only_list = sorted(want - set(got))
        only_code = sorted(set(got) - want)
        raise ObjectMapError(
            f"This file names {len(want)} objects for the printer, but its G-code marks out "
            f"{len(got)} with different numbers"
            + (f" (listed but not in the G-code: {', '.join(map(str, only_list[:6]))})" if only_list else "")
            + (f" (in the G-code but not listed: {', '.join(map(str, only_code[:6]))})" if only_code else "")
            + ", so PrinterPilot cannot tell which part is which and will not offer to skip one. "
              "Slice it again with each copy added as its own object.")
    return [PlateObject(o.id, o.name, got[o.id].bbox) for o in listed]


def object_map(path: Path, plate: int = 1) -> tuple[list[PlateObject], str]:
    """The labelled objects of plate ``plate`` in a ``.gcode.3mf``, read-only, and where their footprints came from:

    1. ``Metadata/slice_info.config`` ``<object identify_id= name= />`` -- the firmware's own skip list (Bambu Studio
       writes it; so does ``wrap``);
    2. ``Metadata/plate_N.json`` ``bbox_objects`` -- each object's footprint, by the same id. Used ONLY when it has one
       for EVERY listed object (source ``plate_json``);
    3. otherwise the plate G-code's own labels, streamed through ``read_objects``: as they are when nothing is listed
       (``gcode``), or matched one-to-one to the listed ids (``gcode_labels``, see ``_rebuild_from_labels``).

    Empty when the project labels nothing. Raises ``ObjectMapError`` when the list and the labels disagree; never
    raises for an unreadable file (empty)."""
    import zipfile
    if not zipfile.is_zipfile(path):
        # The hub kept the plain plate G-code it sliced (print_files.capture), not the package it wrapped round it.
        return read_objects(path), "gcode"
    try:
        with zipfile.ZipFile(path) as z:
            members = set(z.namelist())
            info = z.read("Metadata/slice_info.config") if "Metadata/slice_info.config" in members else b""
            pj_name = f"Metadata/plate_{plate}.json"
            pj = json.loads(z.read(pj_name)) if pj_name in members else {}
            listed = _listed_objects(info, plate)
            ids = [o.id for o in listed]
            dupes = sorted({i for i in ids if ids.count(i) > 1})
            if dupes:
                # Two objects answering to one id: a skip of that id would remove both (review).
                raise ObjectMapError(
                    f"This file gives the same number to more than one object ({', '.join(map(str, dupes[:6]))}), "
                    "so a skip could remove more than the part you chose. PrinterPilot will not offer to skip one.")
            boxes = _plate_boxes(pj)
            if listed and all(o.id in boxes for o in listed):
                for o in listed:
                    o.bbox = boxes[o.id]
                return listed, "plate_json"
            g_name = f"Metadata/plate_{plate}.gcode"
            from_gcode: list[PlateObject] = []
            if g_name in members:
                with z.open(g_name) as fh:
                    from_gcode = _read_objects(fh)
    except (OSError, zipfile.BadZipFile, ValueError, KeyError):
        return [], "none"
    if not listed:
        return from_gcode, "gcode"
    if not from_gcode:
        if len(listed) < 2:
            return listed, "none"
        raise ObjectMapError(
            f"This file names {len(listed)} objects, but neither its plate map nor its G-code says where each one is, "
            "so PrinterPilot cannot show them or offer to skip one.")
    return _rebuild_from_labels(listed, from_gcode), "gcode_labels"


def objects_from_project(path: Path, plate: int = 1) -> list[PlateObject]:
    """``object_map`` without the source, and with a disagreeing file read as labelling nothing. Never raises."""
    try:
        return object_map(path, plate)[0]
    except ObjectMapError:
        return []


def repair_plate_json(project: Path, plate: int = 1) -> int:
    """Give every listed object its own footprint in ``Metadata/plate_N.json`` when the slicer wrote fewer (Bambu
    Studio does, for copies made as build items of ONE object -- `_rebuild_from_labels`). Every other member is copied
    byte for byte; the plate G-code and its md5 are untouched. -> how many footprints were written (0: nothing to do).
    Raises ``ObjectMapError`` when the list and the labels disagree, and leaves the file as it was."""
    import os
    import zipfile
    objs, source = object_map(project, plate)
    if source != "gcode_labels":
        return 0
    pj_name = f"Metadata/plate_{plate}.json"
    with zipfile.ZipFile(project) as z:
        pj = json.loads(z.read(pj_name)) if pj_name in z.namelist() else {}
    if not isinstance(pj, dict):
        pj = {}
    lh = next((o.get("layer_height") for o in pj.get("bbox_objects") or [] if isinstance(o, dict)
               and o.get("layer_height")), None)
    pj["bbox_objects"] = [{"id": o.id, "name": o.name, "bbox": o.bbox, "area": o.area,
                           **({"layer_height": lh} if lh else {})} for o in objs]
    pj["bbox_all"] = [min(o.bbox[0] for o in objs), min(o.bbox[1] for o in objs),
                      max(o.bbox[2] for o in objs), max(o.bbox[3] for o in objs)]
    new = json.dumps(pj, separators=(",", ":"), sort_keys=True).encode()
    tmp = project.with_suffix(".plate-tmp")
    try:
        with zipfile.ZipFile(project) as src, zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as dst:
            names = src.namelist()
            for item in src.infolist():
                if item.filename == pj_name:
                    dst.writestr(item, new)
                else:
                    with src.open(item) as fi, dst.open(item, "w") as fo:
                        while chunk := fi.read(1 << 20):
                            fo.write(chunk)
            if pj_name not in names:
                dst.writestr(pj_name, new)
        os.replace(tmp, project)
    finally:
        tmp.unlink(missing_ok=True)
    return len(objs)
