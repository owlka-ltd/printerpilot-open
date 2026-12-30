#!/usr/bin/env python3
"""THE MADE-UP WORKSHOP: the REAL PrinterPilot hub on a throwaway data directory, with invented printers that are FAKES on 127.0.0.1, so
the iPhone app (and later the Mac app) can be tested end to end without any real printer.

    tools/madeup_workshop.py [--out DIR]          start it; prints "WORKSHOP READY ..." and stays up until killed
    tools/madeup_workshop.py --reset [--out DIR]  tell a running workshop to reseed (same as SIGHUP / POST /__reset)

PP_PORT_OFFSET (default 100) moves every port: the hub is 127.0.0.1:18095+offset (18195 by default), beside the live hub
on 8095. Writes $OUT/hub_address and $OUT/hub_token for the UI tests (launch args `--uitesting --seed-live-hub
--reset-ui-state`, env PP_SEED_HUB_ADDRESS / PP_SEED_HUB_TOKEN). Every command a fake printer receives is in
$OUT/commands.jsonl. What is in it, and what is faked: tools/workshop/README.md.

NOTHING HERE TALKS TO A REAL PRINTER, THE LAN, A CLOUD OR A MODEL: every process installs `workshop/netguard.py` (loopback
only), and hub/tests/test_madeup_workshop.py proves the hub's process tree opened no other socket.
"""
from __future__ import annotations

import argparse
import asyncio
import datetime
import json
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HUB_PYTHON_DEFAULT = Path.home() / "code" / "PrinterPilot" / "hub" / ".venv" / "bin" / "python"   # as the live LaunchAgent
#: What `POST /__stage/<printer>/<what>` can stage.
STAGES = {"offline"}
DEFAULT_OUT = Path(os.environ.get("PP_WORKSHOP_OUT") or "/tmp/pp-workshop")
REAL_HOME = Path.home()


def _hub_python() -> str:
    env = os.environ.get("PP_WORKSHOP_PYTHON")
    if env:
        return env
    return str(HUB_PYTHON_DEFAULT) if HUB_PYTHON_DEFAULT.exists() else sys.executable


# THE DESIGN AND MESH KERNEL (build123d, manifold3d, trimesh) lives in its OWN environment, never the hub's
# (hub/requirements-cad.txt). The live hub reaches it through PRINTERPILOT_CAD_PYTHON in its LaunchAgent. The workshop strips every
# PRINTERPILOT_ variable and gives the hub a throwaway HOME and data dir, so without this the hub fell back to its own
# interpreter and every mesh "Make it" (mac.models.edit) and lettering was refused as "not set up". The kernel's children run
# in the hub's sandbox with no network, so handing it over adds no way out of loopback.
DEV_CAD_PYTHON = Path.home() / ".local" / "share" / "printerpilot" / "cad-venv" / "bin" / "python"


def _cad_python() -> str | None:
    """PP_WORKSHOP_CAD_PYTHON if set ("" = run the workshop with no kernel, to see the "not set up" refusal), else the
    developer kernel when this Mac has one, else None (the hub then says, in plain words, that the design tools are not set up)."""
    env = os.environ.get("PP_WORKSHOP_CAD_PYTHON")
    if env is not None:
        return env or None
    return str(DEV_CAD_PYTHON) if DEV_CAD_PYTHON.is_file() and os.access(DEV_CAD_PYTHON, os.X_OK) else None


def _ensure_interpreter() -> None:
    """The fakes need the hub's libraries (aiohttp, Pillow, cryptography). Re-run under the hub's interpreter if not here."""
    try:
        import aiohttp  # noqa: F401
        import cryptography  # noqa: F401
        import PIL  # noqa: F401
    except ImportError:
        py = _hub_python()
        if os.path.realpath(py) == os.path.realpath(sys.executable):
            raise
        os.execv(py, [py, __file__, *sys.argv[1:]])


class Workshop:
    def __init__(self, out: Path):
        from workshop import world
        self.out = out.resolve()
        self.world = world
        self.offset = world.OFFSET
        self.hub_port = world.HUB_PORT
        self.control_port = world.BASE + 41
        self.hub: subprocess.Popen | None = None
        self.fakes: dict[str, object] = {}
        self.bambu = None
        self.runners: list = []
        self.closers: list = []
        self.resetting = asyncio.Lock()
        self.scenario = ""               # an opt-in scene for the current seed (workshop/scenarios.py), "" for none
        self.relay = None
        self.owlka = None
        self.hub_down = False      # stopped on purpose (`POST /__hub/down`): the watch below must not end the workshop

    # ------------------------------------------------------------------------------------------- environment
    def hub_env(self) -> dict[str, str]:
        h = self.out / "hub"
        bambu = next(p for p in self.world.printers() if p["id"] == "bambu-a1")
        redirect = {"8883": bambu["mqtt_port"], "990": bambu["ftps_port"], "6000": bambu["camera_port"]}
        extra: dict[str, str] = {}
        if self.world.H3C_ON:
            h3c = self.world.h3c_printer()
            redirect.update({f"{h3c['host']}:8883": h3c["mqtt_port"], f"{h3c['host']}:990": h3c["ftps_port"],
                             f"{h3c['host']}:6000": h3c["camera_port"]})
            # Bambu Studio's version, profiles and colour recipes are READ from the real install (the hub's HOME is the
            # workshop's, so its default path would not find it). Running it is refused by hub_runner.py.
            app = os.environ.get("PP_WORKSHOP_BAMBU_STUDIO_APP") or str(REAL_HOME / "Applications" / "BambuStudio-2.09.app")
            extra["PRINTERPILOT_BAMBU_STUDIO_APP"] = app
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("PRINTERPILOT_", "CLAUDE_", "ANTHROPIC_", "OPENAI_", "OWLKA_"))}
        env.update({
            "PP_WORKSHOP_SCENARIO": self.scenario,
            "HOME": str(h / "home"), "PYTHONUNBUFFERED": "1", "PYTHONDONTWRITEBYTECODE": "1",
            "PRINTERPILOT_DATA_DIR": str(h / "data"), "PRINTERPILOT_CONFIG_DIR": str(h / "config"),
            "PRINTERPILOT_CLAUDE_DIR": str(h / "claude"), "PRINTERPILOT_FOLDER_DIR": str(h / "folder"),
            "PRINTERPILOT_TRASH_DIR": str(h / "trash"),
            "PRINTERPILOT_NO_BONJOUR": "1", "PRINTERPILOT_NO_AI_AUTOSETUP": "1", "PRINTERPILOT_NO_HMS_LOOKUP": "1",
            "PRINTERPILOT_NO_STAY_AWAKE": "1", "PRINTERPILOT_NO_FIREWALL_CHECK": "1",
            "PRINTERPILOT_DAEMON_URL": "http://127.0.0.1:9/printer-status",
            "PRINTERPILOT_DAEMON_FILE": str(h / "no-daemon-status.json"),
            "PRINTERPILOT_RECORDINGS_CAP_GB": os.environ.get("PP_WORKSHOP_RECORDINGS_CAP_GB", "1"), "PRINTERPILOT_MIN_FREE_GB": "0.5",
            # The kept-print floor too (print_files.py, 20 GB for real): the workshop's files are KB, and the real floor made
            # the sweep depend on how full the Mac running it is (under 20 GB free, nothing was kept).
            "PRINTERPILOT_PRINT_FILES_MIN_FREE_GB": "0.5",
            # The stand-in for Owlka's card server (`workshop/fake_owlka.py`), so a chat's hand-over to Owlka moves through
            # its stages as the fake reports. Loopback, its own token: the real Owlka is never reached.
            "OWLKA_ASK_URL": f"http://127.0.0.1:{self.world.BASE + 43}", "OWLKA_ASK_TOKEN": "made-up-owlka-token",
            # The stand-in relay on loopback (`workshop/fake_relay.py`), so a pairing code works with no internet. The
            # hub must count as the owner's hub to connect to a relay at all; its identity is in the workshop's
            # in-memory credential store (`hub_runner.py`), never the Keychain.
            "PRINTERPILOT_RELAY_URL": f"http://127.0.0.1:{self.world.RELAY_PORT}", "PRINTERPILOT_RELAY_OWNER": "1",
            "PP_PORT_OFFSET": str(self.offset), "PP_WORKSHOP_OUT": str(self.out),
            "PP_WORKSHOP_HUB_PORT": str(self.hub_port),
            "PP_WORKSHOP_BLOCK_LOG": str(self.out / "blocked_network.jsonl"),
            "PP_WORKSHOP_LLM_LOG": str(self.out / "llm_calls.jsonl"),
            "PP_WORKSHOP_SITES_LOG": str(self.out / "site_searches.tsv"),
            "PP_WORKSHOP_PORT_REDIRECT": json.dumps(redirect),
        })
        cad = _cad_python()
        if cad:
            env["PRINTERPILOT_CAD_PYTHON"] = cad
        env.update(extra)
        return env

    def _fresh_dirs(self) -> None:
        for d in ("hub", "printers", "tls"):
            shutil.rmtree(self.out / d, ignore_errors=True)
        for d in ("hub/home", "hub/data", "hub/config", "hub/claude", "hub/folder", "hub/trash", "printers"):
            (self.out / d).mkdir(parents=True, exist_ok=True)
        for f in ("commands.jsonl", "llm_calls.jsonl", "site_searches.tsv", "spawned.jsonl", "emails_not_sent.jsonl",
                  "owlka_calls.jsonl", "fake_claude.jsonl", "hub_address", "ready"):
            (self.out / f).unlink(missing_ok=True)
        (self.out / "blocked_network.jsonl").touch()

    def seed(self) -> None:
        env = self.hub_env()
        r = subprocess.run([_hub_python(), str(ROOT / "tools" / "workshop" / "seed.py")], cwd=ROOT / "hub", env=env,
                           capture_output=True, text=True, timeout=300)
        (self.out / "seed.log").write_text(r.stdout + r.stderr)
        if r.returncode != 0:
            raise SystemExit(f"seeding the made-up workshop failed:\n{r.stdout}{r.stderr}")

    # ------------------------------------------------------------------------------------------- fakes
    async def start_fakes(self) -> None:
        from aiohttp import web
        from workshop import art, fake_bambu
        from workshop.fake_moonraker import CommandLog, FakeKlipper
        log = CommandLog(self.out / "commands.jsonl")
        meta = json.loads((self.out / "printer_meta.json").read_text())
        for spec in self.world.printers() + self.world.spare_printers():
            if spec["family"] == "moonraker" and spec["kind"] in ("sv08", "u1"):
                spec["_meta"] = meta.get(spec["id"], {})
                fk = FakeKlipper(spec, self.out / "printers" / spec["id"] / "gcodes", log, art.camera_still)
                self.fakes[spec["id"]] = fk
                runner = web.AppRunner(fk.app(), access_log=None)
                await runner.setup()
                await web.TCPSite(runner, "127.0.0.1", spec["port"]).start()
                self.runners.append(runner)
            elif spec["family"] == "bambu":
                st, closers = await fake_bambu.start(spec, self.out, log, art.camera_still)
                if spec["id"] == "bambu-a1":
                    self.bambu = st          # the control endpoints (`/__bambu/...`) act on the A1
                self.closers += closers
        from workshop.fake_relay import FakeRelay
        self.relay = FakeRelay()
        await self.relay.start(self.world.RELAY_PORT)
        self.runners.append(self.relay.runner)
        (self.out / "relay_address").write_text(f"127.0.0.1:{self.world.RELAY_PORT}\n")
        from workshop.fake_owlka import FakeOwlka
        self.owlka = FakeOwlka(self.out / "owlka_calls.jsonl")
        await self._serve(self.owlka.app(), self.world.BASE + 43)
        await self._serve(self._sites_app(), self.world.BASE + 40)
        await self._serve(self._control_app(), self.control_port)
        asyncio.get_running_loop().create_task(self._tick())

    async def _serve(self, app, port: int) -> None:
        from aiohttp import web
        runner = web.AppRunner(app, access_log=None)
        await runner.setup()
        await web.TCPSite(runner, "127.0.0.1", port).start()
        self.runners.append(runner)

    def _sites_app(self):
        from aiohttp import web
        from workshop import fake_sites

        async def img(req):
            data = fake_sites.catalogue_picture(req.match_info["src"], req.match_info["sid"].split(".")[0])
            return web.Response(body=data, content_type="image/png") if data else web.Response(status=404)

        async def page(req):
            return web.Response(text=f"<html><body><h1>Made-up model {req.match_info['sid']}</h1>"
                                     "<p>An invented model page for the PrinterPilot workshop.</p></body></html>",
                                content_type="text/html")
        a = web.Application()
        a.router.add_get("/img/{src}/{sid}", img)
        a.router.add_get("/model/{src}/{sid}", page)
        from workshop import made_up_sites
        made_up_sites.web_routes(a)          # the in-app browser's made-up site pages (/web/<site>/...)
        return a

    def _control_app(self):
        from aiohttp import web

        async def reset(req):
            # `?scenario=<kind>:<printer id>` reseeds with an opt-in scene (workshop/scenarios.py); none by default.
            from workshop import scenarios
            try:
                scenarios.parse(req.query.get("scenario"))
            except ValueError as e:
                return web.json_response({"ok": False, "error": str(e)}, status=400)
            await self.reset(req.query.get("scenario") or "")
            return web.json_response({"ok": True, "hub": self.address(), "scenario": self.scenario})

        async def state(req):
            fk = self.fakes.get(req.match_info["pid"])
            if fk is not None:
                return web.json_response(fk.status)
            if self.bambu is not None and req.match_info["pid"] == self.bambu.spec["id"]:
                return web.json_response(self.bambu.snapshot())
            return web.json_response({"error": "no such printer"}, status=404)
        async def stage(req):
            # A Klipper fake stops answering (every connection cut), as a printer that lost power does; DELETE brings it
            # back. Undone by the next reset.
            what, pid = req.match_info["what"], req.match_info["pid"]
            if what not in STAGES:
                return web.json_response({"error": f"unknown stage {what}; known: {sorted(STAGES)}"}, status=400)
            fk = self.fakes.get(pid)
            if fk is None:
                return web.json_response({"error": f"{pid} is not a Klipper fake"}, status=404)
            fk.stage_offline(req.method != "DELETE")
            return web.json_response({"ok": True})

        async def hub_signal(req):
            # The hub falls SILENT (frozen, its sockets still open, as a hub on a sleeping Mac) and comes back: what the
            # app shows while it cannot hear the hub. Reset always thaws it.
            sig = {"freeze": signal.SIGSTOP, "thaw": signal.SIGCONT}.get(req.path.rsplit("/", 1)[-1])
            if sig is None or not self.hub or self.hub.poll() is not None:
                return web.json_response({"error": "freeze or thaw, with the hub running"}, status=400)
            os.killpg(self.hub.pid, sig)
            return web.json_response({"ok": True})

        async def relay_mute(req):
            # The hub stops answering this computer, as a hub that has removed it does (see fake_relay.py).
            body = await req.json() if req.can_read_body else {}
            self.relay.muted = bool(body.get("on", True))
            return web.json_response({"muted": self.relay.muted, "hub_keys": len(self.relay.hub_keys)})

        async def hub_down(req):
            # THE HUB UNREACHABLE, as when its Mac is asleep or PrinterPilot has quit: the process is stopped and its port
            # refuses. Its data stays; `/__hub/up` starts the same hub again on the same folder.
            # Under the same lock as reset and crash recovery, so no two of them start or stop a hub at once.
            async with self.resetting:
                self.hub_down = True
                await asyncio.to_thread(self.stop_hub)
            return web.json_response({"down": True})

        async def hub_up(req):
            async with self.resetting:
                if self.hub is None or self.hub.poll() is not None:
                    self.start_hub()
                states = await self.wait_ready()
                self.hub_down = False
            return web.json_response({"up": True, "states": states})

        async def owlka_task(req):
            # What Owlka reports about a task the chat handed to it: {"task", "state": "open"|..., "report": {...}}.
            body = await req.json()
            t = self.owlka.set_task(str(body.get("task") or ""), body.get("state"), body.get("report"))
            return web.json_response(t)

        async def camera(req):
            # The second camera of an opt-in scene (workshop/scenarios.py) dies ({"second": "off"}) or comes back ("on").
            fk = self.fakes.get(req.match_info["pid"])
            if fk is None:
                return web.json_response({"error": "no such printer"}, status=404)
            body = await req.json() if req.can_read_body else {}
            fk.second_camera_on = body.get("second", "on") != "off"
            return web.json_response({"second": "on" if fk.second_camera_on else "off"})

        async def bambu_refuse_unsigned(req):
            # The Bambu refuses every command that a Bambu app did not sign ({"on": true}), as its firmware does outside
            # developer mode (err_code 84033543), until {"on": false}. Only the PRINTER changes; the hub learns it itself.
            body = await req.json() if req.can_read_body else {}
            if self.bambu is None:
                return web.json_response({"error": "no Bambu printer"}, status=404)
            self.bambu.refuse_unsigned = bool(body.get("on", True))
            return web.json_response({"refuse_unsigned": self.bambu.refuse_unsigned})

        async def runout(req):
            # The filament runs out on a printing Klipper fake: its sensor goes empty and it pauses, as a real run-out.
            fk = self.fakes.get(req.match_info["pid"])
            if fk is None:
                return web.json_response({"error": "no such printer"}, status=404)
            return web.json_response({"ran_out": fk.run_out()})

        async def refill(req):
            # Filament is loaded again on a Klipper fake whose run-out left its sensor empty.
            fk = self.fakes.get(req.match_info["pid"])
            if fk is None:
                return web.json_response({"error": "no such printer"}, status=404)
            fk.refill()
            return web.json_response({"refilled": True})

        async def bambu_printing(req):
            # Someone starts a print on the Bambu's own screen (RUNNING the dragon egg): only the PRINTER changes.
            if self.bambu is None:
                return web.json_response({"error": "no Bambu printer"}, status=404)
            self.bambu.start_on_screen()
            return web.json_response({"printing": True})

        async def bambu_failed(req):
            # The Bambu's print fails with an error code ({"code": n}): only the PRINTER changes.
            if self.bambu is None:
                return web.json_response({"error": "no Bambu printer"}, status=404)
            body = await req.json() if req.can_read_body else {}
            self.bambu.fail_with_error(int(body.get("code") or 83918935))
            return web.json_response({"failed": True})

        async def shutdown(req):
            # Klipper on a Klipper fake shuts down by itself ({"message": ...}), as an MCU fault does mid-print. Only the
            # PRINTER changes; the hub sees it on its next read, as with a real one.
            fk = self.fakes.get(req.match_info["pid"])
            if fk is None:
                return web.json_response({"error": "no such printer"}, status=404)
            body = await req.json() if req.can_read_body else {}
            was = fk.shut_down(str(body.get("message") or "MCU 'mcu' shutdown: Timer too close"))
            return web.json_response({"was": was})

        async def deaf(req):
            # A Klipper fake takes every line and does nothing with it ({"on": true}), as a printer with a hung macro does,
            # until {"on": false}. The lines are still written to commands.jsonl.
            fk = self.fakes.get(req.match_info["pid"])
            if fk is None:
                return web.json_response({"error": "no such printer"}, status=404)
            body = await req.json() if req.can_read_body else {}
            fk.deaf = bool(body.get("on", True))
            return web.json_response({"deaf": fk.deaf})

        async def owlka_tasks(req):
            # Every task the stand-in Owlka holds (the ones a chat handed over included), so a sweep can find the id.
            return web.json_response({"tasks": self.owlka.tasks})

        a = web.Application()
        a.router.add_post("/__deaf/{pid}", deaf)
        a.router.add_post("/__shutdown/{pid}", shutdown)
        a.router.add_post("/__bambu/printing", bambu_printing)
        a.router.add_post("/__bambu/failed", bambu_failed)
        a.router.add_post("/__runout/{pid}", runout)
        a.router.add_post("/__refill/{pid}", refill)
        a.router.add_post("/__bambu/refuse-unsigned", bambu_refuse_unsigned)
        a.router.add_post("/__camera/{pid}", camera)
        a.router.add_post("/__hub/down", hub_down)
        a.router.add_post("/__hub/up", hub_up)
        a.router.add_post("/__owlka/task", owlka_task)
        a.router.add_get("/__owlka/tasks", owlka_tasks)
        a.router.add_post("/__relay/mute", relay_mute)
        a.router.add_post("/__hub/freeze", hub_signal)
        a.router.add_post("/__hub/thaw", hub_signal)
        a.router.add_post("/__stage/{pid}/{what}", stage)
        a.router.add_delete("/__stage/{pid}/{what}", stage)
        a.router.add_post("/__reset", reset)
        a.router.add_get("/__state/{pid}", state)
        a.router.add_get("/__ready", lambda r: web.json_response({"ready": (self.out / "ready").exists()}))
        return a

    async def _tick(self) -> None:
        while True:
            for fk in self.fakes.values():
                fk.tick()
            await asyncio.sleep(1.0)

    # ------------------------------------------------------------------------------------------- the hub
    def address(self) -> str:
        return f"127.0.0.1:{self.hub_port}"

    def start_hub(self) -> None:
        # NEVER ORPHAN A HUB. Starting a hub while `self.hub` is still running used to overwrite the only handle to the
        # running one: it kept the port, every hub started after it died of "port in use", readiness was answered by the
        # orphan from a data folder each reset had wiped, and two and a half hours of the iPhone sweep ran against it until
        # its database broke. So: stop ours first, then free the port of any leftover hub for this same out dir.
        if self.hub is not None and self.hub.poll() is None:
            self.stop_hub()
        from workshop import reclaim
        try:
            reclaim.reclaim_port(self.hub_port, str(self.out))
        except SystemExit as e:                    # held by something that is not ours: say so, never start beside it
            raise RuntimeError(str(e)) from None
        # hub.log is APPENDED to, never truncated: a crashed hub's traceback must survive the restart that follows it.
        logf = (self.out / "hub.log").open("ab")
        self.hub = subprocess.Popen([_hub_python(), str(ROOT / "tools" / "workshop" / "hub_runner.py")],
                                    cwd=ROOT / "hub", env=self.hub_env(), stdout=logf, stderr=subprocess.STDOUT,
                                    start_new_session=True)
        logf.write(f"\n=== hub start {datetime.datetime.now().isoformat(timespec='seconds')} pid {self.hub.pid} ===\n"
                   .encode())
        logf.flush()
        logf.close()
        (self.out / "hub.pid").write_text(str(self.hub.pid))

    def save_crash(self, code) -> Path | None:
        """The hub exited on its own: keep the last ~200 lines of hub.log in hub-crashes/<time>.log."""
        try:
            lines = (self.out / "hub.log").read_bytes().decode(errors="replace").splitlines()[-200:]
            d = self.out / "hub-crashes"
            d.mkdir(exist_ok=True)
            f = d / f"{datetime.datetime.now().strftime('%Y%m%dT%H%M%S')}.log"
            f.write_text(f"# the workshop hub exited ({code})\n" + "\n".join(lines) + "\n")
            return f
        except OSError:
            return None

    async def recover_hub(self, code) -> None:
        """An unexpected hub exit: save its tail, start a fresh hub on the same data. The control server stays up throughout."""
        async with self.resetting:
            if self.hub is None or self.hub.poll() is None:
                return
            saved = self.save_crash(code)
            print(f"the workshop hub exited ({code}); traceback kept in {saved}; restarting it", file=sys.stderr, flush=True)
            self.stop_hub()
            (self.out / "ready").unlink(missing_ok=True)
            try:
                await self.bring_up()
            except RuntimeError as e:
                print(f"the restarted hub did not come up: {e}", file=sys.stderr, flush=True)

    def stop_hub(self) -> None:
        """Stop the hub AND everything it started. A slicer the hub launched can sit in its own session/group (so a signal to
        the hub's group misses it) and hold GBs of memory, so the whole tree is collected with psutil BEFORE the hub is
        signalled (once it dies its children are re-parented and the link is gone), then SIGTERM all, wait ~5 s, SIGKILL
        what is left."""
        import psutil
        if self.hub is None:
            return
        procs: list = []
        try:
            root = psutil.Process(self.hub.pid)
            procs = [root, *root.children(recursive=True)]
        except psutil.NoSuchProcess:
            pass
        for p in procs:
            try:
                p.send_signal(signal.SIGCONT)      # a frozen hub (POST /__hub/freeze) cannot act on SIGTERM
                p.send_signal(signal.SIGTERM)
            except psutil.NoSuchProcess:
                pass
        _gone, alive = psutil.wait_procs(procs, timeout=5)
        for p in alive:
            try:
                p.kill()
            except psutil.NoSuchProcess:
                pass
        if alive:
            psutil.wait_procs(alive, timeout=5)
        if self.hub.poll() is None:
            try:
                os.killpg(self.hub.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        try:
            self.hub.wait(5)
        except subprocess.TimeoutExpired:
            pass
        self.hub = None

    def _ours_listening(self) -> bool:
        """The process listening on the hub port is the hub we started (or one of its children)."""
        import psutil
        from workshop import reclaim
        if self.hub is None:
            return False
        try:
            root = psutil.Process(self.hub.pid)
            ours = {root.pid, *(c.pid for c in root.children(recursive=True))}
        except psutil.NoSuchProcess:
            return False
        return any(pid in ours for pid in reclaim.listeners(self.hub_port))

    async def wait_ready(self, budget: float = 90.0) -> dict:
        import aiohttp
        token = (self.out / "hub_token").read_text().strip()
        from workshop import scenarios
        want = {p["id"] for p in (scenarios.calm(self.world.printers()) if scenarios.is_calm(self.scenario)
                                  else self.world.printers())}
        deadline = time.monotonic() + budget
        last: dict = {}
        async with aiohttp.ClientSession(headers={"Authorization": f"Bearer {token}"}) as s:
            while time.monotonic() < deadline:
                if self.hub is not None and self.hub.poll() is not None:
                    raise RuntimeError(f"the workshop hub exited ({self.hub.returncode}); see {self.out / 'hub.log'}")
                if not self._ours_listening():         # an answer from any OTHER process on the port is not our hub
                    await asyncio.sleep(0.5)
                    continue
                try:
                    async with s.get(f"http://{self.address()}/v1/printers", timeout=aiohttp.ClientTimeout(total=5)) as r:
                        if r.status == 200:
                            body = await r.json()
                            rows = body if isinstance(body, list) else body.get("printers", [])
                            last = {p["id"]: p.get("state") for p in rows}
                            connected = {k for k, v in last.items() if v and v != "offline" and k != "prusa-shed"}
                            if want <= set(last) and connected >= want - {"prusa-shed"}:
                                await self._clear_idle_plates(s)
                                return last
                except (aiohttp.ClientError, asyncio.TimeoutError, OSError):
                    pass
                await asyncio.sleep(0.5)
        return last

    async def _clear_idle_plates(self, session) -> None:
        """A printer seeded IDLE is a printer somebody has cleaned: its plate is clear. The hub keeps the plate state itself
        (`plate.py`) and a printer that reports "complete" (the Bambu A1 keeps its last job; the Voron reads a finished print)
        would otherwise start life as "done, take the part off" and the queue would wait for a tap nothing in this workshop
        ever makes. The same call the app's Plate cleared button makes; hub bookkeeping, nothing reaches a fake printer."""
        import aiohttp
        for p in self.world.printers():
            if p.get("state") != "idle":
                continue
            try:
                async with session.post(f"http://{self.address()}/v1/printers/{p['id']}/plate_cleared",
                                        timeout=aiohttp.ClientTimeout(total=5)) as r:
                    await r.read()
            except (aiohttp.ClientError, asyncio.TimeoutError, OSError):
                pass                      # a plate left "done" shows up as a sweep failure that names the printer

    async def bring_up(self) -> None:
        t0 = time.monotonic()
        self.start_hub()
        states = await self.wait_ready()
        (self.out / "hub_address").write_text(self.address() + "\n")
        (self.out / "printer_states.json").write_text(json.dumps(states, indent=1))
        (self.out / "ready").write_text(str(time.time()))
        print(f"WORKSHOP READY hub={self.address()} token_file={self.out / 'hub_token'} out={self.out} "
              f"states={json.dumps(states)} took={time.monotonic() - t0:.1f}s", flush=True)

    async def reset(self, scenario: str = "") -> None:
        async with self.resetting:
            if self.hub is not None and self.hub.poll() is not None:
                self.save_crash(self.hub.returncode)      # a dead hub: keep its tail, then the reset starts a fresh one
            self.scenario = scenario
            (self.out / "ready").unlink(missing_ok=True)
            self.stop_hub()
            for fk in self.fakes.values():
                for f in fk.files_dir.glob("*"):
                    if f.is_file():
                        f.unlink()
            self._fresh_dirs_keep_fakes()
            await asyncio.to_thread(self.seed)
            meta = json.loads((self.out / "printer_meta.json").read_text())
            if self.owlka is not None:
                self.owlka.reset()
            self.hub_down = False
            if self.relay is not None:
                self.relay.reset()
                await self.relay.drop_all()
            for pid, fk in self.fakes.items():
                fresh = next(p for p in self.world.printers() + self.world.spare_printers() if p["id"] == pid)
                fresh["_meta"] = meta.get(pid, {})
                from workshop import scenarios
                kind = scenarios.parse(self.scenario).get(pid)
                if kind:
                    fresh["scenario"] = kind
                if scenarios.is_calm(self.scenario):
                    fresh = next((p for p in scenarios.calm([fresh])), fresh)
                if kind == "blank-heads":
                    fresh = scenarios.blank_heads(fresh)
                fk.spec = fresh
                fk.reset()
            if self.bambu is not None:
                self.bambu.reset()
            await self.bring_up()

    def _fresh_dirs_keep_fakes(self) -> None:
        shutil.rmtree(self.out / "hub", ignore_errors=True)
        for d in ("hub/home", "hub/data", "hub/config", "hub/claude", "hub/folder", "hub/trash"):
            (self.out / d).mkdir(parents=True, exist_ok=True)
        for f in ("commands.jsonl", "llm_calls.jsonl", "site_searches.tsv", "spawned.jsonl", "emails_not_sent.jsonl",
                  "owlka_calls.jsonl", "fake_claude.jsonl"):
            (self.out / f).unlink(missing_ok=True)
        # The switches a test lays down to make a made-up site or Meshy misbehave. A test that fails stops where it is and
        # its own clean-up never runs (XCTest abandons the test, Swift `defer`s included), so a reset is what lifts them:
        # left behind, one failed test's MakerWorld outage failed the next three tests too (nightly).
        for f in ("site_fail", "meshy_off", "meshy_unreachable"):
            (self.out / f).unlink(missing_ok=True)

    async def close(self) -> None:
        self.stop_hub()
        for c in self.closers:
            try:
                c()
            except Exception:  # noqa: BLE001
                pass
        for r in self.runners:
            await r.cleanup()
        (self.out / "ready").unlink(missing_ok=True)
        (self.out / "workshop.pid").unlink(missing_ok=True)
        self.remove_secret_files()

    def remove_secret_files(self) -> None:
        """Delete what only matters while the workshop is up: the fake Bambu's self-signed TLS key, the made-up hub's
        own TLS key and its token store. The evidence a sweep reads afterwards (commands.jsonl, logs, screenshots) stays. Left behind, these
        in /tmp made the Mac mini's plaintext-secret health check cry wolf every day."""
        shutil.rmtree(self.out / "tls", ignore_errors=True)
        for f in ("tokens.json", "lan_certificate.pem"):
            (self.out / "hub" / "config" / f).unlink(missing_ok=True)


async def run(out: Path) -> int:
    from workshop import netguard
    out.mkdir(parents=True, exist_ok=True)
    os.chmod(out, 0o700)
    netguard.install(str(out / "blocked_network.jsonl"))
    w = Workshop(out)
    from workshop import reclaim
    # EVERYTHING a dead workshop for this same out dir left behind is killed, not only what holds our ports: a hub from a
    # cancelled CI run (its workshop SIGKILLed, the hub in its own session) lived on for days on ANOTHER port offset, and
    # the next run, which reuses the same out path under a fixed TMPDIR, found two hubs for its out dir. tools/run_sweep.sh
    # and run_mac_sweep.sh already do this before they start; a workshop started any other way did not.
    reclaim.kill_out(str(out))
    for port in (w.hub_port, w.control_port):      # a hub left by a dead workshop for this same out dir is killed
        reclaim.reclaim_port(port, str(out))
    w._fresh_dirs()
    (out / "workshop.pid").write_text(str(os.getpid()))
    await asyncio.to_thread(w.seed)
    await w.start_fakes()
    try:
        await w.bring_up()
    except RuntimeError as e:
        await w.close()
        raise SystemExit(str(e))
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    loop.add_signal_handler(signal.SIGHUP, lambda: loop.create_task(w.reset()))
    try:
        while not stop.is_set():
            try:
                await asyncio.wait_for(stop.wait(), timeout=2)
            except asyncio.TimeoutError:
                pass
            if w.hub is not None and w.hub.poll() is not None and not w.resetting.locked() and not w.hub_down:
                # Never take the control port down with the hub: save the traceback and start a fresh hub.
                await w.recover_hub(w.hub.returncode)
    finally:
        await w.close()
    return 0


def _read_ready(out: Path) -> str:
    """The ready file's text, or "" when it is not there. A reset DELETES it and writes it again, so `exists()` then `read_text()`
    can lose the file between the two calls (a FileNotFoundError that ended a reset the workshop was about to finish)."""
    try:
        return (out / "ready").read_text()
    except FileNotFoundError:
        return ""


def request_reset(out: Path, timeout: float = 180.0) -> int:
    pid_file = out / "workshop.pid"
    if not pid_file.exists():
        print(f"No workshop is running for {out} (no workshop.pid).", file=sys.stderr)
        return 2
    before = _read_ready(out)
    os.kill(int(pid_file.read_text()), signal.SIGHUP)
    deadline = time.time() + timeout
    while time.time() < deadline:
        now = _read_ready(out)
        if now and now != before:
            print(f"WORKSHOP RESET hub={(out / 'hub_address').read_text().strip()}")
            return 0
        time.sleep(0.5)
    print("The workshop did not come back from the reset in time.", file=sys.stderr)
    return 1


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--reset", action="store_true", help="tell the running workshop to reseed, wait until it is ready")
    a = ap.parse_args()
    if a.reset:
        return request_reset(a.out)
    _ensure_interpreter()
    sys.path.insert(0, str(ROOT / "tools"))
    sys.path.insert(0, str(ROOT / "hub"))
    return asyncio.run(run(a.out))


if __name__ == "__main__":
    raise SystemExit(main())
