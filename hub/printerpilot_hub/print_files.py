"""EVERY PRINT KEEPS ITS FILES, WHOEVER STARTED IT.

THE RULE: for every print the hub sees, on any printer, the hub keeps

  * the G-code that printed (Bambu: the job 3MF), in the Library's hidden store, fetched READ-ONLY from the printer
    when nobody handed it over, and
  * the model it was made from, when one is known, as a Library entry,

and the two are LINKED, so Print details, Slicer settings, CAD options and Open in Make work for a print no matter
who sent it.

HOW EACH HALF ARRIVES, most exact first:

  1. HANDED OVER at upload time. Something on this Mac that uploads to a printer (``u1_prep.py``, the hub's own queue)
     drops a note in the INBOX (``<data>/print_files_inbox/*.json``: the G-code, the model, the printer, the name it
     was stored under). The link is exact: ``how = "import"``.
  2. FETCHED from the printer: Moonraker's ``GET /server/files/gcodes/<name>`` for any file it lists, a Bambu's job 3MF over FTPS
     through the driver's own ``fetch_job_file``, mid-print too (it used to wait for the print to end because the A1 needed 530 s
     for a 39 MB job). One download at a time, hub-wide, in the background, with progress.
  3. LINKED after the fact, never guessed (``link_source``): a Bambu job 3MF that carries its own model is its own
     source (``embedded``); else ONE model on this Mac whose name, once the slicer's and the printer's words are
     dropped, is the G-code's (``name``), with the object names inside both files used to rule candidates OUT; else
     ONE model holding exactly the objects the G-code prints (``objects``). Two equally good candidates link to
     nothing, and the print says so in words.

THREAT MODEL: accidents (a half-written download kept as if whole, the wrong model linked by a loose name, a disk
filled by a printer's back catalogue, a hub restart mid-download). It never sends the printer anything but GETs and
an FTPS RETR, and it is not built to resist a caller who is trying to get round it.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import math
import os
import re
import shutil
import threading
import time
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable

from . import hostos, paths
from .drivers.base import DriverError, Unsupported, human_bytes
from .file_verdict import slice_stem
from .object_names import is_tower
from .library import LOC_FOLDER, LOC_IN_PLACE, ORIGIN_PRINTER, LibraryError, LibraryStore, safe_file_name

log = logging.getLogger("printerpilot.print_files")

GCODE_SUFFIXES = (".gcode", ".gco", ".gc")
#: The endings a kept print file is read by (pictures, titles, objects all go by the suffix).
FILE_SUFFIXES = (".3mf", *GCODE_SUFFIXES)


def stored_name(name: str, fetched: Path) -> str:
    """The name to keep a printer's job under: ``name`` (what the printer reports), with the fetched file's real ending
    when ``name`` has none. Pure.

    A Bambu reports its job WITHOUT the extension (the H3C: ``subtask_name`` "SV08Max_duct_parts_ABS" for the file
    ``SV08Max_duct_parts_ABS.gcode.3mf``). Kept under the bare name, the file was a 3MF that nothing recognised as one,
    so it had no picture, no title and no objects: the empty cube on the user's Print details."""
    if name.lower().endswith(FILE_SUFFIXES):
        return name
    real = fetched.name
    if real.lower().startswith(name.lower()) and real.lower().endswith(FILE_SUFFIXES):
        return real
    # NAMED BY ITS TITLE (H3C): the job "Twisty Narwhal Bun Buns (Viral Macaroons)" is the file
    # "Macaroon7_PINK_HF_9h15m_FIXED.gcode.3mf". The NAME stays the job's; the ENDING is the file's, or the kept 3MF was
    # again a suffixless file nothing read (no picture, no model) -- the 57 MB copy kept at 08:37 that morning.
    ending = next((sfx for sfx in (".gcode.3mf", *FILE_SUFFIXES) if real.lower().endswith(sfx)), None)
    return name + ending if ending else name


def sniffed_suffix(path: Path) -> str | None:
    """The ending a suffixless kept file should have, read from its content, or None. ``.gcode.3mf`` for a zip that
    carries plate G-code (a Bambu job), ``.3mf`` for any other 3MF zip. Never raises."""
    try:
        if not zipfile.is_zipfile(path):
            return None
        with zipfile.ZipFile(path) as z:
            names = z.namelist()
    except (OSError, zipfile.BadZipFile):
        return None
    if not any(n.endswith(".model") for n in names):
        return None
    return ".gcode.3mf" if any(n.startswith("Metadata/plate_") and n.endswith(".gcode") for n in names) else ".3mf"


#: Links made by someone who KNEW (handed over at upload, or picked by the customer). Automatic linking never replaces them.
EXACT_HOWS = ("import", "picked")
#: How deep "Find the original" looks inside each place, and how many files it reads at most (a backup volume can be huge).
FIND_DEPTH = 3
FIND_MAX_FILES = 20000
FIND_MAX_RESULTS = 12
MODEL_SUFFIXES = (".3mf", ".stl", ".step", ".stp", ".obj")

# States of a print's G-code, each with a sentence (``_SENTENCE``) the apps show as-is.
KEPT, QUEUED, FETCHING, WAITING, FAILED, GONE, UNSUPPORTED, TOO_BIG, NO_ROOM = (
    "kept", "queued", "fetching", "waiting", "failed", "gone", "unsupported", "too_big", "no_room")
#: States in which the hub is still going to get the file: an app shows "getting it", never "not available".
COMING = (QUEUED, FETCHING, WAITING)

#: A printer's job can be 437 MB. The ceiling is for something far bigger than any real one.
MAX_FILE_BYTES = 2 * 1024 * 1024 * 1024
#: Never fill the Mac: this Mac has hit 0 bytes before. Below this much free space after the download, it waits.
MIN_FREE_BYTES = 20 * 1024 * 1024 * 1024


def min_free_bytes_from_env(env: Any = None) -> int:
    """The floor above, unless ``PRINTERPILOT_PRINT_FILES_MIN_FREE_GB`` sets another (a positive number of GB; anything
    else is ignored). Only the made-up workshop sets it: its hub keeps a few KB of fake G-code, and with the real 20 GB
    floor it copied NOTHING once the Mac mini running the sweep fell under 20 GB free, so the Mac sweep's "open the
    kept print in Make" failed on every branch for a reason that had nothing to do with the code under test."""
    raw = (os.environ if env is None else env).get("PRINTERPILOT_PRINT_FILES_MIN_FREE_GB")
    try:
        gb = float(raw) if raw not in (None, "") else None
    except ValueError:
        gb = None
    if gb is None or not math.isfinite(gb) or gb <= 0:
        return MIN_FREE_BYTES
    return int(gb * 1024 * 1024 * 1024)
MAX_TRIES = 3
RETRY_S = 300
LOOP_S = 20
#: How long a print an app asked about stays ahead of the back catalogue.
ASKED_FOR_S = 600
#: A printer's file list is asked for at most this often per printer (it is one cheap GET, but the loop is frequent).
LIST_TTL_S = 120
#: How much of a G-code is read for the names of the objects in it (Orca writes EXCLUDE_OBJECT_DEFINE near the top).
OBJECT_SCAN_BYTES = 8 * 1024 * 1024
#: The longest model file whose object list is read by parsing it; bigger ones give their names from the small
#: ``Metadata/model_settings.config`` only.
MODEL_XML_MAX_BYTES = 16 * 1024 * 1024
#: A modified time on the printer that is within this of a print's start still counts as "the copy that printed".
MODIFIED_SLACK_S = 120
#: How far a print's start time may differ between two looks (a Bambu's start is "first seen by this run") and still be the
#: same print.
PRINT_START_SLACK_S = 600

_DEFINE = re.compile(rb"EXCLUDE_OBJECT_DEFINE\s+NAME=(\S+)")
_PRINTING = re.compile(rb"^;\s*printing object\s+(.+?)\s*$", re.M)
_COPY_SUFFIX = re.compile(r"(_id_\d+_copy_\d+|\s+id:\d+\s+copy\s+\d+)$", re.I)
_OBJ_NAME_XML = re.compile(rb"<object\b[^>]*?\bname=\"([^\"]+)\"")
_OBJECT_TAG = re.compile(rb"<object\s[^>]*?\bid=\"")
_META_NAME = re.compile(rb"<metadata\s+key=\"name\"\s+value=\"([^\"]+)\"")
_COUNT_TOKEN = re.compile(r"^(?:\d+x|x\d+|\d+up|\d+pcs?|\d+)$", re.I)
_GENERIC = {"object", "part", "model", "body", "mesh", "shape", "cube", "plate"}


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _iso_epoch(v: Any) -> float | None:
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str) and v:
        try:
            return datetime.fromisoformat(v.replace("Z", "+00:00")).timestamp()
        except ValueError:
            return None
    return None


# ------------------------------------------------------------------------------------------------ reading the files
def object_key(name: str) -> str:
    """One object's name as both files spell it: ``Bun_id_0_copy_3`` and ``Bun id:0 copy 3`` (G-code) and ``Bun.stl``
    (3MF) are all ``bun``."""
    s = _COPY_SUFFIX.sub("", name.strip())
    s = re.sub(r"\.(stl|obj|step|stp|3mf)$", "", s, flags=re.I)
    return "".join(ch for ch in s.lower() if ch.isalnum())


def gcode_objects(path: Path) -> set[str]:
    """The objects a G-code prints, from its first few megabytes. Empty when it labels none."""
    try:
        with path.open("rb") as f:
            head = f.read(OBJECT_SCAN_BYTES)
    except OSError:
        return set()
    names = [m.decode("utf-8", "replace") for m in _DEFINE.findall(head) if not is_tower(m)]
    if not names:
        names = [m.decode("utf-8", "replace") for m in _PRINTING.findall(head)]
    return {k for k in (object_key(n) for n in names) if k}


def gcode_object_files(path: Path) -> set[str]:
    """The MODEL FILE NAMES a G-code's objects were made from, where the slicer kept them: Orca names an object loaded
    from ``h_tilt13.stl`` as ``h_tilt13.stl_id_0_copy_0``. Only names ending in a model suffix; empty otherwise."""
    try:
        with path.open("rb") as f:
            head = f.read(OBJECT_SCAN_BYTES)
    except OSError:
        return set()
    names = [m.decode("utf-8", "replace") for m in _DEFINE.findall(head) if not is_tower(m)]
    if not names:
        names = [m.decode("utf-8", "replace") for m in _PRINTING.findall(head)]
    out = set()
    for n in names:
        base = _COPY_SUFFIX.sub("", n.strip())
        if base.lower().endswith(MODEL_SUFFIXES) and "/" not in base and "\\" not in base and not base.startswith("."):
            out.add(base)
    return out


def model_objects(path: Path) -> set[str]:
    """The objects a model file holds, by name. A 3MF names its own; an STL or OBJ is ONE object, named after the file
    (that is the name the slicer gives it, so a G-code made from ``h_tilt13.stl`` prints the object ``h_tilt13``).
    Empty for any other kind of file, or a 3MF that names none."""
    if path.suffix.lower() in (".stl", ".obj"):
        k = object_key(path.name)
        return {k} if k else set()
    if path.suffix.lower() != ".3mf":
        return set()
    try:
        with zipfile.ZipFile(path) as z:
            infos = {i.filename: i for i in z.infolist()}
            found: list[bytes] = []
            ms = infos.get("Metadata/model_settings.config")
            if ms is not None and ms.file_size <= MODEL_XML_MAX_BYTES:
                found = _META_NAME.findall(z.read(ms))
            if not found:
                main = infos.get("3D/3dmodel.model")
                if main is not None and main.file_size <= MODEL_XML_MAX_BYTES:
                    found = _OBJ_NAME_XML.findall(z.read(main))
    except (OSError, zipfile.BadZipFile, KeyError, RuntimeError):
        return set()
    return {k for k in (object_key(n.decode("utf-8", "replace")) for n in found) if k}


def model_object_count(path: Path) -> int:
    """How many OBJECTS (things placed on the plate) a 3MF holds; 0 when it cannot tell. Unlike ``model_objects`` this does
    not count a multi-colour object's PARTS: Bambu's ``model_settings.config`` repeats ``<metadata key="name">`` for the
    object and again for each of its parts, so the Snapmaker U1 macaroon (one object, twelve coloured parts) read as 13
    objects and a plate of nine of them was taken to be a model that "already holds every copy"."""
    if path.suffix.lower() != ".3mf":
        return 0
    try:
        with zipfile.ZipFile(path) as z:
            infos = {i.filename: i for i in z.infolist()}
            for member in ("Metadata/model_settings.config", "3D/3dmodel.model"):
                info = infos.get(member)
                if info is None or info.file_size > MODEL_XML_MAX_BYTES:
                    continue
                n = len(_OBJECT_TAG.findall(z.read(info)))
                if n:
                    return n
    except (OSError, zipfile.BadZipFile, KeyError, RuntimeError):
        return 0
    return 0


def carries_model(path: Path) -> bool:
    """A 3MF that holds geometry (a Bambu job 3MF usually does: the project travels with its G-code)."""
    if path.suffix.lower() != ".3mf":
        return False
    try:
        with zipfile.ZipFile(path) as z:
            for i in z.infolist():
                if i.filename.startswith("3D/Objects/") and i.file_size > 0:
                    return True
                if i.filename == "3D/3dmodel.model" and i.file_size > 64 * 1024:
                    return True
    except (OSError, zipfile.BadZipFile):
        return False
    return False


def model_key(name: str, drop_words: Iterable[str] = ()) -> str:
    """The customer's own name for a thing, from a file name: ``slice_stem`` (no print time, material, layer height,
    printer name, version) and then no COUNTS either (``9up``, ``20x``, ``x100``), because a plate of nine and the
    one-up model are the same MODEL. ``drop_words`` are the hub's printers' names and models, so ``-U1`` and
    ``_SV08Max`` go too."""
    drop = {w.lower() for w in drop_words if w}
    toks = [t for t in slice_stem(name, None).split() if t and not _COUNT_TOKEN.match(t) and t not in drop]
    return " ".join(toks)


_SCALE_TOKEN = re.compile(r"^(?:\d+(?:\.\d+)?(?:pct|percent|%)|\d+mm|\d+cm|\d+g|\d+wall|\d+walls)$", re.I)
_NOISE = {"nobrim", "brim", "adaptive", "plate", "final", "fixed", "copy", "resliced", "lots", "single", "large", "small",
          "stl", "3mf", "gcode", "the", "and", "of", "for", "with"}


def query_words(name: str, drop_words: Iterable[str] = ()) -> str:
    """The words to SEARCH by: `model_key`, minus scales, sizes, weights and slicer-ish words, each made singular. Wider
    than `model_key` on purpose: this finds candidates for a person to choose between; it never links by itself."""
    out = []
    for t in model_key(name, drop_words).split():
        if _SCALE_TOKEN.match(t) or t in _NOISE or len(t) < 3 or t.isdigit():
            continue
        plural = t.endswith("s") and not t.endswith(("ss", "es")) and len(t) > 4
        out.append(t[:-1] if plural else t)
    return " ".join(dict.fromkeys(out))


def _overlap(want: set[str], have: set[str]) -> float:
    """Share of the wanted words a name has, matching a word inside a longer one ("dragon" in "babydragon1color")."""
    if not want:
        return 0.0
    joined = "".join(have)
    hits = sum(1 for w in want if w in have or (len(w) >= 4 and w in joined))
    return hits / len(want)


# ---- THE SHAPE FINGERPRINT. A print's objects are its model, scaled. The G-code says how big each object's footprint is
#      (EXCLUDE_OBJECT_DEFINE ... POLYGON) and how tall the print is (max_z_height); a model file says its own size. When
#      footprint and height are the model's size times ONE scale, the shape is the same. Measured on an SV08 job
#      `16x_Wyverns_60pct_SV08Max` (objects named d60_01.stl... nothing that names the dragon): 106.74 x 101.73 x 21.86 mm,
#      and Borealis_v1.0.3mf is 177.9 x 169.5 x 36.4 mm -- exactly 60%, on all three. Names could never have found it.
_POLYGON = re.compile(rb"EXCLUDE_OBJECT_DEFINE\s+NAME=\S+.*?POLYGON=\[(\[.*?\])\]")
_POINT = re.compile(rb"\[(-?[\d.]+),(-?[\d.]+)\]")
_MAX_Z = re.compile(rb"^;\s*max_z_height\s*[:=]\s*([\d.]+)", re.M)
_VERTEX = re.compile(rb'<vertex\s+x="(-?[\d.eE+-]+)"\s+y="(-?[\d.eE+-]+)"\s+z="(-?[\d.eE+-]+)"')
SHAPE_TOLERANCE = 0.02            # 2% on each of the three sizes
SHAPE_MAX_MODEL_BYTES = 400 * 1024 * 1024


def gcode_shape(path: Path) -> tuple[float, float, float] | None:
    """(the first object's footprint sizes, smaller first, then the print's height) in mm, or None when the G-code does
    not say (no object labels, no height)."""
    try:
        with path.open("rb") as f:
            head = f.read(OBJECT_SCAN_BYTES)
    except OSError:
        return None
    m, z = _POLYGON.search(head), _MAX_Z.search(head)
    if not m or not z:
        return None
    pts = [(float(a), float(b)) for a, b in _POINT.findall(m.group(1))]
    if len(pts) < 3:
        return None
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    a, b = sorted((max(xs) - min(xs), max(ys) - min(ys)))
    return (a, b, float(z.group(1))) if a > 0 and float(z.group(1)) > 0 else None


def model_shape(path: Path) -> tuple[float, float, float] | None:
    """(x/y sizes smaller first, z) of a model's whole mesh in mm, or None. STL (binary or text) and 3MF (every mesh in
    the zip, transforms ignored: a multi-part file can come out wrong, which only means it is not proposed)."""
    lo, hi = [float("inf")] * 3, [float("-inf")] * 3

    def take(x: float, y: float, z: float) -> None:
        for k, v in enumerate((x, y, z)):
            if v < lo[k]:
                lo[k] = v
            if v > hi[k]:
                hi[k] = v
    try:
        if path.stat().st_size > SHAPE_MAX_MODEL_BYTES:
            return None
        suf = path.suffix.lower()
        if suf == ".stl":
            import struct
            with path.open("rb") as f:
                head = f.read(84)
                n = struct.unpack("<I", head[80:84])[0] if len(head) == 84 else 0
                if n and path.stat().st_size == 84 + 50 * n:
                    while chunk := f.read(50 * 20000):
                        for t in struct.iter_unpack("<12fH", chunk):
                            take(t[3], t[4], t[5]); take(t[6], t[7], t[8]); take(t[9], t[10], t[11])
                else:
                    f.seek(0)
                    for line in f:
                        line = line.strip()
                        if line.startswith(b"vertex"):
                            x, y, z = (float(v) for v in line.split()[1:4])
                            take(x, y, z)
        elif suf == ".3mf":
            with zipfile.ZipFile(path) as zf:
                for info in zf.infolist():
                    if not info.filename.lower().endswith(".model"):
                        continue
                    with zf.open(info) as fh:
                        buf = b""
                        while chunk := fh.read(1 << 22):
                            buf += chunk
                            cut = buf.rfind(b"/>")
                            for v in _VERTEX.finditer(buf, 0, max(cut, 0)):
                                take(float(v.group(1)), float(v.group(2)), float(v.group(3)))
                            buf = buf[cut:] if cut >= 0 else buf
        else:
            return None
    except (OSError, ValueError, zipfile.BadZipFile, RuntimeError, Exception):  # noqa: BLE001 - unreadable = no shape
        return None
    if hi[0] == float("-inf"):
        return None
    a, b = sorted((hi[0] - lo[0], hi[1] - lo[1]))
    return (a, b, hi[2] - lo[2])


def shape_scale(printed: tuple[float, float, float], model: tuple[float, float, float]) -> float | None:
    """The one scale that turns the model into the printed objects on all three sizes, or None."""
    if model[2] <= 0:
        return None
    s = printed[2] / model[2]
    if not 0.05 <= s <= 20:
        return None
    for got, want in zip(printed, model):
        if want <= 0 or abs(got - want * s) > SHAPE_TOLERANCE * max(got, 1.0):
            return None
    return s


def _size(p: Path) -> int | None:
    try:
        return p.stat().st_size
    except OSError:
        return None


def _walk_named(root: Path, name: str, depth: int) -> list[Path]:
    """Files called exactly ``name`` under ``root``, at most ``depth`` folders down, hidden folders skipped."""
    out: list[Path] = []
    stack = [(root, 0)]
    while stack:
        d, lvl = stack.pop()
        try:
            entries = list(os.scandir(d))
        except OSError:
            continue
        for e in entries:
            if e.name.startswith("."):
                continue
            try:
                if e.is_dir(follow_symlinks=False):
                    if lvl + 1 <= depth:
                        stack.append((Path(e.path), lvl + 1))
                elif e.name == name:
                    out.append(Path(e.path))
            except OSError:
                continue
    return out


def _readable_dir(p: Path) -> bool:
    """A folder this process may list. Another account's folder (on a backup volume) answers PermissionError: skipped."""
    try:
        return p.is_dir() and os.access(p, os.R_OK | os.X_OK)
    except OSError:
        return False


def _walk_models(root: Path, depth: int, budget: list[int]) -> list[Path]:
    """Model files under ``root``, at most ``depth`` folders down, skipping hidden folders; stops when ``budget`` (a
    one-element list, shared across places) runs out, so a huge backup volume cannot stall the hub."""
    out: list[Path] = []
    stack = [(root, 0)]
    while stack and budget[0] > 0:
        d, lvl = stack.pop()
        try:
            entries = list(os.scandir(d))
        except OSError:
            continue
        for e in entries:
            budget[0] -= 1
            if e.name.startswith("."):
                continue
            try:
                if e.is_dir(follow_symlinks=False):
                    if lvl + 1 <= depth:
                        stack.append((Path(e.path), lvl + 1))
                elif Path(e.name).suffix.lower() in MODEL_SUFFIXES:
                    out.append(Path(e.path))
            except OSError:
                continue
    return out


def _counts(name: str) -> set[str]:
    """The count words in a name (``20up``, ``9x``): two files of one model told apart by how many are on the plate."""
    return {t for t in slice_stem(name, None).split() if _COUNT_TOKEN.match(t) and not t.isdigit()}


def _common_prefix(a: str, b: str) -> int:
    a, b = a.lower(), b.lower()
    n = 0
    for x, y in zip(a, b):
        if x != y:
            break
        n += 1
    return n


def _stem(name: str) -> str:
    base = name.rsplit("/", 1)[-1]
    for ext in (".gcode.3mf",) + GCODE_SUFFIXES + MODEL_SUFFIXES:
        if base.lower().endswith(ext):
            return base[: -len(ext)]
    return base


_PLATE_TAIL = re.compile(r"_plate_\d+$", re.I)


def name_key(name: str) -> str:
    """One key for the names a printer gives ONE job. Directory, extension and the plate suffix are dropped; the words are not
    touched."""
    base = _stem(str(name or "").strip())
    for _ in range(3):                                     # "x_plate_1.gcode" -> "x_plate_1" -> "x"
        base = _stem(base)
    return _PLATE_TAIL.sub("", base).strip().lower()


def pick_source(file_name: str, objects: set[str], candidates: list[dict[str, Any]],
                drop_words: Iterable[str] = ()) -> tuple[dict[str, Any] | None, str, str]:
    """(the candidate, how, sentence). PURE: ``candidates`` are ``{"path", "name", "objects"}``; nothing is read.

    Never a guess. A name match must be UNIQUE once the object names have ruled candidates out; several left with
    the same name are separated only by which shares the longest start with the G-code's own name, and a tie there
    links nothing."""
    drop = list(drop_words)
    want = model_key(file_name, drop)
    generic = not objects or objects <= _GENERIC
    named = [c for c in candidates if want and len(want.replace(" ", "")) >= 3 and model_key(c["name"], drop) == want]
    if objects and not generic:
        # The objects RULE OUT, never in: a candidate whose 3MF names objects and shares none with the G-code is a
        # different model that happens to share a name.
        named = [c for c in named if not c.get("objects") or c["objects"] & objects]
    if len(named) == 1:
        return named[0], "name", f"Matched by name: {named[0]['name']}."
    if len(named) > 1:
        g = _stem(file_name)
        mine = _counts(file_name)
        scores = sorted(((len(mine & _counts(c["name"])), _common_prefix(g, _stem(c["name"]))), i)
                        for i, c in enumerate(named))
        scores.reverse()
        if scores[0][0] > scores[1][0]:
            c = named[scores[0][1]]
            return c, "name", f"Matched by name: {c['name']}."
        return None, "", (f"{len(named)} models on this Mac have this print's name, so the hub will not guess which "
                          "it was made from. Open the right one in Make and print it from there to link them.")
    if objects and not generic:
        same = [c for c in candidates if c.get("objects") and c["objects"] == objects]
        if len(same) == 1:
            return same[0], "objects", f"Matched by the objects in it: {same[0]['name']}."
    return None, "", ("No model on this Mac matches this print's name or the objects in it, so the model it was made "
                      "from is not known. Add that 3MF to your Library and it will be linked.")


# ------------------------------------------------------------------------------------------------ the store
class PrintFiles:
    """The records, the background fetcher and the inbox. One per hub (``Context.print_files``).

    ``drivers(printer_id)`` is the manager's driver lookup; ``printers()`` (async) the live printer rows (state and
    the job's file); ``entries()`` the configured printers (for names); ``prints(printer_id)`` the recorder's prints
    (for the backfill). ``previews`` draws a picture of a kept G-code that has none (optional)."""

    def __init__(self, library: LibraryStore, *, drivers: Callable[[str], Any] = lambda _p: None,
                 printers: Callable[[], Any] | None = None, entries: Callable[[], dict[str, Any]] = dict,
                 prints: Callable[[str], list[dict[str, Any]]] | None = None, previews: Any = None,
                 root: Path | None = None, search_dirs: list[Path] | None = None,
                 min_free_bytes: int = MIN_FREE_BYTES, max_file_bytes: int = MAX_FILE_BYTES,
                 find_places: list[tuple[str, Path]] | None = None, slice_dirs: list[Path] | None = None):
        self.library = library
        self._slice_dirs = slice_dirs
        self.drivers, self.printers, self.entries, self.prints = drivers, printers, entries, prints
        self.previews = previews
        self._root = root
        self._search_dirs = search_dirs
        self.min_free_bytes, self.max_file_bytes = min_free_bytes, max_file_bytes
        self._lock = threading.RLock()
        self._records: list[dict[str, Any]] | None = None
        self._progress: dict[str, tuple[int, int]] = {}
        self._lists: dict[str, tuple[float, dict[str, dict[str, Any]]]] = {}
        self._wake = asyncio.Event()
        self._busy = False
        self._linked_at = 0.0
        self._current: set[tuple[str, str]] = set()
        #: Prints an app asked about (its print page, Print again, Live layers): fetched before the back catalogue, and
        #: the loop does not sleep between them. See `_fetch_next`.
        self._asked: dict[tuple[str, str], float] = {}
        #: Records tried since the loop last slept: a burst tries each at most once, so it always ends.
        self._tried: set[tuple[str, str]] = set()
        self._objects: dict[tuple[str, float, int], set[str]] = {}
        self._find_places = find_places
        self._shapes: dict[str, Any] | None = None
        self._shapes_dirty = 0
        self._shape_lock = threading.Lock()

    # ---- where things live
    @property
    def root(self) -> Path:
        return self._root if self._root is not None else paths.data_dir()

    @property
    def index_path(self) -> Path:
        return self.root / "print_files.json"

    @property
    def inbox(self) -> Path:
        return self.root / "print_files_inbox"

    @property
    def scratch(self) -> Path:
        return self.root / "print_files_incoming"

    def search_dirs(self) -> list[Path]:
        """Where a print's model may be, besides the Library: the PrinterPilot folder and Downloads (where MakerWorld
        and Printables downloads land)."""
        if self._search_dirs is not None:
            return self._search_dirs
        return [self.library.folder, Path.home() / "Downloads"]

    # ---- the index
    def _load(self) -> list[dict[str, Any]]:
        if self._records is None:
            try:
                doc = json.loads(self.index_path.read_text(encoding="utf-8"))
                recs = doc.get("records") if isinstance(doc, dict) else None
                self._records = [r for r in recs if isinstance(r, dict) and r.get("printer_id") and r.get("file")] \
                    if isinstance(recs, list) else []
            except FileNotFoundError:
                self._records = []
            except (OSError, ValueError) as e:
                # NOT an empty history: the old index is set aside so nothing is lost, and the files themselves are
                # still in the Library. The next fetch rebuilds what is needed.
                log.error("print_files index unreadable (%s); set aside and starting again", e)
                try:
                    hostos.replace(self.index_path, self.index_path.with_suffix(f".damaged-{int(time.time())}"))
                except OSError:
                    pass
                self._records = []
            for r in self._records:          # a download cut by a restart is simply asked for again
                if r.get("state") == FETCHING:
                    r["state"] = QUEUED
        return self._records

    def _save(self) -> None:
        recs = self._load()
        self.root.mkdir(parents=True, exist_ok=True)
        tmp = self.index_path.with_name("print_files.json.tmp")
        tmp.write_text(json.dumps({"version": 1, "records": recs}, indent=1, ensure_ascii=False) + "\n",
                       encoding="utf-8")
        hostos.replace(tmp, self.index_path)

    def records(self) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(r) for r in self._load()]

    # ---- finding the record for a print
    def find(self, printer_id: str, file: str, started_at: Any = None) -> dict[str, Any] | None:
        """The record for this printer's file AS IT WAS when the print started: a printer may have been sent a new
        file of the same name since, and the newer one did not print then."""
        with self._lock:
            theirs = [r for r in self._load() if r["printer_id"] == printer_id]
        mine = [r for r in theirs if r["file"] == file]
        if not any(r.get("state") == KEPT and r.get("gcode_id") for r in mine):
            # The printer names a running job differently from one look to the next ("Push And Turn" / "Flip And
            # Twist.3mf" / "/cache/Push And Turn.3mf"). A copy already KEPT under another spelling of this name is
            # this job's copy; without it the A1's object map looked up the wrong name and found nothing.
            key = name_key(file)
            alike = [r for r in theirs if r.get("state") == KEPT and r.get("gcode_id") and name_key(r["file"]) == key]
            if alike:
                mine = alike
        if not mine:
            return None
        start = _iso_epoch(started_at)
        # A printer that names every job by its slicer PROFILE (the A1: "0.2mm layer, 2 walls, 15% infill.3mf") reuses one
        # name for many different models, so each print of it has its OWN record, stamped with when it started (`want`). The
        # print started at `start` is the newest record stamped no later than it. Looked up across every SPELLING of the name
        # ("Push And Turn" / "Push And Turn.3mf"), so a poll that spells it differently from the kept copy still finds the
        # record made for this print instead of making another one. A print older than every stamped record falls through to
        # the unstamped (pre-stamping) records below.
        if start is not None:
            key = name_key(file)
            stamped = [(_iso_epoch(r.get("print_started_at")), r) for r in theirs
                       if r.get("print_started_at") and (r["file"] == file or name_key(r["file"]) == key)]
            ok = [(ps, r) for ps, r in stamped if ps is not None and ps <= start + PRINT_START_SLACK_S]
            if ok:
                return max(ok, key=lambda t: t[0])[1]
            if stamped:
                mine = [r for r in mine if not r.get("print_started_at")]
                if not mine:
                    return None
        def mod(r):
            return _iso_epoch(r.get("printer_modified")) or 0.0
        if start is not None:
            before = [r for r in mine if mod(r) <= start + MODIFIED_SLACK_S]
            if before:
                return max(before, key=mod)
        return max(mine, key=lambda r: (mod(r), r.get("created_at", "")))

    def _has_room(self, size: Any) -> bool:
        """Whether a copy of ``size`` bytes would now leave the Mac above ``min_free_bytes``. False when it cannot tell."""
        try:
            free = shutil.disk_usage(self.scratch if self.scratch.exists() else self.root).free
        except OSError:
            return False
        return free - (size if isinstance(size, int) else 0) >= self.min_free_bytes

    def kept_path(self, printer_id: str, file: str, started_at: Any = None) -> Path | None:
        r = self.find(printer_id, file, started_at)
        if r is None or r.get("state") != KEPT or not r.get("gcode_id"):
            return None
        e = self.library.entry(r["gcode_id"])
        return self.library.file_path(e) if e else None

    def _new(self, printer_id: str, file: str, size: int | None, modified: Any) -> dict[str, Any]:
        rec = {"printer_id": printer_id, "file": file, "printer_size": size, "printer_modified": modified,
               "state": QUEUED, "created_at": _now_iso(), "tries": 0}
        self._load().append(rec)
        return rec

    def want(self, printer_id: str, file: str, *, size: int | None = None, modified: Any = None,
             started_at: Any = None, printing_now: bool = False) -> dict[str, Any]:
        """Make sure the hub is getting this printer's file. Returns the record (existing or new). Cheap: no I/O but
        the index write when something is new. ``size``/``modified`` describe the printer's copy when known; a copy
        that differs from every one kept is a NEW record (the printer was sent a new file under the same name)."""
        with self._lock:
            mine = [r for r in self._load() if r["printer_id"] == printer_id and r["file"] == file]
            if size is not None:
                same = [r for r in mine if r.get("printer_size") in (None, size)]
                for r in same:
                    if r.get("printer_size") is None:
                        r["printer_size"] = size
                    if modified and not r.get("printer_modified"):
                        r["printer_modified"] = modified
                if same:
                    return max(same, key=lambda r: r.get("created_at", ""))
                rec = self._new(printer_id, file, size, modified)
                self._save()
                self._wake.set()
                return rec
            if mine:
                rec = self.find(printer_id, file, started_at) or mine[-1]
                if printing_now and self._is_a_later_print(rec, printer_id, started_at):
                    # SAME NAME, A NEW PRINT: the copy kept under this name was made for an EARLIER print (the A1 reuses one
                    # profile-style file name for every model), so this print gets a record of its own and its own copy.
                    rec = self._new(printer_id, file, None, None)
                    rec["print_started_at"] = started_at
                    self._save()
                    self._wake.set()
                    return rec
                # A FAILED copy is asked again only once its own retries have had their time: reset on every watch pass
                # (every ~20 s), a job the printer would not hand over was re-asked 20 times in 7 minutes (H3C,
                # 00:32-00:39), and now that a Bambu is copied mid-print that would run all print long.
                failed_long_ago = rec.get("state") == FAILED and \
                    time.time() - (rec.get("last_try") or 0) >= RETRY_S * MAX_TRIES
                # NO_ROOM is asked again once the Mac has room: its own sentence promises "free some space and it will",
                # and nothing else ever re-queued it, so a print that started while the disk was low never got its copy
                # and its plate map (Skip an object on the A1) stayed empty all print.
                room_now = rec.get("state") == NO_ROOM and self._has_room(rec.get("printer_size"))
                if printing_now and (rec.get("state") in (GONE, WAITING) or failed_long_ago or room_now) \
                        and not rec.get("gcode_id"):
                    # The printer is printing it NOW, so it has it, whatever an older look said: ask again.
                    rec.update({"state": QUEUED, "tries": 0, "why": None})
                    self._save()
                    self._wake.set()
                return rec
            rec = self._new(printer_id, file, None, None)
            if printing_now and started_at:
                rec["print_started_at"] = started_at
            self._save()
            self._wake.set()
            return rec

    def _is_a_later_print(self, rec: dict[str, Any], printer_id: str, started_at: Any) -> bool:
        """True when ``rec`` is a copy KEPT before the print that started at ``started_at`` began, on a printer that hands
        over only the job it is running (no file listing to tell two same-named files apart by size)."""
        start = _iso_epoch(started_at)
        if start is None or rec.get("state") != KEPT:
            return False
        d = self.drivers(printer_id)
        if d is None or _overrides(d, "fetch_file"):
            return False
        kept = _iso_epoch(rec.get("kept_at"))
        return kept is not None and kept < start - MODIFIED_SLACK_S

    # ---- what the apps read
    def view(self, rec: dict[str, Any] | None) -> dict[str, Any]:
        """``{"gcode": {...}, "source": {...} | None, "source_sentence": str | None}`` for one print. Every state
        carries the sentence the app shows; nothing here is "not on your Mac" while the hub is still getting it."""
        if rec is None:
            return {"gcode": {"state": UNSUPPORTED, "sentence": _SENTENCE[UNSUPPORTED]}, "source": None,
                    "source_sentence": None}
        st = rec.get("state") or QUEUED
        g: dict[str, Any] = {"state": st, "name": rec["file"]}
        if st == KEPT and rec.get("gcode_id"):
            e = self.library.entry(rec["gcode_id"])
            p = self.library.file_path(e) if e else None
            if p is None:
                st = g["state"] = GONE
                g["sentence"] = "The hub kept this file, but its copy has since been removed from this Mac."
            else:
                g.update({"library_id": rec["gcode_id"], "path": str(p), "size": p.stat().st_size})
        if st == FETCHING:
            done, total = self._progress.get(_rkey(rec), (0, rec.get("printer_size") or 0))
            g.update({"done": done, "total": total})
            pct = f" ({int(done * 100 / total)}%)" if total else ""
            g["sentence"] = f"Getting this print's file from the printer{pct}."
        g.setdefault("sentence", rec.get("why") or _SENTENCE.get(st, ""))
        for k in ("title", "settings_count", "has_picture"):
            if rec.get(k) is not None:
                g[k] = rec[k]
        src = None
        if rec.get("source_id"):
            e = self.library.entry(rec["source_id"])
            p = self.library.file_path(e) if e else None
            if p is not None:
                src = {"library_id": rec["source_id"], "path": str(p), "name": e.get("name") or p.name,
                       "file": p.name, "how": rec.get("source_how") or "name",
                       "sentence": rec.get("source_sentence") or ""}
                if rec.get("source_scale"):
                    src["scale"] = rec["source_scale"]
        sentence = None if src else (rec.get("source_sentence") if st == KEPT else
                                     "The model it was made from is looked for once the file is here." if st in COMING
                                     else rec.get("source_sentence"))
        return {"gcode": g, "source": src, "source_sentence": sentence}

    def for_print(self, printer_id: str, file: str, started_at: Any = None, *, ask: bool = True,
                  hurry: bool = True) -> dict[str, Any]:
        """The view for one print, starting a fetch when the hub has none and the printer could supply one. ``hurry``:
        someone is looking at THIS print, so it goes ahead of the back catalogue (a list of prints passes False)."""
        if not file:
            return self.view(None)
        rec = self.find(printer_id, file, started_at)
        if rec is None and ask and self._can_fetch(printer_id):
            rec = self.want(printer_id, file, started_at=started_at)
        if ask and hurry and rec is not None and rec.get("state") in COMING:
            self.hurry(printer_id, file)
        return self.view(rec)

    def hurry(self, printer_id: str, file: str) -> None:
        """Someone is waiting on this print's file: fetch it before the back catalogue. A week-old print sat behind a
        dozen others, one per 20 s pass, with its page spinning on "about to copy" (real-maker check)."""
        self._asked[(printer_id, file)] = time.time()
        self._wake.set()

    def _can_fetch(self, printer_id: str) -> bool:
        d = self.drivers(printer_id)
        return d is not None and (_overrides(d, "fetch_file") or _overrides(d, "fetch_job_file"))

    # ---- handed over: the inbox and the hub's own sends
    def capture(self, printer_id: str, remote_name: str, gcode: Path | None, source: Path | None, *,
                made_by: str = "") -> dict[str, Any]:
        """Keep a G-code (and the model it was made from) that something on this Mac has just sent to a printer as
        ``remote_name``. Exact link (``how = "import"``). Either half may be None. Copies; never moves the caller's
        files. Raises OSError / LibraryError when it cannot keep them."""
        src_id = self._keep_model(source) if source is not None else None
        kept = self._keep_gcode(gcode, remote_name, printer_id) if gcode is not None else None
        with self._lock:
            size = gcode.stat().st_size if gcode is not None else None
            rec = None
            if size is not None:
                mine = [r for r in self._load() if r["printer_id"] == printer_id and r["file"] == remote_name
                        and r.get("printer_size") in (None, size)]
                rec = max(mine, key=lambda r: r.get("created_at", "")) if mine else None
            if rec is None:
                rec = self._new(printer_id, remote_name, size, None)
            if kept is not None:
                gid, sha = kept
                rec.update({"state": KEPT, "gcode_id": gid, "sha256": sha, "kept_at": _now_iso(), "why": None})
                self._describe(rec, self.library.file_path(self.library.entry(gid) or {}) or gcode)
            if src_id:
                rec.update({"source_id": src_id, "source_how": "import",
                            "source_sentence": f"Sent with its model{f' by {made_by}' if made_by else ''}."})
                if rec.get("gcode_id"):
                    self.library.set_fields(rec["gcode_id"], {"source_model_id": src_id})
            if made_by:
                rec["made_by"] = made_by
            self._save()
        return rec

    def _keep_model(self, source: Path) -> str:
        """The Library id of this model file, adding it (into the PrinterPilot folder, like any download) when the
        Library does not already hold the same bytes or the same file."""
        existing = self.library.entry_for_path(str(source))
        if existing is not None:
            return existing["id"]
        sha = _sha256(source)
        for e in self.library.entries():
            if e.get("sha256") == sha and self.library.file_path(e) is not None:
                return e["id"]
        staged = self.library.staging_dir() / f"{time.time_ns()}.part"
        shutil.copyfile(source, staged)
        view, _created = self.library.add({"client_id": f"model:{sha}", "kind": "file", "filename": source.name},
                                          staged, source.name)
        self.library.set_fields(view["id"], {"sha256": sha})
        return view["id"]

    def _keep_gcode(self, gcode: Path, name: str, printer_id: str, *, move: bool = False,
                    stored_as: str | None = None) -> tuple[str, str]:
        why = unusable_copy(gcode)
        if why:
            raise OSError(why)
        sha = _sha256(gcode)
        staged = self.library.staging_dir() / f"{time.time_ns()}.part"
        if move:
            hostos.replace(gcode, staged)
        else:
            shutil.copyfile(gcode, staged)
        printer = (self.entries().get(printer_id) or {}).get("name") or printer_id
        e = self.library.keep(staged, stored_as or name, f"printfile:{sha}",
                              {"origin": ORIGIN_PRINTER, "printed_on": printer, "printer_file": name, "sha256": sha})
        return e["id"], sha

    def process_inbox(self) -> int:
        """Take every note in the inbox. A note is JSON: ``{"printer": id|host|name, "remote_name": ..., "gcode":
        "/abs/path", "source": "/abs/path", "made_by": "..."}``. Done notes are removed; a note that cannot be used is
        moved to ``failed/`` with the reason beside it, never retried forever and never silently dropped."""
        try:
            notes = sorted(p for p in self.inbox.glob("*.json") if p.is_file())
        except OSError:
            return 0
        n = 0
        for note in notes:
            try:
                doc = json.loads(note.read_text(encoding="utf-8"))
                if not isinstance(doc, dict):
                    raise ValueError("the note is not an object")
                pid = self._printer_id(str(doc.get("printer") or ""))
                if pid is None:
                    raise ValueError(f"no printer called {doc.get('printer')!r} is set up in PrinterPilot")
                g = Path(doc["gcode"]).expanduser() if doc.get("gcode") else None
                s = Path(doc["source"]).expanduser() if doc.get("source") else None
                for p in (g, s):
                    if p is not None and not p.is_file():
                        raise ValueError(f"{p} is not a file")
                remote = str(doc.get("remote_name") or (g.name if g else ""))
                if g is None and s is None:
                    raise ValueError("the note names no file")
                if g is not None:
                    self.capture(pid, remote, g, s, made_by=str(doc.get("made_by") or ""))
                else:
                    self._keep_model(s)          # a model on its own: into the Library, where linking will find it
                hostos.unlink(note)
                n += 1
                log.info("print files: took %s from the inbox", note.name)
            except (OSError, ValueError, KeyError, LibraryError) as e:
                log.warning("print files: inbox note %s refused: %s", note.name, e)
                bad = self.inbox / "failed"
                try:
                    bad.mkdir(parents=True, exist_ok=True)
                    hostos.replace(note, bad / note.name)
                    (bad / (note.stem + ".why.txt")).write_text(f"{e}\n", encoding="utf-8")
                except OSError:
                    pass
        return n

    def _printer_id(self, said: str) -> str | None:
        said = said.strip()
        ents = self.entries()
        if said in ents:
            return said
        low = said.lower()
        for pid, e in ents.items():
            if low and low in {str(e.get("host") or "").lower(), str(e.get("name") or "").lower()}:
                return pid
        return None

    # ---- fetching
    async def run(self) -> None:
        """The loop: the inbox, what every printer is printing now, then one download at a time. Never raises."""
        await asyncio.to_thread(self._load)
        # A download cut by a hard kill leaves its part file here; nothing else ever reads this folder.
        await asyncio.to_thread(hostos.rmtree, self.scratch, True)
        await asyncio.to_thread(self.adopt_gone)
        await asyncio.to_thread(self.heal_suffixless)
        await asyncio.to_thread(self.heal_empty)
        warm = asyncio.create_task(asyncio.to_thread(self.warm_shapes), name="print-files-shapes")
        warm.add_done_callback(lambda t: t.cancelled() or t.exception() is None
                               or log.warning("print files: measuring models failed: %s", t.exception()))
        while True:
            failed = False
            try:
                await self.tick()
            except asyncio.CancelledError:
                raise
            except Exception:                                  # noqa: BLE001 - the loop outlives any one bad pass
                log.exception("print files: a pass failed; trying again shortly")
                failed = True
            if not failed and self._urgent_left():
                continue        # someone is waiting on another file: no 20 s pause before it (one download at a time)
            self._tried.clear()
            self._wake.clear()
            try:
                await asyncio.wait_for(self._wake.wait(), LOOP_S)
            except asyncio.TimeoutError:
                pass

    async def tick(self) -> None:
        await asyncio.to_thread(self.process_inbox)
        await self._watch_current()
        await self._fetch_next()
        await asyncio.to_thread(self.relink)

    async def _watch_current(self) -> None:
        if self.printers is None:
            return
        try:
            rows = await self.printers()
        except Exception:                                      # noqa: BLE001 - no printer list: nothing new this pass
            return
        current: set[tuple[str, str]] = set()
        for p in rows or []:
            job = p.get("job") if isinstance(p.get("job"), dict) else None
            f = (job or {}).get("file")
            if f and p.get("id") and self._can_fetch(p["id"]):
                current.add((p["id"], f))
                await asyncio.to_thread(lambda: self.want(p["id"], f, started_at=(job or {}).get("started_at"),
                                                          printing_now=True))
        self._current = current

    async def _fetch_next(self) -> None:
        if self._busy:
            return
        now = time.time()
        with self._lock:
            todo = [r for r in self._load() if r.get("state") in (QUEUED, WAITING, FAILED)
                    and r.get("tries", 0) < MAX_TRIES and now - (r.get("last_try") or 0) >= (RETRY_S if r.get("tries") else 0)]
        # What a printer is printing NOW first, then the newest copies: the print on screen matters more than the back
        # catalogue the backfill queued.
        self._asked = {k: t for k, t in self._asked.items() if now - t < ASKED_FOR_S}
        todo.sort(key=lambda r: ((r["printer_id"], r["file"]) in self._current or (r["printer_id"], r["file"]) in self._asked,
                                 str(r.get("printer_modified") or r.get("created_at") or "")), reverse=True)
        for rec in todo:
            self._tried.add((rec["printer_id"], rec["file"]))
            if await self._fetch(rec):
                return          # one real download per pass; the loop comes straight back when woken

    def _urgent_left(self) -> bool:
        """Is a file someone is waiting on (printing now, or asked for) still to be fetched, and fetchable now?
        The back catalogue keeps its pause between downloads; these do not. Each is still one download at a time, and a
        record waiting out its retry delay does not count, so this never spins."""
        wanted = self._current | set(self._asked)
        if not wanted or self._busy:
            return False
        now = time.time()
        with self._lock:
            return any((r["printer_id"], r["file"]) in wanted and (r["printer_id"], r["file"]) not in self._tried
                       and r.get("state") in (QUEUED, WAITING)
                       and r.get("tries", 0) < MAX_TRIES and now - (r.get("last_try") or 0) >= (RETRY_S if r.get("tries") else 0)
                       and self.drivers(r["printer_id"]) is not None
                       for r in self._load())

    async def _listing(self, printer_id: str, d: Any) -> dict[str, dict[str, Any]] | None:
        hit = self._lists.get(printer_id)
        if hit and time.time() - hit[0] < LIST_TTL_S:
            return hit[1]
        try:
            rows = await d.list_files()
        except Unsupported:
            return None
        listing = {str(r.get("path") or r.get("name")): r for r in rows or []}
        self._lists[printer_id] = (time.time(), listing)
        return listing

    async def _fetch(self, rec: dict[str, Any]) -> bool:
        """Get one record's file. True when a download was attempted (so the pass stops there)."""
        pid, name = rec["printer_id"], rec["file"]
        d = self.drivers(pid)
        if d is None:
            return False                                       # printer not connected: try again on a later pass
        moonraker = _overrides(d, "fetch_file")
        if not moonraker and not _overrides(d, "fetch_job_file"):
            self._set(rec, UNSUPPORTED)
            return False
        if moonraker:
            try:
                listing = await self._listing(pid, d)
            except Exception as e:                             # noqa: BLE001 - offline: stays queued, retried later
                log.info("print files: cannot list %s: %s", pid, e)
                return False
            if listing is not None:
                row = listing.get(name)
                if row is None:
                    # Not on the printer any more -- but often still on this Mac, in the PrinterPilot folder, under the
                    # same name (2x_Wyverns_60pct_107mm_U1.gcode). Kept from there; otherwise it is gone.
                    if not await asyncio.to_thread(self._adopt_local, rec, None):
                        self._set(rec, GONE)
                    return False
                size = int(row.get("size") or 0) or None
                if rec.get("printer_size") not in (None, size):
                    # the printer now holds a DIFFERENT file under this name: this record keeps what it was; the
                    # new copy gets its own record
                    self._set(rec, GONE, "The printer now has a different file under this name; this one is gone.")
                    self.want(pid, name, size=size, modified=row.get("modified"))
                    return False
                with self._lock:
                    rec["printer_size"], rec["printer_modified"] = size, rec.get("printer_modified") or row.get("modified")
        else:
            # A Bambu gives up only the job it last ran. It is copied WHILE IT PRINTS (the H3C card sat on "copies this file
            # once it has finished printing" for a 9-hour print). That wait was set when the A1 took 530 s for 39 MB mid-print;
            # it is a read-only RETR in the background, one download hub-wide, and the plate picture already comes from the
            # job's front (the recorder), so slow is fine and never is not.
            job = await _bambu_job(d)
            # SPELLINGS, not files: the printer's file list says "/X.gcode.3mf" while its job report says "X". Compared
            # raw, the file now printing was marked GONE and its picture answered 404 for the whole print (H3C).
            # `name_key` is the one rule for "the same job", as in `find`.
            if job is None or name_key(job) != name_key(name):
                self._set(rec, GONE if job else WAITING,
                          "This printer only lets the hub copy the job it last ran, and it has moved on from this one."
                          if job else None)
                return False
        size = rec.get("printer_size")
        if size and size > self.max_file_bytes:
            self._set(rec, TOO_BIG, f"This file is {human_bytes(size)}, more than the hub keeps from a printer.")
            return False
        try:
            self.scratch.mkdir(parents=True, exist_ok=True)
            free = shutil.disk_usage(self.scratch).free
        except OSError as e:
            self._set(rec, FAILED, f"The hub could not make room to download it: {e.strerror}.")
            return False
        if free - (size or 0) < self.min_free_bytes:
            self._set(rec, NO_ROOM)
            return False
        if moonraker and size and await asyncio.to_thread(self._adopt_local, rec, size):
            return False         # the same file was already on this Mac: copied, not downloaded
        key = _rkey(rec)
        self._busy = True
        with self._lock:
            rec["state"], rec["last_try"] = FETCHING, time.time()
            rec["tries"] = rec.get("tries", 0) + 1
        self._progress[key] = (0, size or 0)
        scratch = self.scratch / f"{time.time_ns()}"
        try:
            def progress(done: int, total: int) -> None:
                self._progress[key] = (done, total or size or 0)
            if moonraker:
                got = await d.fetch_file(name, scratch / safe_file_name(name), progress)
            else:
                got = await d.fetch_job_file(scratch)
            if got is None:
                raise DriverError("the printer did not hand the file over")
            got = Path(got)
            if size and got.stat().st_size != size:
                raise DriverError(f"the copy is {got.stat().st_size} bytes and the printer's is {size}")
            gid, sha = await asyncio.to_thread(self._keep_gcode, got, name, pid, move=True,
                                               stored_as=stored_name(name, got))
            path = self.library.file_path(self.library.entry(gid) or {})
            with self._lock:
                rec.update({"state": KEPT, "gcode_id": gid, "sha256": sha, "kept_at": _now_iso(), "why": None})
                if path is not None:
                    self._describe(rec, path)
                self._save()
            await asyncio.to_thread(self.link, rec)
            if path is not None and not rec.get("has_picture") and self.previews is not None \
                    and path.suffix.lower() in GCODE_SUFFIXES:
                try:
                    self.previews.ensure(path)                 # draw it once, now, rather than when first asked
                except Exception:                              # noqa: BLE001 - a picture is extra; the file is kept
                    log.exception("print files: could not start a drawing of %s", path)
            log.info("print files: kept %s from %s (%s)", name, pid, human_bytes(path.stat().st_size if path else 0))
        except asyncio.CancelledError:
            with self._lock:
                rec["state"] = QUEUED
                rec["tries"] = max(0, rec.get("tries", 1) - 1)
            raise
        except Exception as e:                                 # noqa: BLE001 - counted, retried, then said in words
            why = getattr(e, "reason", None) or str(e) or type(e).__name__
            if isinstance(e, OSError) and not getattr(e, "errno", None):
                why = f"{why}; the printer may still be writing it"
            log.warning("print files: could not copy %s from %s: %s", name, pid, why)
            if "no longer has this file" in why:
                self._set(rec, GONE)
            else:
                self._set(rec, FAILED, f"Copying it from the printer failed ({why}). "
                          + ("The hub will try again." if rec.get("tries", 0) < MAX_TRIES else "The hub has stopped trying."))
        finally:
            self._busy = False
            self._progress.pop(key, None)
            await asyncio.to_thread(hostos.rmtree, scratch, ignore_errors=True)
        return True

    def heal_suffixless(self) -> int:
        """Give a kept printer file with no ending the ending its content says it has, then read it again. Returns how
        many were healed. Never raises.

        Files kept from a Bambu before ``stored_name`` existed sit under the job's bare name, and a kept file is never
        fetched again, so without this the H3C's first prints would stay pictureless for good."""
        healed = 0
        with self._lock:
            recs = [r for r in self._load() if r.get("state") == KEPT and r.get("gcode_id")]
        for rec in recs:
            try:
                entry = self.library.entry(rec["gcode_id"]) or {}
                path = self.library.file_path(entry)
                if path is None or path.name.lower().endswith(FILE_SUFFIXES):
                    continue
                suffix = sniffed_suffix(path)
                if suffix is None:
                    continue
                new = self.library.restore_suffix(rec["gcode_id"], suffix)
                if new is None:
                    continue
                with self._lock:
                    self._describe(rec, new)
                    self._save()
                self.link(rec)
                healed += 1
                log.info("print files: gave %s its ending back (%s)", rec.get("file"), new.name)
            except Exception:                                  # noqa: BLE001 - one bad entry must not stop the others
                log.exception("print files: could not heal %s", rec.get("file"))
        return healed

    def heal_empty(self) -> int:
        """Undo every copy an older hub KEPT with no content (0 bytes, or a 3MF that is not a zip), so the print is asked for
        again. Returns how many records were reset. Never raises.

        The record goes back to QUEUED with no copy; the empty file leaves the hub's own hidden store when no other record
        uses it (never a file in the customer's folder: ``LibraryStore.delete`` only removes what the hub stores)."""
        fixed = 0
        with self._lock:
            recs = [r for r in self._load() if r.get("state") == KEPT and r.get("gcode_id")]
        for rec in recs:
            try:
                gid = rec["gcode_id"]
                path = self.library.file_path(self.library.entry(gid) or {})
                if path is not None and unusable_copy(path) is None:
                    continue
                if path is None and self.library.entry(gid) is not None:
                    continue                                   # a file we cannot see is not proof it is empty
                with self._lock:
                    rec.update({"state": QUEUED, "gcode_id": None, "sha256": None, "kept_at": None, "why": None,
                                "tries": 0, "last_try": None, "has_picture": False,
                                "source_id": None, "source_how": None})
                    self._save()
                    shared = any(r is not rec and r.get("gcode_id") == gid for r in self._load())
                if not shared and path is not None and self.library.entry(gid) is not None:
                    try:
                        self.library.delete(gid)
                    except LibraryError as e:
                        log.warning("print files: could not remove the empty copy %s: %s", gid, e)
                fixed += 1
                log.info("print files: %s was kept with no content; asking the printer for it again", rec.get("file"))
            except Exception:                                  # noqa: BLE001 - one bad entry must not stop the others
                log.exception("print files: could not heal %s", rec.get("file"))
        return fixed

    def adopt_gone(self) -> int:
        """Once at start: every print whose file had left the printer gets another look on this Mac (a hub older than
        `_adopt_local` marked them gone without looking). Blocking."""
        with self._lock:
            gone = [r for r in self._load() if r.get("state") == GONE and not r.get("gcode_id")]
        return sum(1 for r in gone if self._adopt_local(r, r.get("printer_size")))

    def _adopt_local(self, rec: dict[str, Any], size: int | None) -> bool:
        """Keep this print's G-code from a file already on this Mac: the ONE file of exactly this name in the PrinterPilot
        folder (two folders down), of exactly the printer's size when that is known. True when kept. Blocking."""
        name = rec["file"].rsplit("/", 1)[-1]
        hits = [p for p in _walk_named(self.library.folder, name, 2) if size is None or _size(p) == size]
        if len(hits) > 1 and len({_size(p) for p in hits}) == 1:
            # The same file kept twice (folder has `_from_mbp/` copies): one choice when the bytes are the same.
            try:
                if len({_sha256(p) for p in hits}) == 1:
                    hits = hits[:1]
            except OSError:
                return False
        if len(hits) != 1:
            return False
        try:
            gid, sha = self._keep_gcode(hits[0], rec["file"], rec["printer_id"])
        except (OSError, LibraryError) as e:
            log.info("print files: could not keep %s from %s: %s", rec["file"], hits[0], e)
            return False
        path = self.library.file_path(self.library.entry(gid) or {})
        with self._lock:
            rec.update({"state": KEPT, "gcode_id": gid, "sha256": sha, "kept_at": _now_iso(), "why": None,
                        "kept_from": str(hits[0])})
            if rec.get("printer_size") is None:
                rec["printer_size"] = _size(hits[0])
            if path is not None:
                self._describe(rec, path)
            self._save()
        self.link(rec)
        log.info("print files: kept %s from this Mac (%s)", rec["file"], hits[0])
        return True

    def _set(self, rec: dict[str, Any], state: str, why: str | None = None) -> None:
        with self._lock:
            if rec.get("state") == state and rec.get("why") == why:
                return
            rec["state"], rec["why"] = state, why
            self._save()

    def _describe(self, rec: dict[str, Any], path: Path) -> None:
        """What the file says about itself: its title, how many slicer settings it carries, whether it has a picture,
        and the objects it prints (for linking)."""
        from . import gcode_settings, thumbnails
        from .print_name import display
        try:
            if path.suffix.lower() in GCODE_SUFFIXES:
                try:
                    rec["settings_count"] = len(gcode_settings.read_settings_from_file(path))
                except Exception:                              # noqa: BLE001 - no block is "0", not an error
                    rec["settings_count"] = 0
                rec["objects"] = sorted(gcode_objects(path))
            else:
                rec["objects"] = sorted(model_objects(path))
            rec["has_picture"] = thumbnails.extract(path) is not None
            real = None
            if path.suffix.lower() == ".3mf":              # the kept file is the WHOLE 3MF, so the plate name may be read
                try:
                    from .print_name import read_title
                    real = read_title(path, whole=True)
                except Exception:                          # noqa: BLE001 - no title is "Unnamed model", not an error
                    real = None
            rec["title"] = display(rec["file"], real)[0]
        except OSError as e:
            log.info("print files: could not read %s: %s", path, e)

    # ---- linking a print's file to its model
    def _drop_words(self) -> list[str]:
        words: set[str] = set()
        for e in self.entries().values():
            for k in ("name", "model", "brand"):
                v = str(e.get(k) or "")
                words.update(t for t in re.split(r"[\s_\-+()]+", v.lower()) if t)
                words.add(re.sub(r"[^a-z0-9]", "", v.lower()))
            words.add(re.sub(r"[^a-z0-9]", "", f"{e.get('model') or ''}".lower()))
        words.discard("")
        return sorted(words)

    def candidates(self) -> list[dict[str, Any]]:
        """Every model on this Mac a print could have been made from: the Library (not the hub's own kept G-codes),
        then model files in the PrinterPilot folder and Downloads. One row per real file."""
        out: dict[str, dict[str, Any]] = {}
        try:
            for e in self.library.entries():
                if e.get("origin") == ORIGIN_PRINTER or e.get("bookmark"):
                    continue
                p = self.library.file_path(e)
                if p is not None and p.suffix.lower() in MODEL_SUFFIXES:
                    out.setdefault(os.path.realpath(p), {"path": p, "name": p.name, "library_id": e["id"]})
        except LibraryError:
            pass
        for d in self.search_dirs():
            try:
                for p in d.iterdir():
                    if p.is_file() and p.suffix.lower() in MODEL_SUFFIXES and not p.name.startswith("."):
                        out.setdefault(os.path.realpath(p), {"path": p, "name": p.name})
            except OSError:
                continue
        return list(out.values())

    def slice_dirs(self, rec: dict[str, Any]) -> list[Path]:
        """Where a model sliced ON THIS MAC may still sit (the U1 helmet was sliced here from /tmp/helmet_fix/h_tilt13.stl,
        and the print said "Original model not found yet"): the folder the G-code was picked up from and every
        folder directly inside the temporary folder. Only ever searched for an
        EXACT model file name the G-code itself names, so it can never link a look-alike."""
        if self._slice_dirs is not None:
            return list(self._slice_dirs)
        out: list[Path] = []
        if rec.get("kept_from"):
            out.append(Path(rec["kept_from"]).parent)
        for root in (Path("/tmp"),):
            out.append(root)
            try:
                with os.scandir(root) as it:
                    out += [Path(e.path) for e in it if e.is_dir(follow_symlinks=False) and not e.name.startswith(".")]
            except OSError:
                continue
        return out

    def _sliced_here(self, rec: dict[str, Any], gcode: Path) -> tuple[Path, str] | None:
        """(the model file, the sentence) when the G-code names ONE model file that exists where we slice, else None.
        Several files of that name with DIFFERENT bytes link nothing (never a guess)."""
        names = gcode_object_files(gcode)
        if len(names) != 1:
            return None
        name = next(iter(names))
        hits: list[Path] = []
        for d in self.slice_dirs(rec):
            p = d / name
            try:
                if p.is_file() and not p.is_symlink():
                    hits.append(p)
            except OSError:
                continue
        if not hits:
            return None
        if len({_sha256(h) for h in hits}) != 1:
            return None
        return hits[0], f"Sliced on this Mac from {name}, kept in your Library."

    def link(self, rec: dict[str, Any], cands: list[dict[str, Any]] | None = None) -> None:
        """Find this record's model, if it has none yet. Writes the record (and the G-code's Library entry)."""
        if rec.get("source_how") in EXACT_HOWS or rec.get("state") != KEPT:
            return
        gid = rec.get("gcode_id")
        e = self.library.entry(gid) if gid else None
        path = self.library.file_path(e) if e else None
        if path is None:
            return
        if path.suffix.lower() == ".3mf" and carries_model(path):
            found, how, sentence = {"library_id": gid, "path": path, "name": path.name}, "embedded", \
                "The printer's job file carries its own model."
        else:
            objects = set(rec.get("objects") or [])
            if cands is None:
                cands = self.candidates()
            for c in cands:
                if "objects" not in c:
                    c["objects"] = self._model_objects(Path(c["path"]))
            found, how, sentence = pick_source(rec["file"], objects, cands, self._drop_words())
            if found is None:
                here = self._sliced_here(rec, path)
                if here is not None:
                    # COPIED into the Library, not registered in place: a temporary folder is emptied by the system.
                    try:
                        return self._link_kept(rec, gid, self._keep_model(here[0]), "objects", here[1])
                    except (OSError, LibraryError) as e:
                        log.info("print files: could not keep %s: %s", here[0], e)
        sid = None
        if found is not None:
            sid = found.get("library_id") or self._register(Path(found["path"]))
        with self._lock:
            if sid != rec.get("source_id") or sentence != rec.get("source_sentence"):
                rec.update({"source_id": sid, "source_how": how or None, "source_sentence": sentence})
                self._save()
        if gid:
            self.library.set_fields(gid, {"source_model_id": sid})

    def _link_kept(self, rec: dict[str, Any], gid: str | None, sid: str, how: str, sentence: str) -> None:
        with self._lock:
            rec.update({"source_id": sid, "source_how": how, "source_sentence": sentence})
            self._save()
        if gid:
            self.library.set_fields(gid, {"source_model_id": sid})

    def _model_objects(self, p: Path) -> set[str]:
        try:
            st = p.stat()
        except OSError:
            return set()
        k = (str(p), st.st_mtime, st.st_size)
        if k not in self._objects:
            if len(self._objects) > 2000:
                self._objects.clear()
            self._objects[k] = model_objects(p)
        return self._objects[k]

    def _register(self, p: Path) -> str | None:
        """A model found in the PrinterPilot folder or Downloads becomes a Library entry, LEFT WHERE IT IS."""
        existing = self.library.entry_for_path(str(p))
        if existing is not None:
            return existing["id"]
        try:
            inside = os.path.realpath(p).startswith(os.path.realpath(self.library.folder) + os.sep)
            return self.library.register(f"linked:{os.path.realpath(p)}", p, LOC_FOLDER if inside else LOC_IN_PLACE)["id"]
        except (LibraryError, OSError) as e:
            log.info("print files: could not list %s in the Library: %s", p, e)
            return None

    def relink(self, force: bool = False) -> int:
        """Try again to link every kept file that has no model yet, but only when the Library or the folders changed
        (or ``force``). A model added later is found without anyone asking."""
        stamp = self._candidate_stamp()
        if not force and stamp <= self._linked_at:
            return 0
        self._linked_at = stamp
        with self._lock:
            open_ = [r for r in self._load() if r.get("state") == KEPT and not r.get("source_id")]
        if not open_:
            return 0
        cands = self.candidates()
        for r in open_:
            self.link(r, cands)
        return sum(1 for r in open_ if r.get("source_id"))

    def _candidate_stamp(self) -> float:
        t = 0.0
        for p in [self.library.root / "index.json", *self.search_dirs()]:
            try:
                t = max(t, p.stat().st_mtime)
            except OSError:
                continue
        return t

    # ---- "Find the original": search wider, show candidates, the customer picks
    def find_places(self) -> list[tuple[str, Path]]:
        """Where a print's model might be on this Mac, widest reasonable net, each with the words the app shows. Only places that
        exist. A mounted backup volume's Downloads and Desktop are included: the user's older models live there."""
        if self._find_places is not None:
            return [(n, p) for n, p in self._find_places if _readable_dir(p)]
        home = Path.home()
        out = [("your PrinterPilot folder", self.library.folder), ("Downloads", home / "Downloads"),
               ("Desktop", home / "Desktop"), ("code/pp-models", home / "code" / "pp-models")]
        try:
            for vol in sorted(Path("/Volumes").iterdir()):
                if os.path.realpath(vol) == "/":
                    continue                     # the Mac's own disk, already covered above
                for user in sorted((vol / "Users").glob("*")) if (vol / "Users").is_dir() else []:
                    out += [(f"{vol.name}: Downloads", user / "Downloads"), (f"{vol.name}: Desktop", user / "Desktop")]
                out.append((vol.name, vol / "3D printer stuff"))
        except OSError:
            pass
        return [(n, p) for n, p in out if _readable_dir(p)]

    def find_original(self, printer_id: str, file: str, shape_budget_s: float = 60.0) -> dict[str, Any]:
        """Candidates for the model a print was made from, BEST FIRST, for the customer to choose between. Never links
        anything. A candidate shares at least one of the words the customer typed into the file name (the slicer's and
        printer's words, counts and scales dropped: "16x_Wyverns_60pct_SV08Max" -> "wyverns"), and the objects inside
        it, when both files name them, count for more."""
        words = query_words(file, self._drop_words())
        rec = self.find(printer_id, file)
        objects = set((rec or {}).get("objects") or [])
        kept = self.kept_path(printer_id, file)
        printed = gcode_shape(kept) if kept is not None and kept.suffix.lower() in GCODE_SUFFIXES else None
        deadline = time.monotonic() + shape_budget_s
        measured = unmeasured = 0
        seen: set[str] = set()
        found: list[dict[str, Any]] = []
        lib_paths: dict[str, str] = {}
        try:
            for e in self.library.entries():
                p = self.library.file_path(e) if e.get("origin") != ORIGIN_PRINTER else None
                if p is not None:
                    lib_paths[os.path.realpath(p)] = e["id"]
        except LibraryError:
            pass
        cands: list[tuple[str, Path]] = [("your Library", Path(p)) for p in lib_paths]
        budget = [FIND_MAX_FILES]
        for label, root in self.find_places():
            cands += [(label, p) for p in _walk_models(root, FIND_DEPTH, budget)]
        for label, p in cands:
            real = os.path.realpath(p)
            if real in seen:
                continue
            seen.add(real)
            mine = set(query_words(p.name, self._drop_words()).split())
            hit = _overlap(set(words.split()), mine)
            scale = None
            if printed is not None:
                if time.monotonic() < deadline:
                    shape = self._shape(p)
                    measured += 1
                    scale = shape_scale(printed, shape) if shape else None
                else:
                    unmeasured += 1
            if not hit and scale is None:
                continue
            shared = len(objects & self._model_objects(p)) if objects and hit else 0
            try:
                st = p.stat()
            except OSError:
                continue
            why = []
            if scale is not None:
                why.append(f"Same shape: this model at {round(scale * 100)}% is exactly the size of what the print made "
                           f"({printed[0]:.0f} x {printed[1]:.0f} x {printed[2]:.0f} mm).")
            if hit:
                why.append("Its name shares " + ", ".join(f'"{w}"' for w in words.split() if w in mine
                                                          or w in "".join(mine)) + " with the print's.")
            if shared:
                why.append(f"It holds {shared} of the objects the print made.")
            found.append({"path": str(p), "name": p.name, "where": label, "size": st.st_size,
                          "modified": datetime.fromtimestamp(st.st_mtime, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                          "library_id": lib_paths.get(real), "score": round(hit + 2 * shared + (5 if scale else 0), 3),
                          "objects_shared": shared, "scale": round(scale, 3) if scale else None, "why": " ".join(why)})
        found.sort(key=lambda c: (c["score"], c["library_id"] is not None, c["modified"]), reverse=True)
        # The same file kept in two places (a backup, a "_from_mbp" copy) is ONE choice: the best-placed copy stands.
        once: dict[tuple[str, int], dict[str, Any]] = {}
        for c in found:
            once.setdefault((c["name"].lower(), c["size"]), c)
        found = list(once.values())
        # ...and the same BYTES under another name (Borealis_v1.0.3mf is Borealis-Fullsize_370mm...(2).3mf).
        by_size: dict[int, list[dict[str, Any]]] = {}
        for c in found:
            by_size.setdefault(c["size"], []).append(c)
        drop: set[int] = set()
        for group in by_size.values():
            if len(group) < 2:
                continue
            seen_sha: set[str] = set()
            for c in group:
                try:
                    h = _sha256(Path(c["path"]))
                except OSError:
                    continue
                if h in seen_sha:
                    drop.add(id(c))
                seen_sha.add(h)
        found = [c for c in found if id(c) not in drop]
        if self._shapes_dirty:
            self._save_shapes()
        note = None
        if printed is None:
            note = "This print's file does not say the size of its objects, so models were matched by name only."
        elif unmeasured:
            note = (f"Compared the shape of {measured} models; {unmeasured} more were not measured in the time allowed. "
                    "Ask again to look further.")
        return {"query": words, "local": found[:FIND_MAX_RESULTS], "shape_note": note,
                "printed_size_mm": [round(v, 1) for v in printed] if printed else None,
                "searched": [label for label, _ in self.find_places()]}

    def _shape(self, p: Path) -> tuple[float, float, float] | None:
        """A model's size, measured once per file version and REMEMBERED ON DISK: measuring a 400-file backup takes about
        a minute, which a tap must not wait for twice."""
        try:
            st = p.stat()
        except OSError:
            return None
        k = f"{p}|{st.st_mtime}|{st.st_size}"
        shapes = self._load_shapes()
        if k not in shapes:
            got = model_shape(p)
            with self._shape_lock:
                shapes[k] = list(got) if got else None
                self._shapes_dirty += 1
            if self._shapes_dirty >= 20:
                self._save_shapes()
        v = shapes.get(k)
        return tuple(v) if v else None

    def _load_shapes(self) -> dict[str, Any]:
        if self._shapes is None:
            try:
                d = json.loads((self.root / "model_shapes.json").read_text(encoding="utf-8"))
                self._shapes = d if isinstance(d, dict) else {}
            except (OSError, ValueError):
                self._shapes = {}
        return self._shapes

    def _save_shapes(self) -> None:
        shapes = self._load_shapes()
        with self._shape_lock:
            if len(shapes) > 20000:                   # a ceiling: old entries go first
                for k in list(shapes)[: len(shapes) - 20000]:
                    shapes.pop(k, None)
            snapshot = dict(shapes)
        try:
            self.root.mkdir(parents=True, exist_ok=True)
            tmp = self.root / "model_shapes.json.tmp"
            tmp.write_text(json.dumps(snapshot), encoding="utf-8")
            hostos.replace(tmp, self.root / "model_shapes.json")
            self._shapes_dirty = 0
        except OSError as e:
            log.info("print files: could not remember model sizes: %s", e)

    def warm_shapes(self, budget_s: float = 600.0) -> int:
        """Measure every model in the places "Find the original" looks, ahead of being asked. Low priority, once."""
        deadline, n = time.monotonic() + budget_s, 0
        budget = [FIND_MAX_FILES]
        for _label, root in self.find_places():
            for p in _walk_models(root, FIND_DEPTH, budget):
                if time.monotonic() > deadline:
                    break
                self._shape(p)
                n += 1
        self._save_shapes()
        return n

    def pick(self, printer_id: str, file: str, *, path: str | None = None, library_id: str | None = None,
             started_at: Any = None, scale: float | None = None) -> dict[str, Any]:
        """The customer chose this model as the print's original: link it for good (`how = "picked"`). Returns the
        print's `files` view. Raises ValueError in words when there is nothing to link."""
        rec = self.find(printer_id, file, started_at)
        if rec is None:
            raise ValueError("The hub keeps no file for this print yet.")
        if library_id:
            e = self.library.entry(library_id)
            if e is None or self.library.file_path(e) is None:
                raise ValueError("That model is no longer in your Library.")
            sid = library_id
        elif path:
            p = Path(path)
            if not p.is_file() or p.suffix.lower() not in MODEL_SUFFIXES:
                raise ValueError(f"{p.name} is not a model file the hub can use.")
            sid = self._register(p)
            if sid is None:
                raise ValueError("The hub could not add that model to your Library.")
        else:
            raise ValueError("Say which model: a path or a Library id.")
        if scale is not None and not (isinstance(scale, (int, float)) and 0.01 <= float(scale) <= 50):
            raise ValueError("The scale must be a number like 0.6 for 60%.")
        at = f" at {round(float(scale) * 100)}%" if scale is not None and abs(float(scale) - 1) > 0.005 else ""
        with self._lock:
            rec.update({"source_id": sid, "source_how": "picked", "source_scale": float(scale) if scale else None,
                        "source_sentence": f"You confirmed this is the original{at}."})
            self._save()
        if rec.get("gcode_id"):
            self.library.set_fields(rec["gcode_id"], {"source_model_id": sid})
        return self.view(rec)

    # ---- the backfill
    async def backfill(self) -> dict[str, int]:
        """Once over history: every file each printer still holds and every print the recorder has, queued for the
        fetcher. Read-only on the printers (one file-list GET each). Downloads happen in the loop, one at a time."""
        counts = {"queued": 0, "listed": 0}
        ents = self.entries()
        complete = True                  # every printer was connected and, where it lists files, listed them
        for pid in ents:
            d = self.drivers(pid)
            if d is None:
                complete = False
                continue
            if _overrides(d, "fetch_file"):
                try:
                    listing = await self._listing(pid, d)
                except Exception as e:                         # noqa: BLE001 - offline now: the prints still queue
                    log.info("print files: backfill could not list %s: %s", pid, e)
                    listing = None
                    complete = False
                for name, row in (listing or {}).items():
                    before = len(self._load())
                    self.want(pid, name, size=int(row.get("size") or 0) or None, modified=row.get("modified"))
                    counts["listed"] += 1
                    counts["queued"] += len(self._load()) - before
            if self.prints is not None and self._can_fetch(pid):
                try:
                    rows = await asyncio.to_thread(self.prints, pid)
                except Exception:                              # noqa: BLE001
                    rows = []
                for r in rows:
                    if r.get("file") and self.find(pid, r["file"], r.get("started_at")) is None:
                        self.want(pid, r["file"], started_at=r.get("started_at"))
                        counts["queued"] += 1
        # Done only when every printer answered: one that was off is backfilled at the next start (or by asking).
        if complete:
            with self._lock:
                self.root.mkdir(parents=True, exist_ok=True)
                (self.root / "print_files_backfilled").write_text(_now_iso() + "\n", encoding="utf-8")
        counts["complete"] = int(complete)
        self._wake.set()
        return counts

    def backfilled(self) -> bool:
        return (self.root / "print_files_backfilled").exists()


_SENTENCE = {
    KEPT: "Kept on this Mac.",
    QUEUED: "The hub is about to copy this print's file from the printer.",
    FETCHING: "Getting this print's file from the printer.",
    WAITING: "The hub copies this file from the printer once it has finished printing.",
    FAILED: "Copying this print's file from the printer failed. The hub will try again.",
    GONE: "The printer no longer has this file, so there was no copy for the hub to keep.",
    UNSUPPORTED: "This printer does not let the hub copy its files.",
    TOO_BIG: "This file is larger than the hub keeps from a printer.",
    NO_ROOM: "The Mac is low on disk space, so the hub has not copied this file. Free some space and it will.",
}


def _rkey(rec: dict[str, Any]) -> str:
    return f"{rec['printer_id']}\n{rec['file']}\n{rec.get('created_at')}"


def unusable_copy(path: Path) -> str | None:
    """Why a downloaded file must NOT be kept as a print's copy, or None when it may be.

    The A1's "robot ams" had no picture, ever. The printer handed over a 0-byte file while it was still writing its cache; the hub
    kept it ("Kept on this Mac"), and because kept files are keyed by the hash of their bytes, the hash of NOTHING joined it to an
    older empty stub (SAMPLECOLOURS.3mf). A kept file is never fetched again, so no picture could ever come. An empty file, or a 3MF
    that is not a zip, is a failed copy: counted, retried, never kept."""
    try:
        size = path.stat().st_size
    except OSError as e:
        return f"the copy cannot be read ({e.strerror})"
    if size == 0:
        return "the printer handed over an empty file"
    if path.suffix.lower() == ".3mf" and not zipfile.is_zipfile(path):
        return "the printer handed over a 3MF that is not a complete file"
    return None


def _sha256(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def _overrides(d: Any, name: str) -> bool:
    """True when the driver really implements ``name`` (not the base class's Unsupported)."""
    from .drivers.base import Driver
    m = getattr(type(d), name, None)
    return m is not None and m is not getattr(Driver, name, None)


async def _bambu_job(d: Any) -> str | None:
    """The file name a Bambu's job is recorded under (the same name the recorder and the printer row use)."""
    try:
        st = await d.status()
    except Exception:                                          # noqa: BLE001
        return None
    job = st.get("job") if isinstance(st, dict) else None
    return (job or {}).get("file") or None
