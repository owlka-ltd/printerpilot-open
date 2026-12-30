"""NOTHING PRINTS WITH THE BED UNDER 50 C.

WHAT HAPPENED. A Claude session sliced a paddle, a helmet and a shield for the SV08 Max by calling ``runner.slice``
directly. Nothing named the build plate, so Orca's command line used its own default, the Cool Plate, which for PLA is a
35 C bed. The paddle ran for hours on a 35 C bed and failed. ``printer_limits.json`` already said the SV08 uses the High
Temp Plate (65 C), and ``slicer/service.py`` already applied it, but only on the service's own path.

THE RULE, applied in three places, all reading the G-code itself rather than any setting that claims to describe it:

* **Slicing** (``slicer/runner.py``, the layer every slice goes through): the finished file is read, and if it heats the
  bed to under 50 C the file is deleted and the slice is refused in words.
* **Queueing** (``print_queue.QueueStore.add``): a file whose bed is under 50 C is not taken into the queue.
* **Starting** (``print_queue.QueueService.start`` on the hub's own copy, and ``MoonrakerDriver.send`` on the file in
  the printer's storage, which covers files the hub never sliced). The whole file is judged and the answer kept
  (``bed_verdicts``); the head alone decides only when the whole cannot be read, or the printer is printing.

* **Starting a file on a Bambu** (``BambuDriver._check_bed_floor``): the file is read back from the printer over FTPS and
  EVERY plate must set the bed itself to 50 C or more (``check_every_plate``). A Bambu's start block is the file's own, so
  a plate that sets nothing would print cold and is refused, unlike below; lowering the bed after the last plastic is down
  is a cool-down and does not count. A file that cannot be read is refused.
* **A file on a Klipper printer that cannot be read** and has no bed figure in its metadata is refused too (read twice).

* **Carrying on or starting by another door** (``executor``, ``MoonrakerDriver._check_sd_start``): a resume with the bed
  target under 50 is refused and the person sets it first; a ``PRINT_START`` told a cold bed is refused in any state; the
  console's ``M23``/``M24`` get the file checks a start gets.

There is NO exception for a plate the customer chose: the user's rule is any printer, any material.

WHAT THE FILE IS SAID TO DO, precisely. Every ``M140``/``M190`` line's ``S`` (or ``R``) value is read from the code part
of the line, never a comment, plus the ``BED=``/``BED_TEMP=``/``BEDTEMP=`` parameter of a Klipper ``PRINT_START`` /
``START_PRINT`` call. Then:

* the PRINT'S bed is the first non-zero bed setting. Under 50 is refused.
* a file whose only bed settings are 0 never heats the bed: refused.
* a later non-zero setting under 50 lowers the bed mid-print: refused.
* ``M140 S0`` after the bed was heated is the end of the print switching it off, and is fine -- unless plastic is laid
  after it, which is refused like a lowered bed. Commands and macro calls are read in file order, and only they count as
  heating: a slicer's ``M140 S0`` before its start macro is not a bed switched off.
* a file that says nothing at all about the bed is NOT refused: the hub cannot tell, and says so in the result (a
  printer whose start macro heats the bed from its own config would otherwise never print). If a slicer config comment
  (``; first_layer_bed_temperature = N``) is present it is used in place of the missing command.

THREAT MODEL: a default nobody chose, a forgotten plate, a script that skipped the service. It is not defence against a
deliberately disguised file.
"""
from __future__ import annotations

import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

FLOOR_C = 50.0

# A line's CODE part: `M140 S65 ; set bed temp` -> `M140 S65`. Anchored at a line start; lowercase is legal G-code.
_BED_CMD = re.compile(rb"^[ \t]*(?:N\d+[ \t]+)?M1[49]0\b([^;\r\n]*)", re.M | re.I)
_BED_VAL = re.compile(rb"\b[SR][ \t]*(-?\d+(?:\.\d+)?)", re.I)
_START_CALL = re.compile(rb"^[ \t]*(?:PRINT_START|START_PRINT)\b([^;\r\n]*)", re.M | re.I)
_START_BED = re.compile(rb"\b(?:BED|BED_TEMP|BEDTEMP|BED_TEMPERATURE)[ \t]*=[ \t]*(-?\d+(?:\.\d+)?)", re.I)
_CONFIG_BED = re.compile(rb"^; (?:first_layer_bed_temperature|bed_temperature_initial_layer_single) = (\d+(?:\.\d+)?)",
                         re.M)

CHUNK = 8 * 1024 * 1024

# A move that lays plastic: across the bed (X or Y) with a POSITIVE E. A retraction or an unload has E negative or no X/Y.
# Either case, `G01`, a line number, and `X.5` are all moves a printer takes.
_LAYS_PLASTIC = re.compile(rb"^[ \t]*(?:N\d+[ \t]+)?G0*[0-3](?!\d)(?=[^;\r\n]*[XY][ \t]*-?\.?\d)[^;\r\n]*"
                           rb"E[ \t]*(?:\d*\.\d*[1-9]|[1-9])", re.M | re.I)


@dataclass
class Reading:
    settings: list[float] = field(default_factory=list)   # every bed setting the code makes, in file order
    config_c: float | None = None                         # the slicer config comment's first-layer bed, if any
    printed_bed_off: bool = False                         # plastic was laid after the heated bed was switched off
    heated: bool = False                                  # scan state: the bed has been set to the floor or more
    off: bool = False                                     # scan state: ... and switched off since

    @property
    def print_bed_c(self) -> float | None:
        """The bed the print runs on: the first non-zero setting, else 0 if the code only ever sets 0, else the
        slicer comment, else unknown."""
        for v in self.settings:
            if v > 0:
                return v
        if self.settings:
            return 0.0
        return self.config_c

    @property
    def lowered_to_c(self) -> float | None:
        """A non-zero setting under the floor AFTER the bed was first heated, i.e. the bed lowered mid-print."""
        heated = False
        for v in self.settings:
            if v > 0 and not heated:
                heated = True
                continue
            if heated and 0 < v < FLOOR_C:
                return v
        return None

    def to_dict(self) -> dict:
        return {"print_bed_c": self.print_bed_c, "lowered_to_c": self.lowered_to_c, "settings_seen": len(self.settings)}


def _bed_events(data: bytes) -> list[tuple[int, int, float]]:
    """``(start, end, °C)`` of every bed command AND every start macro told a bed, in the order the file runs them."""
    found = []
    for command, value in ((_BED_CMD, _BED_VAL), (_START_CALL, _START_BED)):
        for m in command.finditer(data):
            v = value.search(m.group(1))
            if v:
                found.append((m.start(), m.end(), float(v.group(1))))
    return sorted(found)


def _scan_bytes(data: bytes, r: Reading) -> None:
    if r.config_c is None:
        c = _CONFIG_BED.search(data)
        if c:
            r.config_c = float(c.group(1))
    pos = 0
    for start, end, t in _bed_events(data):       # only a command or a macro heats: a settings comment never does
        if r.off and not r.printed_bed_off and _LAYS_PLASTIC.search(data, pos, start):
            r.printed_bed_off = True
        pos = end
        r.settings.append(t)
        if t >= FLOOR_C:
            r.heated, r.off = True, False
        elif t == 0 and r.heated:
            r.off = True
    if r.off and not r.printed_bed_off and _LAYS_PLASTIC.search(data, pos):
        r.printed_bed_off = True


def _scan_stream(chunks: Iterable[bytes], r: Reading) -> None:
    """Scan in chunks, carrying any incomplete last line into the next chunk so no line is split."""
    r.heated = r.off = False                              # each plate is its own print
    carry = b""
    for chunk in chunks:
        data = carry + chunk
        cut = data.rfind(b"\n") + 1
        if cut == 0:
            carry = data
            continue
        _scan_bytes(data[:cut], r)
        carry = data[cut:]
    if carry:
        _scan_bytes(carry, r)


def _file_chunks(f) -> Iterable[bytes]:
    while True:
        b = f.read(CHUNK)
        if not b:
            return
        yield b


def read_text(text: str | bytes) -> Reading:
    """Read a piece of G-code (for example the head of a file on a printer)."""
    r = Reading()
    _scan_bytes(text.encode("utf-8", "replace") if isinstance(text, str) else text, r)
    return r


def read_file(path: str | Path) -> Reading:
    """Read a whole G-code file, or every plate's G-code inside a ``.gcode.3mf`` / ``.3mf`` project."""
    p = Path(path)
    r = Reading()
    if p.suffix.lower() == ".3mf":
        with zipfile.ZipFile(p) as z:
            for n in sorted(z.namelist()):
                if n.lower().endswith(".gcode"):
                    with z.open(n) as f:
                        _scan_stream(_file_chunks(f), r)
        return r
    with open(p, "rb") as f:
        _scan_stream(_file_chunks(f), r)
    return r


_read_cache: dict[tuple[str, int, int], Reading] = {}
_READ_CACHE_MAX = 256


def read_file_cached(path: str | Path) -> Reading:
    """``read_file``, remembered per file VERSION (path, size, modification time), so a screen that asks every few seconds
    reads a 100 MB job once. A changed file is a new version and is read again. Raises as ``read_file`` does."""
    p = Path(path)
    st = p.stat()
    key = (str(p), st.st_size, st.st_mtime_ns)
    hit = _read_cache.get(key)
    if hit is not None:
        return hit
    r = read_file(p)
    if len(_read_cache) >= _READ_CACHE_MAX:
        _read_cache.clear()
    _read_cache[key] = r
    return r


def highest_bed_c(reading: Reading) -> float | None:
    """The hottest bed target the file sets (or the slicer's comment when the code sets none), None when it says
    nothing. What a start sheet shows as "bed"."""
    hot = [v for v in reading.settings if v > 0]
    if hot:
        return max(hot)
    return reading.config_c


def refusal(reading: Reading, name: str = "This file") -> tuple[str, str] | None:
    """``(reason, fix)`` in plain words when the file must not print, else None."""
    fix = ("Slice it again for a build plate whose bed temperature is 50°C or more (for PLA on the SV08 Max that is the "
           "High Temp Plate, 65°C), or raise the bed temperature in the slicer settings.")
    bed = reading.print_bed_c
    if bed is not None and bed <= 0:
        return (f"{name} never heats the bed (it sets the bed to 0°C). PrinterPilot does not print with the bed under "
                f"50°C, because the first layer will not stick.", fix)
    if bed is not None and bed < FLOOR_C:
        return (f"{name} heats the bed to only {bed:g}°C. PrinterPilot does not print with the bed under 50°C, because "
                f"the first layer will not stick.", fix)
    low = reading.lowered_to_c
    if low is not None:
        return (f"{name} lowers the bed to {low:g}°C partway through the print. PrinterPilot does not print with the "
                f"bed under 50°C, because the print can come loose.", fix)
    if reading.printed_bed_off:
        return (f"{name} switches the bed off partway through the print. PrinterPilot does not print with the bed under "
                f"50°C, because the print can come loose.", fix)
    return None


def plate_readings(path: str | Path) -> list[tuple[str, Reading]]:
    """``(member, reading)`` for EACH plate's G-code of a 3MF, or one ``("", reading)`` for a plain G-code file. Unlike
    ``read_file`` the plates are not run together, so one hot plate cannot hide a cold or silent one. Empty when a 3MF
    holds no G-code at all. Raises ``OSError`` / ``zipfile.BadZipFile`` for a file that cannot be read."""
    p = Path(path)
    if not (p.suffix.lower() == ".3mf" or zipfile.is_zipfile(p)):
        return [("", read_file(p))]
    out: list[tuple[str, Reading]] = []
    with zipfile.ZipFile(p) as z:
        for n in sorted(z.namelist()):
            if n.lower().endswith(".gcode"):
                r = Reading()
                with z.open(n) as f:
                    _scan_stream(_file_chunks(f), r)
                out.append((n, r))
    return out


def _prints_after_cooling(chunks: Iterable[bytes]) -> bool:
    """Is any plastic laid after the bed is first set under the floor (and not off)? No = a cool-down at the very end."""
    heated = cooled = False
    carry = b""
    for chunk in chunks:
        data = carry + chunk
        cut = data.rfind(b"\n") + 1
        data, carry = data[:cut], data[cut:]
        start = 0
        if not cooled:
            for _, end, c in _bed_events(data):
                if c >= FLOOR_C:
                    heated = True
                elif c > 0 and heated:
                    cooled, start = True, end
                    break
        if cooled and _LAYS_PLASTIC.search(data, start):
            return True
    return bool(cooled and carry and _LAYS_PLASTIC.search(carry))


def _cool_down_only_at_the_end(path: Path, member: str) -> bool:
    if member:
        with zipfile.ZipFile(path) as z, z.open(member) as f:
            return not _prints_after_cooling(_file_chunks(f))
    with open(path, "rb") as f:
        return not _prints_after_cooling(_file_chunks(f))


def check_every_plate(path: str | Path, name: str, *, must_set: bool = True,
                      stands_in: float | None = None) -> tuple[str, str] | None:
    """``refusal`` for a whole file on a printer's own storage, plate by plate. ``must_set`` (Bambu, whose start block is
    the file's own): a plate that never sets the bed would print on a cold one and is refused; the slicer's settings page
    is not taken as proof. Without it (Klipper) such a file is left alone, and ``stands_in``, the printer's own figure for
    the file, is used where the code heats to nothing. Lowering the bed after the last plastic is a cool-down. Raises as
    ``plate_readings`` does."""
    plates = plate_readings(path)
    fix = "Slice it again in Bambu Studio or PrinterPilot and send the sliced file to the printer."
    if not plates:
        return (f"{name} holds no sliced G-code, so its bed temperature cannot be checked.", fix)
    for member, reading in plates:
        label = f"{name} ({member.rsplit('/', 1)[-1]})" if len(plates) > 1 else name
        if not reading.settings and must_set:
            return (f"{label} never sets the bed temperature, so it would print with the bed under 50°C.", fix)
        if stands_in is not None and not any(v > 0 for v in reading.settings):
            reading = Reading(settings=[float(stands_in)])
        why = refusal(reading, label)
        if why is not None:
            hot = reading.print_bed_c is not None and reading.print_bed_c >= FLOOR_C
            if hot and not reading.printed_bed_off and _cool_down_only_at_the_end(Path(path), member):
                continue                             # the bed is lowered only after the last plastic is down
            return why
    return None


def check_file(path: str | Path, name: str | None = None) -> tuple[str, str] | None:
    return refusal(read_file(path), name or Path(path).name)


# ---- a bed setting sent to a printer that is printing --------------------------------------------------------------
# The fourth place the rule applies: a live command. The user's rule bans; the private tooling's Bash hook refuses that for a
# command typed on the Mac, and the hub's own executor pre-approved a mid-print bed of 40-110 (`safety_profiles.json`), so
# 40-49 went to a printing bed unasked. `S0` (bed off) is not this rule's business: it already needs a card mid-print, and
# switching off is not a cold plate.
_SET_HEATER_BED = re.compile(r"^\s*SET_HEATER_TEMPERATURE\b(?=.*\bHEATER\s*=\s*heater_bed\b).*?\bTARGET\s*=\s*(-?\d+(?:\.\d+)?)",
                             re.I)
_LINE_BED = re.compile(r"^\s*(?:N\d+\s+)?M1[49]0\b([^;]*)", re.I)
_LINE_VAL = re.compile(r"\b[SR]\s*(-?\d+(?:\.\d+)?)", re.I)


_QUOTES = str.maketrans("", "", "\"'")
_START_LINE = re.compile(r"^\s*(?:PRINT_START|START_PRINT)\b([^;]*)", re.I)
_START_LINE_BED = re.compile(_START_BED.pattern.decode(), re.I)


def _start_call_beds(text: str) -> list[float]:
    m = _START_LINE.match(text)
    return [float(v) for v in _START_LINE_BED.findall(m.group(1))] if m else []


def cold_start_in(lines: Iterable[str]) -> float | None:
    """The bed figure under 50 C (0 included) of a ``PRINT_START`` / ``START_PRINT`` call among these lines, else None.
    Such a line STARTS a print, so it is refused whatever the printer is doing. Pure."""
    for line in lines:
        for v in _start_call_beds(str(line).translate(_QUOTES)):
            if v < FLOOR_C:
                return v
    return None


def cold_bed_in(lines: Iterable[str]) -> float | None:
    """The first bed target above 0 and under 50 C among these command lines, else None. Quotes round a value are
    Klipper's to strip, so they are stripped here too. Pure."""
    for line in lines:
        text = str(line).translate(_QUOTES)
        m = _SET_HEATER_BED.search(text)
        vals = [float(m.group(1))] if m else []
        lm = _LINE_BED.match(text)
        if lm:
            vals += [float(v) for v in _LINE_VAL.findall(lm.group(1))]
        vals += _start_call_beds(text)
        for v in vals:
            if 0 < v < FLOOR_C:
                return v
    return None


# The console words that carry a paused print on (``M24`` resumes an SD print; see also ``pause_reason.RESUME_COMMANDS``).
_RESUME_WORDS = {"RESUME", "RESUME_PRINT", "RESUME_BASE", "M24"}


def resumes(lines: Iterable[str]) -> bool:
    """Does any of these command lines carry a paused print on? Pure."""
    for line in lines:
        words = str(line).split(";")[0].split()
        if words and words[0].upper().startswith("N") and words[0][1:].isdigit():
            words = words[1:]
        if words and words[0].upper() in _RESUME_WORDS:
            return True
    return False
