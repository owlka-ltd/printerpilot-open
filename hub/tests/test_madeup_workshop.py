"""THE MADE-UP WORKSHOP (tools/madeup_workshop.py) works end to end AND NEVER LEAVES LOOPBACK.

Starts the real workshop (the real hub on a throwaway directory, fake printers on 127.0.0.1), then, through the hub's HTTP API
exactly as the iPhone app calls it:
  * every printer is in the state the workshop promises (printing, paused for run-out, ready, needs-you, offline, Bambu);
  * buttons change the fakes: pause -> paused, resume -> printing, filament load -> sensor sees filament, a start (after the
    hub reads the file for the 50 C bed floor) -> printing, a cancel (behind
    its card) -> cancelled, a bed temperature -> the target moves, a Bambu light -> off; each lands in commands.jsonl;
  * chat answers (the stand-in AI) and AI search finds made-up models, with no model and no site;
  * the chat runs the hub's FULL Claude engine on the made-up `claude` (tools/workshop/fake_claude): a hand-over to Owlka
    makes a job card that moves Sent -> Picked up -> Working -> Done as the stand-in Owlka reports, a plain question shows
    its tool steps, and the Claude sign-in walks start / code / finish / use;
  * every G-code the workshop wrote has a bed of 50 C or more (the hub's own bed_floor reader);
  * a reset brings the same workshop back;
and, sampled after each step, THE HUB'S WHOLE PROCESS TREE HAS NO SOCKET TO OR FROM ANYTHING BUT LOOPBACK, nothing was even
attempted (netguard's refusal log is empty), and every configured printer host is 127.0.0.1.

MUTATION: drop `netguard.install_from_env()` from hub_runner.py and point a printer at a LAN address -> the socket check
fails; drop the fake model -> the chat test fails with "No AI provider is set up".
"""
from __future__ import annotations

import ipaddress
import json
import os
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

psutil = pytest.importorskip("psutil")

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "tools" / "madeup_workshop.py"
pytestmark = pytest.mark.skipif(sys.platform != "darwin" and not SCRIPT.exists(), reason="workshop runs on the Mac")


def _free(port: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", port)) != 0


def _pick_offset() -> int:
    for k in range(20):
        off = 400 + 50 * ((os.getpid() + k) % 20)
        if all(_free(p) for p in (18095 + off, *range(18100 + off, 18144 + off))):
            return off
    pytest.skip("no free port range for the workshop")


class Workshop:
    def __init__(self, out: Path, offset: int, extra_env: dict | None = None):
        self.out, self.offset = out, offset
        self.extra_env = extra_env or {}
        self.proc: subprocess.Popen | None = None
        self.seen_conns: list[tuple[int, str, str, str]] = []

    def start(self) -> None:
        env = {**os.environ, "PP_PORT_OFFSET": str(self.offset), "PP_WORKSHOP_PYTHON": sys.executable, **self.extra_env}
        self.log = (self.out.parent / "workshop.out").open("wb")
        self.proc = subprocess.Popen([sys.executable, str(SCRIPT), "--out", str(self.out)], env=env, stdout=self.log,
                                     stderr=subprocess.STDOUT, start_new_session=True)
        self.wait_ready(None)

    def wait_ready(self, before: str | None, budget: float = 150) -> None:
        end = time.time() + budget
        while time.time() < end:
            assert self.proc.poll() is None, (self.out.parent / "workshop.out").read_text()[-3000:]
            try:  # a reset deletes and rewrites `ready`: exists() then read_text() lost the file in between (MBP)
                now = (self.out / "ready").read_text()
            except FileNotFoundError:
                now = ""
            if now and now != before:
                self.addr = (self.out / "hub_address").read_text().strip()
                self.token = (self.out / "hub_token").read_text().strip()
                return
            time.sleep(0.5)
        raise AssertionError("the workshop never became ready:\n" + (self.out.parent / "workshop.out").read_text()[-3000:])

    def stop(self) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.send_signal(signal.SIGTERM)
            try:
                self.proc.wait(40)
            except subprocess.TimeoutExpired:
                os.killpg(self.proc.pid, signal.SIGKILL)

    # ---- HTTP, as the app does it ----------------------------------------------------------------------
    def call(self, method: str, path: str, body=None, timeout=60):
        req = urllib.request.Request(f"http://{self.addr}{path}", method=method,
                                     data=None if body is None else json.dumps(body).encode(),
                                     headers={"Authorization": f"Bearer {self.token}", "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                raw = r.read()
                return r.status, (json.loads(raw) if raw[:1] in (b"{", b"[") else raw.decode(errors="replace"))
        except urllib.error.HTTPError as e:
            raw = e.read()
            return e.code, (json.loads(raw) if raw[:1] in (b"{", b"[") else raw.decode(errors="replace"))

    def command(self, pid: str, action: str, args=None, expect_state=None):
        if expect_state is None:            # the app always sends the state it is showing
            expect_state = {p["id"]: p["state"] for p in self.call("GET", "/v1/printers")[1]}[pid]
        body = {"action": action, "args": args or {}, "expect_state": expect_state}
        st, j = self.call("POST", f"/v1/printers/{pid}/commands", body)
        if st == 428:                       # the card: the app shows it, the person taps Yes, the app sends it again
            st, j = self.call("POST", f"/v1/printers/{pid}/commands", {**body, "confirm_token": j["confirm_token"]})
        return st, j

    def fake_state(self, pid: str) -> dict:
        port = 18100 + self.offset + 41
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/__state/{pid}", timeout=10) as r:
            return json.loads(r.read())

    def commands(self) -> list[dict]:
        p = self.out / "commands.jsonl"
        return [json.loads(x) for x in p.read_text().splitlines()] if p.exists() else []

    def until(self, fn, what: str, budget: float = 20):
        end = time.time() + budget
        last = None
        while time.time() < end:
            last = fn()
            if last:
                return last
            time.sleep(0.4)
        raise AssertionError(f"timed out waiting for {what}; last={last!r}")

    # ---- the loopback proof --------------------------------------------------------------------------
    def sample_sockets(self) -> None:
        root = psutil.Process(self.proc.pid)
        procs = [root, *root.children(recursive=True)]
        for p in procs:
            try:
                conns = p.net_connections(kind="inet")
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
            for c in conns:
                l = c.laddr.ip if c.laddr else ""
                r = c.raddr.ip if c.raddr else ""
                self.seen_conns.append((p.pid, l, r, c.status))


def _loopback(ip: str) -> bool:
    if not ip:
        return True
    return ipaddress.ip_address(ip.split("%")[0]).is_loopback


@pytest.fixture(scope="module")
def ws(tmp_path_factory):
    out = tmp_path_factory.mktemp("workshop") / "out"
    w = Workshop(out, _pick_offset())
    w.start()
    try:
        yield w
    finally:
        w.stop()


@pytest.fixture(scope="module")
def ws_iphone(tmp_path_factory, ws):
    """The workshop as the iPhone sweep starts it (PP_WORKSHOP_FOR=iphone, tools/run_sweep.sh): its extras on. Started after
    `ws` so the two never pick the same ports."""
    out = tmp_path_factory.mktemp("workshop-iphone") / "out"
    w = Workshop(out, _pick_offset(), extra_env={"PP_WORKSHOP_FOR": "iphone"})
    w.start()
    try:
        yield w
    finally:
        w.stop()


def test_every_printer_is_in_the_promised_state_and_every_host_is_loopback(ws):
    cfg = json.loads((ws.out / "hub" / "config" / "printers.json").read_text())
    hosts = {p["id"]: p["host"].rsplit(":", 1)[0] if p["host"].count(":") == 1 else p["host"] for p in cfg["printers"]}
    assert hosts and all(h == "127.0.0.1" for h in hosts.values()), hosts
    st, printers = ws.call("GET", "/v1/printers")
    assert st == 200
    states = {p["id"]: p["state"] for p in printers}
    assert states == {"sv08-max": "printing", "snapmaker-u1": "printing", "sv08-garage": "paused",
                      "voron-bench": "complete", "ender-loft": "error", "prusa-shed": "offline", "bambu-a1": "complete"}
    job = next(p for p in printers if p["id"] == "sv08-max")["job"]
    assert job["layer"] and job["total_layers"] == 310 and 0.3 < job["progress"] < 0.6 and job["eta_at"]
    st, ov = ws.call("GET", "/v1/overview")
    assert st == 200 and ov["verdict"]["tone"] == "needs"
    st, hist = ws.call("GET", "/v1/printers/sv08-max/prints")
    newt = [h for h in hist if "newt" in h["file"].lower()]
    assert newt and newt[0]["state"] == "complete"
    for route in ("/v1/queue", "/v1/library", "/v1/lists", "/v1/chat/threads", "/v1/ask/ai-search/history",
                  "/v1/printers/bambu-a1/files", "/v1/printers/snapmaker-u1/files"):
        st, body = ws.call("GET", route)
        assert st == 200 and body, route
    st, snap = ws.call("GET", "/v1/cameras/sv08-max-cam/snapshot")
    assert st == 200
    ws.sample_sockets()


def test_buttons_change_the_fake_printers_and_are_recorded(ws):
    # Pause and resume the SV08 Max.
    assert ws.command("sv08-max", "pause", expect_state="printing")[0] == 200
    ws.until(lambda: ws.fake_state("sv08-max")["print_stats"]["state"] == "paused", "SV08 Max paused")
    assert ws.command("sv08-max", "resume", expect_state="paused")[0] == 200
    ws.until(lambda: ws.fake_state("sv08-max")["print_stats"]["state"] == "printing", "SV08 Max printing again")
    # The garage SV08 is paused for run-out: load filament (passes unasked while paused), then resume.
    sensor = "filament_switch_sensor filament_sensor"
    assert ws.fake_state("sv08-garage")[sensor]["filament_detected"] is False
    st, j = ws.command("sv08-garage", "gcode", {"line": "LOAD_FILAMENT"})
    assert st == 200, j
    ws.until(lambda: ws.fake_state("sv08-garage")[sensor]["filament_detected"] is True, "filament loaded")
    assert ws.command("sv08-garage", "resume")[0] == 200
    ws.until(lambda: ws.fake_state("sv08-garage")["print_stats"]["state"] == "printing", "garage printing")
    # Bed temperature on the idle Voron.
    st, j = ws.command("voron-bench", "temp", {"heater": "heater_bed", "target": 60})
    assert st == 200, j
    ws.until(lambda: ws.fake_state("voron-bench")["heater_bed"]["target"] == 60.0, "Voron bed target 60")
    # Start a file on the Voron: the hub reads its head for the bed floor (100 C, ABS), then starts it.
    st, j = ws.command("voron-bench", "start", {"file": "Voron_cube_ABS.gcode"})
    assert st == 200, j
    ws.until(lambda: ws.fake_state("voron-bench")["print_stats"]["state"] == "printing", "Voron printing")
    # Cancel the U1 (its CANCEL_PRINT is always behind a card).
    st, j = ws.command("snapmaker-u1", "stop")
    assert st == 200, j
    ws.until(lambda: ws.fake_state("snapmaker-u1")["print_stats"]["state"] == "cancelled", "U1 cancelled")
    # The Bambu A1's light, over MQTT.
    st, j = ws.command("bambu-a1", "light", {"on": False})
    assert st == 200, j
    ws.until(lambda: ws.fake_state("bambu-a1")["print"]["lights_report"][0]["mode"] == "off", "A1 light off")
    lines = [(c["printer"], c.get("line") or json.dumps(c.get("body"))) for c in ws.commands()]
    for pid, word in (("sv08-max", "PAUSE"), ("sv08-max", "RESUME"), ("sv08-garage", "LOAD_FILAMENT"),
                      ("voron-bench", "SET_HEATER_TEMPERATURE HEATER=heater_bed TARGET=60"), ("voron-bench", "Voron_cube_ABS.gcode"),
                      ("snapmaker-u1", "CANCEL_PRINT"), ("bambu-a1", "ledctrl")):
        assert any(p == pid and word in (l or "") for p, l in lines), (pid, word, lines)
    ws.sample_sockets()


def test_chat_and_ai_search_answer_without_a_model(ws):
    st, t = ws.call("POST", "/v1/chat/threads", {})
    assert st in (200, 201), t
    tid = t.get("thread_id") or t.get("id") or (t.get("thread") or {}).get("thread_id")
    st, job = ws.call("POST", f"/v1/chat/threads/{tid}/turns", {"message": "How is the dragon getting on?"})
    assert st in (200, 202), job
    done = ws.until(lambda: (lambda j: j if j.get("state") not in ("running", "queued") else None)(
        ws.call("GET", f"/v1/chat/jobs/{job['job_id']}")[1]), "the chat reply", 60)
    assert done["state"] == "done", done
    st, thread = ws.call("GET", f"/v1/chat/threads/{tid}")
    assert "stand-in AI" in json.dumps(thread), thread
    req = urllib.request.Request(f"http://{ws.addr}/v1/ask/ai-search/stream", method="POST",
                                 data=json.dumps({"description": "an articulated dragon"}).encode(),
                                 headers={"Authorization": f"Bearer {ws.token}", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=120) as r:
        text = r.read().decode()
    events = [json.loads(b[6:]) for b in text.split("\n\n") if b.startswith("data: ")]
    kinds = [e["type"] for e in events]
    assert "find" in kinds and kinds[-1] == "done", kinds
    assert (ws.out / "llm_calls.jsonl").read_text().strip(), "the stand-in AI was never asked"
    ws.sample_sockets()


def test_full_claude_chat_hands_to_owlka_and_the_sign_in_walks(ws_iphone):
    ws = ws_iphone
    control = f"http://127.0.0.1:{18100 + ws.offset + 41}"

    def owlka(task: str, **body):
        req = urllib.request.Request(f"{control}/__owlka/task", method="POST", data=json.dumps({"task": task, **body}).encode(),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=10) as r:
            assert r.status == 200

    st, t = ws.call("POST", "/v1/chat/threads", {})
    tid = t.get("thread_id") or t.get("id")

    def turn(message: str, cid: str) -> dict:
        st, job = ws.call("POST", f"/v1/chat/threads/{tid}/turns", {"message": message, "client_id": cid})
        assert st == 202, job
        return ws.until(lambda: (lambda j: j if j.get("state") not in ("running", "queued") else None)(
            ws.call("GET", f"/v1/chat/jobs/{job['job_id']}")[1]), "the chat reply", 60)

    def jobs() -> list:
        return ws.call("GET", f"/v1/chat/threads/{tid}")[1]["activity"].get("owlka_jobs") or []

    assert turn("Ask Owlka to build a stand for the dragon", "w1")["state"] == "done"
    card = ws.until(jobs, "the job card")[0]
    assert card["stage"] == "sent" and card["task_id"], card
    for body, stage in (({"state": "open"}, "picked_up"),
                        ({"report": {"id": "r1", "outcome": "progress", "text": "Designing it."}}, "working"),
                        ({"report": {"id": "r2", "outcome": "done", "text": "The stand is in the Library."}}, "done")):
        owlka(card["task_id"], **body)
        ws.until(lambda: jobs()[0]["stage"] == stage, f"the job card at {stage}", 30)
    job = turn("How are my printers doing?", "w2")
    assert job["state"] == "done" and [s["tool"] for s in job["steps"]] == ["Bash", "list_printers"], job["steps"]
    said = json.dumps(ws.call("GET", f"/v1/chat/threads/{tid}")[1]["transcript"])
    assert "Owlka has it" in said and "The stand is in the Library." in said and "SV08 Max" in said and "stand-in AI" in said
    # It was the made-up claude, for real, through the hub's own MCP server.
    calls = [json.loads(x) for x in (ws.out / "fake_claude.jsonl").read_text().splitlines()]
    assert {c.get("mcp_call") for c in calls} >= {"hand_to_owlka", "list_printers", "submit_answer"}, calls[-5:]

    # The Claude sign-in, as the app walks it: the second (signed-out) folder, a code, then Use.
    st, acc = ws.call("GET", "/v1/llm/claude/accounts")
    other = next(s["id"] for s in acc["sign_ins"] if not s["signed_in"])
    st, started = ws.call("POST", "/v1/llm/claude/login/start", {"sign_in": other})
    assert st == 200 and started["status"] == "started" and started["url"].startswith("https://"), started
    st, done = ws.call("POST", "/v1/llm/claude/login/complete", {"code": "MADEUP-CODE-1234#state"})
    assert st == 200 and done["ok"] and done["in_use"] == other, done
    st, used = ws.call("POST", "/v1/llm/claude/use", {"sign_in": "default"})
    assert st == 200 and used["in_use"] == "default", used


def test_online_models_screens_answer_from_the_made_up_catalogue(ws_iphone):
    ws = ws_iphone
    """The app's Online models calls (browse + models, and a model page) for MakerWorld and Printables come from the
    workshop's catalogue, pictures on loopback, and nothing tried to leave loopback.
    MUTATION: drop `made_up_sites.install()` from hub_runner.py -> the real sites are asked, netguard refuses, no items."""
    for site in ("makerworld", "printables"):
        assert ws.call("GET", f"/v1/sites/{site}/browse")[0] == 200
        st, j = ws.call("GET", f"/v1/sites/{site}/models")
        assert st == 200 and j["items"], (site, st, j)
        titles = " | ".join(i["title"] for i in j["items"])
        assert "Dragon" in titles and ("Newt" in titles or "Gecko" in titles), titles
        for i in j["items"]:
            assert i["image"].startswith("http://127.0.0.1:"), i
        with urllib.request.urlopen(j["items"][0]["image"], timeout=10) as r:
            assert r.read()[:4] == b"\x89PNG"
        st, j = ws.call("GET", f"/v1/sites/{site}/models?q=dragon")
        assert st == 200 and j["items"] and all("ragon" in i["title"] for i in j["items"]), j
        st, page = ws.call("GET", f"/v1/sites/{site}/models/{j['items'][0]['id']}")
        assert st == 200 and page["title"] == j["items"][0]["title"] and page["images"], page
        assert page["images"][0]["url"].startswith("http://127.0.0.1:"), page["images"]
    blocked = (ws.out / "blocked_network.jsonl")
    assert not (blocked.read_text().strip() if blocked.exists() else ""), blocked.read_text()[:2000]
    ws.sample_sockets()


@pytest.mark.parametrize("which", ["ws", "ws_iphone"])
def test_every_workshop_gcode_keeps_the_bed_at_50c_or_more(which, request):
    ws = request.getfixturevalue(which)
    from printerpilot_hub import bed_floor
    files = list((ws.out / "printers").glob("*/gcodes/*.gcode")) + list((ws.out / "hub" / "folder").glob("*.gcode"))
    assert len(files) >= 10
    # ONE deliberate exception (tools/workshop/seed_jobs.py): a 45 C file, so the UI tests can prove it is refused. It must stay
    # the only one, and the hub must still call it too cold.
    cold = [f for f in files if f.name == "Cold_plate_coaster.gcode"]
    if which == "ws_iphone":
        assert cold and all(bed_floor.check_file(f) is not None for f in cold)
    else:
        assert not cold, "the 45 C file is an iPhone-sweep extra; the default (Mac) workshop has none"
    files = [f for f in files if f.name != "Cold_plate_coaster.gcode"]
    for f in files:
        assert bed_floor.check_file(f) is None, f
        assert (bed_floor.read_file(f).print_bed_c or 0) >= 60, f


def test_reset_brings_back_the_same_workshop(ws):
    before = (ws.out / "ready").read_text()
    os.kill(ws.proc.pid, signal.SIGHUP)
    ws.wait_ready(before)
    st, printers = ws.call("GET", "/v1/printers")
    states = {p["id"]: p["state"] for p in printers}
    assert states["snapmaker-u1"] == "printing" and states["sv08-garage"] == "paused", states
    assert not ws.commands() or all(c.get("kind") in ("mqtt", "rpc") for c in ws.commands()), ws.commands()
    ws.sample_sockets()


def test_killed_hub_is_recovered_by_reset_and_its_log_survives(ws):
    """SIGKILL the workshop's hub: the control port stays up, /__reset starts a fresh hub, and hub.log keeps the old content."""
    log = ws.out / "hub.log"
    old = log.read_bytes()
    assert b"=== hub start" in old
    pid = int((ws.out / "hub.pid").read_text())
    os.kill(pid, signal.SIGKILL)
    control = f"http://127.0.0.1:{18141 + ws.offset}"
    end = time.time() + 30                       # the workshop notices the exit, saves the tail and restarts the hub itself
    while time.time() < end and not list((ws.out / "hub-crashes").glob("*.log") if (ws.out / "hub-crashes").exists() else []):
        time.sleep(0.5)
    assert list((ws.out / "hub-crashes").glob("*.log")), "no crash tail was saved"
    req = urllib.request.Request(f"{control}/__reset", method="POST")
    with urllib.request.urlopen(req, timeout=170) as r:
        assert r.status == 200 and json.loads(r.read())["ok"] is True
    assert ws.proc.poll() is None
    ws.wait_ready(None)
    st, printers = ws.call("GET", "/v1/printers")
    assert st == 200 and printers
    new = log.read_bytes()
    assert new.startswith(old[:len(old)]) and new.count(b"=== hub start") >= 2


def test_hub_up_racing_a_reset_never_leaves_a_second_hub_holding_the_port(ws):
    """/__hub/up started a hub outside the reset lock and overwrote the workshop's only handle to the running one. The orphan
    kept the port, every later hub died of "port in use", and the sweep ran for hours against the orphan.
    MUTATION: drop the lock from hub_up, or the stop in start_hub, and two hub_runner processes for this out dir remain."""
    import concurrent.futures
    control = f"http://127.0.0.1:{18141 + ws.offset}"
    crashes = ws.out / "hub-crashes"
    before = set(crashes.glob("*.log")) if crashes.exists() else set()

    def post(path):
        req = urllib.request.Request(f"{control}{path}", method="POST")
        with urllib.request.urlopen(req, timeout=170) as r:
            return r.status

    with concurrent.futures.ThreadPoolExecutor(3) as ex:
        codes = list(ex.map(post, ["/__hub/up", "/__reset", "/__hub/up"]))
    assert codes == [200, 200, 200], codes
    ws.wait_ready(None)
    time.sleep(3)                                  # long enough for a hub that lost the port to die and be "recovered"
    # THIS workshop's hubs: its descendants. Matching on the out path alone also counted a hub a cancelled CI run left
    # behind (pid 12051, alive, on another port offset, same `pytest-0/workshop0/out` path under the runner's fixed
    # TMPDIR), which failed this test on two PRs while no race existed. A hub the race orphans is still a child of this
    # workshop, so the check keeps its teeth; the workshop itself now kills such leftovers at start
    # (test_a_new_workshop_kills_a_leftover_hub_of_its_own_out_dir_on_any_port).
    mine = {c.pid for c in psutil.Process(ws.proc.pid).children(recursive=True)}
    hubs = [p for p in psutil.process_iter(["cmdline", "environ"])
            if p.pid in mine and any("hub_runner.py" in a for a in (p.info["cmdline"] or []))
            and str(ws.out) in " ".join(f"{k}={v}" for k, v in (p.info["environ"] or {}).items())]
    assert len(hubs) == 1, [h.pid for h in hubs]
    assert hubs[0].pid == int((ws.out / "hub.pid").read_text())
    after = set(crashes.glob("*.log")) if crashes.exists() else set()
    assert after == before, f"a hub crashed in the race: {sorted(after - before)}"
    st, printers = ws.call("GET", "/v1/printers")
    assert st == 200 and printers


def test_a_new_workshop_kills_a_leftover_hub_of_its_own_out_dir_on_any_port(tmp_path):
    """a hub a cancelled CI run left behind (ppid 1, another port offset) was still there days later, and the next run on the
    same out path saw two hubs. Holding none of this workshop's ports, only the out dir in its environment ties it to the
    workshop, so only killing by out dir finds it.
    MUTATION: drop `reclaim.kill_out(str(out))` from madeup_workshop.run -> the leftover survives, red."""
    out = tmp_path / "workshop" / "out"
    out.parent.mkdir()
    runner = tmp_path / "hub_runner.py"
    runner.write_text("import time\ntime.sleep(600)\n")
    env = {**os.environ, "PP_WORKSHOP_OUT": str(out)}
    pid = int(subprocess.run(["/bin/sh", "-c", f'"{sys.executable}" "{runner}" >/dev/null 2>&1 & echo $!'], env=env,
                             capture_output=True, text=True, check=True).stdout.strip())
    ws2 = Workshop(out, _pick_offset())
    try:
        assert psutil.pid_exists(pid)
        ws2.start()
        end = time.time() + 15
        while psutil.pid_exists(pid) and time.time() < end:
            time.sleep(0.2)
        gone = not psutil.pid_exists(pid) or psutil.Process(pid).status() == psutil.STATUS_ZOMBIE
        assert gone, "the leftover hub of this out dir is still alive"
    finally:
        ws2.stop()
        if psutil.pid_exists(pid):
            psutil.Process(pid).kill()


def test_a_new_workshop_reclaims_the_port_of_a_leftover_hub_of_its_own_out_dir(tmp_path):
    """A hub left running by a dead workshop (same out dir in its environment) is killed; any other holder is refused by name."""
    sys.path.insert(0, str(ROOT / "tools"))
    from workshop import reclaim
    port = next(p for p in range(19800, 19900) if _free(p))
    out = tmp_path / "out"
    out.mkdir()
    code = f"import socket,time;s=socket.socket();s.bind(('127.0.0.1',{port}));s.listen();time.sleep(600)"
    stray = subprocess.Popen([sys.executable, "-c", code], env={**os.environ, "PP_WORKSHOP_OUT": str(out)})
    try:
        end = time.time() + 10
        while _free(port) and time.time() < end:
            time.sleep(0.1)
        assert not _free(port)
        reclaim.reclaim_port(port, str(out))
        stray.wait(10)
        assert _free(port)
    finally:
        stray.kill()
    other = subprocess.Popen([sys.executable, "-c", code], env={k: v for k, v in os.environ.items() if k != "PP_WORKSHOP_OUT"})
    try:
        end = time.time() + 10
        while _free(port) and time.time() < end:
            time.sleep(0.1)
        with pytest.raises(SystemExit) as e:
            reclaim.reclaim_port(port, str(out))
        assert str(other.pid) in str(e.value) and other.poll() is None
    finally:
        other.kill()


def test_a_new_workshop_reclaims_the_port_of_an_orphaned_hub_of_any_out_dir(tmp_path):
    """A hub_runner whose workshop died (re-parented to launchd) is killed even though it was started for ANOTHER out dir:
    each sweep run uses a fresh one, so "its own out dir" never matched the leftover and the next run failed "the workshop
    did not come up". A hub_runner whose workshop is ALIVE (another run) is still refused, never killed.

    MUTATION: drop the `orphaned_hub(p)` clause in reclaim_port -> the orphan is refused, red."""
    sys.path.insert(0, str(ROOT / "tools"))
    from workshop import reclaim
    port = next(p for p in range(19900, 20000) if _free(p))
    runner = tmp_path / "hub_runner.py"
    runner.write_text(f"import socket,time\ns=socket.socket();s.bind(('127.0.0.1',{port}));s.listen();time.sleep(600)\n")
    env = {**os.environ, "PP_WORKSHOP_OUT": str(tmp_path / "an-earlier-run")}

    def wait_bound():
        end = time.time() + 10
        while _free(port) and time.time() < end:
            time.sleep(0.1)
        assert not _free(port)

    # Live parent (this test): another run's hub. Refused by name, left running.
    live = subprocess.Popen([sys.executable, str(runner)], env=env)
    try:
        wait_bound()
        with pytest.raises(SystemExit) as e:
            reclaim.reclaim_port(port, str(tmp_path / "this-run"))
        assert str(live.pid) in str(e.value) and live.poll() is None
    finally:
        live.kill()
        live.wait(10)
    end = time.time() + 10
    while not _free(port) and time.time() < end:
        time.sleep(0.1)

    # Orphaned: started by a shell that has exited, so launchd is its parent.
    pid = int(subprocess.run(["/bin/sh", "-c", f'"{sys.executable}" "{runner}" >/dev/null 2>&1 & echo $!'], env=env,
                             capture_output=True, text=True, check=True).stdout.strip())
    try:
        wait_bound()
        assert psutil.Process(pid).ppid() == 1
        reclaim.reclaim_port(port, str(tmp_path / "this-run"))
        assert _free(port) and not _alive(pid)
    finally:
        if _alive(pid):
            os.kill(pid, signal.SIGKILL)


def test_nothing_left_loopback(ws):
    """Runs last: every socket the hub's process tree held at any sample, and every refusal netguard logged."""
    ws.sample_sockets()
    assert ws.seen_conns, "no sockets were sampled at all, so the check proved nothing"
    outside = [c for c in ws.seen_conns if not (_loopback(c[1]) and _loopback(c[2]))]
    assert not outside, outside
    blocked = (ws.out / "blocked_network.jsonl").read_text().strip()
    assert not blocked, "something in the workshop tried to reach outside loopback:\n" + blocked[:3000]


def _alive(pid: int) -> bool:
    try:
        return psutil.Process(pid).status() != psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return False


def test_reset_and_shutdown_kill_the_hubs_whole_process_tree(tmp_path):
    """A child the hub started in ANOTHER session (as a slicer can be) is gone after a reset and after a shutdown.
    The hub runs with PP_WORKSHOP_TEST_ORPHAN=1, which makes hub_runner.py start such a child and write its pid.
    MUTATION: make stop_hub signal only the hub (the old behaviour) -> the first assert below fails."""
    w = Workshop(tmp_path / "out", _pick_offset(), {"PP_WORKSHOP_TEST_ORPHAN": "1"})
    w.start()
    try:
        first = int((w.out / "orphan.pid").read_text())
        assert _alive(first) and "pp-workshop-test-orphan" in " ".join(psutil.Process(first).cmdline())
        assert psutil.Process(first).ppid() == int((w.out / "hub.pid").read_text())
        before = (w.out / "ready").read_text()
        os.kill(w.proc.pid, signal.SIGHUP)
        w.wait_ready(before)
        w.until(lambda: not _alive(first), "the first orphan to be killed by the reset", 10)
        second = int((w.out / "orphan.pid").read_text())
        assert second != first and _alive(second)
    finally:
        w.stop()
    w.until(lambda: not _alive(second), "the orphan to be killed by shutdown", 10)


def test_shutdown_removes_the_fake_tls_key_and_token_store_but_keeps_the_evidence(tmp_path):
    """The made-up Bambu's self-signed key and the made-up hub's token store must not outlive the workshop: left in /tmp
    they were flagged daily by the Mac mini's plaintext-secret check. The files a sweep reads afterwards stay.
    MUTATION: delete the remove_secret_files() call in Workshop.close -> the first two asserts after stop fail."""
    w = Workshop(tmp_path / "out", _pick_offset())
    w.start()
    try:
        assert (w.out / "tls" / "bambu_key.pem").exists() and (w.out / "hub" / "config" / "tokens.json").exists()
        assert (w.out / "hub" / "config" / "lan_certificate.pem").exists()
    finally:
        w.stop()
    w.until(lambda: not (w.out / "workshop.pid").exists(), "the workshop to finish shutting down", 20)
    assert not (w.out / "tls" / "bambu_key.pem").exists()
    assert not (w.out / "hub" / "config" / "tokens.json").exists()
    assert not (w.out / "hub" / "config" / "lan_certificate.pem").exists()
    assert (w.out / "blocked_network.jsonl").exists()
