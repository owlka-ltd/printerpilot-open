"""Printer registry: pairing, config, driver supervision. One connection per printer."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from . import catalogue, overview, paths, pause_reason, pools, print_name, printer_certs, truth, watchdog
from .analytics import DaemonSource, overlay
from .eta_history import EtaHistory
from .credentials import CredentialStore, default_store
from .extra_cameras import ExtraCamera, ExtraCameraConfigError, make_extra_camera, parse_extra_cameras
from .drivers import Driver, DriverError, driver_for
from .drivers.base import BadArgs
from .models import ACTIVE_STATES, SHAPES, blank_printer, iso, now_iso, slugify
from .recorder import RecordingStore
from .state import HubState

log = logging.getLogger("printerpilot.manager")
RECONNECT_S = 30
HOST_RE = re.compile(r"^[A-Za-z0-9._:\[\]-]{1,253}$")
RECONNECT_WAIT_S = 6.0


# THE HUB'S FALLBACK WAS A COLOUR THE APP DOES NOT OFFER. It was hardcoded `#C77DFF`, a purple that
# appears nowhere in `PairingViewModel.colourChoices` -- so every printer added without an explicit colour
# got a ninth colour no customer could ever have picked, and all of the user's three ended up identical,
# which defeats the whole point of a per-printer tint. The lock-screen rows are tinted from this value, so
# it is what he saw when he said it did not match.
#
# It is now the brand mark, so an un-chosen printer looks like PrinterPilot rather than like nothing.
# Choosing a colour per printer still works and is still the way to tell two machines apart.
DEFAULT_PRINTER_COLOUR = "#3D9BFF"


CAMERA_PRINTER_AWAY = ("The printer is not connected yet.", "The camera comes back when the hub reconnects to the printer.")
CAMERA_SILENT = ("The printer's own camera is not answering.", "PrinterPilot keeps trying, and it comes back when it answers.")


class OfflineOwnCamera:
    """Stands in for a printer's OWN camera while the printer is not connected (known from the last time it was).
    Duck-typed like an `ExtraCamera` for `CameraHub` and the camera routes, so the listed id answers `503 {reason, fix}`
    in plain words instead of `404`, as the contract promises for a camera that is listed but cannot answer."""

    persistent_camera = False

    def __init__(self, printer_id: str, entry: dict[str, Any], why: tuple[str, str] = CAMERA_PRINTER_AWAY) -> None:
        self.id, self.identity, self._why = entry["id"], {"id": printer_id}, why

    def camera_recovery(self, camera_id: str) -> dict[str, Any] | None:
        return None

    async def camera_stream(self, camera_id: str):
        raise DriverError(*self._why)
        yield b""  # pragma: no cover -- makes this an async generator

    async def camera_snapshot(self, camera_id: str) -> bytes:
        raise DriverError(*self._why)


class PairingError(Exception):
    def __init__(self, reason: str, fix: str = ""):
        super().__init__(reason)
        self.reason, self.fix = reason, fix


class Manager:
    def __init__(self, creds: CredentialStore, config_path: Path | None = None,
                 store: RecordingStore | None = None,
                 driver_factory: Callable[[str], type[Driver]] = driver_for,
                 state: HubState | None = None, analytics: DaemonSource | None = None,
                 eta_history: EtaHistory | None = None,
                 tune_history: Any = None, plate_watch: Any = None,
                 extra_camera_kwargs: dict[str, Any] | None = None):
        self.job_title = None          # recorder.job_title(pid): the captured model title of the live print, or None
        self.last_print = None         # recorder.last_print(pid): how the newest print ended, for an idle printer's second line
        self.plates = None             # plate.PlateTracker: is the part still on the plate? (hub bookkeeping, never a command)
        self.job_started = None        # recorder.job_started(pid): the hub's own record of when the running print began
        self.job_origin = None         # recorder.job_origin(p): the true start of a print whose printer reports none, or None
        self.pause_forecast = None     # pause_forecast.PauseForecaster: the next planned pause (M600 etc.) from the live pace
        self.layer_eta = None          # layer_pace.LayerPaceEta: a Bambu finish time from the measured pace, not its countdown
        self.reel_runs_out = None      # FilamentService.runs_out_for(pid, p): {slot: runs_out | None} for the live job (reel_forecast.py)
        self.audit_rows = None         # audit.recent(pid): this hub's own commands, to credit a pause to PrinterPilot
        self._pause_first: dict[str, float] = {}   # pid -> when this hub first saw a console-less printer paused
        self._pause_kinds: dict[str, tuple[str | None, float]] = {}   # pid -> why it is paused, as last served (pause_kind)
        self._last_heard: dict[str, str] = {}      # pid -> the last `heard_at` served (kept for a printer gone quiet)
        self.recording_alerts = None   # recorder.alerts_for(pid): "recording has stopped", served like any other alert
        self.incident_of = None       # ShutdownIncidents.incident(pid): the open incident dict, for overview.py
        self.incident_alerts = None    # ShutdownIncidents.alerts_for(pid): "stopped itself mid-print, bed cooling" (the Needs-you card's text)
        self.plate_watch = plate_watch  # plate_watch.PlateWatch: its alert joins the driver's, so it has the same lifecycle
        self.state = state              # persisted alert list; None = driver alerts pass through untouched
        self.analytics = analytics      # Mac mini daemon adapter; None = the hub's own pace ETA only
        self.eta_history = eta_history  # the hub's own ETA samples; None = not recording
        # The tuning advisor's inputs (layer, speed factor, nozzle sag). Written here rather than by a
        # poller of its own: this path already has the status, so the series costs the printer nothing.
        self.tune_history = tune_history
        self.creds = creds
        self._config_path = config_path
        self.store = store
        self._factory = driver_factory
        self.entries: dict[str, dict[str, Any]] = {}
        self.drivers: dict[str, Driver] = {}
        self.connected: set[str] = set()
        self._tasks: dict[str, asyncio.Task] = {}
        self.driver_errors: dict[str, str] = {}   # family -> last error text
        # Additional cameras (extra_cameras.py): per printer, from its entry's `extra_cameras`. Independent of the printer's
        # own connection: a camera is its own device. `extra_camera_kwargs` lets a test supply the secret store, decoder, etc.
        self.extra_cameras: dict[str, list[ExtraCamera]] = {}
        self.extra_camera_problems: dict[str, str] = {}   # pid -> why its extra cameras were refused (plain words)
        self._extra_camera_kwargs = extra_camera_kwargs or {}
        # The printer's OWN cameras as last seen while it was connected (pid -> entries), kept on disk beside printers.json so
        # that the first seconds after a hub restart, before the printer reconnects, still list its own camera FIRST.
        self._own_cams: dict[str, list[dict[str, Any]]] | None = None

    # ---- config ------------------------------------------------------------------------
    @property
    def config_path(self) -> Path:
        return self._config_path or paths.printers_config_path()

    def _read(self) -> list[dict[str, Any]]:
        p = self.config_path
        return json.loads(p.read_text()).get("printers", []) if p.exists() else []

    def _write(self) -> None:
        p = self.config_path
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps({"printers": list(self.entries.values())}, indent=1))
        os.replace(tmp, p)

    # ---- display order -----------------------------------------------------------------------
    def order(self) -> list[str]:
        """The one shared printer order: the order of `entries`, which is the order saved in printers.json. A new printer is
        appended, so it lands last. Every client lists printers in this order; it is a DISPLAY order."""
        return list(self.entries)

    def reorder(self, ids: list[str]) -> list[str]:
        """Apply a client's full ordered list. Unknown ids are dropped, repeats are ignored, and printers it left out keep
        their current relative order and go after the ones it named. Saved to printers.json, so every device agrees."""
        seen: list[str] = []
        for i in ids:
            if i in self.entries and i not in seen:
                seen.append(i)
        seen += [i for i in self.entries if i not in seen]
        if seen != list(self.entries):
            self.entries = {i: self.entries[i] for i in seen}
            self._write()
        return seen

    # ---- lifecycle ------------------------------------------------------------------------
    async def start(self) -> None:
        for e in self._read():
            self.entries[e["id"]] = e
            self._spawn(e)

    async def stop(self) -> None:
        for t in self._tasks.values():
            t.cancel()
        for t in self._tasks.values():
            try:
                await t
            except (asyncio.CancelledError, Exception):
                pass
        self._tasks.clear()
        for d in self.drivers.values():
            await d.close()
        for cams in self.extra_cameras.values():        # a Nest camera holds a Google stream: tell Google we are done
            for c in cams:
                closer = getattr(c, "close", None)
                if closer is not None:
                    try:
                        await closer()
                    except Exception:                    # noqa: BLE001 -- shutting down must not fail on a camera
                        pass

    def _make_driver(self, entry: dict[str, Any]) -> Driver:
        ident = {k: entry.get(k, "") for k in ("id", "name", "colour", "family", "brand", "model", "shape")}
        return self._factory(entry["family"])(ident, entry["host"], entry.get("options") or {})

    def _load_extra_cameras(self, entry: dict[str, Any]) -> None:
        pid = entry["id"]
        self.extra_cameras.pop(pid, None)
        self.extra_camera_problems.pop(pid, None)
        try:
            cfgs = parse_extra_cameras(entry.get("extra_cameras"))
        except ExtraCameraConfigError as e:
            # A bad camera entry costs the customer the extra cameras and nothing else: the printer still connects.
            # The message names fields, never values.
            self.extra_camera_problems[pid] = e.reason + (" " + e.fix if e.fix else "")
            log.warning("printer %s: extra cameras refused: %s", pid, self.extra_camera_problems[pid])
            return
        if cfgs:
            self.extra_cameras[pid] = [make_extra_camera(pid, c, **self._extra_camera_kwargs) for c in cfgs]

    def _spawn(self, entry: dict[str, Any]) -> None:
        pid = entry["id"]
        self._load_extra_cameras(entry)
        self.drivers[pid] = self._make_driver(entry)
        self._tasks[pid] = asyncio.create_task(self._supervise(pid), name=f"supervise-{pid}")

    async def _supervise(self, pid: str) -> None:
        """Connect, and reconnect if the first attempt failed (printer off at hub start)."""
        while True:
            drv = self.drivers.get(pid)
            if drv is None:
                return
            try:
                await drv.connect(self.creds.get(pid))
                self.connected.add(pid)
                self.driver_errors.pop(drv.family, None)
                return
            except asyncio.CancelledError:
                raise
            except Exception as e:
                self.driver_errors[drv.family] = f"{pid}: {getattr(e, 'reason', None) or type(e).__name__}"
                log.info("printer %s not connected yet: %s", pid, e)
                try:
                    await drv.close()
                except Exception:
                    pass
                await asyncio.sleep(RECONNECT_S)

    # ---- lookups ------------------------------------------------------------------------------
    def get_driver(self, pid: str) -> Driver | None:
        return self.drivers.get(pid) if pid in self.connected else None

    def driver_for_camera(self, cid: str) -> Driver | None:
        for pid, d in self.drivers.items():
            if pid in self.connected and any(c["id"] == cid for c in d.cameras()):
                return d
        # An extra camera answers whether or not its printer is connected right now (it is a separate device). It is
        # duck-typed as a driver for the camera routes and `CameraHub`: identity, persistent_camera, camera_stream,
        # camera_snapshot, camera_recovery.
        for cams in self.extra_cameras.values():
            for c in cams:
                if c.id == cid:
                    return c  # type: ignore[return-value]
        for pid, entries in self._own_cache().items():
            if pid in self.entries and (pid not in self.connected or self._own_camera_silent(pid)):
                why = CAMERA_SILENT if pid in self.connected else CAMERA_PRINTER_AWAY
                for ent in entries:
                    if ent["id"] == cid:
                        return OfflineOwnCamera(pid, ent, why)  # type: ignore[return-value]
        return None

    def _own_camera_silent(self, pid: str) -> bool:
        """Connected, and no camera of its own found, but the printer never clearly said it has none (it is asked again)."""
        d = self.drivers.get(pid) if pid in self.connected else None
        return d is not None and not getattr(d, "cameras_settled", True) and not d.cameras()

    def first_own_camera(self, pid: str) -> str | None:
        """The camera the recorder films: the printer's own first one. No printer is read for this, connected or not."""
        d = self.drivers.get(pid) if pid in self.connected and not self._own_camera_silent(pid) else None
        cams = d.cameras() if d is not None else self._own_cache().get(pid) or []
        return str(cams[0]["id"]) if cams else None

    # ---- the printer's own cameras, remembered across a disconnect or a restart ----------------
    def _own_cache_path(self) -> Path:
        return self.config_path.parent / "own_cameras.json"

    def _own_cache(self) -> dict[str, list[dict[str, Any]]]:
        if self._own_cams is None:
            try:
                raw = json.loads(self._own_cache_path().read_text())
                self._own_cams = {k: [c for c in v if isinstance(c, dict) and isinstance(c.get("id"), str)]
                                  for k, v in raw.items() if isinstance(k, str) and isinstance(v, list)}
            except (OSError, ValueError, AttributeError):
                self._own_cams = {}
        return self._own_cams

    def _save_own_cache(self) -> None:
        try:
            path = self._own_cache_path()
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self._own_cache(), indent=1))
            os.replace(tmp, path)
        except OSError:
            log.warning("could not save the printer's camera list", exc_info=True)

    def _remember_own_cameras(self, pid: str, p: dict[str, Any]) -> list[dict[str, Any]]:
        """The printer's own cameras for this status. While the printer is connected its own report is the truth (and is
        remembered if it changed). While it is not, the last-known entries come back marked `offline`, so `cameras[0]`
        is still the printer's own camera; a printer never seen with a camera has none to show."""
        cache = self._own_cache()
        own = [c for c in (p.get("cameras") or []) if not c.get("extra")]
        authoritative = pid in self.connected and not any(a.get("id") == "driver-error" for a in p.get("alerts") or [])
        if authoritative and not own and self._own_camera_silent(pid):
            # Its place is KEPT, and says why it is dark: an extra camera must never move up and pass for the printer's own.
            return [{**c, "offline": True, "note": " ".join(CAMERA_SILENT)} for c in cache.get(pid, [])]
        if authoritative:
            if cache.get(pid, []) != own:
                if own:
                    cache[pid] = own
                else:
                    cache.pop(pid, None)
                self._save_own_cache()
            return own
        if own:
            return own
        return [{**c, "offline": True, "note": "The printer is not connected yet; this camera works once it is."}
                for c in cache.get(pid, [])]

    def printer_for_camera(self, cid: str) -> str | None:
        d = self.driver_for_camera(cid)
        return d.identity["id"] if d else None

    async def printer(self, pid: str, *, surfaced: bool = False) -> dict[str, Any] | None:
        """`surfaced=True` means "this dict is about to be sent to a real client".

        IT IS THE ONLY EVIDENCE AN ALERT WAS EVER SHOWN TO ANYONE, and auto-retiring depends on it
        (`HubState.mark_alerts_surfaced`). It defaults to FALSE because the busiest caller by far is
        `Recorder.tick`, which reads every printer several times a second for its own bookkeeping and tells
        nobody anything; if its reads counted as delivery, every alert would be "delivered" the moment it
        was raised and a fault that cleared between two of the user's glances would retire unseen. Only the
        handlers that answer the app pass True.
        """
        e = self.entries.get(pid)
        if e is None:
            return None
        # The watchdog's measure of "printer reads are finishing". A read that is cancelled has not finished.
        watchdog.READS.started()
        try:
            got = await self._read_printer(pid, e, surfaced=surfaced)
        except Exception:
            watchdog.READS.finished()
            raise
        watchdog.READS.finished()
        return got

    async def _read_printer(self, pid: str, e: dict[str, Any], *, surfaced: bool) -> dict[str, Any]:
        p = await self._printer_raw(pid, e)
        p["host"] = e["host"]
        p["connection"] = "hub"
        p["heard_at"] = self._heard_at(pid, p)
        own_cams = self._remember_own_cameras(pid, p)
        p["cameras"] = own_cams
        if self.extra_cameras.get(pid):
            # APPENDED after the printer's own cameras, so a client that only reads the first one is unchanged. While the
            # printer is disconnected its last-known own camera is still first (`_remember_own_cameras`).
            p["cameras"] = [*own_cams, *(c.entry() for c in self.extra_cameras[pid])]
        self._explain_pause(pid, p)
        # Remembered for the executor's run-out load rule (decision 1a, `executor.runout_load`). Only while paused.
        self._pause_kinds[pid] = (((p.get("pause_reason") or {}).get("kind") if p.get("state") == "paused" else None),
                                  time.monotonic())
        if self.job_origin is not None and isinstance(p.get("job"), dict):
            # A printer that reports no start (Bambu) has its start held in the driver's memory, which a hub restart
            # resets. The ledger remembers; before the overlay and every ETA/elapsed reader below.
            try:
                origin = self.job_origin(p)
            except Exception:
                origin = None
            if origin:
                p["job"] = {**p["job"], "started_at": origin}
                if p.get("state") in ACTIVE_STATES:
                    # elapsed must follow the start it sits beside: the driver counted from "first seen by this run".
                    p["job"]["elapsed_s"] = max(0, round(time.time() - datetime.fromisoformat(origin.replace("Z", "+00:00")).timestamp()))
        if self.layer_eta is not None and isinstance(p.get("job"), dict):
            # A BAMBU PRINT'S FINISH TIME FROM ITS MEASURED PACE (layer_pace.py), replacing the printer's own countdown,
            # which is the sliced file's estimate read back and was 20-25% pessimistic on the H3C. After job_origin (it
            # needs the true elapsed time) and BEFORE the overlay and the ETA history, so every reader -- the printer
            # page, the history chart, the lock screen -- gets this one estimate. It only ever replaces `eta_method`
            # `gcode`, and leaves the countdown standing whenever it cannot do better. Never raises; sends nothing.
            self.layer_eta(pid, p)
        if self.analytics is not None and p.get("online"):
            overlay(p, await self.analytics.for_printer(e))
        if self.eta_history is not None:   # after the overlay: the point is the ETA the app was actually shown
            await pools.reads(self.eta_history.observe, p)
        if self.tune_history is not None:  # same dict, same tick: no extra request reaches the printer
            await pools.reads(self.tune_history.observe, p)
        if self.plate_watch is not None and p.get("state") in ACTIVE_STATES:
            # "The plate looks empty while the printer says it is printing", from the camera. It is added to the
            # DRIVER's alerts before the merge so it is persisted, retired, cleared and served by exactly the same
            # lifecycle as every other alert, instead of a parallel list. An alert only exists while a print is
            # live: a finished or idle printer never carries one.
            p["alerts"] = [*p.get("alerts", []),
                           *self.plate_watch.alerts_for(pid, (p.get("job") or {}).get("file"))]
        if self.recording_alerts is not None:
            # "THE HUB HAS STOPPED RECORDING THIS PRINT", from the recorder's watchdog. Joined before the merge for the
            # same reason as the plate alert: one lifecycle, so it is persisted, retired and listed in the bell.
            try:
                p["alerts"] = [*p.get("alerts", []), *self.recording_alerts(pid)]
            except Exception:      # a fault in the reporter must not hide the printer
                log.exception("could not read the recording watchdog's alerts for %s", pid)
        raw = next((str(a["detail"]) for a in p.get("alerts") or []
                    if a.get("id") in ("klippy-shutdown", "klippy-error") and a.get("detail")), None)
        if raw:
            # KLIPPER'S OWN WORDS, carried past the merge below, which serves alerts without `detail`. The merge used to drop them: the
            # shutdown incident therefore only ever saw the plain sentence: the reason was reported as "without saying why"
            # and filed nowhere, and the heater-fault rule was judging our words instead of the printer's.
            p["klipper_message"] = raw
        if self.incident_alerts is not None:
            # "THE PRINTER STOPPED ITSELF MID-PRINT AND THE BED IS COOLING" (shutdown_incident.py). Joined before the merge for
            # the same reason as the two above, so it is persisted, retired and listed in the bell by the one lifecycle.
            try:
                p["alerts"] = [*p.get("alerts", []), *self.incident_alerts(pid)]
            except Exception:      # a fault in the reporter must not hide the printer
                log.exception("could not read the shutdown incident for %s", pid)
        if self.last_print is not None and p.get("state") in ("idle", "complete", "cancelled"):
            # `last_print`: how this printer's newest print ended, so every idle printer can read "Ready" in the apps and still
            # say "Last print finished 2h ago". Only on an idle printer: a live, paused, failed or offline printer shows its own
            # state. A v1 app ignores the key.
            try:
                lp = self.last_print(pid)
            except Exception:      # a display nicety must never hide the printer
                lp = None
            if lp is not None:
                p["last_print"] = lp
        self._stop_elapsed_at_end(pid, p)
        if isinstance(p.get("job"), dict):
            # What to CALL the live job (print_name.py). A new dict: the driver's own is not ours to edit.
            title = None
            if self.job_title is not None:
                try:
                    title = self.job_title(pid)
                except Exception:
                    title = None
            dn, dd = print_name.display(p["job"].get("file"), title)
            p["job"] = {**p["job"], "display_name": dn, "display_detail": dd}
        if self.pause_forecast is not None:
            # THE NEXT PLANNED PAUSE (a colour change), predicted by klipper_estimator over the file with the pace of the last
            # 45 minutes as fallback and cross-check (the 2-hour-late M600). CALLED FOR EVERY READING, job or not: a print
            # that ends serves `job: None`, and that call is what makes it delete its copy of the file. `observe` never raises
            # and sends nothing.
            np_ = self.pause_forecast.observe(pid, p)
            if np_ and isinstance(p.get("job"), dict):
                p["job"] = {**p["job"], "next_pause": np_}
        self._truth_of_state(pid, p)
        if self.reel_runs_out is not None and p.get("materials"):
            # EACH REEL'S "RUNS OUT DURING THIS PRINT", from the slicer's plan and what is left on the reel (reel_forecast.py).
            # Every material gets the key (None = nothing to say), on a NEW list so the driver's own dicts are not edited. It
            # reads only what is already cached and never waits for a printer; a fault in it must not hide the printer.
            try:
                ro = self.reel_runs_out(pid, p)
                p["materials"] = [{**m, "runs_out": ro.get(str(m.get("slot")))} for m in p["materials"]]
            except Exception:
                log.exception("could not work out which reel runs out for %s", pid)
        if self.state is not None:
            # THE PRINTER'S STATE AND ITS JOB GO IN WITH THE ALERTS. They are what lets `alert_state` tell a
            # printer that recovered from one that is still broken, and an alert of THIS print from one left over
            # from the last.
            p["alerts"] = self.state.merge_alerts(pid, p["alerts"], printer_state=p.get("state"),
                                                  job=p.get("job"))
            # Retired alerts, kept so "what happened and when" survives auto-retiring. A v1 app
            # ignores the key. `alerts` holds the live conditions plus resolved NOTIFICATIONS (level
            # `info`, `live: false`), which the Needs-you strip ignores and the bell lists.
            p["alert_history"] = self.state.alert_history(pid)
            if surfaced:
                self.state.mark_alerts_surfaced(pid, [str(a["id"]) for a in p["alerts"]])
            # NOTIFICATIONS THAT ARE NOT REACHING HIM. Added after the merge and after the surfaced mark, so it is
            # never persisted as a printer alert and cannot be "retired" by the lifecycle that owns real ones.
            # A failed push used to be a WARNING in a log; this is where he actually looks.
            # ON ONE PRINTER ONLY: it is about this computer, not a printer. Carried by a printer because the apps
            # already draw those, and its Dismiss needs a printer id to answer to.
            trouble = self.state.push_trouble() if pid == self.notice_carrier() else None
            if trouble is not None:
                p["alerts"] = [*p["alerts"], trouble]
            # The recorder's "about 13 hours" is re-counted from when the fault began, as the overview card says it.
            p["alerts"] = overview.age_text_of_alerts(p["alerts"], time.time())
        return p

    def _truth_of_state(self, pid: str, p: dict[str, Any]) -> None:
        """THE HUB USES WHAT IT ALREADY KNOWS (workstream B). Every step is additive and never raises: a planned pause is a
        colour change (not "didn't say why"), `job.paused`, `job.finish_confidence`, `job.elapsed_s` and the plate. Sends
        nothing to a printer."""
        try:
            state = str(p.get("state") or "")
            now = time.time()
            if state == "paused" and self.pause_forecast is not None and isinstance(p.get("pause_reason"), dict):
                r = p["pause_reason"]
                if r.get("kind") in pause_reason.PLANNABLE_KINDS and self.pause_forecast.expected_pause(
                        pid, p.get("file_position"), now) is not None:
                    fixed = pause_reason.as_colour_change(r)
                    p["pause_reason"] = fixed      # the whole dict: keep e.g. on_card, override only kind/text
                    p["alerts"] = [{**a, "text": fixed["text"]} if str(a.get("id") or "").startswith("pause-reason") else a
                                   for a in p.get("alerts", [])]
            job = p.get("job")
            if isinstance(job, dict):
                if not job.get("started_at") and state in ("printing", "paused") and self.job_started is not None:
                    try:
                        st = self.job_started(pid)
                    except Exception:      # noqa: BLE001 - the hub's own record is a fallback, never a reason to fail
                        st = None
                    if st:
                        job = {**job, "started_at": st}
                job = truth.fill_elapsed(job, state, now)
                if state in ("printing", "paused"):
                    job = truth.finish_confidence(job)
                blk = truth.paused_block(p, self._pause_first.get(pid), now)
                if blk is not None:
                    job = {**job, "paused": blk}
                elif "paused" not in job:
                    job = {**job, "paused": None}
                p["job"] = job
            if self.plates is not None:
                p["plate"] = self.plates.observe(pid, p)
        except Exception:      # noqa: BLE001
            log.exception("could not add the truth-of-state fields for %s", pid)

    #: How old a remembered pause reason may be before the run-out Load rule stops trusting it (independent review: a
    #: failed read must not leave a stale "runout" lifting a card for a later pause of another kind).
    PAUSE_KIND_MAX_AGE_S = 30.0

    def pause_kind(self, pid: str) -> str | None:
        """Why this printer is paused (`pause_reason.kind`), as a read in the last 30 s worked it out; None otherwise."""
        kind, at = self._pause_kinds.get(pid) or (None, 0.0)
        return kind if time.monotonic() - at <= self.PAUSE_KIND_MAX_AGE_S else None

    def _heard_at(self, pid: str, p: dict[str, Any]) -> str | None:
        """WHEN THE HUB LAST HEARD FROM THIS PRINTER, as a wall-clock ISO time (redesign, section 2).

        Each app counts the age from this itself, so a printer goes "not connecting" on its own when the
        hub falls silent too. From the driver's own record of its last message when it keeps one; otherwise "now" for a
        printer that answered this read, and the last value we served for one that did not. Never raises."""
        try:
            d = self.drivers.get(pid)
            mono = d.heard_monotonic() if d is not None and pid in self.connected else None
            if mono:
                at = time.time() - max(0.0, time.monotonic() - float(mono))
            elif p.get("online"):
                at = time.time()
            else:
                return self._last_heard.get(pid)
            out = iso(datetime.fromtimestamp(at, timezone.utc))
            self._last_heard[pid] = out
            return out
        except Exception:      # noqa: BLE001 - a display nicety must never hide the printer
            return self._last_heard.get(pid)

    #: States in which the job on the printer has ENDED and its elapsed time must not grow.
    ENDED_STATES = ("complete", "cancelled", "error")

    def _stop_elapsed_at_end(self, pid: str, p: dict[str, Any]) -> None:
        """A FINISHED JOB'S ELAPSED TIME STOPS AT ITS END. the H3C's "SV08Max_duct_parts_ABS" ran 21:44 to 00:18 and the
        app read "Elapsed 9h 9m" the next morning.

        A Bambu reports no elapsed time (`elapsed_s` None) and keeps reporting the finished job until the next print, so
        the apps worked it out as `now - started_at` and it never stopped. Here the hub's own recording of that print
        says when it ended: `elapsed_s` becomes end minus start, and `ended_at` is added. Only when the newest recording
        is of the same file and has ended; anything else is left exactly as the driver sent it. A printer that reports
        its own elapsed time (Moonraker) is never touched. Never raises: a display nicety must not hide the printer."""
        job = p.get("job")
        if (self.last_print is None or not isinstance(job, dict) or p.get("state") not in self.ENDED_STATES
                or job.get("elapsed_s") is not None or not job.get("file")):
            return
        try:
            lp = self.last_print(pid)
            if not lp or lp.get("file") != job["file"] or not lp.get("ended_at"):
                return
            start_iso = job.get("started_at") or lp.get("started_at")
            if not start_iso:
                return
            start = datetime.fromisoformat(str(start_iso).replace("Z", "+00:00"))
            end = datetime.fromisoformat(str(lp["ended_at"]).replace("Z", "+00:00"))
            took = (end - start).total_seconds()
        except Exception:      # noqa: BLE001 - see the docstring
            log.debug("could not stop the elapsed time of %s's finished job", pid, exc_info=True)
            return
        if took < 0:
            return             # the driver's start is newer than the recording's end: not the same run, so no answer
        p["job"] = {**job, "started_at": start_iso, "ended_at": lp["ended_at"], "elapsed_s": round(took)}

    def _explain_pause(self, pid: str, p: dict[str, Any]) -> None:
        """EVERY paused printer carries a reason in plain English, as `pause_reason` and as a `pause-reason*` alert, which
        the app already shows as the message on the Needs you card (it takes the newest non-info alert).

        A Klipper driver works its own out from the console (`MoonrakerDriver._note_pause_reason`) and this only adds
        the one thing it cannot know, whether THIS hub sent the pause (audit.jsonl). A printer with no console (Bambu,
        the stubs) gets its HMS / print_error code if it has one, else the honest "didn't say why". Never raises."""
        try:
            if p.get("state") != "paused":
                self._pause_first.pop(pid, None)
                return
            if p.get("pause_pending"):
                return          # the driver is still reading the log: say nothing yet rather than "unknown" and then a fix
            try:
                rows = self.audit_rows(pid) if self.audit_rows is not None else []
            except Exception:       # noqa: BLE001 - a bad audit file must not hide the printer
                rows = []
            now = time.time()
            first = self._pause_first.setdefault(pid, now)
            r = p.get("pause_reason")
            if r is None:
                code = pause_reason.from_printer_codes(p.get("alerts"))
                r = code or {"kind": "unknown", "text": pause_reason.UNKNOWN_TEXT, "at": None}
                if code is None:
                    r = pause_reason.with_audit(r, rows, first)
                p["pause_reason"] = {k: r[k] for k in ("kind", "text", "at")}
                if not (code and code.get("on_card")):
                    p["alerts"] = [*p.get("alerts", []),
                                   {"id": "pause-reason", "at": iso(datetime.fromtimestamp(first, timezone.utc)),
                                    "level": "warn", "text": r["text"]}]
                return
            fixed = pause_reason.with_audit(r, rows, r.get("at") or first)
            if fixed is not r:
                p["pause_reason"] = {k: fixed[k] for k in ("kind", "text", "at")}
                p["alerts"] = [{**a, "text": fixed["text"]} if str(a.get("id") or "").startswith("pause-reason-") else a
                               for a in p.get("alerts", [])]
        except Exception:       # noqa: BLE001
            log.exception("could not work out why %s is paused", pid)

    async def live_alerts(self, pid: str) -> list[dict[str, Any]]:
        """What the driver itself reports right now (not the persisted list)."""
        return (await self.live_raw(pid)).get("alerts") or []

    async def live_raw(self, pid: str) -> dict[str, Any]:
        """One driver read, unmerged and un-overlaid: the alerts AND the job they belong to.

        `clear_alerts` needs both from the SAME read -- the alerts to decide what to suppress, the
        job to scope that suppression to the print he cleared it during -- and must not go through
        `printer()`, which merges and therefore writes to the state file on the way past.
        """
        e = self.entries.get(pid)
        return await self._printer_raw(pid, e) if e else {}

    async def _printer_raw(self, pid: str, e: dict[str, Any]) -> dict[str, Any]:
        d = self.drivers.get(pid)
        if d is None or pid not in self.connected:
            p = blank_printer(e)
            p["alerts"] = [{"id": "offline", "at": now_iso(), "level": "warn",
                            "text": "The hub is still trying to reach this printer."}]
            return p
        try:
            return await d.status()
        except Exception as e2:  # a driver bug must not take down the whole list
            log.exception("status failed for %s", pid)
            p = blank_printer(e)
            p["alerts"] = [{"id": "driver-error", "at": now_iso(), "level": "error",
                            "text": "PrinterPilot could not read this printer just now. It will try again on its own.",
                            "detail": f"Status failed: {type(e2).__name__}"}]
            return p

    def notice_carrier(self) -> str | None:
        """The one printer the hub-wide "notifications are not arriving" notice is shown on."""
        return next((i for i in self.entries if i in self.connected), next(iter(self.entries), None))

    async def printers(self, *, surfaced: bool = False) -> list[dict[str, Any]]:
        res = await asyncio.gather(*(self.printer(pid, surfaced=surfaced) for pid in self.entries))
        return [p for p in res if p]

    def drivers_health(self) -> dict[str, str]:
        out: dict[str, str] = {}
        for e in self.entries.values():
            fam = e["family"]
            ok = e["id"] in self.connected
            out[fam] = "ok" if ok and out.get(fam, "ok") == "ok" else "error"
        return out

    # ---- pairing -----------------------------------------------------------------------------------
    def _new_id(self, name: str) -> str:
        base, n, pid = slugify(name), 1, slugify(name)
        while pid in self.entries:
            n += 1
            pid = f"{base}-{n}"[:40]
        return pid

    async def add(self, body: dict[str, Any]) -> dict[str, Any]:
        family, host = body.get("family"), str(body.get("host") or "").strip()
        creds = body.get("credentials") or {}
        if not family or not host:
            raise PairingError("Family and host are required.", "Pick the printer type and enter its address.")
        try:
            cls = self._factory(family)
        except DriverError:
            raise PairingError(f"'{family}' is not a printer type the hub knows.", "Pick one from the printer list.") from None
        cat = catalogue.find_model(family, body.get("brand"), body.get("model")) or {}
        name = str(body.get("name") or cat.get("name") or family.title())
        shape = body.get("shape") or cat.get("shape") or "corexy_enclosed"
        if shape not in SHAPES:
            shape = "corexy_enclosed"
        if any(e["host"] == host for e in self.entries.values()):
            raise PairingError("That printer is already added.", "Open it from the printer list instead.")
        pid = self._new_id(name)
        entry = {"id": pid, "name": name, "colour": body.get("colour") or DEFAULT_PRINTER_COLOUR, "family": family,
                 "brand": cat.get("brand", body.get("brand", "")), "model": cat.get("name", body.get("model", "")),
                 "shape": shape, "host": host, "options": {}}
        if family == "bambu" and creds.get("serial"):
            entry["options"] = {"serial": creds["serial"]}
        drv = self._make_driver(entry)
        try:
            await drv.connect(creds)
            check = await drv.capability_check()
            p = await drv.status()
        except BadArgs as e:
            await drv.close()
            raise PairingError(e.reason, e.fix) from e
        except DriverError as e:
            await drv.close()
            raise PairingError(e.reason, e.fix or "Check the address and credentials and try again.") from e
        except Exception as e:
            await drv.close()
            raise PairingError(f"Could not connect ({type(e).__name__}).",
                               "Check the printer is on and on the same network as the hub.") from e
        if creds:
            self.creds.set(pid, creds)
        self.entries[pid] = entry
        self.drivers[pid] = drv
        self.connected.add(pid)
        self._write()
        p["tier"], p["capabilities"] = check["tier"], check["capabilities"]
        return p

    def patch(self, pid: str, body: dict[str, Any]) -> bool:
        e = self.entries.get(pid)
        if e is None:
            return False
        for k in ("name", "colour"):
            if body.get(k):
                e[k] = str(body[k])
                self.drivers[pid].identity[k] = e[k]
        self._write()
        return True

    async def reconfigure(self, pid: str, body: dict[str, Any]) -> None:
        """"Apply and reconnect": new host / camera port / credentials, then restart that printer's driver."""
        e = self.entries[pid]
        host = body.get("host")
        if host is not None:
            host = str(host).strip()
            if not HOST_RE.match(host):
                raise PairingError("That address does not look right.", "Enter the printer's IP address or host name.")
            if any(o["host"] == host for k, o in self.entries.items() if k != pid):
                raise PairingError("Another printer already uses that address.", "Check the address.")
        port = body.get("camera_port")
        if port is not None and (isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535):
            raise PairingError("The camera port must be a number from 1 to 65535.", "Check the camera port.")
        new_creds = body.get("credentials")
        if new_creds is not None and (not isinstance(new_creds, dict) or len(new_creds) > 10
                                      or not all(isinstance(k, str) and isinstance(v, str) for k, v in new_creds.items())):
            raise PairingError("The credentials must be text values.", "Check what you entered.")
        if host:
            e["host"] = host
        if port is not None:
            e["options"] = {**(e.get("options") or {}), "camera_port": port}
        if new_creds:
            self.creds.set(pid, {**(self.creds.get(pid) or {}), **new_creds})
            if e["family"] == "bambu" and new_creds.get("serial"):
                e["options"] = {**(e.get("options") or {}), "serial": new_creds["serial"]}
            if e["family"] == "bambu" and new_creds.get("access_code"):
                printer_certs.store().forget(str((e.get("options") or {}).get("serial")
                                                 or (self.creds.get(pid) or {}).get("serial") or ""))
        t = self._tasks.pop(pid, None)
        if t:
            t.cancel()
            try:
                await t
            except (asyncio.CancelledError, Exception):
                pass
        old = self.drivers.pop(pid, None)
        if old:
            await old.close()
        self.connected.discard(pid)
        self._write()
        self._spawn(e)
        for _ in range(int(RECONNECT_WAIT_S * 10)):
            if pid in self.connected:
                break
            await asyncio.sleep(0.1)

    async def remove(self, pid: str, keep_history: bool = True) -> dict[str, Any] | None:
        if pid not in self.entries:
            return None
        t = self._tasks.pop(pid, None)
        if t:
            t.cancel()
            try:
                await t
            except (asyncio.CancelledError, Exception):
                pass
        d = self.drivers.pop(pid, None)
        if d:
            await d.close()
        self.connected.discard(pid)
        self.extra_cameras.pop(pid, None)
        self.extra_camera_problems.pop(pid, None)
        if self._own_cache().pop(pid, None) is not None:
            self._save_own_cache()
        self.entries.pop(pid)
        self._write()
        if self.state is not None:
            # A REMOVED PRINTER TAKES ITS OUTAGE WITH IT. The condition clocks remember that an outage was
            # already announced so it is not announced twice; left behind, a printer removed mid-outage and then
            # re-added while still unreachable would be told about nothing until it answered once. Found by
            # review.
            self.state.forget_conditions(pid)
        wiped = self.creds.delete(pid)
        deleted: dict[str, Any] = {"printer": pid, "credentials": wiped, "recordings": None,
                                   "history_kept": keep_history}
        if not keep_history and self.store:
            deleted["recordings"] = self.store.delete_printer(pid)
        if not keep_history and self.eta_history:
            self.eta_history.delete_printer(pid)
        return deleted
