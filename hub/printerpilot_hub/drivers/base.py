"""Driver interface. One driver per protocol family, not per brand.

Safety: a driver only ever sends a command from `send()`. Status, camera and file fetches are
read-only. The state-bound executor (executor.py) is the only caller of `send()` in the hub.
"""
from __future__ import annotations

import abc
from pathlib import Path
from typing import Any, AsyncIterator, Callable

from ..models import blank_printer, enforce_tier


class DriverError(Exception):
    """Printer reachable but the operation failed. `fix` is plain English for the app."""

    def __init__(self, reason: str, fix: str = ""):
        super().__init__(reason)
        self.reason = reason
        self.fix = fix


class Unsupported(DriverError):
    """This driver/printer does not support the requested operation (yet)."""


class PrinterOffline(DriverError):
    pass


class NotOnPrinter(DriverError):
    """The printer answered, and said it has no such file (Moonraker: HTTP 404). An answer, not a fault: asking again
    in 30 s gets the same one, so the hub must not treat it like a busy or unreachable printer and retry."""


class BadArgs(DriverError):
    pass


class NoRoom(DriverError):
    """The file will not fit on the printer. Nothing was sent and nothing on the printer was touched."""

    def __init__(self, reason: str, fix: str = "", *, file_bytes: int = 0, free_bytes: int = 0):
        super().__init__(reason, fix)
        self.file_bytes = file_bytes
        self.free_bytes = free_bytes


# Room left over after the file, so a print's own logs and thumbnails never meet a full disk.
ROOM_RESERVE_BYTES = 64 * 1024 * 1024


def human_bytes(n: int) -> str:
    """"412 MB", "1.3 GB": plain units for a sentence a customer reads."""
    if n >= 1 << 30:
        return f"{n / (1 << 30):.1f} GB"
    if n >= 1 << 20:
        return f"{n / (1 << 20):.0f} MB"
    if n >= 1 << 10:
        return f"{n / (1 << 10):.0f} KB"
    return f"{n} bytes"


def unused_name(wanted: str, existing: set[str], suffix: str | None = None) -> str:
    """`wanted`, or `stem (2).ext`, `stem (3).ext`... so an upload never replaces a file already on the printer.

    Lived in `moonraker.py` until then and moved here when the Bambu driver grew an upload of its own: "never
    overwrite the customer's file" is a rule about every printer, not about one protocol. `moonraker`
    re-exports the name, so nothing that imported it from there had to change.

    `suffix` names a MULTI-PART extension to keep whole. Without it the split is at the last dot, which is
    right for `cube.gcode` and wrong for a Bambu project: `cube.gcode.3mf` collides to
    `cube.gcode (2).3mf`, and the number lands in the middle of the file type. With `.gcode.3mf` passed it
    reads `cube (2).gcode.3mf`, which is the name the customer sees on the printer's own screen.
    """
    if wanted not in existing:
        return wanted
    if suffix and wanted.lower().endswith(suffix.lower()):
        stem, dot, ext = wanted[: -len(suffix)], "", suffix
    else:
        stem, dot, ext = wanted.rpartition(".")
        if not dot:
            stem, ext = wanted, ""
    n = 2
    while True:
        cand = f"{stem} ({n}){dot}{ext}"
        if cand not in existing:
            return cand
        n += 1


JPEG_SOI = b"\xff\xd8"
JPEG_EOI = b"\xff\xd9"


async def iter_mjpeg(chunks: AsyncIterator[bytes]) -> AsyncIterator[bytes]:
    """Split an MJPEG byte stream into JPEG frames (boundary-agnostic: SOI..EOI markers)."""
    buf = b""
    async for chunk in chunks:
        buf += chunk
        while True:
            start = buf.find(JPEG_SOI)
            if start < 0:
                buf = buf[-1:]  # keep a possible split 0xFF
                break
            end = buf.find(JPEG_EOI, start + 2)
            if end < 0:
                buf = buf[start:]
                break
            yield buf[start:end + 2]
            buf = buf[end + 2:]


class Driver(abc.ABC):
    family: str = ""
    validated: bool = False          # False for stub drivers: discovery + watch detection only
    persistent_camera: bool = False  # True when a camera should be held open (Bambu port 6000)

    def __init__(self, identity: dict[str, Any], host: str, options: dict[str, Any] | None = None):
        self.identity = dict(identity)
        self.identity.setdefault("family", self.family)
        self.host = host
        self.options = options or {}
        self._listeners: list[Callable[[dict[str, Any]], None]] = []

    # ---- discovery -----------------------------------------------------------------
    @classmethod
    async def discover(cls, timeout: float = 6.0) -> list[dict[str, Any]]:
        """Network discovery for this family. Default: nothing (the hub-wide discovery module
        covers the shared probes)."""
        return []

    # ---- lifecycle -----------------------------------------------------------------
    @abc.abstractmethod
    async def connect(self, creds: dict[str, Any] | None = None) -> None: ...

    @abc.abstractmethod
    async def close(self) -> None: ...

    # ---- read-only -----------------------------------------------------------------
    @property
    @abc.abstractmethod
    def capabilities(self) -> list[str]: ...

    @abc.abstractmethod
    async def status(self) -> dict[str, Any]:
        """Return the contract `Printer` dict."""

    async def current_state(self) -> str:
        return (await self.status())["state"]

    def heard_monotonic(self) -> float | None:
        """`time.monotonic()` of the last message this driver RECEIVED from the printer, or None when it cannot say.

        The redesign's freshness line ("Updated just now", not connecting after 20 s) is counted from this, not from when the hub
        or an app last drew anything. The manager turns it into the wall-clock
        `heard_at` on the wire. A driver that does not track it serves no `heard_at` while offline and "now" while online."""
        return None

    def cameras(self) -> list[dict[str, Any]]:
        return []

    async def camera_snapshot(self, camera_id: str) -> bytes:
        raise Unsupported("no camera", "This printer has no camera the hub can read.")

    def camera_recovery(self, camera_id: str) -> dict[str, Any] | None:
        """What the driver has done to bring a camera back, or None when it has no way of doing so."""
        return None

    def camera_stream(self, camera_id: str) -> AsyncIterator[bytes]:
        raise Unsupported("no live camera", "This printer has no live camera the hub can read.")

    async def fetch_job_file(self, dest_dir: Path) -> Path | None:
        """Download the file currently being printed (for the later 3D view). Read-only."""
        raise Unsupported("files", "This printer does not expose the current job file.")

    async def fetch_file(self, path: str, dest: Path,
                         progress: Callable[[int, int], None] | None = None) -> Path:
        """Download ONE file from the printer's own file list (any file, not only the one printing) to ``dest``.
        Read-only: a plain GET of a file the printer already holds. ``progress(done, total)`` is called as bytes
        arrive. Unsupported where the printer only exposes the job it is printing (Bambu: ``fetch_job_file``)."""
        raise Unsupported("files", "This printer only lets the hub copy the job it is printing.")

    # ---- THE PRINTER'S OWN TIMELAPSES (read-only; timelapse.py decides what to do with them) -------------------------
    async def timelapse_files(self) -> list[dict[str, Any]]:
        """The timelapse VIDEOS the printer itself keeps, as ``[{name, size, modified (epoch seconds, UTC)}]``, newest
        first. ``[]`` when it keeps some but none are there. Raises `Unsupported`, in words, when this printer has no
        timelapse folder the hub can read. Read-only: a listing, nothing sent to the printer's motion system."""
        raise Unsupported("timelapse", "This printer does not keep timelapse videos the hub can read.")

    async def timelapse_fetch(self, name: str, dest: Path,
                              progress: Callable[[int, int], None] | None = None) -> Path:
        """Copy ONE of the printer's timelapse videos (a name from `timelapse_files`) to ``dest``. Read-only."""
        raise Unsupported("timelapse", "This printer does not keep timelapse videos the hub can read.")

    async def timelapse_howto(self) -> str | None:
        """One plain sentence on how the customer turns this printer's own timelapse on, or None when there is nothing
        to say. The hub NEVER changes the setting itself: it is the customer's, on the printer."""
        return None

    async def job_thumbnail(self) -> bytes | None:
        return None

    # ---- parity read endpoints (docs/HUB-API-EXTENSIONS.md). Read-only; Unsupported = the app shows
    # "not available" for that screen.
    async def list_files(self) -> list[dict[str, Any]]:
        """[{path, name, size, modified}], newest first."""
        raise Unsupported("files", "This printer does not list its files to the hub.")

    async def uploaded_files(self) -> list[dict[str, Any]]:
        """The files in the folder `upload_gcode` sends to ([{path, name, size, ...}]): what a start can name by its plain
        file name. The top level of the file list by default. Read-only; Unsupported when the printer cannot list."""
        return [r for r in await self.list_files() if "/" not in str(r.get("path") or "").strip("/")]

    def can_list_files(self) -> bool:
        return type(self).list_files is not Driver.list_files

    def can_upload(self) -> bool:
        return type(self)._upload_gcode is not Driver._upload_gcode

    async def file_metadata(self, path: str) -> dict[str, Any]:
        raise Unsupported("file metadata", "This printer does not give the hub file details.")

    async def file_tools(self, path: str) -> dict[str, Any]:
        """BEFORE STARTING: which colours this file needs, what each head holds, and a suggested
        mapping. Read-only.

        `needs_mapping` false -- which is what this default means for every printer that does not
        override it -- is the app's cue to start the file with no extra screen and no extra tap. A
        one-head printer and a single-tool file must stay exactly as they were.
        """
        raise Unsupported("file tools",
                          "This printer does not tell the hub which colours a file needs.")

    async def file_thumbnail(self, path: str) -> bytes | None:
        return None

    async def job_history(self, limit: int = 20) -> list[dict[str, Any]]:
        """[{job_id, file, status, started_at, ended_at, duration_s}]; Unsupported -> the hub falls back to
        its own recordings."""
        raise Unsupported("history", "This printer keeps no print history the hub can read.")

    async def filament_history(self, limit: int = 30) -> list[dict[str, Any]]:
        """[{job_id, file, status, started_at, ended_at, filament_used_mm, plan_mm, total_mm}] for finished jobs:
        how much filament the PRINTER says it used. Unsupported when it keeps no such record (a Bambu does not)."""
        raise Unsupported("filament history", "This printer does not tell the hub how much filament a print used.")

    async def filament_estimate(self, path: str) -> dict[str, Any]:
        """{total_mm, weight_g, per_filament_mm} the slicer worked out for a file already on the printer."""
        raise Unsupported("filament estimate", "This printer does not give the hub a filament estimate for a file.")

    async def spoolman_spools(self) -> list[dict[str, Any]]:
        """Spools Spoolman holds for this printer (read-only), or Unsupported when there is no Spoolman."""
        raise Unsupported("Spoolman", "This printer does not use Spoolman.")

    async def bed_mesh(self) -> dict[str, Any]:
        """The bed's measured flatness, or `Unsupported`.

        Klipper measures the bed and keeps a grid of how far each point is from flat; a bowed or twisted plate
        is the commonest cause of a first layer that sticks on one side and not the other, and it is invisible
        without this.

        Shape, when a printer has one: `{"profile": str|None, "mesh": [[float]], "probed": [[float]],
        "min": [x, y], "max": [x, y]}` -- millimetres throughout, rows outermost, exactly as Klipper
        reports it. Unsupported is the honest answer everywhere else: a printer with no probe has no
        mesh, which is NOT the same as a flat bed and must never be shown as one.
        """
        raise Unsupported("bed mesh", "This printer does not measure its bed.")

    async def nozzle(self) -> dict[str, Any]:
        """What the PRINTER says is fitted: `{"diameter_mm": float|None, "type": str|None}`, or `Unsupported`.

        Read-only. A field the printer does not report is None, never a default: there is no "assume 0.4" and no
        "assume brass". Raise `Unsupported` when the printer reports neither. This is the fitted nozzle, which is
        not the same fact as the nozzle a sliced file was made for.
        """
        raise Unsupported("nozzle", "This printer does not tell the hub what nozzle is fitted.")

    async def nozzles(self) -> list[float]:
        """The fitted nozzle diameter of EACH extruder, in order, or `Unsupported`. The default derives it from
        `nozzle()` for a printer with one nozzle; a toolchanger overrides it so mixed nozzles are not lost."""
        d = (await self.nozzle()).get("diameter_mm")
        if isinstance(d, (int, float)) and not isinstance(d, bool) and d > 0:
            return [float(d)]
        raise Unsupported("nozzle", "This printer did not say which nozzle is fitted.")

    async def print_identity(self) -> dict[str, Any] | None:
        """The PRINTER's own identity for the print running now (see `print_identity.py`), or None when it has
        none to give. Read-only. None is an honest answer and is never papered over with an invented id; a driver
        that asks the printer over the network raises `PrinterOffline` when it cannot, which is not the same as
        "there is no id"."""
        return None

    async def bed_size(self) -> tuple[float, float] | None:
        """The printable bed (width, depth) in mm as the PRINTER reports it, or None when it cannot say.
        None sends the caller to the catalogue's published size; neither is ever guessed."""
        return None

    async def eta_bias(self) -> float | None:
        """This printer's measured slicer bias -- the factor its slicer estimate should be multiplied by -- or
        None when it has not been measured.

        Exists so a caller quoting a slicer estimate can correct it. It is a real, stable, per-machine number: 1.130 on
        an SV08 Max and 0.968 on the U1, so an uncorrected slicer estimate is 13% out on the first. None is a
        first-class answer and means "quote it uncorrected and say so", never "assume 1.0 silently".
        """
        return None

    async def motion_limits(self) -> dict[str, Any]:
        """The motion settings the tuning advisor needs, split into what the printer REPORTS NOW and what the
        machine is CONFIGURED for:

        `{"reported": {max_velocity, max_accel, square_corner_velocity, minimum_cruise_ratio},
          "configured": {max_velocity, max_accel}}` in mm/s and mm/s^2, each entry None when unreported.

        **The split is the whole point and is not cosmetic.** A sliced file re-asserts acceleration several
        times a second, so a `reported` value can be a sample of a waveform rather than a setting -- reading
        `max_accel` as 3000 mid-print usually means the head was inside a bridge when the query landed. The
        `configured` values come from the printer's own config file and are the real ceilings, which is what a
        proposed change has to be judged against. A caller that conflates the two will quote a bridge's
        acceleration as the machine's limit.

        Read-only. `Unsupported` when the printer does not expose its motion settings, so the advisor can say
        it could not check rather than assume a default.
        """
        raise Unsupported("motion limits", "This printer does not tell the hub its speed and acceleration "
                                           "settings.")

    async def fetch_job_range(self, start: int, length: int) -> str:
        """`length` bytes of the running job file, starting at byte `start`, decoded as text.

        Exists so the advisor can read the part of the file STILL TO PRINT without downloading the whole thing:
        the file this was built against is 39.7 MB and is served by the same single-threaded HTTP service that
        answers the printer's status, so a full download would slow the printer's own UI for a 2 MB question.

        `start` is the point the print has reached. Only the file AHEAD of the head can overwrite a setting
        changed now -- a command in the start-up block has already run -- so a caller that passes 0 gets an
        answer about the wrong part of the file.

        Read-only. `Unsupported` when the printer cannot serve a byte range of the running file.
        """
        raise Unsupported("job file range", "This printer cannot give the hub part of the file it is printing.")

    async def fetch_job_tail(self, length: int) -> str:
        """The last `length` bytes of the running job file, decoded as text. Read-only. This is where a slicer
        writes the settings it used (`gcode_settings`); `Unsupported` when the printer cannot serve the end of the
        file it is printing, which the ledger records as `settings_status: unsupported` rather than as nothing. (The Bambu driver overrides this: its A1 cannot seek, so it returns the START of the file, where Bambu Studio keeps the block.)"""
        raise Unsupported("job file tail", "This printer cannot give the hub the end of the file it is printing.")

    async def travel_limits(self) -> dict[str, Any]:
        """How far the head can go on each axis, as the PRINTER reports it:
        `{"min": [x, y, z], "max": [x, y, z]}` in mm, or `Unsupported`.

        This is NOT `bed_size()` and the difference is the whole point of it. `bed_size()` answers "how big is the usable
        plate", clips a negative minimum to zero, and has no Z at all. This answers "which moves will the machine accept",
        which is the fact a file is checked against before it is sent. On an SV08 Max the limits are X -11..502, Y
        -1..505, Z -10..505 while the plate is 500 x 500: the head really does travel to X -2 to prime, so a file checked
        against the PLATE would be refused for doing something correct.

        An entry is None when the printer does not report that axis. Read-only, and never a guess: a printer
        that cannot say raises `Unsupported` so the caller can SKIP the check and say it skipped it.
        """
        raise Unsupported("travel limits", "This printer does not tell the hub how far its head can travel.")

    async def known_commands(self) -> set[str]:
        """Every NAMED command this printer will answer to, uppercased, or `Unsupported`.

        "Named" means the word-style commands -- `PRINT_START`, `SET_VELOCITY_LIMIT`, `CLEAN_NOZZLE` -- not the
        numbered `G1`/`M104` codes. The distinction is not cosmetic: the numbered codes are the universal part of
        G-code and every machine runs them, while the named ones are whatever THIS machine has been configured
        with. They are the part of a sliced file that is specific to one printer, and the part that fails.

        This is the fact behind the user's own example. Both of his Klipper machines prove it between themselves -- the
        SV08 Max answers to `START_PRINT` and `END_PRINT`, the Snapmaker U1 to neither -- so this is read from the
        machine and never inferred from its brand.

        `Unsupported` is the right answer for a printer whose firmware will not list its commands (a Bambu).
        The caller then SKIPS the check and SAYS it skipped it; it must never fall back to a list of names
        somebody typed, because a wrong "this will not run" is the one thing that gets a check switched off.
        """
        raise Unsupported("command list", "This printer will not tell the hub which commands it accepts.")

    async def macro_parameters(self, name: str) -> dict[str, Any]:
        """What the named macro does with its parameters: `{"reads": [...], "required": [...]}`, or `Unsupported`.

        `reads` is every parameter the macro looks at; `required` is the subset it looks at with no fallback, so
        a file that calls the macro WITHOUT one of those aborts the print on its first line. A parameter the
        file passes that is not in `reads` is quietly ignored by the firmware, which is the confusing failure
        rather than the clean one -- a bed that never heats and no error to explain it.
        """
        raise Unsupported("macro parameters", "This printer does not describe how its macros are written.")

    async def temperature_limits(self) -> dict[str, Any]:
        """The highest the printer will let its heaters be set, as it reports them:
        `{"bed_max_c": float|None, "nozzle_max_c": float|None}`, or `Unsupported`.

        A file that asks for more than this does not print badly, it STOPS: the firmware refuses the heat command and
        aborts. The user's two Klipper machines differ (bed 110 on the SV08 Max, 100 on the U1), which is exactly why this
        is read from the machine and not from a table. None for a heater the printer does not describe.
        """
        raise Unsupported("temperature limits",
                          "This printer does not tell the hub how hot its heaters are allowed to get.")

    async def speed_graph(self) -> list[dict[str, Any]]:
        """[{layer, alpha, optimal_pct, status}] from the printer itself; empty when it has none."""
        return []

    # ---- the printer's OWN configuration, read-only (printer_source.py). Everything returned has been through redact.py:
    # a driver must never return raw config text. Explaining what a printer did means reading its macros.
    async def config_files(self) -> list[dict[str, Any]]:
        """[{path, size, readable, why_not}]: the config files the printer keeps, or `Unsupported`."""
        raise Unsupported("config files", "This printer does not let the hub read its configuration files.")

    async def read_config_file(self, path: str, include_secrets: bool = False) -> dict[str, Any]:
        """{"path", "text", "redacted", "hidden", "note"}: one config file; credential-named values hidden unless `include_secrets`. `Unsupported` when the printer has none;
        `BadArgs` for a path that is not a readable config file."""
        raise Unsupported("config files", "This printer does not let the hub read its configuration files.")

    async def macros(self, include_secrets: bool = False) -> dict[str, Any]:
        """{"macros": [{name, description, gcode, variables, renamed_from}], "count", "redacted"}, or `Unsupported`.
        A printer with no macros says so here; that is not the same as a printer whose macros could not be read."""
        raise Unsupported("macros", "This printer has no macros the hub can read.")

    async def print_objects(self) -> dict[str, Any]:
        raise Unsupported("objects", "This printer cannot skip individual objects.")

    # ---- the printer page's extra panels (printer_panel.py; all read-only) -------------------------------------
    async def console_log(self, count: int = 200) -> list[dict[str, Any]]:
        """The printer's own console, oldest first: [{time, type: command|response, message}], or `Unsupported`."""
        raise Unsupported("console log", "This printer does not keep a console log the hub can read.")

    async def command_catalog(self) -> dict[str, Any]:
        """{"help": {NAME: text}, "macros": [names], "objects": [object names]}: what this printer answers to, for the
        console's autocomplete and the Macros section. `Unsupported` for a printer that will not list its commands."""
        raise Unsupported("command list", "This printer will not tell the hub which commands it accepts.")

    async def temperature_history(self, seconds: int = 600) -> dict[str, Any]:
        """{"seconds", "sensors": [{id, label, kind, temps, targets}]} -- the recent past the printer itself kept."""
        raise Unsupported("temperature history", "This printer does not keep a temperature history.")

    async def system_panel(self) -> dict[str, Any]:
        """Firmware, host and board health, lifetime totals, input shaper, updates, power devices. Each part may be None."""
        raise Unsupported("system", "This printer does not report its system details to the hub.")

    async def mesh_profiles(self) -> dict[str, Any]:
        """{"active": name|None, "profiles": [{name, range_mm, rows, cols}]}."""
        raise Unsupported("bed mesh profiles", "This printer does not keep saved bed meshes.")

    async def endstops(self) -> dict[str, str]:
        """{endstop name: "open"|"TRIGGERED"} read live from the printer. The caller asks only when it is idle."""
        raise Unsupported("endstops", "This printer does not report its endstops.")

    # ---- sending a prepared file TO the printer ----------------------------------------------
    # HARD RULE: check free space before uploading any G-code, and refuse a file that will not fit. `upload_gcode` is the
    # only way a file reaches a printer and it makes the check itself, so no caller can forget it. A refusal (`NoRoom`)
    # happens before a single byte is sent; nothing on the printer is deleted, truncated or overwritten to make room.
    #
    # AMENDMENT: a printer that CANNOT SAY how much room it has is not refused. It does not break when a file is too big,
    # the transfer just fails. So a KNOWN shortfall is refused and an UNKNOWN reading is attempted; if that attempt fails
    # the caller says so in words (see `QueueService._run`).
    async def free_space_bytes(self) -> int:
        """Free bytes on the printer. Raise `Unsupported` when the printer cannot say (that means "unknown")."""
        raise Unsupported("The hub cannot tell how much room this printer has.",
                          "The file will be sent anyway, because this printer copes with a file that is too big.")

    async def require_room(self, size: int, file_name: str) -> int | None:
        """Return the free bytes when `size` plus a small reserve fits, None when the printer cannot say, and raise
        NoRoom when the free space is KNOWN and too small. Read-only."""
        try:
            free = await self.free_space_bytes()
        except Unsupported:
            return None
        if free < size + ROOM_RESERVE_BYTES:
            name = self.identity.get("name") or self.identity.get("id") or "The printer"
            raise NoRoom(f"{file_name} is {human_bytes(size)}, but {name} has only {human_bytes(max(free, 0))} free.",
                         "Free some space on the printer (delete old files from its file list), then try again. "
                         "Nothing was sent and nothing was deleted.", file_bytes=size, free_bytes=free)
        return free

    async def upload_gcode(self, local: Path, remote_name: str, progress: Callable[[int, int], None] | None = None) -> str:
        """Check there is room, then send `local` to the printer as `remote_name` (never over an existing file).
        Returns the name the printer stored it under. `progress(sent, total)` is called as bytes go."""
        size = local.stat().st_size
        await self.require_room(size, remote_name)
        return await self._upload_gcode(local, remote_name, size, progress)

    async def _upload_gcode(self, local: Path, remote_name: str, size: int,
                            progress: Callable[[int, int], None] | None) -> str:
        raise Unsupported("This printer cannot be sent a file from the hub yet.", "Nothing was sent.")

    async def capability_check(self) -> dict[str, Any]:
        """Live check used at pairing time. Never sends a command to the printer."""
        raise NotImplementedError

    # ---- what a command WOULD send (pure; the executor checks it against the safety profile) --
    def commands_for(self, action: str, args: dict[str, Any]) -> list[str]:
        """Canonical command forms this driver would emit for a typed action, without sending anything.
        Raises Unsupported / BadArgs exactly as send() would."""
        raise Unsupported(action, "This printer cannot be controlled from here yet.")

    # ---- the only write path --------------------------------------------------------
    async def send(self, action: str, args: dict[str, Any]) -> dict[str, Any]:
        raise Unsupported(action, "This printer cannot be controlled from here yet.")

    # ---- push updates ---------------------------------------------------------------
    def on_update(self, cb: Callable[[dict[str, Any]], None]) -> None:
        self._listeners.append(cb)

    def _emit(self) -> None:
        for cb in list(self._listeners):
            try:
                cb({"id": self.identity["id"]})
            except Exception:  # a bad listener must never break a driver
                pass

    # ---- helpers --------------------------------------------------------------------
    def _blank(self) -> dict[str, Any]:
        p = blank_printer(self.identity)
        tier, caps = enforce_tier(set(self.capabilities))
        p["tier"], p["capabilities"] = tier, caps
        return p

    def camera_entry(self, camera_id: str, name: str) -> dict[str, Any]:
        return {"id": camera_id, "name": name,
                "live_url": f"/v1/cameras/{camera_id}/live",
                "snapshot_url": f"/v1/cameras/{camera_id}/snapshot"}
