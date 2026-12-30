"""What Windows Firewall means for the hub (slice W4): can a phone on the home network reach it?

THE SITUATION. The first time a program listens on the network Windows shows "allow access?" and, until someone answers, blocks
connections from OTHER computers. Clicking Cancel (or a prompt nobody sees) leaves a block rule behind. Connections from this
PC itself (the PrinterPilot app beside the hub, over 127.0.0.1) are never affected, so the hub works for the desktop app either way;
what stops working is a phone finding the hub (Bonjour) and a phone on the same Wi-Fi talking to it directly. The installer (slice
W5) creates the per-program rule; THIS module only works out whether the rule is there and says so in plain words.

HOW IT LOOKS. One PowerShell call (NetSecurity module; its values are the same on every Windows language, unlike ``netsh`` output)
returns the network profile in force, whether the firewall is on for it, and the rules that name this program. ``decide`` turns that
into one of:

  open      the firewall is off for the network this PC is on
  allowed   an enabled inbound Allow rule names this program
  blocked   an enabled inbound Block rule names this program (someone clicked Cancel)
  no_rule   firewall on, nothing names this program: the prompt is waiting, was missed, or never appears (hub started with no screen)
  unknown   it could not be read; says nothing to the customer, because a guess that alarms is worse than silence

It never changes the firewall. Run once at start and again until the answer is good, because the customer may click Allow at any time.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import subprocess
import sys
import threading
from dataclasses import dataclass
from typing import Any, Callable

from . import hostos

log = logging.getLogger("printerpilot.firewall")

PROFILE_FOR_CATEGORY = {"public": "public", "private": "private", "domainauthenticated": "domain", "domain": "domain"}

SCRIPT = r"""
$ErrorActionPreference = 'Stop'
$exes = @($env:PP_FW_EXE -split '\|')
$cat = @(Get-NetConnectionProfile | ForEach-Object { [string]$_.NetworkCategory })
$prof = @(Get-NetFirewallProfile | ForEach-Object { @{ name = [string]$_.Name; enabled = [string]$_.Enabled; inbound = [string]$_.DefaultInboundAction } })
$rules = @(Get-NetFirewallApplicationFilter | Where-Object { $exes -contains $_.Program } | ForEach-Object {
  $r = $_ | Get-NetFirewallRule
  @{ enabled = [string]$r.Enabled; direction = [string]$r.Direction; action = [string]$r.Action; profile = [string]$r.Profile } })
@{ categories = $cat; profiles = $prof; rules = $rules } | ConvertTo-Json -Depth 4 -Compress
"""


@dataclass(frozen=True)
class Verdict:
    state: str                       # open | allowed | blocked | no_rule | unknown
    message: str | None = None       # plain words for the customer, or None when there is nothing to say
    detail: str = ""

    @property
    def phones_can_reach(self) -> bool | None:
        return {"open": True, "allowed": True, "blocked": False, "no_rule": False}.get(self.state)


MESSAGES = {
    "blocked": ("Windows Firewall is blocking PrinterPilot, so phones on your home network cannot find or reach this PC. "
                "The PrinterPilot app on this PC still works. To fix it, open Windows Security, choose Firewall & network "
                "protection, then Allow an app through firewall, and allow PrinterPilot on Private networks."),
    "no_rule": ("Windows Firewall has not yet been told to let PrinterPilot talk to your home network, so phones cannot find or reach "
                "this PC. The PrinterPilot app on this PC still works. If a Windows Firewall window is open, choose Allow access "
                "(Private networks). Otherwise open Windows Security, Firewall & network protection, Allow an app through firewall, "
                "and allow PrinterPilot."),
}


def program_paths() -> list[str]:
    """The program Windows would name in a rule for this hub: the running interpreter (and the real one behind a virtual
    environment's launcher, which is the file that actually listens)."""
    seen: list[str] = []
    for p in (sys.executable, getattr(sys, "_base_executable", None)):
        if p and os.path.normcase(p) not in [os.path.normcase(x) for x in seen]:
            seen.append(os.path.normpath(p))
    return seen


def decide(report: dict[str, Any]) -> Verdict:
    """Turn the PowerShell report into a verdict. Pure, so the Mac tests it on fixtures."""
    def listed(v: Any) -> list[Any]:
        return v if isinstance(v, list) else ([] if v in (None, "") else [v])

    try:
        active = {PROFILE_FOR_CATEGORY[str(c).lower()] for c in listed(report.get("categories")) if str(c).lower() in PROFILE_FOR_CATEGORY}
        profiles = {str(p.get("name", "")).lower(): p for p in listed(report.get("profiles")) if isinstance(p, dict)}
        if not profiles:
            return Verdict("unknown", None, "no firewall profiles in the report")
        considered = {n: p for n, p in profiles.items() if not active or n in active}
        if not considered:
            considered = profiles

        def is_on(p: dict[str, Any]) -> bool:
            return str(p.get("enabled", "")).strip().lower() in ("true", "1", "yes")
        if not any(is_on(p) for p in considered.values()):
            return Verdict("open", None, "the firewall is off for " + ", ".join(sorted(considered)))

        def applies(rule: dict[str, Any]) -> bool:
            names = {x.strip().lower() for x in str(rule.get("profile", "")).replace(";", ",").split(",") if x.strip()}
            return bool(names & {"any", "all"}) or bool(names & set(considered))
        rules = [r for r in listed(report.get("rules")) if isinstance(r, dict)
                 and str(r.get("enabled", "")).strip().lower() in ("true", "1", "yes")
                 and str(r.get("direction", "")).strip().lower() == "inbound" and applies(r)]
        actions = {str(r.get("action", "")).strip().lower() for r in rules}
        if "block" in actions:
            return Verdict("blocked", MESSAGES["blocked"], "an enabled inbound Block rule names this program")
        if "allow" in actions:
            return Verdict("allowed", None, "an enabled inbound Allow rule names this program")
        inbound = {str(p.get("inbound", "")).strip().lower() for p in considered.values() if is_on(p)}
        if inbound == {"allow"}:
            return Verdict("open", None, "the firewall's default for inbound is Allow")
        return Verdict("no_rule", MESSAGES["no_rule"], "the firewall is on and no rule names this program")
    except Exception as e:                                           # noqa: BLE001 -- unreadable means unknown, never alarming
        return Verdict("unknown", None, f"could not read the report: {type(e).__name__}")


Runner = Callable[[list[str], dict[str, str], float], "tuple[int, str]"]


def _run_powershell(argv: list[str], env: dict[str, str], timeout: float) -> tuple[int, str]:
    p = hostos.run(argv, capture_output=True, text=True, timeout=timeout, env=env, stdin=subprocess.DEVNULL)
    return p.returncode, p.stdout or ""


def powershell_argv() -> list[str]:
    """The command line that runs ``SCRIPT``. ``-EncodedCommand`` (base64 of UTF-16LE) so no quoting or line break of ours can be
    mangled on the way to PowerShell."""
    import base64
    encoded = base64.b64encode(SCRIPT.encode("utf-16-le")).decode("ascii")
    return ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-EncodedCommand", encoded]


def check(run: Runner | None = None, exes: list[str] | None = None, timeout: float = 45.0) -> Verdict:
    """Ask Windows. Never raises; any failure is ``unknown``."""
    exes = exes or program_paths()
    env = {**os.environ, "PP_FW_EXE": "|".join(exes)}
    argv = powershell_argv()
    try:
        code, out = (run or _run_powershell)(argv, env, timeout)
    except Exception as e:                                           # noqa: BLE001
        return Verdict("unknown", None, f"could not ask Windows: {type(e).__name__}")
    if code != 0 or not out.strip():
        return Verdict("unknown", None, f"PowerShell answered {code}")
    try:
        report = json.loads(out.strip().splitlines()[-1])
    except ValueError:
        return Verdict("unknown", None, "PowerShell's answer was not JSON")
    return decide(report) if isinstance(report, dict) else Verdict("unknown", None, "unexpected answer")


# ------------------------------------------------------------------------------------------------- the hub's one answer
_lock = threading.Lock()
_current: Verdict | None = None


def current() -> Verdict | None:
    with _lock:
        return _current


def _set(v: Verdict) -> None:
    global _current
    with _lock:
        before, _current = _current, v
    if before is None or before.state != v.state:
        if v.message:
            log.warning("%s", v.message)
        else:
            log.info("firewall: %s (%s)", v.state, v.detail)


def health() -> dict[str, Any]:
    """The ``lan`` entry of GET /v1/health. EMPTY off Windows, so a Mac's answer is byte for byte what it was."""
    v = current()
    if not hostos._on_windows() or v is None:
        return {}
    return {"lan": {"firewall": v.state, "phones_can_reach_this_pc": v.phones_can_reach, "message": v.message}}


async def watch(check_fn: Callable[[], Verdict] = check, *, first_delay: float = 3.0, every: float = 120.0,
                sleep: Callable[[float], Any] = asyncio.sleep) -> None:
    """Check shortly after the hub starts listening (so a prompt has been raised), then every ``every`` seconds until the answer
    is good (or has been unreadable three times), then stop: the customer may click Allow at any time, and once it is allowed there is nothing more to learn."""
    await sleep(first_delay)
    unknown = 0
    while True:
        v = await asyncio.to_thread(check_fn)
        _set(v)
        if v.state in ("open", "allowed"):
            return
        unknown = unknown + 1 if v.state == "unknown" else 0
        if unknown >= 3:                 # Windows will not tell us; stop asking rather than run PowerShell for ever
            return
        await sleep(every)
