"""aiohttp HTTP server implementing docs/HUB-API-CONTRACT.md (v1), port 8095, Bearer auth."""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import re
import shutil
import sqlite3
import tempfile
import uuid
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from aiohttp import web

from . import (__version__, catalogue, discovery, file_facts, file_verdict, gcode_open, gcode_preview, last_printed, paths,
               preflight, printer_source, thumbnails, print_picture)
from . import chat_gate, fits_cache, measured
from . import firewall, prepared_maps
from . import bed_floor, object_names, printer_panel
from . import camera_backoff, overview, model_pages
from . import notice_pictures, layer_profile
from . import print_elsewhere, colour_names
from .shutdown_incident import auto_block_for_reason
from . import plate_layout, preview3mf
from .models import ACTIVE_STATES
from .prepared_maps import PreparedMaps
from .adapt.slot_memory import SlotMemory
from .adapt import copies as copies_mod
from .adapt import fits as fits_mod
from .adapt import packing as packing_mod
from .adapt import sizes as sizes_mod
from .adapt import plan as adapt_plan
from .adapt import source as adapt_source
from .adapt.engine import ADAPTABLE, INSPECTABLE, AdaptEngine, AdaptService, PrinterTarget
from .analytics import DaemonSource
from .eta_history import EtaHistory
from .tune_history import TuneHistory, job_key_for
from .auth import TokenStore
from . import lan_signin, lan_tls
from .identity import SIGN_IN_AGAIN, Identity, IdentityError, IdentityVerifier
from .auth import SCRATCH_PREFIX
from .ownership import OWNER_DAMAGED, Claim, OwnerStore
from .pair_limit import FailureLimiter
from .relay_identity import IdentityError as RelayIdentityError
from . import hub_key_fingerprint
from . import pause_join
from . import timelapse as timelapse_mod
from . import print_facts
from . import relay_pair_code
from .relay_identity import load_or_create as load_relay_identity
from .relay_peers import PeerStore, PeerStoreError
from .relay_pairing import PAIRING_TTL_S, build_payload, configured_relay_url
from .advertise import computer_name
from .camera import CameraHub
from . import search_index as ask_search_index
from .search_index import live as live_search
from .search_index import images as ask_search_images
from .sites import FetchViaClient, SiteRefused, SitesService
from .sites.live_keyed import KeyedSiteLive
from .ask import agentic as ask_agentic, history as ask_history, capabilities as ask_caps, keywords as ask_keywords, make as ask_make, shortlist as ask_shortlist, variants as ask_variants, why as ask_why
from .cad import schema as cad_schema
from claude_tab.service import bundle_files

from .chat import ChatBusy, ChatService, ChatToolContext
from .chat import attachments as chat_attachments
from .chat import memory as chat_memory
from .chat import dev_tools
import hmac
from .cad.service import CadError, CadService, kernel_status
from .cad import kernel_pack
from .cad.worker import ProcessKernel
from .cad.store import DesignStore
from .cad.meshwork import MeshWork, MeshWorkError
from .crashes import CrashError, CrashStore
from .drivers.base import BadArgs, DriverError, NotOnPrinter, PrinterOffline, Unsupported
from .executor import Executor
from .howwasit import AskError, AskStore
from .ledger import Ledger, LedgerError
from .filebrowse import FileBrowseError, FileBrowser
from .folder import FolderError, PrinterPilotFolder
from .library import LibraryError, LibraryStore, design_items
from .llm import autodetect, claude_login
from .llm.config import LLMStore
from .llm.errors import LLMError
from .manager import Manager, PairingError
from .meshy import MeshyError, MeshyService
from .preview3mf import PreviewError, build_preview, build_preview_chunk, build_preview_for
from .filament import FilamentError, FilamentService, FilamentStore
from .print_queue import FILE_SUFFIXES, QueueError, QueueService, QueueStore, display_name
from . import print_queue as pq, queue_plan, lists as lists_mod
from .print_queue import health as queue_health
from . import crashes as crashes_mod
from .fuse import service as fuse_service
from . import gcode_settings, howwasit, postprint, print_name, safety, tune, tune_scan
from . import print_files as print_files_mod
from .recorder import Recorder, RecordingStore
from .slicer import bambu_cli as bambu_cli_mod
from .slicer import bambu_recipes as bambu_recipes_mod
from .slicer import intent as intent_mod
from .slicer import mixing as mixing_mod
from .slicer import my_presets as my_presets_mod
from .slicer import object_settings
from .slicer import orca_choice, orca_preview
from .slicer import paint as paint_mod
from .slicer import profile_finder
from .slicer import runner as slicer_runner
from .slicer import schema as slicer_schema_mod
from .slicer import spool_preset as spool_preset_mod
from .slicer import toolpaths as toolpaths_mod
from .slicer.profiles import ProfileError
from .slicer.service import RequestError, SlicerService
from .credentials import default_store
from .print_notices import PrintNotices
from .push import PushSender
from .state import CLEAR_SCOPES, HubState, PrefsError
from .vendor_source import REPOS as VENDOR_REPOS, SourceError, SourceStore, repos_for as vendor_repos_for

log = logging.getLogger("printerpilot.server")
BOUNDARY = "ppframe"
# The one route that needs no Bearer token is the one that exists to GET one: `/v1/pair` trades a verified
# Apple/Google sign-in for a token. Everything else needs the Bearer token.
PUBLIC_PATHS: set[str] = {"/v1/pair", "/v1/lan/identity"}
RELAY_PEER = "relay_peer"        # request key set ONLY by tunnel.py, in-process, for a request that arrived
                                 # through the relay: the paired phone's ed25519 key already proved the caller


def not_tunnelled(handler):
    """Mark a handler that streams forever (SSE, MJPEG). It cannot be one sealed req/res pair, so the relay
    door refuses it with a plain 501; the HTTP door is unaffected. Status reaches the phone as `ev` frames."""
    handler.not_tunnelled = True
    return handler


@dataclass
class Context:
    manager: Manager
    executor: Executor
    cameras: CameraHub
    store: RecordingStore
    tokens: TokenStore
    recorder: Recorder | None = None
    started: float = 0.0
    state: HubState = field(default_factory=HubState)
    analytics: DaemonSource | None = None
    eta_history: EtaHistory | None = None     # the hub's own ETA samples (eta_history.py)
    tune_history: TuneHistory | None = None   # layer / speed factor / nozzle sag series (tune_history.py)
    # Each kept job file read layer by layer (layer_profile.py): the complexity charts for every printer, and the slicer's
    # clock the Bambu pace ETA measures against. None = neither (a test context).
    layer_profiles: Any = None
    ledger: Ledger = field(default_factory=Ledger)
    llm: LLMStore = field(default_factory=LLMStore)
    vendor: SourceStore | None = None        # a maker's open-source firmware, downloaded only on request; see _vendor()
    slicer: SlicerService | None = None      # created on first use; see _slicer()
    adapt: AdaptService | None = None        # created on first use; see _adapt()
    cad: CadService | None = None            # created on first use; see _cad()
    meshwork: MeshWork | None = None         # cutting into / adding onto a mesh; created on first use; see _meshwork()
    queue: QueueStore = field(default_factory=QueueStore)
    filament: FilamentService | None = None     # reels (filament.py); hub.build_context wires it, else made on first use
    queue_service: QueueService | None = None   # created on first use; see _queue()
    lists: "lists_mod.ListStore" = field(default_factory=lambda: lists_mod.ListStore())
    my_presets: "my_presets_mod.MyPresetStore" = field(default_factory=lambda: my_presets_mod.MyPresetStore())
    library: LibraryStore = field(default_factory=LibraryStore)
    meshy: MeshyService | None = None         # created on first use; see _meshy()
    files: FileBrowser = field(default_factory=FileBrowser)     # browsing the Mac's own folders (filebrowse.py)
    render_state: Any = None                    # _RenderState: renders found + printer-thumbnail fetches
    print_pics: Any = None                      # kept pictures of finished prints (print_picture.Kept); see _kept_pictures()
    folder: PrinterPilotFolder | None = None     # created on first use over `files` and `library`; see _folder()
    owner: OwnerStore = field(default_factory=OwnerStore)
    identity: IdentityVerifier = field(default_factory=IdentityVerifier)
    pair_limiter: FailureLimiter = field(default_factory=FailureLimiter)
    spent_sign_ins: lan_signin.SpentSignIns = field(default_factory=lan_signin.SpentSignIns)
    lan_policy: lan_signin.LanPolicy = field(default_factory=lan_signin.LanPolicy)
    lan_use: lan_signin.LanUse = field(default_factory=lan_signin.LanUse)
    lan_tls: "lan_tls.LanTLS | None" = None                # the encrypted door, once hub.serve has opened it
    lan_tls_failed: bool = False                           # it tried and could not
    account_directory: Any = None                          # set by hub.start_relay; poked when a claim happens
    register_pair_code: Any = relay_pair_code.register      # swapped in tests so nothing reaches the real relay
    asks: AskStore = field(default_factory=AskStore)   # "how was this print?" (howwasit.py)
    crashes: CrashStore = field(default_factory=CrashStore)   # crash/hang reports from the phone (crashes.py)
    # The lock-screen tile and the notification centre's pushes. Created here rather than injected
    # so an Apple key added to the Keychain is picked up on the next send without a hub restart.
    notices: PrintNotices | None = None
    compactor: Any = None                       # compactor.Compactor: old recordings -> HEVC video
    live_search: Any = None                  # AI search's pacing/backoff memory (search_index/live.py Courtesy), made on first use
    live_sites_factory: Any = None           # tests only: builds the site searchers from the Courtesy, so no test touches a real site
    live_search_running: bool = False        # ONE agentic search at a time on this hub: two would double the load on the sites
    ai_search_history: Any = None            # every AI search and its finds (ask/history.py); see _ai_history()
    search_index: Any = None                 # AI search's index (search_index/); a LocalIndex made on first use, see _search_index()
    chat: ChatService | None = None          # full Claude with tools (chat/); created on first use, see _chat()
    previews: gcode_preview.PreviewService | None = None   # drawn pictures of G-code (gcode_preview.py); see _previews()
    online_pictures: Any = None              # id -> cover URL of a Find-the-original result; see print_files_online_picture
    print_files: Any = None                  # every print's G-code + model, kept and linked (print_files.py); see _print_files()
    sites: Any = None                        # the model sites, natively (sites/); created on first use, see _sites()
    timelapses: Any = None                   # a past print's timelapse: the printer's own, else made from the recorder's pictures (timelapse.py)

    def __post_init__(self) -> None:
        if self.manager.state is None:      # one persisted alert list, shared with the printer status
            self.manager.state = self.state
        if self.notices is None:
            # `printers` is wired here too, not only in `hub.build_context`: a Context built
            # directly (a test server, a tool) would otherwise get a `PrintNotices` that cannot
            # build the fleet tile, and the symptom -- a Dynamic Island showing one of three prints
            # with the app closed -- is the one this is meant to prevent.
            self.notices = PrintNotices(self.state, PushSender(self.state, credentials=default_store()),
                                        printers=self.manager.printers)


CTX: web.AppKey = web.AppKey("ctx", Context)
CHAT_RESUME: web.AppKey = web.AppKey("chat_resume", object)
QUEUE_BACKFILL: web.AppKey = web.AppKey("queue_backfill", object)
MODEL_PAGES_KEY: web.AppKey = web.AppKey("model_pages", object)   # tests point the model-page store at a temp dir


def jerr(status: int, reason: str, fix: str = "", **extra: Any) -> web.Response:
    return web.json_response({"reason": reason, "fix": fix, **extra}, status=status)


SCRATCH = "scratch"              # request key: the caller's token is a scratch one (auth.SCRATCH_PREFIX)
DEVD = "devd"                    # request key: this request is devd's own (loopback + its shared token)


def _is_devd(request: web.Request) -> bool:
    """devd (PrinterPilot's development runner, chat/dev_tools.py) authenticates with the shared secret it keeps
    in ~/.claude/printerpilot-devd/token, and ONLY from this machine. It may READ (its post-deploy live checks)
    and post notes into a conversation; nothing else. A relay frame is never devd."""
    given = request.headers.get(dev_tools.TOKEN_HEADER)
    if not given or request.get(RELAY_PEER) or request.remote not in ("127.0.0.1", "::1"):
        return False
    if request.method != "GET" and not (request.method == "POST" and request.path.endswith("/notes")):
        return False
    want = dev_tools.read_token()
    return bool(want) and hmac.compare_digest(given.encode(), want.encode())


@web.middleware
async def auth_mw(request: web.Request, handler):
    ctx: Context = request.app[CTX]
    if _is_devd(request):
        request[DEVD] = True
        return await handler(request)
    relayed = bool(request.get(RELAY_PEER))
    plain = not relayed and lan_tls.is_plain(request)
    # Only while there is an encrypted door to go to: refusing without one would shut every phone out at home.
    if plain and ctx.lan_tls is not None and request.path != "/v1/lan/identity" and ctx.lan_policy.require_encryption:
        return jerr(426, "This version of PrinterPilot is too old to connect at home.",
                    "Update PrinterPilot from the App Store, then open it again.")
    if request.path not in PUBLIC_PATHS and not relayed:
        h = request.headers.get("Authorization", "")
        if not h.startswith("Bearer ") or not ctx.tokens.verify(h[7:].strip()):
            return web.json_response({"reason": "Not signed in.", "fix": "Pair the app with the hub again."},
                                     status=401, headers={"WWW-Authenticate": "Bearer"})
        label = ctx.tokens.label_of(h[7:].strip()) or ""
        request[SCRATCH] = label.startswith(SCRATCH_PREFIX)
        if plain or request.secure:
            ctx.lan_use.note_request(label, plain=plain)
    return await handler(request)


# ---- printers ---------------------------------------------------------------------------------
#: `surfaced=True` ON THESE TWO AND NOWHERE ELSE. They are the responses the app's alert feed, its
#: unread badge and its "Needs you" strip are built from, so being included in one is the only
#: evidence this hub ever has that an alert was put in front of anybody -- and no alert is retired
#: without it (`HubState.mark_alerts_surfaced`, `alert_state.advance` answer 2). Every other caller
#: of `manager.printer` here is answering a different question (a file list, a tune page, a preflight
#: check) and must NOT count as having shown him an alert.
async def list_printers(request: web.Request) -> web.Response:
    return web.json_response(await request.app[CTX].manager.printers(surfaced=True))


async def get_printer_order(request: web.Request) -> web.Response:
    return web.json_response({"order": request.app[CTX].manager.order()})


async def put_printer_order(request: web.Request) -> web.Response:
    """The one shared printer order, so the phone and the Mac app agree. Body `{order: [id, ...]}`; replies with the order
    now in force (unknown ids dropped, left-out printers appended)."""
    try:
        body = await request.json()
    except ValueError:
        return jerr(400, "The request was not valid JSON.")
    ids = body.get("order") if isinstance(body, dict) else None
    if not isinstance(ids, list) or not all(isinstance(i, str) for i in ids):
        return jerr(400, "The body must be {\"order\": [printer ids]}.", "Send every printer id, in the order you want.")
    return web.json_response({"order": request.app[CTX].manager.reorder(ids)})


#: One per hub: what each printer was last doing, so one lost MID-PRINT is told apart from one switched off.
_OVERVIEW_TRACKER = overview.Tracker()


def _heater_fault(raw: str) -> str | None:
    """Klipper's reason, in its plain-words form, names a heater or sensor fault: the card offers Restart anyway
    behind the approval card, never a plain Restart (the printer safety rules, automatic recovery)."""
    why = auto_block_for_reason(raw)
    return why if why and "heater" in why else None


async def get_overview(request: web.Request) -> web.Response:
    """THE HUB ANSWERS ONCE FOR BOTH APPS (overview.py): the verdict line, each printer's group and freshness, and every
    open action card with its buttons. Read-only. Counts as surfacing alerts, like `list_printers`, because the cards
    ARE the alerts put in front of him."""
    ctx: Context = request.app[CTX]
    printers = await ctx.manager.printers(surfaced=True)
    incident_of = getattr(ctx.manager, "incident_of", None)
    notices = getattr(ctx, "notices", None)
    body = overview.build(printers, now=time.time(), tracker=_OVERVIEW_TRACKER, incident_of=incident_of,
                          heater_fault=_heater_fault, kill_switch=bool(ctx.executor._kill()),
                          extras_of=getattr(notices, "overview_extras", None))
    return web.json_response(body)


# ---- wave 3, feature c: the picture a notification carried -------------------------------------------------------
async def notice_picture_route(request: web.Request) -> web.Response:
    """`GET /v1/notices/{notice_id}/picture`: the picture frozen when that notification was sent (`notice_pictures`).
    The phone's notification extension asks for it by the `notice_id` in the push, through the LAN or the relay (one
    response, at most 300 KB). `X-Picture-Source` is `camera` or `model`. Read-only."""
    ctx: Context = request.app[CTX]
    pics = getattr(getattr(ctx, "notices", None), "pictures", None)
    got = await asyncio.to_thread(pics.get, request.match_info["notice_id"]) if pics is not None else None
    if got is None:
        return web.json_response({"reason": "There is no picture for this notification. It may be more than a week "
                                            "old, or the camera and the model picture were both unavailable.",
                                  "fix": "", "source": "none"}, status=404, headers={"X-Picture-Source": "none"})
    return web.Response(body=got[0], content_type="image/jpeg",
                        headers={"X-Picture-Source": got[1], "Cache-Control": "private, max-age=604800"})


def notice_picture_sources(ctx: Context) -> notice_pictures.Sources:
    """Where a notification's picture comes from: the recorder's newest saved frame, one camera snapshot, or the model
    render (`print_picture`'s order, never the camera and never a G-code layer preview). All reads; none raises past
    `notice_pictures.pick`, which treats any failure as "no picture"."""
    def job_ids(pid: str) -> list[str]:
        open_jobs = sorted(j for j, printer, _ in ctx.store.open_job_rows() if printer == pid)
        if open_jobs:
            return open_jobs
        newest = ctx.store.list_prints(pid)
        return [sg["job_id"] for sg in newest[0]["segments"]] if newest else []

    async def frame(pid: str) -> tuple[bytes, float] | None:
        def read() -> tuple[bytes, float] | None:
            path = ctx.store.last_frame_file(job_ids(pid), thumb=False)
            return (path.read_bytes(), path.stat().st_mtime) if path is not None else None
        return await asyncio.to_thread(read)

    async def snapshot(pid: str) -> bytes | None:
        p = await ctx.manager.printer(pid)
        cams = [c for c in ((p or {}).get("cameras") or []) if isinstance(c, dict) and not c.get("extra") and c.get("id")]
        if not cams or _camera_waiting(str(cams[0]["id"])) is not None:
            return None
        cid = str(cams[0]["id"])
        try:
            body = await asyncio.wait_for(ctx.cameras.snapshot(cid), 6.0)
        except Exception:
            _CAMERA_BACKOFF.failed(cid)
            raise
        _CAMERA_BACKOFF.worked(cid)
        return body

    async def model(pid: str) -> tuple[bytes, str] | None:
        open_jobs = [j for j, printer, _ in await asyncio.to_thread(ctx.store.open_job_rows) if printer == pid]
        found = await asyncio.to_thread(ctx.store.print_for_job, max(open_jobs)) if open_jobs else None
        if found is None:
            newest = await asyncio.to_thread(ctx.store.list_prints, pid)
            found = (pid, newest[0]) if newest else None
        if found is None:
            return None
        pic = await _resolve_print_picture(ctx, found[0], found[1], "large")
        return (pic.data, pic.source) if pic.data and not pic.pending else None

    return notice_pictures.Sources(frame=frame, snapshot=snapshot, model=model)


async def _notice_pictures_on_start(app: web.Application) -> None:
    """Give the notices their pictures (wave 3). Without this every push stays text only, as before."""
    ctx: Context = app[CTX]
    notices = getattr(ctx, "notices", None)
    if notices is None or getattr(notices, "pictures", None) is not None:
        return
    pics = notice_pictures.NoticePictures(paths.data_dir() / "notice_pictures", notice_picture_sources(ctx))
    notices.pictures = pics
    await asyncio.to_thread(pics.prune)


_MODEL_PAGES = model_pages.ModelPages()


def _model_pages(request: web.Request) -> model_pages.ModelPages:
    return request.app.get(MODEL_PAGES_KEY) or _MODEL_PAGES


async def model_page_get(request: web.Request) -> web.Response:
    """The open model page's state for `?key=` (model_pages.py). 404 when none is kept: the app starts at step 1."""
    key = request.query.get("key", "")
    try:
        doc = _model_pages(request).get(key)
    except model_pages.ModelPageError as e:
        return jerr(400, e.reason, e.fix)
    return web.json_response(doc) if doc else jerr(404, "Nothing kept for this model.")


async def model_page_put(request: web.Request) -> web.Response:
    try:
        body = await request.json()
    except ValueError:
        return jerr(400, "The request was not valid JSON.")
    if not isinstance(body, dict):
        return jerr(400, "The request must be an object.")
    try:
        return web.json_response(_model_pages(request).put(str(body.get("key") or ""), body.get("state")))
    except model_pages.ModelPageError as e:
        return jerr(422, e.reason, e.fix)


async def model_page_delete(request: web.Request) -> web.Response:
    try:
        gone = _model_pages(request).delete(request.query.get("key", ""))
    except model_pages.ModelPageError as e:
        return jerr(400, e.reason, e.fix)
    return web.json_response({"deleted": gone})


async def get_printer(request: web.Request) -> web.Response:
    p = await request.app[CTX].manager.printer(request.match_info["id"], surfaced=True)
    return web.json_response(p) if p else jerr(404, "No such printer.")


@not_tunnelled
async def stream_printer(request: web.Request) -> web.StreamResponse:
    mgr: Manager = request.app[CTX].manager
    pid = request.match_info["id"]
    if pid not in mgr.entries:
        return jerr(404, "No such printer.")
    resp = web.StreamResponse(headers={"Content-Type": "text/event-stream", "Cache-Control": "no-cache",
                                       "X-Accel-Buffering": "no"})
    await resp.prepare(request)
    last: dict[str, Any] = {}
    idle = 0
    try:
        while True:
            p = await mgr.printer(pid)
            if p is None:
                break
            delta = {k: v for k, v in p.items() if last.get(k) != v}
            if delta:
                delta["id"] = pid
                await resp.write(f"data: {json.dumps(delta)}\n\n".encode())
                # A THIRD ALERT-DELIVERY CHANNEL, and the subtlest of the three. This stream carries
                # `alerts` to a real client without ever touching `list_printers` or the relay's
                # push, so without this nothing a stream-only client was shown would ever be recorded
                # as shown -- and nothing would ever auto-retire for it. That fails SAFE (the alert
                # is kept, not lost) but it is the stale-alert bug surviving on a live route.
                #
                # Marked AFTER the write, so it records what actually went down the socket rather
                # than what we intended to send. `surfaced=` is not used on the `printer()` call
                # above on purpose: most iterations send no delta at all, and those show nobody
                # anything.
                if "alerts" in delta:
                    request.app[CTX].state.mark_alerts_surfaced(
                        pid, [str(a["id"]) for a in (p.get("alerts") or []) if a.get("id")])
                last, idle = p, 0
            else:
                idle += 1
                if idle >= 15:
                    await resp.write(b": keep-alive\n\n")
                    idle = 0
            await asyncio.sleep(1.0)   # contract: at most one update per second
    except (ConnectionResetError, asyncio.CancelledError):
        pass
    return resp


async def job_thumbnail(request: web.Request) -> web.Response:
    d = request.app[CTX].manager.get_driver(request.match_info["id"])
    if d is None:
        return jerr(404, "No such printer.")
    data = await d.job_thumbnail()
    return web.Response(body=data, content_type="image/png") if data else jerr(404, "No thumbnail.")


# ---- pairing ----------------------------------------------------------------------------------
async def discover_h(request: web.Request) -> web.Response:
    mgr: Manager = request.app[CTX].manager
    paired = []
    for pid, e in mgr.entries.items():
        c = mgr.creds.get(pid) or {}
        paired.append({"host": e["host"], "serial": c.get("serial")})
    return web.json_response(await discovery.discover(paired))


async def catalogue_h(request: web.Request) -> web.Response:
    return web.json_response(catalogue.wire_shape())


async def add_printer(request: web.Request) -> web.Response:
    try:
        body = await request.json()
    except ValueError:
        return jerr(400, "The request was not valid JSON.")
    try:
        p = await request.app[CTX].manager.add(body)
    except PairingError as e:
        return jerr(422, e.reason, e.fix)
    return web.json_response(p, status=201)


async def patch_printer(request: web.Request) -> web.Response:
    ctx: Context = request.app[CTX]
    pid = request.match_info["id"]
    try:
        body = await request.json()
    except ValueError:
        return jerr(400, "The request was not valid JSON.")
    if not isinstance(body, dict):
        return jerr(400, "The request body must be an object.")
    if not ctx.manager.patch(pid, body):
        return jerr(404, "No such printer.")
    if any(k in body for k in ("host", "camera_port", "credentials")):
        try:
            await ctx.manager.reconfigure(pid, body)
        except PairingError as e:
            return jerr(422, e.reason, e.fix)
    return web.json_response(await ctx.manager.printer(pid))


async def delete_printer(request: web.Request) -> web.Response:
    keep = request.query.get("keep_history", "true").lower() != "false"
    res = await request.app[CTX].manager.remove(request.match_info["id"], keep)
    return web.json_response(res) if res else jerr(404, "No such printer.")


# ---- commands -------------------------------------------------------------------------------------
async def post_command(request: web.Request) -> web.Response:
    ctx: Context = request.app[CTX]
    try:
        body = await request.json()
    except ValueError:
        return jerr(400, "The request was not valid JSON.")
    if not isinstance(body, dict):
        return jerr(400, "The request body must be an object.")
    r = await ctx.executor.execute(request.match_info["id"], body)
    return web.json_response(r.body, status=r.status)


# ---- parity read endpoints (docs/HUB-API-EXTENSIONS.md) -----------------------------------------------
def _read_error(e: Exception) -> web.Response:
    if isinstance(e, Unsupported):
        return jerr(404, e.reason, e.fix)          # "not available": the app greys that screen out
    if isinstance(e, BadArgs):
        return jerr(422, e.reason, e.fix)
    if isinstance(e, PrinterOffline):
        return jerr(502, e.reason, e.fix)
    return jerr(502, getattr(e, "reason", "The printer did not answer."), getattr(e, "fix", ""))


async def _with_driver(request: web.Request, call):
    """Run a read-only driver call for {id}: 404 unknown printer, 502 not connected, driver errors mapped."""
    ctx: Context = request.app[CTX]
    pid = request.match_info["id"]
    if pid not in ctx.manager.entries:
        return jerr(404, "No such printer.")
    drv = ctx.manager.get_driver(pid)
    if drv is None:
        return jerr(502, "The hub is not connected to this printer yet.", "Check the printer is on and on the network.")
    try:
        return await call(drv)
    except (DriverError, BadArgs) as e:
        return _read_error(e)


async def why_slow(request: web.Request) -> web.Response:
    """"Why is this print slow, and what can I actually change right now?" -- the tuning advisor.

    READ-ONLY. It queries the printer's cached status, reads its motion settings and ONE byte range of the file
    still to print, and returns a diagnosis plus a list of candidate changes. **It sends nothing to the
    printer.** Acting on a lever is a separate, explicit POST to /commands, which goes through the mid-print
    safety profiles as every other command does; the `needs_confirmation` flag on each lever below is this
    route telling the app what that check WILL say, not a decision taken here.

    WHO MAY CALL IT: the paired app, like every other /v1 route (`auth_mw`); it is not public.

    WHY THE ANSWER CARRIES THE ELIMINATIONS. "The print is slow" has five candidate causes and on the print
    this was built from four of them were wrong. The ruled-out list with its numbers is the deliverable, not a
    footnote -- a confident wrong answer here costs a customer a delivery.
    """
    ctx: Context = request.app[CTX]
    pid = request.match_info["id"]
    e = ctx.manager.entries.get(pid)
    if e is None:
        return jerr(404, "No such printer.")
    p = await ctx.manager.printer(pid)
    if p is None:
        return jerr(404, "No such printer.")

    drv = ctx.manager.get_driver(pid)
    motion: dict[str, Any] | None = None
    sample = None
    object_count: int | None = None
    slicer_s: float | None = None
    eta_bias: float | None = None
    unreadable: list[str] = []

    if drv is not None:
        try:
            motion = await drv.motion_limits()
        except (DriverError, BadArgs) as err:
            unreadable.append(f"its speed and acceleration settings ({err.reason})")
        # The part of the file STILL TO PRINT. Starting anywhere else answers the wrong question: a command in
        # the start-up block has already run and cannot overwrite a change made now.
        start = p.get("file_position")
        if isinstance(start, int) and start > 0:
            try:
                text = await drv.fetch_job_range(start, tune_scan.SAMPLE_BYTES)
                sample = tune_scan.scan_settings(text, from_byte=start, file_size=p.get("file_size"))
            except (DriverError, BadArgs) as err:
                unreadable.append(f"the file it is printing ({err.reason})")
        try:
            objs = await drv.print_objects()
            listed = (objs or {}).get("objects")
            if isinstance(listed, list):
                object_count = sum(not object_names.is_tower((o or {}).get("name")) for o in listed)
        except (DriverError, BadArgs):
            pass        # a printer without exclude_object simply loses the "print fewer parts" suggestion
        job_file = (p.get("job") or {}).get("file")
        if job_file:
            try:
                meta = await drv.file_metadata(str(job_file))
                est = (meta or {}).get("estimated_time_s")
                slicer_s = float(est) if isinstance(est, (int, float)) and not isinstance(est, bool) else None
            except (DriverError, BadArgs):
                pass
        # This printer's measured slicer bias, so a quoted slicer estimate can be corrected. Served from the
        # history read the ETA already caches, so it costs the printer nothing.
        try:
            eta_bias = await drv.eta_bias()
        except (DriverError, BadArgs):
            eta_bias = None

    history: list[dict[str, Any]] = []
    job = p.get("job") or {}
    if ctx.tune_history is not None and job:
        history = await asyncio.to_thread(ctx.tune_history.samples, pid, job_key_for(job))

    # NOTE on `slicer_remaining_s`: the best available instrument is the slicer's own LIVE remaining figure
    # (`M73 R`), at 0.27% median error against 1.92% for byte position. The hub does not capture it yet -- and
    # `job.remaining_s` is NOT it, that is the hub's own blended estimate and feeding it back here would be
    # circular. So it is left None and the advisor falls back to total-estimate-minus-elapsed, which it names
    # as the weaker source. Plumbing `M73 R` needs a driver read verified against a real printer.
    obs = tune.build_observation(p, motion=motion, sample=sample, history=history,
                                 object_count=object_count, slicer_estimate_s=slicer_s,
                                 slicer_remaining_s=None, eta_bias=eta_bias)
    answer = tune.diagnose(obs, now=time.time())

    # What the mid-print safety profiles WILL say about each suggested command. Asked here so the app can show
    # it, and never decided here: this route owns no safety policy.
    try:
        prof = safety.Profiles().for_printer(getattr(drv, "identity", None) or e)
        for lv in answer.levers:
            if lv.command:
                d = prof.check(None, [lv.command])
                # `card_always` too: a form can be ALLOWED mid-print and still require a card in every state
                # (the U1's own stop macro is one). Reading `allowed` alone reported "no confirmation needed"
                # for a command the executor will card regardless, which is the gate's answer misquoted in the
                # permissive direction.
                lv.needs_confirmation = (not d.allowed) or d.card_always
    except Exception:       # a missing or broken profile must not fail a read-only diagnosis
        log.exception("why-slow: could not consult the safety profiles for %s", pid)

    out = answer.to_dict()
    out["printer"] = {"id": pid, "name": p.get("name"), "state": p.get("state")}
    if unreadable:
        out["could_not_read"] = unreadable
    return web.json_response(out)


async def get_analytics(request: web.Request) -> web.Response:
    ctx: Context = request.app[CTX]
    e = ctx.manager.entries.get(request.match_info["id"])
    if e is None:
        return jerr(404, "No such printer.")
    out = await ctx.analytics.analytics(e) if ctx.analytics is not None else {"speed_graph": [], "eta_history": []}
    # ETA history PRECEDENCE: the daemon's series wins WHENEVER it has one; the hub's own samples are used only when the
    # daemon supplies none (no daemon at all, or one that cannot see this printer: the SV08). Reason: the daemon's series
    # is older and fuller (it predates this hub and survives hub restarts, and the U1 chart must not change under the
    # user), whereas the hub's is a customer's only source. The two are NEVER merged: a chart stitched from two different
    # estimators would misstate how the prediction really moved.
    if not out["eta_history"] and ctx.eta_history is not None:
        try:
            out["eta_history"] = await asyncio.to_thread(ctx.eta_history.series, e["id"])
        except sqlite3.Error as err:    # an unreadable history is an error, not "no history"
            return jerr(503, "The hub could not read its ETA history.", "Check the hub's disk and try again.",
                        detail=f"{type(err).__name__}: {err}")
    if not out["speed_graph"]:      # the daemon's graph wins when it has one (old app order); else the printer's own
        drv = ctx.manager.get_driver(e["id"])
        if drv is not None:
            try:
                out["speed_graph"] = await drv.speed_graph()
            except Exception:
                pass
    if not out["speed_graph"] and ctx.layer_profiles is not None:
        # LAST: the hub's own reading of its kept copy of the job file (layer_profile.py), so every printer has the
        # complexity and speed charts, not only an SV08 running the old daemon. Nothing while the file is still being read
        # (the first minute of a print the hub has not seen before): the charts appear on a later poll.
        try:
            out["speed_graph"] = await _kept_speed_graph(ctx, e["id"])
        except Exception:       # a chart must never fail the analytics answer
            log.exception("could not work out the layer chart for %s", e["id"])
    return web.json_response(out)


async def _kept_speed_graph(ctx: Context, pid: str) -> list[dict[str, Any]]:
    p = await ctx.manager.printer(pid)
    job = (p or {}).get("job") or {}
    if (p or {}).get("state") not in ("printing", "paused") or not job.get("file"):
        return []
    path = await asyncio.to_thread(_print_files(ctx).kept_path, pid, str(job["file"]), job.get("started_at"))
    prof = ctx.layer_profiles.get(path) if path else None
    return layer_profile.speed_graph(prof, int(job.get("layer") or 0))


async def get_objects(request: web.Request) -> web.Response:
    """The objects on the plate of the current print. Each carries `name` (what a skip sends back), `label` ("Dragon 3")
    and `number` (3, or null). A Bambu printer publishes no object list, so its map is read from the hub's own kept
    copy of the job (print_files.py), read-only; nothing is fetched by this route."""
    ctx: Context = request.app[CTX]

    async def call(d):
        if getattr(d, "OBJECTS_FROM_KEPT_FILE", False):
            path = None
            try:
                job = (await d.status()).get("job") or {}
                if job.get("file"):
                    path = await asyncio.to_thread(_print_files(ctx).kept_path, request.match_info["id"],
                                                   str(job["file"]), job.get("started_at"))
            except Exception:                            # noqa: BLE001 - no kept file is the driver's sentence to say
                log.exception("could not look up the kept file for the objects map")
            return web.json_response(await d.print_objects(job_file=path))
        return web.json_response(await d.print_objects())
    return await _with_driver(request, call)


async def get_bed_mesh(request: web.Request) -> web.Response:
    """The bed's measured flatness. `_with_driver` turns Unsupported into the hub's usual refusal, so a
    printer with no probe says so in a sentence rather than returning an empty mesh that would draw as
    a perfectly flat bed."""
    async def call(d):
        return web.json_response(await d.bed_mesh())
    return await _with_driver(request, call)


# ---- the printer page's extra panels (printer_panel.py). All GETs; every write is POST /commands. ----------------------
def _int_q(request: web.Request, key: str, default: int, lo: int, hi: int) -> int:
    try:
        return max(lo, min(hi, int(request.query.get(key, default))))
    except (TypeError, ValueError):
        return default


async def get_console(request: web.Request) -> web.Response:
    """The printer's own console log -- what anyone sent and what it printed back, temperature chatter removed. The app
    polls this while the console is open, which is how replies to commands sent from elsewhere (the touchscreen, a
    macro, Mainsail) show up as well."""
    count = _int_q(request, "count", 100, 1, 500)

    async def call(d):
        entries = await d.console_log(count)
        return web.json_response({"entries": entries, "count": len(entries)})
    return await _with_driver(request, call)


async def get_command_catalog(request: web.Request) -> web.Response:
    """Every command this printer answers to, for the console's autocomplete and the Macros section's buttons.

    `asks_first` is the app's cue to say "Run X?" before a macro button sends, in any state. It is false only for a
    command on `printer_panel.QUIET_COMMANDS` or one this printer's safety profile already passes mid-print. It does not
    replace the hub's own check: a command off the profile while printing still comes back as a card from /commands."""
    ctx: Context = request.app[CTX]

    async def call(d):
        raw = await d.command_catalog()
        profile = ctx.executor.profiles.for_printer(d.identity)
        verified = {str(e["match"]["cmd"]).upper() for e in profile.entries if e.get("verified")}
        cmds = printer_panel.command_catalog(raw.get("help"), raw.get("macros") or [], verified)
        names = {c["name"] for c in cmds}
        return web.json_response({"commands": cmds, "count": len(cmds),
                                  "z_offset_save": printer_panel.z_offset_save_command(names, raw.get("objects") or [])})
    return await _with_driver(request, call)


async def get_temp_history(request: web.Request) -> web.Response:
    seconds = _int_q(request, "seconds", 600, 10, 1200)

    async def call(d):
        return web.json_response(await d.temperature_history(seconds))
    return await _with_driver(request, call)


async def get_system(request: web.Request) -> web.Response:
    """Mainsail's System panel, read-only: firmware state and version, the host computer's load, temperature and memory,
    each control board, lifetime print totals, the input-shaper result, update status and power devices. A part the
    printer does not have is null, never a guess."""
    async def call(d):
        return web.json_response(await d.system_panel())
    return await _with_driver(request, call)


async def get_mesh_profiles(request: web.Request) -> web.Response:
    async def call(d):
        return web.json_response(await d.mesh_profiles())
    return await _with_driver(request, call)


async def get_endstops(request: web.Request) -> web.Response:
    """Read each endstop now. ONLY WHEN THE PRINTER IS NOT RUNNING A JOB: Klipper answers this by taking its G-code
    lock and querying the boards, which a running print should not be made to wait for. Refused in words, mid-print."""
    async def call(d):
        state = await d.current_state()
        if state in ("printing", "paused"):
            return jerr(409, f"The printer is {state}, so the endstops are not checked now.",
                        "Check them when the printer is idle. Nothing was sent.")
        return web.json_response({"endstops": await d.endstops(), "state": state})
    return await _with_driver(request, call)


async def get_bed_size(request: web.Request) -> web.Response:
    """How big this printer's build plate is, for the model viewer to draw it at true scale.

    Order of trust: what the printer itself reports (Klipper's travel limits) beats the catalogue's published
    figure, which beats nothing. NOTHING is never turned into a default: with no figure the answer is
    `known: false` and the app says so, because a plate of the wrong size makes a model look like it fits."""
    ctx: Context = request.app[CTX]
    pid = request.match_info["id"]
    e = ctx.manager.entries.get(pid)
    if e is None:
        return jerr(404, "No such printer.")
    drv = ctx.manager.get_driver(pid)
    if drv is not None:
        try:
            live = await drv.bed_size()
        except Exception:
            live = None
        if live:
            return web.json_response({"known": True, "width": live[0], "depth": live[1], "source": "printer"})
    spec = catalogue.bed_mm(e.get("family", ""), e.get("brand") or None, e.get("model") or None)
    if spec:
        return web.json_response({"known": True, "width": spec[0], "depth": spec[1], "source": "catalogue"})
    return web.json_response({"known": False, "width": None, "depth": None, "source": "unknown",
                              "reason": "This printer's bed size isn't recorded yet, so the plate can't be drawn to scale."})


def _annotate_printer_files(ctx: Context, pid: str, rows: list[Any], printing_now: str | None = None) -> None:
    """Add `verdict` to each file stored ON a printer: which of these near-identical files is the good one.

    What the hub can honestly say about a file here:
      * how it went last time, from the ledger, matched by the file's exact name on THIS printer (the ledger records
        `printer_file` as the printer names it, so this is identity and not the folder list's looser name match);
      * newer / older VERSION, from `vN` in the names and the printer's own upload dates;
      * everything the file itself says (printer, slice time, weight, height), but only when the PrinterPilot folder
        holds a file of the same name AND the same size, which is the file the hub uploaded. A printer file with no
        such twin gets no file facts, because reading them would mean fetching the file back and an unproven match
        would be a guess.
    Any failure leaves `verdict` unset on every row, so the list still comes back exactly as it did.
    """
    if not rows or not all(isinstance(r, dict) for r in rows):
        return
    entry = ctx.manager.entries.get(pid)
    items = []
    for r in rows:
        name = str(r.get("name") or str(r.get("path", "")).rsplit("/", 1)[-1])
        low = name.lower()
        kind = "gcode" if low.endswith((".gcode", ".gco", ".gc", ".gcode.3mf")) else low.rsplit(".", 1)[-1]
        items.append({"name": name, "path": str(r.get("path") or name), "kind": kind, "modified": r.get("modified")})
    try:
        twins = {i["name"]: i for i in _folder(ctx).files()["items"]}
    except Exception:                                    # noqa: BLE001 - no folder, no twins; the rest still works
        twins = {}
    facts: dict[str, Any] = {}
    for r, it in zip(rows, items):
        twin = twins.get(it["name"])
        if twin is not None and twin.get("size") == r.get("size"):
            facts[it["name"]] = file_facts.read_facts(twin["path"])
    wanted = {i["name"] for i in items}
    prints: dict[str, list[dict[str, Any]]] = {}
    for rec in last_printed.records_from_ledger(ctx.ledger):
        base = str(rec.get("file", "")).rsplit("/", 1)[-1]
        if rec.get("printer_id") == pid and base in wanted:
            prints.setdefault(base, []).append(rec)
    owned = list(ctx.manager.entries.values())
    verdicts = file_verdict.build_verdicts(items, facts, prints, owned, None, this_printer=entry, printing_now=printing_now)
    for r, it in zip(rows, items):
        r["verdict"] = verdicts.get(it["name"])


async def get_files(request: web.Request) -> web.Response:
    async def call(d):
        rows = await d.list_files()
        try:
            # The file on the printer right now, while it is printing or paused: its note says "Printing now".
            printing_now = None
            try:
                st = await d.status()
                if st.get("state") in ACTIVE_STATES:
                    printing_now = (st.get("job") or {}).get("file") or None
            except Exception:                            # noqa: BLE001 - no live state, no "printing now" note
                printing_now = None
            await asyncio.to_thread(_annotate_printer_files, request.app[CTX], request.match_info["id"], rows,
                                    printing_now)
        except Exception:                                # noqa: BLE001 - never lose the list for a note about it
            log.exception("could not work out which of the printer's files are the good ones")
        try:
            # `kept`: the hub's own copy of this printer file and the model it was made from (print_files.py), when the
            # hub has one. Read-only here: listing never starts a download.
            pf = _print_files(request.app[CTX])
            pid = request.match_info["id"]
            for r in rows:
                rec = pf.find(pid, str(r.get("path") or r.get("name") or ""))
                if rec is not None and rec.get("printer_size") in (None, r.get("size")):
                    r["kept"] = await asyncio.to_thread(pf.view, rec)
        except Exception:                                # noqa: BLE001
            log.exception("could not say which of the printer's files the hub keeps")
        return web.json_response(rows)
    return await _with_driver(request, call)


async def get_file_metadata(request: web.Request) -> web.Response:
    path = request.query.get("path", "")
    if not path:
        return jerr(422, "path is required.", "Pick a file from the list.")

    async def call(d):
        return web.json_response(await d.file_metadata(path))
    return await _with_driver(request, call)


async def get_file_tools(request: web.Request) -> web.Response:
    """Which colours a file needs and which head should print each -- BEFORE it is started.

    Read-only. `job.tools` only exists once a job is LOADED, which is after the customer has
    committed hours to a plate; this is the same question asked in time to answer it. The app reads
    `needs_mapping` and shows the head picker only when it is true, so a single-tool file and a
    one-head printer reach the start with no extra screen.
    """
    path = request.query.get("path", "")
    if not path:
        return jerr(422, "path is required.", "Pick a file from the list.")

    pid = request.match_info["id"]

    async def call(d):
        out = await d.file_tools(path)
        if out.get("mapping_kind") == "bambu_trays":      # a tray, not a head: the Klipper records below do not apply
            return web.json_response(out)
        # WHAT IS ALREADY KNOWN beats a fresh guess (prepared_maps.py): the head the user chose for this file in Make (recorded when
        # the queue sent it here), then colours he said are in heads the printer cannot describe. Reading either can fail without
        # costing the answer: the driver's own suggestion stands.
        try:
            size = next((f.get("size") for f in await d.list_files() if f.get("path") == path), None)
            prior = await asyncio.to_thread(PreparedMaps().on_printer, pid, path, size)
            told = {h: v["colour"] for h, v in (await asyncio.to_thread(SlotMemory().slots, pid)).items()}
            out = prepared_maps.apply_known(out, prior=prior, told=told)
        except Exception:                                    # noqa: BLE001
            log.exception("could not apply the recorded colour answer to %s", path)
        return web.json_response(out)
    return await _with_driver(request, call)


# ---- the printer's own configuration: READ-ONLY (printer_source.py, redact.py) ------------------------------------------
# Everything these return has been through the secret filter inside the driver. No route here writes, uploads or sends
# G-code: they are GETs that call read-only driver methods.
def _truthy(v: Any) -> bool:
    return str(v or "").lower() in ("1", "true", "yes")


async def get_config_files(request: web.Request) -> web.Response:
    """Which config files the printer keeps, and which of them can be read here."""
    async def call(d):
        files = await d.config_files()
        return web.json_response({"files": files, "count": len(files)})
    return await _with_driver(request, call)


async def get_config_file(request: web.Request) -> web.Response:
    """One config file. A value is hidden only when its option is NAMED like a credential (password, api_key, token, secret...);
    `hidden` lists those options by name and `note` says so in a sentence. `?include_secrets=1` shows them: it is their printer."""
    path = request.query.get("path", "")
    if not path:
        return jerr(422, "path is required.", "Pick a file from the list.")
    reveal = _truthy(request.query.get("include_secrets"))

    async def call(d):
        return web.json_response(await d.read_config_file(path, reveal))
    return await _with_driver(request, call)


async def get_config_macros(request: web.Request) -> web.Response:
    """Every macro on the printer with its full body (secrets removed). A printer with none says so in a sentence."""
    reveal = _truthy(request.query.get("include_secrets"))

    async def call(d):
        return web.json_response(await d.macros(reveal))
    return await _with_driver(request, call)


# ---- a maker's open-source firmware: only on the customer's say-so (vendor_source.py) -------------------------------------
def _vendor(request: web.Request) -> SourceStore:
    ctx: Context = request.app[CTX]
    if ctx.vendor is None:
        ctx.vendor = SourceStore()
    return ctx.vendor


def _source_repo(request: web.Request, repo_id: Any):
    """The repository, only if it is one that bears on THIS printer. Anything else is refused: the customer allowed the
    firmware of their own printer, not arbitrary downloads."""
    ctx: Context = request.app[CTX]
    e = ctx.manager.entries.get(request.match_info["id"])
    if e is None:
        return None, jerr(404, "No such printer.")
    allowed = vendor_repos_for(e)
    repo = next((r for r in allowed if r.id == repo_id), None)
    if repo is None:
        return None, jerr(422, "That repository is not one of this printer's.",
                          "Pick one from the list for this printer." if allowed else
                          "There is no open-source firmware PrinterPilot knows of for this printer.")
    return repo, None


async def get_source(request: web.Request) -> web.Response:
    """Which open-source repositories bear on this printer and which files are already downloaded. Downloads NOTHING."""
    ctx: Context = request.app[CTX]
    e = ctx.manager.entries.get(request.match_info["id"])
    if e is None:
        return jerr(404, "No such printer.")
    repos = vendor_repos_for(e)
    return web.json_response({"repos": [r.to_dict() for r in repos], "downloaded": _vendor(request).cached_files(repos),
                              "note": "Nothing is downloaded until you ask for a file." if repos else
                                      "There is no open-source firmware PrinterPilot knows of for this printer."})


async def get_source_file(request: web.Request) -> web.Response:
    """A file that is ALREADY downloaded. Never downloads: a missing one is a 404 that says how to ask for it."""
    repo, err = _source_repo(request, request.query.get("repo"))
    if err is not None:
        return err
    try:
        got = _vendor(request).read_cached(repo, request.query.get("path", ""), request.query.get("ref") or None)
    except SourceError as e:
        return jerr(e.status, e.reason, e.fix)
    if got is None:
        return jerr(404, "That file has not been downloaded.", "Ask for it to be downloaded (POST /source/fetch).")
    return web.json_response(got)


async def post_source_fetch(request: web.Request) -> web.Response:
    """The customer has allowed it: download THIS ONE file from the named repository, pinned to a revision, and keep it."""
    body, err = await _json_body(request)
    if err is not None:
        return err
    repo, err = _source_repo(request, body.get("repo"))
    if err is not None:
        return err
    try:
        return web.json_response(await _vendor(request).fetch(repo, body.get("path"), body.get("ref")))
    except SourceError as e:
        return jerr(e.status, e.reason, e.fix)


async def get_file_thumbnail(request: web.Request) -> web.Response:
    path = request.query.get("path", "")
    if not path:
        return jerr(422, "path is required.", "Pick a file from the list.")

    ctx: Context = request.app[CTX]
    pid = request.match_info["id"]
    prefer = thumbnails.PREFER_LARGE if request.query.get("size") == "large" else thumbnails.PREFER_SMALL

    async def call(d):
        data = await d.file_thumbnail(path)
        if data:
            return web.Response(body=data, content_type="image/png", headers={"X-Picture-Source": "printer"})
        # RENDER FIRST, for a file with no picture inside it (none of a Snapmaker U1 files has one): the hub's own copy of this
        # printer file (print_files.py) -- its model's picture or the hub's drawing of its toolpaths, cached per file. While
        # the copy or the drawing is under way the answer is 202, which the apps ask again after.
        found = await _kept_file_picture(ctx, pid, path, prefer)
        if found is not None and found.status == 200:
            return found
        # THE FILE PRINTING NOW HAS THE PRINT'S PICTURE. A Bambu file sent straight to the printer has no kept copy
        # until the print ends (the whole file is never copied mid-print), but the recorder reads the plate picture
        # from the job's front while it prints. Without this the printer's file list showed a blank tile for the very
        # file on the bed, while the hub held its picture.
        job = await _current_job_picture(ctx, pid, path, print_picture.safe_size(request.query.get("size")))
        if job is not None:
            return job
        return found if found is not None else jerr(404, "No thumbnail.")
    return await _with_driver(request, call)


async def _current_job_picture(ctx: Context, pid: str, path: str, size: str) -> web.Response | None:
    """The open print's picture when ``path`` is (any spelling of) the file this printer is printing now, else None.
    Only a real picture is returned: a 202 or 404 from the print leaves the file's own answer standing."""
    open_jobs = [j for j, printer, _ in await asyncio.to_thread(ctx.store.open_job_rows) if printer == pid]
    if not open_jobs:
        return None
    found = await asyncio.to_thread(ctx.store.print_for_job, max(open_jobs))
    if found is None or print_files_mod.name_key(found[1].get("file") or "") != print_files_mod.name_key(path):
        return None
    resp = await _serve_print(ctx, found[0], found[1], size)
    return resp if resp.status == 200 else None


async def _kept_file_picture(ctx: Context, pid: str, path: str, prefer: str) -> web.Response | None:
    """A picture of a printer's file from the hub's kept copy of it, a 202 while that is coming, or None."""
    pf = _print_files(ctx)
    rec = await asyncio.to_thread(pf.find, pid, path)
    if rec is None:
        if not pf._can_fetch(pid):
            return None
        rec = await asyncio.to_thread(pf.want, pid, path)
    view = await asyncio.to_thread(pf.view, rec)
    g = view["gcode"]
    if g.get("path"):
        kept = Path(g["path"])
        got = await asyncio.to_thread(print_picture.local_picture, kept, prefer, drawn=_previews(ctx).cached,
                                      project=gcode_preview.from_source)
        if not got or got[1] == "project":
            plate, plate_coming = await _plate_picture(ctx, view)          # every copy in its place (plate_layout.py)
            if plate:
                got = (plate, "drawn")
            elif plate_coming:
                return jerr(202, "The hub is drawing a picture of every copy on the plate.", "Ask again in a little while.")
        if not got and view.get("source"):
            data = await asyncio.to_thread(thumbnails.extract, Path(view["source"]["path"]), prefer)
            got = (data, "project") if data else None
        if not got:       # `local_picture` reads a drawing only for a model file; this one is the G-code itself
            data = await asyncio.to_thread(_previews(ctx).cached, kept)
            got = (data, "drawn") if data else None
        if got:
            return web.Response(body=got[0], content_type=thumbnails.content_type(got[0]),
                                headers={"Cache-Control": "private, max-age=3600", "X-Picture-Source": got[1]})
        if kept.suffix.lower() in file_facts.GCODE_SUFFIXES and _previews(ctx).ensure(kept) in ("rendering", "waiting"):
            return jerr(202, "The hub is drawing a picture of this model from its file.", "Ask again in a little while.")
        return None
    if g["state"] in print_files_mod.COMING:
        return jerr(202, g.get("sentence") or "Getting this file from the printer.", "Ask again in a little while.")
    return None


def _recording_jobs(store: RecordingStore, pid: str, limit: int) -> list[dict[str, Any]]:
    """Fallback history from the hub's own recorder, for printers that keep none (Bambu LAN)."""
    out = []
    for r in store.list_recordings(pid):
        status = {"complete": "completed", "cancelled": "cancelled", "error": "error"}.get(r["outcome"] or "")
        if not status or not r["ended_at"]:
            continue
        try:
            dur = round((datetime.fromisoformat(r["ended_at"].replace("Z", "+00:00"))
                         - datetime.fromisoformat(r["started_at"].replace("Z", "+00:00"))).total_seconds())
        except ValueError:
            dur = 0
        out.append({"job_id": r["job_id"], "file": r["file"], "status": status, "started_at": r["started_at"],
                    "ended_at": r["ended_at"], "duration_s": dur})
    return out[:limit]


async def get_jobs(request: web.Request) -> web.Response:
    ctx: Context = request.app[CTX]
    pid = request.match_info["id"]
    if pid not in ctx.manager.entries:
        return jerr(404, "No such printer.")
    drv = ctx.manager.get_driver(pid)
    if drv is not None:
        try:
            return web.json_response(await drv.job_history(20))
        except Unsupported:
            pass
        except (DriverError, BadArgs) as e:
            return _read_error(e)
    return web.json_response(_recording_jobs(ctx.store, pid, 20))


async def clear_alerts(request: web.Request) -> web.Response:
    ctx: Context = request.app[CTX]
    pid = request.match_info["id"]
    if pid not in ctx.manager.entries:
        return jerr(404, "No such printer.")
    # The job goes in so the suppression is scoped to the print he cleared it during: clearing a
    # fault in one print must not silence the same fault in the next (`alert_state.row_key`). Both
    # come from ONE driver read, which is why this is `live_raw` and not `printer`.
    # `?scope=live|resolved|all` says which Clear button this was; see `HubState.clear_alerts`. Absent
    # means `all`, so a build that predates it behaves as it always did. A value we do not know is
    # refused rather than guessed at: guessing wrong in the wide direction deletes a record.
    scope = request.query.get("scope", "all")
    if scope not in CLEAR_SCOPES:
        return jerr(400, f"Unknown scope {scope!r}.", "Use scope=live, scope=resolved or scope=all.")
    raw = {} if scope == "resolved" else await ctx.manager.live_raw(pid)   # a resolved-only clear asks the printer nothing
    # `?id=`: one action card's Dismiss / It's fine clears THAT alert only, not the printer's others.
    only = request.query.get("id") or None
    n = ctx.state.clear_alerts(pid, raw.get("alerts") or [], job=raw.get("job"), scope=scope, only_id=only,
                               carries_notice=pid == ctx.manager.notice_carrier())
    return web.json_response({"cleared": n})


async def plate_cleared(request: web.Request) -> web.Response:
    """`POST /v1/printers/{id}/plate_cleared`: the user has taken the part off, so the plate is clear (plate.py). HUB BOOKKEEPING ONLY:
    nothing is sent to the printer, so it works while the printer is off, busy or unreachable. It is what lets the queue offer the
    next job and the app stop saying "done, take it off". Answers the new `plate` object."""
    ctx: Context = request.app[CTX]
    pid = request.match_info["id"]
    if pid not in ctx.manager.entries:
        return jerr(404, "No such printer.")
    plates = getattr(ctx.manager, "plates", None)
    if plates is None:
        return jerr(503, "The hub is not keeping track of the plate.", "Update PrinterPilot on the Mac.")
    return web.json_response({"plate": plates.cleared(pid)})


async def retry_controls(request: web.Request) -> web.Response:
    """"Try the controls again". A Bambu that refused one of our unsigned commands has its non-safety controls withheld
    for a while (`BambuDriver.forget_signed_refusal`); this forgets that now, so they come back and the next refusal,
    if any, is learned again. Sends nothing to the printer. `{forgotten, capabilities}`; a printer whose driver has
    no such memory answers `forgotten: false`."""
    ctx: Context = request.app[CTX]
    pid = request.match_info["id"]
    if pid not in ctx.manager.entries:
        return jerr(404, "No such printer.")
    drv = ctx.manager.get_driver(pid)
    forget = getattr(drv, "forget_signed_refusal", None)
    forgotten = bool(forget()) if callable(forget) else False
    caps = list(getattr(drv, "capabilities", None) or []) if drv is not None else []
    return web.json_response({"forgotten": forgotten, "capabilities": caps})


async def restore_alert(request: web.Request) -> web.Response:
    """Undo a card's Dismiss / It's fine (`HubState.restore_alert`). Shows it again only if the printer still reports it."""
    ctx: Context = request.app[CTX]
    pid = request.match_info["id"]
    if pid not in ctx.manager.entries:
        return jerr(404, "No such printer.")
    return web.json_response({"restored": ctx.state.restore_alert(pid, request.match_info["alert"])})


async def put_notification_prefs(request: web.Request) -> web.Response:
    ctx: Context = request.app[CTX]
    try:
        body = await request.json()
    except ValueError:
        return jerr(400, "The request was not valid JSON.")
    try:
        return web.json_response(ctx.state.set_prefs(body))
    except PrefsError as e:
        return jerr(422, str(e), "Check the notification settings and try again.")


def _prefs_view(prefs: dict[str, Any]) -> dict[str, Any]:
    """The stored prefs plus `ai_check_on`, derived (printer id -> bool) for every printer with a stored value.
    A printer with no stored value is not listed and is ON."""
    return {**prefs, "ai_check_on": {k: v != 0 for k, v in prefs["ai_check_interval_s"].items()}}


async def get_notification_prefs(request: web.Request) -> web.Response:
    return web.json_response(_prefs_view(request.app[CTX].state.prefs()))


async def put_ai_check(request: web.Request) -> web.Response:
    """Set ONE printer's AI failure check. Body `{seconds: int}` (0 = off; old phones) or `{on: bool}` (stored as
    300 or 0). Nothing else in the prefs is touched."""
    ctx: Context = request.app[CTX]
    pid = request.match_info["printer_id"]
    try:
        body = await request.json()
    except ValueError:
        return jerr(400, "The request was not valid JSON.")
    if not isinstance(body, dict):
        return jerr(422, "The body must be an object with seconds or on.", "Send {\"on\": true} or {\"seconds\": 300}.")
    if await ctx.manager.printer(pid) is None:
        return jerr(404, "No such printer.", "Check the printer id and try again.")
    if "on" in body:
        if not isinstance(body["on"], bool):
            return jerr(422, "on must be true or false.", "Send {\"on\": true} or {\"on\": false}.")
        seconds: Any = 300 if body["on"] else 0
    elif "seconds" in body:
        seconds = body["seconds"]
    else:
        return jerr(422, "The body must carry seconds or on.", "Send {\"on\": true} or {\"seconds\": 300}.")
    try:
        return web.json_response(_prefs_view(ctx.state.set_ai_check(pid, seconds)))
    except PrefsError as e:
        return jerr(422, str(e), "Use 0 for off, or 10 to 86400 seconds.")


async def register_device(request: web.Request) -> web.Response:
    ctx: Context = request.app[CTX]
    try:
        body = await request.json()
    except ValueError:
        return jerr(400, "The request was not valid JSON.")
    token = body.get("device_token") if isinstance(body, dict) else None
    bundle = body.get("bundle_id") if isinstance(body, dict) else None
    if not isinstance(token, str) or not 8 <= len(token) <= 400 or not token.isalnum():
        return jerr(422, "device_token must be the phone's push token.", "Allow notifications and try again.")
    if not isinstance(bundle, str) or not 1 <= len(bundle) <= 200:
        return jerr(422, "bundle_id is required.", "")
    env = body.get("apns_environment") if isinstance(body, dict) else None
    if env is not None and env not in ("production", "sandbox"):
        return jerr(422, "apns_environment must be 'production' or 'sandbox'.", "Update PrinterPilot on the phone.")
    return web.json_response({"ok": True, "devices": ctx.state.register_device(token, bundle, env)})


async def register_live_activity(request: web.Request) -> web.Response:
    """`POST /v1/live-activity-token` -- the phone hands over the push token for the Live Activity
    watching one printer's print.

    A DIFFERENT TOKEN FROM THE DEVICE TOKEN. ActivityKit mints it when the activity starts and it
    dies when the activity ends, so it is keyed on the printer and replaced by the next print. It
    is what makes the lock-screen card update with the app closed, which it could not do before.
    """
    ctx: Context = request.app[CTX]
    try:
        body = await request.json()
    except ValueError:
        return jerr(400, "The request was not valid JSON.")
    if not isinstance(body, dict):
        return jerr(400, "The body must be an object.")
    token = body.get("token")
    printer_id = body.get("printer_id")
    # Same shape check as a device token: ActivityKit's push tokens are hex strings.
    if not isinstance(token, str) or not 8 <= len(token) <= 400 or not token.isalnum():
        return jerr(422, "token must be the Live Activity's push token.", "")
    if not isinstance(printer_id, str) or not 1 <= len(printer_id) <= 200:
        return jerr(422, "printer_id is required.", "")
    # THE FLEET ACTIVITY IS NOT A PRINTER AND MUST NOT BE REFUSED AS ONE. The app's Live Activity
    # now carries every running print in a single activity, whose token therefore belongs to no one
    # printer; `HubState.FLEET_ACTIVITY_ID` is reserved for it on both sides. Without this branch the
    # handover 404s and the hub has nowhere to push the tile -- which looks like nothing at all going
    # wrong, right up until the app is closed and the lock screen quietly stops updating.
    if printer_id != HubState.FLEET_ACTIVITY_ID and ctx.manager.entries.get(printer_id) is None:
        return jerr(404, "No printer with that id.", "")
    # ActivityKit's own id for the card, sent so a token REISSUED mid-card keeps the card's age
    # (`HubState.register_activity`). Optional: an older app omits it and gets the old behaviour.
    activity_id = body.get("activity_id")
    if not isinstance(activity_id, str) or not 1 <= len(activity_id) <= 200:
        activity_id = None
    return web.json_response({"ok": True,
                              "activities": ctx.state.register_activity(printer_id, token,
                                                                        activity_id=activity_id)})


async def register_live_activity_start_token(request: web.Request) -> web.Response:
    """`POST /v1/live-activity-start-token` `{token, device?, apns_environment?}` -- the phone hands over
    ActivityKit's PUSH-TO-START token, which lets the hub start a lock-screen card for a new print with the app
    closed (`PrintNotices.start_card`). One per phone; a reissued token replaces the old one."""
    ctx: Context = request.app[CTX]
    try:
        body = await request.json()
    except ValueError:
        return jerr(400, "The request was not valid JSON.")
    if not isinstance(body, dict):
        return jerr(400, "The body must be an object.")
    token = body.get("token")
    if not isinstance(token, str) or not 8 <= len(token) <= 400 or not token.isalnum():
        return jerr(422, "token must be the Live Activity push-to-start token.", "")
    device = body.get("device")
    if not isinstance(device, str) or not 1 <= len(device) <= 200:
        device = None
    env = body.get("apns_environment")
    env = env if env in ("production", "sandbox") else None
    # An app that confirms its channel card says so; only then may the hub restart a card that never reported
    # in (`PrintNotices` `CHANNEL_CARD_CONFIRM_S`).
    reports = body.get("reports_channel_cards") is True
    return web.json_response({"ok": True,
                              "start_tokens": ctx.state.register_start_token(token, device=device,
                                                                             apns_environment=env,
                                                                             reports_channel_cards=reports)})


def _la_env(body: dict) -> str:
    env = body.get("apns_environment")
    return env if env in ("production", "sandbox") else "production"


async def live_activity_channel(request: web.Request) -> web.Response:
    """`POST /v1/live-activity-channel` `{apns_environment?}` -> `{channel_id}` (null when broadcast channels are
    not available). The channel a lock-screen card the APP starts should listen on, so the hub can update it with
    the app closed and no token handed over. POST because it opens a channel at Apple if there is none yet."""
    ctx: Context = request.app[CTX]
    try:
        body = await request.json()
    except ValueError:
        body = {}
    if not isinstance(body, dict):
        return jerr(400, "The body must be an object.")
    notices = getattr(ctx, "notices", None)
    get = getattr(notices, "channel_for_app", None)
    channel = await get(_la_env(body)) if callable(get) else None
    return web.json_response({"ok": True, "channel_id": channel})


async def live_activity_channel_card(request: web.Request) -> web.Response:
    """`POST /v1/live-activity-channel-card` `{channel_id, apns_environment?, started_at?}` -- the app says a card
    is listening on this channel (it adopted the hub's, or started its own; `started_at` is epoch seconds for one it
    started). `ok: false` means the channel is no longer current: that card belongs to a cycle the hub has ended."""
    ctx: Context = request.app[CTX]
    try:
        body = await request.json()
    except ValueError:
        return jerr(400, "The request was not valid JSON.")
    if not isinstance(body, dict):
        return jerr(400, "The body must be an object.")
    channel = body.get("channel_id")
    if not isinstance(channel, str) or not 4 <= len(channel) <= 400:
        return jerr(422, "channel_id is required.", "")
    started = body.get("started_at")
    started = float(started) if isinstance(started, (int, float)) and not isinstance(started, bool) else None
    return web.json_response({"ok": ctx.state.report_channel_card(_la_env(body), channel, started_ts=started)})


# ---- recordings and cameras --------------------------------------------------------------------------
async def list_recordings(request: web.Request) -> web.Response:
    ctx: Context = request.app[CTX]
    pid = request.match_info["id"]
    if pid not in ctx.manager.entries:
        return jerr(404, "No such printer.")
    return web.json_response(ctx.store.list_recordings(pid))


async def list_prints(request: web.Request) -> web.Response:
    ctx: Context = request.app[CTX]
    pid = request.match_info["id"]
    if pid not in ctx.manager.entries:
        return jerr(404, "No such printer.")
    rows = ctx.store.list_prints(pid)
    # The pause count comes from the LEDGER, as the job detail's does, so the list and the detail cannot disagree.
    # A ledger that is down leaves the rows as they were (no pause fields), which clients read as "no hub count".
    if ctx.ledger is not None:
        try:
            # eta="none": only the pause fields are read, and the full ETA history made this list take 0.7 s.
            pause_join.attach_pauses(rows, ctx.ledger.attempts(pid, 500, eta="none"), time.time())
        except LedgerError:
            pass
    # EVERY PRINT'S FILES (print_files.py): the G-code that printed and the model it came from, whoever sent it. Asking
    # starts the copy when the hub has none and the printer can supply it, so a print is never "not available" while
    # the hub can still get it. A failure here leaves the rows as they were: the list is never lost over a note on it.
    try:
        pf = _print_files(ctx)
        await asyncio.to_thread(lambda: [r.__setitem__("files", pf.for_print(pid, r.get("file") or "", r.get("started_at"),
                                                                                      hurry=False))
                                         for r in rows])
    except Exception:                                    # noqa: BLE001
        log.exception("could not say which of this printer's prints have their files")
    return web.json_response(rows)


async def rec_index(request: web.Request) -> web.Response:
    ctx: Context = request.app[CTX]
    jid = request.match_info["job_id"]
    if not ctx.store.job_exists(jid):
        return jerr(404, "No such recording.")
    try:
        cap = request.query.get("max")
        lim = request.query.get("limit")
        return web.json_response(ctx.store.index(jid, request.query.get("from"), request.query.get("to"),
                                                 int(cap) if cap else None, int(lim) if lim else None))
    except ValueError:
        return jerr(400, "from/to must be ISO-8601 times, and max and limit whole numbers.")


async def _frame(request: web.Request, thumb: bool) -> web.Response:
    ctx: Context = request.app[CTX]
    try:
        # A frame of a compacted print is decoded from its video (~30 ms), so this runs off the event loop.
        data = await asyncio.to_thread(ctx.store.frame_bytes, request.match_info["job_id"], request.match_info["at"], thumb)
    except ValueError:
        return jerr(400, "Bad time.")
    if data is None:
        return jerr(404, "No frame near that time.")
    return web.Response(body=data, content_type="image/jpeg")


async def rec_frame(request: web.Request) -> web.Response:
    return await _frame(request, False)


async def rec_thumb(request: web.Request) -> web.Response:
    return await _frame(request, True)


#: Cameras that could not be reached, remembered so a caller that retries in a loop costs the hub nothing (camera_backoff.py).
_CAMERA_BACKOFF = camera_backoff.CameraBackoff()


def _camera_down(request: web.Request, cid: str, reason: str, fix: str) -> web.Response:
    """503 with `Retry-After`: the camera is not answering, and when to ask again. Answered at once, without touching the printer."""
    wait = _CAMERA_BACKOFF.failed(cid)
    resp = jerr(503, reason, fix, retry_after_s=wait)
    resp.headers["Retry-After"] = str(wait)
    return resp


def _camera_waiting(cid: str) -> web.Response | None:
    left = _CAMERA_BACKOFF.retry_in(cid)
    if left is None:
        return None
    resp = jerr(503, "The camera is not answering right now.", "The printer's camera is not responding. Try again shortly.",
                retry_after_s=left)
    resp.headers["Retry-After"] = str(left)
    return resp


async def cam_snapshot(request: web.Request) -> web.Response:
    ctx: Context = request.app[CTX]
    cid = request.match_info["camera_id"]
    if ctx.manager.driver_for_camera(cid) is None:
        return jerr(404, "No such camera.")
    if (waiting := _camera_waiting(cid)) is not None:
        return waiting
    try:
        body = await ctx.cameras.snapshot(cid)
    except Exception as e:
        return _camera_down(request, cid, getattr(e, "reason", "Camera unavailable."),
                            getattr(e, "fix", "") or "The printer's camera is not responding.")
    _CAMERA_BACKOFF.worked(cid)
    return web.Response(body=body, content_type="image/jpeg")


async def cam_saved(request: web.Request) -> web.Response:
    """The newest picture this Mac already HOLDS of a camera, and when it was taken. It never asks the camera, so it answers
    when the camera does not. -> {"at": ISO time, "data_b64": JPEG}. The time is part of the answer so an app can never show it as live.

    Two places, whichever is newer: the last picture any viewer or the recorder got since the hub started, and (for a
    printer's own first camera, the one the recorder films) the newest frame saved on disk, which survives a restart."""
    ctx: Context = request.app[CTX]
    cid = request.match_info["camera_id"]
    drv = ctx.manager.driver_for_camera(cid)
    if drv is None:
        return jerr(404, "No such camera.")
    held = ctx.cameras.last_picture(cid)
    pid = str(drv.identity.get("id"))
    if ctx.manager.first_own_camera(pid) == cid:

        def saved() -> tuple[bytes, float] | None:
            jobs = sorted(j for j, printer, _ in ctx.store.open_job_rows() if printer == pid)
            if not jobs:
                newest = ctx.store.list_prints(pid)
                jobs = [sg["job_id"] for sg in newest[0]["segments"]] if newest else []
            path = ctx.store.last_frame_file(jobs, thumb=False)
            if path is None or (held is not None and path.stat().st_mtime <= held[1]):
                return None
            return path.read_bytes(), path.stat().st_mtime
        try:
            held = await asyncio.to_thread(saved) or held
        except OSError as e:                    # cleared to make room between finding and reading it
            log.info("saved picture for %s could not be read: %s", cid, e)
    if held is None:
        return jerr(404, "There is no saved picture from this camera yet.")
    return web.json_response({"at": datetime.fromtimestamp(held[1], timezone.utc).isoformat(timespec="seconds"),
                              "data_b64": base64.b64encode(held[0]).decode()})


@not_tunnelled
async def cam_live(request: web.Request) -> web.StreamResponse:
    ctx: Context = request.app[CTX]
    cid = request.match_info["camera_id"]
    if ctx.manager.driver_for_camera(cid) is None:
        return jerr(404, "No such camera.")
    if (waiting := _camera_waiting(cid)) is not None:
        return waiting           # a camera that just failed is not tried again for a few seconds, and the caller is told how long
    gen = ctx.cameras.subscribe(cid)
    resp: web.StreamResponse | None = None
    try:
        # A FIRST PICTURE, FAST (cameras "permanently blank"). Opening a cold camera's live stream takes seconds -- a
        # fresh RTSP / mjpg-streamer connect, slower still under print load -- and a phone shown nothing for that long
        # gives up before the first frame is ever written. That is exactly what the hub log showed: live requests
        # preparing a 200 and then writing ZERO bytes, and the U1 timing out at
        # 503. The snapshot route already returns a picture AT ONCE (it serves the warm frame or grabs one, and on
        # the U1 it wakes the monitor), so it supplies frame one; the live stream then takes over for the rest. A
        # camera that cannot even produce a snapshot falls back to waiting on the stream, exactly as before.
        first: bytes | None = None
        try:
            first = await asyncio.wait_for(ctx.cameras.snapshot(cid), 8)
        except Exception:                       # noqa: BLE001 -- a still that will not come is not fatal; try the stream
            first = None
        if first is None:
            try:
                first = await asyncio.wait_for(gen.__anext__(), 12)
            except (asyncio.TimeoutError, StopAsyncIteration):
                return _camera_down(request, cid, "The camera is not sending pictures.", "The printer's camera service may be off.")
        _CAMERA_BACKOFF.worked(cid)
        resp = web.StreamResponse(headers={
            "Content-Type": f"multipart/x-mixed-replace; boundary={BOUNDARY}", "Cache-Control": "no-cache"})
        await resp.prepare(request)
        frame: bytes | None = first
        while frame is not None:
            await resp.write(f"--{BOUNDARY}\r\nContent-Type: image/jpeg\r\nContent-Length: {len(frame)}\r\n\r\n".encode()
                             + frame + b"\r\n")
            frame = await gen.__anext__()
    except (ConnectionResetError, asyncio.CancelledError, StopAsyncIteration):
        pass
    finally:
        await gen.aclose()
    return resp if resp is not None else web.Response(status=499)


# ---- LLM providers (a key is never echoed; and the best route needs no key at all) -----------------------
async def llm_list(request: web.Request) -> web.Response:
    """What AI is set up -- and, if none is, whether this Mac can set one up by itself.

    The auto-setup runs HERE rather than only at start-up, because the thing it depends on is outside the
    hub: the customer can install Claude Code, or sign in, long after the hub last started. Asking each
    time the screen is opened means it starts working the moment they do that, instead of at the next
    restart. It is a no-op once anything is configured, and the probe behind it is cached.
    """
    llm = request.app[CTX].llm
    await autodetect.ensure_default(llm)
    out = llm.list()
    # Reported whether or not anything was configured, so the settings screen can say WHY there is no
    # Claude -- "not installed" and "installed but not signed in" need different words and only one of
    # them is worth the customer's time.
    #
    # BUT ONLY WHEN IT COULD MATTER. A review pointed out that asking unconditionally spawns `claude`
    # every five minutes on the Mac of someone using Gemini, to answer a question their screen has no
    # use for. If the subscription route is already set up, or something else is and the route is not
    # offered, the answer changes nothing.
    sub = llm.entry(autodetect.PROVIDER_ID)
    if sub is None:
        # NON-BLOCKING. Awaiting the probe here made opening the AI screen take 12 seconds on the
        # live hub, because it spawns `claude` and waits. The screen now renders immediately and the
        # answer arrives on the next refresh.
        out["claude_on_this_mac"] = (await autodetect.probe_nonblocking()).to_dict()
    return web.json_response(out)


async def llm_put(request: web.Request) -> web.Response:
    llm = request.app[CTX].llm
    try:
        body = await request.json()
    except ValueError:
        return jerr(400, "The request was not valid JSON.")
    if not isinstance(body, dict):
        return jerr(400, "The request body must be an object.")
    try:
        return web.json_response(llm.put(request.match_info["id"], body))
    except LLMError as e:
        return jerr(422, e.reason, e.fix)


async def llm_delete(request: web.Request) -> web.Response:
    if not request.app[CTX].llm.delete(request.match_info["id"]):
        return jerr(404, "No such AI provider.")
    return web.json_response({"deleted": True})


async def llm_probe(request: web.Request) -> web.Response:
    """One cheap real call, so the app can tell a customer their key works."""
    llm = request.app[CTX].llm
    pid = request.match_info["id"]
    entry = llm.entry(pid)
    if entry is None:
        return jerr(404, "No such AI provider.")
    t0 = time.monotonic()
    try:
        await llm.provider(pid).complete("Reply with the single word OK.", "ping", max_tokens=8)
        return web.json_response({"ok": True, "model": entry["model"],
                                  "latency_ms": int((time.monotonic() - t0) * 1000)})
    except LLMError as e:
        return web.json_response({"ok": False, "model": entry["model"],
                                  "latency_ms": int((time.monotonic() - t0) * 1000),
                                  "error": f"{e.reason} {e.fix}".strip()})


# ---- which Claude sign-in is in use, and signing in from the phone (llm/claude_login.py, ported from Owlka's
# claude_login.rs). The sign-in link and the pasted code are the only secrets here; neither is logged.
async def claude_accounts(request: web.Request) -> web.Response:
    return web.json_response(await claude_login.status_payload())


async def _json_object(request: web.Request) -> dict | None:
    try:
        body = await request.json()
    except ValueError:
        return None
    return body if isinstance(body, dict) else None


async def claude_login_start(request: web.Request) -> web.Response:
    body = await _json_object(request)
    if body is None:
        return jerr(400, "The request body must be a JSON object.")
    ok, target = claude_login.resolve_target(body.get("sign_in"))
    if not ok:
        return jerr(422, "That is not a sign-in this Mac knows about.", "Pick one from the list.")
    try:
        out = await claude_login.start_phone_login(target)
    except claude_login.LoginError as e:
        return jerr(e.status, e.reason, e.fix)
    if out.already is not None:
        return web.json_response({"status": "already_signed_in", "account": out.already.to_dict()})
    return web.json_response({"status": "started", "url": out.url})


async def claude_login_complete(request: web.Request) -> web.Response:
    body = await _json_object(request)
    if body is None:
        return jerr(400, "The request body must be a JSON object.")
    code = body.get("code")
    if not isinstance(code, str):
        return jerr(400, "A sign-in code is needed.", "Paste the code shown on the Claude page.")
    res = await claude_login.complete_phone_login(code)
    if not res.ok:
        # `reason`/`fix` are the hub's usual refusal shape, which is what the app already reads off a 422;
        # `error` is the same sentence under the name the contract documents.
        return web.json_response({"ok": False, "error": res.error, "reason": res.error,
                                  "fix": "Tap Sign in to start again."}, status=422)
    return web.json_response({"ok": True, "account": res.account.to_dict(),
                              **await claude_login.status_payload()})


async def claude_use(request: web.Request) -> web.Response:
    body = await _json_object(request)
    if body is None:
        return jerr(400, "The request body must be a JSON object.")
    ok, target = claude_login.resolve_target(body.get("sign_in"))
    if not ok or body.get("sign_in") is None:
        return jerr(422, "That is not a sign-in this Mac knows about.", "Pick one from the list.")
    try:
        await claude_login.use_sign_in(target)
    except claude_login.LoginError as e:
        return jerr(e.status, e.reason, e.fix)
    return web.json_response(await claude_login.status_payload())


# ---- slicer ------------------------------------------------------
def _slicer(request: web.Request) -> SlicerService:
    ctx: Context = request.app[CTX]
    if ctx.slicer is None:
        ctx.slicer = SlicerService()
    return ctx.slicer


async def slicer_schema(request: web.Request) -> web.Response:
    if request.query.get("orca") not in (None, "", "normal"):     # the OrcaSlicer preview's list (orca_preview.py)
        return await _slicer_preview_schema(request)
    s = await asyncio.to_thread(_slicer(request).schema)
    if s is None:
        return jerr(404, "PrinterPilot's list of slicer settings is missing from this install.",
                    "Reinstall or update PrinterPilot on the computer that runs the hub.")
    out = s.to_dict()
    skipped = await asyncio.to_thread(_slicer(request).schema_rejections)
    if skipped:                       # a stale generated list was passed over; say so rather than swap in silence
        out["ignored_schemas"] = skipped
    # Is the installed OrcaSlicer the one this list is for? A mismatch is refused at slice time (slicer/orca_version.py);
    # this lets the app say so before the customer asks for a slice. Bounded: a first read on Windows can start Orca.
    out["orca_version_check"] = (await _slicer(request).orca_version_check(wait_s=3.0)).to_dict()
    return web.json_response(out)


async def _slicer_preview_schema(request: web.Request) -> web.Response:
    """``GET /v1/slicer/schema?orca=preview``: the OrcaSlicer PREVIEW's settings list (slicer/orca_preview.py), only while
    the preview flag is on. Labelled as a preview, never the list normal slicing uses. Read-only."""
    svc = _slicer(request)
    try:
        engine = svc.preview_engine({"orca": request.query.get("orca")})
    except RequestError as e:
        return jerr(e.status, e.reason, e.fix, **e.extra)
    if engine is None:                    # not reached: slicer_schema answers "normal" itself
        return jerr(422, 'orca must be "preview" or left out.')
    ps = await asyncio.to_thread(svc.preview_schema, engine.preview)
    if ps is None:
        reason, fix = orca_preview.refusal_no_schema()
        return jerr(404, reason, fix)
    out = ps.to_dict()
    normal = await asyncio.to_thread(svc.schema)
    out["preview"] = {**engine.preview.to_dict(),
                      "message": (f"This is the settings list for the OrcaSlicer {engine.preview.to_dict()['settings_for']} "
                                  "preview. PrinterPilot does not use it for normal slicing; it is here to compare."),
                      "differences": orca_preview.schema_differences(normal, ps) if normal is not None else None}
    out["orca_version_check"] = (await svc.orca_version_check(wait_s=3.0, engine=engine)).to_dict()
    return web.json_response(out)


async def _my_preset_known(request: web.Request) -> Any:
    """`known(key)` for the preset store: the key is in the loaded slicer schema AND settable. None when there is no schema."""
    schema = await asyncio.to_thread(_slicer(request).schema)
    if schema is None:
        return None
    return lambda key: key in schema.keys and bool(schema.keys[key].settable)


def _no_schema() -> web.Response:
    return jerr(404, "PrinterPilot's list of slicer settings is missing from this install, so settings cannot be checked.",
                "Reinstall or update PrinterPilot on the computer that runs the hub.")


async def my_presets_list(request: web.Request) -> web.Response:
    ctx: Context = request.app[CTX]
    # SAVED UNDER AN EARLIER ORCASLICER: each preset's changes are read for the list in use now (renamed settings under
    # their new names, a setting it no longer has left out and said in `setting_notes`). The file itself is not changed.
    schema = await asyncio.to_thread(_slicer(request).schema)
    migrate = None
    if isinstance(schema, slicer_schema_mod.Schema):
        labels = {k: d.label for k, d in schema.keys.items() if d.label}

        def migrate(ov: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
            m = slicer_schema_mod.migrate_stored(ov, schema, labels)
            return m.settings, m.notes
    try:
        presets = await asyncio.to_thread(ctx.my_presets.list, request.query.get("printer") or None, migrate)
    except my_presets_mod.PresetError as e:
        return jerr(e.status, e.reason, e.fix)
    return web.json_response({"presets": presets})


async def my_presets_create(request: web.Request) -> web.Response:
    ctx: Context = request.app[CTX]
    body, err = await _json_body(request)
    if err is not None:
        return err
    known = await _my_preset_known(request)
    if known is None:
        return _no_schema()
    try:
        new = await asyncio.to_thread(ctx.my_presets.create, body, known)
    except my_presets_mod.PresetError as e:
        return jerr(e.status, e.reason, e.fix)
    return web.json_response(new, status=201)


async def my_presets_update(request: web.Request) -> web.Response:
    ctx: Context = request.app[CTX]
    body, err = await _json_body(request)
    if err is not None:
        return err
    known = await _my_preset_known(request)
    if known is None:
        return _no_schema()
    try:
        new = await asyncio.to_thread(ctx.my_presets.update, request.match_info["id"], body, known)
    except my_presets_mod.PresetError as e:
        return jerr(e.status, e.reason, e.fix)
    return web.json_response(new)


async def my_presets_delete(request: web.Request) -> web.Response:
    ctx: Context = request.app[CTX]
    pid = request.match_info["id"]
    try:
        await asyncio.to_thread(ctx.my_presets.delete, pid)
    except my_presets_mod.PresetError as e:
        return jerr(e.status, e.reason, e.fix)
    return web.json_response({"deleted": pid})


async def my_presets_from_spool(request: web.Request) -> web.Response:
    """Make (or refresh) a My preset from a spool in the printer's own Spoolman (slicer/spool_preset.py).

    READ-ONLY toward Spoolman and the printer: the spool is read through Moonraker's Spoolman proxy with a GET, and the
    only thing written is the hub's own presets file. Idempotent by spool: the same spool twice updates the one preset."""
    ctx: Context = request.app[CTX]
    body, err = await _json_body(request)
    if err is not None:
        return err
    pid = body.get("printer")
    if not isinstance(pid, str) or not pid.strip():
        return jerr(422, "Say which printer the spool is on.", "Send printer (the printer's id) and spool_id.")
    entry = ctx.manager.entries.get(pid)
    if entry is None:
        return jerr(404, "No such printer.")
    known = await _my_preset_known(request)
    if known is None:
        return _no_schema()
    try:
        sp = await _filament(request).spoolman_spool(
            pid, body.get("spool_id"),
            no_spoolman="This printer does not have Spoolman set up, so there is no spool to make a preset from.",
            no_spoolman_fix="Pick one of the slicer's filament presets instead.")
    except FilamentError as e:
        return _filament_err(e)
    svc = _slicer(request)

    def work() -> tuple[dict[str, Any], int]:
        store = svc.profiles()
        listed = store.presets_for(entry)
        if not listed.get("matched_models"):
            raise spool_preset_mod.SpoolPresetError(
                422, "The slicer has no profiles for this printer, so a filament preset cannot be made for it.",
                "Update PrinterPilot, or pick the printer's profile by hand in the slicer.")
        parent = spool_preset_mod.choose_parent(store, listed.get("filament") or [], str(sp.get("material") or ""),
                                                sp.get("brand"), sp.get("name"))
        built = spool_preset_mod.build(sp, parent)
        dropped = [k for k in built.overrides if not known(k)]
        for k in dropped:            # an older settings list: say so rather than refuse the whole preset
            built.overrides.pop(k)
        built.set = [s for s in built.set if s["key"] not in dropped]
        if dropped:
            built.notes.append("This hub's list of slicer settings does not have " + ", ".join(dropped) +
                               ", so those were left as the profile has them.")
        preset, created = ctx.my_presets.upsert_from_source(
            {"name": built.name, "printer": pid, "vendor": listed["matched_models"][0]["vendor"],
             "filament": parent.name, "overrides": built.overrides,
             "note": f"Made from Spoolman spool #{sp['id']}."},
            {"kind": spool_preset_mod.SOURCE_KIND, "id": sp["id"]}, known)
        return ({"preset": preset, "created": created,
                 "parent": {"name": parent.name, "vendor": parent.vendor, "matched": parent.how},
                 "set": built.set, "inherited": built.inherited, "notes": built.notes,
                 "spool": {k: sp.get(k) for k in ("id", "brand", "material", "name", "colour_hex")}},
                201 if created else 200)

    try:
        out, status = await asyncio.to_thread(work)
    except (spool_preset_mod.SpoolPresetError, my_presets_mod.PresetError) as e:
        return jerr(e.status, e.reason, e.fix)
    except ProfileError as e:
        return jerr(503, f"The slicer's profiles could not be read: {e.reason}", "Reinstall or update PrinterPilot.")
    return web.json_response(out, status=status)


async def filament_profile_search(request: web.Request) -> web.Response:
    """Search every vendor's filament profiles that the installed OrcaSlicer ships (slicer/profile_finder.py). Read-only
    and offline: nothing is fetched, nothing is written."""
    q = request.query.get("q", "")
    pid = request.query.get("printer") or None
    entry = None
    if pid is not None:
        entry = request.app[CTX].manager.entries.get(pid)
        if entry is None:
            return jerr(404, "No such printer.")
    try:
        limit = int(request.query.get("limit", profile_finder.DEFAULT_LIMIT))
    except ValueError:
        return jerr(422, "limit must be a whole number.", f"Use 1 to {profile_finder.MAX_LIMIT}.")
    svc = _slicer(request)
    try:
        out = await asyncio.to_thread(lambda: profile_finder.search(svc.profiles(), q, entry, limit))
    except profile_finder.FinderError as e:
        return jerr(e.status, e.reason, e.fix)
    except ProfileError as e:
        return jerr(503, f"The slicer's profiles could not be read: {e.reason}", "Reinstall or update PrinterPilot.")
    return web.json_response(out)


async def my_presets_from_profile(request: web.Request) -> web.Response:
    """Import a filament profile found by the search as a My preset for one printer (slicer/profile_finder.py).

    The only thing written is the hub's own presets file. Idempotent by printer + profile: importing the same profile
    again refreshes the one preset."""
    ctx: Context = request.app[CTX]
    body, err = await _json_body(request)
    if err is not None:
        return err
    pid, prof = body.get("printer"), body.get("profile")
    if not isinstance(pid, str) or not pid.strip():
        return jerr(422, "Say which printer the preset is for.", "Send printer (the printer's id) and profile.")
    if not isinstance(prof, str) or not prof.strip():
        return jerr(422, "Say which filament profile to import.", "Send profile, a name from the filament search.")
    vendor = body.get("vendor") if isinstance(body.get("vendor"), str) else ""
    entry = ctx.manager.entries.get(pid)
    if entry is None:
        return jerr(404, "No such printer.")
    known = await _my_preset_known(request)
    if known is None:
        return _no_schema()
    svc = _slicer(request)

    def work() -> tuple[dict[str, Any], int]:
        store = svc.profiles()
        pv = profile_finder.printer_view(store, entry)
        imp = profile_finder.build_import(store, pv, vendor, prof.strip(), known)
        preset, created = ctx.my_presets.upsert_from_source(
            {"name": imp.name, "printer": pid, "vendor": pv.vendor, "filament": imp.parent.name,
             "overrides": imp.overrides,
             "note": f"Imported from the slicer's {imp.source.name} profile ({imp.source_vendor})."},
            {"kind": profile_finder.SOURCE_KIND, "id": f"{imp.source_vendor}/{imp.source.name}"}, known)
        return ({"preset": preset, "created": created,
                 "source": {"profile": imp.source.name, "vendor": imp.source_vendor},
                 "parent": {"name": imp.parent.name, "vendor": imp.parent.vendor, "matched": imp.parent.how},
                 "copied": imp.copied, "adapted": imp.adapted, "kept": imp.kept, "notes": imp.notes},
                201 if created else 200)

    try:
        out, status = await asyncio.to_thread(work)
    except (profile_finder.FinderError, my_presets_mod.PresetError) as e:
        return jerr(e.status, e.reason, e.fix)
    except ProfileError as e:
        return jerr(503, f"The slicer's profiles could not be read: {e.reason}", "Reinstall or update PrinterPilot.")
    return web.json_response(out, status=status)


async def slicer_presets(request: web.Request) -> web.Response:
    pid = request.query.get("printer", "")
    if not pid:
        return jerr(422, "printer is required.", "Pass ?printer=<printer id>.")
    entry = request.app[CTX].manager.entries.get(pid)
    if entry is None:
        return jerr(404, "No such printer.")
    return web.json_response(await asyncio.to_thread(_slicer(request).presets_for, entry))


async def slicer_preset(request: web.Request) -> web.Response:
    """The VALUES of one machine + process + filament choice, so the app can show what each setting is now and
    which settings a slice can actually change.

    `/v1/slicer/schema` says what a setting IS; this says what it currently is. Without it the app cannot tell a
    setting the chosen presets hold (an override takes effect) from one they do not (the runner refuses it: "Orca
    would ignore it"), and would have to offer controls that fail. `source` uses the runner's own routing order
    (process, then filament, then machine: `runner.build_preset_files`), so "reachable" here means exactly "an
    override of this key will be accepted"."""
    q = request.query
    printer = None
    if q.get("printer"):
        printer = request.app[CTX].manager.entries.get(q["printer"])
        if printer is None:
            return jerr(404, "No such printer.")
    body = {k: q[k] for k in ("vendor", "machine", "process", "filament") if q.get(k)}
    svc = _slicer(request)
    try:
        machine, process, fils = await asyncio.to_thread(svc._resolve, body, printer)
    except RequestError as e:
        return jerr(e.status, e.reason, e.fix, **e.extra)
    values: dict[str, Any] = {}
    source: dict[str, str] = {}
    for kind, preset in [("process", process), *[("filament", f) for f in fils], ("machine", machine)]:
        for k, v in preset.settings.items():
            if k in values or k in ("from", "type", "name", "inherits", "instantiation"):
                continue
            values[k], source[k] = v, kind
    out: dict[str, Any] = {"machine": machine.to_dict(), "process": process.to_dict(),
                           "filament": [f.to_dict() for f in fils], "values": values, "source": source}
    # THE SETTINGS THE PRESETS ARE SILENT ABOUT. A preset lists only what it overrides; Orca fills the rest from its own
    # defaults, which exist nowhere on disk, so a check run asks Orca itself (`defaults_for`). `defaults` holds, for
    # every setting a slice can change that the presets do not mention, what Orca uses, and `source` says which preset
    # file the runner will write a change into. With that, a key is changeable exactly when it is in `values` OR in
    # `defaults`. If Orca could not be asked, `defaults_error` says why and `defaults` is absent: the app must not guess.
    store = svc.profiles()
    if not store.scopes:
        out["defaults_error"] = ("This hub's settings list does not say which preset holds each setting, so settings a "
                                 "preset does not mention cannot be changed. Reinstall or update PrinterPilot.")
        return web.json_response(out)
    resolved, why = await svc.defaults_for(machine, process, fils)
    if why is None:
        meta = {"from", "name", "version", "type", "inherits", "instantiation"}
        defaults = {k: v for k, v in resolved.items() if k not in values and k not in meta and k in store.scopes}
        out["defaults"] = defaults
        out["source"].update({k: store.scopes[k] for k in defaults})
        # Settings a preset holds that this Orca does not define at all (a printer maker's own additions): Orca ignores
        # them, so changing one would do nothing, and the app says so rather than offering a control.
        out["unrecognised"] = sorted(k for k in values if k not in resolved and k not in meta)
    else:
        out["defaults_error"] = why
    return web.json_response(out)


async def slicer_slice(request: web.Request) -> web.Response:
    try:
        body = await request.json()
    except ValueError:
        return jerr(400, "The request was not valid JSON.")
    if not isinstance(body, dict):
        return jerr(400, "The request body must be an object.")
    printer = None
    if body.get("printer"):
        printer = request.app[CTX].manager.entries.get(str(body["printer"]))
        if printer is None:
            return jerr(404, "No such printer.")
    try:
        loaded = None
        if printer is not None and (body.get("mix") is not None or any(
                isinstance(s, dict) and s.get("kind") == "colour" for s in body.get("paint") or [])):
            # The colours in the heads now: what colour painting prints in, and what a mixed colour is predicted from.
            loaded = await _loaded_colours(request.app[CTX], str(body["printer"]))
        materials = None
        if printer is not None and body.get("trays") is not None:
            # A Bambu Studio slice matched to the loaded reels (slicer/bambu_cli.py): read them now, read-only.
            materials = await _live_materials(request.app[CTX], str(body["printer"]))
        job = await _slicer(request).submit(body, printer, owned=list(request.app[CTX].manager.entries.values()),
                                            loaded=loaded, materials=materials)
    except RequestError as e:
        return jerr(e.status, e.reason, e.fix, **e.extra)
    return web.json_response(job.to_dict(), status=202, headers={"Location": f"/v1/slicer/jobs/{job.id}"})


async def _live_materials(ctx: Any, pid: str) -> list[dict[str, Any]] | None:
    """The printer's `materials[]` now (each loaded tray: slot, type, colour, tool, filament_id), or None when it does
    not answer within a few seconds. Read-only."""
    drv = ctx.manager.get_driver(pid)
    if drv is None:
        return None
    try:
        st = await asyncio.wait_for(drv.status(), 5)
    except Exception:   # noqa: BLE001 - an unreachable printer: the slice says it cannot see the reels
        return None
    return list(st.get("materials") or [])


async def get_printer_trays(request: web.Request) -> web.Response:
    """The reels loaded on a multi-tool Bambu (the H3C), with what a mapped slice and start need: `slot` (what `trays`
    names), Bambu's `mapping_id`, the PrintTool each tray feeds, type, colour and Bambu's reel code. Read-only: from the
    printer's own last report, nothing is sent (HUB-API-EXTENSIONS §8)."""
    async def call(d):
        if not hasattr(d, "trays"):
            return jerr(422, "This printer does not report trays.", "")
        return web.json_response({"printer": request.match_info["id"], "trays": d.trays(),
                                  "source": "printer_report", "verified_on_device": False})
    return await _with_driver(request, call)


async def _loaded_colours(ctx: Any, pid: str) -> list[str | None]:
    """The colour in each of a printer's heads (or filament-changer slots) now, first first, as the printer reports it:
    what colour painting with filament 1, 2, ... will actually print in. [] when the printer is away or says nothing:
    the slice's presets then decide (paint.filament_colours). Read-only."""
    try:
        raw = await asyncio.wait_for(ctx.manager.live_raw(pid), 3)
    except Exception:   # noqa: BLE001 - a printer that is away contributes nothing; the presets' colours are used
        return []
    mats = [m for m in raw.get("materials") or [] if isinstance(m, dict)]

    def order(m: dict[str, Any]) -> tuple[int, int]:
        def num(v: Any) -> int:
            try:
                return int(v)
            except (TypeError, ValueError):
                return 1 << 20
        return (num(m.get("tool")), num(m.get("slot")))
    return [m.get("colour_hex") or None for m in sorted(mats, key=order)]


async def slicer_objects(request: web.Request) -> web.Response:
    """The objects OrcaSlicer will see in a model, with the settings and height ranges each already carries
    (slicer/object_settings.py). Read-only: the file is opened, never changed."""
    try:
        body = await request.json()
    except ValueError:
        return jerr(400, "The request was not valid JSON.")
    if not isinstance(body, dict):
        return jerr(400, "The request body must be an object.")
    plate = body.get("plate")
    if plate is not None and (isinstance(plate, bool) or not isinstance(plate, int) or plate < 0):
        return jerr(422, "plate must be a plate number.", "Leave it out for every plate, or send 1, 2, ...")
    try:
        mp = SlicerService._model_file(body)
        out = await asyncio.to_thread(object_settings.list_objects, mp, plate or None)
        # WHICH SETTINGS ONE OBJECT, AND ONE HEIGHT RANGE, MAY CARRY: the same lists the slice checks against, so a client
        # offers exactly these instead of keeping its own copy (which would drift from the hub's).
        obj_keys, range_keys = object_settings.object_and_region_keys()
        out["object_keys"], out["range_keys"] = sorted(obj_keys), sorted(range_keys)
        # WHAT CAN BE PAINTED ON THE MODEL (slicer/paint.py), so a client offers painting only to a hub that slices it.
        out["paint"] = {"kinds": list(paint_mod.KINDS), "modes": list(paint_mod.MODES),
                        "kind_modes": {k: list(v) for k, v in paint_mod.KIND_MODES.items()},
                        "radius_mm": [paint_mod.MIN_RADIUS_MM, paint_mod.MAX_RADIUS_MM],
                        "max_points": paint_mod.MAX_STROKE_POINTS, "frame": "plate_mm"}
        # COLOUR PAINTING'S PICKER: the filaments this slice can paint with, numbered as Orca numbers them, each with its
        # colour as a hex and in words, by the same rule the painted copy is written with. Only when the request names
        # the slice's presets (a client that sends only the model gets the kinds, as before).
        if body.get("machine") and body.get("process") and body.get("filament"):
            printer = None
            loaded: list[str | None] = []
            if body.get("printer"):
                printer = request.app[CTX].manager.entries.get(str(body["printer"]))
                if printer is not None:
                    loaded = await _loaded_colours(request.app[CTX], str(body["printer"]))
            out["paint"].update(await asyncio.to_thread(_slicer(request).paint_filaments, body, mp, printer, loaded))
        return web.json_response(out)
    except RequestError as e:
        return jerr(e.status, e.reason, e.fix, **e.extra)
    except object_settings.ObjectSettingsError as e:
        return jerr(e.status, e.reason, e.fix, **e.extra)


async def slicer_calibrations(request: web.Request) -> web.Response:
    """OrcaSlicer's calibration prints this printer can have (slicer/calibration.py): each with its parameters, what it
    tells you and how to read it, plus the ones deliberately not offered and why. Read-only; touches no printer."""
    q = request.query
    pid = q.get("printer", "")
    if not pid:
        return jerr(422, "printer is required.", "Pass ?printer=<printer id>.")
    entry = request.app[CTX].manager.entries.get(pid)
    if entry is None:
        return jerr(404, "No such printer.")
    query = {k: q[k] for k in ("vendor", "machine", "process", "filament") if q.get(k)}
    return web.json_response(await asyncio.to_thread(_slicer(request).calibrations, entry, query))


async def slicer_calibration_start(request: web.Request) -> web.Response:
    """Start one calibration print as an ordinary slicer job (poll /v1/slicer/jobs/{id}, preview it like any slice).
    It NEVER prints: the G-code waits on the hub until the customer chooses to print it through the ordinary routes."""
    try:
        body = await request.json()
    except ValueError:
        return jerr(400, "The request was not valid JSON.")
    if not isinstance(body, dict):
        return jerr(400, "The request body must be an object.")
    printer = None
    if body.get("printer"):
        printer = request.app[CTX].manager.entries.get(str(body["printer"]))
        if printer is None:
            return jerr(404, "No such printer.")
    try:
        job = await _slicer(request).submit_calibration(request.match_info["test"], body, printer,
                                                        owned=list(request.app[CTX].manager.entries.values()))
    except RequestError as e:
        return jerr(e.status, e.reason, e.fix, **e.extra)
    return web.json_response(job.to_dict(), status=202, headers={"Location": f"/v1/slicer/jobs/{job.id}"})


async def slicer_job(request: web.Request) -> web.Response:
    job = _slicer(request).jobs.get(request.match_info["id"])
    return web.json_response(job.to_dict()) if job else jerr(404, "No such slicing job.")


async def slicer_cancel(request: web.Request) -> web.Response:
    """`POST /v1/slicer/jobs/{id}/cancel`: stop a running slice (the model page's Cancel). The OrcaSlicer process is killed and
    the job reports `cancelled` with no result. 404 for a job the hub does not know; 409 for one that had already finished."""
    svc = _slicer(request)
    before = svc.jobs.get(request.match_info["id"])
    if before is None:
        return jerr(404, "No such slicing job.")
    if before.state not in ("queued", "running"):
        return jerr(409, "That slice had already finished, so there was nothing to stop.", "Slice again if you changed something.")
    job = await svc.cancel(request.match_info["id"])
    return web.json_response(job.to_dict())


async def slicer_plan(request: web.Request) -> web.Response:
    job = _slicer(request).jobs.get(request.match_info["id"])
    if job is None:
        return jerr(404, "No such slicing job.")
    if job.plan is not None:
        return web.json_response({"job_id": job.id, "plan": job.plan})
    if job.state in ("queued", "running"):
        return jerr(409, "The slice is still running.", "Poll GET /v1/slicer/jobs/{id} until it is done.")
    if job.state == "failed":
        return jerr(409, "The slice failed, so there is no plan.", "See the job's error.")
    return jerr(404, job.plan_error or "This job changed no settings, so there is nothing to compare.")


async def slicer_version(request: web.Request) -> web.Response:
    out = await asyncio.to_thread(_slicer(request).manifests().report)
    out["orca_version_check"] = (await _slicer(request).orca_version_check()).to_dict()
    # WHICH ORCASLICER THE HUB SLICES WITH (slicer/orca_choice.py): 2.5.1, or 2.4.2 while the way-back flag is set.
    out["orca_choice"] = orca_choice.to_dict()
    # CAN IT MIX COLOURS (orca_choice.mix_capability): what the apps gate "Mix a colour" on, with the reason when it cannot.
    # With ?printer=<id> the answer is for THAT printer: a printer Bambu Studio slices (the H3C) mixes with Bambu Studio,
    # whatever the hub's OrcaSlicer can do (service.mix_capability_for). Without it: the OrcaSlicer answer.
    out.update(orca_choice.mix_capability())
    out["mix_engine"] = "orcaslicer"
    pid = request.query.get("printer")
    if pid:
        printer = request.app[CTX].manager.entries.get(pid)
        if printer is None:
            return jerr(404, "No such printer.")
        out.update(await asyncio.to_thread(_slicer(request).mix_capability_for, printer))
        out["mix_printer"] = pid
    # CAN IT COMPARE (service.compare_capability_for): "Compare settings" slices the file on the hub's OrcaSlicer and on the
    # other one installed beside it, and the apps gate the button on this. With ?printer=<id> it is THAT printer's answer (a
    # printer only Bambu Studio slices, the H3C, has nothing to compare with).
    out.update(await _slicer(request).compare_capability_for(
        request.app[CTX].manager.entries.get(pid) if pid else None))
    # THE ORCASLICER PREVIEW (slicer/orca_preview.py): off unless its flag file exists; never used for normal slicing.
    pv = await asyncio.to_thread(orca_preview.read)
    out["orca_preview"] = pv.to_dict()
    if pv.on and pv.settings_for:
        try:
            engine = _slicer(request).preview_engine({"orca": "preview"})
        except RequestError:
            engine = None
        if engine is not None:
            out["orca_preview"]["orca_version_check"] = (
                await _slicer(request).orca_version_check(engine=engine)).to_dict()
    return web.json_response(out)


async def slicer_compare(request: web.Request) -> web.Response:
    """``POST /v1/slicer/compare``: the same slice request on the hub's OrcaSlicer and on the other one installed beside it
    (or the preview, when asked for and one ships), then what differs (slicer/compare.py). Nothing is sent to any printer."""
    try:
        body = await request.json()
    except ValueError:
        return jerr(400, "The request was not valid JSON.")
    if not isinstance(body, dict):
        return jerr(400, "The request body must be an object.")
    printer = None
    if body.get("printer"):
        printer = request.app[CTX].manager.entries.get(str(body["printer"]))
        if printer is None:
            return jerr(404, "No such printer.")
    try:
        out = await _slicer(request).compare(body, printer, owned=list(request.app[CTX].manager.entries.values()))
    except RequestError as e:
        return jerr(e.status, e.reason, e.fix, **e.extra)
    return web.json_response(out, status=202, headers={"Location": f"/v1/slicer/compare/{out['compare_id']}"})


async def slicer_mix_suggest(request: web.Request) -> web.Response:
    """``POST /v1/slicer/mix/suggest``: the mixes of the given filaments that come closest to a target colour, and/or the
    predicted colour of one mix the customer picked (slicer/mixing.py). Pure colour arithmetic: no Orca, no printer."""
    try:
        body = await request.json()
    except ValueError:
        return jerr(400, "The request was not valid JSON.")
    if not isinstance(body, dict):
        return jerr(400, "The request body must be an object.")
    fils = body.get("filaments")
    if not isinstance(fils, list) or not all(isinstance(f, dict) for f in fils):
        return jerr(422, "filaments must list the loaded filaments as {slot, colour}.",
                    'For example "filaments": [{"slot": 1, "colour": "#FF0000"}, {"slot": 2, "colour": "#0000FF"}].')
    fine = body.get("fine_layers", False)
    maxc = body.get("max_components", mixing_mod.MAX_COMPONENTS)
    if not isinstance(fine, bool) or not isinstance(maxc, int) or isinstance(maxc, bool) or not 2 <= maxc <= 3:
        return jerr(422, "fine_layers must be true or false and max_components 2 or 3.")
    # A PRINTER BAMBU STUDIO SLICES (the H3C) is suggested from Bambu's own MEASURED colour recipes, read from the installed
    # Bambu Studio (slicer/bambu_recipes.py); any other printer, or no table, from the hub's own prediction.
    recipes: list[dict[str, Any]] = []
    if body.get("printer"):
        printer = request.app[CTX].manager.entries.get(str(body["printer"]))
        if printer is None:
            return jerr(404, "No such printer.")
        if bambu_cli_mod.engine_for(printer) is not None:
            try:
                inst = await asyncio.to_thread(_slicer(request).bambu_install)
                recipes = await asyncio.to_thread(bambu_recipes_mod.load, inst.app)
            except bambu_cli_mod.BambuStudioMissing:
                recipes = []
    try:
        out: dict[str, Any] = {}
        if body.get("target") is not None:
            if recipes:
                out = bambu_recipes_mod.suggest(str(body["target"]), fils, recipes, max_components=maxc,
                                                fine_layers=fine)
            else:
                out = mixing_mod.suggest(str(body["target"]), fils, max_components=maxc, fine_layers=fine)
        pv = body.get("preview")
        if pv is not None:
            if not isinstance(pv, dict) or not isinstance(pv.get("components"), list) or not isinstance(pv.get("ratio"), list):
                return jerr(422, "preview needs components (slot numbers) and ratio.",
                            'For example "preview": {"components": [1, 2], "ratio": [60, 40]}.')
            by_slot = {f.get("slot"): f.get("colour") for f in fils}
            missing = [c for c in pv["components"] if c not in by_slot]
            if missing:
                return jerr(422, f"preview names slot {missing[0]}, which is not in filaments.")
            out["preview"] = mixing_mod.preview_colour([str(by_slot[c]) for c in pv["components"]], pv["ratio"],
                                                       fine_layers=fine, target=body.get("target"))
            out["preview"]["components"] = list(pv["components"])
            out.setdefault("assumption", mixing_mod.ASSUMPTION)
        if not out:
            return jerr(422, "Send a target colour to match, a preview mix, or both.")
    except mixing_mod.MixError as e:
        return jerr(e.status, e.reason, e.fix)
    return web.json_response(out)


async def slicer_mix_estimate(request: web.Request) -> web.Response:
    """``POST /v1/slicer/mix/estimate``: extra tool changes and time a mix adds, for whole and fine layers, before any
    slicing (slicer/mixing.py). Reads at most the model's height; touches no printer."""
    try:
        body = await request.json()
    except ValueError:
        return jerr(400, "The request was not valid JSON.")
    if not isinstance(body, dict):
        return jerr(400, "The request body must be an object.")
    printer = None
    if body.get("printer"):
        printer = request.app[CTX].manager.entries.get(str(body["printer"]))
        if printer is None:
            return jerr(404, "No such printer.")
    try:
        out = await asyncio.to_thread(_slicer(request).mix_estimate_request, body, printer)
    except RequestError as e:
        return jerr(e.status, e.reason, e.fix, **e.extra)
    return web.json_response(out)


async def slicer_compare_status(request: web.Request) -> web.Response:
    out = await _slicer(request).compare_status(request.match_info["id"])
    return web.json_response(out) if out is not None else jerr(404, "No such comparison.")


# ---- adapt (docs/SPEC-ADAPT-FLOW.md) ---------------------------------------------------------------------------
def _adapt(request: web.Request) -> AdaptService:
    ctx: Context = request.app[CTX]
    if ctx.adapt is None:
        slicer = _slicer(request)
        ctx.adapt = AdaptService(lambda: AdaptEngine(slicer, ledger=ctx.ledger,
                                                     owned=lambda: list(ctx.manager.entries.values())))
    return ctx.adapt


async def _fitted_nozzles(ctx: Context, pid: str) -> list[float] | None:
    """What the printer says is fitted on each extruder, or None. Read-only and bounded; an answer the printer will not
    give is None, never a guess (the adapt path then says it fell back)."""
    drv = ctx.manager.get_driver(pid)
    if drv is None:
        return None
    try:
        return list(await asyncio.wait_for(drv.nozzles(), 5.0))
    except asyncio.CancelledError:
        raise
    except Exception as e:                      # Unsupported, PrinterOffline, timeout, anything: unknown
        log.info("could not read the fitted nozzle of %s: %s: %s", pid, type(e).__name__, e)
        return None


async def _targets(ctx: Context, only: str | None = None) -> list[PrinterTarget]:
    """One snapshot per paired printer. ``loaded`` is None when the printer is not reachable, so a colour match is
    never claimed against spools nobody could see."""
    async def one(pid: str, e: dict[str, Any]) -> PrinterTarget:
        p = await ctx.manager.printer(pid)
        loaded = list(p["materials"]) if p and p.get("online") else None
        return PrinterTarget(pid, e.get("name") or pid, {k: e.get(k, "") for k in ("brand", "model", "family", "shape")},
                             loaded, await _fitted_nozzles(ctx, pid) if p and p.get("online") else None)
    # All printers at once, not one after another: each asks the printer for its fitted nozzle (up to 5 s), so a slow
    # or offline printer used to hold up the answer for every other one. Order is kept.
    return list(await asyncio.gather(*(one(pid, e) for pid, e in list(ctx.manager.entries.items())
                                       if only is None or pid == only)))


def _plate_gcode_of(archive: Path) -> str | None:
    """The G-code a sliced 3MF prints (``Metadata/plate_1.gcode``, else its only ``Metadata/plate_N.gcode``), copied out once
    into the hub's data folder and kept while the archive is unchanged; None when the 3MF holds no G-code. Read-only for
    the archive."""
    import hashlib
    import zipfile
    try:
        st = archive.stat()
        with zipfile.ZipFile(archive) as z:
            names = [n for n in z.namelist() if re.fullmatch(r"Metadata/plate_\d+\.gcode", n)]
            pick = "Metadata/plate_1.gcode" if "Metadata/plate_1.gcode" in names else (names[0] if len(names) == 1 else None)
            if pick is None:
                return None
            key = hashlib.sha256(f"{archive.resolve()}|{st.st_size}|{st.st_mtime_ns}|{pick}".encode()).hexdigest()[:20]
            out = paths.data_dir() / "preview-gcode" / f"{key}.gcode"
            if not out.is_file():
                out.parent.mkdir(parents=True, exist_ok=True)
                tmp = out.with_suffix(".part")
                with z.open(pick) as src, tmp.open("wb") as dst:
                    shutil.copyfileobj(src, dst)
                tmp.replace(out)
            return str(out)
    except (OSError, zipfile.BadZipFile):
        return None


def _model_path(body: dict[str, Any], exts: tuple[str, ...]) -> tuple[str | None, web.Response | None]:
    path = body.get("path")
    if not isinstance(path, str) or not path:
        return None, jerr(422, "path is required.", "Give the path of a 3MF, STL or G-code file on the hub.")
    p = Path(path).expanduser()
    if not p.is_file() or p.suffix.lower() not in exts:
        return None, jerr(422, f"{p.name} is not a file the hub can read here.", f"Use one of: {', '.join(exts)}.")
    return str(p), None


async def _json_body(request: web.Request) -> tuple[dict[str, Any] | None, web.Response | None]:
    try:
        body = await request.json()
    except ValueError:
        return None, jerr(400, "The request was not valid JSON.")
    if not isinstance(body, dict):
        return None, jerr(400, "The request body must be an object.")
    return body, None


async def adapt_inspect(request: web.Request) -> web.Response:
    body, err = await _json_body(request)
    if err is not None:      # a web.Response is falsy (it is a mapping), so test identity, not truth
        return err
    path, err = _model_path(body, INSPECTABLE)
    if err is not None:      # a web.Response is falsy (it is a mapping), so test identity, not truth
        return err
    ctx: Context = request.app[CTX]
    targets = await _targets(ctx)
    eng = _adapt(request).engine()
    return web.json_response(await asyncio.to_thread(eng.inspect, path, targets))


# ---- fuse loose pieces (a model built from separate pieces that only touch at their edges snaps along them) -----------
async def fuse_inspect(request: web.Request) -> web.Response:
    body, err = await _json_body(request)
    if err is not None:
        return err
    path, err = _model_path(body, (".3mf", ".stl"))
    if err is not None:
        return err
    return web.json_response(await fuse_service.inspect(path))


async def fuse_apply(request: web.Request) -> web.Response:
    """Fuse the pieces and say what was done. ``slice`` (optional) is the body of a /v1/slicer/slice request WITHOUT its
    model_path: with it, both files are sliced and the loose patches of plastic counted before and after; without it the
    answer says plainly that it was not checked."""
    body, err = await _json_body(request)
    if err is not None:
        return err
    path, err = _model_path(body, (".3mf",))
    if err is not None:
        return err
    slice_body = body.get("slice")
    if slice_body is not None and not isinstance(slice_body, dict):
        return jerr(422, "slice has the wrong shape.", "slice is the body of a slicing request without model_path.")
    slice_fn = None
    work: Path | None = None
    if slice_body is not None:
        ctx: Context = request.app[CTX]
        printer = None
        if slice_body.get("printer"):
            printer = ctx.manager.entries.get(str(slice_body["printer"]))
            if printer is None:
                return jerr(404, "No such printer.")
        svc = _slicer(request)
        work = Path(tempfile.mkdtemp(prefix="fuse-", dir=_fuse_dir()))

        async def submit(b: dict[str, Any]) -> Any:
            try:
                return await svc.submit(b, printer)
            except RequestError as e:                  # the fix is still good; only the check could not run
                raise fuse_service.SliceFailed(e.reason) from None

        try:
            version = await asyncio.to_thread(svc.manifests().installed_orca_version)   # may start Orca (Windows)
        except Exception:
            version = None
        slice_fn = fuse_service.slicer_slice_fn(submit, slice_body, None if version in ("", "unknown") else version, work)
    try:
        res = await fuse_service.fix(path, _fuse_dir() / "out", slice_fn=slice_fn)
    except RequestError as e:
        return jerr(e.status, e.reason, e.fix, **e.extra)
    finally:
        if work is not None:
            shutil.rmtree(work, ignore_errors=True)
    return web.json_response(res, status=200 if res.get("ok") else 422)


def _fuse_dir() -> Path:
    d = paths.data_dir() / "fuse"
    d.mkdir(parents=True, exist_ok=True)
    return d


# Options a refusal may offer AND `adapt()` can actually honour. Add a string here in
# the same change that implements it, never before.
ADAPT_OPTIONS = {"one_colour", "merge_colours", "use_nearest_legal"}


async def adapt_apply(request: web.Request) -> web.Response:
    body, err = await _json_body(request)
    if err is not None:      # a web.Response is falsy (it is a mapping), so test identity, not truth
        return err
    path, err = _model_path(body, ADAPTABLE)
    if err is not None:      # a web.Response is falsy (it is a mapping), so test identity, not truth
        return err
    pid = body.get("printer")
    if not isinstance(pid, str) or not pid:
        return jerr(422, "printer is required.", "Pass the id of the printer to adapt for.")
    ctx: Context = request.app[CTX]
    targets = await _targets(ctx, pid)
    if not targets:
        return jerr(404, "No such printer.")
    locks = body.get("locks") or []
    if not isinstance(locks, list):
        return jerr(422, "locks has the wrong shape.", "locks is a list of setting names.")
    ref = body.get("model_ref")
    # THE OPTION A REFUSAL OFFERS MUST BE TAKEABLE HERE (review). A refusal that says "I can print it in
    # one colour instead" and an API with no way to say yes is a promise in a sentence. The allowed set
    # is closed, so a typo is a clear 422 rather than a silently ignored request.
    option = body.get("option")
    # One option, or several joined with commas: a file can be refused for more than one reason, and taking the
    # offer for one must not silently drop the offer already taken for another.
    wanted = [o for o in str(option).split(",") if o] if isinstance(option, str) else ([] if option is None else [None])
    if option is not None and (not wanted or any(o not in ADAPT_OPTIONS for o in wanted)):
        return jerr(422, f"{option!r} is not an option I can take.",
                    f"Use one of: {', '.join(sorted(ADAPT_OPTIONS))}.")
    # BY HAND: {"1": 2, "2": 0, ...} = which loaded tool each of the file's colours (1-based) goes to.
    raw_map, colour_map = body.get("colour_map"), None
    if raw_map is not None:
        if (not isinstance(raw_map, dict) or not raw_map
                or not all(isinstance(k, str) and k.isdigit() and isinstance(v, int) and not isinstance(v, bool) and v >= 0
                           for k, v in raw_map.items())):
            return jerr(422, "colour_map has the wrong shape.",
                        'colour_map maps each colour number to a loaded tool, e.g. {"1": 0, "2": 1}.')
        colour_map = {int(k): v for k, v in raw_map.items()}
    # `colour_map_told` marks a map the customer made BY HAND (not one the app sent for him to accept): only that is a
    # statement of what is in his tools, and only that is remembered (adapt/slot_memory.py).
    told = body.get("colour_map_told", False)
    if not isinstance(told, bool):
        return jerr(422, "colour_map_told must be true or false.", "")
    # What the app asked for, so a refused colour map can be traced to what was SENT (a partial map from the Mac model page
    # was only diagnosable by guesswork). Colour numbers and tool numbers only: nothing private.
    log.info("adapt apply: printer=%s option=%s colour_map=%s told=%s", body.get("printer"), option, raw_map, told)
    # ASK: `request` is the customer's own words ("make it stronger"); `asked` is the typed edits an earlier ask was
    # accepted with (the result's ai.asked.edits), replayed with no model call and checked again. Send `asked` minus one
    # edit to undo it. A request needs the AI, and says plainly when there is none; replaying needs nothing.
    ask_request, asked = body.get("request"), body.get("asked")
    if ask_request is not None and (not isinstance(ask_request, str) or not ask_request.strip()):
        return jerr(422, "Say what you want changed.", 'Pass request, e.g. "make this stronger".')
    if asked is not None and (not isinstance(asked, list) or not all(isinstance(e, dict) for e in asked)):
        return jerr(422, "asked has the wrong shape.", "asked is the list of edits an earlier ask returned.")
    # `slice: false` converts and writes the adapted project and does NOT run the slicer (status "prepared"). Absent or
    # true keeps the old behaviour, so a client that wants numbers still gets them. The app always sends false.
    do_slice = body.get("slice", True)
    if not isinstance(do_slice, bool):
        return jerr(422, "slice must be true or false.", "Send slice: false to prepare a file without slicing it.")
    # THE PRESETS HE CHOSE (the model page's preset search): `process` is a print profile name and `filament` a filament
    # profile name, each one this printer lists (else a plain refusal, nothing prepared). Absent: the hub chooses as
    # before. Choosing a preset never slices: `slice` still decides that.
    chosen: dict[str, str] = {}
    for k in ("process", "filament"):
        v = body.get(k)
        if v is not None and (not isinstance(v, str) or not v.strip()):
            return jerr(422, f"{k} must be the name of one of this printer's profiles.", "Leave it out to let the hub choose.")
        if v:
            chosen[k] = v.strip()
    provider = None
    if ask_request is not None:
        provider, err = await _ask_provider(request)
        if err is not None:
            return err
    elif body.get("ai", True) and ctx.llm.configured_count() > 0:
        try:
            provider = ctx.llm.default_provider()
        except LLMError:
            provider = None
    job = await _adapt(request).start(path, targets[0], model_ref=str(ref) if ref else None,
                                      locks={str(k) for k in locks}, provider=provider,
                                      option=str(option) if option else None, colour_map=colour_map,
                                      request=ask_request.strip() if ask_request else None, asked=asked,
                                      do_slice=do_slice, told=told, **chosen)
    return web.json_response(job.to_dict(), status=202, headers={"Location": f"/v1/adapt/jobs/{job.id}"})


async def adapt_job_slice(request: web.Request) -> web.Response:
    """Slice a file the customer was shown PREPARED. Nothing slices until this is called."""
    svc = _adapt(request)
    job = await svc.slice_prepared(request.match_info["id"])
    if job is None:
        return jerr(404, "That prepared file is not available any more.", "Prepare it again, then slice it.")
    return web.json_response(job.to_dict(), status=202, headers={"Location": f"/v1/adapt/jobs/{job.id}"})


# ---- copies / fill the plate (adapt/copies.py). Nothing is sliced and nothing is sent to a printer. ------------------
async def _copies_bed(request: web.Request, ctx: Context, pid: str) -> copies_mod.Bed | None:
    """The printer's plate for laying out copies: the machine profile Orca will slice against (so what fits here is what
    fits in the slice), else the size the printer or the catalogue gives. None when neither knows."""
    return (await _printer_bed(ctx, pid))[0]


async def _printer_bed(ctx: Context, pid: str) -> tuple[copies_mod.Bed | None, float | None]:
    """(the plate, as `_copies_bed` describes it; the printable HEIGHT in mm or None). The height comes only from the
    machine profile Orca slices against (`printable_height`); the catalogue and the printers do not record one, so a
    printer without a profile has an unknown height, never a guessed one."""
    e = ctx.manager.entries.get(pid)
    if e is None:
        return None, None
    name = e.get("name") or pid
    try:
        if ctx.slicer is None:
            ctx.slicer = SlicerService()
        slicer = ctx.slicer
        # Only the machines: the plate needs nothing else, and listing every process and filament preset too cost each
        # "how many fit" about 100 ms of pure Python per printer, all printers at once.
        machines = await asyncio.to_thread(slicer.profiles().machines_for, e)
        v, mname, _note = adapt_plan.choose_machine({"machine": machines}, None, await _fitted_nozzles(ctx, pid), name)
        machine = await asyncio.to_thread(slicer.profiles().resolve, v, "machine", mname)
        bed = copies_mod.bed_from_settings(machine.settings, name)
        if bed is not None:
            h = copies_mod._num(machine.settings.get("printable_height"), 0.0)
            return bed, (h if h > 0 else None)
    except Exception as ex:                      # no profile for this printer: fall through to the plain size
        log.info("no slicer bed for %s (%s: %s); using its recorded size", pid, type(ex).__name__, ex)
    drv = ctx.manager.get_driver(pid)
    size = None
    if drv is not None:
        try:
            size = await asyncio.wait_for(drv.bed_size(), 5.0)
        except asyncio.CancelledError:
            raise
        except Exception:
            size = None
    size = size or catalogue.bed_mm(e.get("family", ""), e.get("brand") or None, e.get("model") or None)
    return (copies_mod.bed_from_size(float(size[0]), float(size[1]), name) if size else None), None


async def adapt_copies(request: web.Request) -> web.Response:
    """`{count: N}` or `{fill: true}`, on either `adapt_job` (a file the customer was shown prepared: the file the later
    slice uses is swapped for the one with the copies) or `path` + `printer` (any 3MF or STL on the hub: a new 3MF is
    written and its path returned). Optional `gap_mm`, and `scale` (a factor of the file's own size, default 1: the copies are
    written at that size, which is how "Prepare 9 at 90%" from the size table is made). `count: 1` on a job puts the plate back as prepared. Never slices."""
    body, err = await _json_body(request)
    if err is not None:
        return err
    count, fill = body.get("count"), body.get("fill", False)
    if not isinstance(fill, bool):
        return jerr(422, "fill must be true or false.")
    if fill == (count is not None):
        return jerr(422, "Say how many copies, or ask to fill the plate.", 'Send {"count": 9} or {"fill": true}.')
    if count is not None and (isinstance(count, bool) or not isinstance(count, int) or count < 1):
        return jerr(422, "The number of copies has to be a whole number, one or more.")
    gap = body.get("gap_mm")
    if gap is not None and (isinstance(gap, bool) or not isinstance(gap, (int, float)) or not 0 <= gap <= 100):
        return jerr(422, "gap_mm is the space between copies, from 0 to 100 millimetres.")
    scale = body.get("scale", 1.0)
    if isinstance(scale, bool) or not isinstance(scale, (int, float)) or not 0.05 <= scale <= 20:
        return jerr(422, "scale is a factor between 0.05 and 20 (1 is the file's own size).")
    scale = float(scale)
    ctx: Context = request.app[CTX]
    job_id = body.get("adapt_job")
    try:
        if job_id is not None:
            res = await _adapt(request).set_copies(str(job_id), count, gap_mm=gap, scale=scale)
            if res is None:
                return jerr(404, "That prepared file is not available any more.", "Prepare it again, then add copies.")
            return web.json_response(res)
        path, err = _model_path(body, (".3mf", ".stl"))
        if err is not None:
            return err
        pid = body.get("printer")
        if not isinstance(pid, str) or not pid:
            return jerr(422, "printer is required.", "Say which printer's plate to fill.")
        if pid not in ctx.manager.entries:
            return jerr(404, "No such printer.")
        bed = await _copies_bed(request, ctx, pid)
        if bed is None:
            return jerr(422, "I do not know how big this printer's bed is, so I cannot say how many copies fit.",
                        "Update the hub or add the printer's bed size, then try again.")
        dst = copies_mod.new_folder() / f"{Path(path).stem}-copies.3mf"
        res = await asyncio.to_thread(copies_mod.make_copies, path, dst, bed, count, gap_mm=gap, scale=scale)
        return web.json_response(res)
    except copies_mod.CopiesError as e:
        return jerr(422, e.reason, e.fix, **e.extra)


def _kept_prints_of(ctx: Context, path: str) -> list[dict[str, Any]]:
    """Prints the hub kept whose model is this file (``print_files`` links each print to the Library model it was made
    from): [{printer_id, path}] of their G-code. The size check in ``fits.evidence`` decides which really are this
    model at this scale."""
    entry = ctx.library.entry_for_path(path)
    if entry is None:
        return []
    out: list[dict[str, Any]] = []
    for r in _print_files(ctx).records():
        if r.get("source_id") != entry.get("id") or r.get("state") != print_files_mod.KEPT or not r.get("gcode_id"):
            continue
        g = ctx.library.entry(r["gcode_id"])
        p = ctx.library.file_path(g) if g else None
        if p is not None and p.suffix.lower() in print_files_mod.GCODE_SUFFIXES and p.is_file():
            out.append({"printer_id": r["printer_id"], "path": str(p), "scale": r.get("source_scale")})
    return out


async def adapt_fits(request: web.Request) -> web.Response:
    """How many copies of a model fit on each printer, where they go, and (only from evidence) how long and heavy the
    full plate is. READ-ONLY: nothing is written, sliced or sent. `path` (a 3MF or STL on the hub) and optionally
    `printers` (ids; default every printer), `gap_mm`, `scale` (a preview factor; the file is not changed). Or
    `adapt_job` for a prepared file, answered for the printer it was prepared for. See adapt/fits.py."""
    body, err = await _json_body(request)
    if err is not None:
        return err
    ctx: Context = request.app[CTX]
    gap = body.get("gap_mm")
    if gap is not None and (isinstance(gap, bool) or not isinstance(gap, (int, float)) or not 0 <= gap <= 100):
        return jerr(422, "gap_mm is the space between copies, from 0 to 100 millimetres.")
    scale = body.get("scale", 1.0)
    if isinstance(scale, bool) or not isinstance(scale, (int, float)) or not 0.05 <= scale <= 20:
        return jerr(422, "scale is a factor between 0.05 and 20 (1 is the file's own size).")
    job_id = body.get("adapt_job")
    cfg: dict[str, Any] | None = None
    if job_id is not None:
        job = _adapt(request).jobs.get(str(job_id))
        st = getattr(getattr(job, "result", None), "_stage", None) if job else None
        if st is None:
            return jerr(404, "That prepared file is not available any more.", "Prepare it again.")
        path = str(getattr(st, "copies_base", None) or st.adapted)
        cfg = st.out_cfg
        bed = copies_mod.bed_from_settings(st.choice.machine.settings, st.target.name)
        targets = [fits_mod.Target(st.target.id, st.target.name, bed)]
    else:
        path, err = _model_path(body, (".3mf", ".stl"))
        if err is not None:
            return err
        want = body.get("printers")
        if want is not None and not (isinstance(want, list) and all(isinstance(x, str) for x in want)):
            return jerr(422, "printers is a list of printer ids.")
        ids = [p for p in ctx.manager.entries if want is None or p in want]
        beds = await asyncio.gather(*(_copies_bed(request, ctx, pid) for pid in ids))   # an offline one costs 5 s, once
        targets = [fits_mod.Target(pid, ctx.manager.entries[pid].get("name") or pid, b) for pid, b in zip(ids, beds)]
    try:
        kept_list = await asyncio.to_thread(_kept_prints_of, ctx, str(path)) if job_id is None else []
        # Kept per exact question and worked out in a child process: see fits_cache (15.8 s cold, 3.3 s warm, and
        # every other request stalled behind it, before).
        res = await asyncio.to_thread(fits_cache.answer, Path(str(path)), targets, cfg=cfg, gap_mm=gap,
                                      scale=float(scale), kept_list=kept_list)
    except copies_mod.CopiesError as e:
        return jerr(422, e.reason, e.fix, **e.extra)
    return web.json_response(res)


# ---- size vs how many fit (adapt/sizes.py). Read-only: nothing is written to a printer or kept from the slices. ------
async def _size_target(request: web.Request, body: dict[str, Any]) -> tuple[Any, web.Response | None]:
    ctx: Context = request.app[CTX]
    pid = body.get("printer")
    if not isinstance(pid, str) or not pid:
        return None, jerr(422, "printer is required.", "Say which printer's plate to count on.")
    if pid not in ctx.manager.entries:
        return None, jerr(404, "No such printer.")
    bed = await _copies_bed(request, ctx, pid)
    return fits_mod.Target(pid, ctx.manager.entries[pid].get("name") or pid, bed), None


async def adapt_size_table(request: web.Request) -> web.Response:
    """`{path, printer, scales?, gap_mm?, scale?}`: for each size, how many copies fit on that printer's plate (rotation
    allowed, keep-out zones respected: the same packer as `/v1/adapt/fits`), cached by file content, plate and size. Ask for
    a few sizes at a time to fill a table as the answers arrive; `insight` is the one-line summary of the rows asked for."""
    body, err = await _json_body(request)
    if err is not None:
        return err
    path, err = _model_path(body, (".3mf", ".stl"))
    if err is not None:
        return err
    current = body.get("scale", 1.0)
    if isinstance(current, bool) or not isinstance(current, (int, float)) or not 0.05 <= current <= 20:
        return jerr(422, "scale is a factor between 0.05 and 20 (1 is the file's own size).")
    try:
        scales = sizes_mod.validate_scales(body["scales"]) if "scales" in body else sizes_mod.default_scales(current)
    except ValueError as e:
        return jerr(422, str(e))
    gap = body.get("gap_mm")
    if gap is not None and (isinstance(gap, bool) or not isinstance(gap, (int, float)) or not 0 <= gap <= 100):
        return jerr(422, "gap_mm is the space between copies, from 0 to 100 millimetres.")
    target, err = await _size_target(request, body)
    if err is not None:
        return err
    try:
        res = await asyncio.to_thread(sizes_mod.counts, Path(path), target, scales, gap_mm=gap)
    except copies_mod.CopiesError as e:
        return jerr(422, e.reason, e.fix, **e.extra)
    res["scale"] = round(float(current), 4)
    res["insight"] = sizes_mod.insight(res["rows"], round(float(current), 4)) if res.get("rows") else ""
    return web.json_response(res)


def _sizes(ctx: Context) -> "sizes_mod.Estimator":
    est = getattr(ctx, "size_estimator", None)
    if est is None:
        est = sizes_mod.Estimator()
        ctx.size_estimator = est                  # a plain attribute: Context is an ordinary dataclass
    return est


async def adapt_size_estimate(request: web.Request) -> web.Response:
    """`{path, printer, scale, scales}`: about how long and how heavy ONE piece is at each size, from the slicer's own
    numbers (a one-piece slice at the current size and at a smaller one, 70% of it or the first of 80%/60% Orca accepts, run in the background, nothing kept) and corrected
    against the prints the hub kept of this model. Answers at once with what is known; `state` is "running" until the slices
    finish, so ask again until it says "done" or "failed". Never sent to a printer."""
    body, err = await _json_body(request)
    if err is not None:
        return err
    path, err = _model_path(body, (".3mf", ".stl"))
    if err is not None:
        return err
    ctx: Context = request.app[CTX]
    current = body.get("scale", 1.0)
    if isinstance(current, bool) or not isinstance(current, (int, float)) or not 0.05 <= current <= 20:
        return jerr(422, "scale is a factor between 0.05 and 20 (1 is the file's own size).")
    try:
        scales = sizes_mod.validate_scales(body["scales"]) if "scales" in body else sizes_mod.default_scales(current)
    except ValueError as e:
        return jerr(422, str(e))
    pid = body.get("printer")
    if not isinstance(pid, str) or pid not in ctx.manager.entries:
        return jerr(404, "No such printer.")
    entry = ctx.manager.entries[pid]
    name = entry.get("name") or pid
    current = round(float(current), 4)
    est = _sizes(ctx)
    # THE PROFILE the one-piece slice uses: the printer's own standard quality, PLA. Resolved once; its names key the cache.
    machine = process = fil = store = None
    why_not = ""
    try:
        if ctx.slicer is None:
            ctx.slicer = SlicerService()
        slicer = ctx.slicer
        store = slicer.profiles()
        presets = await asyncio.to_thread(store.presets_for, entry)
        fitted = await _fitted_nozzles(ctx, pid)

        def pick():
            t = adapt_plan.resolve_target(store, presets, None, fitted, name)
            return t.machine, t.process, adapt_plan.choose_filament(store, presets, t.machine, "PLA", None)
        machine, process, fil = await asyncio.to_thread(pick)
    except Exception as e:                                  # noqa: BLE001  no profile: counts still work, only the estimate waits
        why_not = f"I have no slicing profile for the {name}, so there is no slicer estimate for it."
        log.info("size estimate: no profile for %s (%s: %s)", pid, type(e).__name__, e)
    profile = f"{machine.name}|{process.name}|{fil.name}" if machine is not None else "none"
    state, message, slices = "failed", why_not, []
    centre = (0.0, 0.0)
    try:
        x0, y0, x1, y1 = packing_mod.bbox(copies_mod.bed_from_settings(machine.settings, name).poly) if machine is not None else (0, 0, 0, 0)
        centre = ((x0 + x1) / 2.0, (y0 + y1) / 2.0)
    except Exception:                          # noqa: BLE001  no readable plate shape: the origin, as before
        pass
    mp = Path(path)
    if machine is not None:
        async def slice_one(stl: Path, s: float):
            work = slicer_runner.jobs_root() / f"size-{uuid.uuid4().hex[:10]}"
            try:
                async with slicer._sem:                    # one slice at a time, shared with every real slice
                    res = await slicer._slice(stl, machine, process, [fil], {}, {"scale": s, "arrange": False, "ensure_on_bed": True},
                                              store=store, workdir=work, orca_path=slicer.orca_path,
                                              timeout_s=sizes_mod.SLICE_TIMEOUT_S, on_progress=None)
                if not res.ok:
                    return None
                return sizes_mod.SliceTotals(res.filament_g, res.predicted_time_s, profile)
            finally:
                shutil.rmtree(work, ignore_errors=True)
        job = est.start(mp, pid, profile, current, slice_one, centre)
        state, message = job.state, job.message
        slices = list(job.anchors) or est.cached(mp, pid, profile, current)
    try:
        src = await asyncio.to_thread(fits_mod.read_source, mp)
        per_set = len(src.footprints)
    except copies_mod.CopiesError as e:
        return jerr(422, e.reason, e.fix, **e.extra)
    names = {p: (ctx.manager.entries[p].get("name") or p) for p in ctx.manager.entries}
    kept = await asyncio.to_thread(_kept_prints_of, ctx, str(path))
    history = await asyncio.to_thread(sizes_mod.anchors_from_history, kept, pid, names, per_set)
    out = sizes_mod.estimate_rows(scales, slices, history)
    out.update({"ok": True, "state": state if machine is not None else "failed", "message": message,
                "printer_id": pid, "name": name, "profile": profile if machine is not None else None,
                "scale": current, "slice_count": len(slices), "history_count": len(history),
                "accuracy": sizes_mod.accuracy_sentence(out, bool(slices))})
    return web.json_response(out)


async def adapt_job(request: web.Request) -> web.Response:
    job = _adapt(request).jobs.get(request.match_info["id"])
    return web.json_response(job.to_dict()) if job else jerr(404, "No such adapt job.")



# ---- model sites, native (docs/HUB-API-CONTRACT.md, "Model sites, native") ------------------------------------
_SITE_NOZZLE_TTL_S = 600.0


def _sites(ctx: Context) -> SitesService:
    """Created on first use. His printers and loaded filament are read from what the hub already holds: the printer
    list, the drivers' own read-only reports (`nozzles()`, the status `materials`) and the filament reels. Nothing here
    sends a printer a command."""
    if ctx.sites is None:
        nozzles: dict[str, tuple[float, float | None]] = {}

        async def printers() -> list[dict[str, Any]]:
            out = []
            for e in list(ctx.manager.entries.values()):
                pid = e["id"]
                hit = nozzles.get(pid)
                if hit is None or hit[0] < time.time():
                    nz = None
                    drv = ctx.manager.get_driver(pid)
                    if drv is not None:
                        try:
                            got = await asyncio.wait_for(drv.nozzles(), 3)
                            nz = float(got[0]) if got else None
                        except Exception:   # noqa: BLE001 - unknown nozzle is "unknown", never a guess
                            nz = None
                    hit = (time.time() + _SITE_NOZZLE_TTL_S, nz)
                    nozzles[pid] = hit
                out.append({"id": pid, "name": e.get("name") or pid, "brand": e.get("brand") or "",
                            "model": e.get("model") or "", "nozzle_mm": hit[1]})
            return out

        async def filaments() -> list[dict[str, Any]]:
            out: list[dict[str, Any]] = []
            reported: set[str] = set()
            for pid in list(ctx.manager.entries):
                if ctx.manager.get_driver(pid) is None:
                    continue
                try:
                    raw = await asyncio.wait_for(ctx.manager.live_raw(pid), 3)
                except Exception:   # noqa: BLE001 - a printer that is away just contributes nothing
                    continue
                for m in raw.get("materials") or []:
                    if isinstance(m, dict) and m.get("type"):
                        out.append({"material": str(m["type"]), "colour": m.get("colour_hex"), "printer_id": pid})
                        reported.add(pid)
            try:
                doc = (ctx.filament.store if ctx.filament is not None else FilamentStore()).read()
            except FilamentError:
                return out
            reels = {r.get("id"): r for r in doc.get("reels") or [] if isinstance(r, dict)}
            for pid, slots in (doc.get("assignments") or {}).items():
                if pid in reported or pid not in ctx.manager.entries:
                    continue                       # the printer's own report wins over our bookkeeping
                for a in (slots or {}).values():
                    r = reels.get((a or {}).get("reel_id"))
                    if r and r.get("material") and r.get("state") != "retired":
                        out.append({"material": str(r["material"]), "colour": r.get("colour_hex"), "printer_id": pid})
            return out

        beds_cache: list[Any] = [0.0, None]

        async def beds() -> list[dict[str, Any]]:
            """His printers' plates and printable heights (`_printer_bed`: the slicer profile, else the printer or the
            catalogue), remembered for 10 minutes: resolving a profile costs a second or two per printer."""
            if beds_cache[1] is None or beds_cache[0] < time.time():
                ids = list(ctx.manager.entries)
                got = await asyncio.gather(*(_printer_bed(ctx, pid) for pid in ids))
                beds_cache[1] = [{"printer_id": pid, "name": ctx.manager.entries[pid].get("name") or pid, "bed": b, "height_mm": h}
                                 for pid, (b, h) in zip(ids, got)]
                beds_cache[0] = time.time() + _SITE_NOZZLE_TTL_S
            return beds_cache[1]

        ctx.sites = SitesService(paths.data_dir(), printers=printers, filaments=filaments, beds=beds)
    return ctx.sites


async def _sites_answer(call: Any, status: int = 200) -> web.Response:
    try:
        return web.json_response(await call, status=status)
    except FetchViaClient as e:
        return web.json_response(e.payload, status=409)
    except SiteRefused as e:
        return web.json_response(e.body(), status=e.status)


async def sites_list(request: web.Request) -> web.Response:
    return await _sites_answer(_sites(request.app[CTX]).sites())


async def sites_recent(request: web.Request) -> web.Response:
    return web.json_response(await asyncio.to_thread(_sites(request.app[CTX]).recent_cards))


async def sites_browse(request: web.Request) -> web.Response:
    return await _sites_answer(_sites(request.app[CTX]).browse(request.match_info["site"]))


async def sites_models(request: web.Request) -> web.Response:
    return await _sites_answer(_sites(request.app[CTX]).models(request.match_info["site"], dict(request.query)))


async def sites_model(request: web.Request) -> web.Response:
    return await _sites_answer(_sites(request.app[CTX]).model(request.match_info["site"], request.match_info["id"]))


async def sites_comments(request: web.Request) -> web.Response:
    return await _sites_answer(_sites(request.app[CTX]).comments(request.match_info["site"], request.match_info["id"],
                                                                 request.query.get("cursor", "")))


async def sites_fits(request: web.Request) -> web.Response:
    """Does this model fit each of HIS printers? READ-ONLY for the printers: it reads their plates, never sends them
    anything. Printables measures the model's own file (downloaded once, cached); MakerWorld bounds it by each profile's
    printer. See sites/fit.py."""
    return await _sites_answer(_sites(request.app[CTX]).fits(request.match_info["site"], request.match_info["id"]))


async def sites_measure(request: web.Request) -> web.Response:
    """Fetch (politely, once) and keep the file of a site model that is NOT in the Library yet, and answer its hub `path`, so
    `POST /v1/adapt/fits` can say how many fit. Reads and writes only the hub's own measured-file cache: nothing is added to
    the Library, sliced or sent to a printer. Body (all optional): `file_id` (a Printables file), `profile_id` (a MakerWorld
    print profile) and `download_url` (MakerWorld's signed link, which only the signed-in app can fetch). 409
    `fetch_via_client` when MakerWorld needs that link; 422 in plain words when the model has no file that can be measured."""
    ctx: Context = request.app[CTX]
    body: dict[str, Any] = {}
    if request.can_read_body:
        got = await _sites_json(request)
        if isinstance(got, web.Response):
            return got
        body = got
    return await _sites_answer(_sites(ctx).measure_file(
        request.match_info["site"], request.match_info["id"], file_id=str(body.get("file_id") or ""),
        profile_id=str(body.get("profile_id") or ""), download_url=str(body.get("download_url") or ""), lib=ctx.library))


async def sites_designer(request: web.Request) -> web.Response:
    return await _sites_answer(_sites(request.app[CTX]).designer(request.match_info["site"], request.match_info["id"],
                                                                 request.query.get("cursor", "")))


async def sites_mine(request: web.Request) -> web.Response:
    return await _sites_answer(_sites(request.app[CTX]).mine(request.match_info["site"], request.match_info["which"],
                                                             request.query.get("cursor", ""), request.query.get("collection", "")))


async def _sites_json(request: web.Request) -> dict[str, Any] | web.Response:
    try:
        body = await request.json()
    except ValueError:
        return jerr(422, "The request was not valid JSON.")
    if not isinstance(body, dict):
        return jerr(422, "The request must be an object.")
    return body


async def sites_normalise(request: web.Request) -> web.Response:
    body = await _sites_json(request)
    if isinstance(body, web.Response):
        return body
    return await _sites_answer(_sites(request.app[CTX]).normalise(request.match_info["site"], str(body.get("kind") or ""),
                                                                  body.get("payload"), body.get("context")))


#: Sites a connected app can make signed requests for on the chat's behalf (`sites/client_fetch.py`).
CLIENT_FETCH_SITES = frozenset({"makerworld"})


async def sites_client_fetch_next(request: web.Request) -> web.Response:
    """A connected app's long-poll for the chat's hand-over: the next `fetch_via_client` instruction it should make in its
    own signed-in session, or 204 after `wait` seconds. Only the sites in `CLIENT_FETCH_SITES` are handed over."""
    asked = {s.strip() for s in request.query.get("sites", "").split(",") if s.strip()}
    sites = frozenset(asked & CLIENT_FETCH_SITES)
    if not sites:
        return jerr(422, "Say which sites this app can fetch for.", "Pass sites=makerworld.")
    try:
        wait = float(request.query.get("wait", "25"))
    except ValueError:
        wait = 25.0
    job = await _sites(request.app[CTX]).client_fetch.next(sites, wait)
    return web.json_response(job) if job is not None else web.Response(status=204)


async def sites_client_fetch_answer(request: web.Request) -> web.Response:
    """The app's raw answer to one hand-over job: `{status, type, text}` from the site, or `{error}` in words."""
    body = await _sites_json(request)
    if isinstance(body, web.Response):
        return body
    try:
        status = int(body.get("status") or 0)
    except (TypeError, ValueError):
        status = 0
    answer = {"status": status, "type": str(body.get("type") or ""), "text": str(body.get("text") or ""),
              "error": body.get("error")}
    if not _sites(request.app[CTX]).client_fetch.answer(request.match_info["id"], answer):
        return jerr(404, "That request is no longer waiting.", "Nothing to do: the chat has already moved on.")
    return web.json_response({"ok": True})


async def sites_add(request: web.Request) -> web.Response:
    """Download one file from a site into the Library, through the same `LibraryStore.add` as the share sheet. 201 with
    the new item; 200 with the one already added. It never slices: the client opens Make on the item."""
    ctx: Context = request.app[CTX]
    body = await _sites_json(request)
    if isinstance(body, web.Response):
        return body
    try:
        view, created = await _sites(ctx).add(request.match_info["site"], request.match_info["id"], body, ctx.library)
    except FetchViaClient as e:
        return web.json_response(e.payload, status=409)
    except SiteRefused as e:
        return web.json_response(e.body(), status=e.status)
    if created and view.get("path"):
        try:
            await asyncio.to_thread(_folder(ctx).touch, view["path"])    # a download is work: Recent files
        except FolderError:
            pass       # the model is added; only its place in Recent files is missing
    return web.json_response({"item": view}, status=201 if created else 200)


async def _sites_close(app: web.Application) -> None:
    ctx = app[CTX]
    if ctx.sites is not None:
        await ctx.sites.close()


# ---- library (docs/HUB-API-CONTRACT.md, "Library") ------------------------------------------------------------
def _library_fail(e: LibraryError) -> web.Response:
    return jerr(e.status, e.reason, e.fix)


async def library_list(request: web.Request) -> web.Response:
    """Every model the customer added plus every CAD design. An empty Library is `{"items": []}` with 200; a Library
    that cannot be read is an error, so the app can tell "nothing here" from "could not look"."""
    ctx: Context = request.app[CTX]
    try:
        items = ctx.library.list_models(include_printed=request.query.get("include") == "printed")
    except LibraryError as e:
        return _library_fail(e)
    # The CAD service keeps its designs in `<data>/cad/designs` (CadService: root / "designs"); this read `<data>/cad`
    # itself until then, so no saved design was ever listed in the Library on any app.
    items += design_items((ctx.cad.store if ctx.cad else DesignStore(paths.data_dir() / "cad" / "designs")).summaries())
    return web.json_response({"items": items})


async def library_add(request: web.Request) -> web.Response:
    """Multipart: a `metadata` JSON part, then a `file` part for a file (none for a bookmark). The file is streamed
    to disk, never held in memory. The same `client_id` twice returns the first entry."""
    ctx: Context = request.app[CTX]
    if not request.content_type.startswith("multipart/"):
        return jerr(415, "Send the model as multipart/form-data.", "Parts: metadata (JSON), then file.")
    lib = ctx.library
    meta: dict[str, Any] | None = None
    staged: Path | None = None
    part_name: str | None = None
    try:
        reader = await request.multipart()
        while (part := await reader.next()) is not None:
            if part.name == "metadata":
                raw = await part.read(decode=False)
                if len(raw) > 65536:
                    return jerr(422, "The model's details were too large.")
                try:
                    meta = json.loads(raw)
                except ValueError:
                    return jerr(422, "The model's details were not valid JSON.")
                if not isinstance(meta, dict):
                    return jerr(422, "The model's details must be an object.")
            elif part.name == "file" and staged is None:
                part_name = part.filename
                staged = lib.staging_dir() / f"{time.time_ns()}.part"
                with staged.open("wb") as out:
                    while chunk := await part.read_chunk(1 << 20):
                        out.write(chunk)
            else:
                await part.release()
        if meta is None:
            return jerr(422, "The request had no metadata part.", "Send metadata (JSON) as the first part.")
        try:
            view, created = lib.add(meta, staged, part_name)
        except LibraryError as e:
            return _library_fail(e)
        if created and view.get("path"):
            try:
                await asyncio.to_thread(_folder(ctx).touch, view["path"])    # a download is work: Recent files
            except FolderError:
                pass       # the model is added; only its place in Recent files is missing
        return web.json_response(view, status=201 if created else 200)
    except (ValueError, OSError) as e:
        return jerr(400, "The upload could not be read.", "Try adding the model again.", detail=str(e))
    finally:
        lib.discard(staged)     # a no-op once the file has been moved into the Library


# ---- the PrinterPilot folder (docs/HUB-API-CONTRACT.md, "The PrinterPilot folder") ----------------------------
def _folder(ctx: Context) -> PrinterPilotFolder:
    if ctx.folder is None:
        ctx.folder = PrinterPilotFolder(ctx.files, ctx.library)
    return ctx.folder


def _folder_fail(e: FolderError) -> web.Response:
    return jerr(e.status, e.reason, e.fix)


async def _folder_body(request: web.Request) -> dict[str, Any] | web.Response:
    try:
        body = await request.json()
    except ValueError:
        return jerr(422, "The request was not valid JSON.", 'Send {"path": "/absolute/path"}.')
    if not isinstance(body, dict):
        return jerr(422, "The request must be an object.", 'Send {"path": "/absolute/path"}.')
    return body


async def folder_info(request: web.Request) -> web.Response:
    ctx: Context = request.app[CTX]
    try:
        return web.json_response(await asyncio.to_thread(_folder(ctx).info))
    except FolderError as e:
        return _folder_fail(e)


async def folder_open(request: web.Request) -> web.Response:
    ctx: Context = request.app[CTX]
    body = await _folder_body(request)
    if isinstance(body, web.Response):
        return body
    try:
        return web.json_response(await asyncio.to_thread(_folder(ctx).open, body.get("path")))
    except FolderError as e:
        return _folder_fail(e)


async def folder_choose(request: web.Request) -> web.Response:
    ctx: Context = request.app[CTX]
    body = await _folder_body(request)
    if isinstance(body, web.Response):
        return body
    try:
        return web.json_response(await asyncio.to_thread(_folder(ctx).choose, body.get("path"), body.get("choice")))
    except FolderError as e:
        return _folder_fail(e)


async def folder_forget(request: web.Request) -> web.Response:
    ctx: Context = request.app[CTX]
    body = await _folder_body(request)
    if isinstance(body, web.Response):
        return body
    try:
        return web.json_response(await asyncio.to_thread(_folder(ctx).forget, body.get("path")))
    except FolderError as e:
        return _folder_fail(e)


async def folder_choices(request: web.Request) -> web.Response:
    ctx: Context = request.app[CTX]
    try:
        return web.json_response({"choices": await asyncio.to_thread(_folder(ctx).choices)})
    except FolderError as e:
        return _folder_fail(e)


async def folder_recents(request: web.Request) -> web.Response:
    ctx: Context = request.app[CTX]
    try:
        return web.json_response({"items": await asyncio.to_thread(_folder(ctx).recents)})
    except FolderError as e:
        return _folder_fail(e)
# ---- Meshy: make a model on the customer's OWN Meshy subscription (docs/HUB-API-CONTRACT.md, "Meshy") ---------
def _meshy(request: web.Request) -> MeshyService:
    ctx: Context = request.app[CTX]
    if ctx.meshy is None:
        def bed(pid: str | None):
            entry = ctx.manager.entries.get(pid) if pid else None
            return _cad(request).bed_for({**entry, "id": pid} if entry else None)
        ctx.meshy = MeshyService(library=ctx.library, bed_lookup=bed)
    return ctx.meshy


def _meshy_fail(e: MeshyError) -> web.Response:
    return jerr(e.status, e.reason, e.fix, meshy_said=e.meshy_said)


async def meshy_key_get(request: web.Request) -> web.Response:
    """Whether a key is stored. The key itself is never returned, by this or any route."""
    return web.json_response({"stored": _meshy(request).keys.stored()})


async def meshy_key_put(request: web.Request) -> web.Response:
    body, err = await _json_body(request)
    if err is not None:
        return err
    try:
        return web.json_response(await _meshy(request).set_key(body.get("key")))
    except MeshyError as e:
        return _meshy_fail(e)


async def meshy_key_delete(request: web.Request) -> web.Response:
    _meshy(request).keys.clear()
    return web.json_response({"stored": False})


async def meshy_generate(request: web.Request) -> web.Response:
    body, err = await _json_body(request)
    if err is not None:
        return err
    pid = body.get("printer")
    if pid is not None and (not isinstance(pid, str) or pid not in request.app[CTX].manager.entries):
        return jerr(404, "No such printer.", "Leave printer out, or pass the id of a paired printer.")
    try:
        job, created = _meshy(request).start(body.get("prompt"), pid)
    except MeshyError as e:
        return _meshy_fail(e)
    return web.json_response(job.to_dict(), status=202 if created else 200,
                             headers={"Location": f"/v1/meshy/jobs/{job.id}"})


async def meshy_job(request: web.Request) -> web.Response:
    job = _meshy(request).get(request.match_info["id"])
    return web.json_response(job.to_dict()) if job else jerr(404, "No such Meshy job.", "It may be older than the hub keeps.")


async def meshy_jobs(request: web.Request) -> web.Response:
    svc = _meshy(request)
    # `available`: a Meshy key is stored on this hub, so a generate can run. A yes/no from the hub's own store; the key is
    # never in it. Additive: the phone reads only `jobs`. It lets a client show the Meshy door without naming the key route.
    return web.json_response({"jobs": [j.to_dict() for j in svc.recent()], "available": svc.keys.stored()})


def _folder_files(ctx: Context) -> dict[str, Any]:
    """The folder listing, with every file's last print attached.

    The two facts come from two places and this is where they meet: the FOLDER is read from the disk, and LAST
    PRINTED from the print ledger, matched by file name because `model_ref` and `gcode_sha256` are never written
    (see `last_printed`). `prints_from_ledger` swallows a ledger failure deliberately -- a print history that
    cannot be read must cost the dates, never the list of files.
    """
    listing = _folder(ctx).files()
    names = [i["name"] for i in listing["items"]]
    printed = last_printed.attribute(names, last_printed.prints_from_ledger(ctx.ledger))
    for item in listing["items"]:
        item["last_printed"] = printed.get(item["name"])
    return listing


def _folder_verdicts(ctx: Context, listing: dict[str, Any], fits: dict[str, dict[str, Any]] | None = None
                     ) -> tuple[dict[str, Any], dict[str, Any]]:
    """Attach `verdict` to every file: the plain-English note on whether it is the good one (`file_verdict`).

    Returns the facts it read too, so the caller can ask the filament service about the files worth asking about
    without reading them a second time. This can never lose the list: any failure inside leaves every `verdict`
    `None`, which the phone draws as no note at all -- the same as a file nothing is known about.
    """
    items = listing["items"]
    facts: dict[str, Any] = {}
    try:
        for it in items:
            facts[it["name"]] = file_facts.read_facts(it["path"])
        printers = list(ctx.manager.entries.values())
        prints = last_printed.attribute_all([i["name"] for i in items], last_printed.records_from_ledger(ctx.ledger))
        verdicts = file_verdict.build_verdicts(items, facts, prints, printers, fits)
    except Exception:                                    # noqa: BLE001 - never lose the list for a note about it
        log.exception("could not work out which files are the good ones")
        verdicts, facts = {}, facts
    for it in items:
        it["verdict"] = verdicts.get(it["name"])
    return verdicts, facts


async def _fits_for_folder(ctx: Context, listing: dict[str, Any], facts: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """`filament.fit` for the sliced files worth asking about. Bounded in count and in time: a list must never wait
    on a printer. Anything that fails is simply absent, and an absent answer is no sentence."""
    svc = ctx.filament
    if svc is None:
        return {}
    try:
        cands = file_verdict.fit_candidates(listing["items"], facts, list(ctx.manager.entries.values()))
    except Exception:                                    # noqa: BLE001
        return {}

    async def one(name: str, printer: dict[str, Any], f: Any) -> tuple[str, dict[str, Any] | None]:
        try:
            mm = list(f.filament_mm or ())
            ask = {"need_mm_per_tool": mm} if len(mm) > 1 else {"need_mm": float(mm[0])}
            return name, await svc.fit(str(printer["id"]), **ask)
        except Exception:                                # noqa: BLE001 - a reel record is never worth the list
            return name, None

    try:
        done = await asyncio.wait_for(asyncio.gather(*(one(*c) for c in cands)), timeout=4.0)
    except asyncio.TimeoutError:
        return {}
    return {n: d for n, d in done if d}


async def folder_files(request: web.Request) -> web.Response:
    ctx: Context = request.app[CTX]
    try:
        listing = await asyncio.to_thread(_folder_files, ctx)
    except FolderError as e:
        return _folder_fail(e)
    _, facts = await asyncio.to_thread(_folder_verdicts, ctx, listing)
    fits = await _fits_for_folder(ctx, listing, facts)
    if fits:
        await asyncio.to_thread(_folder_verdicts, ctx, listing, fits)
    return web.json_response(listing)


async def file_thumbnail(request: web.Request) -> web.Response:
    """The picture a slicer embedded in this model file.

    Takes any model file the browser can reach, not only one in the PrinterPilot folder, because files appear on
    several screens and they should all be able to draw the same icon. Confinement is `FileBrowser.model_file`,
    exactly as for `/v1/files/content`.

    `404` means "this file carries no picture", which is an ordinary answer -- every STL, and any 3MF a slicer has not
    touched (2 of the user's 24). The caller draws its own icon for the kind of file it is; it must not show a gap. Cached
    hard: the picture inside a file cannot change without the file changing, and the phone re-asks when the listing shows a
    new `modified`.
    """
    ctx: Context = request.app[CTX]
    raw = request.query.get("path")
    prefer = thumbnails.PREFER_LARGE if request.query.get("size") == "large" else thumbnails.PREFER_SMALL
    try:
        path = Path(await asyncio.to_thread(_model_file, ctx, raw))
    except FileBrowseError as e:
        return jerr(e.status, e.reason, e.fix)
    plate_q = request.query.get("plate")
    if plate_q is not None:
        # ONE slicer plate's own picture (`Metadata/plate_<n>.png`): the plate strip on the model page of a multi-plate 3MF.
        if not plate_q.isdigit() or int(plate_q) < 1:
            return jerr(422, "plate must be a plate number: 1, 2, ...", "Leave it out for the file's own picture.")
        data = await asyncio.to_thread(thumbnails.extract, path, prefer, int(plate_q))
        if not data:
            return jerr(404, f"This file has no picture of plate {plate_q}.", "The model page draws its plate number instead.")
        return web.Response(body=data, content_type=thumbnails.content_type(data),
                            headers={"Cache-Control": "private, max-age=86400", "X-Preview-Source": "embedded"})
    return await _file_picture(ctx, path, prefer)


async def _file_picture(ctx: Context, path: Path, prefer: Any) -> web.Response:
    """The picture of one model file the hub can read: embedded, else its project's, else drawn (202 while drawn).

    A PLATE OF COPIES (every build item of a 3MF places the same object) answers its LARGE picture with one copy drawn close up,
    the slicer's plate picture inset (model_preview.render_closeup), the 12-slipper plate's picture. 202 while it is drawn; if it
    cannot be drawn, the slicer's picture as before."""
    if prefer == thumbnails.PREFER_LARGE and path.suffix.lower() == ".3mf" \
            and await asyncio.to_thread(preview3mf.copies_of_one, path) >= 2:
        svc = _previews(ctx)
        k = svc.closeup_key(path)
        if k is not None:
            data = await asyncio.to_thread(svc.cached_key, k)
            if data:
                return web.Response(body=data, content_type=thumbnails.content_type(data),
                                    headers={"Cache-Control": "private, max-age=86400", "X-Preview-Source": "drawn"})
            state = svc.ensure_closeup(path, k)
            if state == "ready":                    # it landed between the look above and this ask
                data = await asyncio.to_thread(svc.cached_key, k)
                if data:
                    return web.Response(body=data, content_type=thumbnails.content_type(data),
                                        headers={"Cache-Control": "private, max-age=86400", "X-Preview-Source": "drawn"})
            if state in ("rendering", "waiting"):
                return jerr(202, "The hub is drawing one copy close up, so its details show. Look again shortly."
                            if state == "rendering" else "Other pictures are being drawn first. This file's turn comes next.",
                            "Ask again in a little while.", preview=state)
    data = await asyncio.to_thread(thumbnails.extract, path, prefer)
    origin = "embedded"
    if not data and path.suffix.lower() in file_facts.GCODE_SUFFIXES + (".3mf", ".stl"):
        # A file with no picture of its own: for G-code the project it was sliced from, else (and for any STL or
        # unsliced 3MF) a drawing the hub makes. Neither is the slicer's picture, so the answer says which it is
        # (`X-Preview-Source`).
        svc = _previews(ctx)
        found = (await asyncio.to_thread(gcode_preview.from_source, path, prefer)
                 if path.suffix.lower() in file_facts.GCODE_SUFFIXES else None)
        if found:
            data, origin = found[0], "project"
        else:
            data = await asyncio.to_thread(svc.cached, path)
            origin = "drawn"
            if not data:
                state = svc.ensure(path)
                st = svc.state(path)
                if state == "waiting":
                    st = {"sentence": "Other pictures are being drawn first. This file's turn comes next."}
                # 202 = "not yet" (being drawn, or next in line); 404 = "there will be none". The app retries a
                # 202 with a growing delay and draws its kind icon for a 404.
                coming = state in ("rendering", "waiting")
                return jerr(202 if coming else 404, st["sentence"],
                            "Ask again in a little while." if coming else
                            "Its icon shows what kind of file it is. Slicing it adds a picture.", preview=state)
    if not data:
        return jerr(404, "That file does not have a picture inside it.",
                    "Slicing it adds one. Until then its icon shows what kind of file it is.")
    return web.Response(body=data, content_type=thumbnails.content_type(data),
                        headers={"Cache-Control": "private, max-age=86400", "X-Preview-Source": origin})


def _kept_pictures(ctx: Context) -> print_picture.Kept:
    if ctx.print_pics is None:
        ctx.print_pics = print_picture.Kept(paths.data_dir() / "print_pictures")
    return ctx.print_pics


#: A render of a FILE does not change while it prints, so once found it is remembered (in memory, bounded) for running
#: prints too, and a tile never changes picture between refreshes. Keyed (printer, file name, size).
RENDER_CACHE_MAX = 128
#: A printer's own copy is asked for in the BACKGROUND (one fetch per key), generously, and retried: a slow printer must
#: never turn a known render into a camera frame. Only after this many errors is it treated as "the printer cannot say".
PRINTER_THUMB_TIMEOUT_S = 20
PRINTER_THUMB_WAIT_S = 3
PRINTER_THUMB_MAX_ERRORS = 3
PRINTER_THUMB_RETRY_S = 30
#: A printer's copy that has NO thumbnail is remembered as such for this long, so the phone asking every few seconds
#: costs the printer one metadata read per file, not one per ask (U1 files carry no thumbnail at all).
PRINTER_NO_THUMB_TTL_S = 600
#: THE HUB DRAWS THE MODEL FROM THE PRINTER'S OWN COPY when that copy has no thumbnail and the Mac has no copy at all.
#: Measured: none of the 8 G-codes on a Snapmaker U1 carries a thumbnail (Moonraker lists none, and the first 400 KB of the
#: printing one hold no thumbnail block), so the printer cannot supply a picture and the phone showed a generic icon. The U1
#: served 20 MB in 6.4 s mid-print (about 3 MB/s), so its 321 MB job downloads in about two minutes. Bounded: only for a
#: print that is RUNNING (the file being printed, through the driver's own ``fetch_job_file``), one download at a time
#: hub-wide, a size ceiling, a free-disk floor, a few tries; the download is deleted once drawn and the drawing is kept,
#: keyed to the printer's copy (name, size, time).
PRINTER_DRAW_MAX_BYTES = 1024 * 1024 * 1024
PRINTER_DRAW_MIN_FREE_BYTES = 5 * 1024 * 1024 * 1024
PRINTER_DRAW_FETCH_TIMEOUT_S = 900
PRINTER_DRAW_MAX_ERRORS = 3
PRINTER_DRAW_RETRY_S = 120


class _RenderState:
    """Per-hub memory of renders found, and of the printer-thumbnail fetches in flight or failed."""

    def __init__(self) -> None:
        self.found: dict[tuple[str, str, str], print_picture.Picture] = {}
        self.tasks: dict[tuple[str, str, str], asyncio.Task] = {}
        self.errors: dict[tuple[str, str, str], tuple[int, float]] = {}
        self.ident: dict[tuple[str, str], dict[str, Any]] = {}       # (printer, file) -> the printer copy's size + time
        self.no_thumb: dict[tuple[str, str], float] = {}            # (printer, file) -> when its copy had no thumbnail
        self.drawings: dict[str, asyncio.Task] = {}                 # drawing key -> download + draw in flight
        self.draw_errors: dict[str, tuple[int, float]] = {}
        self.download_lock = asyncio.Lock()                         # one printer download at a time, hub-wide

    def remember(self, key, pic: print_picture.Picture) -> None:
        self.found.pop(key, None)
        self.found[key] = pic
        while len(self.found) > RENDER_CACHE_MAX:
            self.found.pop(next(iter(self.found)))


def _render_state(ctx: Context) -> _RenderState:
    if getattr(ctx, "render_state", None) is None:
        ctx.render_state = _RenderState()
    return ctx.render_state


async def _printer_copy(ctx: Context, printer_id: str, name: str, size: str, key) -> tuple[bytes | None, bool]:
    """(picture from the printer's own copy of the G-code, still_coming). Never blocks longer than PRINTER_THUMB_WAIT_S.
    ``still_coming`` is True while the fetch is in flight or is being retried after an error: the caller answers 202
    ("being fetched") and does NOT fall to a lesser picture."""
    d = ctx.manager.get_driver(printer_id)
    if d is None or not name.lower().endswith((".gcode", ".gco", ".gc")) or not hasattr(d, "file_thumbnail"):
        return None, False
    st = _render_state(ctx)
    fk = (printer_id, name)
    if time.time() - st.no_thumb.get(fk, -1e9) < PRINTER_NO_THUMB_TTL_S:
        return None, False                             # asked a moment ago: this copy has no thumbnail
    n_err, last = st.errors.get(key, (0, 0.0))
    task = st.tasks.get(key)
    if task is None or task.done():
        if n_err >= PRINTER_THUMB_MAX_ERRORS:
            return None, False                         # the printer cannot say; the next source stands in
        if n_err and time.time() - last < PRINTER_THUMB_RETRY_S:
            return None, True
        async def fetch():
            try:
                if hasattr(d, "file_picture"):
                    data, ident = await asyncio.wait_for(d.file_picture(name), PRINTER_THUMB_TIMEOUT_S)
                    if ident.get("size"):
                        st.ident[fk] = ident
                else:
                    data = await asyncio.wait_for(d.file_thumbnail(name), PRINTER_THUMB_TIMEOUT_S)
            except NotOnPrinter:                        # the printer ANSWERED: it has no such file. Retrying for ~60 s
                st.no_thumb[fk] = time.time()           # (3 errors, 30 s apart) left the tile "being fetched" for ever
                return None
            except Exception:                           # off, busy: counted, retried, then given up on
                st.errors[key] = (st.errors.get(key, (0, 0.0))[0] + 1, time.time())
                return None
            st.errors.pop(key, None)
            if not data:
                st.no_thumb[fk] = time.time()           # no error = the file simply has no thumbnail; remembered
            return data or None
        task = st.tasks[key] = asyncio.create_task(fetch())
    try:
        data = await asyncio.wait_for(asyncio.shield(task), PRINTER_THUMB_WAIT_S)
    except asyncio.TimeoutError:
        return None, True
    if data:
        return data, False
    return None, key in st.errors and st.errors[key][0] < PRINTER_THUMB_MAX_ERRORS


def _drawing_key(printer_id: str, name: str, ident: dict[str, Any]) -> str:
    import hashlib
    raw = f"{printer_id}|{name}|{ident.get('size')}|{ident.get('modified')}"
    return "printer-" + hashlib.sha1(raw.encode()).hexdigest()[:24]


async def _printer_drawing(ctx: Context, printer_id: str, name: str, running: bool) -> tuple[bytes | None, bool]:
    """(the hub's drawing of the printer's own copy of this G-code, still_coming). See ``PRINTER_DRAW_MAX_BYTES``.

    Only ever LOOKS for a drawing unless the print is running; a running one with no drawing yet starts one download
    of the file being printed (a read: Moonraker GET) and one drawing, in the background. ``still_coming`` is True
    while that is under way, so the caller answers 202 rather than a lesser picture."""
    d = ctx.manager.get_driver(printer_id)
    if d is None or not name.lower().endswith((".gcode", ".gco", ".gc")) or not hasattr(d, "fetch_job_file"):
        return None, False
    st = _render_state(ctx)
    ident = st.ident.get((printer_id, name))
    if not ident or not isinstance(ident.get("size"), (int, float)):
        return None, False                       # the printer has not said which copy this is: nothing to key by
    k = _drawing_key(printer_id, name, ident)
    svc = _previews(ctx)
    data = await asyncio.to_thread(svc.cached_key, k)
    if data:
        return data, False
    task = st.drawings.get(k)
    if task is not None and not task.done():
        return None, True
    if not running or await asyncio.to_thread(svc.failure_key, k):
        return None, False
    n_err, last = st.draw_errors.get(k, (0, 0.0))
    if n_err >= PRINTER_DRAW_MAX_ERRORS or ident["size"] > PRINTER_DRAW_MAX_BYTES:
        return None, False
    if n_err and time.time() - last < PRINTER_DRAW_RETRY_S:
        return None, True

    def failed(why: str) -> None:
        st.draw_errors[k] = (st.draw_errors.get(k, (0, 0.0))[0] + 1, time.time())
        log.info("drawing %s from %s's copy: %s", name, printer_id, why)

    async def run() -> None:
        async with st.download_lock:
            try:
                svc.root.mkdir(parents=True, exist_ok=True)
                if shutil.disk_usage(svc.root).free < ident["size"] + PRINTER_DRAW_MIN_FREE_BYTES:
                    return failed("not enough free disk for the download")
                scratch = Path(tempfile.mkdtemp(prefix="printer-copy-", dir=svc.root))
            except OSError as e:
                return failed(f"no scratch space: {e}")
            try:
                got = await asyncio.wait_for(d.fetch_job_file(scratch), PRINTER_DRAW_FETCH_TIMEOUT_S)
                # The driver downloads whatever is printing NOW; it must be this file, this size, or it is not drawn.
                if got is None or Path(got).name != Path(name).name or Path(got).stat().st_size != ident["size"]:
                    return failed("the printer's current file is not this one any more")
                await svc.draw_keyed(Path(got), k)
            except asyncio.CancelledError:
                raise
            except Exception as e:                    # off, busy, slow, file gone: counted, retried, then given up on
                return failed(f"{type(e).__name__}: {e}")
            finally:
                shutil.rmtree(scratch, ignore_errors=True)

    st.drawings[k] = asyncio.create_task(run(), name=f"printer-drawing-{k}")
    return None, True


async def _model_picture(ctx: Context, view: dict[str, Any], prefer: str) -> print_picture.Picture | None:
    """The picture of the model a print is linked to: the plate (several copies), the model file's own picture, or the
    hub's drawing of it. A ``pending`` Picture while a drawing is on its way; None when the model gives nothing, so the
    caller falls back to the G-code. Never starts more than one drawing."""
    plate, plate_coming = await _plate_picture(ctx, view)
    if plate:
        return print_picture.Picture(plate, "drawn")
    if plate_coming:
        return print_picture.Picture(None, "none", "The hub is drawing a picture of every copy on the plate.", pending=True)
    src = Path(view["source"]["path"])
    data = await asyncio.to_thread(thumbnails.extract, src, prefer)
    if data:
        return print_picture.Picture(data, "project")
    if src.suffix.lower() not in (".3mf", ".stl"):
        return None
    svc = _previews(ctx)
    data = await asyncio.to_thread(svc.cached, src)
    if data:
        return print_picture.Picture(data, "drawn")
    state = svc.ensure(src)
    if state == "ready":
        data = await asyncio.to_thread(svc.cached, src)
        return print_picture.Picture(data, "drawn") if data else None
    if state in ("rendering", "waiting"):
        return print_picture.Picture(None, "none", "The hub is drawing a picture of this model.", pending=True)
    return None


async def _resolve_print_picture(ctx: Context, printer_id: str, row: dict[str, Any], size: str) -> print_picture.Picture:
    """The best picture of this print; the order and the reasons are in ``print_picture``'s docstring.

    A picture of the MODEL, always: the render in the file, the render in the printer's own copy, a drawing the hub made; never
    the camera."""
    prefer = thumbnails.PREFER_LARGE if size == "large" else thumbnails.PREFER_SMALL
    name = row.get("file") or ""
    key = (printer_id, name, size)
    st = _render_state(ctx)
    if key in st.found:
        return st.found[key]

    def found_pic(data: bytes, source: str) -> print_picture.Picture:
        pic = print_picture.Picture(data, source)
        st.remember(key, pic)
        return pic

    def local(with_drawn: bool) -> tuple[bytes, str] | None:
        cands: list[dict[str, Any]] = []
        try:
            cands += [{"name": i["name"], "path": i["path"]} for i in _folder(ctx).files()["items"]]
        except Exception:                                  # a folder that cannot be listed costs this source only
            pass
        try:
            for e in ctx.library.list_models():
                fp = ctx.library.file_path(e)
                if fp is not None:
                    cands.append({"name": e.get("name") or fp.name, "path": str(fp)})
        except Exception:
            pass
        path = print_picture.match_local(
            name, cands, lambda n: (lambda t: t if len(t) >= 4 else "")(file_verdict.slice_stem(n, None)))
        if path is None:
            return None
        return print_picture.local_picture(path, prefer, drawn=_previews(ctx).cached if with_drawn else None,
                                           project=gcode_preview.from_source)

    # 0. THE PRINT'S OWN FILE, which the hub keeps whoever sent it (print_files.py): its picture, the picture of the model
    #    it is linked to, or the hub's drawing of it. Exact, so it outranks any match by name.
    pf = _print_files(ctx)
    rec = await asyncio.to_thread(pf.find, printer_id, name, row.get("started_at"))
    view = await asyncio.to_thread(pf.view, rec) if rec is not None else None
    # 0a. THE MODEL FIRST. When the print is linked to the model it was made from, its picture IS that model: the whole plate for
    #     several copies, else the 3MF's own picture, else the hub's solid drawing of the model. The G-code (its layers, its
    #     supports) is the Layers view, opened on purpose; it is only the picture when no model is linked.
    if view is not None and (view.get("source") or {}).get("path"):
        model_pic = await _model_picture(ctx, view, prefer)
        if model_pic is not None:
            if model_pic.data:
                return found_pic(model_pic.data, model_pic.source)
            return model_pic
    if view is not None and view["gcode"].get("path"):
        kept = Path(view["gcode"]["path"])
        got = await asyncio.to_thread(print_picture.local_picture, kept, prefer, drawn=_previews(ctx).cached,
                                      project=gcode_preview.from_source)
        if not got or got[1] == "project":
            # SEVERAL COPIES of a one-object model: every copy in its place, not the single model (plate_layout.py). The
            # slicer's own picture inside the G-code (`embedded`) is left alone.
            plate, plate_coming = await _plate_picture(ctx, view)
            if plate:
                got = (plate, "drawn")
            elif plate_coming:
                return print_picture.Picture(None, "none", "The hub is drawing a picture of every copy on the plate.",
                                             pending=True)
        if not got and view.get("source"):
            data = await asyncio.to_thread(thumbnails.extract, Path(view["source"]["path"]), prefer)
            got = (data, "project") if data else None
        if not got:       # `local_picture` reads a drawing only for a model file; this one is the G-code itself
            data = await asyncio.to_thread(_previews(ctx).cached, kept)
            got = (data, "drawn") if data else None
        if got:
            return found_pic(*got)
        if kept.suffix.lower() in file_facts.GCODE_SUFFIXES:
            drawing = _previews(ctx).ensure(kept)
            if drawing == "ready":
                # It landed between the look above and `ensure`'s own: serve it (see `_plate_picture`, the same race).
                data = await asyncio.to_thread(_previews(ctx).cached, kept)
                if data:
                    return found_pic(data, "drawn")
            if drawing in ("rendering", "waiting"):
                return print_picture.Picture(None, "none", "The hub is drawing a picture of this model from its file.",
                                             pending=True)
    # 1. the thumbnail inside the file the hub has (embedded, or the project it was sliced from)
    got = await asyncio.to_thread(local, False)
    if got:
        return found_pic(*got)
    segs = [sg["job_id"] for sg in row.get("segments", [])]
    # 2. the printer's own copy (Moonraker serves the G-code's thumbnail)
    data, coming = await _printer_copy(ctx, printer_id, name, size, key)
    if data:
        return found_pic(data, "printer")
    if coming:
        return print_picture.Picture(None, "none", "The picture is being fetched from the printer.", pending=True)
    # 3. the plate picture the hub read out of the job's 3MF on the printer's card (Bambu)
    plate = await asyncio.to_thread(ctx.store.plate_picture, segs, size)
    if plate:
        return found_pic(plate, "printer")
    # 4. a drawing the hub already made (only a CACHED one; a request never starts a render)
    got = await asyncio.to_thread(local, True)
    if got:
        return found_pic(*got)
    # 4b. the hub is still copying this print's file from the printer: say so, rather than a lesser picture or "not on
    #     your Mac" -- the render arrives with the file (step 0).
    if view is not None and view["gcode"]["state"] in print_files_mod.COMING:
        return print_picture.Picture(None, "none", view["gcode"].get("sentence") or "Getting this print's file from "
                                     "the printer.", pending=True)
    # 5. a drawing the hub makes from the PRINTER'S copy, when that copy has no thumbnail (none of a Snapmaker U1 files do)
    data, coming = await _printer_drawing(ctx, printer_id, name, row.get("state") == "in_progress")
    if data:
        return found_pic(data, "drawn")
    if coming:
        return print_picture.Picture(None, "none", "The hub is drawing a picture of this model from the printer's copy "
                                                   "of the file.", pending=True)
    # 6. NO CAMERA STEP: the camera is not a picture of the model, so a print with no render anywhere is the honest placeholder
    #    with a sentence, at both sizes.
    # "NO LONGER ON THE PRINTER" IS A CLAIM, and only the hub's own record of the file may make it (H3C: the user was told the file
    # was gone while the printer listed it, because the copy had FAILED, not because it was GONE).
    return print_picture.Picture(None, "none", print_picture.no_picture_sentence(
        name, view["gcode"]["state"] if view is not None else None,
        view["gcode"].get("sentence") if view is not None else None, row.get("state") == "in_progress"))


async def _serve_print(ctx: Context, printer_id: str, row: dict[str, Any], size: str) -> web.Response:
    pid = row["print_id"]
    finished = row["state"] != "in_progress"
    kept = _kept_pictures(ctx)
    pic = await asyncio.to_thread(kept.get, pid, size) if finished else None   # None for an entry of an older rule
    if pic is None:
        pic = await _resolve_print_picture(ctx, printer_id, row, size)
        if finished and pic.data:
            await asyncio.to_thread(kept.put, pid, size, pic)
    if pic.pending:
        return jerr(202, pic.why or "The picture is being fetched.", "Ask again in a little while.", source="none")
    if not pic.data:
        return web.json_response({"reason": pic.why or "No picture.", "fix": "", "source": "none"}, status=404,
                                 headers={"X-Picture-Source": "none", "X-Picture-Why": pic.why or ""})
    return web.Response(body=pic.data, content_type=thumbnails.content_type(pic.data),
                        headers={"Cache-Control": "private, max-age=86400" if finished else "private, no-cache",
                                 "X-Picture-Source": pic.source})


async def print_picture_route(request: web.Request) -> web.Response:
    """A picture of what this print made. ``X-Picture-Source`` says which of embedded / project / drawn / printer it is; never a
    camera frame. A 404 carries the reason."""
    ctx: Context = request.app[CTX]
    found = await asyncio.to_thread(ctx.store.print_by_id, request.match_info["print_id"])
    if found is None:       # a recording that is a LATER segment of a print is still that print
        found = await asyncio.to_thread(ctx.store.print_for_job, request.match_info["print_id"])
    if found is None:
        return jerr(404, "No such print.")
    return await _serve_print(ctx, found[0], found[1], print_picture.safe_size(request.query.get("size")))


async def print_facts_route(request: web.Request) -> web.Response:
    """What a past print was made with, read from the G-code the hub kept of it (print_facts.py): grams per filament with
    colours, layer height, nozzle and bed temperatures. ``available: false`` plus a sentence when the file is not kept."""
    ctx: Context = request.app[CTX]
    found = await _timelapse_print(ctx, request.match_info["print_id"])
    if found is None:
        return jerr(404, "No such print.")
    pid, row = found
    path = await asyncio.to_thread(_print_files(ctx).kept_path, pid, row.get("file") or "", row.get("started_at"))
    if path is None:
        return web.json_response(print_facts.NOT_KEPT)
    return web.json_response(await asyncio.to_thread(print_facts.from_gcode, Path(path)))


def _timelapses(ctx: Context) -> "timelapse_mod.Timelapses":
    if ctx.timelapses is None:
        ctx.timelapses = timelapse_mod.Timelapses(ctx.store, ctx.manager.get_driver)
    return ctx.timelapses


async def _timelapse_print(ctx: Context, key: str) -> tuple[str, dict[str, Any]] | None:
    """The print this id names, whichever of its recordings the id is."""
    found = await asyncio.to_thread(ctx.store.print_by_id, key)
    return found or await asyncio.to_thread(ctx.store.print_for_job, key)


async def print_timelapse_route(request: web.Request) -> web.Response:
    """A past print's timelapse: starts finding or making it and answers AT ONCE with where it stands (state ready /
    building / none / failed). The app asks again while it is building. Read-only towards every printer. ``?retry=1``
    tries again after a failure."""
    ctx: Context = request.app[CTX]
    found = await _timelapse_print(ctx, request.match_info["print_id"])
    if found is None:
        return jerr(404, "No such print.")
    return web.json_response(_timelapses(ctx).ensure(found[1]["print_id"], retry=request.query.get("retry") == "1",
                                                     found=found))


async def print_timelapse_part_route(request: web.Request) -> web.Response:
    """The RELAY door for the video: one piece of the relay-sized file as JSON ``{offset, total, data_b64}``. The relay
    carries JSON only, one frame under 1 MiB, so the phone asks `?offset=&length=` until it has `total` bytes (the pieces
    are at most 384 KB). Tunnelled on purpose, unlike `/video`. Read-only. 404 until the timelapse is ready."""
    ctx: Context = request.app[CTX]
    found = await _timelapse_print(ctx, request.match_info["print_id"])
    try:
        offset, length = int(request.query.get("offset", "0")), int(request.query.get("length", str(timelapse_mod.RELAY_CHUNK_BYTES)))
    except ValueError:
        return jerr(400, "offset and length must be whole numbers.")
    part = await asyncio.to_thread(_timelapses(ctx).relay_part, found[1]["print_id"], offset, length) if found else None
    if part is None:
        return jerr(404, "There is no timelapse to send from outside your home network for this print.",
                    "Join the same Wi-Fi as your Mac to watch it.")
    return web.json_response(part)


@not_tunnelled      # video bytes: the relay envelope carries JSON only, so this goes over the direct connection
async def print_timelapse_video_route(request: web.Request) -> web.StreamResponse:
    ctx: Context = request.app[CTX]
    found = await _timelapse_print(ctx, request.match_info["print_id"])
    path = _timelapses(ctx).video_path(found[1]["print_id"]) if found else None
    if path is None:
        return jerr(404, "There is no timelapse for this print yet.")
    return web.FileResponse(path, headers={"Content-Type": "video/mp4"})      # FileResponse answers Range requests


async def job_picture_route(request: web.Request) -> web.Response:
    """The picture of whatever this printer is printing NOW (the Printers screen asks this, so it needs no print id)."""
    ctx: Context = request.app[CTX]
    pid = request.match_info["id"]
    if pid not in ctx.manager.entries:
        return jerr(404, "No such printer.")
    open_jobs = [j for j, printer, _ in await asyncio.to_thread(ctx.store.open_job_rows) if printer == pid]
    found = await asyncio.to_thread(ctx.store.print_for_job, max(open_jobs)) if open_jobs else None
    if found is None:
        # Nothing open: a print that just STOPPED (error / cancelled) is still the printer's job on screen, so the newest
        # recorded print stands in. The app only asks while a printer is printing, paused or stopped.
        newest = await asyncio.to_thread(ctx.store.list_prints, pid)
        found = (pid, newest[0]) if newest else None
    if found is None:
        return web.json_response({"reason": "The hub has not recorded any print on this printer yet.", "fix": "",
                                  "source": "none"}, status=404, headers={"X-Picture-Source": "none"})
    return await _serve_print(ctx, found[0], found[1], print_picture.safe_size(request.query.get("size")))


async def queue_picture_route(request: web.Request) -> web.Response:
    """The picture inside a queued file (the hub's own copy of the G-code or 3MF)."""
    ctx: Context = request.app[CTX]
    entry = ctx.queue.get(request.match_info["id"])
    if entry is None:
        return jerr(404, "That file is not in the queue.")
    prefer = thumbnails.PREFER_LARGE if request.query.get("size") == "large" else thumbnails.PREFER_SMALL
    kind = pq.kind_of(entry)
    if kind == pq.KIND_MODEL:
        lib = ctx.library.entry(str(entry.get("library_id") or ""))
        lpath = ctx.library.view(lib).get("path") if lib else None
        if lpath:
            return await _file_picture(ctx, Path(lpath), prefer)
        if entry.get("thumbnail_url"):
            return await _cover_picture(f"q-{entry['id']}", entry["thumbnail_url"])
        return jerr(404, "That model is not in your Library any more, so there is no picture.")
    if kind == pq.KIND_LINK:
        if entry.get("thumbnail_url"):
            return await _cover_picture(f"q-{entry['id']}", entry["thumbnail_url"])
        return jerr(404, "The site did not give a picture for this link.")
    if kind == pq.KIND_PRINTER_FILE:
        drv = ctx.manager.get_driver(str(entry.get("on_printer") or ""))
        data = None
        if drv is not None:
            try:
                data = await asyncio.wait_for(drv.file_thumbnail(str(entry.get("printer_path") or "")), 15)
            except Exception:                              # noqa: BLE001 - no picture is an ordinary answer
                data = None
        if not data:
            return jerr(404, "The printer has no picture for this file.", "", source="none")
        return web.Response(body=data, content_type=thumbnails.content_type(data),
                            headers={"Cache-Control": "private, max-age=3600", "X-Picture-Source": "printer"})
    found = await asyncio.to_thread(print_picture.local_picture, Path(ctx.queue.file_path(entry)), prefer,
                                    drawn=_previews(ctx).cached, project=gcode_preview.from_source)
    if not found:
        # RENDER FIRST: a prepared file with no picture inside it (seen live on a kept U1 G-code) is DRAWN, exactly as
        # the file browser draws one -- `202` while it is being drawn, then the drawing. A queue row must not be the one
        # place a file shows a blank tile.
        path = Path(ctx.queue.file_path(entry))
        if path.is_file():
            return await _file_picture(ctx, path, prefer)
        why = "The hub's copy of this file is missing, so there is no picture."
        return web.json_response({"reason": why, "fix": "", "source": "none"}, status=404,
                                 headers={"X-Picture-Source": "none", "X-Picture-Why": why})
    return web.Response(body=found[0], content_type=thumbnails.content_type(found[0]),
                        headers={"Cache-Control": "private, max-age=3600", "X-Picture-Source": found[1]})


async def print_elsewhere_route(request: web.Request) -> web.Response:
    """`?printer=&file=[&started_at=]`: "Print on a different printer" for one past print (print_elsewhere.py). READ-ONLY:
    the model it was made from (the hub's link, else the Library by name), and every OTHER printer with the colours it
    reports loaded and whether it can take a re-slice of that model, and why not. Nothing is sliced, written or sent."""
    ctx: Context = request.app[CTX]
    pid, file = request.query.get("printer", ""), request.query.get("file", "")
    if pid not in ctx.manager.entries:
        return jerr(404, "No such printer.")
    if not file:
        return jerr(422, "file is required.", "Say which print's file to print elsewhere.")
    pf = _print_files(ctx)
    view = await asyncio.to_thread(pf.for_print, pid, file, request.query.get("started_at"), ask=False)
    ids = list(ctx.manager.entries)
    read = await asyncio.gather(*(ctx.manager.printer(i) for i in ids))
    # The configured name, make and model (what he calls it), over whatever the driver reports about itself.
    printers = [{**p, "id": i, **{k: ctx.manager.entries[i].get(k) or p.get(k) for k in ("name", "brand", "model")}}
                for i, p in zip(ids, read) if p]

    def library_rows() -> list[dict[str, Any]]:
        out = []
        try:
            for e in ctx.library.entries():
                fp = ctx.library.file_path(e)
                if fp is not None and fp.exists():
                    out.append({"path": str(fp), "name": e.get("name") or fp.name})
        except Exception:   # an unreadable Library is "no model by name"; the hub's own link still counts
            log.warning("print elsewhere: the Library could not be read", exc_info=True)
        return out

    model = print_elsewhere.find_model(file, (view or {}).get("source"), await asyncio.to_thread(library_rows), printers)
    fits: dict[str, dict[str, Any]] | None = None
    need: int | None = None
    if model is not None:
        try:
            targets = await _targets(ctx)
            got = await asyncio.to_thread(_adapt(request).engine().inspect, model["path"], targets)
            fits = {str(r.get("id")): r for r in got.get("printers") or []}
            cols = ((got.get("origin") or {}).get("filament_colours")) or []
            need = len(cols) if isinstance(cols, list) and cols else None
        except Exception:   # the list is still useful; the model page checks the fit again before it slices
            log.warning("print elsewhere: inspect failed for %s", model["path"], exc_info=True)
    return web.json_response(print_elsewhere.answer(pid, printers, model=model, fits=fits, need=need,
                                                    name_of=colour_names.colour_name))


def _print_files(ctx: Context) -> "print_files_mod.PrintFiles":
    if ctx.print_files is None:
        ctx.print_files = print_files_mod.PrintFiles(
            ctx.library, drivers=ctx.manager.get_driver, printers=ctx.manager.printers,
            entries=lambda: ctx.manager.entries, prints=ctx.store.list_prints, previews=_previews(ctx),
            min_free_bytes=print_files_mod.min_free_bytes_from_env())
    return ctx.print_files


def start_print_files(ctx: Context) -> "asyncio.Task[None]":
    """The background half of print_files.py: the backfill once (history and every file on the printers, queued), then
    the loop that takes the inbox, watches what is printing and copies one file at a time."""
    pf = _print_files(ctx)

    async def go() -> None:
        if not await asyncio.to_thread(pf.backfilled):
            await asyncio.sleep(30)          # let the printers connect first, or the backfill would find none
            try:
                log.info("print files: backfill queued %s", await pf.backfill())
            except Exception:                # noqa: BLE001 - the loop below still runs; the backfill is re-asked by hand
                log.exception("print files: the backfill failed")
        await pf.run()
    return asyncio.create_task(go(), name="print-files")


async def print_files_route(request: web.Request) -> web.Response:
    """`?printer=&file=[&started_at=]`: one print's files (the same `files` object a print row carries). With no
    `file`: every record the hub holds, with progress, for the backfill and for "why is this one missing"."""
    ctx: Context = request.app[CTX]
    pf = _print_files(ctx)
    pid, file = request.query.get("printer", ""), request.query.get("file", "")
    if not file:
        recs = await asyncio.to_thread(pf.records)
        out = []
        for r in recs:
            if pid and r["printer_id"] != pid:
                continue
            v = await asyncio.to_thread(pf.view, r)
            out.append({"printer_id": r["printer_id"], "file": r["file"], **v})
        return web.json_response({"items": out, "backfilled": await asyncio.to_thread(pf.backfilled)})
    if pid not in ctx.manager.entries:
        return jerr(404, "No such printer.")
    return web.json_response(await asyncio.to_thread(pf.for_print, pid, file, request.query.get("started_at")))


async def _plate_picture(ctx: Context, view: dict[str, Any]) -> tuple[bytes | None, bool]:
    """(the plate drawing, still_coming) for a print whose G-code holds several copies of a one-object model
    (plate_layout.py), else (None, False). The drawing runs in the same separate low-priority process as every other, one at
    a time; a request only ever starts it, never waits for it. A failed drawing or an unusable layout is (None, False), so the
    picture falls back to what it was before."""
    try:
        if not (view.get("source") or {}).get("path") or not view["gcode"].get("path"):
            return None, False
        pf = _print_files(ctx)
        res = await asyncio.to_thread(plate_layout.plate_for_view, view, None, _raw_height_fn(pf, view))
        if not res.get("available"):
            return None, False
        svc = _previews(ctx)
        model, gcode = Path(res["source"]["path"]), Path(view["gcode"]["path"])
        k = svc.plate_key(gcode, model, res["instances"])
        if k is None:
            log.warning("plate picture: cannot key %s / %s (a file vanished?); the single-model picture is used", gcode, model)
            return None, False
        data = await asyncio.to_thread(svc.cached_key, k)
        if data:
            return data, False
        failed = await asyncio.to_thread(svc.failure_key, k)
        if failed:
            log.warning("plate picture: the drawing failed (%s); the single-model picture is used", failed)
            return None, False
        state = svc.ensure_plate(model, res["instances"], k)
        if state == "ready":
            # THE DRAWER FINISHED BETWEEN THE CHECK ABOVE AND THIS CALL (ensure_plate looks again, and a thread hop separates
            # the two). It is not "no plate picture": it is the plate picture, so read it. Answering "nothing coming" here sent
            # the customer the single-model picture for good, on a slow machine, in place of the drawing that had just landed.
            data = await asyncio.to_thread(svc.cached_key, k)
            if data:
                return data, False
        return None, state in ("rendering", "waiting")
    except Exception:                                      # noqa: BLE001 - a plate that cannot be drawn costs this picture only
        log.exception("plate picture failed; the single-model picture is used")
        return None, False


async def print_files_plate_route(request: web.Request) -> web.Response:
    """`?printer=&file=[&started_at=]`: where each copy of a multi-object print sits on the plate (plate_layout.py,
    docs/HUB-API-CONTRACT.md). Always 200 for a known print: `available: false` carries the reason in a sentence. Reads one
    file's first megabytes and the model's cached preview; sends the printer nothing (the skipped marks come from the same
    read-only status the printer list shows)."""
    ctx: Context = request.app[CTX]
    pf = _print_files(ctx)
    pid, file, started = request.query.get("printer", ""), request.query.get("file", ""), request.query.get("started_at")
    if pid not in ctx.manager.entries or not file:
        return jerr(404, "No such print.", "Pick a print from the list.")
    rec = await asyncio.to_thread(pf.find, pid, file, started)
    if rec is None:
        return jerr(404, "No such print.", "Pick a print from the list.")
    view = await asyncio.to_thread(pf.view, rec)
    skipped = await _plate_skipped(ctx, pid, file, started)
    return web.json_response(await asyncio.to_thread(plate_layout.plate_for_view, view, skipped, _raw_height_fn(pf, view)))


def _raw_height_fn(pf: Any, view: dict[str, Any]) -> Any:
    """A function giving the linked model's height as its file holds it (remembered on disk per file version by
    ``PrintFiles._shape``), or None; called by plate_layout only when there is a plate to lay out."""
    src = (view.get("source") or {}).get("path")

    def height() -> float | None:
        try:
            shape = pf._shape(Path(src)) if src else None
        except Exception:                                  # noqa: BLE001 - the measurement only refines the scale
            return None
        return shape[2] if shape else None
    return height


async def _plate_skipped(ctx: Context, pid: str, file: str, started: Any) -> list[str]:
    """The object names the printer says are skipped in THIS print (its current job only), else none. A read of the same
    status the printer list shows; an unreachable printer marks nothing."""
    try:
        p = await ctx.manager.printer(pid)
        job = (p or {}).get("job") or {}
        if job.get("file") == file and (p or {}).get("state") in ("printing", "paused"):
            a, b = _iso_epoch_s(job.get("started_at")), _iso_epoch_s(started)
            if a is None or b is None or abs(a - b) <= 300:
                return list(((job.get("objects") or {}).get("skipped_names")) or [])
    except Exception:                                      # noqa: BLE001
        pass
    return []


def _iso_epoch_s(v: Any) -> float | None:
    from .print_files import _iso_epoch
    return _iso_epoch(v)


FIND_ORIGINAL_SITE_TIMEOUT_S = 25
FIND_ORIGINAL_SITE_RESULTS = 6


async def print_files_find_original(request: web.Request) -> web.Response:
    """`POST {printer, file, online?}`: candidates for the model a print was made from, for the CUSTOMER to choose
    between -- never linked by the hub. Local first (the Library, the PrinterPilot folder, Downloads, Desktop, a mounted
    backup's Downloads and Desktop); then, unless `online` is false, the model sites searched by the cleaned
    name, politely and once (the same pacing and one-search-at-a-time rule as AI search). A site that cannot be searched
    is said in `online_note`, never an error: the local answer still stands."""
    body, err = await _json_body(request)
    if err is not None:
        return err
    ctx: Context = request.app[CTX]
    pid, file = str(body.get("printer") or ""), str(body.get("file") or "")
    if pid not in ctx.manager.entries or not file:
        return jerr(404, "No such print.", "Pick a print from the list.")
    pf = _print_files(ctx)
    out = await asyncio.to_thread(pf.find_original, pid, file)
    out["online"], notes = [], []
    if body.get("online", True) and out["query"]:
        if ctx.live_search_running:
            notes.append("Model sites were not searched because another search is running. Try again shortly.")
        else:
            ctx.live_search_running = True
            sites: dict[str, Any] = {}
            try:
                sites, _budget = await _live_sites_and_budget(ctx)
                for name, site in sites.items():
                    try:
                        items = await asyncio.wait_for(site.search(out["query"], FIND_ORIGINAL_SITE_RESULTS),
                                                       FIND_ORIGINAL_SITE_TIMEOUT_S)
                    except Exception as e:                     # noqa: BLE001 - one site down never loses the rest
                        reason = getattr(e, "reason", None) or type(e).__name__
                        notes.append(f"{live_search.SITE_NAMES.get(name, name)} could not be searched ({reason}).")
                        continue
                    for it in items[:FIND_ORIGINAL_SITE_RESULTS]:
                        row = {"site": it.source, "title": it.title, "url": it.url,
                               "thumb_url": it.thumb_url, "designer": it.designer}
                        if it.thumb_url:
                            # RENDER FIRST, online too: the picture goes through the hub (apps load only hub addresses,
                            # and the Mac app's content policy refuses outside images). Only addresses the hub itself
                            # just handed out can be fetched this way.
                            row["picture_url"] = _online_picture_address(ctx, it.thumb_url)
                        out["online"].append(row)
            finally:
                for s_ in sites.values():
                    try:
                        await s_.close()
                    except Exception:                          # noqa: BLE001
                        pass
                ctx.live_search_running = False
    out["online_note"] = " ".join(notes) or None
    return web.json_response(out)


ONLINE_PICTURES_MAX = 1000
ONLINE_PICTURE_TIMEOUT_S = 20
FULL_PICTURE_MAX_BYTES = 24 * 1024 * 1024        # the most of an over-cap cover we will pull to shrink it ourselves
COVER_SHRINK_WIDTH = 600


def _resized_cover_url(url: str) -> str:
    """MakerWorld's image CDN (`*.bblmw.com`, Aliyun OSS) resizes on request. Its full-size covers are often 2 MB+ PNGs, over the
    hub's picture cap, so ask for a 600 px JPEG (measured 29 KB). `format,jpeg`: `format,jpg` is answered with WebP. An address that
    already carries a query is left alone."""
    from urllib.parse import urlsplit
    u = urlsplit(url or "")
    if (u.hostname or "").lower().endswith(".bblmw.com") and not u.query:
        return f"{url}?x-oss-process=image/resize,w_{COVER_SHRINK_WIDTH}/format,jpeg"
    return url


async def _http_full_image(url: str) -> "bytes | None":
    import aiohttp
    async with aiohttp.ClientSession(headers={"User-Agent": ask_search_images.USER_AGENT}) as s:
        async with s.get(url, timeout=aiohttp.ClientTimeout(total=30)) as r:
            if r.status != 200:
                return None
            chunks, total = [], 0
            async for chunk in r.content.iter_chunked(65536):
                chunks.append(chunk)
                total += len(chunk)
                if total > FULL_PICTURE_MAX_BYTES:
                    return None
            return b"".join(chunks)


def _shrink_picture(data: bytes) -> "bytes | None":
    """Downscale a too-big picture to a small JPEG. None when it cannot be read as a picture."""
    try:
        import io
        from PIL import Image
        im = Image.open(io.BytesIO(data))
        im.load()
        im = im.convert("RGBA")
        bg = Image.new("RGB", im.size, (255, 255, 255))
        bg.paste(im, mask=im.getchannel("A"))
        bg.thumbnail((COVER_SHRINK_WIDTH, COVER_SHRINK_WIDTH * 2))
        out = io.BytesIO()
        bg.save(out, "JPEG", quality=82)
        return out.getvalue()
    except Exception:                                            # noqa: BLE001 - not a readable picture: no picture
        return None


async def _fetch_site_picture(url: str) -> tuple[int, "bytes | None"]:
    """The cover at `url`, small enough to keep. Asks the site's resize form where it has one; a picture still over the cap
    is downloaded whole and shrunk here. Bytes over the cap mean it could not be made small: the caller refuses them."""
    cap = ask_search_images.MAX_IMAGE_BYTES
    want = _resized_cover_url(url)
    status, data = await asyncio.wait_for(ask_search_images.http_image(want), ONLINE_PICTURE_TIMEOUT_S)
    if want != url and (status != 200 or not data):
        status, data = await asyncio.wait_for(ask_search_images.http_image(url), ONLINE_PICTURE_TIMEOUT_S)
    if status != 200 or not data or len(data) <= cap:
        return status, data
    full = await asyncio.wait_for(_http_full_image(url), 40)
    small = await asyncio.to_thread(_shrink_picture, full) if full else None
    if small and len(small) <= cap:
        return 200, small
    return status, data


def _online_picture_id(url: str) -> str:
    import hashlib
    return hashlib.sha1(url.encode()).hexdigest()[:24]


def _online_picture_address(ctx: Context, url: str) -> str:
    pics = getattr(ctx, "online_pictures", None)
    if pics is None:
        pics = ctx.online_pictures = {}
    pid = _online_picture_id(url)
    pics.pop(pid, None)
    pics[pid] = url
    while len(pics) > ONLINE_PICTURES_MAX:
        pics.pop(next(iter(pics)))
    return f"/v1/print-files/online-picture/{pid}"


async def print_files_online_picture(request: web.Request) -> web.Response:
    """The cover picture of a MakerWorld/Printables result "Find the original" returned, fetched once and kept. Only an
    address the hub itself handed out (by id) is fetched: this is not a way to fetch arbitrary URLs."""
    ctx: Context = request.app[CTX]
    pid = request.match_info["id"]
    if not re.fullmatch(r"[0-9a-f]{24}", pid):
        return jerr(404, "No such picture.")
    keep = paths.data_dir() / "online_pictures"
    kept = keep / f"{pid}.img"
    try:
        data = await asyncio.to_thread(kept.read_bytes)
    except OSError:
        data = None
    if not data:
        url = (getattr(ctx, "online_pictures", None) or {}).get(pid)
        if not url:
            return jerr(404, "That picture is no longer known.", "Search again.")
        try:
            status, data = await _fetch_site_picture(url)
        except Exception as e:                                   # noqa: BLE001 - a missing picture is not an error
            return jerr(404, "The site did not send the picture.", "", detail=type(e).__name__)
        if status != 200 or not data:
            return jerr(404, "The site did not send the picture.")
        if len(data) > ask_search_images.MAX_IMAGE_BYTES:
            # `http_image` stops reading past the cap, so this is the FRONT of a bigger file (an animated cover): a cut
            # picture draws as a broken one. No picture is better; the row keeps its kind icon.
            return jerr(404, "The site's picture is too large to show here.")
        try:
            keep.mkdir(parents=True, exist_ok=True)
            await asyncio.to_thread(kept.write_bytes, data)
            await asyncio.to_thread(_prune_dir, keep, 64 * 1024 * 1024)
        except OSError:
            pass                                                  # served, just not kept
    return web.Response(body=data, content_type=thumbnails.content_type(data),
                        headers={"Cache-Control": "private, max-age=86400", "X-Picture-Source": "site"})


async def _cover_picture(key: str, url: str) -> web.Response:
    """A MakerWorld / Printables cover for a queued link or a list item, fetched once by the hub and kept on its disk.
    `url` is one the customer's own app saved with the item; the cap and the kept copy are the "Find the original"
    ones (`print_files_online_picture`)."""
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", key) or not re.match(r"^https?://", url or ""):
        return jerr(404, "No such picture.")
    keep = paths.data_dir() / "online_pictures"
    kept = keep / f"{key}.img"
    try:
        data = await asyncio.to_thread(kept.read_bytes)
    except OSError:
        data = None
    if not data:
        try:
            status, data = await _fetch_site_picture(url)
        except Exception as e:                                   # noqa: BLE001 - a missing picture is not an error
            return jerr(404, "The site did not send the picture.", "", detail=type(e).__name__)
        if status != 200 or not data:
            return jerr(404, "The site did not send the picture.")
        if len(data) > ask_search_images.MAX_IMAGE_BYTES:
            return jerr(404, "The site's picture is too large to show here.")
        try:
            keep.mkdir(parents=True, exist_ok=True)
            await asyncio.to_thread(kept.write_bytes, data)
            await asyncio.to_thread(_prune_dir, keep, 64 * 1024 * 1024)
        except OSError:
            pass
    return web.Response(body=data, content_type=thumbnails.content_type(data),
                        headers={"Cache-Control": "private, max-age=86400", "X-Picture-Source": "site"})


def _prune_dir(d: Path, max_bytes: int) -> None:
    files = sorted((p for p in d.iterdir() if p.is_file()), key=lambda p: p.stat().st_mtime)
    total = sum(p.stat().st_size for p in files)
    for p in files:
        if total <= max_bytes:
            break
        total -= p.stat().st_size
        p.unlink(missing_ok=True)


async def print_files_link(request: web.Request) -> web.Response:
    """`POST {printer, file, path | library_id [, started_at]}`: the customer picked this model as the print's
    original. Linked for good; automatic linking never replaces it. Answers the print's `files` object."""
    body, err = await _json_body(request)
    if err is not None:
        return err
    ctx: Context = request.app[CTX]
    pid, file = str(body.get("printer") or ""), str(body.get("file") or "")
    if pid not in ctx.manager.entries or not file:
        return jerr(404, "No such print.", "Pick a print from the list.")
    raw = body.get("path")
    if raw is not None:
        try:      # the same gate as opening a file: a place the customer can browse, or one the Library holds
            raw = await asyncio.to_thread(_model_file, ctx, raw)
        except FileBrowseError as e:
            return jerr(e.status, e.reason, e.fix)
    try:
        view = await asyncio.to_thread(_print_files(ctx).pick, pid, file, path=raw,
                                       library_id=body.get("library_id"), started_at=body.get("started_at"),
                                       scale=body.get("scale"))
    except ValueError as e:
        return jerr(422, str(e), "Choose another model.")
    return web.json_response(view)


async def gcode_settings_route(request: web.Request) -> web.Response:
    """`GET ?path=`: the slicer settings a G-code was sliced with, read from the file itself. Read-only, `{settings,
    count, slicer}` (``slicer`` is "OrcaSlicer 2.4.2", or null when the file does not say); 404 in words when the file
    carries none."""
    ctx: Context = request.app[CTX]
    try:
        path = Path(await asyncio.to_thread(_model_file, ctx, request.query.get("path")))
    except FileBrowseError as e:
        return jerr(e.status, e.reason, e.fix)
    if path.suffix.lower() not in file_facts.GCODE_SUFFIXES:
        return jerr(422, f"{path.name} is not a G-code file.", "Open a G-code file.")
    try:
        got = await asyncio.to_thread(gcode_settings.read_settings_from_file, path)
    except Exception:                                          # noqa: BLE001 - no block: said below
        got = {}
    if not got:
        return jerr(404, "This file carries no slicer settings (it was not sliced by Orca or Bambu Studio).")
    slicer = await asyncio.to_thread(gcode_settings.slicer_name, path)
    return web.json_response({"settings": got, "count": len(got), "slicer": slicer})


async def print_files_backfill_route(request: web.Request) -> web.Response:
    """Queue every file on every printer and every recorded print for copying. Read-only on the printers; returns at
    once (the copies happen in the background, one at a time)."""
    return web.json_response(await _print_files(request.app[CTX]).backfill(), status=202)


def _model_file(ctx: Context, raw: Any) -> str:
    """The real path of a file the customer may open: one in a browsable place (`FileBrowser.model_file`), or a file the
    Library holds -- which includes a print's G-code the hub kept in its own store (print_files.py), a place the
    browser deliberately does not share."""
    try:
        return ctx.files.model_file(raw)
    except FileBrowseError:
        if isinstance(raw, str) and raw and os.path.isabs(raw) and "\x00" not in raw:
            real = os.path.realpath(raw)
            ok_kind = os.path.isfile(real) and os.path.splitext(real)[1].lower() in INSPECTABLE
            if ok_kind and ctx.library.entry_for_path(raw) is not None:
                return real
            # A model "Find the original" offered from one of ITS places (a mounted backup's Downloads, say): the hub
            # proposed it, so its picture can be drawn and it can be picked. Same places, same depth, no hidden folders.
            if ok_kind and _in_find_places(ctx, real):
                return real
        raise


def _in_find_places(ctx: Context, real: str) -> bool:
    for _label, root in _print_files(ctx).find_places():
        base = os.path.realpath(root)
        if real.startswith(base + os.sep):
            rel = real[len(base) + 1:].split(os.sep)
            if len(rel) - 1 <= print_files_mod.FIND_DEPTH and not any(c.startswith(".") for c in rel):
                return True
    return False


def start_prewarm(ctx: Context) -> "asyncio.Task[None]":
    """Draw pictures for files that have none, ahead of being asked. See `gcode_preview.prewarm_loop`."""
    return asyncio.create_task(gcode_preview.prewarm_loop(_previews(ctx), lambda: _folder(ctx).folder),
                               name="preview-prewarm")


def start_measure_prewarm(ctx: Context) -> "asyncio.Task[None]":
    """Measure every model in the customer's folder when it arrives (size, footprints, both 3D preview sizes), in a
    child process, so opening it later is a lookup. See `measured.prewarm_loop`."""
    async def fits_for_every_printer(paths: list[Path]) -> None:
        """The file sheet's "how many fit" for every printer, asked exactly as the app asks it (`printers` = all), for
        each model not already answered. The printers' plates are read once per pass, not once per file."""
        ids = list(ctx.manager.entries)
        if not ids or not paths:
            return
        beds = await asyncio.gather(*(_printer_bed(ctx, pid) for pid in ids))
        targets = [fits_mod.Target(pid, ctx.manager.entries[pid].get("name") or pid, b[0]) for pid, b in zip(ids, beds)]
        for path in paths:
            kept_list = await asyncio.to_thread(_kept_prints_of, ctx, str(path))
            if await asyncio.to_thread(fits_cache.known, path, targets, kept_list=kept_list):
                continue
            try:
                await asyncio.to_thread(fits_cache.answer, path, targets, kept_list=kept_list)
            except copies_mod.CopiesError:
                pass                                   # kept as a refusal; the sheet shows it when asked

    def models_kept_elsewhere() -> list[Path]:
        """What the viewer can open that is not in the folder: Library files (kept print files are Library entries too)
        and the adapted model behind each prepared file."""
        out = [p for p in map(ctx.library.file_path, ctx.library.entries()) if p is not None]
        for job in list(ctx.adapt.jobs.values()) if ctx.adapt else []:
            made = getattr(getattr(job, "result", None), "adapted_path", None)
            if made and Path(made).is_file():
                out.append(Path(made))
        return out

    return asyncio.create_task(measured.prewarm_loop(lambda: _folder(ctx).folder, after=fits_for_every_printer,
                                                     extra_fn=models_kept_elsewhere),
                               name="measure-prewarm")


def _previews(ctx: Context) -> gcode_preview.PreviewService:
    if ctx.previews is None:
        ctx.previews = gcode_preview.PreviewService()
    return ctx.previews


async def gcode_open_route(request: web.Request) -> web.Response:
    """Open a G-code file: its picture (and where the picture came from), its facts, and how well it suits EACH of the
    customer's printers. Asking for it starts the drawing if one is needed."""
    ctx: Context = request.app[CTX]
    try:
        path = Path(await asyncio.to_thread(_model_file, ctx, request.query.get("path")))
    except FileBrowseError as e:
        return jerr(e.status, e.reason, e.fix)
    if path.suffix.lower() not in file_facts.GCODE_SUFFIXES:
        return jerr(422, f"{path.name} is not a G-code file.", "Use Files for a 3MF or STL.")
    svc = _previews(ctx)
    info = await asyncio.to_thread(gcode_open.describe, path, ctx.manager.entries, svc)
    if info["preview"]["state"] == "none":
        svc.ensure(path)
        info["preview"] = await asyncio.to_thread(gcode_open._preview, path, svc)
    return web.json_response(info)


async def gcode_check_route(request: web.Request) -> web.Response:
    """The whole pre-flight check for this file against ONE printer, asked at the moment the customer picks it --
    before anything is queued or sent. It is `preflight.run`, the same report `Start` produces. Read-only: it asks
    the printer about itself and sends it nothing. Slow on a big file (it reads all of it), so ask once per
    choice, not per keystroke."""
    ctx: Context = request.app[CTX]
    try:
        path = Path(await asyncio.to_thread(_model_file, ctx, request.query.get("path")))
    except FileBrowseError as e:
        return jerr(e.status, e.reason, e.fix)
    pid = request.query.get("printer", "")
    if path.suffix.lower() not in file_facts.GCODE_SUFFIXES:
        return jerr(422, f"{path.name} is not a G-code file.", "Use Files for a 3MF or STL.")
    printers = {p["id"]: p for p in await ctx.manager.printers()}
    printer = printers.get(pid)
    drv = ctx.manager.get_driver(pid) if printer else None
    if printer is None or drv is None:
        return jerr(404, "No such printer.", "Pick one of your printers.")
    try:
        report = await preflight.run(path, drv, printer, filament=_filament_for_preflight(ctx))
    except Exception:                                    # noqa: BLE001 - a broken check is a skip, never a refusal
        log.exception("could not check %s against %s", path, pid)
        return jerr(502, "The hub could not check this file against that printer.",
                    "You can still add it to the queue; the check runs again when you press Start.")
    return web.json_response(report.to_dict())


async def folder_rename(request: web.Request) -> web.Response:
    """Rename one file in the PrinterPilot folder. Body `{"path": ..., "name": ...}`.

    NOT `PATCH /v1/library/models/{id}`: that changes a DISPLAY name and deliberately leaves the file alone. A
    file in a folder has no display name, so this renames it on disk and re-points what remembered it.
    """
    ctx: Context = request.app[CTX]
    body = await _folder_body(request)
    if isinstance(body, web.Response):
        return body
    try:
        return web.json_response(await asyncio.to_thread(_folder(ctx).rename, body.get("path"), body.get("name")))
    except FolderError as e:
        return _folder_fail(e)


async def folder_delete(request: web.Request) -> web.Response:
    """Put one file in the PrinterPilot folder into the Mac's Trash. Body `{"path": ...}`.

    A POST and not a DELETE because the path is a long absolute string with spaces and `+` in it (really has
    `Robin+Coloured+17cm.3mf`), and every query-string encoding bug this app has had was in exactly that shape.
    """
    ctx: Context = request.app[CTX]
    body = await _folder_body(request)
    if isinstance(body, web.Response):
        return body
    try:
        return web.json_response(await asyncio.to_thread(_folder(ctx).delete, body.get("path")))
    except FolderError as e:
        return _folder_fail(e)


async def folder_save(request: web.Request) -> web.Response:
    ctx: Context = request.app[CTX]
    body = await _folder_body(request)
    if isinstance(body, web.Response):
        return body
    try:
        return web.json_response(await asyncio.to_thread(_folder(ctx).save, body.get("source"), body.get("target")))
    except FolderError as e:
        return _folder_fail(e)


async def folder_save_as(request: web.Request) -> web.Response:
    ctx: Context = request.app[CTX]
    body = await _folder_body(request)
    if isinstance(body, web.Response):
        return body
    try:
        return web.json_response(await asyncio.to_thread(_folder(ctx).save_as, body.get("source"), body.get("name")))
    except FolderError as e:
        return _folder_fail(e)


# ---- model preview (docs/HUB-API-CONTRACT.md, "Model preview") -------------------------------------------------
MAX_PREVIEW_UPLOAD = 300 * 1024 * 1024


async def preview_3mf(request: web.Request) -> web.Response:
    """The raw bytes of a 3MF in the body; the reply is geometry plus the colour of each part. Model I/O cannot read
    3MF at all (see preview3mf.py), so the phone has the hub do it. Nothing is stored: the upload lives in a temp
    file for the length of this request."""
    declared = request.content_length
    if declared is not None and declared > MAX_PREVIEW_UPLOAD:
        return jerr(413, "This file is too large to preview.", "")
    # A file inside a temporary FOLDER, not a "named temporary file" object: Windows will not let a second open (the reader's) reach a
    # temporary file while the first is still open, so on Windows every preview was refused with a 422.
    with tempfile.TemporaryDirectory(prefix="pp-preview-") as tmpdir:
        upload = os.path.join(tmpdir, "upload.3mf")
        size = 0
        with open(upload, "wb") as tmp:
            async for chunk in request.content.iter_chunked(1 << 20):
                size += len(chunk)
                if size > MAX_PREVIEW_UPLOAD:
                    return jerr(413, "This file is too large to preview.", "")
                tmp.write(chunk)
        if size == 0:
            return jerr(422, "No file came with the request.", "Send the 3MF file as the request body.")
        try:
            return web.json_response(await asyncio.to_thread(build_preview, upload))
        except PreviewError as e:
            return jerr(422, e.reason, e.fix)
async def preview_model(request: web.Request) -> web.Response:
    """`{path}` of a file already on the hub (a Library model, a prepared file, a file picked on the Mac): the
    reply has the same shape as /v1/preview/3mf. Nothing is uploaded, so unlike that route it is plain JSON in
    and out and does not depend on the phone being able to send a file body. Same path gate as /v1/adapt/inspect."""
    body, err = await _json_body(request)
    if err is not None:
        return err
    job_id = body.get("adapt_job")
    if job_id is not None:
        # A prepared (sliced) file is G-code and holds no model; the model it was made from is the adapted 3MF the
        # slicer was given, which the adapt job keeps while the hub is running. Gone means gone, and says so.
        ctx: Context = request.app[CTX]
        job = ctx.adapt.jobs.get(str(job_id)) if ctx.adapt else None
        ap = getattr(getattr(job, "result", None), "adapted_path", None)
        if not ap or not Path(ap).is_file():
            return jerr(404, "The hub no longer keeps the model behind this prepared file.",
                        "Open the original model from your Library to see it.")
        path = ap
    else:
        path, err = _model_path(body, (".3mf", ".stl", ".gcode", ".gco", ".gc"))
        if err is not None:
            return err
    # `max_triangles`: how detailed a simplified preview may be. The phone asks for less over the relay, whose 1 MiB frame
    # a full-size preview does not fit (preview3mf.RELAY_TARGET_TRIANGLES); clamped, and a bad value only costs size.
    try:
        # `plate`: ONE of a multi-plate 3MF's slicer plates (1, 2, ...); left out, the whole file as before. A reply for a file
        # of two or more plates lists them (`plates`), so the phone can show plates as plates (preview3mf._preview_of_scene).
        plate = preview3mf.plate_number(body.get("plate"))
        # `open_plate`: the viewer's first ask, not yet knowing what the file holds. A file of several plates answers with
        # the one the viewer opens on, so the customer is shown one picture, once. An older app never sends it.
        open_plate = body.get("open_plate") is True
        if "chunk" in body:          # full detail over the relay: one frame-sized piece of the deflated reply
            return web.json_response(await asyncio.to_thread(build_preview_chunk, path, body.get("max_triangles"),
                                                             body.get("chunk"), plate, open_plate))
        return web.json_response(await asyncio.to_thread(build_preview_for, path, body.get("max_triangles"), plate, open_plate))
    except PreviewError as e:
        return jerr(422, e.reason, e.fix)


async def preview_toolpaths(request: web.Request) -> web.Response:
    """The sliced G-code as toolpaths, a window of layers at a time (docs/HUB-API-CONTRACT.md, "Layer preview").

    Body: `{job}` (a finished slicer job) or `{path}` (a G-code file on the hub, same gate as /v1/preview/model).
    Without `from` the reply is the SUMMARY: every layer's Z, the feature legend, the bed, the tools. With `from`
    (1-based) and optionally `count`/`travel` it is a WINDOW of layers' geometry, sized to cross the relay's 1 MiB
    frame (see slicer/toolpaths.py), with `next` naming where to continue. READ-ONLY: the G-code is opened for reading
    and nothing is sent to any printer."""
    body, err = await _json_body(request)
    if err is not None:
        return err
    job_id = body.get("job")
    if job_id is not None:
        ctx: Context = request.app[CTX]
        job = ctx.slicer.jobs.get(str(job_id)) if ctx.slicer else None
        gp = getattr(getattr(job, "result", None), "gcode_path", None)
        if job is None:
            return jerr(404, "The hub no longer has this slice.", "Slice the model again to see its layers.")
        if not gp or not Path(gp).is_file():
            return jerr(404, "The G-code for this slice is no longer on the Mac.", "Slice the model again to see its layers.")
        path, source = gp, {"kind": "job", "job": str(job_id), "name": Path(gp).name}
    else:
        path, err = _model_path(body, (".gcode", ".gco", ".gc", ".3mf"))
        if err is not None:
            return err
        source = {"kind": "path", "name": Path(path).name}
        if path.lower().endswith(".3mf"):
            # A Bambu print file (`.gcode.3mf`): the printer prints `Metadata/plate_1.gcode` inside it, so that is its layers.
            # Every A1/H3C print is one, and its History row offered "See the layers" onto "nothing to show" (Mac UX sweep). A
            # model 3MF holds no G-code and is refused in words, as before.
            path = await asyncio.to_thread(_plate_gcode_of, Path(path))
            if path is None:
                return jerr(422, f"{source['name']} holds no sliced G-code, so it has no layers to show.",
                            "Open it in 3D instead, or slice it first.")
    first, count = body.get("from"), body.get("count", toolpaths_mod.MAX_WINDOW_LAYERS)
    for k, v in (("from", first), ("count", count)):
        if v is not None and (not isinstance(v, int) or isinstance(v, bool)):
            return jerr(422, f"{k} must be a whole number.", "")
    try:
        if body.get("wait") is False:
            # THE BACKGROUND PATH: a big print is read in its own thread, whole, and the app polls. An app that does not
            # send wait:false (build 40 and earlier) keeps the blocking path below, unchanged.
            tp, progress = toolpaths_mod.background(path)
            if tp is None:
                return web.json_response({"parsing": True, "progress": round(progress, 3),
                                          "reason": "The hub is still reading this G-code.",
                                          "fix": "Ask again in a moment."}, status=202)
        else:
            tp = await asyncio.to_thread(toolpaths_mod.toolpaths_for, path)
        if not tp.layers:
            return jerr(422, "This G-code has no layers in it to show.", "Slice the model again.")
        # Off the event loop: on a 3.5-million-run print building a summary or a window takes long enough to stall
        # every other request the hub is serving.
        if first is None:
            return web.json_response(await asyncio.to_thread(toolpaths_mod.summary, tp, source))
        return web.json_response(await asyncio.to_thread(
            toolpaths_mod.window, tp, first, count, travel=bool(body.get("travel")), scalars=body.get("scalars") is True,
            parts=body.get("parts") is True, part=body["part"] if isinstance(body.get("part"), int) else 0))
    except toolpaths_mod.ToolpathError as e:
        return jerr(422, e.reason, e.fix)


# ---- browsing the Mac's files (docs/HUB-API-CONTRACT.md, "Files") ---------------------------------------------
def _files_fail(e: FileBrowseError) -> web.Response:
    return jerr(e.status, e.reason, e.fix)


async def files_places(request: web.Request) -> web.Response:
    ctx: Context = request.app[CTX]

    def places() -> list[dict[str, Any]]:
        try:
            _folder(ctx).ensure()       # so the PrinterPilot place is there to be listed first; best effort
        except FolderError:
            pass
        return ctx.files.places()

    return web.json_response({"places": await asyncio.to_thread(places)})


async def files_list(request: web.Request) -> web.Response:
    ctx: Context = request.app[CTX]
    try:
        return web.json_response(await asyncio.to_thread(ctx.files.list_dir, request.query.get("path")))
    except FileBrowseError as e:
        return _files_fail(e)


@not_tunnelled      # the relay envelope carries JSON only, so file bytes go over the direct connection
async def files_content(request: web.Request) -> web.StreamResponse:
    ctx: Context = request.app[CTX]
    try:
        real = await asyncio.to_thread(_model_file, ctx, request.query.get("path"))
    except FileBrowseError as e:
        return _files_fail(e)
    return web.FileResponse(real, headers={"Content-Type": "application/octet-stream"})
async def library_delete(request: web.Request) -> web.Response:
    """Remove a model and its stored file. 204; 404 for an unknown id; 422 for a CAD design (not stored here)."""
    try:
        request.app[CTX].library.delete(request.match_info["id"])
    except LibraryError as e:
        return _library_fail(e)
    # An empty JSON body, not None: the relay turns a body-less response into a 502 (tunnel._body_of).
    return web.Response(status=204, body=b"", content_type="application/json")


async def library_rename(request: web.Request) -> web.Response:
    """Change a model's display name. Body `{"name": "..."}`. Returns the updated LibraryItem."""
    try:
        body = await request.json()
    except ValueError:
        return jerr(422, "The request was not valid JSON.", 'Send {"name": "New name"}.')
    if not isinstance(body, dict):
        return jerr(422, "The request must be an object.", 'Send {"name": "New name"}.')
    try:
        return web.json_response(request.app[CTX].library.rename(request.match_info["id"], body.get("name")))
    except LibraryError as e:
        return _library_fail(e)


# ---- cad (docs/HUB-API-CONTRACT.md, "Design (CAD)") -------------------------------------------------------------
def _cad(request: web.Request) -> CadService:
    ctx: Context = request.app[CTX]
    if ctx.cad is None:
        def slicer() -> SlicerService:       # the same lazily-created slicer the /v1/slicer routes use
            if ctx.slicer is None:
                ctx.slicer = SlicerService()
            return ctx.slicer

        def mirror(design_id: str, name: str, src: Path) -> None:
            """Every design the customer builds also lands in their PrinterPilot folder, which is where they
            look. Wired here rather than inside `CadService` so the CAD engine keeps knowing nothing about the
            customer's folder; `CadService._mirror_revision` logs a failure and never fails the build."""
            _folder(ctx).place_design(design_id, name, src)

        def model_file(model_id: str) -> tuple[Path, str]:
            """A Library model's file and name, for a design that starts from it ("Change this model"). Read only: the
            design stores its own copy. The same lookup, refusals and file kinds as the model tools."""
            return _meshwork(request)._model_path(model_id, "the model to start from")

        async def loaded(entry: dict[str, Any]) -> list[dict[str, Any]]:
            """A printer's loaded reels as it last reported them (read only), for a logo's colour-to-head match."""
            live = await ctx.manager.printer(str(entry["id"]))
            return list((live or {}).get("materials") or [])

        ctx.cad = CadService(paths.data_dir() / "cad", ProcessKernel(), slicer=slicer, mirror=mirror, model_file=model_file,
                             loaded=loaded)
    return ctx.cad


def _meshwork(request: web.Request) -> MeshWork:
    ctx: Context = request.app[CTX]
    if ctx.meshwork is None:
        def design_stl(design_id: str, rev: str | None) -> Path:
            cad = _cad(request)
            r = rev if rev not in (None, "head") else cad.store.head(design_id)[0]
            if r is None:
                raise CadError(404, "This design has no revisions yet.")
            return cad.export_file(design_id, r, "stl")[0]

        ctx.meshwork = MeshWork(ctx.library, paths.data_dir() / "cad" / "mesh-work", design_stl=design_stl)
    return ctx.meshwork


async def cad_mesh_combine(request: web.Request) -> web.Response:
    """Cut into, or add onto, a model the customer has as a mesh. The result is a NEW Library model."""
    body, err = await _json_body(request)
    if err is not None:
        return err
    try:
        out = await _meshwork(request).combine(body)
    except MeshWorkError as e:
        return jerr(e.status, e.reason, e.fix, **e.extra)
    except CadError as e:
        return _cad_fail(e)
    return web.json_response(out, status=201)


async def cad_model_inspect(request: web.Request) -> web.Response:
    """What is inside a multi-part model in the Library (a painted 3MF): its parts, sizes, colours, watertightness. Reads only."""
    body, err = await _json_body(request)
    if err is not None:
        return err
    try:
        out = await _meshwork(request).inspect(body)
    except MeshWorkError as e:
        return jerr(e.status, e.reason, e.fix, **e.extra)
    return web.json_response(out)


async def cad_model_edit(request: web.Request) -> web.Response:
    """Stretch a part, cut a hole, turn, mirror, lay flat or split a model. The result is a NEW Library model; the original is untouched."""
    body, err = await _json_body(request)
    if err is not None:
        return err
    try:
        out = await _meshwork(request).edit(body)
    except MeshWorkError as e:
        return jerr(e.status, e.reason, e.fix, **e.extra)
    return web.json_response(out, status=201)


async def cad_model_measure(request: web.Request) -> web.Response:
    """The distance between two points on a model in the Library, optionally snapped to its nearest corners. Reads only."""
    body, err = await _json_body(request)
    if err is not None:
        return err
    try:
        out = await _meshwork(request).measure(body)
    except MeshWorkError as e:
        return jerr(e.status, e.reason, e.fix, **e.extra)
    return web.json_response(out)


async def cad_model_from_step(request: web.Request) -> web.Response:
    """Turn a STEP file in the Library into a printable STL, as a NEW Library model. The STEP file is untouched."""
    body, err = await _json_body(request)
    if err is not None:
        return err
    try:
        out = await _meshwork(request).from_step(body)
    except MeshWorkError as e:
        return jerr(e.status, e.reason, e.fix, **e.extra)
    return web.json_response(out, status=201)


def _cad_entry(ctx: Context, pid: Any) -> tuple[dict[str, Any] | None, web.Response | None]:
    if pid in (None, ""):
        return None, None
    e = ctx.manager.entries.get(str(pid))
    if e is None:
        return None, jerr(404, "No such printer.")
    return {**e, "id": str(pid)}, None


def _cad_fail(e: CadError) -> web.Response:
    return jerr(e.status, e.reason, e.fix, **e.extra)


def _printer_for(request: web.Request, body: dict[str, Any], design_id: str) -> Any:
    """The printer named in the request, else the one this design was last checked against."""
    return body.get("printer") or _cad(request).last_printer(design_id, body.get("parent") or body.get("revision"))


def _revision_ids_ok(body: dict[str, Any]) -> web.Response | None:
    """parent / revision / printer must be text if present: anything else is the caller's mistake (422), not ours (500)."""
    for k in ("parent", "revision", "printer"):
        if body.get(k) is not None and not isinstance(body[k], str):
            return jerr(422, f"{k} must be text.", f"Pass {k} as the id string.")
    return None


def _hours(body: dict[str, Any]) -> tuple[float | None, web.Response | None]:
    h = body.get("max_print_hours")
    if h is None:
        return None, None
    if isinstance(h, bool) or not isinstance(h, (int, float)) or not 0.25 <= h <= 500:
        return None, jerr(422, "max_print_hours must be a number of hours between 0.25 and 500.")
    return float(h), None


async def cad_vocabulary(request: web.Request) -> web.Response:
    return web.json_response(cad_schema.vocabulary())


async def cad_sketch_solve(request: web.Request) -> web.Response:
    """Solve a constrained sketch: move its points until every rule and measurement holds, and say how many more are
    needed. Pure numpy in the hub (cad/sketch.py); no kernel, nothing written, no printer addressed."""
    body, err = await _json_body(request)
    if err is not None:
        return err
    from .cad import sketch as cad_sketch          # numpy is imported on first use, not at hub start
    try:
        sk = cad_sketch.parse_sketch(body.get("sketch"))
    except cad_sketch.SketchError as e:
        return jerr(422, e.reason, e.fix)
    return web.json_response(await asyncio.to_thread(cad_sketch.solve, sk))


async def cad_shapes(request: web.Request) -> web.Response:
    return web.json_response(_cad(request).shapes())


async def cad_kernel_status(request: web.Request) -> web.Response:
    """Is the design engine set up on this Mac? Plain words in ``message``."""
    return web.json_response(kernel_pack.status())


async def cad_shape_thumbnails(request: web.Request) -> web.Response:
    ids = request.query.get("ids")
    return web.json_response(await _cad(request).thumbnails([i for i in ids.split(",") if i][:64] if ids else None))


async def cad_preview(request: web.Request) -> web.Response:
    body, err = await _json_body(request)
    if err is not None:
        return err
    try:
        if "part" in body:          # a whole step list, while it is edited (E1); else one catalogue shape, as before
            data, info = await _cad(request).preview_part(body.get("part"), body.get("design"))
        else:
            data, info = await _cad(request).preview(body.get("kind"), body.get("params"))
    except CadError as e:
        return _cad_fail(e)
    headers = {"X-Size-Mm": ",".join(f"{x:g}" for x in info["size_mm"]),
               "X-Volume-Cm3": f"{info['volume_cm3']:g}", "Cache-Control": "no-store"}
    if "variables" in info:         # a whole step list (M4-1): what each variable works out to, as compact ASCII JSON
        headers["X-Variables"] = json.dumps(info["variables"], separators=(",", ":"), ensure_ascii=True)
    return web.Response(body=data, content_type="model/stl", headers=headers)


async def cad_designs_list(request: web.Request) -> web.Response:
    return web.json_response(_cad(request).list_designs())


async def cad_design_create(request: web.Request) -> web.Response:
    body, err = await _json_body(request)
    if err is not None:
        return err
    entry, err = _cad_entry(request.app[CTX], body.get("printer"))
    if err is not None:
        return err
    try:
        out = await _cad(request).create_design(body, entry)
    except CadError as e:
        return _cad_fail(e)
    return web.json_response(out, status=201, headers={"Location": f"/v1/cad/designs/{out['design']}"})


async def cad_design_get(request: web.Request) -> web.Response:
    try:
        return web.json_response(_cad(request).get_design(request.match_info["id"]))
    except CadError as e:
        return _cad_fail(e)


async def cad_revise(request: web.Request) -> web.Response:
    body, err = await _json_body(request)
    if err is not None:
        return err
    ctx: Context = request.app[CTX]
    err = _revision_ids_ok(body)
    if err is not None:
        return err
    entry, err = _cad_entry(ctx, _printer_for(request, body, request.match_info["id"]))
    if err is not None:
        return err
    provider = None
    if body.get("instruction") is not None:
        # The same door as every other ask: Claude on this Mac is set up on the spot when nothing is configured, and a
        # failure is the hub's own sentence. (It used to skip auto-setup, so "make it taller" said no AI was set up on
        # a hub where "describe a design" worked.)
        provider, err = await _ask_provider(request)
        if err is not None:
            return err
    try:
        out = await _cad(request).revise(request.match_info["id"], body, entry, provider)
    except CadError as e:
        return _cad_fail(e)
    return web.json_response(out, status=201 if out.get("changed") else 200)


async def cad_revision_get(request: web.Request) -> web.Response:
    entry, err = _cad_entry(request.app[CTX], request.query.get("printer"))
    if err is not None:
        return err
    try:
        return web.json_response(_cad(request).get_revision(request.match_info["id"], request.match_info["rev"], entry))
    except CadError as e:
        return _cad_fail(e)


async def cad_logo_colours(request: web.Request) -> web.Response:
    """A logo revision's colour -> head list, and, with ?printer=, what that printer's reels would get now."""
    entry, err = _cad_entry(request.app[CTX], request.query.get("printer"))
    if err is not None:
        return err
    try:
        return web.json_response(await _cad(request).logo_colours(request.match_info["id"], request.match_info["rev"], entry))
    except CadError as e:
        return _cad_fail(e)


CAD_TYPES = {"step": "application/step", "stl": "model/stl", "3mf": "model/3mf", "glb": "model/gltf-binary"}


async def cad_export(request: web.Request) -> web.StreamResponse:
    fmt = request.query.get("format", "")
    try:
        path, name = _cad(request).export_file(request.match_info["id"], request.match_info["rev"], fmt)
    except CadError as e:
        return _cad_fail(e)
    return web.FileResponse(path, headers={"Content-Type": CAD_TYPES[fmt],
                                           "Content-Disposition": f'attachment; filename="{name}"'})


async def cad_revision_time(request: web.Request) -> web.Response:
    body, err = await _json_body(request)
    if err is not None:
        return err
    hours, err = _hours(body)
    if err is not None:
        return err
    err = _revision_ids_ok(body)
    if err is not None:
        return err
    entry, err = _cad_entry(request.app[CTX], _printer_for(request, {**body, "revision": request.match_info["rev"]},
                                                           request.match_info["id"]))
    if err is not None:
        return err
    try:
        job = await _cad(request).print_time_for_revision(request.match_info["id"], request.match_info["rev"], entry, hours)
    except CadError as e:
        return _cad_fail(e)
    return web.json_response(job.to_dict(), status=202, headers={"Location": f"/v1/cad/jobs/{job.id}"})


async def cad_asset(request: web.Request) -> web.Response:
    try:
        data = await request.read()
    except web.HTTPRequestEntityTooLarge:
        return jerr(413, "That picture is over 1 MB.", "Use a smaller picture, or an SVG.")
    try:
        return web.json_response(await _cad(request).add_asset(request.match_info["id"], data), status=201)
    except CadError as e:
        return _cad_fail(e)


async def cad_job(request: web.Request) -> web.Response:
    try:
        return web.json_response(_cad(request).get_job(request.match_info["id"]).to_dict())
    except CadError as e:
        return _cad_fail(e)


# ---- filament reels (docs/HUB-API-CONTRACT.md, "Filament") ----------------------------------------------------
def _filament(request: web.Request) -> FilamentService:
    ctx: Context = request.app[CTX]
    if ctx.filament is None:
        ctx.filament = FilamentService(FilamentStore(), ctx.manager.get_driver, ctx.manager.printer)
    return ctx.filament


def _filament_err(e: FilamentError) -> web.Response:
    return jerr(e.status, e.reason, e.fix, **e.extra)


async def _filament_settled(request: web.Request, pids: list[str] | None = None) -> FilamentService:
    """The service, after drawing down any print that finished since the last look. Idempotent; a printer that
    cannot be asked is skipped, never an error."""
    svc = _filament(request)
    for pid in (pids if pids is not None else list(svc.store.read()["assignments"])):
        try:
            await svc.settle(pid)
        except FilamentError:
            raise
        except Exception:   # noqa: BLE001 - a printer that is away must not stop the customer seeing his reels
            pass
    return svc


async def _filament_body(request: web.Request) -> dict | web.Response:
    body = await _json_object(request)
    return jerr(400, "The request body must be a JSON object.") if body is None else body


async def filament_overview(request: web.Request) -> web.Response:
    try:
        return web.json_response((await _filament_settled(request)).overview())
    except FilamentError as e:
        return _filament_err(e)


async def filament_reel_create(request: web.Request) -> web.Response:
    body = await _filament_body(request)
    if isinstance(body, web.Response):
        return body
    try:
        svc = _filament(request)
        pid, slot = body.get("printer_id"), body.get("slot")
        if pid is not None and request.app[CTX].manager.get_driver(str(pid)) is None \
                and str(pid) not in request.app[CTX].manager.entries:
            return jerr(404, "No such printer.", "Pick one of your printers.")
        if pid is not None and slot is not None:
            live = await svc._live_slot(str(pid), str(slot)) if str(slot).isdigit() else None
            return web.json_response(svc.create_reel(body, live), status=201)
        return web.json_response(svc.create_reel(body), status=201)
    except FilamentError as e:
        return _filament_err(e)


async def filament_reel_get(request: web.Request) -> web.Response:
    try:
        svc = await _filament_settled(request)
        return web.json_response(svc.reel_view(request.match_info["id"]))
    except FilamentError as e:
        return _filament_err(e)


async def filament_reel_weigh(request: web.Request) -> web.Response:
    body = await _filament_body(request)
    if isinstance(body, web.Response):
        return body
    try:
        return web.json_response(_filament(request).weigh(request.match_info["id"], body))
    except FilamentError as e:
        return _filament_err(e)


async def filament_reel_answer(request: web.Request) -> web.Response:
    body = await _filament_body(request)
    if isinstance(body, web.Response):
        return body
    try:
        return web.json_response(await _filament(request).answer(request.match_info["id"], body))
    except FilamentError as e:
        return _filament_err(e)


async def filament_reel_retire(request: web.Request) -> web.Response:
    try:
        return web.json_response(_filament(request).retire(request.match_info["id"]))
    except FilamentError as e:
        return _filament_err(e)


async def filament_unattributed(request: web.Request) -> web.Response:
    body = await _filament_body(request)
    if isinstance(body, web.Response):
        return body
    key = body.get("key")
    if not isinstance(key, str) or not key:
        return jerr(422, "key is required.", "Use the key from the question.")
    try:
        return web.json_response(_filament(request).resolve_unattributed(key, body.get("reel_id")))
    except FilamentError as e:
        return _filament_err(e)


async def filament_printer(request: web.Request) -> web.Response:
    pid = request.match_info["id"]
    ctx: Context = request.app[CTX]
    live = await ctx.manager.printer(pid)
    if live is None:
        return jerr(404, "No such printer.")
    try:
        svc = await _filament_settled(request, [pid])
        return web.json_response(await svc.printer_view(pid, live))
    except FilamentError as e:
        return _filament_err(e)


async def filament_assign(request: web.Request) -> web.Response:
    body = await _filament_body(request)
    if isinstance(body, web.Response):
        return body
    reel_id = body.get("reel_id")
    if "colour_hex" in body and reel_id is None:
        # Wave 3a: save a colour on the hub's own reel record (a printer that stores none). Sends nothing to the printer.
        try:
            return web.json_response(await _filament(request).set_slot_colour(
                request.match_info["id"], request.match_info["slot"], body["colour_hex"]))
        except FilamentError as e:
            return _filament_err(e)
    if not isinstance(reel_id, str) or not reel_id:
        return jerr(422, "reel_id is required.", "Pick a reel.")
    try:
        return web.json_response(await _filament(request).assign(request.match_info["id"],
                                                                 request.match_info["slot"], reel_id))
    except FilamentError as e:
        return _filament_err(e)


async def filament_fullness(request: web.Request) -> web.Response:
    """"How full is this reel?" (FULLNESS-SPEC): `{fraction}` starts counting the reel the printer reports in that slot,
    and answers with the updated slot row (the same shape as `GET /v1/printers/{id}/filament`). Hub bookkeeping only:
    nothing is sent to the printer."""
    body = await _filament_body(request)
    if isinstance(body, web.Response):
        return body
    pid = request.match_info["id"]
    ctx: Context = request.app[CTX]
    if pid not in ctx.manager.entries:
        return jerr(404, "No such printer.", "Pick one of your printers.")
    try:
        return web.json_response(await _filament(request).set_fullness(pid, request.match_info["slot"],
                                                                       body.get("fraction")))
    except FilamentError as e:
        return _filament_err(e)


async def filament_unassign(request: web.Request) -> web.Response:
    try:
        ok = _filament(request).unassign(request.match_info["id"], request.match_info["slot"])
    except FilamentError as e:
        return _filament_err(e)
    return web.Response(status=204) if ok else jerr(404, "There is no reel in that slot.", "")


async def filament_adopt(request: web.Request) -> web.Response:
    body = await _json_object(request) or {}
    try:
        return web.json_response(await _filament(request).adopt(request.match_info["id"],
                                                                request.match_info["slot"], body), status=201)
    except FilamentError as e:
        return _filament_err(e)


async def filament_spoolman(request: web.Request) -> web.Response:
    """What the customer's own Spoolman holds, so an existing spool need not be retyped. Read-only."""
    pid = request.match_info["id"]
    try:
        out = await _filament(request).spoolman_list(pid)
    except FilamentError as e:
        return _filament_err(e)
    # `make_preset` on each spool: whether "Make a slicer preset" can be offered, and the preset already made from it.
    try:
        made = await asyncio.to_thread(request.app[CTX].my_presets.by_source, pid, spool_preset_mod.SOURCE_KIND)
    except my_presets_mod.PresetError:
        made = None                   # a damaged presets file must not hide the spools; the field is just absent
    if made is not None:
        out["spools"] = [{**s, "make_preset": spool_preset_mod.eligibility(s, made)} for s in out["spools"]]
    return web.json_response(out)


async def filament_spoolman_import(request: web.Request) -> web.Response:
    """Copy a Spoolman spool into a PrinterPilot reel. Nothing is written back to Spoolman (see filament.py)."""
    body = await _json_object(request) or {}
    try:
        return web.json_response(await _filament(request).import_spoolman(
            request.match_info["id"], request.match_info["spool"], body), status=201)
    except FilamentError as e:
        return _filament_err(e)


async def filament_fit(request: web.Request) -> web.Response:
    """Will this print finish on what is left? Read-only; a warning, never a block."""
    pid = request.match_info["id"]
    q = request.query
    need = None
    if q.get("need_mm"):
        try:
            need = float(q["need_mm"])
        except ValueError:
            return jerr(422, "need_mm must be a number of millimetres.", "")
    # One length PER FILAMENT, for a caller that parsed the file itself rather than naming a file on the printer.
    # The pre-flight check is that caller: it must read the G-code anyway to tell which machine it was sliced for,
    # so it already holds the numbers (a real U1 job reads 74218.50, 3890.88) and has no printer path to offer.
    per_tool = None
    if q.get("need_mm_per_tool"):
        try:
            per_tool = [float(x) for x in q["need_mm_per_tool"].split(",")]
        except ValueError:
            return jerr(422, "need_mm_per_tool must be filament lengths in millimetres separated by commas, "
                             "like 74218.5,3890.88.", "")
    tools = None
    if q.get("tools"):
        try:
            tools = [int(t) for t in q["tools"].split(",")]
        except ValueError:
            return jerr(422, "tools must be slot numbers separated by commas, like 0,2.", "")
    try:
        svc = await _filament_settled(request, [pid])
        return web.json_response(await svc.fit(pid, path=q.get("path") or None, need_mm=need,
                                               need_mm_per_tool=per_tool, tools=tools))
    except FilamentError as e:
        return _filament_err(e)


# ---- the print queue (docs/HUB-API-CONTRACT.md, "Queue") ------------------------------------------------------
def _queue(request: web.Request) -> QueueService:
    ctx: Context = request.app[CTX]
    if ctx.queue_service is None:
        ctx.queue_service = QueueService(ctx.queue, ctx.manager, ctx.executor,
                                         filament=lambda: _filament_for_preflight(ctx),
                                         on_sent=lambda pid, stored, path, adapt_job: _capture_sent(ctx, pid, stored, path,
                                                                                                    adapt_job))
    return ctx.queue_service


def _capture_sent(ctx: Context, pid: str, stored: str, path: Path, adapt_job: str | None) -> None:
    """The hub has just sent ``path`` to ``pid`` as ``stored``: keep it with the model it was prepared from, so this
    print's files are exact rather than linked by name later. Blocking; called off the loop."""
    source = None
    job = ctx.adapt.jobs.get(adapt_job) if (ctx.adapt and adapt_job) else None
    ap = getattr(getattr(job, "result", None), "adapted_path", None)
    if ap and Path(ap).is_file():
        source = Path(ap)
    _print_files(ctx).capture(pid, stored, path, source, made_by="PrinterPilot")


def _filament_for_preflight(ctx: Context) -> Any:
    """The filament service for the pre-flight "is there enough left" check, or None.

    **CALLED ON EVERY SEND, never once at startup.** `QueueService` is built on the first queue request and the
    filament service on its own first request, so resolving this once would let the order the two were first
    touched decide whether the check ever runs. Raised in review.

    **THIS IS ALSO A MERGE SEAM, deliberately shaped so that it cannot lie.** The service lives on the
    `filament/whats-left` branch; where that is not merged there is no `ctx.filament`, this returns None, the
    check reports itself SKIPPED and the send proceeds -- the right behaviour for a hub that genuinely cannot
    answer the question. On merge, `Context` gains the field and this starts returning it with no edit.

    `hasattr` rather than a bare `getattr(..., None)` is the difference between "not built here" and "built and
    silently not wired": once the field EXISTS, a None is logged rather than passed off as an absent feature. A
    check that quietly never runs is worse than one that is honestly missing.
    """
    if not hasattr(ctx, "filament"):
        return None                                   # pre-merge: the service does not exist on this branch
    service = ctx.filament
    if service is None:
        log.warning("the filament service exists but is not wired up, so the pre-flight filament check will "
                    "report itself skipped on this send")
    return service


def _queue_err(e: QueueError) -> web.Response:
    return jerr(e.status, e.reason, e.fix, **e.extra)


def _prepared_for(ctx: Context, pid: str) -> dict[str, Any] | None:
    e = ctx.manager.entries.get(pid)
    return None if e is None else {"printer_id": pid, "name": e.get("name") or pid,
                                   "brand": e.get("brand", ""), "model": e.get("model", "")}


def _ready_adapt_results(ctx: Context) -> list[tuple[str, Any]]:
    """(job id, result) for every finished adapt job whose prepared G-code is still on the hub's disk."""
    out = []
    for jid, job in (ctx.adapt.jobs.items() if ctx.adapt else []):
        r = job.result
        if (job.state == "done" and r is not None and r.ok and r.status == "ready" and r.gcode_path
                and Path(r.gcode_path).suffix.lower() in FILE_SUFFIXES and Path(r.gcode_path).is_file()):
            out.append((jid, r))
    return out


async def _queue_doc(request: web.Request) -> dict[str, Any]:
    """The whole queue as the apps read it: the queues in his order, every job with its plan, who is free, and when
    everything is done. Raises QueueError."""
    ctx: Context = request.app[CTX]
    svc = _queue(request)
    doc = await svc.view_with_ready()
    queues, entries = ctx.queue.snapshot()
    printers = await ctx.manager.printers()
    fs = getattr(ctx, "filament", None)              # absent or not built yet: the reel check is simply not run

    async def bias_of(pid: str) -> float | None:
        drv = ctx.manager.get_driver(pid)
        return await drv.eta_bias() if drv is not None else None

    def path_of(e: dict[str, Any]) -> Path | None:
        return ctx.queue.file_path(e) if pq.kind_of(e) == pq.KIND_FILE else None

    try:
        await queue_plan.build(doc, queues=pq.all_queues(queues, entries), entries=entries, printers=printers,
                               printer_cfg=dict(ctx.manager.entries), path_of=path_of, bias_of=bias_of,
                               filament_fit=(fs.fit if fs is not None else None))
    except Exception:                                    # noqa: BLE001 - the queue still lists without its plan
        log.exception("could not work out the queue's plan")
        doc.setdefault("forecast", None)
    # WHERE EACH QUEUED G-CODE IS ON THE HUB, so a viewer can show its layers (`POST /v1/preview/toolpaths {path}`, the same
    # read-only gate as any G-code on the hub). Additive; a job whose file is missing gets none. (Mac UX sweep: a queued
    # job's viewer had no layers at all.)
    by_id = {e.get("id"): e for e in entries}
    for e in doc.get("entries") or []:
        raw = by_id.get(e.get("id")) if isinstance(e, dict) else None
        path = path_of(raw) if raw is not None else None
        if path is not None and path.suffix.lower() in (".gcode", ".gco", ".gc") and path.is_file():
            e["gcode_path"] = str(path)
    return doc


async def queue_list(request: web.Request) -> web.Response:
    try:
        return web.json_response(await _queue_doc(request))
    except QueueError as e:
        return _queue_err(e)


async def queue_candidates(request: web.Request) -> web.Response:
    """Prepared files that are ready to queue and not queued yet: what the app's Add button offers."""
    ctx: Context = request.app[CTX]
    try:
        queued = {e.get("adapt_job") for e in ctx.queue.entries()}
    except QueueError as e:
        return _queue_err(e)
    return web.json_response([
        {"adapt_job": jid, "name": display_name(Path(r.source_name).name or r.source_name), "printer_id": r.printer_id,
         "printer_name": r.printer_name, "size_bytes": Path(r.gcode_path).stat().st_size}
        for jid, r in _ready_adapt_results(ctx) if jid not in queued])


async def queue_candidate_picture_route(request: web.Request) -> web.Response:
    """The picture inside a prepared file that is waiting to be queued (the adapt result's G-code)."""
    ctx: Context = request.app[CTX]
    jid = request.match_info["adapt_job"]
    row = next((r for j, r in _ready_adapt_results(ctx) if j == jid), None)
    prefer = thumbnails.PREFER_LARGE if request.query.get("size") == "large" else thumbnails.PREFER_SMALL

    # The G-code's own picture first; when the slicer wrote none (Orca's command line often does not), the picture of the
    # prepared 3MF this G-code was sliced from: the model. Without this the plate preview, straight after a slice, said "Slicing
    # it adds one".
    def made_from(_gcode: Path, want: str) -> tuple[bytes, Path] | None:
        made = getattr(row, "adapted_path", None) if row is not None else None
        src = Path(made) if made else None
        if src is None or src.suffix.lower() != ".3mf" or not src.is_file():
            return None
        pic = thumbnails.from_3mf(src, want)
        return (pic, src) if pic else None

    found = (await asyncio.to_thread(print_picture.local_picture, Path(row.gcode_path), prefer,
                                     drawn=_previews(ctx).cached, project=made_from)) if row is not None else None
    if not found:
        why = ("That prepared file is not available any more." if row is None
               else "This prepared file has no picture inside it. Slicing it adds one.")
        return web.json_response({"reason": why, "fix": "", "source": "none"}, status=404,
                                 headers={"X-Picture-Source": "none", "X-Picture-Why": why})
    return web.Response(body=found[0], content_type=thumbnails.content_type(found[0]),
                        headers={"Cache-Control": "private, max-age=3600", "X-Picture-Source": found[1]})


def _file_says(path: str) -> Any:
    try:
        return adapt_source.read_origin(path)
    except Exception:                                    # noqa: BLE001 - a file that will not read says nothing
        return None


def _queue_for_add(ctx: Context, body: dict[str, Any]) -> tuple[str | None, str | None, web.Response | None]:
    """(queue_id, legacy target_printer, error) for an add. `queue` names one of his queues. `printer` is the older
    form: that printer's own queue when there is one, else the job is kept for exactly that printer as before. Neither
    means the "All printers" queue."""
    qid = body.get("queue")
    if qid is not None:
        if not isinstance(qid, str) or not any(q["id"] == qid for q in ctx.queue.queues()):
            return None, None, jerr(404, "No such queue.", "Pull down to refresh your queues and pick one.")
        return qid, None, None
    target = body.get("printer")
    if target is not None and (not isinstance(target, str) or target not in ctx.manager.entries):
        return None, None, jerr(404, "No such printer.", "Pick one of your printers, or leave it as any printer.")
    queues = ctx.queue.queues()
    if target is not None:
        own = next((q for q in queues if q.get("printers") == [target]), None)
        return (own["id"], None, None) if own else (None, target, None)
    allq = next((q for q in queues if q.get("printers") == pq.ALL), None)
    return (allq["id"] if allq else None), None, None


async def queue_add(request: web.Request) -> web.Response:
    """Add a job to a queue. One of: `adapt_job` (a file Make prepared), `path` + `prepared_for` (a G-code file on the
    hub's Mac), `library_id` (a Library model: a G-code file is queued ready to start, anything else as "not prepared
    yet"), `printer_file: {printer, path}` (a file already on a printer), or `url` (a MakerWorld / Printables page).
    Plus optional `queue` (or the older `printer`), `name`, and `replaces` (the model row a prepared file takes the place
    of). Nothing is started."""
    ctx: Context = request.app[CTX]
    body, err = await _json_body(request)
    if err is not None:
        return err
    try:
        await asyncio.to_thread(ctx.queue.ensure_defaults,
                                [(p, (e.get("name") or p)) for p, e in ctx.manager.entries.items()])
    except QueueError as e:
        return _queue_err(e)
    qid, target, err = _queue_for_add(ctx, body)
    if err is not None:
        return err
    name = body.get("name")
    if name is not None and not isinstance(name, str):
        return jerr(422, "name must be text.", "")
    replaces = body.get("replaces")
    if replaces is not None and not isinstance(replaces, str):
        return jerr(422, "replaces must be a job id.", "")
    if replaces is not None and "queue" not in body and "printer" not in body:
        qid, target = None, None                      # the prepared file takes the model's queue as well as its place
    ref_kind = ("printer_file" if body.get("printer_file") is not None else
                "link" if body.get("url") is not None else None)
    try:
        if ref_kind == "printer_file":
            explicit = body.get("queue") is not None or body.get("printer") is not None
            return await _queue_add_printer_file(request, body["printer_file"], name,
                                                 qid if explicit else None, target if explicit else None)
        if ref_kind == "link":
            return await _queue_add_link(request, body, name, qid, target)
    except QueueError as e:
        return _queue_err(e)
    job_id = body.get("adapt_job")
    file_says = None
    lib_id = body.get("library_id")
    if lib_id is not None:
        lib = ctx.library.entry(str(lib_id)) if isinstance(lib_id, str) else None
        if lib is None:
            return jerr(404, "That model is not in your Library any more.", "Pull down to refresh the Library.")
        view = ctx.library.view(lib)
        lpath = view.get("path")
        if not lpath or Path(lpath).suffix.lower() not in FILE_SUFFIXES:
            # Not a prepared file: queued as a reminder, and its row offers Prepare.
            try:
                entry = await asyncio.to_thread(
                    ctx.queue.add_reference, "model", name=(name or view.get("name") or "Model"), queue_id=qid,
                    target_printer=target,
                    fields={"library_id": lib["id"], "source_url": view.get("source_url"),
                            "thumbnail_url": view.get("thumbnail_url")})
            except QueueError as e:
                return _queue_err(e)
            return web.json_response(_queue_public(request, entry), status=201)
        body = {**body, "path": lpath, "name": name or view.get("name")}
        name = body["name"]
    if job_id is not None:
        match = dict(_ready_adapt_results(ctx)).get(str(job_id))
        if match is None:
            return jerr(404, "That prepared file is not available any more.",
                        "Prepare it again, then add it to the queue.")
        source, made_for = match.gcode_path, match.printer_id
        if not name and getattr(match, "source_name", None):
            # The MODEL's name, not the sliced file's ("plate_1.gcode" read "plate 1" in Jobs; real-maker check). The
            # candidates route already names it this way.
            name = display_name(Path(match.source_name).name)
    else:
        source, err = _model_path(body, FILE_SUFFIXES + pq.PROJECT_SUFFIXES)
        if err is not None:
            return err
        if Path(source).suffix.lower() in pq.PROJECT_SUFFIXES and not await asyncio.to_thread(pq.is_sliced_project,
                                                                                               Path(source)):
            return jerr(422, f"{Path(source).name} has not been sliced, so there is nothing in it to print yet.",
                        "Add it to the Library and Prepare it, or slice it and add the sliced .gcode.3mf.")
        made_for = body.get("prepared_for")
        file_says = await asyncio.to_thread(_file_says, source)
        if made_for is None:
            # The file KNOWS which printer it was sliced for, so the customer is not asked. One match among their
            # printers is used; none or several is the old question, asked with what the file said.
            hits = gcode_open.matching_printers(file_says, ctx.manager.entries) if file_says else []
            if len(hits) == 1:
                made_for = hits[0]
            else:
                said = file_says.printer_name if file_says and file_says.printer_name else None
                return jerr(422, "prepared_for is required.",
                            (f"This file says it was made for {said}, which is not one of your printers, or is more than one of them. "
                             if said else "This file does not say which printer it was made for. ")
                            + "Say which of your printers it was prepared for.")
        if not isinstance(made_for, str) or made_for not in ctx.manager.entries:
            return jerr(422, "prepared_for is required.", "Say which of your printers this file was prepared for.")
    pf = _prepared_for(ctx, made_for)
    if pf is None:
        return jerr(404, "The printer this file was prepared for is no longer paired.", "Prepare it again for a current printer.")
    try:
        entry = await asyncio.to_thread(ctx.queue.add, Path(source), name=name, target_printer=target, prepared_for=pf,
                                        adapt_job=str(job_id) if job_id is not None else None, queue_id=qid,
                                        replaces=replaces,
                                        extra={"library_id": lib_id} if isinstance(lib_id, str) else None)
    except QueueError as e:
        return _queue_err(e)
    # READY MEANS LOADED: queued for one printer, the file goes onto that printer in the background.
    _queue(request).request_preload(entry["id"])
    out = _queue_public(request, entry)
    if job_id is None and file_says is not None:
        # The customer said one printer and the file says another: queued, because it is their machine, and said
        # plainly now rather than at the Start tap. `compatible` and the pre-flight check still run at Start.
        fit = gcode_open.fit_for(file_says, {**ctx.manager.entries[made_for], "id": made_for})
        if fit["fit"] == "mismatch":
            out["note"] = f"{fit['sentence']} {fit['consequence']}".strip()
    return web.json_response(out, status=201)


def _queue_public(request: web.Request, entry: dict[str, Any]) -> dict[str, Any]:
    ctx: Context = request.app[CTX]
    return _queue(request).public(entry, ctx.queue.queues())


async def _queue_add_printer_file(request: web.Request, raw: Any, name: Any, qid: str | None,
                                  target: str | None) -> web.Response:
    """A file already on one printer. Its time and weight are read from the printer now (a GET), so the row can
    say them; nothing is copied and nothing is sent."""
    ctx: Context = request.app[CTX]
    if not isinstance(raw, dict) or not isinstance(raw.get("printer"), str) or not isinstance(raw.get("path"), str) \
            or not raw["path"]:
        return jerr(422, "printer_file needs the printer and the file's path on it.", "")
    pid, rpath = raw["printer"], raw["path"]
    if pid not in ctx.manager.entries:
        return jerr(404, "No such printer.", "Pick one of your printers.")
    if qid is None and target is None:
        own = next((q for q in ctx.queue.queues() if q.get("printers") == [pid]), None)
        qid, target = (own["id"], None) if own else (None, pid)
    if qid is not None:
        q = next((q for q in ctx.queue.queues() if q["id"] == qid), None)
        if q is not None and not pq.links(q, pid):
            pname = ctx.manager.entries[pid].get("name") or pid
            return jerr(422, f"That file is on {pname}, and {q.get('name') or 'that queue'} does not print on {pname}.",
                        f"Add it to a queue that prints on {pname}. A file on a printer can only print on that printer.")
    elif target is not None and target != pid:
        return jerr(422, "A file on a printer can only print on that printer.", "Add it to that printer's queue.")
    facts: dict[str, Any] = {}
    drv = ctx.manager.get_driver(pid)
    shown = name if isinstance(name, str) and name.strip() else display_name(Path(rpath).name)
    # NOTHING IS QUEUED WITH THE BED UNDER 50 C (bed_floor.py), a file already on a printer included: read from the printer itself
    # (one metadata GET, one Range GET), as its start is. A file that cannot be read is queued and its start reads it again; that is
    # the floor's own rule for "cannot tell".
    reader = getattr(drv, "bed_reading", None) if drv is not None else None
    if reader is not None:
        try:
            cold = bed_floor.refusal(await asyncio.wait_for(reader(rpath), 15), shown)
        except Exception as e:                            # noqa: BLE001 - unreadable is "cannot tell"
            log.info("bed floor: could not read %s on %s before queueing it: %s", rpath, pid, type(e).__name__)
            cold = None
        if cold is not None:
            return jerr(422, cold[0] + " It was not queued.", cold[1])
    if drv is not None:
        try:
            meta = await asyncio.wait_for(drv.file_metadata(rpath), 10)
            t, g, mm = meta.get("estimated_time_s"), meta.get("filament_weight_g"), meta.get("filament_total_mm")
            facts = {"time_s": int(t) if isinstance(t, (int, float)) and t > 0 else None,
                     "grams": float(g) if isinstance(g, (int, float)) and g > 0 else None,
                     "filament_mm": [float(mm)] if isinstance(mm, (int, float)) and mm > 0 else None}
        except Exception as e:                            # noqa: BLE001 - queued anyway; the row says it is not known
            log.info("no facts for %s on %s: %s", rpath, pid, type(e).__name__)
    entry = await asyncio.to_thread(
        ctx.queue.add_reference, "printer_file", name=shown,
        queue_id=qid, target_printer=target, prepared_for=_prepared_for(ctx, pid),
        fields={"on_printer": pid, "printer_path": rpath, "facts": facts})
    return web.json_response(_queue_public(request, entry), status=201)


async def _queue_add_link(request: web.Request, body: dict[str, Any], name: Any, qid: str | None,
                          target: str | None) -> web.Response:
    ctx: Context = request.app[CTX]
    url = body.get("url")
    if not isinstance(url, str) or not re.match(r"^https?://", url) or len(url) > 2000:
        return jerr(422, "url must be a web address.", "Use the model page's address.")
    thumb = body.get("thumbnail_url")
    title = name if isinstance(name, str) and name.strip() else (body.get("title") if isinstance(body.get("title"), str)
                                                                  else "")
    entry = await asyncio.to_thread(
        ctx.queue.add_reference, "link", name=(title or lists_mod.site_of(url) or "Saved link"), queue_id=qid,
        target_printer=target,
        fields={"url": url, "site": lists_mod.site_of(url),
                "thumbnail_url": thumb if isinstance(thumb, str) and re.match(r"^https?://", thumb) else None})
    return web.json_response(_queue_public(request, entry), status=201)


async def queue_remove(request: web.Request) -> web.Response:
    eid = request.match_info["id"]
    svc = _queue(request)
    if eid in svc.busy_entries():
        return jerr(409, "That job is being sent to a printer right now.", "Wait for it to finish.")
    try:
        entry = request.app[CTX].queue.get(eid)
        if not request.app[CTX].queue.remove(eid):
            return jerr(404, "That job is not in the queue.", "Pull down to refresh the queue.")
    except QueueError as e:
        return _queue_err(e)
    svc.transfers.pop(eid, None)
    svc.cancel_preload(eid)
    out: dict[str, Any] = {"removed": eid}
    ld = (entry or {}).get("loaded") or {}
    if ld.get("state") == "on_printer":
        # His file on his printer: never deleted by the queue. Said, so he knows where it still is.
        out["printer_copy"] = {"printer_id": ld.get("printer_id"), "path": ld.get("path"),
                               "sentence": f"The copy on the {ld.get('printer_name') or 'printer'} was left there. "
                                           "Delete it from the printer's files if you no longer want it."}
    return web.json_response(out)


async def queue_reorder(request: web.Request) -> web.Response:
    """`{order}` is every job's id (the old whole-list form), or `{queue, order}` is every id in ONE queue."""
    body, err = await _json_body(request)
    if err is not None:
        return err
    order = body.get("order")
    if not isinstance(order, list) or not all(isinstance(i, str) for i in order):
        return jerr(422, "order must be a list of every job's id.", "Send the ids in the order you want them.")
    scope = body.get("queue")
    if scope is not None and not isinstance(scope, str):
        return jerr(422, "queue must be a queue id.", "")
    try:
        request.app[CTX].queue.reorder(order, scope)
        return web.json_response(await _queue_doc(request))
    except QueueError as e:
        return _queue_err(e)


async def queue_edit(request: web.Request) -> web.Response:
    """`PATCH /v1/queue/{id}` `{queue?, name?}`: move a job to another of his queues (it goes last there), or rename it.
    Changes the hub's list and nothing on a printer."""
    ctx: Context = request.app[CTX]
    body, err = await _json_body(request)
    if err is not None:
        return err
    eid = request.match_info["id"]
    svc = _queue(request)
    if eid in svc.busy_entries():
        return jerr(409, "That job is being sent to a printer right now.", "Wait for it to finish.")
    name = body.get("name")
    if name is not None and (not isinstance(name, str) or not name.strip() or len(name) > 200):
        return jerr(422, "A job needs a name of up to 200 characters.", "")
    try:
        queues = ctx.queue.queues()
        entry = ctx.queue.get(eid)
        if entry is None:
            return jerr(404, "That job is not in the queue.", "Pull down to refresh the queue.")
        dest_id = body.get("queue")
        if dest_id is not None:
            dest = next((q for q in queues if q["id"] == dest_id), None)
            if dest is None:
                return jerr(404, "No such queue.", "Pull down to refresh your queues and pick one.")
            printers = await ctx.manager.printers()
            linked = [p for p in printers if pq.links(dest, p["id"])]
            if pq.startable(entry) and linked and not any(pq.compatible(entry, p) for p in linked):
                # Said BEFORE moving it, because a job that cannot start anywhere in its new queue is a job he will
                # only find out about when he taps Start.
                if pq.kind_of(entry) == pq.KIND_PRINTER_FILE:
                    on = ctx.manager.entries.get(entry.get("on_printer") or "", {}).get("name") or "another printer"
                    return jerr(422, f"{entry['name']} is a file on {on}'s own storage, and {dest.get('name')} does not "
                                     f"print on {on}.", f"Move it to a queue that prints on {on}.")
                pf = entry.get("prepared_for") or {}
                was = " ".join(x for x in (pf.get("brand"), pf.get("model")) if x) or "another printer"
                return jerr(422, f"{entry['name']} was prepared for {was}, and none of {dest.get('name')}'s printers is one.",
                            "Prepare it again in Make for a printer in that queue, or pick a queue with that printer.")
            hit = ctx.queue.move(eid, dest_id, name=name.strip() if name else None)
        else:
            hit = ctx.queue.rename(eid, name.strip()) if name else entry
        if hit is None:
            return jerr(404, "That job is not in the queue.", "Pull down to refresh the queue.")
        if dest_id is not None:
            svc._problem(eid, None)               # a refusal from its old queue's printers no longer applies
            svc.request_preload(eid)              # a queue for one printer: its file goes onto that printer
        return web.json_response(await _queue_doc(request))
    except QueueError as e:
        return _queue_err(e)


# ---- named queues ------------------------------------------------------------------------------------------
async def queues_create(request: web.Request) -> web.Response:
    """`POST /v1/queues` `{name, printers: [id...] | "all"}` -> the whole queue view."""
    ctx: Context = request.app[CTX]
    body, err = await _json_body(request)
    if err is not None:
        return err
    try:
        name = pq.clean_queue_name(body.get("name"))
        links_ = pq.clean_links(body.get("printers"), list(ctx.manager.entries))
        q = ctx.queue.create_queue(name, links_)
        doc = await _queue_doc(request)
        doc["created"] = q["id"]
        return web.json_response(doc, status=201)
    except QueueError as e:
        return _queue_err(e)


async def queues_edit(request: web.Request) -> web.Response:
    """`PATCH /v1/queues/{id}` `{name?, printers?}`: rename or relink. Its jobs stay in it, in order."""
    ctx: Context = request.app[CTX]
    body, err = await _json_body(request)
    if err is not None:
        return err
    try:
        name = pq.clean_queue_name(body["name"]) if "name" in body else None
        links_ = pq.clean_links(body["printers"], list(ctx.manager.entries)) if "printers" in body else None
        if ctx.queue.edit_queue(request.match_info["id"], name=name, printers=links_) is None:
            return jerr(404, "No such queue.", "Pull down to refresh your queues.")
        return web.json_response(await _queue_doc(request))
    except QueueError as e:
        return _queue_err(e)


async def queues_delete(request: web.Request) -> web.Response:
    """`DELETE /v1/queues/{id}?move_to={queue id}`. A queue with jobs in it needs `move_to`: its jobs go to the end of
    that queue. Without it, `409` and nothing changes. Deletes no file anywhere."""
    ctx: Context = request.app[CTX]
    qid = request.match_info["id"]
    svc = _queue(request)
    try:
        queues, entries = ctx.queue.snapshot()
        if any(pq.queue_of(e, queues)["id"] == qid and e["id"] in svc.busy_entries() for e in entries):
            return jerr(409, "A job in that queue is being sent to a printer right now.", "Wait for it to finish.")
        if not ctx.queue.delete_queue(qid, request.query.get("move_to") or None):
            return jerr(404, "No such queue.", "Pull down to refresh your queues.")
        return web.json_response(await _queue_doc(request))
    except QueueError as e:
        return _queue_err(e)


async def queues_order(request: web.Request) -> web.Response:
    """`PUT /v1/queues/order` `{order: [queue id...]}`: every queue once. The order is the priority a free printer is
    offered jobs in."""
    ctx: Context = request.app[CTX]
    body, err = await _json_body(request)
    if err is not None:
        return err
    order = body.get("order")
    if not isinstance(order, list) or not all(isinstance(i, str) for i in order):
        return jerr(422, "order must be a list of every queue's id.", "")
    try:
        ctx.queue.order_queues(order)
        return web.json_response(await _queue_doc(request))
    except QueueError as e:
        return _queue_err(e)


async def queue_start(request: web.Request) -> web.Response:
    try:
        body = await request.json() if request.can_read_body else {}
    except ValueError:
        return jerr(400, "The request was not valid JSON.")
    if not isinstance(body, dict):
        return jerr(400, "The request body must be an object.")
    printer = body.get("printer")
    if printer is not None and not isinstance(printer, str):
        return jerr(422, "printer must be a printer id.", "")
    # `send_anyway` overrides a pre-flight STOP and nothing else (see QueueService.start). A 412 carries the
    # report that explains what the customer would be overruling, so the app never asks them to agree to
    # something it has not shown them.
    anyway = body.get("send_anyway", False)
    if not isinstance(anyway, bool):
        return jerr(422, "send_anyway must be true or false.", "")
    # A MULTI-TOOL BAMBU (the H3C): the customer confirms which tray each colour comes from, and may say to use a
    # tray whose colour differs (never a different material). See QueueService.start and drivers/bambu_mapping.py.
    confirmed, mismatch = body.get("mapping_confirmed", False), body.get("allow_colour_mismatch", False)
    if not isinstance(confirmed, bool) or not isinstance(mismatch, bool):
        return jerr(422, "mapping_confirmed and allow_colour_mismatch must be true or false.", "")
    trays = body.get("trays")
    if trays is not None and not isinstance(trays, dict):
        return jerr(422, "trays must map each colour number to a tray slot.", 'Send {"1": 28, "2": 30}.')
    eid = request.match_info["id"]
    try:
        t = await _queue(request).start(eid, printer, send_anyway=anyway, mapping_confirmed=confirmed,
                                        allow_colour_mismatch=mismatch, trays=trays)
    except QueueError as e:
        return _queue_err(e)
    return web.json_response(t.to_dict(), status=202, headers={"Location": f"/v1/queue/{eid}/transfer"})


async def queue_tools(request: web.Request) -> web.Response:
    """BEFORE STARTING a queued job on a multi-tool Bambu: the colours it was sliced with and the trays loaded now, in the
    `files/tools` shape (HUB-API-EXTENSIONS §6 and §8). `?printer=<id>`. Read-only."""
    q = _queue(request)
    entry = q.store.get(request.match_info["id"])
    if entry is None:
        return jerr(404, "That job is not in the queue any more.", "Pull down to refresh the queue.")
    pid = request.query.get("printer") or entry.get("target_printer") or ""
    drv = request.app[CTX].manager.get_driver(pid) if pid else None
    if drv is None:
        return jerr(404, "Say which printer (printer=<id>).", "")
    path = q.store.file_path(entry)
    if not hasattr(drv, "local_file_tools"):
        out = {"file": entry.get("file_name"), "needs_mapping": False, "heads": [], "tools": []}
    else:
        out = await drv.local_file_tools(path)
    # THE START SHEET IN ONE CALL: the bed, the time and the weight beside the trays, from the file itself.
    try:
        facts = await asyncio.to_thread(queue_plan.file_facts_for, entry, path if path.is_file() else None)
        bed = await asyncio.to_thread(queue_plan.bed_c_for, entry, path)
    except Exception:                                    # noqa: BLE001 - the trays still answer without them
        log.exception("could not read a queued file's facts for its start sheet")
        facts, bed = {}, None
    out["bed_c"] = bed
    if out.get("time_s") is None:
        out["time_s"] = facts.get("time_s")
    if out.get("grams") is None:
        out["grams"] = facts.get("grams")
    for row in out.get("tools") or []:
        if "needs_colour_name" not in row and row.get("needs_colour_hex"):
            row["needs_colour_name"] = colour_names.colour_name(row["needs_colour_hex"])
    out.setdefault("missing_colours", [])
    out.setdefault("missing_sentence", None)
    return web.json_response(out)


async def queue_load(request: web.Request) -> web.Response:
    """`POST /v1/queue/{id}/load`: put this job's file on its printer now, in the background (READY MEANS LOADED). The
    same rules as when it was queued: bed floor, pre-flight, free space, nothing overwritten, a same-name same-size copy
    adopted. `202` with the job; its `loaded` says how it went. Nothing is started."""
    svc = _queue(request)
    eid = request.match_info["id"]
    try:
        entry = svc.store.get(eid)
        if entry is None:
            return jerr(404, "That job is not in the queue any more.", "Pull down to refresh the queue.")
        await svc.preload_target(entry)
    except QueueError as e:
        return _queue_err(e)
    svc.request_preload(eid)
    return web.json_response(_queue_public(request, svc.store.get(eid) or entry), status=202)


async def queue_transfer(request: web.Request) -> web.Response:
    t = _queue(request).transfers.get(request.match_info["id"])
    return web.json_response(t.to_dict()) if t else jerr(404, "Nothing has been sent for that job.", "")


# ---- lists (docs/HUB-API-CONTRACT.md, "Lists") ------------------------------------------------------------------
def _list_err(e: "lists_mod.ListError") -> web.Response:
    return jerr(e.status, e.reason, e.fix)


async def _lists_doc(ctx: Context) -> dict[str, Any]:
    lists = await asyncio.to_thread(ctx.lists.all)
    return {"lists": await asyncio.to_thread(lists_mod.view, lists, ctx.library)}


async def lists_get(request: web.Request) -> web.Response:
    try:
        return web.json_response(await _lists_doc(request.app[CTX]))
    except lists_mod.ListError as e:
        return _list_err(e)


async def lists_create(request: web.Request) -> web.Response:
    ctx: Context = request.app[CTX]
    body, err = await _json_body(request)
    if err is not None:
        return err
    try:
        new = await asyncio.to_thread(ctx.lists.create, lists_mod.clean_name(body.get("name")))
        doc = await _lists_doc(ctx)
        doc["created"] = new["id"]
        return web.json_response(doc, status=201)
    except lists_mod.ListError as e:
        return _list_err(e)


async def lists_rename(request: web.Request) -> web.Response:
    ctx: Context = request.app[CTX]
    body, err = await _json_body(request)
    if err is not None:
        return err
    try:
        await asyncio.to_thread(ctx.lists.rename, request.match_info["id"], lists_mod.clean_name(body.get("name")))
        return web.json_response(await _lists_doc(ctx))
    except lists_mod.ListError as e:
        return _list_err(e)


async def lists_delete(request: web.Request) -> web.Response:
    ctx: Context = request.app[CTX]
    try:
        await asyncio.to_thread(ctx.lists.delete, request.match_info["id"])
        return web.json_response(await _lists_doc(ctx))
    except lists_mod.ListError as e:
        return _list_err(e)


async def _id_list(request: web.Request) -> tuple[list[str] | None, web.Response | None]:
    body, err = await _json_body(request)
    if err is not None:
        return None, err
    order = body.get("order")
    if not isinstance(order, list) or not all(isinstance(i, str) for i in order):
        return None, jerr(422, "order must be a list of every id, once each.", "")
    return order, None


async def lists_order(request: web.Request) -> web.Response:
    ctx: Context = request.app[CTX]
    order, err = await _id_list(request)
    if err is not None:
        return err
    try:
        await asyncio.to_thread(ctx.lists.order, order)
        return web.json_response(await _lists_doc(ctx))
    except lists_mod.ListError as e:
        return _list_err(e)


async def lists_add_item(request: web.Request) -> web.Response:
    """`POST /v1/lists/{id}/items` `{library_id}` or `{url, title?, thumbnail_url?}`. `201` new, `200` already there."""
    ctx: Context = request.app[CTX]
    body, err = await _json_body(request)
    if err is not None:
        return err
    try:
        item = lists_mod.item_from_body(body, ctx.library)
        it, created = await asyncio.to_thread(ctx.lists.add_item, request.match_info["id"], item)
        doc = await _lists_doc(ctx)
        doc["item"] = it["id"]
        doc["created"] = created
        return web.json_response(doc, status=201 if created else 200)
    except lists_mod.ListError as e:
        return _list_err(e)


async def lists_remove_item(request: web.Request) -> web.Response:
    ctx: Context = request.app[CTX]
    try:
        await asyncio.to_thread(ctx.lists.remove_item, request.match_info["id"], request.match_info["item"])
        return web.json_response(await _lists_doc(ctx))
    except lists_mod.ListError as e:
        return _list_err(e)


async def lists_move_item(request: web.Request) -> web.Response:
    """`PATCH /v1/lists/{id}/items/{item}` `{list}`: move it to another list."""
    ctx: Context = request.app[CTX]
    body, err = await _json_body(request)
    if err is not None:
        return err
    to = body.get("list")
    if not isinstance(to, str):
        return jerr(422, "Say which list to move it to.", "")
    try:
        await asyncio.to_thread(ctx.lists.move_item, request.match_info["id"], request.match_info["item"], to)
        return web.json_response(await _lists_doc(ctx))
    except lists_mod.ListError as e:
        return _list_err(e)


async def lists_order_items(request: web.Request) -> web.Response:
    ctx: Context = request.app[CTX]
    order, err = await _id_list(request)
    if err is not None:
        return err
    try:
        await asyncio.to_thread(ctx.lists.order_items, request.match_info["id"], order)
        return web.json_response(await _lists_doc(ctx))
    except lists_mod.ListError as e:
        return _list_err(e)


async def lists_item_picture(request: web.Request) -> web.Response:
    """The picture of a list item: the model's own (embedded, else drawn) for a Library model, the site's cover for a
    link. `404` with a sentence when there is none; the app draws the kind icon."""
    ctx: Context = request.app[CTX]
    it = await asyncio.to_thread(ctx.lists.item, request.match_info["id"], request.match_info["item"])
    if it is None:
        return jerr(404, "That item is not on the list any more.")
    prefer = thumbnails.PREFER_LARGE if request.query.get("size") == "large" else thumbnails.PREFER_SMALL
    if it.get("kind") == lists_mod.KIND_LIBRARY:
        lib = ctx.library.entry(str(it.get("library_id") or ""))
        v = ctx.library.view(lib) if lib else {}
        if v.get("path"):
            return await _file_picture(ctx, Path(v["path"]), prefer)
        if v.get("thumbnail_url"):
            return await _cover_picture(f"l-{it['id']}", v["thumbnail_url"])
        return jerr(404, "That model is not in your Library any more, so there is no picture.")
    if it.get("thumbnail_url"):
        return await _cover_picture(f"l-{it['id']}", it["thumbnail_url"])
    return jerr(404, "The site did not give a picture for this link.")


# ---- health -----------------------------------------------------------------------------------------------
def _adapt_health(ctx: Context) -> dict[str, Any]:
    from .adapt import classes as adapt_classes
    try:
        version = adapt_classes.load().version
    except adapt_classes.ClassesError as e:
        return {"ok": False, "error": str(e), "jobs": 0, "running": 0}
    jobs = ctx.adapt.jobs.values() if ctx.adapt else []
    return {"ok": True, "classes_version": version, "jobs": len(list(jobs)),
            "running": sum(1 for j in jobs if j.state in ("queued", "running"))}


async def health(request: web.Request) -> web.Response:
    ctx: Context = request.app[CTX]
    return web.json_response({
        "version": __version__, "uptime_s": int(time.time() - ctx.started),
        "drivers": ctx.manager.drivers_health(), "recorder": ctx.store.stats(),
        "compaction": ctx.compactor.health() if ctx.compactor else None,
        # Whether the loop that writes the recordings is turning at all. `seconds_since_pass` is the number to watch.
        "recorder_loop": ctx.recorder.health() if ctx.recorder else None, "ledger": ctx.ledger.health(), "asks": ctx.asks.health(),
        # So "has the app been crashing?" is answerable from one call, without opening a single report.
        "crashes": ctx.crashes.health(),
        # So a hub whose pushes have stopped working SAYS SO instead of going quiet. Carries no key.
        "push": ctx.notices.health() if ctx.notices else {"configured": False, "detail": "no sender"},
        "eta_history": ctx.eta_history.health() if ctx.eta_history is not None else None,
        "tune_history": ctx.tune_history.health() if ctx.tune_history is not None else None,
        "kill_switch": paths.kill_switch_active(),
        # Whether any app still talks to this hub unencrypted at home, and whether it still may (lan_signin.LanUse).
        "home_network": {"encrypted_port": ctx.lan_tls.port if ctx.lan_tls else None,
                         "problem": lan_signin.NO_DOOR if ctx.lan_tls is None and ctx.lan_policy.require_encryption else None,
                         **lan_signin.home_network_status(ctx.lan_policy, ctx.lan_use)},
        "llm": {"default": ctx.llm.default_id(), "providers_configured": ctx.llm.configured_count()},
        "adapt": _adapt_health(ctx), "queue": queue_health(ctx.queue),
        "cad": {**kernel_status(), "designs": (ctx.cad.store if ctx.cad else DesignStore(paths.data_dir() / "cad" / "designs")).count()},
        # Windows only: whether a phone on the home network can reach this hub, in words if not (firewall.py). Empty on a Mac.
        **firewall.health()})


# ---- ask for anything (printerpilot_hub/ask) ------------------------------------------------------------------
# Asking for things. A design is DESIGNED for the description (the model writes geometry, the sandbox runs it, the hub
# measures and checks it); the other asks let the model propose typed choices only. See ask/__init__.py for both.
async def _ask_provider(request: web.Request) -> tuple[Any, web.Response | None]:
    """The AI to ask, or the hub's own sentence about why there is none."""
    llm = request.app[CTX].llm
    await autodetect.ensure_default(llm)
    if llm.configured_count() == 0:
        return None, jerr(422, "No AI is set up on this hub, so I cannot work that out from a description.",
                          "Sign in to Claude on the Mac running the hub, or add an AI under Settings. "
                          "Everything can still be done from the menus.")
    try:
        return llm.default_provider(), None
    except LLMError as e:
        return None, jerr(422, e.reason, e.fix or "Check the AI settings.")


def _ask_failed(e: Exception) -> web.Response:
    """A provider that cannot answer says so in its own words (LLMError carries a plain reason and fix); anything else
    is reported as a plain failure, never as a traceback and never as a made-up answer."""
    if isinstance(e, LLMError):
        return jerr(502, e.reason, e.fix or "Try again in a moment. Nothing was changed.")
    log.exception("ask failed")
    return jerr(502, "The AI did not answer, so nothing was changed.", "Try again in a moment.")


async def ask_capabilities(request: web.Request) -> web.Response:
    llm = request.app[CTX].llm
    await autodetect.ensure_default(llm)           # the same auto-setup an ask would do, so "ready" is not out of date
    ready = llm.configured_count() > 0
    note = "" if ready else "No AI is set up yet. The menus work as normal."
    return web.json_response(ask_caps.describe(ai_ready=ready, ai_note=note))


def _ask_entry(ctx: Context, pid: Any) -> tuple[dict[str, Any] | None, web.Response | None]:
    """The printer a design is checked against. With none named and exactly ONE printer set up, that is the printer --
    not a guess, the only possible answer, and the reply says which it was. With several, nothing is assumed: the bed
    check then cannot run and the answer says to choose one, because a part checked against the wrong bed is worse
    than a part the customer was asked one question about."""
    if pid in (None, "") and len(ctx.manager.entries) == 1:
        only = next(iter(ctx.manager.entries))
        return {**ctx.manager.entries[only], "id": only}, None
    return _cad_entry(ctx, pid)


def _printers_sentence(ctx: Context) -> str:
    names = sorted((e.get("name") or e.get("model") or pid) for pid, e in ctx.manager.entries.items())
    return f" Your printers are: {', '.join(names)}." if len(names) > 1 else ""


def _ask_request(body: dict[str, Any]) -> tuple[str | None, web.Response | None]:
    req = body.get("request")
    if not isinstance(req, str) or not req.strip():
        return None, jerr(422, "Say what you want made.", 'Pass request, e.g. "a 40 mm hook that holds a broom handle".')
    return req, None


def _answers(body: dict[str, Any]) -> str:
    """What the customer replied to the AI's earlier questions about their own brief. Free text on purpose: the
    questions are written for the brief, so the answers cannot be a fixed form."""
    a = body.get("answers")
    return a.strip()[:1500] if isinstance(a, str) else ""


async def ask_design_route(request: web.Request) -> web.Response:
    """"a 40 mm hook that holds a broom handle" -> a built, checked design, or a plain reason why not.

    THE GENERATOR ANSWERS THIS, not the catalogue (see ask/make.py). A catalogue shape is offered only when the
    generator could not get a printable design through the checks, and then the answer says so before anything else."""
    body, err = await _json_body(request)
    if err is not None:
        return err
    req, err = _ask_request(body)
    if err is not None:
        return err
    ctx: Context = request.app[CTX]
    entry, err = _ask_entry(ctx, body.get("printer"))
    if err is not None:
        return err
    provider, err = await _ask_provider(request)
    if err is not None:
        return err
    cad = _cad(request)
    bed, _ = cad.bed_for(entry) if entry else (None, None)
    try:
        ans = await ask_make.make_part(provider, cad, req, entry=entry, bed=bed.to_dict() if bed else None,
                                       answers=_answers(body))
        if not ans.created:
            msg = ans.message + (_printers_sentence(ctx) if ans.route == "unfinished" and entry is None else "")
            return web.json_response({"created": False, "message": msg, "ai": ans.info})
        out = ans.revision if ans.route == "generated" else await cad.create_ai_design(ans.part, req, ans.info, entry)
    except CadError as e:
        return _cad_fail(e)
    except Exception as e:
        return _ask_failed(e)
    out["created"] = True
    out["message"] = ans.message
    out["can_undo"] = True
    out["route"] = ans.route
    out["substituted"] = ans.substituted
    return web.json_response(out, status=201, headers={"Location": f"/v1/cad/designs/{out['design']}"})


async def ask_design_options(request: web.Request) -> web.Response:
    """"a gear reducer for a small motor" -> THREE TO FIVE genuinely different designs, every one built and checked,
    with the measured difference between them and a question about the brief. Nothing is stored until one is chosen."""
    body, err = await _json_body(request)
    if err is not None:
        return err
    req, err = _ask_request(body)
    if err is not None:
        return err
    ctx: Context = request.app[CTX]
    entry, err = _ask_entry(ctx, body.get("printer"))
    if err is not None:
        return err
    count = body.get("count", ask_variants.DEFAULT_COUNT)
    if not isinstance(count, int) or isinstance(count, bool) or not ask_variants.MIN_OPTIONS <= count <= ask_variants.MAX_OPTIONS:
        return jerr(422, f"I can show between {ask_variants.MIN_OPTIONS} and {ask_variants.MAX_OPTIONS} designs at once.",
                    f"Pass count as a whole number from {ask_variants.MIN_OPTIONS} to {ask_variants.MAX_OPTIONS}, or leave it out.")
    provider, err = await _ask_provider(request)
    if err is not None:
        return err
    cad = _cad(request)
    o = None
    try:
        o = await ask_variants.generate_options(provider, cad, req, entry=entry, answers=_answers(body), count=count)
        if not o.ok:
            msg = o.message + (_printers_sentence(ctx) if o.unfinished and entry is None else "")
            return web.json_response({"created": False, "message": msg, "ai": o.info()})
        out = await cad.save_generated_options([x.for_commit() for x in o.options], request=req, entry=entry,
                                               info=o.info(), notes=o.notes)
    except CadError as e:
        if o is not None:
            o.discard_all()
        return _cad_fail(e)
    except Exception as e:
        if o is not None:
            o.discard_all()
        return _ask_failed(e)
    out["created"] = False                      # options are not designs: choosing one is what creates a design
    out["message"] = o.message
    return web.json_response(out)


async def ask_design_option_choose(request: web.Request) -> web.Response:
    """"this one" -> the chosen option becomes a design, stored from the exact bytes that were checked."""
    body, err = await _json_body(request)
    if err is not None:
        return err
    ctx: Context = request.app[CTX]
    sets_id = request.match_info["id"]
    try:
        sets = _cad(request).get_options(sets_id)
    except CadError as e:
        return _cad_fail(e)
    entry, err = _cad_entry(ctx, body.get("printer") or sets.get("printer"))
    if err is not None:
        return err
    try:
        out = await _cad(request).commit_generated_option(sets_id, body.get("option"), entry)
    except CadError as e:
        return _cad_fail(e)
    out["created"] = True
    out["message"] = f"Started from option {body.get('option')}: {out['name']}."
    out["can_undo"] = True
    out["route"] = "generated"
    out["substituted"] = False
    return web.json_response(out, status=201, headers={"Location": f"/v1/cad/designs/{out['design']}"})


async def ask_design_option_model(request: web.Request) -> web.StreamResponse:
    """The picture of one offered design, before it is chosen: its STL, the very bytes that were built and checked."""
    try:
        n = int(request.match_info["n"])
    except ValueError:
        return jerr(404, "That set of options has no option by that number.", "Choose one of the numbered options.")
    try:
        path = _cad(request).generated_option_model(request.match_info["id"], n)
    except CadError as e:
        return _cad_fail(e)
    # A body, not a streamed FileResponse: the relay tunnel can only carry a response it can read whole (`tunnel._body_of`),
    # and this is the picture the phone shows away from home too.
    return web.Response(body=path.read_bytes(), content_type=CAD_TYPES["stl"],
                        headers={"Content-Disposition": f'inline; filename="option-{n}.stl"'})


async def ask_design_options_discard(request: web.Request) -> web.Response:
    try:
        return web.json_response(_cad(request).discard_generated_options(request.match_info["id"]))
    except CadError as e:
        return _cad_fail(e)


async def ask_design_discard(request: web.Request) -> web.Response:
    try:
        return web.json_response(_cad(request).discard_ai_design(request.match_info["id"]))
    except CadError as e:
        return _cad_fail(e)


async def cad_revert(request: web.Request) -> web.Response:
    body, err = await _json_body(request)
    if err is not None:
        return err
    entry, err = _cad_entry(request.app[CTX], _printer_for(request, body, request.match_info["id"]))
    if err is not None:
        return err
    try:
        out = await _cad(request).revert(request.match_info["id"], body.get("to"), entry)
    except CadError as e:
        return _cad_fail(e)
    return web.json_response(out, status=201)


async def ask_slice(request: web.Request) -> web.Response:
    """"make this stronger" -> a baseline and a candidate slice; the plan card is what changed and what it cost."""
    body, err = await _json_body(request)
    if err is not None:
        return err
    printer = None
    if body.get("printer"):
        printer = request.app[CTX].manager.entries.get(str(body["printer"]))
        if printer is None:
            return jerr(404, "No such printer.")
    if not isinstance(body.get("request"), str) or not body["request"].strip():
        return jerr(422, "Say what you want changed.", 'Pass request, e.g. "make this stronger".')
    provider, err = await _ask_provider(request)
    if err is not None:
        return err
    try:
        out = await _slicer(request).ask(body, printer, provider)
    except RequestError as e:
        return jerr(e.status, e.reason, e.fix, **e.extra)
    except Exception as e:
        return _ask_failed(e)
    if out["started"]:
        return web.json_response(out, status=202, headers={"Location": f"/v1/slicer/jobs/{out['job']['job_id']}"})
    return web.json_response(out)


async def _printer_source_facts(ctx: Context, pid: str, facts: ask_why.Facts, question: str, *, called: list[str],
                                gcode: str, fallback_family: bool, reveal: bool = False,
                                source: Any = None) -> None:
    """Add the printer's own macros to ``facts``: the ones the question and the print point at, with why each was picked.
    Reads through the driver (so secrets are already removed); never raises: a printer that cannot say becomes a fact."""
    entry = ctx.manager.entries.get(pid) or {}
    repos = vendor_repos_for(entry)
    held: list[dict[str, Any]] = []                  # vendor files ALREADY downloaded and asked for; never a download here
    if isinstance(source, list) and ctx.vendor is not None:
        for want in source[:6]:
            repo = next((r for r in repos if isinstance(want, dict) and r.id == want.get("repo")), None)
            if repo is not None:
                try:
                    got_f = ctx.vendor.read_cached(repo, want.get("path"), want.get("ref"))
                except SourceError:
                    got_f = None
                if got_f is not None:
                    held.append(got_f)
    common = dict(vendor_repos=[r.to_dict() for r in repos], vendor_files=held, reveal=reveal)
    drv = ctx.manager.get_driver(pid)
    if drv is None:
        ask_why.add_printer_source(facts, printer=entry, macros=[], selected=[], notes=[], hidden=None,
                                   unreadable="The hub is not connected to this printer right now, so its macros were not read.",
                                   **common)
        return
    try:
        got = await drv.macros(reveal)
    except (DriverError, BadArgs) as e:
        ask_why.add_printer_source(facts, printer=entry, macros=[], selected=[], notes=[], hidden=None,
                                   unreadable=f"{e.reason} {e.fix}".strip(), **common)
        return
    macros = got["macros"]
    sel = printer_source.select_macros(macros, question, called=called, gcode=gcode, fallback_family=fallback_family)
    if not sel and not fallback_family:
        facts.source_read = False
        return
    ask_why.add_printer_source(facts, printer=entry, macros=macros, selected=sel,
                               notes=printer_source.renamed_notes(macros, sel), unreadable=None,
                               hidden=got.get("note"), **common)


async def _why_facts(request: web.Request, subject: Any, question: str = "",
                     reveal: bool = False) -> tuple[ask_why.Facts | None, web.Response | None]:
    ctx: Context = request.app[CTX]
    if not isinstance(subject, dict) or subject.get("kind") not in ask_caps.WHY_SUBJECTS:
        return None, jerr(422, "Say what to look up: a print, a check, a slice or a setting.",
                          'Pass subject, e.g. {"kind": "print", "id": "<attempt id>"}.')
    kind = subject["kind"]
    if kind == "print":
        try:
            a = ctx.ledger.attempt(str(subject.get("id") or ""))
        except LedgerError as e:
            return None, _ledger_down(e)
        if a is None:
            return None, jerr(404, "No such print attempt.")
        blob = None
        try:
            blob = ctx.ledger.settings_blob(a.get("settings_sha256") or "") if a.get("settings_sha256") else None
        except LedgerError:
            blob = None
        # Only the settings an AI may touch are shown (the intent map): a full settings dump is hundreds of keys of which
        # almost none explain a failure, and carries machine G-code the answer has no use for.
        facts = ask_why.facts_from_attempt(a, blob, set(intent_mod.load().keys()))
        # The printer's own macros, but only when the question points at them: a prompt is not a place to dump 62 macros.
        gcode = subject.get("gcode")
        if a.get("printer_id") and (printer_source.question_points_at_macros(question) or isinstance(gcode, str)):
            await _printer_source_facts(ctx, str(a["printer_id"]), facts, question,
                                        called=[str(c.get("action")) for c in a.get("commands") or [] if c.get("action")],
                                        gcode=gcode[:20000] if isinstance(gcode, str) else "", fallback_family=False,
                                        reveal=reveal, source=subject.get("source"))
        return facts, None
    if kind == "printer":
        pid = str(subject.get("printer") or "")
        if pid not in ctx.manager.entries:
            return None, jerr(404, "No such printer.")
        facts = ask_why.Facts("printer", "A printer's own configuration")
        gcode = subject.get("gcode")
        await _printer_source_facts(ctx, pid, facts, question, called=[], gcode=gcode[:20000] if isinstance(gcode, str) else "",
                                    fallback_family=True, reveal=reveal, source=subject.get("source"))
        return facts, None
    if kind == "check":
        entry, err = _cad_entry(ctx, subject.get("printer"))
        if err is not None:
            return None, err
        try:
            view = _cad(request).get_revision(str(subject.get("id") or ""), str(subject.get("revision") or "head"), entry)
        except CadError as e:
            return None, _cad_fail(e)
        return ask_why.facts_from_checks(view), None
    if kind == "slice":
        job = _slicer(request).jobs.get(str(subject.get("id") or ""))
        if job is None:
            return None, jerr(404, "No such slicing job.")
        return ask_why.facts_from_plan(job.to_dict(), job.plan), None
    sch = _slicer(request).schema()
    if sch is None:
        return None, jerr(404, "PrinterPilot's list of slicer settings is missing from this install.",
                          "Reinstall or update PrinterPilot on the computer that runs the hub.")
    d = sch.keys.get(str(subject.get("key") or ""))
    if d is None:
        return None, jerr(404, "I do not know a setting by that name.")
    current = None
    job = _slicer(request).jobs.get(str(subject.get("job_id") or ""))
    if job is not None and job.result is not None:
        current = (job.result.resolved_settings or {}).get(d.key)
    return ask_why.facts_from_setting(d, current), None


async def ask_why_route(request: web.Request) -> web.Response:
    """Why did it fail / what does this mean. Looked up first, then explained; with nothing recorded, the model is not asked."""
    body, err = await _json_body(request)
    if err is not None:
        return err
    q = body.get("question")
    if not isinstance(q, str) or not q.strip():
        return jerr(422, "Say what you want to know.", 'Pass question, e.g. "why did this fail?".')
    subj = body.get("subject")
    reveal = body.get("include_secrets") is True or (isinstance(subj, dict) and subj.get("include_secrets") is True)
    facts, err = await _why_facts(request, subj, q, reveal)
    if err is not None:
        return err
    if not facts.items:                                # nothing recorded: answer without the provider
        return web.json_response(ask_why.WhyAnswer(False, ask_why.NOTHING).to_dict())
    provider, err = await _ask_provider(request)
    if err is not None:
        return err
    try:
        ans = await ask_why.answer_why(provider, q, facts)
    except Exception as e:
        return _ask_failed(e)
    return web.json_response(ans.to_dict())


def _search_index(request: web.Request) -> ask_search_index.SearchIndex:
    """The index AI search reads. Behind the `SearchIndex` interface on purpose: where it lives is the user's open decision."""
    ctx: Context = request.app[CTX]
    if ctx.search_index is None:
        ctx.search_index = ask_search_index.LocalIndex(paths.data_dir() / "search-index.sqlite")
    return ctx.search_index


def _search_item(i: ask_search_index.IndexItem, **extra: Any) -> dict[str, Any]:
    return {"id": i.key,
            "site": i.source, "title": i.title, "url": i.url, "thumb_url": i.thumb_url, "summary": i.summary,
            "category": i.category, "designer": i.designer, "likes": i.likes, "downloads": i.downloads,
            "listed_hours": i.listed_hours, "listed_for": i.listed_for, "time_note": i.time_note,
            "profiles": [{"pid": p.pid, "title": p.title, "hours": p.hours, "grams": p.grams, "printer": p.printer,
                          "colours": p.colours, "needs_ams": p.needs_ams, "note": p.note()}
                         for p in i.profiles],
            **extra}


def _chosen_profile(p: Any) -> dict[str, Any]:
    """When the AI named a real profile, ITS sentence becomes the time note (so '1.3 h, 2 plates' is that profile's, not the
    design's first); otherwise the design-level note stands. Absent time is always said, never blank."""
    if p.profile is None:
        return {}
    note = p.profile.note().rstrip(".")
    tail = ("Your printer may differ; the real time comes from slicing." if p.profile.hours is not None
            else "It is known once sliced for your printer.")
    return {"profile": p.profile.pid, "time_note": f"{note}. {tail}"}


def _customer_printers(ctx: Context) -> list[str]:
    """The customer's own printers by name, so the AI can say what a listed time may mean for them."""
    return [str(e.get("name") or e.get("model") or "") for e in ctx.manager.entries.values() if isinstance(e, dict)
            if (e.get("name") or e.get("model"))]


def _index_view(idx: ask_search_index.SearchIndex) -> dict[str, Any]:
    st = idx.status()
    return {"items": st.items, "updated_at": st.updated_at, "sources": list(st.sources), "stale": st.stale}


def _ai_history(ctx: Context) -> ask_history.AISearchHistory:
    if ctx.ai_search_history is None:
        ctx.ai_search_history = ask_history.AISearchHistory(paths.data_dir() / "ai-search-history.sqlite")
    return ctx.ai_search_history


async def _record_ai_search(ctx: Context, run_id: str, started_at: str, desc: str, events: list[dict[str, Any]]) -> None:
    """Write a run down when it ends, on any path. NEVER raises: a history failure must not break the search or skip the lock release.
    A run is finished when its last event is `done`; anything else was cut short (the phone dropped, or it was cancelled)."""
    try:
        finished = bool(events) and isinstance(events[-1], dict) and events[-1].get("type") == "done"
        await asyncio.to_thread(_ai_history(ctx).record, run_id, started_at, desc, list(events), finished)
    except Exception:
        log.exception("could not record the AI search in its history")


async def ask_ai_search_history_list(request: web.Request) -> web.Response:
    """`GET /v1/ask/ai-search/history`: past AI searches, newest first, without their events."""
    rows = await asyncio.to_thread(_ai_history(request.app[CTX]).list)
    return web.json_response({"searches": rows})


async def ask_ai_search_history_get(request: web.Request) -> web.Response:
    row = await asyncio.to_thread(_ai_history(request.app[CTX]).get, request.match_info["id"])
    if row is None:
        return jerr(404, "That search is gone.", "It may have been deleted, or it fell off the end of the list.")
    return web.json_response(row)


async def ask_ai_search_history_delete(request: web.Request) -> web.Response:
    gone = await asyncio.to_thread(_ai_history(request.app[CTX]).delete, request.match_info["id"])
    if not gone:
        return jerr(404, "That search is gone.", "It may have been deleted already.")
    return web.json_response({"deleted": True})


async def ask_ai_search(request: web.Request) -> web.Response:
    """AI search, stage 1: a description becomes a varied, explained spread drawn from the search index. See ask/shortlist.py.
    ``curated`` is true only when the AI really chose the picks; false carries the reason and the phone shows plain results."""
    body, err = await _json_body(request)
    if err is not None:
        return err
    desc = ask_shortlist.clean_description(body.get("description"))
    if not desc:
        return jerr(422, "Say what you are after.", "Describe the model you want in a sentence.")
    idx = _search_index(request)
    view = await asyncio.to_thread(_index_view, idx)         # a file read: not on the event loop that serves the printers
    if view["items"] == 0:                            # nothing to search: the model is not asked
        why = ("The search index on this Mac was built by an older version and has to be rebuilt before it can be searched."
               if view["stale"] else
               "The search index has not been built on this Mac yet, so there is nothing for the AI to choose from.")
        return web.json_response({"stage": 1, "curated": False, "picks": [], "terms": [], "index": view, "reason": why})
    # WHEN THE AI CANNOT CHOOSE, THE INDEX STILL CAN. Every way the model can fail ends in a keyword search of the local index, with the
    # reason kept so the phone can say why.
    why_not: str
    provider, err = await _ask_provider(request)
    if err is not None:
        why_not = _reason_of(err)
    else:
        try:
            terms = await ask_shortlist.search_terms(provider, desc)
            net = await asyncio.to_thread(idx.query, terms, ask_shortlist.MAX_NET)
            got = await ask_shortlist.spread(provider, desc, net, _customer_printers(request.app[CTX]))
            return web.json_response({"stage": 1, "curated": True, "terms": terms, "index": view, "reason": "",
                                      "overview": got.overview, "question": got.question,
                                      "picks": [_search_item(p.item, reason=p.reason, direction=p.direction, **_chosen_profile(p)) for p in got.picks]})
        except ask_shortlist.NotCurated as e:
            why_not = e.reason
        except Exception as e:
            why_not = _reason_of(_ask_failed(e))
    return await _keyword_answer(idx, desc, view, why_not)


def _reason_of(resp: web.Response) -> str:
    try:
        return str(json.loads(resp.text or "{}").get("reason") or "The AI did not answer.")
    except ValueError:
        return "The AI did not answer."


KEYWORD_PICKS = 20


async def _keyword_answer(idx: ask_search_index.SearchIndex, desc: str, view: dict[str, Any], why_not: str) -> web.Response:
    """No AI: the customer's sentence is reduced to its subject words and the local index is searched for them. ``curated``
    stays false (nobody chose these) and ``keyword`` is true, so the phone says what this is. ``searched`` is the sites the
    index actually holds, which is not necessarily every site there is."""
    words = ask_keywords.keywords(desc)
    found = await asyncio.to_thread(idx.query, words, KEYWORD_PICKS) if words else []
    if found and why_not == "The search index has nothing that matches those words.":
        why_not = "The AI's own search words found nothing in the index."     # true of ITS words, not of the customer's
    return web.json_response({"stage": 1, "curated": False, "keyword": True, "terms": words, "index": view, "reason": why_not,
                              "searched": view["sources"], "picks": [_search_item(i) for i in found]})


LIVE_SEARCH_BUSY_MAX = 8          # while any printer is printing, a question may make at most this many requests to the sites
SSE_HEARTBEAT_S = 15.0


async def _any_printing(ctx: Context) -> bool:
    try:
        return any(p.get("state") in ("printing", "paused") for p in await ctx.manager.printers())
    except Exception:
        return False                       # not knowing is not a reason to refuse; the pacing is already polite


async def _live_sites_and_budget(ctx: Context) -> tuple[dict[str, Any], Any]:
    """The sites a live search may touch and the budget it runs under. ONE place, used by the streamed route and the one-answer
    route, so the courtesy state (robots, pacing, daily cap, bot-check memory in `live_search.Courtesy`) and the busy-printer cap
    cannot differ between the two."""
    if ctx.live_search is None:
        ctx.live_search = live_search.Courtesy(paths.data_dir() / "live-search-state.json")
    sites = ctx.live_sites_factory and ctx.live_sites_factory(ctx.live_search) or {
        "printables": live_search.PrintablesLive(ctx.live_search), "makerworld": live_search.MakerWorldLive(ctx.live_search),
        # The two keyed-API sites, through the hub's one SitesService: same key, pacing and robots rule as browsing.
        "thingiverse": KeyedSiteLive(_sites(ctx), "thingiverse"), "myminifactory": KeyedSiteLive(_sites(ctx), "myminifactory")}
    if ctx.live_sites_factory is None:                      # a site the person switched off is not searched
        on = _sites(ctx).site_ids()
        sites = {k: v for k, v in sites.items() if k in on}
    budget = ask_agentic.Budget(max_searches=LIVE_SEARCH_BUSY_MAX if await _any_printing(ctx) else ask_agentic.MAX_SEARCHES)
    return sites, budget


async def ask_ai_search_stream(request: web.Request) -> web.StreamResponse:
    """AI search, agentic and STREAMED: the model plans queries, the hub runs them against the sites' own search (paced, polite), each good find is sent the moment it is judged, then a ranked summary of the best of ALL of them.
    Server-sent events; the wire form is in docs/HUB-API-CONTRACT.md ("AI search, streamed"). Nothing is CRAWLED; what a search already fetched is kept in a bounded cache in the local index (LocalIndex.remember) so "more like
    this" works on it. Otherwise only pacing notes are written. No AI set up means no search, said before the stream starts."""
    body, err = await _json_body(request)
    if err is not None:
        return err
    desc = ask_shortlist.clean_description(body.get("description"))
    if not desc:
        return jerr(422, "Say what you are after.", "Describe the model you want in a sentence.")
    ctx: Context = request.app[CTX]
    provider, err = await _ask_provider(request)
    if err is not None:
        return err
    if ctx.live_search_running:
        return jerr(429, "A search is already running.", "Wait for it to finish; searching two at once would hammer the sites.")
    ctx.live_search_running = True
    sites: dict[str, Any] = {}
    gen = nxt = None
    run_id, started_at, events = ask_history.new_id(), ask_history.now_iso(), []
    try:
        sites, budget = await _live_sites_and_budget(ctx)
        resp = web.StreamResponse(headers={"Content-Type": "text/event-stream", "Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
        await resp.prepare(request)
        idx = _search_index(request)

        async def remember(items: list[Any]) -> None:
            # What this search already pulled back, kept so "more like this" can find it (see LocalIndex.remember). A file write:
            # off the event loop that serves the printers.
            await asyncio.to_thread(idx.remember, items)

        gen = ask_agentic.search(provider, desc, sites, budget=budget, remember=remember)
        nxt = asyncio.ensure_future(gen.__anext__())
        while True:
            done, _ = await asyncio.wait({nxt}, timeout=SSE_HEARTBEAT_S)
            if not done:
                await resp.write(b": keep-alive\n\n")           # a comment line: the phone's connection is not left silent
                continue
            try:
                ev = nxt.result()
            except StopAsyncIteration:
                break
            events.append(ev)                                    # kept BEFORE the write: a dropped phone still saves the finds so far
            await resp.write(f"data: {json.dumps(ev)}\n\n".encode())
            nxt = asyncio.ensure_future(gen.__anext__())
        await resp.write_eof()
        return resp
    finally:
        # A DROPPED PHONE LANDS HERE with the generator still MID-AWAIT in `nxt`. Cancel that task and WAIT for it to unwind before
        # closing the generator, or aclose() raises "already running", the rest of this block is skipped, the lock stays held (every
        # later search 429s until the hub restarts) and the MakerWorld tab leaks. Each step is guarded so one failure cannot skip the
        # next, and the lock is released in an inner `finally` nothing can skip.
        try:
            if nxt is not None:
                nxt.cancel()
                await asyncio.gather(nxt, return_exceptions=True)
            if gen is not None:
                try:
                    await gen.aclose()
                except Exception:
                    log.exception("agentic search generator did not close cleanly")
            for s in sites.values():
                try:
                    await s.close()             # closes the one browser tab MakerWorld's search opened
                except Exception:
                    log.exception("could not close a live search site")
        finally:
            ctx.live_search_running = False
            # Written down AFTER the lock is free (a slow disk must not hold the next search), and on every path: finished, dropped, cancelled.
            await _record_ai_search(ctx, run_id, started_at, desc, events)


async def ask_ai_search_run(request: web.Request) -> web.Response:
    """AI search, agentic, as ONE ANSWER: the same loop as the stream (`ask_agentic.search`, not a copy) run to completion, every
    event collected, returned as ``{"events": [...]}`` in the stream's own wire form. For the relay, which carries one answer per
    request and cannot hold a stream open. Same refusals as the stream (422 no AI, 429 a search is already running), same single-search
    lock, same courtesy (`_live_sites_and_budget`). The lock and the sites are released on EVERY path, including the tunnel's own
    timeout cancelling this handler. A phone that gives up does not stop the run (the tunnel cannot tell this handler), so the run is
    bounded by the budget's own ``max_seconds`` instead."""
    body, err = await _json_body(request)
    if err is not None:
        return err
    desc = ask_shortlist.clean_description(body.get("description"))
    if not desc:
        return jerr(422, "Say what you are after.", "Describe the model you want in a sentence.")
    ctx: Context = request.app[CTX]
    provider, err = await _ask_provider(request)
    if err is not None:
        return err
    if ctx.live_search_running:
        return jerr(429, "A search is already running.", "Wait for it to finish; searching two at once would hammer the sites.")
    ctx.live_search_running = True
    sites: dict[str, Any] = {}
    gen = None
    run_id, started_at, events = ask_history.new_id(), ask_history.now_iso(), []
    try:
        sites, budget = await _live_sites_and_budget(ctx)
        idx = _search_index(request)

        async def remember(items: list[Any]) -> None:
            await asyncio.to_thread(idx.remember, items)

        gen = ask_agentic.search(provider, desc, sites, budget=budget, remember=remember)
        async for ev in gen:
            events.append(ev)
        return web.json_response({"events": events})
    finally:
        try:
            if gen is not None:
                try:
                    await gen.aclose()
                except Exception:
                    log.exception("agentic search generator did not close cleanly")
            for s in sites.values():
                try:
                    await s.close()
                except Exception:
                    log.exception("could not close a live search site")
        finally:
            ctx.live_search_running = False
            # Written down AFTER the lock is free (a slow disk must not hold the next search), and on every path: finished, dropped, cancelled.
            await _record_ai_search(ctx, run_id, started_at, desc, events)


async def ask_ai_search_similar(request: web.Request) -> web.Response:
    """AI search, stage 2: the customer chose one from stage 1; the AI picks a TIGHT set close to it."""
    body, err = await _json_body(request)
    if err is not None:
        return err
    desc = ask_shortlist.clean_description(body.get("description"))
    key = body.get("id")
    if not isinstance(key, str) or not key:
        return jerr(422, "Say which one you chose.", "Pass the id of the item you picked.")
    idx = _search_index(request)
    chosen = await asyncio.to_thread(idx.get, key)
    if chosen is None:
        return jerr(404, "I can't find that one any more.", "Run the search again, then tap it.")
    provider, err = await _ask_provider(request)
    if err is not None:
        return err
    try:
        net = await asyncio.to_thread(idx.around, chosen, ask_shortlist.MAX_NET)
        got = await ask_shortlist.closest(provider, desc, chosen, net, _customer_printers(request.app[CTX]))
    except ask_shortlist.NotCurated as e:
        return web.json_response({"stage": 2, "curated": False, "picks": [], "reason": e.reason})
    except Exception as e:
        return _ask_failed(e)
    return web.json_response({"stage": 2, "curated": True, "reason": "", "overview": got.overview,
                              "picks": [_search_item(p.item, reason=p.reason, **_chosen_profile(p)) for p in got.picks]})


# ---- full Claude: a conversation with tools (printerpilot_hub/chat) ------------------------------------------
# Unlike the three /v1/ask routes above, this one is not a question with a
# fixed menu: the model has tools, a loop, and the printer's own config, logs, history and files within reach.
# EVERY printer write still goes through ctx.executor -- the same object POST /v1/printers/{id}/commands uses --
# and the model holds no confirm token, so it cannot approve its own card. See chat/printer_tools.py for the
# enumeration of what is exposed and why each one is safe.
#
# WHY A JOB AND NOT A HELD REQUEST: docs/HUB-API-EXTENSIONS.md section 3c. A turn is a loop of model calls with
# printer reads between them and can legitimately run for minutes, which a backgrounded phone cannot hold.
MAX_CHAT_MESSAGE = 4000
MAX_CHAT_FILES = 10


class _AppOnly:
    """What `_chat` needs from a request is only `.app`; the startup resume has an app and no request."""

    def __init__(self, app: web.Application) -> None:
        self.app = app


def _chat(request: Any) -> ChatService:
    ctx: Context = request.app[CTX]
    if ctx.chat is None:
        def factory() -> ChatToolContext:
            # `eta_history` is deliberately NOT passed: no chat tool reads it. See ChatToolContext.
            return ChatToolContext(printers=ctx.manager, executor=ctx.executor, ledger=ctx.ledger,
                                   files=ctx.files, asks=ctx.asks, slicer=_slicer(request),
                                   attachments=chat_attachments.AttachmentStore(),
                                   memory=chat_memory.AssistantMemory(), library=ctx.library,
                                   queue=ctx.queue, lists=ctx.lists, sender=lambda: _queue(request),
                                   cad=_cad(request), sites=_sites(ctx))
        # NO CARD PUSH OF THE HUB'S OWN: every card goes to the user through Owlka, which
        # pushes it to his phone itself.
        ctx.chat = ChatService(factory)
        ctx.chat.reply_alerts = _chat_reply_alerts(ctx)
    return ctx.chat


def _chat_reply_alerts(ctx: "Context") -> Any:
    """THE REPLY-READY PUSH (the engine's ``claude_tab.reply_alert``, as another app's): a reply that finishes while the phone
    is not on that conversation reaches it as a push, ``event: chat_reply``, which opens the conversation on a tap.
    PrinterPilot supplies only the sender: every registered phone (``PushSender.send``), collapsing per conversation. ALWAYS
    ON: PrinterPilot has no chat toggle among its push switches (``state.PREF_EVENTS``), and ``chat_reply`` is mapped to
    none of them, so ``push_allowed`` lets it through; the iPhone's ``shouldPresent`` likewise."""
    from claude_tab.reply_alert import ReplyAlerts

    async def send(who: str, thread_id: str, title: str, body: str) -> None:
        notices = getattr(ctx, "notices", None)
        sender = getattr(notices, "sender", None)
        if sender is None:
            return
        await sender.send(event="chat_reply", title=title, body=body, data={"thread_id": thread_id},
                          collapse_id=f"chat:{thread_id}")
    return ReplyAlerts(send, title="PrinterPilot")


def _seen(request: web.Request, thread_id: str) -> None:
    """Report a phone's read of a conversation to the reply-ready push (``TabService.seen``). Not for a scratch caller (a live proof
    or an eval) nor a scratch conversation: their polling must not stand in for the user looking at his chat, or clear his unread
    state."""
    if request.get(SCRATCH):
        return
    t = _chat(request).thread(thread_id)
    if t is None or getattr(t, "scratch", False):
        return
    _chat(request).seen(thread_id)


def _chat_thread(request: web.Request):
    """Through the SERVICE, never the store. While a turn is running the service holds the one live
    Thread object, so a read reports `running` truthfully and two turns cannot each save their own copy
    over the other's. See ChatService.thread()."""
    t = _chat(request).thread(request.match_info.get("id"))
    return (t, None) if t is not None else (None, jerr(404, "That conversation is no longer on this hub.",
                                                       "Start a new one."))


async def chat_threads_list(request: web.Request) -> web.Response:
    """Every conversation, newest activity first. A read."""
    # Through the SERVICE, not the store: a conversation with a turn running must not be listed as interrupted while it is
    # working. See ChatService.list(). A scratch caller's conversations (a live proof or an eval, `pair-app --scratch`) are
    # listed to scratch callers only: a live proof left ten test conversations in the owner's chat.
    mine = bool(request.get(SCRATCH))
    if not mine:
        _chat(request).seen()                       # back in the chat: the next reply may push again
    rows = [t.to_dict(full=False) for t in _chat(request).list() if t.scratch == mine]
    return web.json_response({"threads": rows})


async def chat_thread_create(request: web.Request) -> web.Response:
    store = _chat(request).threads
    t = store.create()
    if request.get(SCRATCH):
        t.scratch = True
        store.save(t)
    return web.json_response(t.to_dict(), status=201)


async def chat_thread_get(request: web.Request) -> web.Response:
    """The whole transcript, including every measurement the hub made in it. A read."""
    t, err = _chat_thread(request)
    if err is not None:
        return err
    _seen(request, t.id)                            # it is on their screen: a reply now needs no push
    # NO PARAMETERS = THE WHOLE TRANSCRIPT, as it always was. A caller that cannot take it all at once (the phone over the
    # relay, which refuses an answer over ~1 MiB sealed) asks with `paged=1` and walks it: each page says where the next
    # starts (`next_from`, then `next_measured_from`) and the pages joined are the whole thread, none dropped.
    q = request.query
    # A card waiting for the user is not here: it is in Owlka, and the thread's `activity.owlka_waiting` says so in one line.
    if q.get("paged") != "1" and "from" not in q and "measured_from" not in q:
        return web.json_response(t.to_dict())
    try:
        frm, mfrm = int(q.get("from", "0")), int(q.get("measured_from", "0"))
        if frm < 0 or mfrm < 0:
            raise ValueError
    except ValueError:
        return jerr(400, "from and measured_from must be whole numbers, 0 or more.")
    return web.json_response(t.page(frm, mfrm))


async def chat_thread_rename(request: web.Request) -> web.Response:
    """`PATCH /v1/chat/threads/{id}` {"title"}: the person names the tab. Theirs for good: Owlka's Haiku names never
    replace it. An empty title hands the name back to Haiku."""
    body, err = await _json_body(request)
    if err is not None:
        return err
    title = body.get("title")
    if not isinstance(title, str):
        return jerr(422, "Say what to call this conversation.", 'Pass {"title": "Bed levelling"}.')
    t = _chat(request).rename(request.match_info.get("id"), title)
    if t is None:
        return jerr(404, "That conversation is no longer on this hub.", "Start a new one.")
    return web.json_response(t.to_dict(full=False))


async def chat_thread_delete(request: web.Request) -> web.Response:
    t, err = _chat_thread(request)
    if err is not None:
        return err
    # REFUSED WHILE A TURN IS RUNNING, because deleting the file does not stop the loop, and the loop's
    # next per-step save writes it straight back. A conversation the customer asked to be gone coming
    # back is worse than being told to wait. A reviewer found the resurrection.
    if _chat(request).is_running(t.id):
        return jerr(409, "I am still working on your last message in this conversation.",
                    "Stop it first, or wait for that answer, then delete it.")
    await _chat(request).close_session(t.id)                   # its Claude Code process, if one is resting
    _chat(request).threads.delete(t.id)
    chat_attachments.AttachmentStore().delete_thread(t.id)      # their photos go with the conversation
    chat_gate.forget_thread(t.id)                               # and its safety-check records
    return web.json_response({"deleted": t.id})


def _chat_attached_file(request: web.Request, raw: Any, thread_id: str | None = None):
    """-> (descriptor, None) for the file a turn names, (None, None) for no file, or (None, error response).

    The descriptor carries the REAL path (what `read_text_file` will be given), the name, the kind and the size, never
    the contents."""
    if raw is None:
        return None, None
    if isinstance(raw, dict) and raw.get("attachment_id") is not None:
        # A photo or file the PHONE sent (see chat/attachments.py). Named by the id the upload returned, never by a path,
        # and looked up only inside THIS conversation's folder. ANY file: the agent gets its path on this Mac under its
        # own name and how to open it by kind (claude_tab.attachments.agent_file: Read for a picture, PDF or text; ffmpeg
        # frames for a video; ...).
        try:
            info = chat_attachments.AttachmentStore().agent_file(thread_id or "", raw.get("attachment_id"))
        except chat_attachments.AttachmentError as e:
            return None, jerr(e.status, e.reason, e.fix)
        return {**info, "from_phone": True}, None
    path = raw.get("path") if isinstance(raw, dict) else raw
    if not isinstance(path, str) or not path.strip():
        return None, jerr(422, "The file you attached has no path.", 'Pass file as {"path": "/full/path/to/file"}.')
    ctx: Context = request.app[CTX]
    try:
        real = ctx.files.resolve(path)
    except FileBrowseError as e:
        return None, _files_fail(e)
    if not os.path.isfile(real):
        return None, jerr(404, "That file is not there any more.", "Pick it again from your files.")
    low = real.lower()
    kind = "gcode" if low.endswith((".gcode", ".gco", ".gc")) else low.rsplit(".", 1)[-1] if "." in os.path.basename(low) else ""
    try:
        size = os.path.getsize(real)
    except OSError:
        size = None
    return {"path": real, "name": os.path.basename(real), "kind": kind, "size_bytes": size}, None


def _is_developer(request: web.Request) -> bool:
    """May this caller use PrinterPilot's self-development tools? Developer mode must be on (a file only the
    owner's own Mac has), and the caller must be the hub's owner: a relay phone (paired from this Mac), a token
    made on this Mac (`pair-app`, no account), or a signed-in token whose account is STILL the owner's."""
    if not dev_tools.developer_mode_on():
        return False
    if request.get(RELAY_PEER):
        return True
    h = request.headers.get("Authorization", "")
    if not h.startswith("Bearer "):
        return False
    ctx: Context = request.app[CTX]
    account = ctx.tokens.account_of(h[7:].strip())
    if account is None:
        return True
    provider, _, sub = account.partition(":")
    return bool(sub) and ctx.owner.owns(Identity(provider, sub))


async def chat_note(request: web.Request) -> web.Response:
    """`POST /v1/chat/threads/{id}/notes` -- devd ONLY (loopback + its token, see `_is_devd`). Files a progress
    message, a developer's question, or the release question into a conversation, and pushes it to the phone
    when devd asks (`push`: a one-line alert). 404 if the conversation was deleted, so devd stops retrying."""
    if not request.get(DEVD):
        return jerr(403, "Only PrinterPilot's development service may post here.")
    body, err = await _json_body(request)
    if err is not None:
        return err
    text = body.get("text")
    if not isinstance(text, str) or not text.strip():
        return jerr(422, "A note needs text.")
    q = body.get("question") if isinstance(body.get("question"), dict) else None
    image = None
    img = body.get("image") if isinstance(body.get("image"), dict) else None
    tid = request.match_info.get("id")
    if img and isinstance(img.get("path"), str) and _chat(request).thread(tid) is not None:
        try:
            image = chat_attachments.AttachmentStore().add_file(tid, Path(img["path"]), img.get("name") or "screenshot.jpg")
        except (chat_attachments.AttachmentError, OSError) as e:
            log.warning("devd note picture not attached: %s", type(e).__name__)   # the words still go
    t = _chat(request).add_note(tid, text.strip(), job_id=str(body.get("job_id") or "")[:40], question=q, image=image)
    if t is None:
        return jerr(404, "That conversation is no longer on this hub.")
    push = body.get("push")
    pushed = None
    if isinstance(push, str) and push.strip():
        ctx: Context = request.app[CTX]
        try:
            sent = await ctx.notices.sender.send(event="dev_job", title="PrinterPilot", body=push.strip()[:200],
                                                 data={"thread_id": t.id, "job_id": str(body.get("job_id") or "")})
            pushed = sum(1 for s in sent if getattr(s, "ok", False))
        except Exception as e:                   # a push failing must not lose the message, which is on disk
            log.warning("devd note push failed: %s", type(e).__name__)
            pushed = 0
    return web.json_response({"ok": True, "thread_id": t.id, "pushed": pushed}, status=201)


async def chat_turn(request: web.Request) -> web.Response:
    """Say something, or answer the question the assistant asked. 202 with a job id; poll /v1/chat/jobs/{id}."""
    t, err = _chat_thread(request)
    if err is not None:
        return err
    body, err = await _json_body(request)
    if err is not None:
        return err
    msg = body.get("message")
    if not isinstance(msg, str) or not msg.strip():
        return jerr(422, "Say something first.", 'Pass message, e.g. "why is this print slow?".')
    if len(msg) > MAX_CHAT_MESSAGE:
        return jerr(422, f"That message is longer than {MAX_CHAT_MESSAGE} characters.",
                    "Send a shorter one, or break it into two.")
    # A FILE THE CUSTOMER NAMED. Only a PATH travels, never contents: the message cap above exists for a reason and a
    # 40 MB G-code must not go through it. The path is resolved by the same gate every file read uses
    # (`FileBrowser.resolve`: realpath first, then containment in a shared place, no hidden or system folders), so a
    # caller cannot name a file outside the customer's own file space, by `..` or by a symlink.
    attached, err = _chat_attached_file(request, body.get("file"), t.id)
    if err is not None:
        return err
    # SEVERAL FILES ON ONE MESSAGE (Owlka's composer stages several and sends once): `files: [{attachment_id} | {path}]`,
    # each resolved by the same gate as `file`. They travel as one bundle (`claude_tab.service.bundle_files`); the saved
    # message carries `attached_files` (all) and `attached_file` (the first, for an older phone).
    raw_files = body.get("files")
    if raw_files is not None:
        if not isinstance(raw_files, list) or len(raw_files) > MAX_CHAT_FILES:
            return jerr(422, f"Attach at most {MAX_CHAT_FILES} files to one message.",
                        'Pass files as a list, e.g. [{"attachment_id": "..."}].')
        every = [attached] if attached else []
        for raw in raw_files:
            one, err = _chat_attached_file(request, raw, t.id)
            if err is not None:
                return err
            if one is not None:
                every.append(one)
        attached = bundle_files(every)
    # THE SAME MESSAGE TWICE IS ONE MESSAGE. The phone sends a `client_id` with every
    # message and retries a send it never heard back about; that retry gets the first send's job, and nothing is saved,
    # answered or card-answered twice. Durable: the engine keeps the id on the saved message (`TabService.duplicate`).
    svc = _chat(request)
    client_id = body.get("client_id") if isinstance(body.get("client_id"), str) else ""
    dup = svc.duplicate(t, client_id)
    if dup is not None:
        return web.json_response(dup.to_dict(), status=202, headers={"Location": f"/v1/chat/jobs/{dup.id}"})
    provider, err = await _ask_provider(request)
    if err is not None:
        return err
    # ONE LOOP PER CONVERSATION. A tab's Claude Code session takes a follow-up while it works (as an Owlka tab does), and
    # one sent while it is still STARTING is queued (`ChatService.start`); neither is a 409 any more. The step loop (other
    # AI providers) cannot take one, and is refused here, before a card answer below is recorded, and again atomically by
    # `start` (ChatBusy -> 409 below).
    s = svc.sessions.get(t.id)
    if svc.is_running(t.id) and not (s is not None and s.busy) and not svc.engine_wanted(provider):
        return jerr(409, "I am still working on your last message in this conversation.",
                    "Wait for that answer, or start a new conversation to ask something else.")
    # NO CARD ANSWERS HERE: the user answers every card in Owlka. An `approval` field from an
    # older app is ignored; the customer's words are the turn as always.
    text = msg.strip()
    try:
        job = _chat(request).start(t, text, provider, attached_file=attached,
                                   developer=_is_developer(request), client_id=client_id)
    except ChatBusy:
        # The check above happened BEFORE an await, so it cannot be the thing that makes this safe; the
        # service claims the slot atomically and says so here. See ChatService.start.
        return jerr(409, "I am still working on your last message in this conversation.",
                    "Wait for that answer, or start a new conversation to ask something else.")
    return web.json_response(job.to_dict(), status=202, headers={"Location": f"/v1/chat/jobs/{job.id}"})


# ---- a photo or file from the phone, for a conversation (chat/attachments.py) ----------------------------------
# Chunked base64 JSON so the SAME three routes work on the home network and through the relay, whose frames are
# capped at 1 MiB. The reasoning, the arithmetic and the promise to the customer are in chat/attachments.py.
async def chat_attachment_begin(request: web.Request) -> web.Response:
    t, err = _chat_thread(request)
    if err is not None:
        return err
    body, err = await _json_body(request)
    if err is not None:
        return err
    store = chat_attachments.AttachmentStore()
    try:
        store.sweep({th.id for th in _chat(request).list()})
        # Videos only for the owner with developer mode on (for PrinterPilot's developer); everyone else exactly as before.
        return web.json_response(store.begin(t.id, body.get("name"), body.get("size_bytes"),
                                             allow_video=_is_developer(request)), status=201)
    except chat_attachments.AttachmentError as e:
        return jerr(e.status, e.reason, e.fix)
    except OSError as e:
        return jerr(503, "The attachment could not be stored on this Mac.", "Check the hub's disk.", detail=str(e))


async def chat_attachment_get(request: web.Request) -> web.Response:
    """`GET /v1/chat/threads/{id}/attachments/{aid}?offset=&length=` -> one base64 piece of a picture in the
    conversation (a screenshot devd posted), sized to fit a relay frame. Repeat until `done`."""
    t, err = _chat_thread(request)
    if err is not None:
        return err
    try:
        return web.json_response(chat_attachments.AttachmentStore().read_chunk(
            t.id, request.match_info["aid"], request.query.get("offset"), request.query.get("length")))
    except chat_attachments.AttachmentError as e:
        return jerr(e.status, e.reason, e.fix)
    except (OSError, KeyError):
        return jerr(404, "That picture is not on this hub any more.", "")


async def chat_attachment_chunk(request: web.Request) -> web.Response:
    t, err = _chat_thread(request)
    if err is not None:
        return err
    body, err = await _json_body(request)
    if err is not None:
        return err
    try:
        return web.json_response(chat_attachments.AttachmentStore().add_chunk(
            t.id, request.match_info["aid"], body.get("index"), body.get("data_b64")))
    except chat_attachments.AttachmentError as e:
        return jerr(e.status, e.reason, e.fix)
    except OSError as e:
        return jerr(503, "The attachment could not be stored on this Mac.", "Check the hub's disk.", detail=str(e))


async def chat_attachment_complete(request: web.Request) -> web.Response:
    t, err = _chat_thread(request)
    if err is not None:
        return err
    try:
        return web.json_response(chat_attachments.AttachmentStore().complete(t.id, request.match_info["aid"]))
    except chat_attachments.AttachmentError as e:
        return jerr(e.status, e.reason, e.fix)
    except OSError as e:
        return jerr(503, "The attachment could not be stored on this Mac.", "Check the hub's disk.", detail=str(e))


# ---- what the assistant remembers across conversations (chat/memory.py) --------------------------------------
# The customer's own view of it. Reading is a read; deleting a note, or all of them, is theirs to do at any time and is
# refused by nothing. There is no route to ADD a note: the assistant does that from a conversation, and the customer can
# read exactly what it kept here.
async def chat_memory_list(request: web.Request) -> web.Response:
    mem = chat_memory.AssistantMemory()
    return web.json_response({"notes": mem.list(), "count": mem.count(), "promise": chat_memory.MEMORY_PROMISE})


async def chat_memory_forget(request: web.Request) -> web.Response:
    nid = request.match_info["id"]
    if not chat_memory.AssistantMemory().forget(nid):
        return jerr(404, "I do not have a note with that number.", "Refresh the list; it may already be gone.")
    return web.json_response({"deleted": int(nid)})


async def chat_memory_forget_all(request: web.Request) -> web.Response:
    return web.json_response({"deleted": chat_memory.AssistantMemory().forget_all()})


async def chat_quiet(request: web.Request) -> web.Response:
    """`GET /v1/chat/quiet` -> `{quiet, busy: [{thread_id, title, why}]}`. A read. devd asks it before restarting the hub, so
    a release waits for no chat tab to be working instead of killing its Claude session."""
    return web.json_response(await _chat(request).quiet())


async def chat_stop(request: web.Request) -> web.Response:
    """`POST /v1/chat/threads/{id}/stop`: stop what this conversation is doing. 202 with the job, which then ends with an
    answer saying it stopped; 409 when nothing is running. The conversation and its memory stay."""
    t, err = _chat_thread(request)
    if err is not None:
        return err
    job = await _chat(request).stop(t.id)
    if job is None:
        return jerr(409, "Nothing is running in this conversation.", "Send a message to start something.")
    return web.json_response({"stopping": True, "job_id": job.id}, status=202)


async def _chat_resume_on_start(app: web.Application) -> None:
    """A conversation that was mid-task when the hub stopped (a deploy restarts the whole launchd job, Claude included)
    carries on by itself. In the background, a few seconds after start, so it never delays the hub answering."""
    async def later() -> None:
        await asyncio.sleep(5)
        try:
            llm = app[CTX].llm
            await autodetect.ensure_default(llm)
            if llm.configured_count() == 0:
                return
            n = await _chat(_AppOnly(app)).resume_interrupted(llm.default_provider())
            if n:
                log.info("resumed %d chat conversation(s) that were working when the hub stopped", n)
        except Exception:                                   # noqa: BLE001 - a failed resume leaves them `interrupted`
            log.exception("resuming chat conversations after a restart failed")
    app[CHAT_RESUME] = asyncio.ensure_future(later())


QUEUE_BACKFILL_DELAY_S = 90.0


async def _queue_backfill_on_start(app: web.Application) -> None:
    """READY MEANS LOADED, after a restart: queued single-printer G-code not yet on its printer is sent, one file at a
    time, in the background, once the printers have had time to connect. Logged; never delays the hub answering."""
    async def later() -> None:
        await asyncio.sleep(QUEUE_BACKFILL_DELAY_S)
        try:
            n = await _queue(_AppOnly(app)).backfill_preloads()
            if n:
                log.info("put %d queued file(s) on their printers after the restart", n)
        except Exception:                                   # noqa: BLE001 - they are sent at Print instead
            log.exception("putting queued files on their printers after a restart failed")
    app[QUEUE_BACKFILL] = asyncio.ensure_future(later())


async def _queue_backfill_close(app: web.Application) -> None:
    task = app.get(QUEUE_BACKFILL)
    if task is not None:
        task.cancel()


async def _chat_close_on_stop(app: web.Application) -> None:
    task = app.get(CHAT_RESUME)
    if task is not None:
        task.cancel()
    chat = app[CTX].chat
    if chat is not None:
        await chat.shutdown()


async def chat_owlka_resend(request: web.Request) -> web.Response:
    """Send again on a stalled Owlka job card (claude_tab.owlka_tasks.resend): the same request, never a second job."""
    svc = _chat(request)
    out = await asyncio.to_thread(svc.owlka_resend, request.match_info["id"], request.match_info["job"])
    if out == "unknown":
        return jerr(404, "That request is no longer here.", "Ask again in the chat.")
    words = {"sent": "Sent to Owlka again.", "outbox": "Owlka could not be reached. It will be sent when it can.",
             "paused": "Owlka is paused (its kill switch is on), so it was not sent."}
    return web.json_response({"result": out, "message": words[out]})


async def chat_job(request: web.Request) -> web.Response:
    job = _chat(request).job(request.match_info["id"])
    if job is None:
        return jerr(404, "That answer is no longer on this hub.",
                    "The conversation itself is still there; ask again.")
    _seen(request, job.thread_id)
    return web.json_response(job.to_dict())


# ---- crash reports from the phone (crashes.py) ---------------------------------------------------------------
# The phone collects these from MetricKit and posts them here on launch. Nothing leaves this Mac. See
# `crashes.py` for why there is no third-party crash service and what the phone strips before sending.
async def crash_report(request: web.Request) -> web.Response:
    """Receive one report. Answers 200 for a report already held, which is what lets the phone stop retrying.

    A 422 means this hub will never accept that report, and the phone is entitled to stop trying; a 503 means
    the disk is the problem and asking again later is right. They are deliberately different, because the
    phone decides whether to keep holding a report based on which it gets.
    """
    ctx: Context = request.app[CTX]
    try:
        body = await request.json()
    except ValueError:
        return jerr(400, "The request was not valid JSON.")
    try:
        crash_id, is_new = ctx.crashes.store(body)
    except CrashError as e:
        return jerr(422, str(e), "Fix the report the app is sending; this hub cannot store it as it stands.")
    except sqlite3.Error as e:
        ctx.crashes.failed_writes += 1
        return jerr(503, "The crash report could not be stored.", "Check the hub's disk.", detail=str(e))
    return web.json_response({"id": crash_id, "stored": is_new}, status=201 if is_new else 200)


async def crash_list(request: web.Request) -> web.Response:
    """Newest first. This is the route that answers "what has been crashing?" without the customer doing anything."""
    ctx: Context = request.app[CTX]
    try:
        limit = int(request.query.get("limit") or 50)
    except ValueError:
        return jerr(400, "`limit` must be a whole number.")
    kind = request.query.get("kind") or None
    if kind is not None and kind not in crashes_mod.KINDS:
        return jerr(400, "`kind` must be one of: " + ", ".join(crashes_mod.KINDS) + ".")
    try:
        return web.json_response({"crashes": ctx.crashes.recent(limit=limit, kind=kind)})
    except sqlite3.Error as e:
        return jerr(503, "The crash reports could not be read.", "Check the hub's disk.", detail=str(e))


async def crash_get(request: web.Request) -> web.Response:
    ctx: Context = request.app[CTX]
    try:
        row = ctx.crashes.get(request.match_info["id"])
    except sqlite3.Error as e:
        return jerr(503, "The crash report could not be read.", "Check the hub's disk.", detail=str(e))
    if row is None:
        return jerr(404, "I have no crash report with that id.")
    return web.json_response(row)


# ---- "how was this print?" and why it came out that way (howwasit.py, postprint.py) --------------------------
# Every control is on the phone: the hub asks nothing of anyone sitting at the Mac. A rating is recorded against the
# PRINTER's own print, and the diagnosis is assembled here because only the hub can see the printer.
MAX_PHOTO_BYTES = 20 * 1024 * 1024
MAX_PHOTOS = 6
PHOTO_SUFFIX = {"image/jpeg": ".jpg", "image/png": ".png", "image/heic": ".heic", "image/heif": ".heif"}

# Said to the customer BEFORE the camera opens, and returned by the ask route so the phone can show it verbatim.
# "If it leaves the Mac at all, say so" -- it does, once, to the AI they chose, and only when they ask for a
# diagnosis. Sending a photo is not what sends it anywhere.
PHOTO_PROMISE = ("Your photos stay on this Mac, next to this print. When you ask me to work out what went wrong, "
                 "I send them to the AI you set up on this hub, along with the print's settings and your printer's "
                 "configuration. Nothing is sent anywhere else, and nothing is sent until you ask.")


def _ask_or_404(ctx, key: str):
    row = ctx.asks.get(key)
    return (row, None) if row else (None, jerr(404, "I have no record of being asked about that print."))


def _ask_print_identity(ctx: Context, recording_id: str | None) -> dict[str, Any]:
    """What identifies the print an ask is about, from the recorder: print_id (-> /v1/prints/{id}/picture), started_at,
    ended_at, duration_s, end_photo_url, and a private "title". A field that cannot be resolved is OMITTED, never guessed."""
    if not recording_id:
        return {}
    try:
        found = ctx.store.print_for_job(recording_id)
        if found is None:
            return {}
        row = found[1]
        out: dict[str, Any] = {"print_id": row["print_id"], "started_at": row["started_at"],
                               "duration_s": row["duration_s"]}
        if row.get("ended_at"):
            out["ended_at"] = row["ended_at"]
        title = row.get("display_name") if row.get("display_detail") else None
        if title and title != print_name.UNNAMED:
            out["title"] = title
        url = ctx.store.last_frame_url([sg["job_id"] for sg in row["segments"]])
        if url:
            out["end_photo_url"] = url
        return out
    except Exception:                      # the recorder being unreadable must not hide the question
        return {}


async def asks_pending(request: web.Request) -> web.Response:
    """Every print nobody has answered yet. This is what "answerable later" is: a customer who was asleep when a print
    finished finds the question waiting rather than gone.

    `?order=newest` returns the newest first (the default stays oldest first, for older phones). `?limit=` caps the
    list (default 50, at most 500); `total` is how many are waiting whatever the cap, so a phone can say "72 waiting"
    and not "50". Each row is named for a person: the printer's name, the file, and the question's own title.
    """
    ctx: Context = request.app[CTX]
    order = request.query.get("order") or "oldest"
    if order not in ("oldest", "newest"):
        return jerr(400, "`order` must be `oldest` or `newest`.")
    try:
        limit = int(request.query.get("limit") or 50)
    except ValueError:
        return jerr(400, "`limit` must be a whole number.")
    limit = max(1, min(limit, 500))
    try:
        rows = ctx.asks.pending(limit, newest_first=(order == "newest"))
        total = ctx.asks.pending_count()
    except sqlite3.Error as e:
        return jerr(503, "The print feedback store could not be read.", "Check the hub's disk.", detail=str(e))
    out = []
    for row in rows:
        name = _printer_name(ctx, row.get("printer_id"))
        q = howwasit.question_for(row.get("printer_outcome"), name)
        file, rec_id = None, None
        try:
            for aid in reversed(row.get("attempts") or []):
                att = ctx.ledger.attempt(aid, eta="none")       # only the file and the recording are read
                if att and file is None and att.get("printer_file"):
                    file = att["printer_file"]
                if att and rec_id is None and att.get("recording_id"):
                    rec_id = att["recording_id"]
        except (LedgerError, sqlite3.Error):
            file = None                       # the ledger being unreadable must not hide the question
        ident = await asyncio.to_thread(_ask_print_identity, ctx, rec_id)
        dn, dd = print_name.display(file, ident.pop("title", None)) if file else (None, None)
        out.append({**row, **ident, "printer_name": name, "file": file, "display_name": dn, "display_detail": dd,
                    "title": q["title"], "body": q["body"], "options": q["options"]})
    return web.json_response({"asks": out, "total": total, "photo_promise": PHOTO_PROMISE})


async def asks_dismiss_older(request: web.Request) -> web.Response:
    """Clear the how-was-it backlog: dismiss every pending ask older than N days. Body ``{"older_than_days": 7}``.

    The stored answer is exactly the one the customer's own "No thanks" writes (``rating = "dismissed"``), so the
    asks vanish from the pending list and are counted as dismissed in the ratings. Print records are never touched.
    An ask is as old as the print's end: it is opened the moment the print ends."""
    ctx: Context = request.app[CTX]
    try:
        body = await request.json()
    except ValueError:
        return jerr(400, "The request was not valid JSON.")
    days = body.get("older_than_days") if isinstance(body, dict) else None
    if isinstance(days, bool) or not isinstance(days, int) or not 1 <= days <= 365:
        return jerr(422, "`older_than_days` must be a whole number from 1 to 365.",
                    "Send {\"older_than_days\": 7} to dismiss every question about a print that ended over a week ago.")
    try:
        n = await asyncio.to_thread(ctx.asks.dismiss_older_than, days)
        left = await asyncio.to_thread(ctx.asks.pending_count)
    except sqlite3.Error as e:
        return jerr(503, "The print feedback store could not be read.", "Check the hub's disk.", detail=str(e))
    return web.json_response({"dismissed": n, "remaining": left})


async def ask_get(request: web.Request) -> web.Response:
    ctx: Context = request.app[CTX]
    row, err = _ask_or_404(ctx, request.match_info["key"])
    if err is not None:
        return err
    q = howwasit.question_for(row.get("printer_outcome"), _printer_name(ctx, row.get("printer_id")))
    return web.json_response({**row, "title": q["title"], "body": q["body"], "options": q["options"],
                              "photo_promise": PHOTO_PROMISE})


def _printer_name(ctx, printer_id) -> str:
    e = ctx.manager.entries.get(printer_id or "")
    return (e or {}).get("name") or (e or {}).get("model") or "Your printer"


async def ask_answer(request: web.Request) -> web.Response:
    """How it went, in one tap. Dismissing is an answer: it means do not ask again about this one."""
    ctx: Context = request.app[CTX]
    body, err = await _json_body(request)
    if err is not None:
        return err
    try:
        out = ctx.asks.answer(request.match_info["key"], body.get("rating"), note=body.get("note"))
    except KeyError:
        return jerr(404, "I have no record of being asked about that print.")
    except ValueError as e:
        return jerr(422, str(e), "Send rating as one of: " + ", ".join(howwasit.ANSWERS) + ".")
    except sqlite3.Error as e:
        return jerr(503, "Your answer could not be saved.", "Check the hub's disk and try again.", detail=str(e))
    return web.json_response({**out, "photo_promise": PHOTO_PROMISE if out["wants_help"] else None})


async def ask_add_photo(request: web.Request) -> web.Response:
    """A photo of the print, as multipart `file` parts. Several are expected: one angle rarely shows a failure.

    A photo is never required -- the diagnosis runs without one -- so this route existing is an offer, not a gate.
    """
    ctx: Context = request.app[CTX]
    key = request.match_info["key"]
    row, err = _ask_or_404(ctx, key)
    if err is not None:
        return err
    if not request.content_type.startswith("multipart/"):
        return jerr(415, "Send the photos as multipart/form-data.", "One or more parts named file.")
    if row["photo_count"] >= MAX_PHOTOS:
        return jerr(422, f"There are already {MAX_PHOTOS} photos of this print.",
                    "That is plenty to work from; ask me to look at it now.")
    out = howwasit.photo_dir(key)
    saved = []
    try:
        out.mkdir(parents=True, exist_ok=True)
        reader = await request.multipart()
        while (part := await reader.next()) is not None:
            if part.name != "file" or row["photo_count"] + len(saved) >= MAX_PHOTOS:
                await part.release()
                continue
            suffix = PHOTO_SUFFIX.get((part.headers.get("Content-Type") or "").split(";")[0].strip(), ".jpg")
            dest = out / f"{time.time_ns()}{suffix}"
            size = 0
            with dest.open("wb") as fh:
                while chunk := await part.read_chunk(1 << 20):
                    size += len(chunk)
                    if size > MAX_PHOTO_BYTES:
                        dest.unlink(missing_ok=True)
                        return jerr(413, "That photo is too large.", "Send a smaller one.")
                    fh.write(chunk)
            if size == 0:
                dest.unlink(missing_ok=True)
                continue
            ctx.asks.add_photo(key, str(dest), size)
            saved.append({"bytes": size})
    except (ValueError, OSError) as e:
        return jerr(400, "The photos could not be read.", "Try sending them again.", detail=str(e))
    if not saved:
        return jerr(422, "No photo came with the request.", "Send at least one part named file.")
    return web.json_response({**(ctx.asks.get(key) or {}), "added": len(saved), "photo_promise": PHOTO_PROMISE},
                             status=201)


async def _diagnosis_evidence(ctx, row: dict[str, Any], question: str | None, reveal: bool):
    """Assemble one print's evidence. The hub is the only thing that can see the printer, so the gathering is here
    and the joining is in postprint.gather, which is pure and tested on its own."""
    attempts = [a for a in (ctx.ledger.attempt(aid) for aid in row.get("attempts") or []) if a]
    if not attempts:
        return None, jerr(404, "I no longer have the record of that print, so there is nothing to reason from.")
    a = attempts[-1]
    settings = None
    if a.get("settings_sha256"):
        settings = ctx.ledger.settings_blob(a["settings_sha256"])
    history = []
    if a.get("gcode_sha256") or a.get("model_ref"):
        history = [h for h in ctx.ledger.memory_for(model_ref=a.get("model_ref"),
                                                    gcode_sha256=a.get("gcode_sha256"))
                   if h["attempt_id"] != a["attempt_id"]]
    window, printer_file = _recorded_window(ctx, a.get("recording_id"))
    config_files, macros, unreadable = [], None, []
    drv = ctx.manager.get_driver(a.get("printer_id") or "")
    if drv is None:
        unreadable.append({"source": "config", "what": postprint.SOURCES["config"],
                           "why": "the hub is not connected to this printer right now, so its configuration and "
                                  "macros could not be read."})
    else:
        try:
            config_files.append(await drv.read_config_file("printer.cfg", reveal))
        except (DriverError, BadArgs, Unsupported, printer_source.RedactionError) as e:
            unreadable.append({"source": "config", "what": "the printer's file printer.cfg",
                               "why": f"it could not be read from the printer ({type(e).__name__})."})
        try:
            all_macros = await drv.macros(reveal)
            picked = printer_source.select_macros(all_macros.get("macros") or [], question or "why did this print "
                                                  "come out badly", gcode="")
            macros = {**all_macros, "macros": picked}
        except (DriverError, BadArgs, Unsupported, printer_source.RedactionError) as e:
            unreadable.append({"source": "macros", "what": postprint.SOURCES["macros"],
                               "why": f"the printer's macros could not be read ({type(e).__name__})."})
    return {"attempt": a, "settings": settings, "history": history, "window": window,
            "printer_file": printer_file, "config_files": config_files, "macros": macros,
            "unreadable": unreadable}, None


def _recorded_window(ctx, recording_id):
    """What the hub watched the printer do: its state changes, pauses and the layer range it saw. NOT klippy.log,
    which printer_source refuses to read; postprint says so in the answer."""
    if not recording_id or not ctx.store.job_exists(recording_id):
        return [], None
    try:
        frames = ctx.store.index(recording_id)
    except sqlite3.Error:
        return [], None
    out = []
    last = None
    for f in frames:
        if f.get("state") != last:
            last = f.get("state")
            out.append({"at": f.get("at"), "layer": f.get("layer"), "kind": "state", "what": last})
    if frames:
        layers = [f["layer"] for f in frames if isinstance(f.get("layer"), int)]
        out.append({"kind": "frames", "what": f"{len(frames)} camera frames were recorded during the print"
                                              + (f"; the layer number the printer reported ran from {min(layers)} "
                                                 f"to {max(layers)}" if layers else
                                                 "; the printer reported no layer numbers")})
    return out, None


async def ask_diagnose(request: web.Request) -> web.Response:
    """Work out why the print came out like that, from the photos AND everything else about that one print.

    The photos are the cheap part. What makes this answerable is the join: the sliced file's own header, the slicer
    settings, the printer's own configuration and macros, what the hub watched happen, the pace against the estimate
    and how the file has gone before. Every statement must cite one of those, and postprint.verify deletes any that
    cannot. A photo is never required.
    """
    ctx: Context = request.app[CTX]
    key = request.match_info["key"]
    row, err = _ask_or_404(ctx, key)
    if err is not None:
        return err
    body, err = await _json_body(request)
    if err is not None:
        return err
    question = body.get("question") if isinstance(body.get("question"), str) else None
    reveal = body.get("include_secrets") is True
    provider, err = await _ask_provider(request)
    if err is not None:
        return err
    try:
        ev, err = await _diagnosis_evidence(ctx, row, question, reveal)
    except (LedgerError, sqlite3.Error) as e:
        return _ledger_down(e)
    if err is not None:
        return err
    images = []
    for p in ctx.asks.photos(key):
        try:
            images.append(Path(p["path"]).read_bytes())
        except OSError:
            ev["unreadable"].append({"source": "photo", "what": postprint.SOURCES["photo"],
                                     "why": "a photo you sent is no longer on the Mac, so it was not looked at."})
    try:
        verdicts, blind = await postprint.read_photos(provider, images)
    except Exception as e:
        return _ask_failed(e)
    bundle = postprint.gather(ev["attempt"], print_key=key, rating=row.get("rating"), note=row.get("note"),
                              settings=ev["settings"], printer_file=ev["printer_file"],
                              config_files=ev["config_files"], macros=ev["macros"], window=ev["window"],
                              history=ev["history"], photo_verdicts=verdicts,
                              unreadable=ev["unreadable"] + blind)
    try:
        d = await postprint.diagnose(provider, bundle, question=question)
    except Exception as e:
        return _ask_failed(e)
    return web.json_response(d.to_dict())


async def ask_ratings(request: web.Request) -> web.Response:
    """What the ratings add up to: how often prints come out well, per printer. Worth collecting even with no photo."""
    ctx: Context = request.app[CTX]
    try:
        return web.json_response(ctx.asks.success_rate(request.query.get("printer_id") or None))
    except sqlite3.Error as e:
        return jerr(503, "The print feedback store could not be read.", "Check the hub's disk.", detail=str(e))

# ---- the print ledger ---------------------------------------------------------------------------------------
def _ledger_down(e: Exception) -> web.Response:
    return jerr(503, "The print ledger could not be read or written.", "Check the hub's disk and try again.",
                detail=str(e))


def _ledger_eta(request: web.Request) -> str:
    """THE ETA HISTORY IS THINNED UNLESS ASKED FOR. A long print records ~100,000 predictions, so one SV08 Max attempt
    was 10 MB and its list 52 MB, which took the phone over three minutes and cannot cross the relay (1 MiB a frame).
    Every client reads only the first and last estimate, and `Ledger._eta_ends` keeps exactly the predictions that
    decide those, in the same shape, so a phone or Mac that predates this draws the same rows from the thinned list.
    `?full=1` returns every prediction."""
    return "all" if request.query.get("full") in ("1", "true") else "ends"


async def ledger_list(request: web.Request) -> web.Response:
    """`?printer_id=&limit=` newest first; `?before=<attempt_id>` is the next page after that attempt (a client that
    does not send it gets the first page, as before); `?full=1` see `_ledger_eta`. The reply is still a bare list."""
    try:
        limit = int(request.query.get("limit", "50"))
    except ValueError:
        return jerr(400, "limit must be a number.")
    try:
        return web.json_response(request.app[CTX].ledger.attempts(request.query.get("printer_id") or None,
                                                                   max(1, min(limit, 500)), eta=_ledger_eta(request),
                                                                   before=request.query.get("before") or None))
    except KeyError:
        return jerr(400, "There is no print with that id to page from.",
                    "Pass the attempt_id of the last print on the page you already have, or leave before out.")
    except LedgerError as e:
        return _ledger_down(e)


async def ledger_get(request: web.Request) -> web.Response:
    try:
        a = request.app[CTX].ledger.attempt(request.match_info["id"], eta=_ledger_eta(request))
    except LedgerError as e:
        return _ledger_down(e)
    return web.json_response(a) if a else jerr(404, "No such attempt.")


async def ledger_bed_mesh(request: web.Request) -> web.Response:
    """The bed mesh that was in place when this print started. Always 200 for a known print, with `status`
    saying which of captured / unsupported / unreachable / failed / not_recorded it is; `mesh` is non-null only
    for "captured". Unlike the live route, an unmeasured bed is a normal answer here, not a refusal."""
    try:
        r = request.app[CTX].ledger.bed_mesh_for(request.match_info["id"])
    except (LedgerError, sqlite3.Error) as e:
        return _ledger_down(e)
    return web.json_response(r) if r else jerr(404, "No such attempt.")


_SETTINGS_WHY = {
    "pending": "The hub had not yet been able to read this print's settings from the printer when it ended.",
    "unreachable": "The printer could not be reached at the moment the hub tried to read this print's settings.",
    "tail_only": "The printer only shared the end of the file, which did not include the slicer settings.",
    "ambiguous": "The hub could not be sure which file the printer was running, so it recorded no settings rather than guess.",
    "unsupported": "This printer does not let the hub read the settings a print was sliced with.",
    "failed": "Reading this print's settings failed.",
    "no_block": "The file carries no slicer settings (it was not sliced by Orca or Bambu Studio).",
    "not_recorded": "The hub did not record the settings for this print.",
}


async def ledger_settings(request: web.Request) -> web.Response:
    """The slicer settings this print was sliced with: ``{attempt_id, settings: {key: value}, count}``. 404, in words, when
    the hub has none for it (``settings_status`` says why)."""
    ctx: Context = request.app[CTX]
    aid = request.match_info["id"]
    try:
        att = ctx.ledger.attempt(aid)
        if att is None:
            return jerr(404, "No such attempt.")
        sha = att.get("settings_sha256")
        blob = ctx.ledger.settings_blob(sha) if sha else None
    except (LedgerError, sqlite3.Error) as e:
        return _ledger_down(e)
    if not blob:
        # The print's own file, when the hub keeps it (print_files.py): the settings are in it.
        pinfo = att.get("print") if isinstance(att.get("print"), dict) else {}
        pfile = pinfo.get("printer_file") or att.get("printer_file")
        kept = (await asyncio.to_thread(_print_files(ctx).kept_path, att.get("printer_id") or "", pfile,
                                        att.get("started_at"))) if pfile else None
        if kept is not None and kept.suffix.lower() in file_facts.GCODE_SUFFIXES:
            try:
                got = await asyncio.to_thread(gcode_settings.read_settings_from_file, kept)
            except Exception:                            # noqa: BLE001 - no block in the file: the 404 below says why
                got = {}
            if got:
                return web.json_response({"attempt_id": aid, "settings": got, "count": len(got), "from": "file"})
    if not blob:
        status = att.get("settings_status") or "not_recorded"
        return jerr(404, _SETTINGS_WHY.get(status, "The hub has no slicer settings for this print."),
                    "Settings are read when a print starts; a print recorded before that, or from a file without them, has none.",
                    settings_status=status)
    return web.json_response({"attempt_id": aid, "settings": blob, "count": len(blob)})


async def ledger_usable(request: web.Request) -> web.Response:
    ctx: Context = request.app[CTX]
    try:
        body = await request.json()
    except ValueError:
        return jerr(400, "The request was not valid JSON.")
    if not isinstance(body, dict):
        return jerr(400, "The request body must be an object.")
    try:
        new_id = ctx.ledger.set_usable_objects(request.match_info["id"], body.get("usable"), body.get("attempted"))
    except KeyError:
        return jerr(404, "No such attempt.")
    except ValueError as e:
        return jerr(422, str(e), "Send usable and attempted as whole numbers, usable no more than attempted.")
    except LedgerError as e:
        return _ledger_down(e)
    try:
        return web.json_response(ctx.ledger.attempt(new_id, eta="ends"))    # the phone decodes this over the relay
    except LedgerError as e:
        return _ledger_down(e)


async def ledger_metrics(request: web.Request) -> web.Response:
    try:
        return web.json_response(request.app[CTX].ledger.metrics(request.query.get("printer_id") or None))
    except LedgerError as e:
        return _ledger_down(e)


# ---- accounts: sign in, and the first signed-in phone to ask owns the hub -----------------------------------
def _known_phone(ctx: Context, routing: str, box: str) -> bool:
    """Is this a phone already paired through the relay? Call only once the sender has proved it holds `box`'s key."""
    try:
        peer = PeerStore().get(routing)
    except PeerStoreError as e:
        log.error("cannot check paired phones: %s", e)
        return False
    return peer is not None and peer.box == box


async def pair_exchange(request: web.Request) -> web.Response:
    """`POST /v1/pair`: trade an Apple/Google sign-in for a token. Unauthenticated by design: it is how a phone GETS one.
    Two shapes (`lan_signin`): `{box, nonce_b64, ciphertext_b64}`, sealed and tied to one phone and answered sealed; and
    the older `{provider, identity_token}`, answered `{token, hub, claimed}`. The hub verifies the identity token itself.
    A claimed hub answers only its owner. An unclaimed one is claimed by a caller it already trusts, or by the first to
    ask while it is open for setup (`ownership`). `claimed` is true when THIS call made the account the owner."""
    ctx: Context = request.app[CTX]
    if request.get(RELAY_PEER):
        return jerr(404, "This phone is already connected.", "")
    caller = request.remote or "unknown"
    if ctx.pair_limiter.blocked(caller):
        return jerr(429, "Too many sign-in attempts in a row.", "Wait five minutes, then try again.")
    try:
        body = await request.json()
    except ValueError:
        body = None
    body = body if isinstance(body, dict) else {}
    tied: lan_signin.TiedSignIn | None = None
    ident = None
    if "ciphertext_b64" in body:
        try:
            ident = load_relay_identity()
            tied = lan_signin.open_tied(body, ident)
        except RelayIdentityError as e:
            return jerr(503, e.reason, e.fix)
        except lan_signin.SignInError as e:
            log.warning("a sealed sign-in was refused (%s)", e)
            ctx.pair_limiter.record_failure(caller)
            return jerr(401, "That sign-in was not made for this phone and this Mac.", SIGN_IN_AGAIN)
        provider, token = tied.provider, tied.token
    else:
        provider, token = body.get("provider", "apple"), body.get("identity_token")
        if not isinstance(provider, str) or not isinstance(token, str) or not token:
            ctx.pair_limiter.record_failure(caller)
            return jerr(400, "No sign-in came with that request.", "Sign in on your phone and try again.")
        if ctx.lan_policy.require_tied:
            return jerr(401, "This Mac needs a newer version of the PrinterPilot app to sign in.",
                        "Update PrinterPilot on your phone, then sign in again.")
    try:
        if tied is not None:
            who = await ctx.identity.verify(provider, token, expected_nonce=tied.nonce)
        else:
            who = await ctx.identity.verify(provider, token, refuse_tied=True)
            if ctx.spent_sign_ins.used_elsewhere(token, caller):
                raise IdentityError("That sign-in has already been used.", SIGN_IN_AGAIN)
    except IdentityError as e:
        if e.status != 503:                       # the Mac being offline is not the caller's fault
            ctx.pair_limiter.record_failure(caller)
        return jerr(e.status, e.reason, e.fix)
    h = request.headers.get("Authorization", "")
    trusted = (h.startswith("Bearer ") and ctx.tokens.verify(h[7:].strip())) or (
        tied is not None and _known_phone(ctx, tied.routing, tied.box))
    result = ctx.owner.claim(who, trusted=trusted)
    if result is Claim.TAKEN:
        return jerr(403, "This PrinterPilot belongs to a different account.",
                    "Sign in with the account you set it up with, or reset it from the Mac.")
    if result is Claim.DAMAGED:
        return jerr(403, *OWNER_DAMAGED)
    if result is Claim.CLOSED:
        if hub_has_phones(ctx.tokens):
            return jerr(403, "This Mac already has a phone connected, so it isn't accepting a new sign-in.",
                        "On the connected phone, open Settings and choose \"Show a code for another phone\". Or, on the Mac, "
                        "run: python -m printerpilot_hub allow-claim")
        return jerr(403, "This Mac has stopped waiting to be set up.",
                    "Restart the Mac, then sign in within two hours.")
    if result is Claim.CLAIMED and ctx.account_directory is not None:
        ctx.account_directory.poke.set()                   # publish this account's entry now, not at the next timer
    answer = {"hub": computer_name(), "claimed": result is Claim.CLAIMED}
    if tied is not None:
        minted = ctx.tokens.create_for_phone(tied.routing, who.account)
        return web.json_response({**answer, "sealed": tied.reply(ident, {**answer, "token": minted})})
    ctx.spent_sign_ins.note(token, caller)
    ctx.lan_use.note_plain_sign_in()
    return web.json_response({"token": ctx.tokens.create("phone", account=who.account), **answer})


def hub_has_phones(tokens: TokenStore) -> bool:
    """Has any phone ever been connected to this hub and not removed? An unreadable list counts as yes: a hub that
    cannot tell must not open itself for setup."""
    try:
        return bool(PeerStore().all()) or tokens.has_phones()
    except (PeerStoreError, OSError, ValueError, AttributeError) as e:
        log.error("cannot tell whether phones are connected (%s)", type(e).__name__)
        return True


async def relay_pairing(request: web.Request) -> web.Response:
    """`POST /v1/relay/pairing` -> the payload a phone needs to reach this hub through the relay. Authenticated like
    everything else: a phone that is already connected (at home, or by any route it has today) asks for it and
    pairs itself, so the customer types nothing and no secret appears on a screen. A phone already paired through
    the relay has no use for it. 404 when the relay is not configured, because there is then nothing to pair with."""
    if request.get(RELAY_PEER):
        return jerr(404, "This phone is already connected.", "")
    url = configured_relay_url()
    if not url:
        return jerr(404, "Connecting from outside your home is not switched on for this Mac.",
                    "Set PRINTERPILOT_RELAY_URL for the hub and restart it.")
    try:
        return web.json_response(build_payload(url))
    except RelayIdentityError as e:
        return jerr(503, e.reason, e.fix)


async def relay_pairing_code(request: web.Request) -> web.Response:
    """`POST /v1/relay/pairing-code` -> {"code": "ABCD-EFGH-JKMN", "expires_at_unix": n}. For a phone that is already
    connected to show on its screen, so a SECOND phone (or one that has never been on the home network) can pair by
    typing 12 characters. Owlka's scheme, registered with the same relay routes (`relay_pair_code`)."""
    ctx: Context = request.app[CTX]
    url = configured_relay_url()
    if not url:
        return jerr(404, "Connecting from outside your home is not switched on for this Mac.",
                    "Set PRINTERPILOT_RELAY_URL for the hub and restart it.")
    try:
        ident = load_relay_identity()
        payload = build_payload(url)
        code = relay_pair_code.new_code()
        expires = await ctx.register_pair_code(url, ident, code, payload, PAIRING_TTL_S)
    except RelayIdentityError as e:
        return jerr(503, e.reason, e.fix)
    except relay_pair_code.PairCodeError as e:
        return jerr(502, e.reason, e.fix)
    # The key fingerprint travels with the code so the phone that MINTED it can show both. The new
    # phone receives this hub's keys FROM THE RELAY and computes the same ten characters itself, so a
    # relay that substituted its own keypair shows a different code on the two screens. This value is
    # derived from public keys only and is safe to display; it is not a secret and not a second factor.
    # `None` rather than a fallback if either key is unusable -- see `hub_key_fingerprint.fingerprint`.
    return web.json_response({"code": relay_pair_code.display(code), "expires_at_unix": expires,
                              "key_fingerprint": hub_key_fingerprint.fingerprint(payload["hub"], payload["box"])})


LAN_IDENTITY_CONTEXT = b"printerpilot.lan.identity.v1"
LAN_BOX_CONTEXT = b"printerpilot.lan.box.v1"


async def lan_identity(request: web.Request) -> web.Response:
    """`GET /v1/lan/identity?nonce=<8..128 chars>` -> {"routing", "sig", "box", "box_sig", "tls", "tls_sig"}. PUBLIC, so a
    phone that is already paired can prove a machine on the Wi-Fi is THIS hub before it sends that machine a token.
    The signature covers a fixed context string plus the caller's nonce, so it can be replayed to nobody and cannot
    be mistaken for the relay handshake signature. Reveals only the public key, which the relay already knows."""
    ctx: Context = request.app[CTX]
    nonce = request.query.get("nonce", "")
    if not 8 <= len(nonce) <= 128 or not nonce.isascii():
        return jerr(400, "A nonce of 8 to 128 characters is needed.")
    try:
        ident = load_relay_identity()
    except RelayIdentityError as e:
        return jerr(503, e.reason, e.fix)
    sig = ident.signing.sign(LAN_IDENTITY_CONTEXT + nonce.encode())
    # `box` is the key a phone seals its sign-in to (lan_signin). Signed separately, so an app that predates it still
    # checks exactly the signature it always did.
    box_sig = ident.signing.sign(LAN_BOX_CONTEXT + nonce.encode() + b"\x00" + ident.box_pubkey_b64.encode())
    return web.json_response({"routing": ident.routing_pubkey_b64, "sig": base64.b64encode(sig).decode("ascii"),
                              "box": ident.box_pubkey_b64, "box_sig": base64.b64encode(box_sig).decode("ascii"),
                              **(ctx.lan_tls.announce(ident, nonce) if ctx.lan_tls
                                 else lan_tls.announce_none(ident, nonce) if ctx.lan_tls_failed else {})})


async def lan_credential(request: web.Request) -> web.Response:
    """`POST /v1/lan/credential` -> {"token": "pp_..."}. ONLY for a phone that arrived through the relay: its key already
    vouches for it, and the answer travels sealed, so the token never crosses the internet in the clear. It lets that
    phone talk to this hub directly on the home network. One live token per phone; asking again replaces it."""
    peer = request.get(RELAY_PEER)
    if not peer:
        return jerr(404, "Only a phone connected through the relay asks for this.", "")
    ctx: Context = request.app[CTX]
    return web.json_response({"token": ctx.tokens.create_replacing(f"relay-phone-{str(peer)[:12]}")})


async def release_hub(request: web.Request) -> web.Response:
    """`POST /v1/release`: the owner hands the hub back ("Forget this Mac"). It becomes claimable again and every
    phone that signed in with an account is signed out. Authenticated like everything else, and then narrower:

      * only a token minted by an account sign-in can ask. A hand-made `pair-app` token belongs to nobody, so it
        is refused (and is never revoked by a release, so a phone connected that way keeps working);
      * that account must be the hub's CURRENT owner, checked under the same lock as the claim;
      * nothing arriving through the relay can: it carries no account.

    Printers, history and recordings are not touched."""
    ctx: Context = request.app[CTX]
    token = request.headers.get("Authorization", "")[7:].strip()
    account = None if request.get(RELAY_PEER) else ctx.tokens.account_of(token)
    provider, _, sub = (account or "").partition(":")
    if not account or not provider or not sub:
        return jerr(403, "This phone was connected with a hand-made token, not an account, so it cannot hand this Mac back.",
                    "On the Mac, run: python -m printerpilot_hub reset-owner")
    if not ctx.owner.release(Identity(provider, sub)):
        return jerr(403, "Only the account that owns this PrinterPilot can forget it.",
                    "Sign in with the account you set it up with.")
    signed_out = ctx.tokens.revoke_accounts()
    # Sign-ins, not phones: this is a token count, and nothing caps or de-duplicates them.
    log.warning("hub released by its owner; %d sign-in(s) revoked", signed_out)
    return web.json_response({"released": True})


def build_app(ctx: Context) -> web.Application:
    app = web.Application(middlewares=[auth_mw])
    app[CTX] = ctx
    r = app.router
    r.add_get("/v1/printers", list_printers)
    r.add_get("/v1/printers/order", get_printer_order)
    r.add_put("/v1/printers/order", put_printer_order)
    r.add_get("/v1/overview", get_overview)
    r.add_get("/v1/model-page", model_page_get)
    r.add_put("/v1/model-page", model_page_put)
    r.add_delete("/v1/model-page", model_page_delete)
    r.add_post("/v1/printers", add_printer)
    r.add_get("/v1/printers/{id}", get_printer)
    r.add_patch("/v1/printers/{id}", patch_printer)
    r.add_delete("/v1/printers/{id}", delete_printer)
    r.add_get("/v1/printers/{id}/stream", stream_printer)
    r.add_get("/v1/printers/{id}/job/thumbnail", job_thumbnail)
    r.add_post("/v1/printers/{id}/commands", post_command)
    r.add_get("/v1/printers/{id}/recordings", list_recordings)
    r.add_get("/v1/printers/{id}/prints", list_prints)
    r.add_get("/v1/printers/{id}/analytics", get_analytics)
    r.add_get("/v1/printers/{id}/why-slow", why_slow)
    r.add_get("/v1/printers/{id}/objects", get_objects)
    r.add_get("/v1/printers/{id}/bed-mesh", get_bed_mesh)
    r.add_get("/v1/printers/{id}/bed", get_bed_size)
    r.add_get("/v1/printers/{id}/bed-mesh/profiles", get_mesh_profiles)
    r.add_get("/v1/printers/{id}/console", get_console)
    r.add_get("/v1/printers/{id}/commands/catalog", get_command_catalog)
    r.add_get("/v1/printers/{id}/temps/history", get_temp_history)
    r.add_get("/v1/printers/{id}/system", get_system)
    r.add_get("/v1/printers/{id}/endstops", get_endstops)
    r.add_get("/v1/printers/{id}/config", get_config_files)
    r.add_get("/v1/printers/{id}/config/file", get_config_file)
    r.add_get("/v1/printers/{id}/config/macros", get_config_macros)
    r.add_get("/v1/printers/{id}/source", get_source)
    r.add_get("/v1/printers/{id}/source/file", get_source_file)
    r.add_post("/v1/printers/{id}/source/fetch", post_source_fetch)
    r.add_get("/v1/printers/{id}/files", get_files)
    r.add_get("/v1/printers/{id}/files/metadata", get_file_metadata)
    r.add_get("/v1/printers/{id}/files/tools", get_file_tools)
    r.add_get("/v1/printers/{id}/trays", get_printer_trays)
    r.add_get("/v1/printers/{id}/files/thumbnail", get_file_thumbnail)
    r.add_get("/v1/printers/{id}/jobs", get_jobs)
    r.add_get("/v1/print-files", print_files_route)
    r.add_get("/v1/print-elsewhere", print_elsewhere_route)
    r.add_get("/v1/print-files/plate", print_files_plate_route)
    r.add_post("/v1/print-files/backfill", print_files_backfill_route)
    r.add_post("/v1/print-files/find-original", print_files_find_original)
    r.add_post("/v1/print-files/link", print_files_link)
    r.add_get("/v1/print-files/online-picture/{id}", print_files_online_picture)
    r.add_get("/v1/files/gcode/settings", gcode_settings_route)
    r.add_delete("/v1/printers/{id}/alerts", clear_alerts)
    r.add_post("/v1/printers/{id}/alerts/{alert}/restore", restore_alert)
    r.add_post("/v1/printers/{id}/controls/retry", retry_controls)
    r.add_post("/v1/printers/{id}/plate_cleared", plate_cleared)
    r.add_get("/v1/notices/{notice_id}/picture", notice_picture_route)
    r.add_get("/v1/notification-prefs", get_notification_prefs)
    r.add_put("/v1/notification-prefs", put_notification_prefs)
    r.add_put("/v1/notification-prefs/ai-check/{printer_id}", put_ai_check)
    r.add_post("/register-device", register_device)
    r.add_post("/v1/live-activity-token", register_live_activity)
    r.add_post("/v1/live-activity-start-token", register_live_activity_start_token)
    r.add_post("/v1/live-activity-channel", live_activity_channel)
    r.add_post("/v1/live-activity-channel-card", live_activity_channel_card)
    r.add_get("/v1/discover", discover_h)
    r.add_get("/v1/catalogue", catalogue_h)
    r.add_get("/v1/recordings/{job_id}/index", rec_index)
    r.add_get("/v1/recordings/{job_id}/frame/{at}", rec_frame)
    r.add_get("/v1/recordings/{job_id}/thumb/{at}", rec_thumb)
    r.add_get("/v1/cameras/{camera_id}/live", cam_live)
    r.add_get("/v1/cameras/{camera_id}/snapshot", cam_snapshot)
    r.add_get("/v1/cameras/{camera_id}/saved", cam_saved)
    r.add_get("/v1/ask", ask_capabilities)
    r.add_post("/v1/ask/design", ask_design_route)
    r.add_post("/v1/ask/design/options", ask_design_options)
    r.add_post("/v1/ask/design/options/{id}/choose", ask_design_option_choose)
    r.add_post("/v1/ask/design/options/{id}/discard", ask_design_options_discard)
    r.add_get("/v1/ask/design/options/{id}/{n}/model", ask_design_option_model)
    r.add_post("/v1/ask/design/{id}/discard", ask_design_discard)
    r.add_post("/v1/ask/slice", ask_slice)
    r.add_post("/v1/ask/why", ask_why_route)
    r.add_post("/v1/ask/ai-search", ask_ai_search)
    r.add_post("/v1/ask/ai-search/similar", ask_ai_search_similar)
    r.add_post("/v1/ask/ai-search/stream", ask_ai_search_stream)
    r.add_post("/v1/ask/ai-search/run", ask_ai_search_run)
    r.add_get("/v1/ask/ai-search/history", ask_ai_search_history_list)
    r.add_get("/v1/ask/ai-search/history/{id}", ask_ai_search_history_get)
    r.add_delete("/v1/ask/ai-search/history/{id}", ask_ai_search_history_delete)
    r.add_get("/v1/chat/threads", chat_threads_list)
    r.add_post("/v1/chat/threads", chat_thread_create)
    r.add_get("/v1/chat/threads/{id}", chat_thread_get)
    r.add_delete("/v1/chat/threads/{id}", chat_thread_delete)
    r.add_patch("/v1/chat/threads/{id}", chat_thread_rename)
    r.add_post("/v1/chat/threads/{id}/turns", chat_turn)
    r.add_post("/v1/chat/threads/{id}/notes", chat_note)
    r.add_post("/v1/chat/threads/{id}/attachments", chat_attachment_begin)
    r.add_post("/v1/chat/threads/{id}/attachments/{aid}/chunks", chat_attachment_chunk)
    r.add_get("/v1/chat/threads/{id}/attachments/{aid}", chat_attachment_get)
    r.add_post("/v1/chat/threads/{id}/attachments/{aid}/complete", chat_attachment_complete)
    r.add_get("/v1/chat/memory", chat_memory_list)
    r.add_delete("/v1/chat/memory", chat_memory_forget_all)
    r.add_delete("/v1/chat/memory/{id}", chat_memory_forget)
    r.add_get("/v1/chat/jobs/{id}", chat_job)
    r.add_post("/v1/chat/threads/{id}/owlka-jobs/{job}/resend", chat_owlka_resend)
    r.add_post("/v1/chat/threads/{id}/stop", chat_stop)
    r.add_get("/v1/chat/quiet", chat_quiet)
    r.add_post("/v1/cad/designs/{id}/revert", cad_revert)
    r.add_post("/v1/crashes", crash_report)
    r.add_get("/v1/crashes", crash_list)
    r.add_get("/v1/crashes/{id}", crash_get)
    r.add_get("/v1/prints/{print_id}/picture", print_picture_route)
    r.add_get("/v1/prints/{print_id}/facts", print_facts_route)
    r.add_get("/v1/prints/{print_id}/timelapse", print_timelapse_route)
    r.add_get("/v1/prints/{print_id}/timelapse/video", print_timelapse_video_route)
    r.add_get("/v1/prints/{print_id}/timelapse/part", print_timelapse_part_route)
    r.add_get("/v1/printers/{id}/job/picture", job_picture_route)
    r.add_get("/v1/queue/{id}/picture", queue_picture_route)
    r.add_get("/v1/queue/candidates/{adapt_job}/picture", queue_candidate_picture_route)
    r.add_get("/v1/prints/asks", asks_pending)
    r.add_post("/v1/prints/asks/dismiss-older", asks_dismiss_older)
    r.add_get("/v1/prints/ratings", ask_ratings)
    r.add_get("/v1/prints/{key}/ask", ask_get)
    r.add_post("/v1/prints/{key}/answer", ask_answer)
    r.add_post("/v1/prints/{key}/photos", ask_add_photo)
    r.add_post("/v1/prints/{key}/diagnose", ask_diagnose)
    r.add_get("/v1/ledger/attempts", ledger_list)
    r.add_get("/v1/ledger/attempts/{id}", ledger_get)
    r.add_get("/v1/ledger/attempts/{id}/bed-mesh", ledger_bed_mesh)
    r.add_get("/v1/ledger/attempts/{id}/settings", ledger_settings)
    r.add_post("/v1/ledger/attempts/{id}/usable", ledger_usable)
    r.add_get("/v1/ledger/metrics", ledger_metrics)
    r.add_get("/v1/llm/providers", llm_list)
    r.add_put("/v1/llm/providers/{id}", llm_put)
    r.add_delete("/v1/llm/providers/{id}", llm_delete)
    r.add_post("/v1/llm/probe/{id}", llm_probe)
    r.add_get("/v1/llm/claude/accounts", claude_accounts)
    r.add_post("/v1/llm/claude/login/start", claude_login_start)
    r.add_post("/v1/llm/claude/login/complete", claude_login_complete)
    r.add_post("/v1/llm/claude/use", claude_use)
    r.add_get("/v1/slicer/schema", slicer_schema)
    r.add_get("/v1/slicer/my-presets", my_presets_list)
    r.add_post("/v1/slicer/my-presets", my_presets_create)
    r.add_post("/v1/slicer/my-presets/from-spool", my_presets_from_spool)
    r.add_post("/v1/slicer/my-presets/from-profile", my_presets_from_profile)
    r.add_get("/v1/slicer/filament-profiles/search", filament_profile_search)
    r.add_put("/v1/slicer/my-presets/{id}", my_presets_update)
    r.add_delete("/v1/slicer/my-presets/{id}", my_presets_delete)
    r.add_get("/v1/slicer/presets", slicer_presets)
    r.add_get("/v1/slicer/preset", slicer_preset)
    r.add_post("/v1/slicer/slice", slicer_slice)
    r.add_post("/v1/slicer/objects", slicer_objects)
    r.add_get("/v1/slicer/calibrations", slicer_calibrations)
    r.add_post("/v1/slicer/calibrations/{test}", slicer_calibration_start)
    r.add_get("/v1/slicer/jobs/{id}", slicer_job)
    r.add_post("/v1/slicer/jobs/{id}/cancel", slicer_cancel)
    r.add_get("/v1/slicer/jobs/{id}/plan", slicer_plan)
    r.add_get("/v1/slicer/version", slicer_version)
    r.add_post("/v1/slicer/compare", slicer_compare)
    r.add_get("/v1/slicer/compare/{id}", slicer_compare_status)
    r.add_post("/v1/slicer/mix/suggest", slicer_mix_suggest)
    r.add_post("/v1/slicer/mix/estimate", slicer_mix_estimate)
    r.add_post("/v1/adapt/inspect", adapt_inspect)
    r.add_post("/v1/adapt/apply", adapt_apply)
    r.add_get("/v1/adapt/jobs/{id}", adapt_job)
    r.add_post("/v1/adapt/jobs/{id}/slice", adapt_job_slice)
    r.add_post("/v1/adapt/copies", adapt_copies)
    r.add_post("/v1/adapt/fits", adapt_fits)
    r.add_post("/v1/adapt/size-table", adapt_size_table)
    r.add_post("/v1/adapt/size-estimate", adapt_size_estimate)
    r.add_post("/v1/fuse/inspect", fuse_inspect)
    r.add_post("/v1/fuse/apply", fuse_apply)
    r.add_get("/v1/cad/vocabulary", cad_vocabulary)
    r.add_get("/v1/cad/shapes", cad_shapes)
    r.add_post("/v1/cad/sketch/solve", cad_sketch_solve)
    r.add_get("/v1/cad/kernel", cad_kernel_status)
    r.add_get("/v1/cad/shapes/thumbnails", cad_shape_thumbnails)
    r.add_post("/v1/cad/preview", cad_preview)
    r.add_post("/v1/cad/mesh", cad_mesh_combine)
    r.add_post("/v1/cad/model/inspect", cad_model_inspect)
    r.add_post("/v1/cad/model/edit", cad_model_edit)
    r.add_post("/v1/cad/model/measure", cad_model_measure)
    r.add_post("/v1/cad/model/from-step", cad_model_from_step)
    r.add_get("/v1/cad/designs", cad_designs_list)
    r.add_post("/v1/cad/designs", cad_design_create)
    r.add_get("/v1/cad/designs/{id}", cad_design_get)
    r.add_post("/v1/cad/designs/{id}/revisions", cad_revise)
    r.add_get("/v1/cad/designs/{id}/revisions/{rev}", cad_revision_get)
    r.add_get("/v1/cad/designs/{id}/revisions/{rev}/export", cad_export)
    r.add_get("/v1/cad/designs/{id}/revisions/{rev}/colours", cad_logo_colours)
    r.add_post("/v1/cad/designs/{id}/revisions/{rev}/print-time", cad_revision_time)
    r.add_post("/v1/cad/designs/{id}/assets", cad_asset)
    r.add_get("/v1/cad/jobs/{id}", cad_job)
    r.add_get("/v1/filament", filament_overview)
    r.add_post("/v1/filament/reels", filament_reel_create)
    r.add_get("/v1/filament/reels/{id}", filament_reel_get)
    r.add_delete("/v1/filament/reels/{id}", filament_reel_retire)
    r.add_post("/v1/filament/reels/{id}/weigh", filament_reel_weigh)
    r.add_post("/v1/filament/reels/{id}/answer", filament_reel_answer)
    r.add_post("/v1/filament/unattributed", filament_unattributed)
    r.add_get("/v1/printers/{id}/filament", filament_printer)
    r.add_get("/v1/printers/{id}/filament/fit", filament_fit)
    r.add_get("/v1/printers/{id}/filament/spoolman", filament_spoolman)
    r.add_post("/v1/printers/{id}/filament/spoolman/{spool}/import", filament_spoolman_import)
    r.add_put("/v1/printers/{id}/filament/{slot}", filament_assign)
    r.add_delete("/v1/printers/{id}/filament/{slot}", filament_unassign)
    r.add_post("/v1/printers/{id}/filament/{slot}/adopt", filament_adopt)
    r.add_put("/v1/printers/{id}/filament/{slot}/fullness", filament_fullness)
    r.add_get("/v1/queue", queue_list)
    r.add_post("/v1/queue", queue_add)
    r.add_get("/v1/queue/candidates", queue_candidates)
    r.add_put("/v1/queue/order", queue_reorder)
    r.add_patch("/v1/queue/{id}", queue_edit)
    r.add_post("/v1/queues", queues_create)
    r.add_put("/v1/queues/order", queues_order)
    r.add_patch("/v1/queues/{id}", queues_edit)
    r.add_delete("/v1/queues/{id}", queues_delete)
    r.add_delete("/v1/queue/{id}", queue_remove)
    r.add_post("/v1/queue/{id}/start", queue_start)
    r.add_get("/v1/queue/{id}/tools", queue_tools)
    r.add_post("/v1/queue/{id}/load", queue_load)
    r.add_get("/v1/queue/{id}/transfer", queue_transfer)
    r.add_get("/v1/lists", lists_get)
    r.add_post("/v1/lists", lists_create)
    r.add_put("/v1/lists/order", lists_order)
    r.add_patch("/v1/lists/{id}", lists_rename)
    r.add_delete("/v1/lists/{id}", lists_delete)
    r.add_post("/v1/lists/{id}/items", lists_add_item)
    r.add_put("/v1/lists/{id}/items/order", lists_order_items)
    r.add_patch("/v1/lists/{id}/items/{item}", lists_move_item)
    r.add_delete("/v1/lists/{id}/items/{item}", lists_remove_item)
    r.add_get("/v1/lists/{id}/items/{item}/picture", lists_item_picture)
    r.add_get("/v1/library", library_list)
    r.add_post("/v1/library/models", library_add)
    r.add_get("/v1/sites", sites_list)
    r.add_get("/v1/sites/recent", sites_recent)
    r.add_get("/v1/sites/client-fetch/next", sites_client_fetch_next)
    r.add_post("/v1/sites/client-fetch/{id}", sites_client_fetch_answer)
    r.add_get("/v1/sites/{site}/browse", sites_browse)
    r.add_get("/v1/sites/{site}/models", sites_models)
    r.add_get("/v1/sites/{site}/models/{id}", sites_model)
    r.add_get("/v1/sites/{site}/models/{id}/comments", sites_comments)
    r.add_get("/v1/sites/{site}/models/{id}/fits", sites_fits)
    r.add_post("/v1/sites/{site}/models/{id}/measure", sites_measure)
    r.add_post("/v1/sites/{site}/models/{id}/add", sites_add)
    r.add_get("/v1/sites/{site}/designers/{id}", sites_designer)
    r.add_get("/v1/sites/{site}/mine/{which}", sites_mine)
    r.add_post("/v1/sites/{site}/normalise", sites_normalise)
    r.add_post("/v1/preview/3mf", preview_3mf)
    r.add_post("/v1/preview/model", preview_model)
    r.add_post("/v1/preview/toolpaths", preview_toolpaths)
    r.add_get("/v1/folder", folder_info)
    r.add_post("/v1/folder/open", folder_open)
    r.add_post("/v1/folder/choose", folder_choose)
    r.add_post("/v1/folder/forget", folder_forget)
    r.add_get("/v1/folder/choices", folder_choices)
    r.add_get("/v1/folder/recents", folder_recents)
    r.add_get("/v1/folder/files", folder_files)
    r.add_get("/v1/files/thumbnail", file_thumbnail)
    r.add_get("/v1/files/gcode", gcode_open_route)
    r.add_get("/v1/files/gcode/check", gcode_check_route)
    r.add_post("/v1/folder/save", folder_save)
    r.add_post("/v1/folder/save-as", folder_save_as)
    r.add_post("/v1/folder/rename", folder_rename)
    r.add_post("/v1/folder/delete", folder_delete)
    r.add_get("/v1/files/places", files_places)
    r.add_get("/v1/files/list", files_list)
    r.add_get("/v1/files/content", files_content)
    r.add_delete("/v1/library/models/{id}", library_delete)
    r.add_patch("/v1/library/models/{id}", library_rename)
    r.add_get("/v1/meshy/key", meshy_key_get)
    r.add_put("/v1/meshy/key", meshy_key_put)
    r.add_delete("/v1/meshy/key", meshy_key_delete)
    r.add_post("/v1/meshy/generate", meshy_generate)
    r.add_get("/v1/meshy/jobs", meshy_jobs)
    r.add_get("/v1/meshy/jobs/{id}", meshy_job)
    r.add_get("/v1/health", health)
    r.add_post("/v1/pair", pair_exchange)
    r.add_post("/v1/relay/pairing", relay_pairing)
    r.add_post("/v1/relay/pairing-code", relay_pairing_code)
    r.add_get("/v1/lan/identity", lan_identity)
    r.add_post("/v1/lan/credential", lan_credential)
    r.add_post("/v1/release", release_hub)
    app.on_cleanup.append(_sites_close)
    app.on_startup.append(_chat_resume_on_start)
    app.on_startup.append(_notice_pictures_on_start)
    app.on_startup.append(_queue_backfill_on_start)
    app.on_cleanup.append(_queue_backfill_close)
    app.on_cleanup.append(_chat_close_on_stop)
    return app
