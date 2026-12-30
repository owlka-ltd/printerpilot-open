"""The PrinterPilot for Windows installer, proved on a real Windows machine (slice W5). Run by the Windows CI job, one section per step.

    python -X utf8 scripts/windows_installer_smoke.py <section> --out <folder> [--installer PATH] [--expect-hub-version V] ...

Sections, in the order the job runs them (each reads and writes ``<out>/state.json``, so a later step knows what an earlier one did):

  install    silent install (``/S /NOHUBSTART``) of the FIRST build; the files, the registry entry, the hub's own import of itself, every
             file checked against MANIFEST.json, the hub NOT running yet; then the customer's data is seeded (sentinel files in config,
             data and Documents, and a Credential Manager entry) for the uninstall step to look for
  task       the log-on task read back with ``schtasks /Query /XML``: least privilege (``/RL LIMITED``), a log-on trigger, restart on
             failure, no time limit, the program and arguments, who it runs as
  run        ``schtasks /Run`` and nothing else: the hub comes up, ``GET /v1/health`` answers 200 with a token and 401 without, the
             hub runs without a console window, the relay is off in this build; a canary file is dropped into the installed hub
  upgrade    the SECOND build (a bumped hub version AND a bumped app version) installed silently OVER THE RUNNING HUB: the old hub
             process is gone, a new one answers on the new version, the canary is gone (the old folder was replaced, not merged), his
             token still works, his sentinels are byte-identical, still exactly one task, still exactly one hub
  desktop    the installed desktop app is started and pairs itself with the hub on this machine (the same-machine token), then that
             token is used against the hub; a screenshot is kept
  uninstall  ``uninstall.exe /S``: the task, the hub, the app and the uninstaller are gone, and his data is LEFT, checked file by file

Every check is one line, ``PASS``, ``FAIL`` or ``FINDING`` and a name, written to ``<out>/verdict-<section>.txt`` and printed. A FAIL makes
the exit code 1; a FINDING is a measurement that is not a failure. Raw output is kept under ``<out>``.

These sections INSTALL SOFTWARE, START A SERVER AND WRITE TO %LOCALAPPDATA%. On anything but Windows they refuse and say so (exit 0),
because nothing here may run on a developer's Mac. The pure functions (the task-XML check, the tree snapshot and its comparison) are
unit-tested on the Mac in hub/tests/test_windows_installer.py.

NOT PROVEN HERE, AND SAID SO:
  * an install from a standard (non-administrator) account: the runner's user is an administrator, so "no administrator" is shown
    only by the installer asking for none (installMode currentUser), not by a standard user installing it;
  * a true log-on: ``schtasks /Run`` starts the same task, but no one signs in on the runner;
  * the uninstaller's on-screen words (a silent uninstall shows none); they are checked in the installer's source;
  * SmartScreen and Defender. THE INSTALLER IS UNSIGNED AND IS NOT SHIPPABLE UNSIGNED.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path, PureWindowsPath

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from windows_orca_smoke import Verdict, http, kill_tree  # noqa: E402  (the PASS / FAIL / FINDING writer and a small HTTP client)

WINDOWS = sys.platform == "win32"
TASK_NAME = "PrinterPilot Hub"
PORT = 8095
BASE = f"http://127.0.0.1:{PORT}"
APP_LABEL = "PrinterPilot desktop"          # desktop/src-tauri/src/enrol.rs LABEL
SENTINEL_CRED = "PrinterPilotW5Sentinel"
UNINSTALL_KEY = r"HKCU\Software\Microsoft\Windows\CurrentVersion\Uninstall\PrinterPilot"
NS = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}
TRANSIENT_SUFFIXES = ("-wal", "-shm", "-journal", ".tmp")
UNSIGNED_NOTE = ("this installer is UNSIGNED and is NOT SHIPPABLE unsigned: SmartScreen and Defender treat an unsigned installer as "
                 "suspect, so a real PC-only household needs the signed build. A green run does not mean otherwise.")
SIGN_STATUS_PS = ("$s = Get-AuthenticodeSignature -LiteralPath '@PATH@'; "
                  "[string]$s.Status + '|' + $(if ($s.SignerCertificate) { [string]$s.SignerCertificate.Subject } else { '' })")


def signature_note(status: str, subject: str = "") -> tuple[bool, str]:
    """(signed, words) for an installer whose Get-AuthenticodeSignature Status and signer Subject are given. Only a Status of exactly
    ``Valid`` is called signed, and then the UNSIGNED / NOT SHIPPABLE wording is NOT used; anything else (NotSigned, HashMismatch, empty
    because the read failed) keeps it."""
    status = (status or "").strip()
    if status == "Valid":
        return True, (f"this installer is SIGNED: signature Valid, signer {subject.strip() or '(subject not read)'}. SmartScreen reputation "
                      "is not shown by a runner.")
    return False, f"signature status {status or 'unreadable'}: {UNSIGNED_NOTE}"


def installer_signature_note(installer: Path) -> tuple[bool, str]:
    code, text = powershell(SIGN_STATUS_PS.replace("@PATH@", str(installer).replace("'", "''")))
    status, _, subject = text.strip().partition("|")
    return signature_note(status if code == 0 else "", subject)


# ============================================================================================== pure helpers (unit-tested on the Mac)
def decode_console(raw: bytes) -> str:
    """Text from a Windows program's output: UTF-16 if it has a byte-order mark, else UTF-8, else the bytes as latin-1."""
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16", errors="replace")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("latin-1")


def parse_task_xml(text: str) -> ET.Element:
    """The root of a task definition, whatever encoding the declaration claims (the text is already decoded)."""
    return ET.fromstring(re.sub(r"^\s*<\?xml[^>]*\?>", "", text.lstrip("﻿")).strip())


def _t(root: ET.Element, path: str) -> str | None:
    el = root.find(path, NS)
    return el.text.strip() if el is not None and el.text else None


def check_task_xml(text: str, install_dir: str, user: str, port: int = PORT) -> list[tuple[bool, str, str]]:
    """What the registered task must say. Returns (ok, name, detail) rows; the caller prints them."""
    rows: list[tuple[bool, str, str]] = []

    def add(ok: bool, name: str, detail: str) -> None:
        rows.append((bool(ok), name, detail))

    try:
        root = parse_task_xml(text)
    except ET.ParseError as e:
        return [(False, "task-xml-parses", f"{e}")]
    add(True, "task-xml-parses", "")
    # Task Scheduler's export OMITS an element that has its default value (run 40354909511: no RunLevel, no AllowStartOnDemand, no Enabled, for a
    # task registered from XML that says LeastPrivilege / true / true). The schema defaults are LeastPrivilege and true, so absent means the default.
    run_level = _t(root, "t:Principals/t:Principal/t:RunLevel")
    effective = run_level or "LeastPrivilege"
    add(effective == "LeastPrivilege", "task-runs-with-ordinary-rights (/RL LIMITED)",
        f"RunLevel={run_level!r}" + (" (absent in the export = the default, LeastPrivilege)" if run_level is None else ""))
    add(effective != "HighestAvailable", "task-does-not-ask-for-elevation", f"RunLevel={run_level!r}")
    logon = _t(root, "t:Principals/t:Principal/t:LogonType")
    add(logon == "InteractiveToken", "task-runs-as-the-signed-in-user", f"LogonType={logon!r}")
    trig = root.find("t:Triggers/t:LogonTrigger", NS)
    add(trig is not None, "task-starts-at-log-on", "LogonTrigger present" if trig is not None else "no LogonTrigger")
    trig_user = _t(root, "t:Triggers/t:LogonTrigger/t:UserId") or ""
    # The scheduler may hand the user back as a SID; either that or the name is right, but it must be ONE user, not "any user".
    add(bool(trig_user) and (trig_user.lower() == user.lower() or trig_user.upper().startswith("S-1-5-")), "task-is-for-this-user-only",
        f"trigger UserId={trig_user!r}, installing user={user!r}")
    interval, count = _t(root, "t:Settings/t:RestartOnFailure/t:Interval"), _t(root, "t:Settings/t:RestartOnFailure/t:Count")
    add(bool(interval) and bool(count) and count.isdigit() and int(count) >= 1, "task-restarts-on-failure", f"Interval={interval!r} Count={count!r}")
    add(_t(root, "t:Settings/t:ExecutionTimeLimit") == "PT0S", "task-has-no-time-limit", f"ExecutionTimeLimit={_t(root, 't:Settings/t:ExecutionTimeLimit')!r}")
    on_demand = _t(root, "t:Settings/t:AllowStartOnDemand")
    add(on_demand in (None, "true"), "task-can-be-run-on-demand (schtasks /Run)",
        f"AllowStartOnDemand={on_demand!r}" + (" (absent in the export = the default, true)" if on_demand is None else ""))
    add(_t(root, "t:Settings/t:MultipleInstancesPolicy") == "IgnoreNew", "task-never-starts-a-second-hub", f"{_t(root, 't:Settings/t:MultipleInstancesPolicy')!r}")
    add(_t(root, "t:Settings/t:DisallowStartIfOnBatteries") == "false", "task-starts-on-battery", "")
    add(_t(root, "t:Settings/t:Enabled") != "false", "task-is-enabled", f"Enabled={_t(root, 't:Settings/t:Enabled')!r}")
    cmd = _t(root, "t:Actions/t:Exec/t:Command") or ""
    want = str(PureWindowsPath(install_dir) / "hub" / "python" / "pythonw.exe")
    add(cmd.strip('"').lower() == want.lower(), "task-runs-the-installed-windowless-python", f"Command={cmd!r}, expected {want!r}")
    args = _t(root, "t:Actions/t:Exec/t:Arguments") or ""
    add("run_hub.py" in args and f"--port {port}" in args and " run " in f" {args} ", "task-runs-the-hub-launcher-on-the-hub-port", f"Arguments={args!r}")
    add("-X utf8" in args, "task-starts-python-in-utf8-mode", f"Arguments={args!r}")
    workdir = _t(root, "t:Actions/t:Exec/t:WorkingDirectory") or ""
    add(workdir.lower().startswith(str(PureWindowsPath(install_dir)).lower()), "task-works-inside-the-install-folder", f"WorkingDirectory={workdir!r}")
    return rows


def launcher_command(install_dir: str, port: int = PORT) -> list[str]:
    """The task's own command line, as an argument list: what the runner falls back to when the task cannot start the hub."""
    root = PureWindowsPath(install_dir) / "hub"
    return [str(root / "python" / "pythonw.exe"), "-I", "-X", "utf8", str(root / "bin" / "run_hub.py"), "run", "--port", str(port)]


def parse_stop_log(text: str) -> dict:
    """What stop-hub.ps1 wrote in ONE run: how many hub processes it found running, and whether it ended clean."""
    m = re.findall(r"hub processes running: (\d+)", text)
    return {"saw_running": int(m[-1]) if m else None, "clean": "stop-hub: the hub is not running" in text,
            "failed": "stop-hub: FAILED" in text, "runs": len(re.findall(r"stop-hub: task '", text))}


def snapshot_tree(root: Path) -> dict[str, dict]:
    """Every file under ``root``: relative path -> size and SHA-256. Unreadable files are listed with sha256 None."""
    snap: dict[str, dict] = {}
    if not root.exists():
        return snap
    for p in sorted(root.rglob("*")):
        if p.is_file():
            try:
                h = hashlib.sha256(p.read_bytes()).hexdigest()
            except OSError:
                h = None
            snap[p.relative_to(root).as_posix()] = {"size": p.stat().st_size, "sha256": h}
    return snap


def compare_snapshot(before: dict[str, dict], after: dict[str, dict], *, exact: set[str] = frozenset(),
                     ignore: set[str] = frozenset()) -> list[str]:
    """Problems, one per file: a file in ``before`` that is not in ``after``; and for the names in ``exact``, bytes that differ.
    Files the hub itself keeps rewriting (a database, the token store's last-seen times) are only required to still EXIST. A SQLite
    write-ahead / journal file or a ``.tmp`` is transient by nature (a clean close removes it) and is not his data, so it is skipped."""
    problems = []
    for rel, was in before.items():
        if rel in ignore or rel.endswith(TRANSIENT_SUFFIXES):
            continue
        now = after.get(rel)
        if now is None:
            problems.append(f"gone: {rel}")
        elif rel in exact and now["sha256"] != was["sha256"]:
            problems.append(f"changed: {rel}")
    return problems


def token_labels(tokens_json_text: str) -> dict[str, str]:
    """label -> sha256 for each row of the hub's token store."""
    return {str(t.get("label", "")): str(t.get("sha256", "")) for t in json.loads(tokens_json_text).get("tokens", [])}


def sha256_text(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


# ================================================================================================================ Windows plumbing
def local_appdata() -> Path:
    return Path(os.environ["LOCALAPPDATA"])


def install_dir() -> Path:
    return local_appdata() / "PrinterPilot"


PS_RESET = ("$m = [Environment]::GetEnvironmentVariable('PSModulePath','Machine'); "
            "if (-not $m) { $m = Join-Path $env:SystemRoot 'System32\\WindowsPowerShell\\v1.0\\Modules' }; $env:PSModulePath = $m; ")


def clean_env(environ) -> dict:
    """The environment for a child, WITHOUT PSModulePath. A Windows PowerShell started from inside PowerShell 7 inherits pwsh's module path and
    then cannot load its own Security / CIM / Management modules (seen on the runner: Get-AuthenticodeSignature 'could not be loaded')."""
    return {k: v for k, v in dict(environ).items() if k.upper() != "PSMODULEPATH"}


def powershell_argv(script: str) -> list[str]:
    """Every powershell.exe this script starts: no profile, no prompt, the machine's module path set before anything else runs."""
    return ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", PS_RESET + script]


def run(argv: list[str], timeout: float = 120.0) -> tuple[int, str]:
    """Run a program (a LIST: no shell), return (exit code, output as text). A timeout is exit code -9 and says so."""
    try:
        p = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout, env=clean_env(os.environ))
    except subprocess.TimeoutExpired as e:
        return -9, decode_console((e.stdout or b"") + (e.stderr or b"")) + f"\n[timed out after {timeout:.0f} s]"
    except OSError as e:
        return -1, f"{type(e).__name__}: {e}"
    return p.returncode, decode_console(p.stdout) + decode_console(p.stderr)


def powershell(script: str, timeout: float = 120.0) -> tuple[int, str]:
    return run(powershell_argv(script), timeout)


def hub_processes() -> list[dict]:
    """Processes whose program is under <install>\\hub\\ (the hub and its helpers), as dicts with ProcessId, Name, ExecutablePath."""
    prefix = str(install_dir() / "hub").rstrip("\\") + "\\"
    code, text = powershell(
        "Get-CimInstance Win32_Process | Where-Object { $_.ExecutablePath -and $_.ExecutablePath.StartsWith('" + prefix.replace("'", "''")
        + "', [System.StringComparison]::OrdinalIgnoreCase) } | Select-Object ProcessId,Name,ExecutablePath | ConvertTo-Json -Compress")
    text = text.strip()
    if code != 0 or not text:
        return []
    try:
        data = json.loads(text)
    except ValueError:
        return []
    return data if isinstance(data, list) else [data]


def long_path(p: str, windows: bool | None = None) -> str:
    """The \\\\?\\ form Windows needs for a path over 260 characters (the hub's libraries nest deeper than that)."""
    if not (WINDOWS if windows is None else windows):
        return p
    return p if p.startswith("\\\\?\\") else "\\\\?\\" + p


def list_tree(root: Path, limit: int = 25) -> list[str]:
    """Up to ``limit`` paths left under ``root``, found with the long-path prefix. Empty when there is nothing there."""
    if not os.path.exists(long_path(str(root))) and not root.exists():
        return []
    out: list[str] = []
    for dirpath, dirnames, filenames in os.walk(long_path(str(root))):
        for n in [*dirnames, *filenames]:
            out.append(os.path.join(dirpath, n).replace("\\\\?\\", ""))
            if len(out) >= limit:
                return out
    return out


def is_uninstaller(proc: dict, own_pid: int | None = None) -> bool:
    """Is this process the NSIS uninstaller's temporary copy (%TEMP%\\~nsu*.tmp\\...)? Decided from the program's PATH only. An earlier version
    also matched a command-line pattern, and the PowerShell query that listed the processes matched its OWN command line, so the wait never ended."""
    if own_pid is not None and proc.get("ProcessId") == own_pid:
        return False
    path = (proc.get("ExecutablePath") or "").lower().replace("/", "\\")
    return "\\~nsu" in path


def uninstaller_processes() -> list[dict]:
    """Running copies of the NSIS uninstaller. The query lists every process (path only) and the choice is made here in Python."""
    code, text = powershell("Get-CimInstance Win32_Process | Where-Object { $_.ExecutablePath } | Select-Object ProcessId,Name,ExecutablePath | ConvertTo-Json -Compress", 60)
    text = text.strip()
    if code != 0 or not text:
        return []
    try:
        data = json.loads(text)
    except ValueError:
        return []
    procs = data if isinstance(data, list) else [data]
    return [p for p in procs if is_uninstaller(p, os.getpid())]


def task_exists() -> bool:
    return run(["schtasks.exe", "/Query", "/TN", TASK_NAME])[0] == 0


def documents_dir() -> Path:
    code, text = powershell("[Environment]::GetFolderPath('MyDocuments')")
    return Path(text.strip().splitlines()[-1]) if code == 0 and text.strip() else Path.home() / "Documents"


def wait_for(cond, seconds: float, step: float = 1.0):
    end = time.monotonic() + seconds
    while True:
        got = cond()
        if got:
            return got
        if time.monotonic() >= end:
            return got
        time.sleep(step)


def health(token: str | None, timeout: float = 5.0):
    try:
        return http("GET", f"{BASE}/v1/health", token, timeout=timeout)
    except OSError as e:
        return 0, {"error": f"{type(e).__name__}: {e}"}


def load_state(out: Path) -> dict:
    p = out / "state.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}


def save_state(out: Path, state: dict) -> None:
    (out / "state.json").write_text(json.dumps(state, indent=1), encoding="utf-8")


def hub_python() -> Path:
    return install_dir() / "hub" / "python" / "python.exe"


def mint_token(v: Verdict, label: str) -> str | None:
    """A token for this machine, minted by the installed hub's own CLI (no hub process needed)."""
    code, text = run([str(hub_python()), "-I", "-X", "utf8", "-m", "printerpilot_hub", "pair-app", "--label", label], 120)
    lines = [ln.strip() for ln in text.strip().splitlines() if ln.strip()]
    tok = lines[-1] if lines else ""
    ok = code == 0 and tok.startswith("pp_")
    v.check(ok, "a-token-was-minted-by-the-installed-hubs-own-command", f"exit {code}" + ("" if ok else f"; output {text[:300]!r}"))
    return tok if ok else None


def read_version_file() -> str:
    p = install_dir() / "hub" / "VERSION"
    return p.read_text(encoding="utf-8").strip() if p.is_file() else ""


def main_exe() -> Path:
    return install_dir() / "printerpilot-desktop.exe"


def run_installer(v: Verdict, out: Path, tag: str, installer: Path, extra: list[str]) -> bool:
    if not installer.is_file():
        v.line("FAIL", f"{tag}-installer-exists", f"{installer} is not a file")
        return False
    signed, note = installer_signature_note(installer)
    v.line("FINDING", f"{tag}-installer-signature", note)
    v.line("FINDING", f"{tag}-installer-size", f"{installer.stat().st_size / 1e6:.0f} MB")
    hook_log = install_hook_log()
    hook_log.unlink(missing_ok=True)                  # so what is read afterwards is THIS run's, and nothing older
    (Path(os.environ.get("TEMP", "")) / "printerpilot-stop-hub.log").unlink(missing_ok=True)
    t0 = time.monotonic()
    code, text = run([str(installer), "/S", *extra], timeout=600)
    (out / f"{tag}-installer.log.txt").write_text(f"exit {code}\n{text}", encoding="utf-8")
    ok = v.check(code == 0, f"{tag}-silent-installer-exit-code-is-0", f"exit {code} after {time.monotonic() - t0:.0f} s")
    surface_install_log(v, out, tag, failed=not ok)
    return ok


def start_hub_directly(v: Verdict, why: str) -> None:
    """The runner may have no interactive log-on, and an InteractiveToken task cannot start without one. Start the SAME launcher with the SAME
    arguments directly so the later steps still meet a live hub. Said plainly as a FINDING; the customer path stays the task."""
    cmd = launcher_command(str(install_dir()))
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)
    subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=flags, close_fds=True)
    v.line("FINDING", "task-did-not-start-the-hub-so-the-launcher-was-started-directly",
           f"{why}. The log-on task is an InteractiveToken task and needs an interactive log-on, which this runner may not have. The hub was started "
           f"directly with the task's own command line ({' '.join(cmd)}) so the upgrade test still meets a live hub. Customers get the task, not this.")


def install_hook_log() -> Path:
    return local_appdata() / "PrinterPilot" / "logs" / "install.log"


def surface_install_log(v: Verdict, out: Path, tag: str, failed: bool) -> None:
    """Copy the installer hooks' own log (every command, its exit code and output, every reason for an Abort) and the stop script's into the
    evidence, and on a failure print the hook log line by line so the run names the failing command and its error."""
    log = install_hook_log()
    if log.is_file():
        text = log.read_text(encoding="utf-8", errors="replace")
        (out / f"{tag}-install-hook.log.txt").write_text(text, encoding="utf-8")
        if failed:
            for line in text.splitlines():
                v.line("FINDING", f"{tag}-install.log", line.strip()[:400])
            v.line("FINDING", f"{tag}-failing-step", failing_step(text))
    elif failed:
        v.line("FINDING", f"{tag}-install.log", f"{log} does not exist: the installer stopped before its first hook ran (or could not write there)")
    copy_stop_log(out, tag)
    if failed:
        idir = install_dir()
        v.line("FINDING", f"{tag}-install-folder", json.dumps(sorted(p.name for p in idir.iterdir())) if idir.exists() else "no install folder")
        hub = idir / "hub"
        if (hub / "MANIFEST.json").is_file() and hub_python().is_file():
            c, t = run([str(hub_python()), "-I", "-B", str(hub / "tools" / "payload_tools.py"), "verify", "--root", str(hub)], 300)
            v.line("FINDING", f"{tag}-manifest-verify-after-failure", f"exit {c}: {t.strip()[:500]}")
        c, t = run(["schtasks.exe", "/Query", "/TN", TASK_NAME, "/V", "/FO", "LIST"])
        v.line("FINDING", f"{tag}-task-after-failure", f"exit {c}: {t.strip()[:300]}".replace("\r", "").replace("\n", " | "))


def failing_step(log_text: str) -> str:
    """The FIRST command in a hook log that exited non-zero BEFORE the first ABORT/FAILED line, with that line: the cause, not the clean-up.
    (Commands after the abort, such as the task re-enable, are consequences.)"""
    last_run, first_bad, abort = "", "", ""
    lines = log_text.splitlines()
    for line in lines:
        if line.startswith(("ABORT:", "FAILED:")):
            abort = line
            break
        if line.startswith("run ("):
            last_run = line
        m = re.match(r"\s*exit code: (\S+)", line)
        if m and m.group(1) != "0" and not first_bad:
            first_bad = f"{last_run} -> exit code {m.group(1)}"
    found = " | ".join(x for x in (first_bad, abort) if x)
    return found or "no failing command is logged (the last line is: " + (lines[-1] if lines else "empty") + ")"


def copy_stop_log(out: Path, tag: str) -> None:
    src = Path(os.environ.get("TEMP", "")) / "printerpilot-stop-hub.log"
    if src.is_file():
        (out / f"{tag}-stop-hub.log.txt").write_text(src.read_text(encoding="utf-8", errors="replace"), encoding="utf-8")


# ======================================================================================================================== sections
def sec_install(v: Verdict, out: Path, a: argparse.Namespace) -> None:
    state = load_state(out)
    signed, note = installer_signature_note(Path(a.installer))
    v.line("FINDING", "signed" if signed else "unsigned", note)
    idir = install_dir()
    v.check(not (idir / "hub").exists(), "a-clean-machine-no-hub-folder-before-the-install", str(idir / "hub"))
    if not run_installer(v, out, "first", Path(a.installer), ["/NOHUBSTART"]):
        return
    hub = idir / "hub"
    # The installer may hand over to a child process; wait for the last file it writes.
    wait_for(lambda: (hub / "MANIFEST.json").is_file() and (idir / "uninstall.exe").is_file(), 120)
    for rel in ("MANIFEST.json", "VERSION", "env.txt", "bin/run_hub.py", "tools/task_xml.py", "tools/stop-hub.ps1", "python/python.exe",
                "python/pythonw.exe", "src/printerpilot_hub/__init__.py", "python/Lib/site-packages/printerpilot-hub.pth"):
        v.check((hub / rel).is_file(), f"installed-{rel}", str(hub / rel))
    v.check(main_exe().is_file(), "installed-the-desktop-app", str(main_exe()))
    v.check((idir / "uninstall.exe").is_file(), "installed-the-uninstaller", "")
    ver = read_version_file()
    v.check(ver == a.expect_hub_version, "installed-hub-version-is-the-first-builds", f"VERSION={ver!r}, expected {a.expect_hub_version!r}")
    code, text = run([str(hub_python()), "-I", "-B", "-X", "utf8", str(hub / "tools" / "payload_tools.py"), "verify", "--root", str(hub)], 300)
    v.check(code == 0, "every-hub-file-matches-the-manifest", text.strip().splitlines()[-1] if text.strip() else f"exit {code}")
    code, text = run([str(hub_python()), "-I", "-B", "-X", "utf8", "-c", "import printerpilot_hub; print(printerpilot_hub.__version__)"], 120)
    v.check(code == 0 and text.strip() == a.expect_hub_version, "the-installed-python-imports-the-installed-hub", f"exit {code}: {text.strip()[:200]!r}")
    code, text = run(["reg.exe", "query", UNINSTALL_KEY, "/v", "DisplayVersion"])
    v.line("FINDING" if code else "PASS", "uninstall-entry-in-the-current-users-registry", text.strip().replace("\r", " ")[:300])
    v.check(not hub_processes(), "the-hub-is-not-running-after-an-install-with-/NOHUBSTART", str(hub_processes()))
    code, _ = health(None, 2)
    v.check(code == 0, "nothing-answers-on-the-hub-port-yet", f"health -> {code}")
    v.check(task_exists(), "the-log-on-task-is-registered", TASK_NAME)
    # His things, seeded now so the uninstall step can look for them.
    seeds = {idir / "config" / "w5-sentinel-config.txt": "config sentinel\n", idir / "data" / "w5-sentinel-data.txt": "data sentinel\n",
             documents_dir() / "PrinterPilot" / "w5-sentinel-model.txt": "his folder sentinel\n"}
    for p, text in seeds.items():
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    code, text = run(["cmdkey.exe", f"/generic:{SENTINEL_CRED}", "/user:w5", "/pass:w5-not-a-secret"])
    v.check(code == 0, "a-credential-manager-sentinel-was-created", text.strip()[:200])
    state.update({"sentinels": {str(p): sha256_text(t) for p, t in seeds.items()}, "first_hub_version": a.expect_hub_version})
    save_state(out, state)
    v.line("FINDING", "install-not-proven-for-a-standard-user", "the runner's account is an administrator; the installer asks for none (installMode "
           "currentUser) but a standard account was not tried")


def sec_task(v: Verdict, out: Path, a: argparse.Namespace) -> None:
    code, raw = run(["schtasks.exe", "/Query", "/TN", TASK_NAME, "/XML"])
    (out / "task.xml.txt").write_text(raw, encoding="utf-8")
    if not v.check(code == 0 and "<Task" in raw, "the-task-xml-can-be-read-back", f"exit {code}"):
        return
    user = f"{os.environ.get('USERDOMAIN', '')}\\{os.environ.get('USERNAME', '')}"
    for ok, name, detail in check_task_xml(raw, str(install_dir()), user):
        v.check(ok, name, detail)
    code, text = run(["schtasks.exe", "/Query", "/TN", TASK_NAME, "/V", "/FO", "LIST"])
    (out / "task-verbose.txt").write_text(text, encoding="utf-8")
    state_line = next((ln.strip() for ln in text.splitlines() if ln.lower().strip().startswith(("status", "scheduled task state"))), "")
    v.line("FINDING", "task-state", state_line or text[:200])
    v.line("FINDING", "task-registered-by", f"{user}; the runner's account is an administrator, so 'a standard user may create an at-log-on task for "
           "itself' is not shown here")


def sec_run(v: Verdict, out: Path, a: argparse.Namespace) -> None:
    state = load_state(out)
    code, text = run(["schtasks.exe", "/Run", "/TN", TASK_NAME])
    v.check(code == 0, "schtasks-/Run-accepted", text.strip()[:200])
    procs = wait_for(hub_processes, 90)
    if not procs:                                     # one run must explain itself: who is signed in, and what Task Scheduler says
        for tag, argv in (("whoami", ["whoami.exe", "/groups"]), ("sessions", ["qwinsta.exe"]),
                          ("task-verbose", ["schtasks.exe", "/Query", "/TN", TASK_NAME, "/V", "/FO", "LIST"])):
            c, text = run(argv)
            (out / f"run-diagnosis-{tag}.txt").write_text(text, encoding="utf-8")
            v.line("FINDING", f"diagnosis-{tag}", text.strip().replace("\r", "")[:600].replace("\n", " | "))
        c, text = powershell("Get-WinEvent -LogName 'Microsoft-Windows-TaskScheduler/Operational' -MaxEvents 30 -ErrorAction SilentlyContinue | "
                             "ForEach-Object { $_.TimeCreated.ToString('o') + ' ' + $_.Id + ' ' + $_.Message.Split([char]10)[0] }")
        (out / "run-diagnosis-taskscheduler-log.txt").write_text(text, encoding="utf-8")
        v.line("FINDING", "diagnosis-taskscheduler-log", f"{len(text.splitlines())} lines kept (it may be empty: that log is off by default)")
    if procs:
        v.check(True, "the-task-started-the-hub-process-from-the-installed-folder", ", ".join(f"{p['Name']}({p['ProcessId']})" for p in procs))
    else:
        start_hub_directly(v, "schtasks /Run was accepted but no hub process appeared within 90 s")
        procs = wait_for(hub_processes, 60)
        v.check(bool(procs), "the-hub-process-is-running-from-the-installed-folder (started directly)", ", ".join(f"{p['Name']}({p['ProcessId']})" for p in procs or []))
    tok = mint_token(v, "w5-ci")
    code = 0
    body: dict = {}
    for _ in range(90):
        code, body = health(tok, 3)
        if code == 200:
            break
        time.sleep(1)
    v.check(code == 200, "GET-/v1/health-returns-200", f"{code}; version {body.get('version')!r}")
    v.check(body.get("version") == a.expect_hub_version, "the-hub-reports-the-installed-version", f"{body.get('version')!r} expected {a.expect_hub_version!r}")
    v.check(health(None, 5)[0] == 401, "without-a-token-health-is-401", "")
    procs = hub_processes()
    names = sorted({p["Name"].lower() for p in procs})
    v.check("pythonw.exe" in names, "the-hub-runs-without-a-console-window (pythonw.exe)", ", ".join(names))
    v.line("FINDING", "hub-processes", json.dumps(procs))
    log = install_dir() / "logs" / "hub.log"
    v.check(log.is_file() and log.stat().st_size > 0, "the-hub-writes-its-log-where-support-can-find-it", str(log))
    if log.is_file():
        tail = log.read_text(encoding="utf-8", errors="replace")
        (out / "hub.log.txt").write_text(tail, encoding="utf-8")
        lan_only = "reachable on the LAN only" in tail or "RELAY_URL is not set" in tail
        relay_talk = bool(re.search(r"relay.*(connected|connecting)", tail, re.I)) and not lan_only
        v.check(not relay_talk, "the-hub-did-not-talk-to-the-relay (this build has none configured)", "log says the hub is LAN-only" if lan_only else
                "the log does not say either way (the hub may log below INFO); no relay connection is mentioned")
    # A file in the installed hub folder that no payload contains: the upgrade must not leave it behind.
    canary = install_dir() / "hub" / "src" / "w5-stale-canary.txt"
    canary.write_text("left by the first build\n", encoding="utf-8")
    state.update({"token": tok, "pids_before_upgrade": [p["ProcessId"] for p in procs], "canary": str(canary)})
    save_state(out, state)
    v.line("FINDING", "not-a-true-log-on", "the task was started with schtasks /Run; nobody signed in on the runner, so the log-on trigger itself is unproven")


def sec_upgrade(v: Verdict, out: Path, a: argparse.Namespace) -> None:
    state = load_state(out)
    before = state.get("pids_before_upgrade", [])
    v.check(bool(before) and bool(hub_processes()), "the-first-hub-is-running-before-the-upgrade", f"pids {before}")
    old_snap = snapshot_tree(install_dir() / "config")
    if not run_installer(v, out, "second", Path(a.installer), []):
        copy_stop_log(out, "second")
        return
    copy_stop_log(out, "second")
    stop_log = out / "second-stop-hub.log.txt"
    parsed = parse_stop_log(stop_log.read_text(encoding="utf-8", errors="replace")) if stop_log.is_file() else {}
    v.check(bool(parsed) and parsed["runs"] == 1 and (parsed["saw_running"] or 0) >= 1 and parsed["clean"] and not parsed["failed"],
            "the-installer-found-the-live-hub-stopped-it-and-waited-for-it-to-exit", f"this run's stop-hub lines: {parsed}")
    tok = state.get("token")
    body: dict = {}
    code = 0
    for _ in range(120):
        code, body = health(tok, 3)
        if code == 200 and body.get("version") == a.expect_hub_version:
            break
        time.sleep(1)
    if not (code == 200 and body.get("version") == a.expect_hub_version) and not hub_processes():
        start_hub_directly(v, "after the upgrade the installer's schtasks /Run left no hub running")
        for _ in range(90):
            code, body = health(tok, 3)
            if code == 200 and body.get("version") == a.expect_hub_version:
                break
            time.sleep(1)
    v.check(code == 200 and body.get("version") == a.expect_hub_version, "the-hub-came-back-on-the-new-version",
            f"{code}: version {body.get('version')!r}, expected {a.expect_hub_version!r}")
    procs = hub_processes()
    now_pids = [p["ProcessId"] for p in procs]
    v.check(bool(now_pids) and not (set(now_pids) & set(before)), "it-is-a-new-process-the-old-one-is-gone", f"before {before}, now {now_pids}")
    pyw = [p for p in procs if p["Name"].lower() == "pythonw.exe"]
    v.check(len(pyw) == 1, "exactly-one-hub-is-running", f"{len(pyw)} pythonw.exe")
    v.check(read_version_file() == a.expect_hub_version, "VERSION-file-is-the-second-builds", read_version_file())
    v.check(not Path(state.get("canary", "x")).exists(), "the-old-hub-folder-was-replaced-not-merged (canary gone)", state.get("canary", ""))
    hub = install_dir() / "hub"
    c, text = run([str(hub_python()), "-I", "-B", "-X", "utf8", str(hub / "tools" / "payload_tools.py"), "verify", "--root", str(hub)], 300)
    v.check(c == 0, "every-hub-file-matches-the-new-manifest", text.strip().splitlines()[-1] if text.strip() else f"exit {c}")
    cc, health_old_token = health(tok, 5)
    v.check(cc == 200, "his-token-still-works-after-the-upgrade", f"{cc}")
    for p, want in state.get("sentinels", {}).items():
        pp = Path(p)
        v.check(pp.is_file() and sha256_text(pp.read_text(encoding="utf-8")) == want, f"data-untouched-by-the-upgrade: {pp.name}", str(pp))
    v.check(not compare_snapshot(old_snap, snapshot_tree(install_dir() / "config"), ignore={"tokens.json"}), "config-folder-still-has-every-file-it-had", "")
    c, text = run(["schtasks.exe", "/Query", "/TN", TASK_NAME, "/FO", "LIST"])
    v.check(c == 0 and text.count("TaskName:") == 1, "still-exactly-one-task", text.strip()[:200])
    c, text = run(["schtasks.exe", "/Query", "/TN", TASK_NAME, "/V", "/FO", "LIST"])
    state_line = next((ln.strip() for ln in text.splitlines() if ln.strip().lower().startswith("scheduled task state")), "")
    v.check("enabled" in state_line.lower() and "disabled" not in state_line.lower(), "the-task-is-enabled-again-after-the-upgrade", state_line)
    c, text = run(["reg.exe", "query", UNINSTALL_KEY, "/v", "DisplayVersion"])
    v.line("FINDING", "add-remove-programs-version-after-upgrade", text.strip().replace("\r", " ")[:200])
    state["token_after_upgrade_ok"] = cc == 200
    save_state(out, state)


def sec_desktop(v: Verdict, out: Path, a: argparse.Namespace) -> None:
    state = load_state(out)
    exe = main_exe()
    if not v.check(exe.is_file(), "the-installed-desktop-app-exists", str(exe)):
        return
    saved = install_dir() / "desktop" / "token"
    tokens = install_dir() / "config" / "tokens.json"
    v.check(tokens.is_file(), "the-hubs-config-folder-exists-so-the-app-pairs-itself", str(tokens))
    v.check(APP_LABEL not in (token_labels(tokens.read_text(encoding="utf-8")) if tokens.is_file() else {}), "the-app-has-not-paired-yet", "")
    app = subprocess.Popen([str(exe)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        ok = wait_for(lambda: saved.is_file() and saved.stat().st_size > 0, 60)
        v.check(bool(ok), "the-app-wrote-its-same-machine-token", str(saved))
        tok = saved.read_text(encoding="utf-8").strip() if saved.is_file() else ""
        labels = token_labels(tokens.read_text(encoding="utf-8")) if tokens.is_file() else {}
        v.check(labels.get(APP_LABEL) == sha256_text(tok) and bool(tok), "the-hubs-token-store-has-the-apps-token (label 'PrinterPilot desktop')",
                f"labels {sorted(labels)}")
        c, body = health(tok, 5)
        v.check(c == 200, "the-apps-token-is-accepted-by-the-running-hub", f"{c}; version {body.get('version')!r}")
        c, body = http("GET", f"{BASE}/v1/printers", tok, timeout=10)
        v.check(c == 200, "the-apps-token-can-list-printers (the screen it draws)", f"{c}")
        time.sleep(15)
        v.check(app.poll() is None, "the-app-is-still-running-after-15-s", f"exit {app.poll()}")
        shot = out / "desktop-after-15s.png"
        script = ("Add-Type -AssemblyName System.Windows.Forms, System.Drawing; $b=[System.Windows.Forms.Screen]::PrimaryScreen.Bounds; "
                  "$bmp=New-Object System.Drawing.Bitmap $b.Width,$b.Height; $g=[System.Drawing.Graphics]::FromImage($bmp); "
                  f"$g.CopyFromScreen($b.Location,[System.Drawing.Point]::Empty,$b.Size); $bmp.Save('{shot}'); $g.Dispose(); $bmp.Dispose()")
        c, text = powershell(script, 60)
        v.line("FINDING", "screenshot", f"{shot if shot.is_file() else 'not taken: ' + text.strip()[:200]} (look at it: the Printers screen should be drawn)")
    finally:
        kill_tree(app)
        run(["taskkill.exe", "/F", "/IM", exe.name, "/T"])
    state["app_token"] = True
    save_state(out, state)


def sec_uninstall(v: Verdict, out: Path, a: argparse.Namespace) -> None:
    state = load_state(out)
    idir = install_dir()
    uninst = idir / "uninstall.exe"
    if not v.check(uninst.is_file(), "the-uninstaller-exists", str(uninst)):
        return
    keep = {"config": snapshot_tree(idir / "config"), "data": snapshot_tree(idir / "data"), "docs": snapshot_tree(documents_dir() / "PrinterPilot")}
    tokens_before = token_labels((idir / "config" / "tokens.json").read_text(encoding="utf-8")) if (idir / "config" / "tokens.json").is_file() else {}
    v.line("FINDING", "his-files-before-the-uninstall", f"config {len(keep['config'])}, data {len(keep['data'])}, Documents\\PrinterPilot {len(keep['docs'])}")
    v.check(len(keep["config"]) >= 2 and len(keep["data"]) >= 1, "there-is-something-to-keep-(config-and-data-files)", "")
    code, text = run([str(uninst), "/S"], 300)
    (out / "uninstall.log.txt").write_text(f"exit {code}\n{text}", encoding="utf-8")
    v.check(code == 0, "silent-uninstaller-exit-code-is-0", f"exit {code}")
    # NSIS uninstallers copy themselves to %TEMP% (~nsu*.tmp) and exit at once: wait for THAT process to end, not for a guess.
    time.sleep(3)
    t_wait = time.monotonic()
    ended = wait_for(lambda: not uninstaller_processes(), 240, 2.0)
    v.check(bool(ended), "the-real-uninstall-process-ended", f"waited {time.monotonic() - t_wait:.0f} s; still running: {uninstaller_processes()}")
    done = wait_for(lambda: not (idir / "hub").exists(), 10)
    v.check(not task_exists(), "the-log-on-task-is-gone", TASK_NAME)
    v.check(not hub_processes(), "no-hub-process-is-left", str(hub_processes()))
    left = list_tree(idir / "hub", 25)
    v.check(not (idir / "hub").exists(), "the-hub-program-files-are-gone", str(idir / "hub") + (f"; left: {left}" if left else ""))
    if (idir / "hub").exists():
        surface_install_log(v, out, "uninstall", failed=True)
    v.check(not main_exe().exists(), "the-desktop-app-is-gone", str(main_exe()))
    v.check(not uninst.exists(), "the-uninstaller-removed-itself", str(uninst))
    v.check(bool(ended) and bool(done), "the-uninstall-finished-and-left-nothing-of-the-hub", "")
    surface_install_log(v, out, "uninstall", failed=False)
    code, _ = run(["reg.exe", "query", UNINSTALL_KEY])
    v.check(code != 0, "the-uninstall-registry-entry-is-gone", "")
    v.check(health(None, 2)[0] == 0, "nothing-answers-on-the-hub-port-any-more", "")
    # ---- his data is LEFT, file by file
    after = {"config": snapshot_tree(idir / "config"), "data": snapshot_tree(idir / "data"), "docs": snapshot_tree(documents_dir() / "PrinterPilot")}
    for area, ignore in (("config", {"tokens.json"}), ("data", set()), ("docs", set())):
        exact = {rel for rel in keep[area] if rel.startswith("w5-sentinel")}
        problems = compare_snapshot(keep[area], after[area], exact=exact, ignore=ignore)
        v.check(not problems and bool(after[area]), f"his-{area}-files-are-all-still-there ({len(keep[area])} files)", "; ".join(problems[:10]))
    for p, want in state.get("sentinels", {}).items():
        pp = Path(p)
        v.check(pp.is_file() and sha256_text(pp.read_text(encoding="utf-8")) == want, f"sentinel-is-byte-identical: {pp.name}", str(pp))
    tf = idir / "config" / "tokens.json"
    tokens_after = token_labels(tf.read_text(encoding="utf-8")) if tf.is_file() else {}
    v.check(bool(tokens_before) and tokens_after == tokens_before, "his-paired-tokens-are-all-still-there", f"{sorted(tokens_before)} -> {sorted(tokens_after)}")
    code, text = run(["cmdkey.exe", f"/list:{SENTINEL_CRED}"])
    v.check(code == 0 and SENTINEL_CRED.lower() in text.lower(), "his-credential-manager-entry-is-still-there", text.strip()[:200])
    v.line("FINDING", "left-in-the-install-folder", json.dumps(sorted(p.name for p in idir.iterdir())) if idir.exists() else "folder gone")
    v.line("FINDING", "the-uninstallers-words", "a silent uninstall shows no window; the words (what was kept and where) are in installer-hooks.nsh, "
           "shown in the log and, for an interactive uninstall, in a message box")
    run(["cmdkey.exe", f"/delete:{SENTINEL_CRED}"])


SECTIONS = {"install": sec_install, "task": sec_task, "run": sec_run, "upgrade": sec_upgrade, "desktop": sec_desktop, "uninstall": sec_uninstall}


def main(argv: list[str] | None = None) -> int:
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:                                             # noqa: BLE001
            pass
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("section", choices=list(SECTIONS))
    ap.add_argument("--out", required=True)
    ap.add_argument("--installer", default="", help="install: the first build; upgrade: the second build")
    ap.add_argument("--expect-hub-version", default="", help="the hub version this step expects to find")
    a = ap.parse_args(argv)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    v = Verdict(out / f"verdict-{a.section}.txt")
    v.line("FINDING", f"section-{a.section}", f"started on {sys.platform}, Python {sys.version.split()[0]}")
    if not WINDOWS:
        v.line("FINDING", f"section-{a.section}", "skipped: it installs software, starts a server and writes to %LOCALAPPDATA%; run it on the Windows runner")
        return 0
    try:
        SECTIONS[a.section](v, out, a)
    except Exception as e:                                            # noqa: BLE001 -- a crash is a FAIL with its reason, never a silent stop
        import traceback
        v.line("FAIL", f"section-{a.section}-crashed", f"{type(e).__name__}: {e}")
        (out / f"crash-{a.section}.txt").write_text(traceback.format_exc(), encoding="utf-8")
        print(traceback.format_exc(), flush=True)
    return 1 if v.failed else 0


if __name__ == "__main__":
    sys.exit(main())
