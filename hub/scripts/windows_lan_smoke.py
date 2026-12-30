"""The hub's network, sleep, Recycle Bin and file places, proved on a real Windows machine (slice W4). Runnable on a Mac too (the parts
that need Windows say so and are skipped there).

    python -X utf8 scripts/windows_lan_smoke.py <section> --out <folder>

Sections, each a CI step of its own so one run shows every problem at once:

  lan       the name the hub announces, the LAN adapters, the hub advertising ``_printerpilot._tcp`` and a zeroconf browser BOUND TO THE
            RUNNER'S OWN INTERFACE finding it (three tries: runner multicast is flaky), SSDP (the multicast join per adapter, a fake Bambu
            announcement received), the Moonraker sweep against a fake Moonraker, and a whole ``discover()`` under its deadline
  firewall  what the firewall check says on this runner, with the raw PowerShell report kept
  awake     ``SetThreadExecutionState`` set and then released, read back through Windows' own "previous state" answer
  recycle   a file sent to the REAL Recycle Bin, found there by reading the bin itself, then restored; and the folder's own delete route
  places    the file browser's Windows places on the real PC (known folders, drives, AppData hidden), and the registry reader
  hub       a real hub process: it answers over loopback, reports the firewall state in /v1/health, and a browser finds ITS announcement
  all       everything above, in that order

Every check is one line, ``PASS``, ``FAIL`` or ``FINDING`` and a name, written to ``<out>/verdict-<section>.txt`` and printed. A FAIL makes
the exit code 1. A FINDING is a measurement that is not a failure. Nothing is hidden: raw reports are kept under ``<out>``.

NOT PROVEN HERE, AND SAID SO: the Windows Firewall prompt itself (a runner has no one to click it), a phone, and a real LAN with printers
(the runner has one adapter on a cloud network).
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
HUB_DIR = HERE.parent
sys.path.insert(0, str(HUB_DIR))
sys.path.insert(0, str(HERE))

from windows_orca_smoke import Verdict, http, kill_tree  # noqa: E402  (the W3 script's PASS / FAIL / FINDING writer)

WINDOWS = sys.platform == "win32"


def skip(v: Verdict, name: str, why: str) -> None:
    v.line("FINDING", name, f"skipped: {why}")


# ================================================================================================ lan: names and adapters
def sec_names(v: Verdict, out: Path) -> None:
    import ifaddr
    from printerpilot_hub import advertise
    comp = os.environ.get("COMPUTERNAME", "")
    label, friendly = advertise.bonjour_label(), advertise.computer_name()
    v.line("FINDING", "names", f"COMPUTERNAME={comp!r}, Windows DNS host name={advertise.windows_computer_name()!r}, "
           f"socket.gethostname()={socket.gethostname()!r} -> Bonjour label {label!r}, friendly name {friendly!r}")
    sources = {advertise.dns_label(x).lower() for x in (comp, advertise.windows_computer_name(), socket.gethostname().split(".")[0]) if x}
    v.check(label.lower() not in ("localhost", "printerpilot-hub") and label.lower() in sources, "bonjour-name-is-the-computer-name-not-localhost",
            f"label {label!r}; the computer's own names give {sorted(sources)}")
    for ad in ifaddr.get_adapters():
        v.line("FINDING", "adapter", f"{ad.nice_name!r}: " + ", ".join(str(a.ip if isinstance(a.ip, str) else a.ip[0]) for a in ad.ips))
    lan = advertise.local_ipv4s()
    v.check(bool(lan), "a-lan-address-is-found-for-announcing", str(lan))
    dflt = advertise.default_route_ipv4()
    v.line("FINDING", "default-route-address", str(dflt))
    if lan and dflt in lan:
        v.check(lan[0] == dflt, "the-default-route-adapter-is-announced-first", f"{lan}")
    virtual = [a.nice_name for a in ifaddr.get_adapters() if any(w in f"{a.nice_name}".lower() for w in advertise.VIRTUAL_ADAPTER_WORDS)]
    v.line("FINDING", "virtual-adapters-on-this-machine", f"{virtual} (their addresses are left out of the announcement)")


# ======================================================================================================= lan: mDNS / Bonjour
async def browse(ip: str | None, name_part: str, seconds: float, service_type: str | None = None):
    """A zeroconf browser BOUND to ``ip`` (or on every interface when None). Returns (names seen, resolved ServiceInfo or None)."""
    from zeroconf import IPVersion, ServiceStateChange
    from zeroconf.asyncio import AsyncServiceBrowser, AsyncServiceInfo, AsyncZeroconf
    from printerpilot_hub import advertise
    stype = service_type or advertise.SERVICE_TYPE
    kw = {"interfaces": [ip], "ip_version": IPVersion.V4Only} if ip else {}
    azc = AsyncZeroconf(**kw)
    found, names = asyncio.Event(), []

    def handler(zeroconf, service_type, name, state_change):
        if state_change is ServiceStateChange.Added:
            names.append(name)
            if name_part in name:
                found.set()
    browser = AsyncServiceBrowser(azc.zeroconf, stype, handlers=[handler])
    info = None
    try:
        try:
            await asyncio.wait_for(found.wait(), seconds)
        except asyncio.TimeoutError:
            pass
        for n in names:
            if name_part in n:
                cand = AsyncServiceInfo(stype, n)
                if await cand.async_request(azc.zeroconf, 4000):
                    info = cand
                break
    finally:
        await browser.async_cancel()
        await azc.async_close()
    return names, info


def describe(info) -> str:
    props = {k.decode(): (v or b"").decode() for k, v in info.properties.items()}
    return f"port {info.port}, addresses {info.parsed_addresses()}, server {info.server}, TXT {props}"


async def find_with_retries(v: Verdict, ip: str | None, name_part: str, label: str, tries: int = 3, seconds: float = 10.0,
                            expect_port: int | None = None, expect: dict | None = None):
    last: list[str] = []
    for attempt in range(1, tries + 1):
        names, info = await browse(ip, name_part, seconds)
        last = names
        if info is not None:
            props = {k.decode(): (v2 or b"").decode() for k, v2 in info.properties.items()}
            ok = (expect_port is None or info.port == expect_port) and all(props.get(k) == val for k, val in (expect or {}).items())
            v.check(ok, label, f"attempt {attempt} of {tries}: {describe(info)}"
                    + ("" if ok else f"; wanted port {expect_port} and {expect}"))
            return info
        v.line("FINDING", f"{label}-attempt-{attempt}", f"not seen within {seconds:.0f} s; services seen meanwhile: {names}")
    v.check(False, label, f"not found in {tries} tries ({'bound to ' + ip if ip else 'all interfaces'}); other services seen: {last}")
    return None


async def sec_mdns_async(v: Verdict, out: Path) -> None:
    from printerpilot_hub import advertise
    lan = advertise.local_ipv4s()
    ip = lan[0] if lan else None
    port = 18095
    advertise._hub_id = lambda: "CI-HUB-KEY"           # the announcement carries the routing key; this run has no identity store
    os.environ.pop("PRINTERPILOT_NO_BONJOUR", None)
    stop = await advertise.start(port)
    if not v.check(stop is not None, "the-hub-registered-_printerpilot._tcp", f"announcing on {lan}"):
        return
    label = advertise.bonjour_label()
    try:
        await asyncio.sleep(1.0)
        await find_with_retries(v, ip, f"PrinterPilot Hub ({label})", f"browser-bound-to-{ip}-finds-the-hub", expect_port=port,
                                expect={"host": f"{label}.local", "port": str(port), "ip": lan[0] if lan else "", "v": "1", "id": "CI-HUB-KEY"})
        names, info = await browse(None, f"PrinterPilot Hub ({label})", 8.0)
        v.line("FINDING", "browser-on-every-interface", ("also found it: " + describe(info)) if info else f"did not find it; saw {names}")
    finally:
        await stop()
    names, info = await browse(ip, f"PrinterPilot Hub ({label})", 4.0)
    v.line("FINDING", "after-stop-the-announcement-is-withdrawn", "still visible" if info else "gone (goodbye received or cache expired)")


# ============================================================================================================ lan: SSDP
FAKE_NOTIFY = (b"NOTIFY * HTTP/1.1\r\nHOST: 239.255.255.250:1990\r\nNT: urn:bambulab-com:device:3dprinter:1\r\nNTS: ssdp:alive\r\n"
               b"Location: 10.99.99.1\r\nUSN: CIFAKE0001\r\nDevModel.bambu.com: C12\r\nDevName.bambu.com: CI Fake P1S\r\n\r\n")


async def sec_ssdp_async(v: Verdict, out: Path) -> None:
    from printerpilot_hub import advertise, discovery
    lan = advertise.local_ipv4s()

    # The share-the-port semantics SSDP relies on, checked on their own.
    a = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    b = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        for s in (a, b):
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            if hasattr(socket, "SO_REUSEPORT"):               # a Mac needs this one as well; Windows has no such option
                s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
        a.bind(("", 0))
        port = a.getsockname()[1]
        b.bind(("", port))
        v.check(True, "two-listeners-can-share-a-udp-port-with-so_reuseaddr", f"port {port}")
    except OSError as e:
        v.check(False, "two-listeners-can-share-a-udp-port-with-so_reuseaddr", str(e))
    finally:
        a.close()
        b.close()

    # The multicast join, per adapter, on a real socket.
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    try:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(("", 0))
        try:
            joined = discovery._ssdp_join_group(s, lan if WINDOWS else [])
            v.check(True if not WINDOWS else bool(joined), "ssdp-multicast-group-joined-on-the-lan-adapters",
                    f"joined on {joined or 'the default interface'}; adapters tried {lan}")
        except OSError as e:
            v.check(False, "ssdp-multicast-group-joined-on-the-lan-adapters", f"{type(e).__name__}: {e}; adapters {lan}")
    finally:
        s.close()

    # The listener itself: bound on 1990 and 2021, and a fake Bambu announcement sent from this machine is heard.
    records: list[logging.LogRecord] = []

    class Grab(logging.Handler):
        def emit(self, record):
            records.append(record)
    h = Grab(level=logging.INFO)
    logging.getLogger("printerpilot.discovery").addHandler(h)
    logging.getLogger("printerpilot.discovery").setLevel(logging.INFO)
    heard = None
    try:
        for attempt in range(1, 4):
            found: list[dict] = []
            task = asyncio.ensure_future(discovery.ssdp_bambu(5.0, found))
            await asyncio.sleep(1.0)
            sender = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
            try:
                if lan:
                    sender.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(lan[0]))
                for _ in range(3):
                    for p in (1990, 2021):
                        try:
                            sender.sendto(FAKE_NOTIFY, ("239.255.255.250", p))
                        except OSError as e:
                            v.line("FINDING", "ssdp-fake-announcement-could-not-be-sent", f"{type(e).__name__}: {e}")
                    await asyncio.sleep(0.5)
            finally:
                sender.close()
            await task
            heard = next((e for e in found if e["host"] == "10.99.99.1"), None)
            if heard:
                break
            v.line("FINDING", f"ssdp-fake-announcement-attempt-{attempt}", f"not heard; entries: {[e['host'] for e in found]}")
    finally:
        logging.getLogger("printerpilot.discovery").removeHandler(h)
    unavailable = [r.getMessage() for r in records if "unavailable" in r.getMessage()]
    v.check(len(unavailable) < 2, "ssdp-bound-at-least-one-of-ports-1990-2021", f"unavailable: {unavailable}")
    if heard:
        v.check(heard["family"] == "bambu" and heard["model"] == "P1S" and heard["name_hint"] == "CI Fake P1S",
                "ssdp-announcement-heard-and-read", json.dumps(heard))
    else:
        v.line("FINDING", "ssdp-announcement-not-heard",
               "three tries; a runner's own multicast loopback is not guaranteed, so this is recorded, not failed. The bind and join above are the checks")


# ================================================================================================= lan: the Moonraker sweep
async def sec_sweep_async(v: Verdict, out: Path) -> None:
    from aiohttp import web
    from printerpilot_hub import advertise, discovery
    lan = advertise.local_ipv4s()
    app = web.Application()

    async def info(_):
        return web.json_response({"result": {"hostname": "ci-voron"}})
    app.router.add_get("/printer/info", info)
    runner = web.AppRunner(app)
    await runner.setup()
    try:
        await web.TCPSite(runner, "0.0.0.0", 7125).start()
    except OSError as e:
        v.check(False, "fake-moonraker-listens-on-7125", str(e))
        return
    real_sweep = discovery._local_subnet_hosts
    try:
        for target in ["127.0.0.1"] + lan[:1]:
            discovery._local_subnet_hosts = lambda t=target: [t]
            found: list[dict] = []
            await discovery.probe_moonraker(4.0, found)
            hit = next((e for e in found if e["host"] == target), None)
            v.check(hit is not None and hit["family"] == "moonraker" and hit["name_hint"] == "ci-voron",
                    f"moonraker-probe-finds-a-printer-at-{target}", json.dumps(found))
    finally:
        discovery._local_subnet_hosts = real_sweep
    hosts = real_sweep()
    nets = sorted({h.rsplit('.', 1)[0] for h in hosts})
    v.line("FINDING", "sweep-subnets", f"{len(hosts)} addresses over {nets}")
    v.check(not any(h in lan for h in hosts), "the-sweep-never-probes-this-pc-itself", f"own addresses {lan}")
    if WINDOWS:
        v.check(bool(hosts) == bool(lan), "the-sweep-covers-the-lan-adapters-and-only-those", f"{len(hosts)} hosts for adapters {lan}")

    # The whole discovery under its deadline, as the app asks for it.
    t0 = time.monotonic()
    try:
        res = await asyncio.wait_for(discovery.discover([], budget=discovery.TOTAL_BUDGET_S), 20)
        took = time.monotonic() - t0
        v.check(took < discovery.TOTAL_BUDGET_S + 2, "discover()-returns-within-its-deadline", f"{took:.1f} s")
        v.line("FINDING", "discover()-found", json.dumps([{k: e[k] for k in ("family", "host", "name_hint")} for e in res]))
        v.check(isinstance(res, list), "discover()-ran-every-probe-without-raising")
    except Exception as e:                                      # noqa: BLE001
        v.check(False, "discover()-returns-within-its-deadline", f"{type(e).__name__}: {e}")
    finally:
        await runner.cleanup()


def sec_lan(v: Verdict, out: Path) -> None:
    sec_names(v, out)
    asyncio.run(sec_mdns_async(v, out))
    asyncio.run(sec_ssdp_async(v, out))
    asyncio.run(sec_sweep_async(v, out))


# ======================================================================================================================= firewall
def sec_firewall(v: Verdict, out: Path) -> None:
    from printerpilot_hub import firewall, hostos
    if not WINDOWS:
        return skip(v, "firewall", "not Windows")
    v.line("FINDING", "program-the-rule-would-name", " | ".join(firewall.program_paths()))
    env = {**os.environ, "PP_FW_EXE": "|".join(firewall.program_paths())}
    argv = firewall.powershell_argv()
    t0 = time.monotonic()
    p = hostos.run(argv, capture_output=True, text=True, timeout=90, env=env, stdin=subprocess.DEVNULL)
    (out / "firewall-report.json").write_text(p.stdout or "", encoding="utf-8")
    (out / "firewall-report.stderr.txt").write_text(p.stderr or "", encoding="utf-8")
    v.line("FINDING", "powershell-report", f"exit {p.returncode}, {time.monotonic() - t0:.1f} s; raw: {(p.stdout or '').strip()[:1500]!r}; "
           f"stderr: {(p.stderr or '').strip()[:300]!r}")
    verdict = firewall.check()
    v.line("FINDING", "firewall-state", f"{verdict.state}: {verdict.detail}")
    v.check(verdict.state != "unknown", "the-firewall-check-could-read-windows", verdict.detail)
    if verdict.message:
        v.line("FINDING", "what-the-customer-would-be-told", verdict.message)
    # Listen the way the hub does (every interface), then ask again: does Windows add a rule for this program on its own?
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        srv.bind(("0.0.0.0", 18099))
        srv.listen(5)
        time.sleep(3)
        after = firewall.check()
        v.line("FINDING", "firewall-state-after-listening-on-every-interface", f"{after.state}: {after.detail} "
               "(the Allow-access prompt cannot be answered on a runner; a rule appearing by itself would show here)")
    finally:
        srv.close()
    firewall._set(verdict)
    h = firewall.health()
    v.check("lan" in h and h["lan"]["firewall"] == verdict.state, "health-carries-the-firewall-answer-on-windows", json.dumps(h))
    # The pieces that need no one to click: the decision table against THIS machine's real report.
    try:
        report = json.loads((p.stdout or "").strip().splitlines()[-1])
        v.check(firewall.decide(report).state == verdict.state, "decide()-agrees-on-the-raw-report", firewall.decide(report).state)
    except (ValueError, IndexError) as e:
        v.check(False, "decide()-agrees-on-the-raw-report", f"report not JSON: {e}")


# ==================================================================================================================== awake
def sec_awake(v: Verdict, out: Path) -> None:
    from printerpilot_hub import awake
    if not WINDOWS:
        return skip(v, "awake", "not Windows")

    class Spy:
        """The real kernel call, recording what Windows answers: SetThreadExecutionState returns the thread's PREVIOUS state, so the
        answer to the release is Windows' own statement of what was in force."""
        def __init__(self):
            self.real, self.calls = awake._Kernel(), []

        def set_state(self, flags):
            prev = self.real.set_state(flags)
            self.calls.append((flags, prev, threading.current_thread().name))
            return prev
    spy = Spy()
    s = awake.StayAwake(spy, enabled=True)
    s.hold("print")
    v.check(s.settle(10) and s.active(), "stay-awake-request-accepted-by-windows", f"calls {[(hex(f), hex(p), t) for f, p, t in spy.calls]}")
    pc = subprocess.run(["powercfg", "/requests"], capture_output=True, text=True)
    v.line("FINDING", "powercfg-requests-while-held", (pc.stdout or pc.stderr).strip().replace("\n", " | ")[:1200])
    n = len(spy.calls)
    s.hold("relay")
    s.settle(10)
    v.check(len(spy.calls) == n, "a-second-reason-does-not-ask-windows-again", f"{len(spy.calls)} calls")
    s.release("print")
    s.settle(10)
    v.check(len(spy.calls) == n and s.active(), "still-held-while-the-relay-needs-it", f"{len(spy.calls)} calls, active {s.active()}")
    s.reassert()
    s.settle(10)
    flags, prev, _ = spy.calls[-1]
    v.check(flags == awake.HOLD and prev == awake.HOLD, "reassert-after-resume-finds-the-request-still-in-force",
            f"asked {hex(flags)}, Windows said the previous state was {hex(prev)}")
    s.release("relay")
    v.check(s.settle(10) and not s.active(), "released-when-nothing-needs-it")
    flags, prev, _ = spy.calls[-1]
    v.check(flags == awake.RELEASE and prev == awake.HOLD, "windows-says-the-request-was-in-force-when-it-was-withdrawn",
            f"asked {hex(flags)}, previous state {hex(prev)} (ES_CONTINUOUS|ES_SYSTEM_REQUIRED is 0x80000001)")
    v.check({t for _f, _p, t in spy.calls} == {"stay-awake"}, "every-call-came-from-the-one-keeper-thread", str({t for _f, _p, t in spy.calls}))
    pc = subprocess.run(["powercfg", "/requests"], capture_output=True, text=True)
    v.line("FINDING", "powercfg-requests-after-release", (pc.stdout or pc.stderr).strip().replace("\n", " | ")[:1200])
    s.hold("print")
    s.settle(10)
    s.close()
    v.check(not s.active() and spy.calls[-1][0] == awake.RELEASE, "closing-the-hub-gives-the-request-back", f"last call {hex(spy.calls[-1][0])}")
    v.line("FINDING", "what-a-runner-cannot-show", "that the PC really stays awake: it cannot sleep. The request and its withdrawal are what is proven")


# ================================================================================================================== recycle
def recycle_bin_root(original: str) -> Path:
    """``<drive of the file>\\$Recycle.Bin``: each drive has its own bin, and a file goes to the bin of the drive it was on."""
    return Path(os.path.splitdrive(original)[0] + "\\") / "$Recycle.Bin"


def in_recycle_bin(original: str) -> list[tuple[Path, Path]]:
    """Read the bin ITSELF (an independent reader): every ``$I`` record under ``<drive>\\$Recycle.Bin`` whose recorded path is ``original``.
    Returns [(record, data file)]."""
    root = recycle_bin_root(original)
    hits = []
    try:
        sids = [e.path for e in os.scandir(root) if e.is_dir()]
    except OSError:
        return hits
    for sid in sids:
        try:
            entries = [e for e in os.scandir(sid) if e.name.startswith("$I")]
        except OSError:
            continue
        for e in entries:
            try:
                data = Path(e.path).read_bytes()
            except OSError:
                continue
            ver = int.from_bytes(data[0:8], "little")
            if ver == 2:
                n = int.from_bytes(data[24:28], "little")
                rec = data[28:28 + n * 2].decode("utf-16-le", "replace").rstrip("\0")
            else:
                rec = data[24:24 + 520].decode("utf-16-le", "replace").split("\0")[0]
            if rec.replace("\\", "/").rsplit("/", 1)[-1].lower() == original.replace("\\", "/").rsplit("/", 1)[-1].lower():       # names carry a random id; the folder part can differ in 8.3 spelling
                hits.append((Path(e.path), Path(sid) / ("$R" + e.name[2:])))
    return hits


def with_timeout(fn, seconds: float):
    """Run ``fn`` on a thread; (result, None) or (None, error text). A call that never returns (a Windows dialog nobody can answer on a
    runner) comes back as an error after ``seconds`` instead of holding the job for its whole timeout."""
    box: dict = {}

    def work():
        try:
            box["result"] = fn()
        except BaseException as e:                         # noqa: BLE001
            box["error"] = f"{type(e).__name__}: {e}"
    t = threading.Thread(target=work, daemon=True)
    t.start()
    t.join(seconds)
    if t.is_alive():
        return None, f"did not return in {seconds:.0f} s (Windows may be showing a dialog about deleting for good)"
    return box.get("result"), box.get("error")


def recycle_case(v: Verdict, folder: Path, tag: str, hard: bool) -> None:
    """Send a file under ``folder`` to the real bin and prove it. ``hard`` False records the outcome as FINDINGs (a drive whose bin may be off)."""
    from printerpilot_hub import winshell
    folder.mkdir(parents=True, exist_ok=True)
    name = f"pp-w4-{uuid.uuid4().hex[:10]}-pièce é.stl"
    f = folder / name
    body = (b"solid recycle-test\n" + os.urandom(64).hex().encode() + b"\nendsolid\n")
    f.write_bytes(body)
    original = str(f)
    check = v.check if hard else (lambda ok, n, d="": v.line("PASS" if ok else "FINDING", n, d) or ok)
    kind = winshell._shell_api().drive_type(os.path.splitdrive(original)[0] + "\\")
    v.line("FINDING", f"{tag}-drive-type", f"{os.path.splitdrive(original)[0]} is type {kind} (3 = fixed local disk)")
    res, err = with_timeout(lambda: winshell.send_to_recycle_bin(f), 90)
    if err:
        check(False, f"{tag}-sent-to-the-recycle-bin", err)
        if f.exists():
            check(True, f"{tag}-refusal-left-the-file-where-it-was", "the file is untouched")
            f.unlink()
        return
    check(not f.exists(), f"{tag}-file-has-left-its-folder")
    hits = in_recycle_bin(original)
    check(len(hits) == 1, f"{tag}-found-in-the-recycle-bin-by-reading-the-bin", f"{len(hits)} record(s) for {name!r} under {os.path.splitdrive(original)[0]}\\$Recycle.Bin")
    if hits:
        rec, data = hits[0]
        check(data.is_file() and data.read_bytes() == body, f"{tag}-the-bins-copy-is-byte-for-byte-the-original", str(data))
        # restore it, which is what the customer's "Restore" does, and clean the bin's record: the test's own scratch
        try:
            shutil.move(str(data), original)
            try:
                rec.unlink()
            except OSError as e:
                v.line("FINDING", f"{tag}-bin-record-not-removed", str(e))
            check(f.is_file() and f.read_bytes() == body, f"{tag}-restored-from-the-bin-byte-for-byte")
        finally:
            if f.exists():
                f.unlink()
    else:
        v.line("FINDING", f"{tag}-bin-contents", "could not find the record; the first entries under the bin: "
               + str([e.name for e in os.scandir(recycle_bin_root(original))][:5]))


def bin_settings_cases(v: Verdict, folder: Path) -> None:
    """The bin switched OFF, and the bin too SMALL, for the temp drive: the hub must refuse BEFORE calling Windows. The settings are Explorer's
    own per-volume values; they are changed only on a CI runner (``GITHUB_ACTIONS``) and always put back."""
    import winreg
    from printerpilot_hub import winshell
    api, reg = winshell._shell_api(), winshell.Registry()
    root = os.path.splitdrive(str(folder))[0] + "\\"
    guid = api.volume_guid(root)
    v.check(bool(guid), "the-volume-guid-of-the-temp-drive-is-read", f"{root} -> {guid}")
    if not guid:
        return
    key = winshell.BITBUCKET_KEY + "\\Volume\\" + guid
    cur = {n: reg.dword("HKCU", key, n) for n in ("NukeOnDelete", "MaxCapacity")}
    v.line("FINDING", "the-real-recycle-bin-settings", json.dumps({"volume": cur, "UseGlobalSettings": reg.dword("HKCU", winshell.BITBUCKET_KEY, "UseGlobalSettings"),
           "NoRecycleFiles HKCU": reg.dword("HKCU", winshell.POLICY_KEY, "NoRecycleFiles"), "NoRecycleFiles HKLM": reg.dword("HKLM", winshell.POLICY_KEY, "NoRecycleFiles"),
           "disk_total": api.disk_total(root)}))
    probe = folder / f"pp-w4-probe-{uuid.uuid4().hex[:8]}.stl"
    probe.write_bytes(b"x" * 2000)
    why = winshell.recycle_refusal(probe)
    v.line("PASS" if why is None else "FINDING", "the-bin-as-this-runner-has-it-accepts-a-small-file", why or "accepted")
    probe.unlink()
    if not os.environ.get("GITHUB_ACTIONS"):
        return skip(v, "bin-off-and-too-small-cases", "they change Explorer's own settings; done only on a CI runner")

    def put(name, value):
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, key, 0, winreg.KEY_SET_VALUE) as k:
            if value is None:
                try:
                    winreg.DeleteValue(k, name)
                except FileNotFoundError:
                    pass
            else:
                winreg.SetValueEx(k, name, 0, winreg.REG_DWORD, value)
    try:
        for label, settings, size, word in (("bin-switched-off", {"NukeOnDelete": 1, "MaxCapacity": cur["MaxCapacity"]}, 2000, "switched off"),
                                            ("file-bigger-than-the-bin", {"NukeOnDelete": 0, "MaxCapacity": 1}, 3 * 1024 * 1024, "bigger than")):
            for n, val in settings.items():
                put(n, val)
            f = folder / f"pp-w4-{label}-{uuid.uuid4().hex[:8]}.stl"
            f.write_bytes(b"x" * size)
            try:
                _res, err = with_timeout(lambda: winshell.send_to_recycle_bin(f), 60)
                v.check(err is not None and word in err and "RecycleBinUnavailable" in err and f.exists() and not in_recycle_bin(str(f)),
                        f"{label}-is-refused-before-windows-is-asked-and-the-file-is-untouched", f"{err!r}")
            finally:
                if f.exists():
                    f.unlink()
    finally:
        for n, val in cur.items():
            put(n, val)
        v.line("FINDING", "recycle-bin-settings-restored", json.dumps({n: reg.dword("HKCU", key, n) for n in cur}))


def sec_recycle(v: Verdict, out: Path) -> None:
    import tempfile
    from printerpilot_hub import hostos, winshell
    if not WINDOWS:
        return skip(v, "recycle", "not Windows")
    drives = winshell._shell_api().logical_drives()
    v.line("FINDING", "drives", json.dumps([[r, k, lbl] for r, k, lbl in drives]))
    sysdrive = os.environ.get("SystemDrive", "C:")
    # 1. the system drive (the temp folder is on it): the case that must work
    recycle_case(v, Path(tempfile.gettempdir()) / "pp-w4-recycle", "temp-on-system-drive", hard=True)
    # 2. wherever the job's scratch folder is (on a runner, usually the D: temporary disk, whose bin may be switched off)
    other = os.path.splitdrive(str(out.resolve()))[0]
    if other.lower() != sysdrive.lower():
        recycle_case(v, out / "recycle", f"scratch-on-{other}", hard=False)
    # 2b. the bin switched off / too small for a drive: refused up front (settings put back afterwards)
    bin_settings_cases(v, Path(tempfile.gettempdir()) / "pp-w4-recycle")
    # 3. refusals, for real
    why = winshell.recycle_refusal("Q:\\nowhere\\x.stl") if not any(r.upper().startswith("Q:") for r, _k, _l in drives) else None
    v.check(bool(why), "a-path-on-a-drive-that-does-not-exist-is-refused-before-any-call", why or "no refusal")
    gone = Path(tempfile.gettempdir()) / f"pp-w4-missing-{uuid.uuid4().hex[:8]}.stl"
    try:
        winshell.send_to_recycle_bin(gone)
        v.check(False, "a-file-that-is-gone-is-refused-in-words")
    except winshell.RecycleBinUnavailable as e:
        v.check("not there any more" in e.reason, "a-file-that-is-gone-is-refused-in-words", e.reason)
    # 4. the product's own route: the folder's delete, with no test redirect of the Trash
    os.environ.pop("PRINTERPILOT_TRASH_DIR", None)
    base = Path(tempfile.gettempdir()) / f"pp-w4-folder-{uuid.uuid4().hex[:8]}"
    os.environ.update({"PRINTERPILOT_DATA_DIR": str(base / "data"), "PRINTERPILOT_CONFIG_DIR": str(base / "config"),
                       "PRINTERPILOT_FOLDER_DIR": str(base / "home" / "Documents" / "PrinterPilot")})
    for d in ("data", "config", "home/Desktop"):
        (base / d).mkdir(parents=True, exist_ok=True)
    from printerpilot_hub.filebrowse import FileBrowser
    from printerpilot_hub.folder import PrinterPilotFolder
    from printerpilot_hub.library import LibraryStore
    pp = PrinterPilotFolder(FileBrowser(home=base / "home", volumes=base / "v", extra=[], windows=False), LibraryStore())
    folder = Path(os.environ["PRINTERPILOT_FOLDER_DIR"])
    folder.mkdir(parents=True, exist_ok=True)
    f = folder / f"Hédwig-{uuid.uuid4().hex[:6]}.3mf"
    f.write_bytes(b"PK-the-customers-only-copy" * 20)
    res, err = with_timeout(lambda: pp.delete(str(f)), 90)
    if err or res is None:
        v.check(False, "the-folders-delete-route-uses-the-recycle-bin", err or "no result")
    else:
        v.check(res["trashed"] is True and res["where"] == "Recycle Bin" and "Recycle Bin" in res["note"] and not f.exists(),
                "the-folders-delete-route-uses-the-recycle-bin", json.dumps(res)[:400])
        hits = in_recycle_bin(str(f))
        v.check(len(hits) == 1, "and-the-file-is-in-the-bin", f"{len(hits)} record(s)")
        for rec, data in hits:
            try:
                rec.unlink()
                if data.is_dir():
                    shutil.rmtree(data, ignore_errors=True)
                else:
                    data.unlink()
            except OSError as e:
                v.line("FINDING", "bin-cleanup", f"could not remove the test's own bin entry: {e}")
    shutil.rmtree(base, ignore_errors=True)
    v.check(hostos._on_windows() and winshell.use_recycle_bin(), "the-product-uses-the-bin-when-nothing-redirects-the-trash")


# =================================================================================================================== places
def sec_places(v: Verdict, out: Path) -> None:
    from printerpilot_hub import hostos, winshell
    from printerpilot_hub.filebrowse import FileBrowseError, FileBrowser
    if not WINDOWS:
        return skip(v, "places", "not Windows")
    home = Path.home()
    b = FileBrowser(home=home, windows=winshell.WindowsPlaces())
    places = b.places()
    for p in places:
        v.line("FINDING", "place", f"{p['id']} [{p['kind']}] {p['name']!r} -> {p['path']}")
    ids = {p["id"]: p for p in places}
    v.check("home" in ids and os.path.normcase(ids["home"]["path"]) == os.path.normcase(os.path.realpath(home)), "home-is-a-place", str(home))
    docs = winshell.known_folder("documents")
    v.check(docs is not None and docs.is_absolute(), "windows-names-the-documents-folder", str(docs))
    v.check(docs == hostos.known_documents_folder(), "and-it-is-the-same-one-the-hub-uses-for-the-printerpilot-folder", f"{docs} vs {hostos.known_documents_folder()}")
    for n in ("desktop", "downloads"):
        k = winshell.known_folder(n)
        v.line("FINDING", f"known-folder-{n}", str(k))
    sysdrive = os.path.normcase(os.environ.get("SystemDrive", "C:") + "\\")
    v.check(not any(os.path.normcase(p["path"]) == sysdrive for p in places), "the-system-drive-is-not-offered-as-a-place")
    drives = [p for p in places if p["kind"] == "drive"]
    v.line("FINDING", "other-drives-offered", json.dumps([p["name"] for p in drives]))
    for d in drives[:2]:
        try:
            listing = b.list_dir(d["path"])
            names = [e["name"].lower() for e in listing["entries"]]
            v.check("$recycle.bin" not in names and "system volume information" not in names, f"{d['id']}-lists-without-its-bin-and-volume-records", f"{len(names)} entries")
        except FileBrowseError as e:
            v.line("FINDING", f"{d['id']}-could-not-be-listed", f"{e.status} {e.reason}")
    # AppData
    ad = home / "AppData"
    if not v.check(ad.is_dir(), "precondition-this-profile-has-an-appdata-folder", str(ad)):
        return
    listing = b.list_dir(ids["home"]["path"])
    names = [e["name"] for e in listing["entries"]]
    v.check("AppData" not in names, "appdata-is-not-listed-in-home", f"{len(names)} entries, e.g. {names[:6]}")
    for spelling in ("AppData", "appdata", "APPDATA", "AppData\\Local", "AppData\\Roaming\\Microsoft"):
        try:
            b.list_dir(str(home / spelling))
            v.check(False, f"appdata-cannot-be-opened-as-{spelling}")
        except FileBrowseError as e:
            v.check(e.status == 403, f"appdata-cannot-be-opened-as-{spelling}", f"{e.status} {e.reason}")
    # ordinary folders still work
    docs_place = ids.get("documents")
    v.check(docs_place is not None and b.list_dir(docs_place["path"])["entries"] is not None, "documents-lists")
    # The registry reader (winreg), against a real key we make and remove
    import winreg
    key = r"Software\Microsoft\OneDrive\Accounts\PPW4Test"
    scratch = out / "onedrive-registry-test" / "OneDrive - PPW4"
    scratch.mkdir(parents=True, exist_ok=True)
    dropbox = out / "dropbox-test" / "Dropbox"
    dropbox.mkdir(parents=True, exist_ok=True)
    la = out / "fake-localappdata"
    (la / "Dropbox").mkdir(parents=True, exist_ok=True)
    (la / "Dropbox" / "info.json").write_text(json.dumps({"personal": {"path": str(dropbox)}}), encoding="utf-8")
    created = False
    try:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key) as k:
            winreg.SetValueEx(k, "UserFolder", 0, winreg.REG_SZ, str(scratch))
        created = True
        got = winshell.cloud_folders(str(home), winshell.WindowsPlaces(environ={**os.environ, "LOCALAPPDATA": str(la)}))
        v.check(any(f.path == str(scratch) and f.id == "onedrive" and f.name == "OneDrive (PPW4)" for f in got),
                "onedrive-found-through-the-real-registry", json.dumps([[f.id, f.name, f.path] for f in got])[:500])
        v.check(any(f.path == str(dropbox) and f.id == "dropbox" for f in got), "dropbox-found-through-its-info-json", "")
    finally:
        if created:
            try:
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, key)
            except OSError as e:
                v.line("FINDING", "registry-cleanup", f"could not remove HKCU\\{key}: {e}")
    real = winshell.cloud_folders(str(home), winshell.WindowsPlaces())
    v.line("FINDING", "cloud-folders-on-this-pc", json.dumps([[f.id, f.name, f.path] for f in real]))
    v.check(not winshell.Registry().subkeys(r"Software\PrinterPilot\DoesNotExist"), "an-absent-registry-key-reads-as-empty-not-an-error")


# ====================================================================================================================== hub
def sec_hub(v: Verdict, out: Path) -> None:
    from printerpilot_hub import advertise
    home = out / "Zoë Smith"
    scratch = {n: home / n for n in ("data", "config", "claude", "folder")}
    for d in scratch.values():
        d.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, "PRINTERPILOT_DATA_DIR": str(scratch["data"]), "PRINTERPILOT_CONFIG_DIR": str(scratch["config"]),
           "PRINTERPILOT_CLAUDE_DIR": str(scratch["claude"]), "PRINTERPILOT_FOLDER_DIR": str(scratch["folder"]),
           "PRINTERPILOT_NO_AI_AUTOSETUP": "1", "PRINTERPILOT_NO_HMS_LOOKUP": "1"}
    for k in ("PRINTERPILOT_RELAY_URL", "PRINTERPILOT_NO_BONJOUR", "PRINTERPILOT_NO_FIREWALL_CHECK", "PRINTERPILOT_NO_STAY_AWAKE", "PYTHONUTF8"):
        env.pop(k, None)
    tok_run = subprocess.run([sys.executable, "-X", "utf8", "-m", "printerpilot_hub", "pair-app", "--label", "ci", "--scratch"],
                             env=env, capture_output=True, text=True, encoding="utf-8", cwd=str(HUB_DIR))
    token = (tok_run.stdout.strip().splitlines() or [""])[-1].strip()
    if not v.check(tok_run.returncode == 0 and bool(token), "scratch-token-minted", tok_run.stderr.strip()[:200]):
        return
    port = 18097
    base = f"http://127.0.0.1:{port}"
    hub_out, hub_err = (out / "hub.out.txt").open("wb"), (out / "hub.err.txt").open("wb")
    # Every interface, as a real hub: this is what makes the firewall matter at all.
    hub = subprocess.Popen([sys.executable, "-m", "printerpilot_hub", "run", "--host", "0.0.0.0", "--port", str(port)], env=env,
                           stdout=hub_out, stderr=hub_err, cwd=str(HUB_DIR), stdin=subprocess.DEVNULL)
    try:
        up = False
        for _ in range(90):
            time.sleep(1)
            if hub.poll() is not None:
                break
            try:
                if http("GET", f"{base}/v1/health", token, timeout=5)[0] == 200:
                    up = True
                    break
            except OSError:
                continue
        if not v.check(up, "the-hub-answers-over-loopback", "a hub listening on 0.0.0.0, asked on 127.0.0.1"):
            return
        # The firewall answer in /v1/health (Windows only)
        lan = None
        for _ in range(60):
            code, body = http("GET", f"{base}/v1/health", token, timeout=10)
            lan = body.get("lan") if code == 200 else None
            if lan is not None:
                break
            time.sleep(2)
        if WINDOWS:
            v.check(lan is not None, "health-reports-the-firewall-state", json.dumps(lan))
            v.line("FINDING", "what-the-hub-tells-the-customer-about-phones", json.dumps(lan))
        else:
            v.check(lan is None, "health-has-no-lan-entry-off-windows (a Mac's answer is unchanged)")
        # The hub's own announcement, found by a browser bound to the runner's interface
        lan_ips = advertise.local_ipv4s()
        label = advertise.bonjour_label()
        info = asyncio.run(find_with_retries(v, lan_ips[0] if lan_ips else None, f"PrinterPilot Hub ({label})",
                                             "the-real-hubs-announcement-is-found-by-a-browser-on-the-runners-interface", expect_port=port,
                                             expect={"host": f"{label}.local", "port": str(port), "v": "1"}))
        if info is not None and info.parsed_addresses():
            addr = info.parsed_addresses()[0]
            try:
                code, _ = http("GET", f"http://{addr}:{info.port}/v1/health", None, timeout=10)
            except OSError as e:
                code = f"{type(e).__name__}: {e}"
            v.check(code == 401, "the-announced-address-reaches-the-hub-(401-without-a-token)", f"{addr}:{info.port} -> {code}")
        log = (out / "hub.err.txt").read_text(encoding="utf-8", errors="replace")
        v.line("FINDING", "hub-log-lines-about-the-network-and-sleep",
               " | ".join(l.strip() for l in log.splitlines() if any(w in l.lower() for w in ("announcing", "awake", "firewall", "bonjour", "resume")))[:1200])
    finally:
        kill_tree(hub)
        hub_out.close()
        hub_err.close()


SECTIONS = {"lan": sec_lan, "firewall": sec_firewall, "awake": sec_awake, "recycle": sec_recycle, "places": sec_places, "hub": sec_hub}


def main() -> int:
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:                                             # noqa: BLE001
            pass
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("section", choices=[*SECTIONS, "all"])
    ap.add_argument("--out", required=True)
    ap.add_argument("--allow-lan-probes", action="store_true",
                    help="run the sections that announce on, broadcast to and sweep the REAL network, on a machine that is not Windows "
                         "(refused otherwise: a developer's LAN has real printers on it)")
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    failed = False
    for name in (SECTIONS if a.section == "all" else [a.section]):
        v = Verdict(out / f"verdict-{name}.txt")
        v.line("FINDING", f"section-{name}", f"started on {sys.platform}, Python {sys.version.split()[0]}")
        if name in ("lan", "hub") and not WINDOWS and not a.allow_lan_probes:
            skip(v, f"section-{name}", "it announces on, broadcasts to and sweeps the real LAN; run it on the Windows runner "
                 "(or pass --allow-lan-probes knowing what is on your network)")
            continue
        try:
            SECTIONS[name](v, out)
        except Exception as e:                                        # noqa: BLE001 -- a crash is a FAIL with its reason, never a silent stop
            import traceback
            v.line("FAIL", f"section-{name}-crashed", f"{type(e).__name__}: {e}")
            (out / f"crash-{name}.txt").write_text(traceback.format_exc(), encoding="utf-8")
            print(traceback.format_exc(), flush=True)
        failed = failed or v.failed
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
