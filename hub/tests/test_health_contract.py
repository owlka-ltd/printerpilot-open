"""`/v1/health` must name every subsystem, so a MERGE cannot silently drop one.

WHY THIS EXISTS. Three engines (ledger, LLM, slicer) were built in parallel and
each added a key to the same `/v1/health` dict literal and a field to the same
`Context`. Every pair of them therefore conflicted in exactly those two places,
and a hand-resolved dict literal is the easiest thing in the world to drop a key
from. Nothing would have caught it: each engine's own tests assert their own key,
so losing the OTHER engine's key leaves a fully green suite and a health endpoint
that quietly stops reporting a subsystem.

Reported during the review of the first two merge resolutions: "a ledger test doesn't catch a
dropped `llm` health key, add a health-keys assertion there."

This is the cheap structural answer: one test that knows the whole contract, so
the next three-way merge fails loudly instead of silently.
"""
import time

import pytest
from aiohttp.test_utils import TestClient, TestServer

from printerpilot_hub.audit import AuditLog
from printerpilot_hub.auth import TokenStore
from printerpilot_hub.camera import CameraHub
from printerpilot_hub.credentials import MemoryStore
from printerpilot_hub.executor import Executor
from printerpilot_hub.manager import Manager
from printerpilot_hub.recorder import RecordingStore
from printerpilot_hub.server import Context, build_app

from fakes import ManagedFake

# Every subsystem that must report itself. ADD TO THIS LIST when a new one lands;
# that is the point of the test, and the one line of maintenance it costs.
REQUIRED_TOP_LEVEL = {"version", "uptime_s", "drivers", "recorder", "kill_switch", "ledger", "llm", "adapt", "cad",
                      "queue", "asks", "crashes"}


@pytest.fixture
async def client(isolated_dirs):
    creds = MemoryStore()
    rec = RecordingStore(min_free_bytes=1)
    mgr = Manager(creds, store=rec, driver_factory=lambda fam: ManagedFake)
    ctx = Context(manager=mgr, executor=Executor(mgr.get_driver, AuditLog()),
                  cameras=CameraHub(mgr.driver_for_camera), store=rec,
                  tokens=TokenStore(), started=time.time())
    token = ctx.tokens.create("test")
    c = TestClient(TestServer(build_app(ctx)))
    await c.start_server()
    c.h = {"Authorization": f"Bearer {token}"}
    yield c
    await ctx.cameras.close()
    await c.close()
    rec.close()


async def test_health_names_every_subsystem(client):
    """MUTATION: drop any key from the `/v1/health` dict literal.

    A merge that resolves that literal by hand and loses one key makes a
    subsystem invisible with no other symptom.
    """
    r = await client.get("/v1/health", headers=client.h)
    assert r.status == 200
    body = await r.json()
    missing = REQUIRED_TOP_LEVEL - set(body)
    assert not missing, f"/v1/health lost: {sorted(missing)} — a merge probably dropped it"


async def test_the_llm_block_keeps_its_shape(client):
    """The LLM block is the one that was most at risk: it was added last and
    sits inside the same literal, so it is the natural casualty of a bad merge."""
    body = await (await client.get("/v1/health", headers=client.h)).json()
    assert set(body["llm"]) >= {"default", "providers_configured"}, body["llm"]
    assert body["llm"]["providers_configured"] == 0, "a fresh hub has no provider configured"
    assert body["llm"]["default"] is None


async def test_the_ledger_block_keeps_its_shape(client):
    body = await (await client.get("/v1/health", headers=client.h)).json()
    assert isinstance(body["ledger"], dict), body["ledger"]
    assert "writable" in body["ledger"], body["ledger"]


# THE WHOLE ROUTE TABLE, method and path. Deliberately exhaustive: the first
# version of this test listed six routes it happened to think of, and the review
# of the three-engine merge showed it did NOT catch deleting
# `/v1/slicer/presets` or `/v1/llm/providers/{id}`. A guard that covers a
# fraction of the surface reads as protection and is not, which is the exact
# failure mode this file was written to prevent — so it now asserts the table.
#
# ADD A LINE when you add a route. That is the maintenance cost, and it is the
# point: a route appearing or vanishing should be a deliberate edit here.
EXPECTED_ROUTES = {
    ("GET", "/v1/printers"), ("POST", "/v1/printers"),
    # the ONE shared printer order, so the phone and the Mac agree (manager.reorder)
    ("GET", "/v1/printers/order"), ("PUT", "/v1/printers/order"),
    ("GET", "/v1/printers/{id}"), ("PATCH", "/v1/printers/{id}"), ("DELETE", "/v1/printers/{id}"),
    ("GET", "/v1/printers/{id}/stream"), ("GET", "/v1/printers/{id}/job/thumbnail"),
    ("POST", "/v1/printers/{id}/commands"),
    # "Plate cleared": bookkeeping only, sends nothing to the printer (plate.py)
    ("POST", "/v1/printers/{id}/plate_cleared"),
    ("GET", "/v1/printers/{id}/recordings"), ("GET", "/v1/printers/{id}/prints"),
    ("GET", "/v1/printers/{id}/analytics"),
    # The tuning advisor: "why is this print slow, and what can I actually change right now?". READ-ONLY --
    # it reads the printer's cached status, its motion settings and one byte range of the file still to print,
    # and returns a diagnosis with the eliminations attached. It sends nothing to the printer; acting on a
    # suggestion is a separate POST to /commands through the usual mid-print safety profiles.
    # WHO MAY CALL IT: the paired app only, like every other /v1 route (`auth_mw`). Not public.
    ("GET", "/v1/printers/{id}/why-slow"),
    ("GET", "/v1/printers/{id}/objects"), ("GET", "/v1/printers/{id}/files"),
    # The bed's measured flatness. Declared deliberately: it is a read, it needs the same token as
    # everything else, and a printer with no probe answers with the hub's usual refusal rather than
    # an empty mesh -- "not measured" and "flat" are opposite claims.
    ("GET", "/v1/printers/{id}/bed-mesh"),
    # The printer page's panels (docs/HUB-API-EXTENSIONS.md section 7). All read-only.
    ("GET", "/v1/printers/{id}/bed-mesh/profiles"), ("GET", "/v1/printers/{id}/console"),
    ("GET", "/v1/printers/{id}/commands/catalog"), ("GET", "/v1/printers/{id}/temps/history"),
    ("GET", "/v1/printers/{id}/system"), ("GET", "/v1/printers/{id}/endstops"),
    # The build plate's size, for drawing a model on it at true scale. A read; unknown is an answer
    # (`known: false`), never a default.
    ("GET", "/v1/printers/{id}/bed"),
    ("GET", "/v1/printers/{id}/files/metadata"), ("GET", "/v1/printers/{id}/files/thumbnail"),
    # Which colours a file needs and which head should print each, BEFORE it is started. Read-only:
    # it reads the file's metadata and the printer's live state and sends the printer nothing.
    ("GET", "/v1/printers/{id}/files/tools"),
    ("GET", "/v1/printers/{id}/trays"),         # H3C tray list for filament sync (HUB-API-EXTENSIONS 8b)
    ("GET", "/v1/printers/{id}/jobs"), ("DELETE", "/v1/printers/{id}/alerts"),
    # Undo a card's Dismiss / It's fine (the bell's Undo): shows it again only if the printer still reports it.
    ("POST", "/v1/printers/{id}/alerts/{alert}/restore"),
    # "Try the controls again": forget a Bambu's learned refusal of unsigned commands. Sends nothing.
    ("POST", "/v1/printers/{id}/controls/retry"),
    # Every print's own files (print_files.py): which G-code printed and which model it came from, kept by the hub.
    # The GET may queue a read-only copy from the printer; the POST queues the one-off backfill. Neither sends the
    # printer anything but a file-list GET and file GETs.
    ("GET", "/v1/print-files"), ("POST", "/v1/print-files/backfill"),
    # "Print on a different printer" for a past print: the model to re-slice and every other printer. Read-only.
    ("GET", "/v1/print-elsewhere"),
    # "Find the original": candidates for the customer to choose (local search, and MakerWorld/Printables politely); a
    # pick links it. The settings a G-code was sliced with, read from the file. None of them sends a printer anything.
    ("POST", "/v1/print-files/find-original"), ("POST", "/v1/print-files/link"), ("GET", "/v1/files/gcode/settings"),
    # The cover picture of a Find-the-original result, fetched by the hub from an address IT handed out, and kept.
    ("GET", "/v1/print-files/online-picture/{id}"), ("GET", "/v1/print-files/plate"),
    ("PUT", "/v1/notification-prefs"), ("POST", "/register-device"),
    # The AI failure check's per-printer Off/On: read the stored prefs, set ONE printer. Neither touches a printer.
    ("GET", "/v1/notification-prefs"), ("PUT", "/v1/notification-prefs/ai-check/{printer_id}"),
    # The phone hands over the push token for ONE Live Activity, so the lock-screen tile can be
    # updated with the app closed. A different token from the device token above, and not
    # interchangeable with it.
    ("POST", "/v1/live-activity-token"),
    # The phone hands over ActivityKit's PUSH-TO-START token, so the hub can start the card itself.
    ("POST", "/v1/live-activity-start-token"),
    # The lock-screen card's broadcast channel : the app asks for it and confirms its card.
    ("POST", "/v1/live-activity-channel"),
    ("POST", "/v1/live-activity-channel-card"),
    ("GET", "/v1/discover"), ("GET", "/v1/catalogue"),
    ("GET", "/v1/recordings/{job_id}/index"), ("GET", "/v1/recordings/{job_id}/frame/{at}"),
    ("GET", "/v1/recordings/{job_id}/thumb/{at}"),
    ("GET", "/v1/cameras/{camera_id}/live"), ("GET", "/v1/cameras/{camera_id}/snapshot"),
    ("GET", "/v1/cameras/{camera_id}/saved"),      # the last picture kept, with when it was taken; never wakes a camera
    # the print ledger
    ("GET", "/v1/ledger/attempts"), ("GET", "/v1/ledger/attempts/{id}"),
    ("GET", "/v1/ledger/attempts/{id}/bed-mesh"), ("GET", "/v1/ledger/attempts/{id}/settings"),
    ("POST", "/v1/ledger/attempts/{id}/usable"), ("GET", "/v1/ledger/metrics"),
    # the LLM seam
    ("GET", "/v1/llm/providers"), ("PUT", "/v1/llm/providers/{id}"),
    ("DELETE", "/v1/llm/providers/{id}"), ("POST", "/v1/llm/probe/{id}"),
    # which Claude sign-in is in use, and signing in / switching from the phone
    ("GET", "/v1/llm/claude/accounts"), ("POST", "/v1/llm/claude/login/start"),
    ("POST", "/v1/llm/claude/login/complete"), ("POST", "/v1/llm/claude/use"),
    # the slicer
    ("GET", "/v1/slicer/schema"), ("GET", "/v1/slicer/presets"), ("GET", "/v1/slicer/preset"),
    ("POST", "/v1/slicer/slice"),
    ("GET", "/v1/slicer/calibrations"), ("POST", "/v1/slicer/calibrations/{test}"),
    ("GET", "/v1/slicer/jobs/{id}"), ("GET", "/v1/slicer/jobs/{id}/plan"),
    # The redesign (docs/HUB-API-CONTRACT.md): the one answer for both apps, the open model page kept
    # per model, and Send again on a chat job card (the same request, never a second job).
    ("GET", "/v1/overview"), ("GET", "/v1/model-page"), ("PUT", "/v1/model-page"), ("DELETE", "/v1/model-page"),
    ("POST", "/v1/chat/threads/{id}/owlka-jobs/{job}/resend"), ("POST", "/v1/slicer/jobs/{id}/cancel"),
    ("GET", "/v1/slicer/version"),
    # The OrcaSlicer preview's comparison (orca_preview.py, flag off by default): two slices on the hub, no printer.
    ("POST", "/v1/slicer/compare"), ("GET", "/v1/slicer/compare/{id}"),
    # Colour mixing (slicer/mixing.py): colour arithmetic and a tool-change estimate, no Orca run, no printer.
    ("POST", "/v1/slicer/mix/suggest"), ("POST", "/v1/slicer/mix/estimate"),
    ("GET", "/v1/slicer/my-presets"), ("POST", "/v1/slicer/my-presets"),
    ("PUT", "/v1/slicer/my-presets/{id}"), ("DELETE", "/v1/slicer/my-presets/{id}"),   # #245, saved presets
    ("POST", "/v1/slicer/my-presets/from-spool"),                                      # a preset from a Spoolman spool
    ("POST", "/v1/slicer/my-presets/from-profile"),                                    # import a found Orca filament profile
    ("GET", "/v1/slicer/filament-profiles/search"),                                    # filament profile finder
    ("POST", "/v1/slicer/objects"),                                                    # #253, per-object settings
    # adapt (docs/SPEC-ADAPT-FLOW.md)
    ("POST", "/v1/adapt/inspect"), ("POST", "/v1/adapt/apply"), ("GET", "/v1/adapt/jobs/{id}"),
    ("POST", "/v1/adapt/jobs/{id}/slice"), ("POST", "/v1/adapt/copies"), ("POST", "/v1/adapt/fits"),
    ("POST", "/v1/adapt/size-table"), ("POST", "/v1/adapt/size-estimate"),
    ("POST", "/v1/fuse/inspect"), ("POST", "/v1/fuse/apply"),
    # CAD (docs/HUB-API-CONTRACT.md, "Design (CAD)")
    ("GET", "/v1/cad/vocabulary"),
    ("GET", "/v1/cad/shapes"),
    ("GET", "/v1/cad/shapes/thumbnails"),
    ("POST", "/v1/cad/preview"),
    # the shape library (docs/HUB-API-CONTRACT.md, "Shapes"): the catalogue, its thumbnails and
    # the live preview the parameter screen draws while you drag a slider.
    ("GET", "/v1/cad/shapes"), ("GET", "/v1/cad/shapes/thumbnails"), ("POST", "/v1/cad/preview"),
    # the design engine's own state (docs/KERNEL-PACK.md): is it set up on this Mac
    ("GET", "/v1/cad/kernel"),
    ("GET", "/v1/cad/designs"), ("POST", "/v1/cad/designs"), ("GET", "/v1/cad/designs/{id}"),
    ("POST", "/v1/cad/designs/{id}/revisions"), ("GET", "/v1/cad/designs/{id}/revisions/{rev}"),
    ("GET", "/v1/cad/designs/{id}/revisions/{rev}/export"),
    # a multicolour logo's colour -> head list (docs/HUB-API-CONTRACT.md, "A multicolour logo"): read only, no printer is sent anything
    ("GET", "/v1/cad/designs/{id}/revisions/{rev}/colours"),
    ("POST", "/v1/cad/designs/{id}/revisions/{rev}/print-time"), ("POST", "/v1/cad/designs/{id}/assets"),
    ("GET", "/v1/cad/jobs/{id}"),
    # cutting into / adding onto a mesh the customer already has (docs/HUB-API-CONTRACT.md, "Design (CAD)")
    ("POST", "/v1/cad/mesh"),
    # reading, stretching and cutting a hole in a multi-part model (a painted 3MF), same sandbox and Library as /v1/cad/mesh
    ("POST", "/v1/cad/model/inspect"), ("POST", "/v1/cad/model/edit"),
    ("POST", "/v1/cad/model/measure"), ("POST", "/v1/cad/model/from-step"),
    # solving a constrained sketch (docs/HUB-API-CONTRACT.md, "Sketches"): numpy in the hub, no kernel
    ("POST", "/v1/cad/sketch/solve"),
    # ask for anything (docs/HUB-API-CONTRACT.md, "Ask"): the AI proposes typed choices, the hub checks them
    ("GET", "/v1/ask"), ("POST", "/v1/ask/design"), ("POST", "/v1/ask/design/{id}/discard"),
    ("POST", "/v1/ask/slice"), ("POST", "/v1/ask/why"),
    ("POST", "/v1/ask/ai-search"), ("POST", "/v1/ask/ai-search/similar"), ("POST", "/v1/ask/ai-search/stream"), ("POST", "/v1/ask/ai-search/run"), ("GET", "/v1/ask/ai-search/history"), ("GET", "/v1/ask/ai-search/history/{id}"), ("DELETE", "/v1/ask/ai-search/history/{id}"), ("POST", "/v1/cad/designs/{id}/revert"),
    # DECLARED DELIBERATELY, which is what this test asks for. The front door of "describe it and let the AI
    # build it" is no longer one design but three-to-five measured-different ones, so the customer chooses
    # rather than accepts: `options` generates the set, `choose` keeps one and makes it the design, `discard`
    # throws the whole set away. All three carry the Bearer token like every other /v1/ask route, and none of
    # them reaches a printer -- the geometry is built and checked on the Mac. `options` is the SLOWEST call in
    # the product (293.6s measured worst), which is why the phone's limit for it is 600s.
    ("POST", "/v1/ask/design/options"), ("POST", "/v1/ask/design/options/{id}/choose"),
    ("POST", "/v1/ask/design/options/{id}/discard"),
    # the picture of each offered design BEFORE one is chosen: the STL that was checked, read-only
    ("GET", "/v1/ask/design/options/{id}/{n}/model"),
    # FULL CLAUDE (printerpilot_hub/chat/). A conversation with
    # tools rather than a question with a fixed menu: the printer's live state, its own config and macros, the
    # G-code it is printing now, the print history and the customer's files are all within reach, and the
    # assistant can ask a question BACK when the request is ambiguous.
    #
    # WHO MAY CALL THEM: the paired phone, with the same Bearer token as every other /v1 route (auth_mw).
    # Nothing here is public and nothing is a new approval surface.
    #
    # WHAT REACHES A PRINTER: only `turns`, and only through `ctx.executor` -- the same object
    # POST /v1/printers/{id}/commands uses, with no confirm token, so the model cannot approve its own card.
    # A command needing confirmation comes back as a PROPOSAL the customer answers on the command route they
    # already have. `FIRMWARE_RESTART`, `RESTART`, `M112`, cancelling and starting a print are refused by
    # chat/printer_tools.FORBIDDEN_* before the executor is reached at all.
    #
    # `turns` answers 202 with a job id and the phone polls `jobs/{id}` (HUB-API-EXTENSIONS section 3c): a turn
    # is a loop of model calls with printer reads between them and cannot be a held HTTP request.
    ("GET", "/v1/chat/threads"), ("POST", "/v1/chat/threads"),
    ("GET", "/v1/chat/threads/{id}"), ("DELETE", "/v1/chat/threads/{id}"),
    ("PATCH", "/v1/chat/threads/{id}"),                  # his own name for a tab
    ("POST", "/v1/chat/threads/{id}/stop"), ("GET", "/v1/chat/quiet"),
    ("POST", "/v1/chat/threads/{id}/turns"), ("GET", "/v1/chat/jobs/{id}"),
    ("POST", "/v1/chat/threads/{id}/notes"),          # devd only (loopback + its token): chat/dev_tools.py
    # The redesign (docs/HUB-API-CONTRACT.md): the verdict and action cards, the model page kept per
    # model (choices only; it slices and starts nothing), and Send again on a chat job card (the same request, never a second).
    ("GET", "/v1/overview"),
    ("GET", "/v1/model-page"), ("PUT", "/v1/model-page"), ("DELETE", "/v1/model-page"),
    ("POST", "/v1/chat/threads/{id}/owlka-jobs/{job}/resend"),
    ("GET", "/v1/chat/threads/{id}/attachments/{aid}"),  # a picture in the conversation, in relay-sized pieces
    ("GET", "/v1/chat/memory"), ("DELETE", "/v1/chat/memory"), ("DELETE", "/v1/chat/memory/{id}"),
    ("POST", "/v1/chat/threads/{id}/attachments"), ("POST", "/v1/chat/threads/{id}/attachments/{aid}/chunks"),
    ("POST", "/v1/chat/threads/{id}/attachments/{aid}/complete"),
    # filament reels: what is left on a reel (docs/HUB-API-CONTRACT.md, "Filament")
    ("GET", "/v1/filament"), ("POST", "/v1/filament/reels"), ("GET", "/v1/filament/reels/{id}"),
    ("DELETE", "/v1/filament/reels/{id}"), ("POST", "/v1/filament/reels/{id}/weigh"),
    ("POST", "/v1/filament/reels/{id}/answer"), ("POST", "/v1/filament/unattributed"),
    ("GET", "/v1/printers/{id}/filament"), ("GET", "/v1/printers/{id}/filament/fit"),
    ("PUT", "/v1/printers/{id}/filament/{slot}"), ("DELETE", "/v1/printers/{id}/filament/{slot}"),
    ("POST", "/v1/printers/{id}/filament/{slot}/adopt"),
    ("PUT", "/v1/printers/{id}/filament/{slot}/fullness"),     # "How full is this reel?" (FULLNESS-SPEC)
    # Spoolman: read it so an existing spool need not be retyped. NO write route exists, deliberately -- Moonraker
    # already reports usage to Spoolman itself, so writing too would deduct every print twice (see filament.py).
    ("GET", "/v1/printers/{id}/filament/spoolman"),
    ("POST", "/v1/printers/{id}/filament/spoolman/{spool}/import"),
    # a printer's own config and macros (READ-ONLY, all GET) and a maker's open-source firmware, downloaded only when the
    # customer allows it (docs/HUB-API-CONTRACT.md). The only POST here fetches one named file from GitHub; it never writes to a printer.
    ("GET", "/v1/printers/{id}/config"), ("GET", "/v1/printers/{id}/config/file"), ("GET", "/v1/printers/{id}/config/macros"),
    ("GET", "/v1/printers/{id}/source"), ("GET", "/v1/printers/{id}/source/file"), ("POST", "/v1/printers/{id}/source/fetch"),
    # the print queue (docs/HUB-API-CONTRACT.md, "Queue")
    ("GET", "/v1/queue"), ("POST", "/v1/queue"), ("GET", "/v1/queue/candidates"), ("PUT", "/v1/queue/order"),
    ("DELETE", "/v1/queue/{id}"), ("POST", "/v1/queue/{id}/start"), ("GET", "/v1/queue/{id}/transfer"),
    ("GET", "/v1/queue/{id}/tools"),            # trays to confirm before a multi-tool Bambu start (8b)
    ("POST", "/v1/queue/{id}/load"),            # put a queued job's file on its printer now (ready means loaded)
    # Named queues and lists (docs/HUB-API-CONTRACT.md "Named queues" and "Lists").
    ("PATCH", "/v1/queue/{id}"), ("POST", "/v1/queues"), ("PUT", "/v1/queues/order"), ("PATCH", "/v1/queues/{id}"),
    ("DELETE", "/v1/queues/{id}"), ("GET", "/v1/lists"), ("POST", "/v1/lists"), ("PUT", "/v1/lists/order"),
    ("PATCH", "/v1/lists/{id}"), ("DELETE", "/v1/lists/{id}"), ("POST", "/v1/lists/{id}/items"),
    ("PUT", "/v1/lists/{id}/items/order"), ("PATCH", "/v1/lists/{id}/items/{item}"),
    ("DELETE", "/v1/lists/{id}/items/{item}"), ("GET", "/v1/lists/{id}/items/{item}/picture"),
    ("GET", "/v1/library"), ("POST", "/v1/library/models"),
    # MakerWorld + Printables natively (docs/HUB-API-CONTRACT.md, "Model sites, native")
    ("GET", "/v1/sites"), ("GET", "/v1/sites/recent"), ("GET", "/v1/sites/{site}/browse"),
    ("GET", "/v1/sites/{site}/models"), ("GET", "/v1/sites/{site}/models/{id}"),
    ("GET", "/v1/sites/{site}/models/{id}/comments"), ("GET", "/v1/sites/{site}/models/{id}/fits"), ("POST", "/v1/sites/{site}/models/{id}/add"),
    ("POST", "/v1/sites/{site}/models/{id}/measure"),
    ("GET", "/v1/sites/{site}/designers/{id}"), ("GET", "/v1/sites/{site}/mine/{which}"),
    ("POST", "/v1/sites/{site}/normalise"),
    ("GET", "/v1/sites/client-fetch/next"),
    ("POST", "/v1/sites/client-fetch/{id}"),
    ("POST", "/v1/preview/3mf"), ("POST", "/v1/preview/model"),
    # the sliced G-code as toolpaths, a window of layers at a time (read-only; see slicer/toolpaths.py)
    ("POST", "/v1/preview/toolpaths"),
    # browsing the Mac's own folders (docs/HUB-API-CONTRACT.md, "Files"); confined by filebrowse.FileBrowser
    ("GET", "/v1/files/places"), ("GET", "/v1/files/list"), ("GET", "/v1/files/content"),
    # the picture a slicer embedded in a model file, for the icon every screen showing a file draws
    # (thumbnails.py). Any model file the browser can reach, not only one in the PrinterPilot folder.
    ("GET", "/v1/files/thumbnail"),
    # "A picture of what this print made" (print_picture.py): the slicer's picture, else the printer's copy, else the
    # last camera frame, else a sentence saying why not. Read-only; every print row carries its address.
    ("GET", "/v1/prints/{print_id}/picture"), ("GET", "/v1/prints/{print_id}/timelapse"),
    # The picture a notification carried (wave 3, notice_pictures.py): frozen when it was sent, camera or model, never a
    # G-code preview. Read-only; the phone's notification extension fetches it by the push's notice_id.
    ("GET", "/v1/notices/{notice_id}/picture"),
    ("GET", "/v1/prints/{print_id}/timelapse/video"), ("GET", "/v1/prints/{print_id}/timelapse/part"), ("GET", "/v1/prints/{print_id}/facts"), ("GET", "/v1/printers/{id}/job/picture"),
    ("GET", "/v1/queue/{id}/picture"), ("GET", "/v1/queue/candidates/{adapt_job}/picture"),
    ("GET", "/v1/files/gcode"),
    ("GET", "/v1/files/gcode/check"),
    ("DELETE", "/v1/library/models/{id}"), ("PATCH", "/v1/library/models/{id}"),
    # "how was this print?" and why it came out that way (docs/HUB-API-CONTRACT.md). The customer's own verdict on a
    # print, their photos of it, and the diagnosis. Nothing here reaches a printer except two READ-ONLY driver calls
    # (read_config_file, macros) made while assembling the evidence.
    ("GET", "/v1/prints/asks"), ("POST", "/v1/prints/asks/dismiss-older"), ("GET", "/v1/prints/ratings"), ("GET", "/v1/prints/{key}/ask"),
    ("POST", "/v1/prints/{key}/answer"), ("POST", "/v1/prints/{key}/photos"),
    ("POST", "/v1/prints/{key}/diagnose"),
    # the customer's PrinterPilot folder, and the move / copy / leave question (docs/HUB-API-CONTRACT.md, "The
    # PrinterPilot folder"); folder.py. All JSON, so all of them work over the relay.
    ("GET", "/v1/folder"), ("POST", "/v1/folder/open"), ("POST", "/v1/folder/choose"), ("POST", "/v1/folder/forget"),
    ("GET", "/v1/folder/choices"), ("GET", "/v1/folder/recents"),
    # making a model with Meshy on the customer's OWN subscription (docs/HUB-API-CONTRACT.md, "Meshy"); the key is write-only
    ("GET", "/v1/meshy/key"), ("PUT", "/v1/meshy/key"), ("DELETE", "/v1/meshy/key"),
    ("POST", "/v1/meshy/generate"), ("GET", "/v1/meshy/jobs"), ("GET", "/v1/meshy/jobs/{id}"),
    # crash, hang and abnormal-exit reports from the phone (crashes.py). POST is what the app sends on launch;
    # the two GETs are how a report gets read without asking the customer to do anything.
    ("POST", "/v1/crashes"), ("GET", "/v1/crashes"), ("GET", "/v1/crashes/{id}"),
    # The folder ITSELF, and saving into it. `recents` answers "what did you open through PrinterPilot" and had ONE entry
    # while 24 of the user's models sat in the folder; `/files` lists the folder, so it cannot under-report it. The two
    # POSTs are the only routes that write a model file in the customer's folder: `save` replaces a named file with one
    # atomic rename, `save-as` can never replace anything (folder.py, safe_files.py).
    ("GET", "/v1/folder/files"), ("POST", "/v1/folder/save"), ("POST", "/v1/folder/save-as"),
    # Renaming and deleting one file in the folder. Added when the Make screen's Library listing collapsed
    # into the folder listing: swipe-to-delete and long-press rename were the Library's and nothing else
    # offered them. Deliberately POSTs, not DELETE/PATCH on a path in the URL -- see the handlers.
    ("POST", "/v1/folder/rename"), ("POST", "/v1/folder/delete"),
    ("GET", "/v1/health"),
    # sign in with an account (the ONLY route with no Bearer token; see server.PUBLIC_PATHS)
    ("POST", "/v1/pair"),
    # relay pairing: the payload an already-connected phone asks for (Bearer token; see server.relay_pairing)
    ("POST", "/v1/relay/pairing"), ("POST", "/v1/relay/pairing-code"),
    # a phone paired through the relay finds the Mac on the Wi-Fi: identity is PUBLIC (a signature over the phone's
    # nonce, see server.PUBLIC_PATHS), the credential is relay-peer only (see server.lan_credential)
    ("GET", "/v1/lan/identity"), ("POST", "/v1/lan/credential"),
    # the owner hands the hub back (needs the Bearer token of the owning ACCOUNT; see server.release_hub)
    ("POST", "/v1/release"),
}


def _registered(app):
    out = set()
    for r in app.router.routes():
        path = getattr(r.resource, "canonical", None)
        if path is not None and r.method != "HEAD":   # aiohttp adds HEAD alongside GET
            out.add((r.method, path))
    return out


async def test_every_route_is_registered(client):
    """MUTATION: delete any single `r.add_*` line.

    Each engine appends its routes to one list, so the same hand-resolution that
    can drop a health key can drop a whole route. A 404 on a route nobody has
    called yet is exactly the kind of thing a customer finds first.
    """
    missing = EXPECTED_ROUTES - _registered(client.server.app)
    assert not missing, f"not registered: {sorted(missing)} — a merge probably dropped them"


async def test_no_route_appears_that_this_contract_does_not_know_about(client):
    """The other direction, and it is not pedantry.

    A route added without a line here is a surface nobody decided to expose: it
    is reachable, it is authenticated by whatever its handler happens to do, and
    no test in this file would notice it disappearing again later.
    """
    extra = _registered(client.server.app) - EXPECTED_ROUTES
    assert not extra, f"undeclared routes: {sorted(extra)} — add them to EXPECTED_ROUTES deliberately"


async def test_health_still_needs_the_token(client):
    """Not a merge hazard, but this test file would be a bad place to learn that
    the health endpoint had quietly become public."""
    assert (await client.get("/v1/health")).status == 401
