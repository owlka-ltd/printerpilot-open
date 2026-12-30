"""Wire the hub together and run it."""
from __future__ import annotations

import asyncio
import errno
import logging
import os
import signal
import time
from typing import Any

from aiohttp import web

from .audit import AuditLog
from .auth import TokenStore
from .camera import CameraHub
from .credentials import CredentialStore, default_store
from .eta_history import EtaHistory
from .tune_history import TuneHistory
from .executor import Executor
from .analytics import DaemonSource
from .drivers.base import PrinterOffline
from .filament import FilamentService, FilamentStore
from .howwasit import AskStore
from .ledger import Ledger
from .push import PushSender, watch_apple
from .manager import Manager
from .relay_client import RelayClient
from . import relay_identity, watchdog
from .relay_identity import IdentityError, load_or_create
from .pairing_lifecycle import run_pruner
from .relay_peers import PairingStore, PeerStore
from .recorder import DEFAULT_CAP_BYTES, DEFAULT_MIN_FREE_BYTES, GB, Recorder, RecordingStore
from .compactor import Compactor
from .server import Context, _print_files, build_app, hub_has_phones, start_measure_prewarm, start_prewarm, start_print_files
from .pause_forecast import PauseForecaster
from .layer_pace import LayerPaceEta
from .layer_profile import LayerProfiles
from .print_notices import PrintNotices
from .shutdown_incident import (AUTO_OFF_FILE, BED_HOLD_DIR, MEANS_FOLLOWUP, ShutdownIncidents, klipper_reason,
                                send_owner_email)
from .plate import PlateTracker
from .plate_watch import PlateWatch
from .push import PushSender
from .state import HubState
from . import advertise, awake, firewall, gcode_settings, hostos, lan_signin, lan_tls, paths
from .tunnel import Tunnel
from .account_directory import AccountDirectory

log = logging.getLogger("printerpilot.hub")
DEFAULT_PORT = relay_identity.OWNER_PORT   # 8095; defined in relay_identity so the owner test and the hub agree


class PortTaken(Exception):
    """Another process already listens on the hub's port. ``str(e)`` is the sentence to show the customer."""


def port_taken_sentence(port: int) -> str:
    return (f"PrinterPilot's hub is already running on this computer (port {port} is in use), so this second one "
            "did not start. Only one hub can run per computer: if another Windows account is signed in, "
            "it may be running there. Close that one first if you meant to replace it.")


def _is_address_in_use(e: OSError) -> bool:
    # EADDRINUSE is 98 on Linux, 48 on macOS, and WSAEADDRINUSE 10048 on Windows (which has no errno name for it).
    return e.errno in (errno.EADDRINUSE, 10048)


def port_is_free(host: str, port: int) -> bool:
    """Could a listener bind this port right now? Asked BEFORE the hub starts anything, so a second hub never
    reconnects to the printers (a Bambu allows few connections) before finding out it cannot serve.

    Bound the way the real listener binds: with SO_REUSEADDR on Mac and Linux (so a socket lingering in TIME_WAIT
    after a restart is not mistaken for a running hub), and without it on Windows, where it would let two
    listeners share a port.

    A hub on every interface (``0.0.0.0``) is also checked on ``127.0.0.1``: on a Mac a wildcard bind succeeds while
    ANOTHER program holds the loopback address on the same port, and the desktop app on this computer talks to
    127.0.0.1, so it would reach that program instead of the hub (seen with devd on 127.0.0.1:8096)."""
    hosts = [host] + (["127.0.0.1"] if host in ("0.0.0.0", "") else [])
    return all(_can_bind(h, port) for h in hosts)


def _can_bind(host: str, port: int) -> bool:
    import socket
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        if os.name != "nt":
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind((host, port))
        return True
    except OSError as e:
        return not _is_address_in_use(e)             # any other failure is for the real listener to report
    finally:
        s.close()


def install_stop_handlers(loop: asyncio.AbstractEventLoop, stop: asyncio.Event) -> None:
    """Make Ctrl-C and a polite kill set ``stop``.

    ``loop.add_signal_handler`` where the event loop has it (Mac, Linux). Windows' loop raises NotImplementedError,
    so there it is ``signal.signal`` for Ctrl-C (SIGINT) and Ctrl-Break (SIGBREAK). A plain signal handler runs on the
    main thread outside the loop, so it must not touch the Event directly: it hands ``stop.set`` to the loop."""
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except NotImplementedError:
            break
    else:
        return
    def _from_signal(_signum, _frame) -> None:
        loop.call_soon_threadsafe(stop.set)
    for name in ("SIGINT", "SIGBREAK"):
        sig = getattr(signal, name, None)
        if sig is not None:
            signal.signal(sig, _from_signal)
RELAY_URL_ENV = "PRINTERPILOT_RELAY_URL"   # e.g. https://relay.example.com; unset = the relay door stays shut


RELAY_CLIENT: RelayClient | None = None     # the running client, so the Windows sleep/resume watcher can nudge it (start_windows_lan)


def start_windows_lan(ctx: Context, relay: RelayClient | None, *, force: bool = False) -> list[asyncio.Task]:
    """Windows only (slice W4); on a Mac this starts nothing and returns []. Three small background jobs:

      * the firewall check: can a phone on the LAN reach this hub? Says so in words if not (`firewall.py`), never changes anything;
      * stay-awake: Windows is asked not to sleep while a printer is printing or paused, or the relay is in use (`awake.py`);
      * resume: when the computer wakes from sleep the relay reconnects at once instead of waiting out a dead socket.

    ``PRINTERPILOT_NO_STAY_AWAKE=1`` and ``PRINTERPILOT_NO_FIREWALL_CHECK=1`` switch the first two off (a test hub on a developer's PC
    must not hold it awake or run PowerShell). Never raises."""
    if not (force or hostos._on_windows()):
        return []
    tasks: list[asyncio.Task] = []
    try:
        if not os.environ.get("PRINTERPILOT_NO_FIREWALL_CHECK"):
            tasks.append(asyncio.create_task(firewall.watch(), name="firewall-check"))
        keeper = awake.shared()
        if not os.environ.get("PRINTERPILOT_NO_STAY_AWAKE"):
            tasks.append(asyncio.create_task(
                awake.watch(keeper, ctx.manager.printers, relay.in_use if relay is not None else None), name="stay-awake"))

        def on_resume(gap: float) -> None:
            keeper.reassert()                       # the request may have been dropped by the sleep; make it again
            if relay is not None:
                relay.nudge()
        tasks.append(asyncio.create_task(awake.watch_for_resume(on_resume), name="resume-watch"))
    except Exception:                               # noqa: BLE001 -- these are conveniences; the hub must still start
        log.exception("could not start the Windows network and sleep watchers; the hub carries on without them")
    return tasks


def stop_windows_lan(tasks: list[asyncio.Task]) -> None:
    """The hub is exiting: stop the Windows watchers and GIVE THE SLEEP REQUEST BACK. Does nothing when none were started."""
    for t in tasks:
        t.cancel()
    if tasks:
        awake.shared().close()


def start_relay(ctx: Context, app: web.Application) -> asyncio.Task | None:
    """Open the relay door if one is configured. Never raises: a relay problem must not take the HTTP
    server down, so every failure here is logged at ERROR and the hub carries on LAN-only."""
    if relay_identity.is_scratch_hub():
        log.info("not connecting to the relay: this is not the owner's hub")
        return None
    url = os.environ.get(RELAY_URL_ENV, "").strip()
    if not url:
        log.info("%s is not set: the hub is reachable on the LAN only", RELAY_URL_ENV)
        return None
    try:
        # `on_delivered` IS THE RELAY'S HALF OF THE ALERT-DELIVERY RECORD. A subscribed phone is pushed the
        # whole printer list over the WebSocket and never calls `GET /v1/printers`, so without this an alert
        # shown to a phone outside the house -- the user's normal case -- would have no record of having been
        # shown, and nothing would ever auto-retire. See `HubState.mark_snapshot_surfaced`. `cameras` is what
        # lets a phone outside the house see a picture at all: `/v1/cameras/<id>/live` is an MJPEG response that
        # never ends, so it cannot be one sealed request/response pair and answers 501 through the relay. The
        # `camera:<id>` topic pushes discrete frames instead, each its own sealed envelope, capped at about two
        # a second. See CAMERA_* in relay_client.py for why it is capped.
        ident = load_or_create()
        client = RelayClient(url, ident, PeerStore(), PairingStore(), Tunnel(app),
                             ctx.manager.printers, on_delivered=ctx.state.mark_snapshot_surfaced,
                             cameras=ctx.cameras, verifier=ctx.identity, owner=ctx.owner,
                             pair_limiter=ctx.pair_limiter, tokens=ctx.tokens)
    except IdentityError as e:
        log.error("RELAY DISABLED: %s %s", e.reason, e.fix)
        return None
    except ValueError as e:
        log.error("RELAY DISABLED: %s: %s", RELAY_URL_ENV, e)
        return None
    directory = AccountDirectory(url, ident, ctx.owner)
    ctx.account_directory = directory
    global RELAY_CLIENT
    RELAY_CLIENT = client
    return asyncio.create_task(_run_relay(client, directory), name="relay-client")


async def _run_relay(client, directory) -> None:
    """The relay client and the account directory share one task, so whoever cancels the relay at shutdown cancels both.
    The directory is a convenience: if it ever fails it is logged and left, and never takes the relay down with it."""
    async def keep_directory() -> None:
        while True:
            try:
                await directory.run()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("the account directory failed; trying again in a minute")
                await asyncio.sleep(60)

    side = asyncio.create_task(keep_directory(), name="account-directory")
    try:
        await client.run()
    finally:
        side.cancel()
        await asyncio.gather(side, return_exceptions=True)


CAD_CLOSE_TIMEOUT_S = 5.0


async def close_cad(cad) -> None:
    """Stop the design engine at shutdown without ever holding up, or skipping, the rest of the cleanup. A clean close
    waits for a build in flight (up to its own timeout, minutes); here that is cut to a few seconds and the worker is
    killed outright if it does not finish, and any error is logged, not raised."""
    try:
        await asyncio.wait_for(cad.close(), CAD_CLOSE_TIMEOUT_S)
    except asyncio.CancelledError:
        raise
    except Exception as e:                          # includes the timeout
        log.warning("design engine did not close cleanly (%s); killing it", type(e).__name__)
        kill = getattr(getattr(cad, "kernel", None), "kill", None)
        try:
            if kill:
                kill()
        except Exception:
            log.exception("could not kill the design engine")


CAD_CLOSE_TIMEOUT_S = 5.0


async def close_cad(cad) -> None:
    """Stop the design engine at shutdown without ever holding up, or skipping, the rest of the cleanup. A clean close
    waits for a build in flight (up to its own timeout, minutes); here that is cut to a few seconds and the worker is
    killed outright if it does not finish, and any error is logged, not raised."""
    try:
        await asyncio.wait_for(cad.close(), CAD_CLOSE_TIMEOUT_S)
    except asyncio.CancelledError:
        raise
    except Exception as e:                          # includes the timeout
        log.warning("design engine did not close cleanly (%s); killing it", type(e).__name__)
        kill = getattr(getattr(cad, "kernel", None), "kill", None)
        try:
            if kill:
                kill()
        except Exception:
            log.exception("could not kill the design engine")


def build_context(creds: CredentialStore | None = None) -> Context:
    min_free = int(float(os.environ.get("PRINTERPILOT_MIN_FREE_GB", DEFAULT_MIN_FREE_BYTES / GB)) * GB)
    cap = int(float(os.environ.get("PRINTERPILOT_RECORDINGS_CAP_GB", DEFAULT_CAP_BYTES / GB)) * GB)
    store = RecordingStore(min_free_bytes=min_free, cap_bytes=cap)
    state = HubState()
    plate_watch = PlateWatch(store, state=state)
    analytics = DaemonSource()
    eta_history = EtaHistory()
    tune_history = TuneHistory()
    manager = Manager(creds or default_store(), store=store, state=state, analytics=analytics,
                      eta_history=eta_history, tune_history=tune_history, plate_watch=plate_watch)
    def _pause_stream(pid):
        d = manager.get_driver(pid)
        fn = getattr(d, "stream_job_file", None)
        return fn if callable(fn) else None
    def _pause_settings(pid):
        d = manager.get_driver(pid)
        fn = getattr(d, "motion_settings", None)
        return fn if callable(fn) else None
    manager.pause_forecast = PauseForecaster(_pause_stream, settings_for=_pause_settings)
    cameras = CameraHub(manager.driver_for_camera)
    ledger = Ledger()
    audit = AuditLog()
    executor = Executor(manager.get_driver, audit, ledger=ledger, pause_kind=manager.pause_kind)
    manager.audit_rows = audit.recent

    async def sources():
        return await manager.printers()

    async def bed_mesh(pid):
        d = manager.get_driver(pid)
        if d is None:
            raise PrinterOffline("printer not connected")
        return await d.bed_mesh()

    async def nozzle(pid):
        d = manager.get_driver(pid)
        if d is None:
            raise PrinterOffline("printer not connected")
        return await d.nozzle()

    async def file_tail(pid):
        d = manager.get_driver(pid)
        if d is None:
            raise PrinterOffline("printer not connected")
        return await d.fetch_job_tail(gcode_settings.TAIL_BYTES)

    async def job_file(pid, dest):
        d = manager.get_driver(pid)
        if d is None:
            raise PrinterOffline("printer not connected")
        # The recorder wants the title and the plate picture, which a Bambu 3MF keeps at its FRONT: read only that
        # (the whole 39 MB job took 530 s mid-print against a 90 s budget; drivers/zip_head.py).
        head = getattr(d, "fetch_job_head", None)
        return await (head(dest) if head is not None else d.fetch_job_file(dest))

    async def identity(pid):
        d = manager.get_driver(pid)
        if d is None:
            raise PrinterOffline("printer not connected")
        return await d.print_identity()

    async def history(pid):
        """The printer's own record of how its jobs ended. Read-only; the recorder asks for it only when it is
        about to close a print it never saw end. A driver that keeps no history raises `Unsupported`, which the
        recorder treats as "it did not say"."""
        d = manager.get_driver(pid)
        if d is None:
            raise PrinterOffline("printer not connected")
        return await d.job_history(20)

    asks = AskStore()
    filament = FilamentService(FilamentStore(), manager.get_driver, manager.printer)
    manager.reel_runs_out = filament.runs_out_for   # each material's `runs_out` (reel_forecast.py)
    # THE SENDER IS WIRED NOW. It was None while `push.py` lived on its own branch; both have merged, so the
    # "how was this print?" ask reaches his phone with the app closed, which is the only state that matters for a
    # print that finished overnight. With no Apple key in the Keychain the sender says so plainly and the hub runs
    # exactly as before -- the ask is still recorded and still answerable in the app either way, so wiring this
    # can only add a buzz, never remove the record.
    pusher = PushSender(state, credentials=creds or default_store())
    # ONE SENDER, TWO PRODUCERS, AND DELIBERATELY THE SAME INSTANCE. `PushSender` caches the provider
    # token for 45 minutes and Apple rate-limits a provider that re-signs per push, so a second instance
    # would halve the benefit of that cache for no reason. `PrintNotices` owns the lock-screen tile, the
    # pause/resume/start notifications and -- SINCE, AND NOT BEFORE
    # -- the driver-condition ones. This comment claimed the driver alerts already belonged to it
    # while `notify_alert` had no production caller at all, so a printer that stopped answering
    # notified nobody. `on_conditions` below is the caller that makes the sentence true.
    # The recorder's own `_ask_how_it_went` owns the print-finished buzz. Neither sends what the
    # other sends.
    # `manager.printers` is passed so the fleet Live Activity tile can carry EVERY running print on
    # a push. Without it the hub could only ever push one print to a tile that shows several, which
    # would collapse the Dynamic Island back to one print with the app closed.
    notices = PrintNotices(state, pusher, printers=manager.printers)
    # A PRINTER THAT STOPS ITSELF MID-PRINT (RCA): an urgent push + an email at any hour, the Needs-you card's words, and
    # the evidence saved. Every command it can send goes through the SAME executor as the app's. The one restart it sends
    # unasked is the automatic recovery (mid-print, or while it holds the bed warm), through the executor's single
    # sanctioned door; any other restart is the person's, behind the ordinary card.
    async def incident_save_log(pid, dest, cap):
        d = manager.get_driver(pid)
        fn = getattr(d, "save_log", None)
        if fn is None:
            raise NotImplementedError
        return await fn("klippy.log", dest, cap)

    async def incident_save_previous(pid, dest, cap):
        fn = getattr(manager.get_driver(pid), "save_previous_log", None)
        if fn is None:
            raise NotImplementedError
        return await fn(dest, cap)

    async def incident_snapshot(pid):
        d = manager.get_driver(pid)
        fn = getattr(d, "incident_snapshot", None)
        if fn is None:
            raise NotImplementedError
        return await fn()

    async def incident_announce(printer, incident):
        # Both channels, independent: a push that cannot be sent (no key, no phone) must not stop the email, and the other
        # way round. The email is the one that reaches him at 03:00 with his phone on Do Not Disturb. EXCEPT while the hub
        # is recovering the printer itself (notify through the app, not by email). If recovery then fails or gives up,
        # `incident_followup` below still sends both.
        recovering = (incident.get("auto_recovery") or {}).get("state") == "starting"

        async def no_email():
            return "skipped: the hub is recovering the printer automatically"
        pushed, emailed = await asyncio.gather(notices.announce_shutdown(printer, incident),
                                               no_email() if recovering else
                                               send_owner_email(incident["title"], incident["body"],
                                                                technical=klipper_reason(incident.get("klipper_text"))),
                                               return_exceptions=True)
        return {"push": pushed if isinstance(pushed, bool) else f"failed: {type(pushed).__name__}",
                "email": emailed if isinstance(emailed, str) else f"failed: {type(emailed).__name__}"}

    async def incident_followup(printer, incident, title, body):
        await asyncio.gather(notices.announce_note(printer, title, body), send_owner_email(title, body, means=MEANS_FOLLOWUP,
                                                                       technical=incident.get("email_technical")),
                             return_exceptions=True)

    def incident_held(pid):
        d = manager.get_driver(pid)
        fn = getattr(d, "held", None)
        return bool(fn()) if callable(fn) else False

    async def incident_note(printer, incident, title, body):
        await notices.announce_note(printer, title, body)      # push only: good news is not an email

    def incident_auto_recover(pid):
        # ON by default. Off for every printer while `<config dir>/printer_auto_recovery_off` exists.
        return not (paths.config_dir() / AUTO_OFF_FILE).exists()

    def incident_bed_hold(pid):
        # OPT-IN per printer: `<config dir>/bed_hold/<printer id>` exists (see shutdown_incident.BED_HOLD_DIR).
        return (paths.config_dir() / BED_HOLD_DIR / pid).exists()

    incidents = ShutdownIncidents(execute=executor.execute, announce=incident_announce, followup=incident_followup,
                                  save_log=incident_save_log, snapshot=incident_snapshot, held=incident_held,
                                  auto_recover=incident_auto_recover, note=incident_note,
                                  bed_hold_opt_in=incident_bed_hold, save_previous=incident_save_previous)
    executor.on_sent = incidents.note_command
    manager.incident_alerts = incidents.alerts_for
    manager.incident_of = incidents.incident   # the overview's "restarted for you" card (overview.py)
    recorder = Recorder(store, sources, cameras.snapshot, acquire=cameras.acquire, release=cameras.release,
                        persistent=cameras.is_persistent, ledger=ledger, bed_mesh=bed_mesh, nozzle=nozzle,
                        file_tail=file_tail,
                        identity=identity, history=history, on_print_event=notices.on_print_event,
                        asks=asks, push=pusher, push_account=notices, filament=filament.observe,
                        on_conditions=notices.announce_conditions, plate_watch=plate_watch,
                        on_recording_stopped=notices.announce_recording_stopped,
                        camera_recovery=cameras.recovery, job_file=job_file, incidents=incidents)
    manager.recording_alerts = recorder.alerts_for
    manager.job_title = recorder.job_title
    manager.last_print = recorder.last_print
    manager.job_origin = recorder.job_origin
    manager.job_started = recorder.job_started
    manager.plates = PlateTracker()
    ctx = Context(manager=manager, executor=executor, cameras=cameras, store=store, tokens=TokenStore(),
                  recorder=recorder, started=time.time(), state=state, analytics=analytics,
                  ledger=ledger, eta_history=eta_history, tune_history=tune_history,
                  asks=asks, filament=filament, notices=notices,
                  compactor=Compactor(store, busy=recorder.in_burst), layer_profiles=LayerProfiles())
    # Both read the hub's own kept copy of the job file (print_files.py), never the printer's.
    manager.layer_eta = LayerPaceEta(lambda pid, file, started: _print_files(ctx).kept_path(pid, file, started),
                                     ctx.layer_profiles)
    return ctx


def _recorder_ended(task: "asyncio.Task") -> None:
    if task.cancelled():
        return
    exc = task.exception()
    log.critical("THE RECORDER HAS ENDED AND IS NOT RUNNING%s", f": {type(exc).__name__}: {exc}" if exc else " (it returned)")


def prepare_ownership(ctx: Context) -> None:
    """Before the hub listens: mend the owner record if it needs it, and open a hub nobody has set up yet. A hub that
    already has phones is never opened by a restart. Never raises."""
    try:
        ctx.owner.heal()
        if not ctx.owner.is_claimed() and not hub_has_phones(ctx.tokens):
            ctx.owner.open_for_setup("started with no phones yet")
    except OSError as e:
        log.error("could not open this hub for setup (%s); run `python -m printerpilot_hub allow-claim`", type(e).__name__)


async def serve(host: str = "0.0.0.0", port: int = DEFAULT_PORT) -> None:
    if not port_is_free(host, port):
        raise PortTaken(port_taken_sentence(port))
    relay_identity.declare_hub(port)       # FIRST: before anything asks for an identity or opens the relay
    # Before anything connects anywhere: name lookups and printer reads get their own thread pools, and a thread that
    # restarts a hub which has stopped doing its job starts watching (watchdog.py).
    dog = watchdog.install(asyncio.get_running_loop())
    ctx = build_context()
    await ctx.manager.start()
    prepare_ownership(ctx)
    app = build_app(ctx)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, host, port)
    try:
        await site.start()
    except OSError as e:
        if not _is_address_in_use(e):
            raise
        # A second hub on the same port. Undo what this one had started, then say so in a sentence (no traceback).
        await ctx.manager.stop()
        await runner.cleanup()
        ctx.store.close()
        ctx.ledger.close()
        ctx.eta_history.close()
        if ctx.tune_history is not None:
            ctx.tune_history.close()
        raise PortTaken(port_taken_sentence(port)) from e
    ctx.lan_tls = await lan_tls.open_door(runner, host, port, port_is_free)
    ctx.lan_tls_failed = ctx.lan_tls is None
    if ctx.lan_tls_failed and ctx.lan_policy.require_encryption:
        log.error("%s", lan_signin.NO_DOOR)
    if ctx.lan_use.report()["plain_unused"] and not ctx.lan_policy.require_encryption:
        log.warning("no app has used the unencrypted home connection for a fortnight: "
                    "`python -m printerpilot_hub lan-policy --require-encryption on` would turn nobody away")
    rec_task = asyncio.create_task(ctx.recorder.run(), name="recorder") if ctx.recorder else None
    if rec_task:
        # `run` only ever ends by being cancelled. If this fires for any other reason the recorder is GONE and the
        # watchdog went with it, so say so loudly: the task used to finish with nothing in the log at all.
        rec_task.add_done_callback(_recorder_ended)
    # Old finished recordings -> HEVC video, at background priority; waits while any printer is in a 1 fps burst.
    compact_task = asyncio.create_task(ctx.compactor.run(), name="compactor") if ctx.compactor else None
    relay_task = start_relay(ctx, app)
    apple_task = asyncio.create_task(watch_apple(ctx.state), name="apple-reachable")
    prune_task = asyncio.create_task(run_pruner(ctx.tokens, PeerStore()), name="stale-pairings")
    prewarm_task = start_prewarm(ctx)
    measure_task = start_measure_prewarm(ctx)     # models measured on arrival (measured.py)
    print_files_task = start_print_files(ctx)     # every print keeps its G-code and model (print_files.py)
    stop_bonjour = await advertise.start(port)
    lan_tasks = start_windows_lan(ctx, RELAY_CLIENT if relay_task else None)
    log.info("PrinterPilot hub listening on %s:%d", host, port)
    stop = asyncio.Event()
    install_stop_handlers(asyncio.get_running_loop(), stop)
    await stop.wait()
    dog.stop()
    if rec_task:
        rec_task.cancel()
    if compact_task:
        compact_task.cancel()
    if relay_task:
        relay_task.cancel()
    prewarm_task.cancel()
    measure_task.cancel()
    prune_task.cancel()
    apple_task.cancel()
    print_files_task.cancel()
    stop_windows_lan(lan_tasks)
    if stop_bonjour:
        await stop_bonjour()
    await ctx.cameras.close()
    if ctx.cad:
        await close_cad(ctx.cad)            # ends the design-engine worker process; never stalls or skips the rest
    await ctx.manager.stop()
    await runner.cleanup()
    ctx.store.close()
    ctx.ledger.close()
    ctx.eta_history.close()
    if ctx.tune_history is not None:
        ctx.tune_history.close()
