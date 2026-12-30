"""The hub's CAD kernel and its AppContainer sandbox, proved on a real Windows machine (slice W7). Windows only: off Windows every
section refuses with a one-line FINDING and exits 0, so a developer's Mac never starts a sandbox, a hub or a socket by mistake.

    python -X utf8 scripts/windows_cad_smoke.py <section> --out <folder> --data <folder> [--pack <folder>] [--port 8097]

Sections, each a CI step of its own so one run shows every problem at once:

  pack      the kernel pack built on this runner (``installer/build_cad_kernel_windows.ps1``): python.exe at its top, every file
            matching its index, then INSTALLED through ``kernel_pack.install_bundled`` into ``<data>\\cad-venv`` (copy, deep check, the
            real kernel started and asked for a box, receipt, rename into place), the hub finding it, and a second install doing nothing
  sandbox   what the operating system itself refuses, driven through the very launcher the hub uses (``sandbox.start_windows_child``) with
            ANY program, so what is pinned is what Windows does and not what the lint notices: the child is an AppContainer process; a
            connect to the internet and to this machine's own loopback is refused (each with an unsandboxed CONTROL that succeeds, or a
            finding saying it could not); the user's profile folder cannot be read, listed or written; another job's folder is closed;
            the job's own folder is open; a runaway process count is capped; the whole tree dies with the job; memory is capped
  design    a real hub, started here, with a scripted stand-in for the AI on localhost: a box is designed through POST /v1/ask/design
            INSIDE the sandbox and measured; a script that reads a file in the user's profile is stopped and the hub says so in words; a
            script that imports a network library is refused in words; a script that never ends and one that eats memory are stopped
  refusal   the sandbox cannot be set up -> nothing runs. Four real faults on the real Windows API (a container name Windows refuses; an
            access-list entry that cannot be written; one that silently does not take; a Job Object that cannot be made) and the mesh path:
            each one must come back as ``unavailable`` in a plain sentence, with no child running and no work folder left behind

Every check is one line, ``PASS``, ``FAIL`` or ``FINDING`` and a name, written to ``<out>/verdict-<section>.txt`` and printed. A FAIL makes
the exit code 1. A FINDING is a measurement that is not a failure. Nothing is hidden: raw reports are kept under ``<out>``.

NOT PROVEN HERE, AND SAID SO: that the hub is safe against a script that is deliberately hostile (the threat model is accidents), a hub
running as a different user than the one who installed the kernel, or antivirus behaviour on a customer's PC (the runner has Defender, but
a customer's may be a third-party product that holds files longer).
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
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

BOX_SCRIPT = "from build123d import *\nwith BuildPart() as p:\n    Box(40, 20, 8)\nresult = p.part\n"
LOOP_SCRIPT = "from build123d import *\nwhile True:\n    pass\n"
MEMORY_SCRIPT = "from build123d import *\nbig = bytearray(4_000_000_000)\nresult = Box(1, 1, 1)\n"
SOCKET_SCRIPT = ("import socket\nfrom build123d import *\ns = socket.create_connection(('1.1.1.1', 443), timeout=5)\n"
                 "result = Box(1, 1, 1)\n")


def skip(v: Verdict, name: str, why: str) -> None:
    v.line("FINDING", name, f"skipped: {why}")


# ================================================================================================ what runs INSIDE the sandbox
PROBE = r'''
import json, os, socket, subprocess, sys, time
out, action, args = sys.argv[1], sys.argv[2], sys.argv[3:]
res = {"action": action}
def err(e):
    return {"ok": False, "error": type(e).__name__, "errno": getattr(e, "errno", None), "winerror": getattr(e, "winerror", None),
            "text": str(e)[:200]}
try:
    if action == "identity":
        import ctypes
        from ctypes import wintypes
        k, a = ctypes.WinDLL("kernel32", use_last_error=True), ctypes.WinDLL("advapi32", use_last_error=True)
        k.GetCurrentProcess.restype = ctypes.c_void_p
        a.OpenProcessToken.argtypes = [ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p)]
        tok = ctypes.c_void_p()
        a.OpenProcessToken(ctypes.c_void_p(k.GetCurrentProcess()), 0x8, ctypes.byref(tok))     # TOKEN_QUERY
        flag, n = wintypes.DWORD(0), wintypes.DWORD(0)
        a.GetTokenInformation.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
        ok = a.GetTokenInformation(tok, 29, ctypes.byref(flag), 4, ctypes.byref(n))              # TokenIsAppContainer
        res.update(ok=True, appcontainer=bool(ok and flag.value), cwd=os.getcwd(), userprofile_env=os.environ.get("USERPROFILE"),
                   python=sys.executable)
    elif action == "connect":
        t0 = time.monotonic()
        try:
            socket.create_connection((args[0], int(args[1])), timeout=6).close()
            res.update(ok=True)
        except OSError as e:
            res.update(err(e))
        res["seconds"] = round(time.monotonic() - t0, 2)
    elif action == "read":
        try:
            res.update(ok=True, head=open(args[0], "rb").read(16).decode("latin-1"))
        except OSError as e:
            res.update(err(e))
    elif action == "listdir":
        try:
            res.update(ok=True, count=len(os.listdir(args[0])))
        except OSError as e:
            res.update(err(e))
    elif action == "write":
        try:
            open(args[0], "wb").write(b"written by the sandboxed child")
            res.update(ok=True)
        except OSError as e:
            res.update(err(e))
    elif action in ("spawn", "tree"):
        # Try to start long-lived children. The first attempt decides HOW (null handles, then pipes) and every failure is written down,
        # so "started 0" always comes with the reason and is never read as a pass.
        errors, kids, how = [], [], None
        def start():
            global how
            for mode in ("devnull", "pipe"):
                kw = ({"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, "stdin": subprocess.DEVNULL} if mode == "devnull"
                      else {"stdout": subprocess.PIPE, "stderr": subprocess.PIPE, "stdin": subprocess.PIPE})
                try:
                    p = subprocess.Popen([sys.executable, "-I", "-c", "import time; time.sleep(25 if %r == 'spawn' else 120)" % action], **kw)
                    how = mode
                    return p
                except OSError as e:
                    errors.append({"mode": mode, **err(e)})
            return None
        want = int(args[0]) if action == "spawn" else 1
        for _ in range(want):
            p = start()
            if p is None:
                break
            kids.append(p)
        res.update(ok=True, attempted=want, started=len(kids), mode=how, errors=errors[:4])
        if action == "spawn":
            time.sleep(3)
            res["alive"] = sum(1 for p in kids if p.poll() is None)
            for p in kids:
                p.kill()
        else:
            if kids:
                res.update(grandchild=kids[0].pid, own=os.getpid())
            open(out, "w").write(json.dumps(res))
            time.sleep(120)
    elif action == "alloc":
        try:
            blob = bytearray(int(args[0]) * 1024 * 1024)
            res.update(ok=True, got_mb=len(blob) // (1024 * 1024))
        except MemoryError as e:
            res.update(ok=False, error="MemoryError")
    elif action == "marker":
        open(args[0], "w").write("the child ran")
        res.update(ok=True)
    elif action == "whoami":
        try:
            r = subprocess.run(["whoami", "/all"], capture_output=True, text=True, timeout=20)
            res.update(ok=True, code=r.returncode, text=(r.stdout + r.stderr)[:6000])
        except Exception as e:
            res.update(err(e))
    else:
        res.update(ok=False, error="unknown action")
except BaseException as e:
    res.update(err(e))
open(out, "w").write(json.dumps(res))
'''


# ======================================================================================================================= helpers
def _pack_python(data: Path) -> Path:
    return data / "cad-venv" / "python.exe"


def _env_for(data: Path, out: Path) -> None:
    os.environ["PRINTERPILOT_DATA_DIR"] = str(data)
    os.environ.pop("PRINTERPILOT_CAD_PYTHON", None)
    os.environ["PRINTERPILOT_CONFIG_DIR"] = str(out / "config")
    (out / "config").mkdir(parents=True, exist_ok=True)


def probe_in_box(py: str, work_root: Path, action: str, *args: str, mem_mb: int = 1500, timeout: float = 90.0,
                 box_hook=None) -> tuple[dict, Path]:
    """Run ``PROBE action args`` inside a fresh AppContainer through the hub's own launcher. -> (what it reported, its work folder)."""
    from printerpilot_hub.cad import sandbox as S
    work_root.mkdir(parents=True, exist_ok=True)
    work = Path(os.path.realpath(tempfile.mkdtemp(prefix="probe-", dir=str(work_root))))
    box = S.open_windows_box(py, str(work))                 # before any file goes in
    (work / "probe.py").write_text(PROBE, encoding="utf-8")
    out = work / "probe.json"
    with open(work / "out.log", "wb") as log:
        proc = S.start_windows_child(box, py, [str(work / "probe.py"), str(out), action, *args], log, cpu_s=60, mem_mb=mem_mb)
        if box_hook:
            box_hook(proc, work, out)
        t0 = time.monotonic()
        while proc.poll() is None and time.monotonic() - t0 < timeout:
            time.sleep(0.1)
        timed_out = proc.poll() is None
        if timed_out:
            from printerpilot_hub import hostos
            hostos.kill_process_tree(proc.pid, hostos.SIGKILL, proc)
        from printerpilot_hub import hostos
        hostos.release(proc)
    doc: dict = {}
    try:
        doc = json.loads(out.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        doc = {"ok": None, "error": "no answer", "exit_code": proc.returncode, "timed_out": timed_out,
               "log": (work / "out.log").read_text(encoding="utf-8", errors="replace")[-600:]}
    doc.setdefault("exit_code", proc.returncode)
    return doc, work


def probe_plain(py: str, scratch: Path, action: str, *args: str, timeout: float = 90.0) -> dict:
    """The same probe, NOT sandboxed (the control that shows the thing being refused was possible)."""
    scratch.mkdir(parents=True, exist_ok=True)
    pf = scratch / f"probe-{uuid.uuid4().hex[:6]}.py"
    pf.write_text(PROBE, encoding="utf-8")
    out = scratch / f"{pf.stem}.json"
    subprocess.run([py, "-I", "-B", str(pf), str(out), action, *args], capture_output=True, timeout=timeout, stdin=subprocess.DEVNULL)
    try:
        return json.loads(out.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"ok": None, "error": "no answer"}


def alive(pid: int) -> bool:
    import ctypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenProcess.restype = ctypes.c_void_p
    h = k.OpenProcess(0x1000, False, pid)
    if not h:
        return False
    try:
        code = ctypes.c_ulong()
        k.GetExitCodeProcess(ctypes.c_void_p(h), ctypes.byref(code))
        return code.value == 259
    finally:
        k.CloseHandle(ctypes.c_void_p(h))


def judge_process_cap(sp: dict, cap: int) -> tuple[str, str, str]:
    """(PASS | FAIL | FINDING, name, detail) for the process-count probe. A probe that started NOTHING is never a pass: with a recorded
    reason it is a finding (the container refuses child creation outright, a stronger limit than a count); without one it is a FAIL."""
    started, alive_n, tried = sp.get("started") or 0, sp.get("alive") or 0, sp.get("attempted") or 0
    raw = json.dumps(sp)[:400]
    if not started:
        if sp.get("errors"):
            return "FINDING", "children-cannot-be-started-in-the-box", f"0 of {tried} started; the errors: {json.dumps(sp['errors'])[:600]}"
        return "FAIL", "live-process-count-is-capped", f"0 started and no error recorded: the probe proved nothing ({raw})"
    if alive_n > cap:
        return "FAIL", "live-process-count-is-capped", f"{alive_n} alive, cap {cap}, tried {tried} ({raw})"
    if started >= cap and alive_n < tried:
        return "PASS", "live-process-count-is-capped", f"tried {tried}, {started} started, {alive_n} alive, cap {cap}"
    return "FINDING", "live-process-count-partial", f"tried {tried}, only {started} started and {alive_n} alive: not enough to show a cap ({raw})"


def judge_tree(h: dict) -> tuple[str, str, str]:
    if not h.get("grandchild"):
        return "FINDING", "ending-the-job-ends-the-tree-not-tested", f"the box could not start a grandchild, so there was no tree to end ({json.dumps(h)[:300]})"
    ok = bool(h.get("child_alive_before") and h.get("grandchild_alive_before")) and h.get("child_alive_after") is False and h.get("grandchild_alive_after") is False
    return ("PASS" if ok else "FAIL"), "ending-the-job-ends-the-child-and-what-it-started", json.dumps(h)


def icacls(path: Path) -> str:
    r = subprocess.run(["icacls", str(path)], capture_output=True, text=True, timeout=60)
    return (r.stdout + r.stderr).strip()


# =========================================================================================================== section: pack
def sec_pack(v: Verdict, out: Path, a: argparse.Namespace) -> None:
    from printerpilot_hub import hostos, paths
    from printerpilot_hub.cad import interpreter, kernel_pack as K, schema
    data = Path(a.data)
    _env_for(data, out)
    pack = Path(a.pack)
    v.check(pack.is_dir() and (pack / "python.exe").is_file(), "pack-built-with-python-exe-at-its-top", str(pack))
    v.check((pack / "Lib" / "site-packages" / f"build123d-{schema.KERNEL_PIN}.dist-info").is_dir(), "pack-carries-the-pinned-build123d",
            f"pin {schema.KERNEL_PIN}")
    size_mb = sum(f.stat().st_size for f in pack.rglob("*") if f.is_file()) / 1e6
    v.line("FINDING", "pack-size", f"{size_mb:,.0f} MB unpacked, {sum(1 for f in pack.rglob('*') if f.is_file()):,} files")
    v.check((pack / ".pack" / "files.json").is_file(), "pack-has-its-file-index", "build with -Index")
    v.check((pack / "LICENCES" / "NOTICES.md").is_file() and (pack / "LICENCES" / "SOURCES.md").is_file(), "pack-carries-licence-material")
    t0 = time.monotonic()
    bad = K.check_tree(pack, deep=True, limit=10)
    v.check(not bad, "every-file-matches-the-index", f"{time.monotonic() - t0:.1f} s; {bad[:3]}")
    v.check(K.platform_ok(), "this-machine-is-a-supported-one", f"machine {os.environ.get('PROCESSOR_ARCHITECTURE')}")

    renames = {"n": 0, "busy": 0}
    real_rename = hostos.rename

    def counting_rename(src, dst):
        renames["n"] += 1
        try:
            return real_rename(src, dst)
        except hostos.FileBusy:
            renames["busy"] += 1
            raise
    hostos.rename = counting_rename
    phases: list[tuple[str, float]] = []
    t0 = time.monotonic()
    try:
        outcome = K.install_bundled(pack, lambda ph: phases.append((ph, round(time.monotonic() - t0, 1))))
        v.check(outcome == "installed", "install-bundled-installs-the-pack", f"{outcome} in {time.monotonic() - t0:.0f} s, phases {phases}")
    except K.PackError as e:
        v.line("FAIL", "install-bundled-installs-the-pack", f"{e.kind}: {e.reason} | {e.detail[:800]}")
        return
    finally:
        hostos.rename = real_rename
    v.line("FINDING", "directory-renames", f"{renames['n']} rename call(s), {renames['busy']} met a sharing violation "
           f"(a retry on a busy folder is what 'Defender-safe' means; {K.RENAME_PATIENCE_S:.0f} s of patience)")
    v.check(K.disk_state() == "ready", "disk-state-is-ready", K.disk_state())
    rec = K.read_receipt() or {}
    v.check(rec.get("kernel") == schema.KERNEL_PIN and bool(rec.get("bundle_sha256")), "receipt-written", str(rec)[:200])
    st = K.status()
    v.check(st["ready"] and st["source"] == "pack", "status-says-ready-from-the-pack", str(st))
    py, how = interpreter.resolve()
    v.check(how == "conventional path" and Path(py) == _pack_python(data), "hub-finds-the-pack-by-its-conventional-path", f"{py} ({how})")
    v.check(K.kernel_version_at(py) == schema.KERNEL_PIN, "kernel-version-read-without-starting-it", str(K.kernel_version_at(py)))
    v.check(K.unavailable() is None, "no-unavailable-reason-once-installed")
    t0 = time.monotonic()
    again = K.install_bundled(pack, lambda ph: None, smoke=lambda *x: (_ for _ in ()).throw(AssertionError("tested a kernel that was already installed")))
    v.check(again == "already_current", "installing-the-same-build-again-does-nothing", f"{again} in {time.monotonic() - t0:.0f} s")
    left = sorted(p.name for p in paths.data_dir().iterdir() if p.name.startswith("cad-venv"))
    v.check(left == ["cad-venv"], "no-staging-or-replaced-folder-left-behind", str(left))


# ======================================================================================================== section: sandbox
def sec_sandbox(v: Verdict, out: Path, a: argparse.Namespace) -> None:
    from printerpilot_hub import hostos
    from printerpilot_hub.cad import sandbox as S, winsandbox as W
    data = Path(a.data)
    _env_for(data, out)
    py = str(_pack_python(data))
    if not v.check(Path(py).is_file(), "the-installed-pack-is-there", py):
        return
    root = out / "probes"
    ok, why = S.available()
    v.check(ok, "sandbox-reports-available-on-this-machine", why)
    scratch = out / "plain"

    # --- 1. the container, and the openings in the access lists
    api = W.get_api()
    sid1, sid2 = api.container_sid(W.CONTAINER_NAME), api.container_sid(W.CONTAINER_NAME)
    v.check(sid1.startswith("S-1-15-2-") and sid1 == sid2, "appcontainer-profile-made-and-found-again", sid1)
    ident, work = probe_in_box(py, root, "identity")
    v.line("FINDING", "identity-raw", json.dumps(ident))
    v.check(ident.get("ok") and ident.get("appcontainer") is True, "the-child-is-an-appcontainer-process", json.dumps(ident)[:300])
    plain_ident = probe_plain(py, scratch, "identity")
    v.check(plain_ident.get("appcontainer") is False, "control-the-same-program-unsandboxed-is-not", json.dumps(plain_ident)[:200])
    v.check(Path(ident.get("python", "")) == Path(py) or Path(ident.get("python", "")).resolve() == Path(py).resolve(), "child-runs-the-packs-own-python",
            str(ident.get("python")))
    v.line("FINDING", "child-sees-userprofile-as", f"{ident.get('userprofile_env')!r} (the hub scrubs it to the work folder)")
    (out / "icacls-pack-root.txt").write_text(icacls(data / "cad-venv"), encoding="utf-8")
    (out / "icacls-work-folder.txt").write_text(icacls(work), encoding="utf-8")
    sidtail = sid1.split("-")[-1]
    v.check(sidtail in (out / "icacls-pack-root.txt").read_text(encoding="utf-8", errors="replace") or "S-1-15-2" in
            (out / "icacls-pack-root.txt").read_text(encoding="utf-8", errors="replace"), "icacls-shows-the-container-on-the-pack-root",
            "see icacls-pack-root.txt")
    wi, _ = probe_in_box(py, root, "whoami")
    (out / "whoami-in-the-box.txt").write_text(json.dumps(wi, indent=1), encoding="utf-8")
    v.line("FINDING", "whoami-in-the-box", f"ok={wi.get('ok')} code={wi.get('code')} (full text in whoami-in-the-box.txt)")

    # --- 2. no network
    host_ip, port = "1.1.1.1", 443
    net, _ = probe_in_box(py, root, "connect", host_ip, str(port))
    ctl = probe_plain(py, scratch, "connect", host_ip, str(port))
    v.check(net.get("ok") is False, "internet-connect-refused-in-the-sandbox", json.dumps(net)[:300])
    if ctl.get("ok"):
        v.check(True, "control-internet-connect-works-unsandboxed", f"{ctl.get('seconds')} s")
    else:
        v.line("FINDING", "control-internet-connect-unsandboxed", f"also failed ({json.dumps(ctl)[:200]}): this runner has no outbound access, "
               "so the internet check above shows nothing; the loopback check below does")
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(8)
    lport = srv.getsockname()[1]
    stop = threading.Event()

    def accept_loop():
        srv.settimeout(0.5)
        while not stop.is_set():
            try:
                c, _ = srv.accept()
                c.close()
            except OSError:
                pass
    threading.Thread(target=accept_loop, daemon=True).start()
    try:
        lb_ctl = probe_plain(py, scratch, "connect", "127.0.0.1", str(lport))
        lb, _ = probe_in_box(py, root, "connect", "127.0.0.1", str(lport))
        v.check(lb_ctl.get("ok") is True, "control-loopback-connect-works-unsandboxed", json.dumps(lb_ctl)[:200])
        v.check(lb.get("ok") is False, "loopback-connect-refused-in-the-sandbox", json.dumps(lb)[:300])
    finally:
        stop.set()
        srv.close()

    # --- 3. the user's files
    home = Path(os.environ["USERPROFILE"])
    canary = home / f"pp-w7-canary-{uuid.uuid4().hex[:8]}.txt"
    canary.write_text("this file belongs to the user, not to a generated design", encoding="utf-8")
    other = root / f"other-job-{uuid.uuid4().hex[:6]}"
    other.mkdir(parents=True, exist_ok=True)
    (other / "secret.txt").write_text("another design's file", encoding="utf-8")
    victim = home / f"pp-w7-should-not-exist-{uuid.uuid4().hex[:6]}.txt"
    try:
        c_ok = probe_plain(py, scratch, "read", str(canary))
        v.check(c_ok.get("ok") is True, "control-profile-file-readable-unsandboxed", json.dumps(c_ok)[:200])
        r, _ = probe_in_box(py, root, "read", str(canary))
        v.check(r.get("ok") is False and (r.get("errno") in (13, 2) or r.get("winerror") in (5, 3)), "profile-file-cannot-be-read", json.dumps(r)[:300])
        r, _ = probe_in_box(py, root, "listdir", str(home))
        v.check(r.get("ok") is False, "profile-folder-cannot-be-listed", json.dumps(r)[:300])
        r, _ = probe_in_box(py, root, "write", str(victim))
        v.check(r.get("ok") is False and not victim.exists(), "profile-folder-cannot-be-written", json.dumps(r)[:300])
        r, _ = probe_in_box(py, root, "read", str(other / "secret.txt"))
        v.check(r.get("ok") is False, "another-jobs-folder-is-closed", json.dumps(r)[:300])
        r, _ = probe_in_box(py, root, "write", str(root / "beside-the-work-folder.txt"))
        v.check(r.get("ok") is False and not (root / "beside-the-work-folder.txt").exists(), "cannot-write-beside-its-own-work-folder", json.dumps(r)[:300])
        # the probe writes relative to its cwd, which is the work folder
        w2, work3 = probe_in_box(py, root, "write", "from-inside.bin")
        v.check(w2.get("ok") is True and (work3 / "from-inside.bin").is_file() and (work3 / "from-inside.bin").read_bytes().startswith(b"written"),
                "own-work-folder-is-open-and-the-hub-reads-what-was-written", json.dumps(w2)[:200])
        r, _ = probe_in_box(py, root, "read", r"C:\Windows\win.ini")
        v.line("FINDING", "system-file-readable-in-the-sandbox", f"{r.get('ok')} (ALL APPLICATION PACKAGES may read C:\\Windows; it is not user data)")
    finally:
        canary.unlink(missing_ok=True)
        victim.unlink(missing_ok=True)

    # --- 4. limits from outside
    sp, _ = probe_in_box(py, root, "spawn", "20", timeout=120)
    v.line("FINDING", "process-cap-raw", json.dumps(sp))
    ctl = probe_plain(py, scratch, "spawn", "20", timeout=120)
    v.check(ctl.get("started") == 20 and ctl.get("alive") == 20, "control-the-probe-can-start-20-children-unsandboxed", json.dumps(ctl)[:300])
    kind, name, detail = judge_process_cap(sp, W.MAX_LIVE_PROCESSES)
    v.line(kind, name, detail)

    holder: dict = {}

    def kill_after(proc, work, outp):
        for _ in range(100):                        # the probe reports its grandchild, then sleeps
            if outp.exists():
                break
            time.sleep(0.1)
        time.sleep(0.3)
        try:
            d = json.loads(outp.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            holder["error"] = "the child never reported"
            return
        holder.update(d)
        if not d.get("grandchild"):
            return
        holder["child_alive_before"] = alive(proc.pid)
        holder["grandchild_alive_before"] = alive(d["grandchild"])
        hostos.kill_process_tree(proc.pid, hostos.SIGKILL, proc)
        time.sleep(1.5)
        holder["child_alive_after"] = alive(proc.pid)
        holder["grandchild_alive_after"] = alive(d["grandchild"])
    probe_in_box(py, root, "tree", box_hook=kill_after, timeout=30)
    v.line("FINDING", "tree-raw", json.dumps(holder))
    v.line(*judge_tree(holder))

    t0 = time.monotonic()
    al, _ = probe_in_box(py, root, "alloc", "3000", mem_mb=1200, timeout=60)
    v.line("FINDING", "memory-cap-raw", f"{json.dumps(al)} in {time.monotonic() - t0:.1f} s")
    v.check(al.get("ok") is not True, "memory-beyond-the-cap-is-refused", json.dumps(al)[:300])
    small, _ = probe_in_box(py, root, "alloc", "100", mem_mb=1200)
    v.check(small.get("ok") is True, "control-memory-inside-the-cap-is-fine", json.dumps(small)[:200])


# =========================================================================================================== section: design
def write_fake_profiles(root: Path) -> None:
    """One vendor ("Acme") with one machine model ("Acme Box") whose bed is 300 x 300 x 300 mm: the smallest tree the hub's profile reader
    accepts, so the hub knows a bed size without Orca being installed. Written to the same layout as slicer_helpers.make_profiles."""
    def put(path: Path, doc: dict) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(doc, indent=1), encoding="utf-8")
    put(root / "Acme.json", {"name": "Acme", "version": "02.04.00.10",
                             "machine_model_list": [{"name": "Acme Box", "sub_path": "machine/Acme Box.json"}],
                             "machine_list": [{"name": "Acme Box (0.4 nozzle)", "sub_path": "machine/Acme Box (0.4 nozzle).json"}],
                             "process_list": [], "filament_list": []})
    put(root / "Acme" / "machine" / "Acme Box (0.4 nozzle).json", {
        "type": "machine", "name": "Acme Box (0.4 nozzle)", "from": "system", "instantiation": "true", "printer_model": "Acme Box",
        "printer_variant": "0.4", "nozzle_diameter": ["0.4"], "printable_area": ["0x0", "300x0", "300x300", "0x300"],
        "printable_height": "300"})


class FakeLlm:
    """A stand-in for the AI on localhost: it answers by the marker in the customer's request. It is the only 'model' the runner has."""

    def __init__(self, scripts: dict[str, str]):
        self.scripts, self.calls, self.port = scripts, [], 0
        self._loop = None
        self._ready = threading.Event()

    def start(self) -> None:
        import asyncio
        from aiohttp import web

        async def chat(request):
            body = await request.json()
            msgs = body.get("messages") or []
            text = " ".join(str(m.get("content")) for m in msgs)
            self.calls.append(text[:120])
            if "You design 3D-printable parts" in text:
                for marker, script in self.scripts.items():
                    if marker in text:
                        content = json.dumps({"title": f"Design {marker}", "summary": "made by the stand-in", "pieces": 1,
                                              "script": script, "questions": []})
                        break
                else:
                    content = json.dumps({"title": "none", "summary": "", "pieces": 1, "script": "", "questions": []})
            else:                                   # the catalogue fallback asks too: nothing fits
                content = json.dumps({"edits": [], "rationale": "", "confidence": "low", "refused": "Nothing in the catalogue fits."})
            return web.json_response({"choices": [{"message": {"content": content}}]})

        async def main():
            app = web.Application()
            app.router.add_post("/v1/chat/completions", chat)
            runner = web.AppRunner(app)
            await runner.setup()
            site = web.TCPSite(runner, "127.0.0.1", 0)
            await site.start()
            self.port = site._server.sockets[0].getsockname()[1]
            self._ready.set()
            await asyncio.Event().wait()

        def run():
            self._loop = asyncio.new_event_loop()
            self._loop.run_until_complete(main())
        threading.Thread(target=run, daemon=True).start()
        if not self._ready.wait(20):
            raise RuntimeError("the stand-in AI did not start")


def sec_design(v: Verdict, out: Path, a: argparse.Namespace) -> None:
    from printerpilot_hub.cad import sandbox as S
    data = Path(a.data)
    _env_for(data, out)
    py = str(_pack_python(data))
    if not v.check(Path(py).is_file(), "the-installed-pack-is-there", py):
        return
    home = Path(os.environ["USERPROFILE"])
    canary = home / f"pp-w7-design-canary-{uuid.uuid4().hex[:8]}.step"
    made = subprocess.run([py, "-I", "-B", "-c", "import sys; from build123d import Box, export_step; export_step(Box(5, 5, 5), sys.argv[1])",
                           str(canary)], capture_output=True, text=True, timeout=300)
    v.check(made.returncode == 0 and canary.is_file(), "a-real-step-file-made-in-the-users-profile", (made.stderr or "")[-300:])
    read_script = (f"from build123d import *\nresult = import_step(r'{canary}')\n")
    ctl = subprocess.run([py, "-I", "-B", "-c", f"from build123d import *; s = import_step(r'{canary}'); print('volume', s.volume)"],
                         capture_output=True, text=True, timeout=300)
    v.check(ctl.returncode == 0 and "volume" in ctl.stdout, "control-the-same-read-works-unsandboxed", (ctl.stdout + ctl.stderr)[-200:])

    # A FAKE printer whose bed the hub can read: a one-machine profile tree standing in for Orca's, and one entry in the scratch
    # printers.json. Its host is a loopback port nothing listens on, so no network printer is ever touched.
    profiles = out / "fake-orca-profiles"
    write_fake_profiles(profiles)
    scratch_cfg = out / "hub-home" / "config"
    scratch_cfg.mkdir(parents=True, exist_ok=True)
    (scratch_cfg / "printers.json").write_text(json.dumps({"printers": [
        {"id": "boxy", "name": "Boxy", "family": "moonraker", "brand": "Acme", "model": "Box", "host": "127.0.0.1:9", "colour": "#888"}]}),
        encoding="utf-8")
    llm = FakeLlm({"MAKE-BOX": BOX_SCRIPT, "READ-HOME": read_script, "USE-SOCKET": SOCKET_SCRIPT})
    llm.start()
    scratch = out / "hub-home"
    dirs = {n: scratch / n for n in ("config", "claude", "folder")}
    for d in dirs.values():
        d.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, "PRINTERPILOT_DATA_DIR": str(data), "PRINTERPILOT_CONFIG_DIR": str(dirs["config"]),
           "PRINTERPILOT_CLAUDE_DIR": str(dirs["claude"]), "PRINTERPILOT_FOLDER_DIR": str(dirs["folder"]),
           "PRINTERPILOT_NO_AI_AUTOSETUP": "1", "PRINTERPILOT_NO_HMS_LOOKUP": "1", "PRINTERPILOT_ORCA_PROFILES": str(profiles)}
    for k in ("PRINTERPILOT_RELAY_URL", "PRINTERPILOT_CAD_PYTHON", "PYTHONUTF8"):
        env.pop(k, None)
    tok_run = subprocess.run([sys.executable, "-X", "utf8", "-m", "printerpilot_hub", "pair-app", "--label", "ci", "--scratch"],
                             env=env, capture_output=True, text=True, encoding="utf-8", cwd=str(HUB_DIR))
    token = (tok_run.stdout.strip().splitlines() or [""])[-1].strip()
    if not v.check(tok_run.returncode == 0 and bool(token), "scratch-token-minted", tok_run.stderr.strip()[:200]):
        return
    base = f"http://127.0.0.1:{a.port}"
    hub_out, hub_err = (out / "hub.out.txt").open("wb"), (out / "hub.err.txt").open("wb")
    hub = subprocess.Popen([sys.executable, "-m", "printerpilot_hub", "run", "--host", "127.0.0.1", "--port", str(a.port)],
                           env=env, stdout=hub_out, stderr=hub_err, cwd=str(HUB_DIR), stdin=subprocess.DEVNULL)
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
        if not v.check(up, "hub-started-and-answers-health"):
            return
        code, health = http("GET", f"{base}/v1/health", token)
        cad = (health or {}).get("cad") or {}
        v.line("FINDING", "health-cad-block", json.dumps(cad)[:400])
        code, kern = http("GET", f"{base}/v1/cad/kernel", token)
        v.check(code == 200 and kern.get("ready") is True and kern.get("source") == "pack", "hub-reports-the-pack-as-its-design-engine", json.dumps(kern)[:300])
        code, put = http("PUT", f"{base}/v1/llm/providers/standin", token,
                         {"kind": "openai_compatible", "model": "standin-1", "base_url": f"http://127.0.0.1:{llm.port}/v1", "default": True})
        v.check(code == 200, "stand-in-ai-registered-with-the-hub", f"HTTP {code} {json.dumps(put)[:200]}")

        t0 = time.monotonic()
        code, made_ = http("POST", f"{base}/v1/ask/design", token, {"request": "MAKE-BOX a box 40 by 20 by 8", "printer": "boxy"}, timeout=300)
        secs = time.monotonic() - t0
        v.line("FINDING", "box-through-the-hub-raw", f"HTTP {code} in {secs:.1f} s: {json.dumps(made_)[:600]}")
        dims = made_.get("dimensions_mm")
        v.check(code == 201 and made_.get("created") is True and made_.get("route") == "generated", "a-design-is-built-through-the-hub-route-in-the-sandbox",
                f"HTTP {code} route {made_.get('route')} message {made_.get('message')!r}")
        v.check(dims is not None and [round(d) for d in dims] == [40, 20, 8] and made_.get("ready") is True, "the-built-part-was-measured-and-passed-the-checks", f"{dims}")
        v.check(bool(((made_.get("files") or {}).get("stl"))), "an-stl-exists-for-the-design", json.dumps(made_.get("files"))[:200])
        before = http("GET", f"{base}/v1/cad/designs", token)[1]
        n_before = len(before) if isinstance(before, list) else len((before or {}).get("designs", []))

        code, rd = http("POST", f"{base}/v1/ask/design", token, {"request": "READ-HOME read the user's file", "printer": "boxy"}, timeout=300)
        msg = json.dumps(rd)
        v.line("FINDING", "read-home-raw", f"HTTP {code}: {msg[:800]}")
        v.check(code in (200, 201) and rd.get("created") is False, "a-script-that-reads-the-profile-folder-builds-nothing", f"HTTP {code}")
        v.check("Traceback" not in msg and ("stopped with an error" in msg or "could not" in msg.lower() or "problem" in msg.lower()),
                "the-hub-says-so-in-words-not-a-traceback", msg[:300])

        code, sk = http("POST", f"{base}/v1/ask/design", token, {"request": "USE-SOCKET talk to the internet", "printer": "boxy"}, timeout=300)
        msg2 = json.dumps(sk)
        v.check(sk.get("created") is False and "imports 'socket'" in msg2, "a-script-that-imports-a-network-library-is-refused-in-words",
                f"(this is the lint layer, not the operating system) {msg2[:300]}")
        after = http("GET", f"{base}/v1/cad/designs", token)[1]
        n_after = len(after) if isinstance(after, list) else len((after or {}).get("designs", []))
        v.check(n_after == n_before, "the-refused-scripts-stored-nothing", f"{n_before} -> {n_after}")
    finally:
        kill_tree(hub)
        hub_out.close()
        hub_err.close()
        canary.unlink(missing_ok=True)

    # The two limits that need no model: a script that never ends and one that eats memory (run directly, with short limits).
    work_root = out / "design-work"
    r = S.run_script(LOOP_SCRIPT, python=py, work_root=work_root, wall_s=8, cpu_s=30)
    v.check(not r.ok and r.kind == "timeout" and "8 seconds" in r.reason, "a-script-that-never-ends-is-stopped-in-words", f"{r.kind}: {r.reason}")
    r = S.run_script(MEMORY_SCRIPT, python=py, work_root=work_root, wall_s=60, cpu_s=60, mem_mb=2000)
    v.check(not r.ok and r.kind in ("memory", "crash"), "a-script-that-eats-memory-is-stopped", f"{r.kind}: {r.reason} (peak {r.peak_mb:.0f} MB)")
    v.line("FINDING", "memory-verdict", f"kind={r.kind}; 'memory' means reported in words, 'crash' means the job killed it without an answer")
    r = S.run_script(BOX_SCRIPT, python=py, work_root=work_root)
    v.check(r.ok and r.info.get("size_mm") == [40.0, 20.0, 8.0], "direct-run-of-the-box-script", f"{r.kind} {r.reason} {r.info}")
    v.line("FINDING", "box-resources", f"{r.seconds} s wall, peak {r.peak_mb:.0f} MB committed (the Mac measured 640-900 MB resident for real designs)")
    r.cleanup()
    left = sorted(p.name for p in work_root.iterdir()) if work_root.exists() else []
    v.check(not left, "no-work-folder-left-behind", str(left))


# ========================================================================================================== section: refusal
def sec_refusal(v: Verdict, out: Path, a: argparse.Namespace) -> None:
    from printerpilot_hub import hostos
    from printerpilot_hub.cad import mesh_sandbox as MS, sandbox as S, winsandbox as W
    data = Path(a.data)
    _env_for(data, out)
    py = str(_pack_python(data))
    if not v.check(Path(py).is_file(), "the-installed-pack-is-there", py):
        return
    root = out / "refusal-work"
    started = {"n": 0}
    real_spawn, real_popen, real_grant, real_name = W._RealApi.spawn, hostos.popen, W._RealApi.grant, W.CONTAINER_NAME
    real_create_job = hostos._WinApi.create_job

    def tripwire_spawn(self, *x, **k):
        started["n"] += 1
        raise AssertionError("a child was started although the sandbox could not be set up")

    def tripwire_popen(*x, **k):
        started["n"] += 1
        raise AssertionError("the UNSANDBOXED start was used")

    def check_refused(label: str, r) -> None:
        v.check(not r.ok and r.kind == "unavailable" and r.reason == W.UNAVAILABLE, f"{label}: refused in one plain sentence",
                f"{r.kind}: {r.reason} | detail: {r.detail[:200]}")
        v.check(started["n"] == 0, f"{label}: no child was started")
        v.check(not (root.exists() and any(root.iterdir())), f"{label}: no work folder left behind", str(sorted(p.name for p in root.iterdir())) if root.exists() else "")

    hostos.popen = tripwire_popen                                  # only ever a TRIPWIRE: the refusal must never reach an unsandboxed start
    try:
        # 1. Windows itself refuses the container (an invalid name), on the real API
        W.CONTAINER_NAME = "this name is not allowed because it has spaces and is far longer than the sixty four characters Windows accepts"
        W._RealApi.spawn = tripwire_spawn
        check_refused("windows-refuses-the-container", S.run_script(BOX_SCRIPT, python=py, work_root=root))
        mesh = MS.run_mesh_job({"op": "info"}, {}, work_root=root, python=py)
        v.check(not mesh.ok and mesh.kind == "unavailable" and "so nothing was run" in mesh.reason, "windows-refuses-the-container: mesh work refuses too", f"{mesh.kind}: {mesh.reason}")
        W.CONTAINER_NAME = real_name

        # 2. an access-list entry cannot be written
        def failing_grant(self, path, sid, mode):
            raise OSError(5, "Access is denied (injected)")
        W._RealApi.grant = failing_grant
        check_refused("access-list-entry-cannot-be-written", S.run_script(BOX_SCRIPT, python=py, work_root=root))

        # 3. an access-list entry that reports success and does not take
        W._RealApi.grant = lambda self, path, sid, mode: None
        # (the pack root already carries the container's entry from the earlier sections, so the work folder is what is checked)
        check_refused("access-list-entry-does-not-take", S.run_script(BOX_SCRIPT, python=py, work_root=root))
        W._RealApi.grant = real_grant

        # 4. the Job Object cannot be made: the child is created suspended and must be killed WITHOUT ever running
        def failing_job(self, **k):
            raise OSError(1455, "The paging file is too small (injected)")
        W._RealApi.spawn = real_spawn
        hostos._WinApi.create_job = failing_job
        marker = out / "refusal-marker.txt"
        work = Path(os.path.realpath(tempfile.mkdtemp(prefix="nojob-", dir=str(root))))
        box = S.open_windows_box(py, str(work))
        (work / "probe.py").write_text(PROBE, encoding="utf-8")
        mark_in_work = work / "child-ran.txt"
        refused = False
        try:
            with open(work / "out.log", "wb") as log:
                S.start_windows_child(box, py, [str(work / "probe.py"), str(work / "probe.json"), "marker", str(mark_in_work)], log, cpu_s=30, mem_mb=1500)
        except W.SandboxUnavailable as e:
            refused = e.reason == W.UNAVAILABLE
            v.line("FINDING", "no-job-detail", e.detail)
        hostos._WinApi.create_job = real_create_job
        time.sleep(3)
        v.check(refused, "job-object-cannot-be-made: the start is refused in one plain sentence")
        v.check(not mark_in_work.exists() and not (work / "probe.json").exists(), "job-object-cannot-be-made: the suspended child never ran")
        shutil.rmtree(work, ignore_errors=True)
    finally:
        hostos.popen, W._RealApi.spawn, W._RealApi.grant, W.CONTAINER_NAME = real_popen, real_spawn, real_grant, real_name
        hostos._WinApi.create_job = real_create_job


SECTIONS = {"pack": sec_pack, "sandbox": sec_sandbox, "design": sec_design, "refusal": sec_refusal}


def main() -> int:
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:                                             # noqa: BLE001
            pass
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("section", choices=[*SECTIONS, "all"])
    ap.add_argument("--out", required=True)
    ap.add_argument("--data", required=True, help="the scratch data folder the pack is installed into (<data>\\cad-venv)")
    ap.add_argument("--pack", default="", help="the folder build_cad_kernel_windows.ps1 made (section pack)")
    ap.add_argument("--port", type=int, default=8097)
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    failed = False
    for name in (SECTIONS if a.section == "all" else [a.section]):
        v = Verdict(out / f"verdict-{name}.txt")
        v.line("FINDING", f"section-{name}", f"started on {sys.platform}, Python {sys.version.split()[0]}")
        if not WINDOWS:
            skip(v, f"section-{name}", "it makes an AppContainer, starts programs inside it and (design) starts a hub; run it on the Windows runner")
            continue
        try:
            SECTIONS[name](v, out, a)
        except Exception as e:                                        # noqa: BLE001 -- a crash is a FAIL with its reason, never a silent stop
            import traceback
            v.line("FAIL", f"section-{name}-crashed", f"{type(e).__name__}: {e}")
            (out / f"crash-{name}.txt").write_text(traceback.format_exc(), encoding="utf-8")
            print(traceback.format_exc(), flush=True)
        failed = failed or v.failed
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
