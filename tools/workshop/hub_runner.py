"""Runs the REAL PrinterPilot hub (`printerpilot_hub.hub.serve`) for the made-up workshop, with every outward seam closed.

Started by `tools/madeup_workshop.py` as a child process with the hub's own interpreter, `cwd` = `hub/`, and
PRINTERPILOT_DATA_DIR / CONFIG_DIR / CLAUDE_DIR / FOLDER_DIR / TRASH_DIR pointing at a throwaway directory. Before the hub
is imported it:

  1. installs `netguard` (loopback-only sockets and lookups; Bambu's fixed ports redirected to the fake A1);
  2. swaps the Keychain for an in-memory store holding only the fake A1's access code (no `security` call, no item read
     or written in the login Keychain), for printers, the relay identity, AI keys and the push key alike;
  3. stubs the owner email (a subprocess), the discovery sweep (multicast + subnet scan) and the subprocess launcher for
     anything that could reach out (`claude`, `security`, `curl`, `ssh`, `osascript`, `open`, `launchctl`);
  4. hands every AI request the deterministic `WorkshopProvider`, every AI search the made-up sites, and Meshy's two calls
     the made-up Meshy (`fake_meshy.py`);
  5. puts the made-up `claude` (`fake_claude/claude`, no model) where the hub's own lookup looks first, with a stand-in
     safety-check program, so the full Claude chat engine, the hand-over to Owlka and the Claude sign-in run the hub's
     own code. That made-up `claude` is the ONLY `claude` the hub may start.

Nothing in `hub/printerpilot_hub` is modified: these are the same seams the hub's tests monkeypatch.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "hub"))

from workshop import netguard  # noqa: E402

netguard.install_from_env()

OUT = Path(os.environ["PP_WORKSHOP_OUT"])
DENY_EXEC = {"claude", "security", "curl", "wget", "ssh", "scp", "osascript", "open", "launchctl", "sendmail", "mail",
             "networksetup", "scutil", "dns-sd", "tailscale"}


def _spawn_log(argv, allowed: bool) -> None:
    with (OUT / "spawned.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps({"argv": [str(a) for a in argv][:12], "allowed": allowed}) + "\n")


FAKE_DIR = Path(__file__).resolve().parent / "fake_claude"
#: THE IPHONE SWEEP'S EXTRAS ARE OPT-IN (PP_WORKSHOP_FOR=iphone, set by tools/run_sweep.sh and tools/drive.sh). Without it the
#: workshop is the one the Mac sweep was written against (main's): the WorkshopProvider answers the chat, main's recorded site
#: pages answer MakerWorld and Printables, pushes are not delivered, and only seed.py's own jobs and queue exist. With it: the
#: full Claude chat engine on the made-up `claude`, the made-up site catalogue, pushes answered as delivered, the iPhone's
#: extra jobs/queue (seed_jobs.py), a ready-to-print file and its own Meshy. Both sweeps hold on one workshop (when the iPhone
#: extras turned eleven Mac scripts red).
IPHONE = os.environ.get("PP_WORKSHOP_FOR") == "iphone"
FAKE_CLAUDE = FAKE_DIR / "claude"
FAKE_GATE = FAKE_DIR / "printerpilot-gate"


def _is_fake_claude(arg) -> bool:
    try:
        return Path(os.path.realpath(str(arg))) == FAKE_CLAUDE
    except (OSError, ValueError):
        return False


def _refused(argv) -> bool:
    exe = Path(str(argv[0])).name if argv else ""
    if exe == "claude" and _is_fake_claude(argv[0]):
        return False                                 # the made-up claude, and only it
    if exe in DENY_EXEC:
        return True
    # NEVER A REAL BAMBU STUDIO RUN (the Mac mini crashed from parallel Bambu Studio slices). The opt-in H3C reads the
    # installed Bambu Studio's version, profiles and colour recipes (files only); a slice for it is refused here.
    from workshop import world
    if world.is_bambu_studio(argv):
        return True
    joined = " ".join(str(a) for a in argv[:6])
    return "notify" in joined or "send_email" in joined


def guard_subprocesses() -> None:
    import subprocess
    orig_init = subprocess.Popen.__init__

    def popen_init(self, args, *a, **kw):
        argv = [args] if isinstance(args, (str, bytes)) else list(args)
        if isinstance(args, str) and kw.get("shell"):
            argv = args.split()
        refused = _refused(argv)
        _spawn_log(argv, not refused)
        if refused:
            raise PermissionError(f"made-up workshop: running {argv[0]!r} is refused")
        return orig_init(self, args, *a, **kw)

    subprocess.Popen.__init__ = popen_init
    orig_exec = asyncio.create_subprocess_exec

    async def create_exec(program, *args, **kw):
        # Logged once, by Popen above: asyncio starts the program through subprocess.Popen, so logging here as well put
        # every run in spawned.jsonl twice (a sweep counting slices saw one press slice twice). A refusal never reaches
        # Popen, so it is logged here.
        argv = [program, *args]
        refused = _refused(argv)
        if refused:
            _spawn_log(argv, False)
            raise PermissionError(f"made-up workshop: running {program!r} is refused")
        return await orig_exec(program, *args, **kw)

    asyncio.create_subprocess_exec = create_exec
    orig_shell = asyncio.create_subprocess_shell

    async def create_shell(cmd, **kw):
        argv = str(cmd).split()
        refused = _refused(argv)
        _spawn_log(argv, not refused)
        if refused:
            raise PermissionError("made-up workshop: that shell command is refused")
        return await orig_shell(cmd, **kw)

    asyncio.create_subprocess_shell = create_shell


def patch_hub() -> None:
    from printerpilot_hub import credentials
    shared = credentials.MemoryStore()
    for pid, creds in json.loads((OUT / "creds.json").read_text()).items():
        shared.data[pid] = creds
    memory = lambda service=credentials.SERVICE: shared        # noqa: E731
    credentials.default_store = memory
    for name in ("get", "get_strict", "get_secret_strict", "set", "delete"):
        setattr(credentials.KeychainStore, name, lambda self, *a, _n=name, **k: getattr(shared, _n)(*a, **k))
    credentials.KeychainStore._read_raw_strict = lambda self, account: None

    from workshop import fake_meshy
    fake_meshy.install(shared)      # "make it from words" answers from a made-up Meshy, never meshy.ai

    from printerpilot_hub import relay_identity
    # ONE in-memory store for the relay identity, so the keys the hub connects to the stand-in relay with are the keys a
    # pairing code names (a fresh store per call would mint a new identity every time it is read).
    relay_store = credentials.MemoryStore()
    relay_identity._default_store = lambda: relay_store

    from printerpilot_hub import shutdown_incident

    async def no_email(title, body, **kw):
        with (OUT / "emails_not_sent.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps({"title": title, "body": body}) + "\n")
        return "not sent: made-up workshop"
    shutdown_incident.send_owner_email = no_email

    from printerpilot_hub import discovery

    # No multicast and no subnet scan. "The network" is the workshop: its spare printers (fakes that answer, never seeded)
    # and its own printers, each marked already paired by its exact address, as the real merge does by host.
    async def no_discovery(paired=None, budget=0.0):
        from workshop import world
        hosts = {p.get("host", "") for p in (paired or [])}
        found = []
        for p in world.spare_printers() + [q for q in world.printers() if q["id"] == "voron-bench"]:
            host = f"127.0.0.1:{p['port']}"
            found.append({"family": p["family"], "brand": p["brand"], "model": p["model"],
                          "shape": "corexy_enclosed", "host": host, "serial": None, "name_hint": p["hostname"],
                          "already_paired": host in hosts, "validated": True})
        return found
    discovery.discover = no_discovery

    from printerpilot_hub.llm import config as llm_config
    from printerpilot_hub.llm.providers.claude_cli import ClaudeCLIProvider
    from workshop.fake_llm import WorkshopProvider

    class WorkshopClaude(ClaudeCLIProvider):
        """The Claude Code route, so the chat takes the FULL engine (a tab session on the made-up `claude`). Every other
        AI request through it (AI search, descriptions, Test it) is still answered by the deterministic WorkshopProvider."""
        _canned = WorkshopProvider()

        async def complete(self, system, user, *, max_tokens=1024):
            return await self._canned.complete(system, user, max_tokens=max_tokens)

        async def complete_json(self, system, user, schema, *, max_tokens=2048):
            return await self._canned.complete_json(system, user, schema, max_tokens=max_tokens)

        async def describe_image(self, image, prompt, *, system="", max_tokens=1024):
            return await self._canned.describe_image(image, prompt, system=system, max_tokens=max_tokens)

    if not IPHONE:
        llm_config.LLMStore.provider = lambda self, pid: WorkshopProvider()
        llm_config.LLMStore.default_provider = lambda self: WorkshopProvider()
        llm_config.LLMStore.default_id = lambda self: "workshop"
    orig_provider = llm_config.LLMStore.provider
    step_chat = os.environ.get("PP_WORKSHOP_STEP_CHAT") == "1"

    def provider(self, pid):
        # The default FOLLOWS llm.json (so "Use <name> for PrinterPilot" takes effect; `default_id` is not pinned). Whatever
        # is chosen, what answers is made up: the seeded "workshop" helper and any Claude route are the made-up Claude
        # Code (so the chat runs the full engine), any other helper is the WorkshopProvider. PP_WORKSHOP_STEP_CHAT=1 keeps
        # "workshop" on the WorkshopProvider, i.e. the step-by-step chat.
        entry = self.entry(pid)
        if entry is None:
            return orig_provider(self, pid)                  # "That AI provider is not set up", as the real hub says
        if entry.get("kind") == "claude_cli" or (pid == "workshop" and not step_chat):
            return WorkshopClaude(provider_id=pid, base_url="", model=str(entry.get("model") or "opus")
                                  if entry.get("kind") == "claude_cli" else "opus", key=None,
                                  capabilities=WorkshopClaude._canned.capabilities)
        return WorkshopProvider()
    if IPHONE:
        llm_config.LLMStore.provider = provider

    from workshop import fake_model_sites
    fake_model_sites.install()      # the native site screens (/v1/sites/...) answer from recorded pages, never a site

    from printerpilot_hub import hub
    from workshop import fake_sites
    hub.send_owner_email = no_email
    from workshop import made_up_sites
    if IPHONE:
        made_up_sites.install()      # MakerWorld/Printables browse, models and model pages (over main's recorded pages)
    hub.default_store = memory
    orig_build = hub.build_context

    from printerpilot_hub.vendor_source import SourceStore

    async def made_up_github(url: str) -> bytes:
        # A maker's public firmware on GitHub, made up (the seam the hub's own `test_vendor_source.py` uses): a pinned
        # revision for any ref, and a short Python file for any path. Every URL asked for is written down.
        with (OUT / "vendor_fetches.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps({"url": url}) + "\n")
        if url.startswith("https://api.github.com/"):
            return json.dumps({"sha": "0123456789abcdef0123456789abcdef01234567"}).encode()
        path = url.split("/0123456789abcdef0123456789abcdef01234567/", 1)[-1]
        return (f"# {path}: a made-up copy of the maker's open-source firmware, for the PrinterPilot workshop.\n"
                "def handle_mode(self):\n    # the purifier alarm pauses the print\n    pass\n").encode()

    def build_context(creds=None):
        ctx = orig_build(shared)
        from workshop import seed_jobs
        if IPHONE:
            seed_jobs.install_adapt_job(ctx)
        ctx.live_sites_factory = fake_sites.factory
        ctx.vendor = SourceStore(OUT / "hub" / "vendor", fetch=made_up_github)
        if IPHONE:
            _seed_ready_file(ctx)
        return ctx
    hub.build_context = build_context

    # The Make tab's "Ready to print" card lists a finished (prepared) file nobody has queued yet, which only the hub's adapt
    # jobs hold, in memory. The workshop starts with ONE such job, made without slicing anything: its G-code is a made-up file
    # and its model the made-up Corkscrew tree 3MF. `_adapt` is wrapped so the real engine still takes over for any real use.
    from printerpilot_hub import server as hub_server
    orig_adapt = hub_server._adapt

    def _seed_ready_file(ctx) -> None:
        import time
        from printerpilot_hub import paths
        from printerpilot_hub.adapt.engine import AdaptResult, AdaptService, Job
        from workshop import world
        d = paths.data_dir() / "adapt" / "ready-seed"
        d.mkdir(parents=True, exist_ok=True)
        gcode = d / "Snowman_ornament_SV08Max.gcode"
        gcode.write_text(world.gcode_text(world.STOCKING, "Sovol SV08 MAX"))
        model = d / "Snowman_ornament.3mf"
        model.write_bytes(world.model_3mf("Snowman ornament", "tree", ["#2E7D32", "#FDD835"], (60, 60, 110)))
        # ADD TO the adapt service the context already has: `seed_jobs.install_adapt_job` registers the prepared file the queue's
        # Add sheet lists (madeupadapt01), and a fresh service here threw it away, so every queue test of that sheet found only
        # the Snowman. A service made here is the stub; an existing one already has its real engine factory.
        svc = ctx.adapt
        if svc is None:
            svc = AdaptService(lambda: None)
            svc._workshop_stub = True
        job = Job(id="ready-seed", created=time.time(), printer_id="sv08-max", state="done", stage="done")
        job.workdir = str(d)
        job.result = AdaptResult(ok=True, status="ready", printer_id="sv08-max", printer_name="SV08 Max",
                                 source_name="Snowman_ornament.3mf", headline="Ready for your SV08 Max.",
                                 adapted_path=str(model), gcode_path=str(gcode))
        svc.jobs[job.id] = job
        ctx.adapt = svc

    def adapt(request):
        ctx = request.app[hub_server.CTX]
        svc = ctx.adapt
        if getattr(svc, "_workshop_stub", False):
            from printerpilot_hub.adapt.engine import AdaptEngine
            slicer = hub_server._slicer(request)
            svc._factory = lambda: AdaptEngine(slicer, ledger=ctx.ledger, owned=lambda: list(ctx.manager.entries.values()))
            svc._workshop_stub = False
        return orig_adapt(request)
    hub_server._adapt = adapt

    # MESHY: the hub's own MeshyService, with Meshy's HTTP and the file download replaced (its constructor takes both), and a
    # made-up key that the app never sees or asks for. A prompt containing "fail" is a task Meshy fails; anything else goes
    # PENDING, IN_PROGRESS twice, then SUCCEEDED with a small real STL. `$OUT/meshy_off` makes the hub report no Meshy key
    # (the Meshy tile is then absent from Make), as a hub with no Meshy account does.
    from printerpilot_hub import meshy as hub_meshy

    class WorkshopKeys(hub_meshy.KeyStore):
        def get(self):
            return None if (OUT / "meshy_off").exists() else "madeup-meshy-key"

        def put(self, key):
            return None

        def clear(self):
            return True

    tasks: dict[str, dict] = {}

    async def meshy_http(method, url, headers, body, timeout):
        path = url.replace(hub_meshy.BASE, "")
        if path.endswith("/balance"):
            return 200, {"balance": 100}, {}
        if method == "POST" and path.endswith("/text-to-3d"):
            tid = f"madeup-task-{len(tasks) + 1}"
            tasks[tid] = {"prompt": str((body or {}).get("prompt") or ""), "polls": 0}
            return 200, {"result": tid}, {}
        if method == "GET" and "/text-to-3d/" in path:
            t = tasks.get(path.rsplit("/", 1)[-1])
            if t is None:
                return 404, {"message": "no such task"}, {}
            t["polls"] += 1
            n = t["polls"]
            if "fail" in t["prompt"].lower() and n >= 2:
                return 200, {"status": "FAILED", "task_error": {"message": "Made-up Meshy: this description cannot be made."}}, {}
            if n == 1:
                return 200, {"status": "PENDING", "progress": 0, "preceding_tasks": 0}, {}
            # "lose": a slow job (20 polls, about 50 s), so a test has time to lose touch with the hub and come back to it.
            slow = 20 if "lose" in t["prompt"].lower() else 4
            if n < slow:
                return 200, {"status": "IN_PROGRESS", "progress": min(95, 30 * n if slow == 4 else 5 * n)}, {}
            return 200, {"status": "SUCCEEDED", "progress": 100, "consumed_credits": 5,
                         "model_urls": {"stl": f"https://assets.meshy.ai/madeup/{path.rsplit('/', 1)[-1]}.stl"}}, {}
        return 404, {"message": "not made up"}, {}

    async def meshy_download(url, dest, max_bytes):
        from workshop import made_up_sites
        Path(dest).write_bytes(made_up_sites._cube_stl("meshy"))

    def meshy(request):
        ctx = request.app[hub_server.CTX]
        if ctx.meshy is None:
            def bed(pid):
                entry = ctx.manager.entries.get(pid) if pid else None
                return hub_server._cad(request).bed_for({**entry, "id": pid} if entry else None)
            ctx.meshy = hub_meshy.MeshyService(keys=WorkshopKeys(), library=ctx.library, http=meshy_http, download=meshy_download,
                                               bed_lookup=bed, poll_s=2.5)
        return ctx.meshy
    if IPHONE:
        hub_server._meshy = meshy

    # LOSING TOUCH, without stopping the hub: while the file `$OUT/meshy_unreachable` exists, the job route answers 503 for any job
    # whose prompt contains "lose" (as a Mac that cannot be reached would), and the job itself carries on. Delete the file and the
    # phone can ask again.
    orig_job = hub_server.meshy_job

    async def meshy_job(request):
        from aiohttp import web
        job = meshy(request).get(request.match_info["id"])
        if job is not None and "lose" in job.prompt.lower() and (OUT / "meshy_unreachable").exists():
            return web.json_response({"error": "made-up workshop: the hub is not answering about this job"}, status=503)
        return await orig_job(request)
    if IPHONE:
        hub_server.meshy_job = meshy_job


def stub_push() -> None:
    """Apple's push service is outside the workshop (netguard refuses it), so every push the hub sends is written to
    pushes_not_sent.jsonl and answered as ONE phone that accepted it. Without this the hub truthfully reported "Print
    notifications are not reaching your phone" on every printer, which is a broken home, not the made-up one."""
    from types import SimpleNamespace
    from printerpilot_hub import push

    def log(kind, **row):
        with (OUT / "pushes_not_sent.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps({"kind": kind, **{k: v for k, v in row.items() if isinstance(v, (str, int, float, bool, type(None), dict, list))}}) + "\n")

    async def send(self, *, event, title, body, data=None, collapse_id=None, interruption_level=None, category=None,
                   mutable_content=None):
        # The real send asks the picture hook (wave 3: `NoticePictures.freeze`) before it goes; so does this one, or no notice
        # ever had a picture here and the cards and bell rows that show one could not be tested.
        if mutable_content is None and self.decorate is not None:
            extra = await self._picture(event, data)
            if extra:
                data = {**(data or {}), **extra}
        log("alert", event=event, title=title, body=body, data=data, category=category)
        return [SimpleNamespace(ok=True, status=200, dropped=False, detail="", token="workshop-phone")]

    async def send_live_activity(self, *, activity_token, content_state, ending=False, stale_after_s=None,
                                 dismiss_after_s=None, alert=None):
        log("live_activity", ending=ending, content_state=content_state)
        return SimpleNamespace(ok=True, status=200, dropped=False, detail="", token=activity_token)
    push.PushSender.send = send
    push.PushSender.send_live_activity = send_live_activity


def install_fake_claude() -> None:
    """The made-up `claude` where the hub looks first (`$HOME/.local/bin`, HOME being the workshop's), two sign-in folders
    (this Mac's own, signed in; a second one, signed out, for the sign-in walk), the stand-in safety check, and
    developer mode (the owner's hub, as the user's: `hand_to_owlka` is offered to the chat)."""
    home = Path(os.environ["HOME"])
    bin_dir = home / ".local" / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    link = bin_dir / "claude"
    if not link.exists():
        link.symlink_to(FAKE_CLAUDE)
    std = home / ".claude"
    std.mkdir(parents=True, exist_ok=True)
    auth = std / ".fake_claude_auth.json"
    if not auth.exists():
        auth.write_text(json.dumps({"loggedIn": True, "email": "maker@example.invalid"}))
    second = home / ".config" / "claude"          # a Claude Code folder by its marker file (claude_cli.CONFIG_DIR_MARKERS)
    second.mkdir(parents=True, exist_ok=True)
    (second / ".claude.json").touch()
    os.environ["PRINTERPILOT_GATE_BIN"] = str(FAKE_GATE)

    from printerpilot_hub import paths
    dev = paths.config_dir() / "developer.json"
    if not dev.exists():
        dev.parent.mkdir(parents=True, exist_ok=True)
        dev.write_text(json.dumps({"developer_mode": True, "devd_url": "http://127.0.0.1:9"}))
    # The reference app's watch every 3 s instead of 15, so a stage change shows on the next poll or two.
    from claude_tab import owlka_cards
    owlka_cards.WATCH_EVERY_S = 3.0


def main() -> int:
    guard_subprocesses()
    if IPHONE:
        install_fake_claude()
    patch_hub()
    if IPHONE:
        stub_push()
    from printerpilot_hub.hub import serve
    import logging
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    port = int(os.environ["PP_WORKSHOP_HUB_PORT"])
    if os.environ.get("PP_WORKSHOP_TEST_ORPHAN"):
        # TEST ONLY (hub/tests/test_madeup_workshop.py): a child of the hub in its OWN session, as a slicer can be, so a
        # reset that only signals the hub's process group would leave it running. Its pid goes to $OUT/orphan.pid.
        import subprocess
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(3600)", "pp-workshop-test-orphan"],
                                 start_new_session=True)
        (OUT / "orphan.pid").write_text(str(child.pid))
    asyncio.run(serve("127.0.0.1", port))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
