"""Every slice the hub runs labels its objects, so every print can skip one.

WHAT IS FORCED, AND WHERE. Two OrcaSlicer process keys, and what each actually does in Orca 2.4.2 (measured by slicing with and
without the forcing, and read in ``src/libslic3r/GCode.cpp`` at tag v2.4.2):

* ``exclude_object`` = 1 for Klipper-flavour machines. THIS is the one that matters on Klipper: it writes the
  ``EXCLUDE_OBJECT_DEFINE NAME= CENTER= POLYGON=`` header and the ``EXCLUDE_OBJECT_START/END`` markers round each
  object, without which ``EXCLUDE_OBJECT NAME=`` does nothing. Not written for other flavours (Orca ignores it there).
* ``gcode_label_objects`` = 1 for every printer. It writes the ``; printing object NAME id:N copy K`` comments. On a
  Bambu that comment is the only place an object's NAME appears: the label ids and ``M624`` skip markers themselves
  are written for every BBL slice regardless (``m_enable_exclude_object = true`` in the BBL header path).

WHAT THIS CHANGES TODAY, HONESTLY: less than it sounds. Orca's own default for ``gcode_label_objects`` is 1, and both Klipper
presets the hub uses (U1, SV08 Max) carry ``exclude_object`` = 1, so a plain slice of an STL for any of the three printers was
already labelled before this existed. The forcing is what keeps it so when something else says otherwise: a 3MF project's
embedded settings win over any key the hub's preset files do not carry (runner.py docstring), and 8 of 62 project files on the
user's Mac embed ``exclude_object`` = 0 (from Bambu Studio). Measured: a 3MF embedding both keys as 0, sliced for the A1
without the forcing, resolved ``gcode_label_objects`` = 0 and its objects had no names; with it, 1 and named. A Klipper printer
whose preset does not carry ``exclude_object`` would lose its whole object list to such a file.

They are written by ``runner.build_preset_files`` AFTER the customer's overrides, into the process file Orca reads.
The limits check, the plan card's diff and the job's "your changes" list are all computed in ``service.py`` from the
CUSTOMER's overrides before the slice runs, and the baseline and candidate slices both carry the forced value, so none
of them reports it as his change.

IF HE TURNED IT OFF. Labels stay on. Labelling costs a few comment lines and nothing in the print itself (no move, no
speed, no temperature changes), and it is the only thing that makes "skip this one" possible once the print is
running. So an explicit ``gcode_label_objects=0`` (or ``exclude_object=0`` on Klipper) is overruled, and the slice
result says so in a sentence rather than quietly not taking effect.

WHAT IS CHECKED AFTER THE SLICE (``check_gcode``). The finished file is read once, streaming, and the number of
labelled objects is compared with the number of objects that actually print. A mismatch is a WARNING in the slice
result, never a failed slice: a file without labels prints exactly as well as it always did, it just cannot skip.

MANY OBJECTS: WHAT THE LIMITS ARE. There is no object-count or line-length limit on the printer side:

* Klipper ``klippy/extras/virtual_sdcard.py`` (upstream and Snapmaker/u1-klipper alike) reads the file in 8192-byte
  chunks and carries the unfinished tail into the next chunk (``lines[0] = partial_input + lines[0]``), so a line of
  any length reaches ``gcode.run_script`` whole.
* ``klippy/extras/exclude_object.py`` ``cmd_EXCLUDE_OBJECT_DEFINE`` ``json.loads`` the POLYGON and appends the object to
  an unbounded list. Snapmaker's fork additionally rounds any polygon of more than 20 points to whole millimetres
  and drops repeated points; that is a reduction, not a limit.
* Moonraker ``file_manager/metadata.py`` only looks for ``EXCLUDE_OBJECT_DEFINE`` in the first 1 MiB to decide the
  file needs no object pre-processing; it reads nothing else from those lines.

The real limit is our OWN: ``print_files.OBJECT_SCAN_BYTES`` (8 MiB) reads the head of a kept G-code for its object
names, and the longest DEFINE line seen in a real file is 8,757 bytes, so roughly 900 such objects before the scan
stops short. ``check_gcode`` reports the longest DEFINE line and the bytes the header occupies, and warns past
``HEADER_WARN_BYTES``, so a plate that would outgrow it is said out loud instead of silently losing names.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

#: The keys forced on, and the value Orca's process files use for a true bool.
LABEL_KEY = "gcode_label_objects"
EXCLUDE_KEY = "exclude_object"
ON = "1"

#: Past this many bytes of EXCLUDE_OBJECT_DEFINE header, a warning is added (see the module docstring: our own head scan
#: reads 8 MiB; this leaves room for the thumbnails and header block Orca writes first).
HEADER_WARN_BYTES = 6 * 1024 * 1024

_OFF = {"0", "false", "no", "off", ""}


def _flavour(machine: Mapping[str, Any]) -> str:
    v = machine.get("gcode_flavor")
    v = v[0] if isinstance(v, list) and v else v
    return str(v or "").strip().lower()


def is_klipper(machine: Mapping[str, Any]) -> bool:
    return _flavour(machine) == "klipper"


def is_bambu(machine: Mapping[str, Any]) -> bool:
    """A Bambu Lab machine: Orca's own test is its vendor, which reaches a flattened preset as ``printer_model``."""
    v = machine.get("printer_model")
    v = v[0] if isinstance(v, list) and v else v
    return str(v or "").strip().lower().startswith("bambu lab")


def _is_off(v: Any) -> bool:
    v = v[0] if isinstance(v, list) and v else v
    return v is not None and str(v).strip().lower() in _OFF


def forced_keys(machine: Mapping[str, Any]) -> dict[str, str]:
    """The keys every slice for this machine carries, and their values."""
    out = {LABEL_KEY: ON}
    if is_klipper(machine):
        out[EXCLUDE_KEY] = ON
    return out


def apply(machine: Mapping[str, Any], process: dict[str, Any], overrides: Mapping[str, Any] | None = None) -> list[str]:
    """Write the forced keys into ``process`` (in place). -> sentences for the customer: one when he had explicitly
    turned labelling off, because that request is overruled (see the module docstring)."""
    notes: list[str] = []
    overruled = [k for k in forced_keys(machine) if k in (overrides or {}) and _is_off((overrides or {})[k])]
    for k, v in forced_keys(machine).items():
        process[k] = v
    if overruled:
        notes.append("I kept object labels on although this slice asked for them off. They change nothing in the "
                     "print itself, and they are what lets you skip one object if it fails while the rest carry on.")
    return notes


# ------------------------------------------------------------------------------------------ after the slice
_DEFINE = re.compile(rb"^EXCLUDE_OBJECT_DEFINE\s+NAME=(\S+)")
_START = re.compile(rb"^EXCLUDE_OBJECT_START\s+NAME=(\S+)")
_BBL_LABEL = re.compile(rb"^; start printing object, unique label id:\s*(\d+)")
_BBL_PRINTING = re.compile(rb"^; printing object (.+?) id:\d+ copy \d+\s*$")
_BBL_LIST = re.compile(rb"^; model label id:\s*([\d,\s]+)$")

#: Bambu's skip-object marker (``M624 <base64>``) is a 64-bit mask of the object's INDEX among the plate's label ids:
#: OrcaSlicer ``GCode::_encode_label_ids_to_base64`` (v2.4.2) sets ``1ull << index``, and gates the per-layer markers on
#: ``num_object_instances() <= g_max_label_object`` (64). Past 64 objects the shift wraps, measured on a 70-cube A1
#: slice: object 67 was given the same mask as object 3, so skipping one would skip both. Bambu Studio itself offers no
#: skip above 64. This is the one real object-count limit found, and it is Bambu's alone.
BAMBU_MAX_SKIPPABLE = 64


@dataclass
class LabelCheck:
    kind: str = "none"                  # "klipper" | "bambu" | "none"
    defined: list[str] = field(default_factory=list)      # EXCLUDE_OBJECT_DEFINE names, file order
    started: list[str] = field(default_factory=list)      # distinct EXCLUDE_OBJECT_START names, first-seen order
    label_ids: list[int] = field(default_factory=list)    # BBL: distinct unique label ids, first-seen order
    header_ids: list[int] = field(default_factory=list)   # BBL: the header's "; model label id:" list
    bbl_names: dict[int, str] = field(default_factory=dict)  # BBL: label id -> the "; printing object" name before it
    longest_define: int = 0
    define_bytes: int = 0

    @property
    def count(self) -> int:
        if self.kind == "klipper":
            return len(self.defined)
        if self.kind == "bambu":
            return len(self.label_ids)
        return 0

    def to_dict(self) -> dict[str, Any]:
        return {"kind": self.kind, "count": self.count, "defined": len(self.defined), "started": len(self.started),
                "label_ids": list(self.label_ids), "longest_define": self.longest_define,
                "define_bytes": self.define_bytes}


def scan(gcode: str | Path) -> LabelCheck:
    """Read the finished G-code once, line by line, for its object labels. An unreadable file reports nothing
    labelled, which the caller turns into a warning; it never raises."""
    c = LabelCheck()
    seen_start: set[bytes] = set()
    seen_ids: set[int] = set()
    pending: str | None = None          # the "; printing object NAME" line Orca writes just before a BBL label line
    try:
        with open(gcode, "rb") as f:
            for line in f:
                if line.startswith(b"EXCLUDE_OBJECT_"):
                    m = _DEFINE.match(line)
                    if m:
                        c.defined.append(m.group(1).decode("utf-8", "replace"))
                        n = len(line.rstrip(b"\r\n"))
                        c.longest_define = max(c.longest_define, n)
                        c.define_bytes += n + 1
                        continue
                    m = _START.match(line)
                    if m and m.group(1) not in seen_start:
                        seen_start.add(m.group(1))
                        c.started.append(m.group(1).decode("utf-8", "replace"))
                elif line.startswith(b"; printing object "):
                    m = _BBL_PRINTING.match(line.rstrip(b"\r\n"))
                    pending = m.group(1).decode("utf-8", "replace") if m else None
                elif line.startswith(b"; start printing object"):
                    m = _BBL_LABEL.match(line)
                    if m:
                        i = int(m.group(1))
                        if i not in seen_ids:
                            seen_ids.add(i)
                            c.label_ids.append(i)
                        if pending is not None:
                            c.bbl_names.setdefault(i, pending)
                    pending = None
                elif line.startswith(b"; model label id:") and not c.header_ids:
                    m = _BBL_LIST.match(line.rstrip(b"\r\n"))
                    if m:
                        c.header_ids = [int(x) for x in m.group(1).decode().replace(" ", "").split(",") if x]
    except OSError:
        pass
    c.kind = "klipper" if c.defined or c.started else ("bambu" if c.label_ids else "none")
    return c


def expected_instances(model: str | Path, plate_opts: Mapping[str, Any] | None = None) -> int | None:
    """How many objects the slice should print, read from the MODEL, which is the independent count the labels are
    checked against. None whenever it cannot be said for sure (a plate option that adds or drops objects on a 3MF, a
    multi-plate project with no plate map, an unreadable file): a guessed count would raise false alarms."""
    opts = dict(plate_opts or {})
    p = Path(model)
    suffix = p.suffix.lower()
    clones = opts.get("clone_objects")
    if any(opts.get(k) not in (None, "", 0, 1, "1") for k in ("repetitions",)) or opts.get("skip_objects"):
        return None
    if suffix in (".stl", ".obj", ".amf", ".step", ".stp"):
        if clones in (None, ""):
            return 1
        try:
            return sum(int(x) for x in str(clones).split(",") if x.strip())
        except ValueError:
            return None
    if suffix != ".3mf" or clones not in (None, ""):
        return None
    import zipfile
    try:
        with zipfile.ZipFile(p) as z:
            names = set(z.namelist())
            settings = z.read("Metadata/model_settings.config") if "Metadata/model_settings.config" in names else b""
            model_xml = z.read("3D/3dmodel.model") if "3D/3dmodel.model" in names else b""
    except (OSError, zipfile.BadZipFile, KeyError):
        return None
    plates = re.findall(rb"<plate>(.*?)</plate>", settings, re.S)
    if plates:
        want = int(opts.get("plate") or 0)
        if want == 0 and len(plates) > 1:
            return None                       # "every plate": the file reported is plate 1, but which plate is first?
        idx = max(want, 1) - 1
        if idx >= len(plates):
            return None
        return len(re.findall(rb"<model_instance>", plates[idx])) or None
    build = re.search(rb"<build[^>]*>(.*?)</build>", model_xml, re.S)
    if not build:
        return None
    return len(re.findall(rb"<item\b", build.group(1))) or None


def check_gcode(gcode: str | Path, machine: Mapping[str, Any], expected: int | None) -> tuple[LabelCheck, list[str]]:
    """-> (what the file carries, warnings for the customer). ``expected`` is the number of objects that print (from
    the plate), or None when that is not known; then only "labels missing altogether" can be said."""
    c = scan(gcode)
    warnings: list[str] = []
    klipper = is_klipper(machine)
    if klipper:
        if not c.defined:
            warnings.append("This file has no object list, so a single object cannot be skipped if it fails mid-print. "
                            "The print itself is unaffected.")
        else:
            if expected is not None and len(c.defined) < expected:
                warnings.append(f"Only {len(c.defined)} of the {expected} objects on this plate are labelled, so the "
                                "others cannot be skipped individually if one fails. The print itself is unaffected.")
            missing = set(c.defined) - set(c.started)
            if c.started and missing:
                warnings.append(f"{len(missing)} of the labelled objects have no start marker in the file, so "
                                "skipping one of those would do nothing. The print itself is unaffected.")
            if c.define_bytes > HEADER_WARN_BYTES:
                warnings.append(f"The object list in this file is {c.define_bytes // (1024 * 1024)} MB, large enough "
                                "that the hub may not read every object's name back from it.")
    elif is_bambu(machine):
        if not c.label_ids:
            warnings.append("This file has no object labels, so a single object cannot be skipped if it fails "
                            "mid-print. The print itself is unaffected.")
        elif expected is not None and len(c.label_ids) < expected:
            warnings.append(f"Only {len(c.label_ids)} of the {expected} objects on this plate are labelled, so the "
                            "others cannot be skipped individually if one fails. The print itself is unaffected.")
        shared = len(c.header_ids) - len(set(c.header_ids))
        if shared > 0:
            # Measured on a real 84-object A1 plate: Orca 2.4.2 gave two pairs of objects the SAME label id, so 84
            # objects carried 82 labels. Skipping one of a pair would skip both.
            warnings.append(f"Some objects on this plate share a label with another ({shared} duplicate"
                            f"{'s' if shared > 1 else ''}), so skipping one of them would skip its twin too.")
        if len(c.label_ids) > BAMBU_MAX_SKIPPABLE:
            warnings.append(f"This plate has {len(c.label_ids)} objects. A Bambu printer can skip single objects only "
                            f"on plates of up to {BAMBU_MAX_SKIPPABLE}, so none of these can be skipped individually. "
                            "The print itself is unaffected.")
    return c, warnings
