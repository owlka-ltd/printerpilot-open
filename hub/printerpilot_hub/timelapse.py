"""THE TIMELAPSE OF A PAST PRINT.

Two sources, tried in this order, and the answer always says which one it is and, when there is none, why and how to
get one next time:

1. **The printer's own timelapse**, when it made one for this print. Measured, read-only:
   * SV08 Max: Moonraker's timelapse plugin is installed and SWITCHED OFF (`enabled: false`); the newest of its 18
     videos is from March. Names are ``timelapse_<gcode name>_YYYYMMDD_HHMM.mp4`` (the time it was rendered).
   * Snapmaker U1: no ``timelapse`` root at all (HTTP 400). Its only picture folder is one live ``monitor.jpg``.
   * Bambu A1: ``/timelapse`` over FTPS holds ``video_YYYY-MM-DD_HH-MM-SS.avi`` (the print's start, printer clock);
     the newest is so nothing recent. AVI cannot be played on an iPhone, so it is converted with ffmpeg where the Mac
     has it, and otherwise left alone and said so.
   * Bambu H3C: the folder exists and is empty.
2. **The hub's OWN timelapse**, made from the pictures the recorder already took through the print (one every few
   seconds; 5,170 for a 6 h 42 m print). Evenly thinned to at most ``MAX_FRAMES``, encoded by ``video.encode`` (HEVC
   mp4, AVFoundation, no ffmpeg needed) in a background-priority child process. This works for every printer with a
   camera, and nothing about the printer is changed.

Nothing here sends a command to a printer: a printer is only ever LISTed and read. The video is cached on this Mac
under ``<data>/timelapse/<print id>.mp4`` and linked to the History row by the recorder's print id, so the same print
always finds the same file. The cache is capped, oldest first.

THREAT MODEL: accidents. A printer that is off, a listing that matches two prints, a recording the cap deleted. Not a
printer that lies about its file names.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from . import hostos, paths, video
from .drivers.base import DriverError, PrinterOffline, Unsupported
from .recorder import thin

log = logging.getLogger("printerpilot.timelapse")

MAX_FRAMES = 1200            # 50 s at video.FPS. A 6 h 42 m print is 5,170 pictures; longer than a minute is not a timelapse
MIN_FRAMES = 8               # fewer than this is a clip, not a timelapse
CACHE_CAP_BYTES = 3 * 1024 ** 3
ENCODE_TIMEOUT_S = 900.0
NONE_RECHECK_S = 600.0       # a "none" is asked again after this: the printer may have been off, or the print just ended
SOURCE_PRINTER, SOURCE_HUB = "printer", "hub"

#: THE RELAY-SIZED VERSION (is away from home most of the time, and the relay carries JSON only, one frame under 1 MiB). The
#: hub's own timelapse is also encoded at 720 p and at most RELAY_BITRATE, which is about 4 MB for a 50 s video; the phone
#: fetches it in RELAY_CHUNK_BYTES pieces, each a JSON answer that fits one relay frame (384 KB raw is 512 KB as base64, under
#: the 1,016 KB our relay_client allows). A printer's OWN video is sent as it is when it is no bigger than
#: RELAY_MAX_NATIVE_BYTES, and otherwise is for the direct connection only.
RELAY_HEIGHT = 720
RELAY_BITRATE = 700_000
RELAY_CHUNK_BYTES = 384 * 1024
RELAY_MAX_NATIVE_BYTES = 24 * 1024 * 1024

#: How far after a print ended the printer's own video may still belong to it. The SV08 plugin renders when asked (its
#: `autorender` is off), which can be long after the print; the file NAME has to match as well, so this stays wide.
RENDER_WINDOW_S = 12 * 3600
#: A Bambu names its video after the print's START in the printer's clock; the hub's start is the recorder's first
#: picture, a minute or two later.
BAMBU_START_TOLERANCE_S = 15 * 60

_BAMBU_NAME = re.compile(r"^video_(\d{4})-(\d{2})-(\d{2})_(\d{2})-(\d{2})-(\d{2})\.(?:avi|mp4)$", re.I)


def _key(name: str) -> str:
    """A file name reduced to what survives renaming: lower-case letters and digits, no extension."""
    stem = re.sub(r"\.(gcode\.3mf|gcode|3mf|mp4|avi)$", "", name.strip(), flags=re.I)
    return re.sub(r"[^a-z0-9]+", "", stem.lower())


def _epoch(iso_text: str | None) -> float | None:
    if not iso_text:
        return None
    try:
        return datetime.fromisoformat(iso_text.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def match_moonraker(files: list[dict[str, Any]], file_name: str, started: float, ended: float) -> dict[str, Any] | None:
    """The printer's video for this print: its name carries this G-code's name, and it was rendered between the print's
    start and ``RENDER_WINDOW_S`` after its end. Several: the one rendered nearest the end. Pure."""
    want = _key(file_name)
    if len(want) < 4:
        return None
    best, best_gap = None, None
    for f in files:
        name = str(f.get("name") or "")
        if want not in _key(name) or not (started - 60 <= float(f.get("modified") or 0) <= ended + RENDER_WINDOW_S):
            continue
        gap = abs(float(f["modified"]) - ended)
        if best is None or gap < best_gap:
            best, best_gap = f, gap
    return best


def match_bambu(files: list[dict[str, Any]], started: float) -> dict[str, Any] | None:
    """The Bambu video whose NAME-time is the print's start, within ``BAMBU_START_TOLERANCE_S``. The name is in the
    printer's clock, read here as this Mac's local time (both are the user's). Nearest wins. Pure."""
    best, best_gap = None, None
    for f in files:
        m = _BAMBU_NAME.match(str(f.get("name") or ""))
        if not m:
            continue
        try:
            at = datetime(*map(int, m.groups())).timestamp()          # naive = local time
        except ValueError:
            continue
        gap = abs(at - started)
        if gap <= BAMBU_START_TOLERANCE_S and (best is None or gap < best_gap):
            best, best_gap = f, gap
    return best


def fallback_howto(reason: str) -> str:
    """A how-to for EVERY "none" answer, in the reason's own terms: the hub never says "none" without saying what to do."""
    return (f"{reason} The hub keeps its own camera pictures of every print and builds a timelapse from them, so the usual "
            "reason there is none is that the print was very short or the printer's camera was off while it ran. To get "
            "the printer's own timelapse as well, switch timelapse on in the printer's own settings (Mainsail or Fluidd for "
            "a Klipper printer, Bambu Studio or the printer's screen for a Bambu). PrinterPilot never changes it for you.")


class Timelapses:
    """Finds, builds, caches and serves one video per print. ``status`` is instant; ``ensure`` starts the work."""

    def __init__(self, store: Any, driver_for: Callable[[str], Any], root: Path | None = None, *,
                 cap_bytes: int = CACHE_CAP_BYTES, encoder: Callable[..., Any] | None = None) -> None:
        self.store = store
        self.driver_for = driver_for
        self.root = Path(root) if root else paths.data_dir() / "timelapse"
        self.cap_bytes = cap_bytes
        self._encoder = encoder or self._encode_in_child     # a test swaps this; the real one is a child process
        self._tasks: dict[str, asyncio.Task[None]] = {}
        self._failed: dict[str, str] = {}
        self._gate = asyncio.Semaphore(1)                    # one build at a time: encoding is the heavy part

    # ---- what is on disk ------------------------------------------------------------------------------------
    def _mp4(self, print_id: str) -> Path:
        return self.root / f"{print_id}.mp4"

    def _relay_mp4(self, print_id: str) -> Path:
        return self.root / f"{print_id}.relay.mp4"

    def relay_path(self, print_id: str) -> Path | None:
        """The file the phone gets over the relay: the 720 p version when the hub made one, else the printer's own video
        when it is small enough to send in pieces, else None (direct connection only)."""
        full = self.video_path(print_id)
        if full is None:
            return None
        small = self._relay_mp4(print_id)
        if small.is_file() and small.stat().st_size > 0:
            return small
        return full if full.stat().st_size <= RELAY_MAX_NATIVE_BYTES else None

    def relay_part(self, print_id: str, offset: int, length: int) -> dict[str, Any] | None:
        """One piece of the relay file: {offset, total, data_b64}. None when there is nothing to send. Pure reads."""
        import base64
        p = self.relay_path(print_id)
        if p is None or offset < 0:
            return None
        length = max(1, min(int(length), RELAY_CHUNK_BYTES))
        total = p.stat().st_size
        with open(p, "rb") as fh:
            fh.seek(offset)
            raw = fh.read(length)
        return {"offset": offset, "total": total, "data_b64": base64.b64encode(raw).decode("ascii")}

    def _meta(self, print_id: str) -> Path:
        return self.root / f"{print_id}.json"

    def _read_meta(self, print_id: str) -> dict[str, Any] | None:
        try:
            return json.loads(self._meta(print_id).read_text())
        except (OSError, ValueError):
            return None

    def _write_meta(self, print_id: str, meta: dict[str, Any]) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        tmp = self._meta(print_id).with_suffix(".json.part")
        tmp.write_text(json.dumps(meta))
        tmp.replace(self._meta(print_id))

    def video_path(self, print_id: str) -> Path | None:
        meta = self._read_meta(print_id)
        p = self._mp4(print_id)
        return p if meta and meta.get("state") == "ready" and p.is_file() else None

    # ---- the answer -----------------------------------------------------------------------------------------
    def status(self, print_id: str, found: Any = None) -> dict[str, Any]:
        """What the app shows, with no work done. ``state``: ready / building / none / failed / unknown.
        ``found`` is the recorder's (printer id, print) when the caller already looked it up OFF the event loop."""
        base = {"print_id": print_id, "video_url": None, "source": None, "bytes": None, "seconds": None,
                "frames": None, "note": None, "how_to_enable": None, "relay_bytes": None}
        if (found if found is not None else self.store.print_by_id(print_id)) is None:
            return {**base, "state": "unknown", "message": "The hub has no record of this print."}
        task = self._tasks.get(print_id)
        if task is not None and not task.done():
            return {**base, "state": "building",
                    "message": "Getting the timelapse ready. This can take a minute for a long print."}
        meta = self._read_meta(print_id)
        if meta and meta.get("state") == "ready" and self._mp4(print_id).is_file():
            return {**base, **{k: meta.get(k) for k in ("source", "bytes", "seconds", "frames", "note")},
                    "state": "ready", "video_url": f"/v1/prints/{print_id}/timelapse/video",
                    "relay_bytes": (lambda r: r.stat().st_size if r else None)(self.relay_path(print_id)),
                    "message": "Timelapse ready."}
        if print_id in self._failed:
            return {**base, "state": "failed", "message": self._failed[print_id]}
        if meta and meta.get("state") == "none":
            return {**base, "state": "none", "message": meta.get("message"), "how_to_enable": meta.get("how_to_enable"),
                    "note": meta.get("note")}
        return {**base, "state": "building", "message": "Checking for a timelapse."}

    def _needs_work(self, print_id: str) -> bool:
        meta = self._read_meta(print_id)
        if print_id in self._failed:
            return False                                      # a failure is retried only by `retry`
        if not meta:
            return True
        if meta.get("state") == "ready":
            return not self._mp4(print_id).is_file()
        return meta.get("state") == "none" and time.time() - float(meta.get("checked_at") or 0) > NONE_RECHECK_S

    def ensure(self, print_id: str, *, retry: bool = False, found: Any = None) -> dict[str, Any]:
        """Start finding or making this print's timelapse, if that has not been done, and answer at once. A route passes
        ``found`` (looked up in a thread) so the event loop never waits on the recorder's database."""
        if retry:
            self._failed.pop(print_id, None)
        found = found if found is not None else self.store.print_by_id(print_id)
        if found is not None and found[1].get("state") != "in_progress" and self._needs_work(print_id):
            task = self._tasks.get(print_id)
            if task is None or task.done():
                self._tasks[print_id] = asyncio.get_running_loop().create_task(self._make(print_id),
                                                                              name=f"timelapse-{print_id}")
        if found is not None and found[1].get("state") == "in_progress":
            return {**self.status(print_id, found), "state": "none",
                    "message": "This print is still running. Its timelapse is made when it finishes.",
                    "how_to_enable": "A timelapse is made when the print ends. There is nothing to switch on for the hub's own."}
        return self.status(print_id, found)

    # ---- the work ---------------------------------------------------------------------------------------------
    async def _make(self, print_id: str) -> None:
        async with self._gate:
            try:
                await self._make_locked(print_id)
            except asyncio.CancelledError:
                raise
            except Exception as e:                            # noqa: BLE001 - said to the customer, never swallowed
                log.exception("timelapse for %s failed", print_id)
                self._failed[print_id] = f"The timelapse could not be made ({type(e).__name__}). Try again."

    async def _make_locked(self, print_id: str) -> None:
        found = self.store.print_by_id(print_id)
        if found is None:
            return
        printer_id, row = found
        started, ended = _epoch(row.get("started_at")), _epoch(row.get("ended_at"))
        if started is None or ended is None:
            return
        self.root.mkdir(parents=True, exist_ok=True)

        native_why: str | None = None
        howto: str | None = None
        d = self.driver_for(printer_id)
        if d is None:
            native_why = "The printer is not connected to the hub right now, so its own timelapse could not be checked."
        else:
            try:
                howto = await d.timelapse_howto()
            except Exception:                                  # noqa: BLE001 - a hint is never worth a failure
                howto = None
            native_why = await self._try_printer(print_id, d, row, started, ended)
            if native_why is None:
                return                                         # the printer's own video is in place

        built = await self._try_hub(print_id, row, native_why)
        if built:
            return
        cannot = video.unavailable()
        tail = (f" This Mac cannot make a video from the hub's pictures ({cannot})." if cannot
                else " The hub had too few camera pictures of it to make one.")
        self._write_meta(print_id, {
            "state": "none", "checked_at": time.time(), "how_to_enable": howto or fallback_howto(native_why or ""),
            "message": ("There is no timelapse for this print. " + (native_why or "")).strip() + tail,
            "note": None})

    async def _try_printer(self, print_id: str, d: Any, row: dict[str, Any], started: float, ended: float) -> str | None:
        """None when the printer's own video was fetched into the cache; otherwise one sentence on why not."""
        try:
            files = await d.timelapse_files()
        except Unsupported as e:
            return e.fix or "This printer keeps no timelapse videos the hub can read."
        except PrinterOffline:
            return "The printer could not be reached to look for its own timelapse."
        except DriverError as e:
            return f"The printer would not list its timelapses ({getattr(e, 'reason', None) or e})."
        pick = (match_bambu(files, started) if hasattr(d, "TIMELAPSE_DIR")
                else match_moonraker(files, str(row.get("file") or ""), started, ended))
        if pick is None:
            return "The printer did not make a timelapse of this print."
        name = str(pick["name"])
        with tempfile.TemporaryDirectory(prefix="pp-tl-", dir=self.root) as td:
            got = Path(td) / re.sub(r"[^A-Za-z0-9._-]+", "_", name)
            try:
                await d.timelapse_fetch(name, got)
            except (DriverError, OSError) as e:
                return f"The printer's own timelapse could not be copied ({getattr(e, 'reason', None) or type(e).__name__})."
            out = self._mp4(print_id)
            if got.suffix.lower() == ".mp4":
                shutil.move(str(got), str(out) + ".part")
            else:
                ok, why = await self._convert(got, Path(str(out) + ".part"))
                if not ok:
                    return why
            os.replace(str(out) + ".part", out)
        size = out.stat().st_size
        self._write_meta(print_id, {"state": "ready", "source": SOURCE_PRINTER, "bytes": size, "seconds": None,
                                    "frames": None, "made_at": time.time(), "printer_file": name,
                                    "note": "This is the timelapse the printer itself recorded."})
        self._prune(keep=print_id)
        return None

    async def _convert(self, src: Path, dst: Path) -> tuple[bool, str]:
        """AVI to an mp4 an iPhone plays, with ffmpeg when the Mac has it (a Homebrew install on some Macs only)."""
        ff = shutil.which("ffmpeg")
        if not ff:
            return False, ("The printer made a timelapse of this print, but it is an AVI file and this Mac has no ffmpeg "
                           "to turn it into a video the phone can play.")
        proc = await asyncio.create_subprocess_exec(
            *hostos.background_prefix(), ff, "-y", "-loglevel", "error", "-i", str(src), "-an", "-c:v", "libx264",
            "-pix_fmt", "yuv420p", "-movflags", "+faststart", "-f", "mp4", str(dst),
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE)
        try:
            _, err = await asyncio.wait_for(proc.communicate(), ENCODE_TIMEOUT_S)
        except asyncio.TimeoutError:
            proc.kill()
            return False, "Converting the printer's timelapse took too long."
        if proc.returncode != 0 or not dst.is_file():
            return False, f"Converting the printer's timelapse failed ({(err or b'').decode(errors='replace')[-120:].strip()})."
        return True, ""

    # ---- the hub's own timelapse, from the recorder's pictures --------------------------------------------------------
    async def _try_hub(self, print_id: str, row: dict[str, Any], native_why: str | None) -> bool:
        why = video.unavailable()
        if why:
            log.info("timelapse: this Mac cannot encode video: %s", why)
            return False
        rows: list[tuple[str, str]] = []
        for seg in row.get("segments") or []:
            jid = seg["job_id"]
            rows += [(jid, e["at"]) for e in await asyncio.to_thread(self.store.index, jid)]
        if len(rows) < MIN_FRAMES:
            return False
        picked = thin(rows, MAX_FRAMES)
        out = self._mp4(print_id)
        with tempfile.TemporaryDirectory(prefix="pp-tl-", dir=self.root) as td:
            files, total = await asyncio.to_thread(self._write_frames, picked, Path(td))
            if len(files) < MIN_FRAMES:
                return False
            res = await self._encoder(files, str(out) + ".part", video.bitrate_for(total, len(files)))
            if not res.get("ok"):
                Path(str(out) + ".part").unlink(missing_ok=True)
                raise RuntimeError(res.get("error") or "the encoder failed")
            # The relay-sized version, from the same pictures. A failure here costs only the away-from-home playback.
            small = self._relay_mp4(print_id)
            try:
                rres = await self._encoder(files, str(small) + ".part", min(video.bitrate_for(total, len(files)), RELAY_BITRATE),
                                           max_height=RELAY_HEIGHT)
                if rres.get("ok") and Path(str(small) + ".part").is_file():
                    os.replace(str(small) + ".part", small)
                else:
                    Path(str(small) + ".part").unlink(missing_ok=True)
                    log.warning("timelapse: no relay-sized version of %s: %s", print_id, rres.get("error"))
            except Exception:                                  # noqa: BLE001
                Path(str(small) + ".part").unlink(missing_ok=True)
                log.exception("timelapse: the relay-sized version of %s failed", print_id)
        os.replace(str(out) + ".part", out)
        n = len(res.get("encoded") or files)
        secs = round(n / video.FPS)
        sped = f"sped up to {secs} second{'' if secs == 1 else 's'}" if secs >= 1 else "sped up"
        note = ((native_why + " This one is made from the hub's camera pictures, " if native_why
                 else "Made from the hub's camera pictures, ") + sped + ".")
        self._write_meta(print_id, {"state": "ready", "source": SOURCE_HUB, "bytes": out.stat().st_size,
                                    "seconds": round(n / video.FPS, 1), "frames": n, "made_at": time.time(),
                                    "note": note})
        self._prune(keep=print_id)
        return True

    def _write_frames(self, picked: list[tuple[str, str]], td: Path) -> tuple[list[str], int]:
        files, total = [], 0
        for i, (jid, at) in enumerate(picked):
            data = self.store.frame_bytes(jid, at)
            if not data:
                continue
            p = td / f"{i:06d}.jpg"
            p.write_bytes(data)
            files.append(str(p))
            total += len(data)
        return files, total

    async def _encode_in_child(self, frame_paths: list[str], out: str, bitrate: int,
                               max_height: int | None = None) -> dict[str, Any]:
        with tempfile.TemporaryDirectory(prefix="pp-tl-spec-", dir=self.root) as td:
            spec, result = Path(td) / "spec.json", Path(td) / "result.json"
            spec.write_text(json.dumps({"paths": frame_paths, "out": out, "bitrate": bitrate, "max_height": max_height}))
            cmd = hostos.background_prefix() + [sys.executable, "-m", "printerpilot_hub.video", "encode",
                                                str(spec), str(result)]
            pkg_parent = str(Path(__file__).resolve().parent.parent)
            env = dict(os.environ)
            env["PYTHONPATH"] = pkg_parent + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
            proc = await hostos.spawn(*cmd, group=False, background=True, cwd=pkg_parent, env=env,
                                      stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE)
            try:
                await asyncio.wait_for(proc.wait(), ENCODE_TIMEOUT_S)
            except asyncio.TimeoutError:
                return {"ok": False, "error": f"the encode took longer than {ENCODE_TIMEOUT_S:.0f} s"}
            finally:
                if proc.returncode is None:
                    hostos.kill_child(proc)
                    await proc.wait()
                hostos.release(proc)
            err = (await proc.stderr.read()).decode(errors="replace")[-400:] if proc.stderr else ""
            if not result.exists():
                return {"ok": False, "error": f"the encoder exited {proc.returncode} with no result. {err}".strip()}
            return json.loads(result.read_text())

    # ---- keeping the cache small --------------------------------------------------------------------------------------
    def _prune(self, keep: str) -> None:
        """Oldest videos first until the cache is under its cap; the one just made is never the one removed."""
        try:
            vids = sorted((p for p in self.root.glob("*.mp4") if p.stem != keep and not p.name.endswith(".relay.mp4")),
                          key=lambda p: p.stat().st_mtime)
            used = sum(p.stat().st_size for p in self.root.glob("*.mp4"))
            for p in vids:
                if used <= self.cap_bytes:
                    break
                used -= p.stat().st_size
                p.unlink(missing_ok=True)
                self._meta(p.stem).unlink(missing_ok=True)
                self._relay_mp4(p.stem).unlink(missing_ok=True)
        except OSError:
            log.exception("could not prune the timelapse cache")
