"""Which Claude sign-in the hub is using, and signing in to one from the phone.

THIS IS A PORT, NOT A DESIGN. The source is `owlka-desktop/src-tauri/src/claude_login.rs`, and the names below
follow it so the two stay recognisably the same solution:

    The reference app (Rust)                         here (Python)
    -----------------------------------  ------------------------------------------------
    ClaudeAccount / parse_status_json    ClaudeAccount / parse_status_json
    current_account / default_dir_account account_for(config_dir)
    account_result_from_stdout           account_result_from_stdout
    extract_url                          extract_url
    start_phone_login -> StartOutcome    start_phone_login -> StartOutcome
    complete_phone_login -> LoginResult  complete_phone_login -> LoginResult
    PENDING_LOGIN (one global slot)      _pending (one global slot)

THE SOURCE OF TRUTH FOR "WHO IS SIGNED IN" IS `claude auth status --json`, and nothing else. It returns
`{loggedIn, authMethod, email, subscriptionType, orgId, configDirectory, ...}`. An earlier note in this
project said the email could not be determined; that was wrong, and it was wrong because nobody asked the
CLI. `.claude.json` holds only an opaque user id and the keychain holds credentials, and neither is a
place to read an identity from. No hash is ever shown as if it were an account name.

THE KEYCHAIN ENTRY IS PER CONFIG DIR (Owlka's header comment, measured on a real Mac): `Claude Code-
credentials`, `Claude Code-credentials-36d04586`, ... The CLI derives the service name from the config
dir, so `CLAUDE_CONFIG_DIR` decides WHICH credential a spawned `claude` reads, and a child that does not
state it authenticates as a different account and exits 1. That is why every call here states the dir
explicitly, and why "which sign-in" is a question about a directory.

WHAT DIFFERS FROM THE REFERENCE APP, and why:
  * Owlka has ONE isolated dir (its gate dir) and one default. This Mac can hold several, so
    `sign_ins()` reports each one the hub could use and `use_sign_in()` switches between them. The
    candidate list is `claude_cli.config_dir_candidates()`, the same one discovery sweeps, so what the
    screen shows is exactly what the hub would try.
  * Owlka reads status with the gate dir applied and the default with `CLAUDE_CONFIG_DIR` removed. The
    hub's discovery already treats candidate `None` as "the environment's own dir", so that is what
    `None` means here too; the real path is read back from the CLI's own `configDirectory`.
  * No `logout`: nothing in this app needs the customer to sign a Mac OUT of Claude, and a route that
    destroys a sign-in is not one to add on spec.
  * The reference app parks a tokio child; this parks an asyncio subprocess. Same one-slot rule: a fresh start
    supersedes a stale one, and the superseded child is killed.

THREAT MODEL, stated so this is not reviewed against one it never claimed: this defends against ACCIDENTS
-- a token, code or sign-in link ending up in a log or an error message, or a sign-in aimed at a directory
nobody chose. It is not a boundary against someone who already holds the hub's bearer token, who can
already ask the hub for everything it can do.

SECRETS. The ONLY secret that crosses this module is the sign-in link (it carries the PKCE challenge) and
the code the customer pastes back. The link goes out in exactly one reply body, because the customer must
open it. The code goes to the child's stdin and nowhere else. Neither is logged, neither is put in an
error, and the CLI's own output is never echoed -- only the scraped link is kept.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .. import hostos
from . import autodetect, claude_locate
from .providers import claude_cli
from .providers.claude_cli import ClaudeCLIProvider, config_dir_candidates, remember_config_dir

log = logging.getLogger(__name__)

#: The id the app uses for "Claude Code's own standard sign-in" (candidate `None`).
STANDARD_ID = "default"

STATUS_TIMEOUT_S = 20.0
#: How long a parked sign-in may wait for its pasted code. Owlka's `LOGIN_TIMEOUT`.
LOGIN_TIMEOUT_S = 300.0
#: How long the CLI gets to print its link. The reference app's `URL_WAIT`.
URL_WAIT_S = 20.0
#: Comfortably under the phone's request deadline. The reference app waits 40 s for the same reason.
EXCHANGE_WAIT_S = 40.0
#: A pasted code is a short opaque string. Bounded and printable-only, so nothing the customer (or
#: anything else) sends can add a second line to the child's stdin.
_CODE_RE = re.compile(r"^[^\s\x00-\x1f\x7f]{4,2048}$")


@dataclass
class ClaudeAccount:
    """`claude auth status --json`, as the reference app's `ClaudeAccount`, plus the dir the CLI says it
    read."""

    logged_in: bool = False
    plan: str | None = None          # "max" | "pro" | "free" -- None for console/API auth
    email: str | None = None
    auth_method: str | None = None   # "claude.ai" | "console"
    config_directory: str | None = None

    def to_dict(self) -> dict:
        return {"signed_in": self.logged_in, "email": self.email, "plan": self.plan,
                "auth_method": self.auth_method}


def parse_status_json(s: str) -> ClaudeAccount | None:
    """The reference app's `parse_status_json`. Tolerant of missing FIELDS, NOT of unparseable JSON.

    `None` on garbage, never a fabricated signed-out account: conflating "could not read" with "signed
    out" is the exact bug Owlka's review of #839 found, where a spawn hiccup read as a confirmed
    sign-out and fired an alert.
    """
    try:
        v = json.loads(s.strip())
    except ValueError:
        return None
    if not isinstance(v, dict):
        return None

    def text(key: str) -> str | None:
        x = v.get(key)
        return x if isinstance(x, str) and x else None

    return ClaudeAccount(logged_in=v.get("loggedIn") is True, plan=text("subscriptionType"),
                         email=text("email"), auth_method=text("authMethod"),
                         config_directory=text("configDirectory"))


def account_result_from_stdout(stdout: bytes, context: str) -> ClaudeAccount:
    """Owlka's `account_result_from_stdout`: unparseable output raises, it never reads as signed out.

    The message names the caller and says nothing of what was printed -- the reference app's version
    quotes the stdout, which is fine for a desktop log and not for a reply a phone will show.
    """
    acct = parse_status_json(stdout.decode("utf-8", "replace"))
    if acct is None:
        raise ValueError(f"{context} produced output that could not be read")
    return acct


async def account_for(config_dir: str | None) -> ClaudeAccount:
    """Who is signed in at `config_dir` (`None` = the environment's own). Raises if it cannot be read.

    Ports `current_account` and `default_dir_account`. Exits non-zero when logged out yet still prints
    `{"loggedIn":false}`, so stdout is parsed whatever the exit code.
    """
    binary = ClaudeCLIProvider._binary()
    proc = await claude_cli.spawn(
        *claude_locate.launch_argv(binary, "auth", "status", "--json"), stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
        env=ClaudeCLIProvider._env(config_dir), cwd=os.path.expanduser("~"))
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout=STATUS_TIMEOUT_S)
    except asyncio.TimeoutError:
        hostos.kill_child(proc)
        await proc.wait()                  # reaped, or a hub running for weeks collects zombies
        raise
    finally:
        hostos.release(proc)
    return account_result_from_stdout(out, "claude auth status --json")


# ---- describing a sign-in in words a non-engineer can act on ------------------------------------------------
def _tilde(path: str) -> str:
    home = str(Path.home())
    return "~" + path[len(home):] if path == home or path.startswith(home + os.sep) else path


def _standard_dir() -> str:
    return str(Path.home() / ".claude")


def _where(config_dir: str | None, is_standard: bool) -> str:
    if is_standard:
        return "Claude Code's standard sign-in on this Mac"
    path = config_dir or ""
    app = claude_cli.owning_app(path)
    if app:
        return f"A separate sign-in kept by another app ({app})"
    return f"A separate sign-in ({_tilde(path)})" if path else "A separate sign-in"


def _plan_name(plan: str | None) -> str | None:
    return f"{plan.strip().capitalize()} plan" if plan and plan.strip() else None


def _who(acct: ClaudeAccount) -> str:
    """The honest label for an account: the email if the CLI gave one, otherwise what it did give."""
    if acct.email:
        return acct.email
    if acct.auth_method == "console":
        return "an Anthropic Console account (it reports no email)"
    return "a Claude account (it reports no email)"


@dataclass
class SignIn:
    id: str
    config_dir: str | None
    account: ClaudeAccount | None       # None = the CLI could not be read for this dir
    is_standard: bool
    in_use: bool = False

    def to_dict(self) -> dict:
        a = self.account
        path = (a.config_directory if a and a.config_directory else self.config_dir) or _standard_dir()
        signed_in = bool(a and a.logged_in)
        return {
            "id": self.id,
            "where": _where(path, self.is_standard),
            "folder": _tilde(path),
            "is_standard": self.is_standard,
            "in_use": self.in_use,
            "signed_in": signed_in,
            "readable": a is not None,
            # Only when signed in: a signed-out dir has no account to name, and showing a stale one
            # would be the same lie in a different place.
            "email": a.email if signed_in else None,
            "plan": _plan_name(a.plan) if signed_in and a else None,
            "auth_method": a.auth_method if signed_in and a else None,
            "label": (_who(a) if signed_in and a else
                      "Could not be checked" if a is None else "Signed out"),
        }


async def sign_ins() -> list[SignIn]:
    """Every sign-in the hub could use, with who is signed in at each. Nothing is spawned except the
    cheap `claude auth status`; no model call is made."""
    cands = config_dir_candidates()

    async def one(d: str | None) -> SignIn:
        try:
            acct: ClaudeAccount | None = await account_for(d)
        except Exception:
            # Could not be read. Reported as UNREADABLE, not as signed out -- see parse_status_json.
            acct = None
        path = (acct.config_directory if acct and acct.config_directory else None) or d or _standard_dir()
        is_standard = os.path.realpath(path) == os.path.realpath(_standard_dir())
        return SignIn(id=STANDARD_ID if d is None else d, config_dir=d, account=acct, is_standard=is_standard)

    found = list(await asyncio.gather(*(one(d) for d in cands)))
    pref = claude_cli.load_preference()
    match = _match_preference(found, pref) if pref else None
    if match is not None:
        # THE CUSTOMER'S CHOICE WINS, and is re-applied: if discovery had moved the hub elsewhere while
        # their account was signed out, signing back in puts it back without being asked again.
        claude_cli.remember_config_dir(match.config_dir)
        pick: SignIn | None = match
    else:
        chosen = claude_cli.chosen_config_dir()
        if chosen is not claude_cli._UNSET:
            pick = next((s for s in found if s.config_dir == chosen), None)
        else:
            # Discovery has not run yet. It takes the first that answers, in this same order.
            pick = next((s for s in found if s.account and s.account.logged_in), None)
    if pick is not None:
        pick.in_use = True
        claude_cli.announce_choice(pick.config_dir, candidates=len(found),
                                   how="the customer's saved choice" if match is not None
                                   else "the one in use when the AI screen was read")
    return found


def _same_folder(a: str | None, b: str | None) -> bool:
    return bool(a and b and os.path.realpath(a) == os.path.realpath(b))


def _folder_of(s: SignIn) -> str:
    return (s.account.config_directory if s.account and s.account.config_directory else None) \
        or s.config_dir or _standard_dir()


def _match_preference(found: list[SignIn], pref: dict) -> SignIn | None:
    """The signed-in sign-in the customer chose. By ACCOUNT first: the same email wherever it now lives,
    preferring the remembered folder. An account with no email (Console) can only be matched by folder."""
    live = [s for s in found if s.account and s.account.logged_in]
    email = pref.get("email")
    # An account with NO email (Console) can only be identified by its folder. Intended and reviewed: there
    # is nothing else to match on, and a folder match is the honest best available.
    if email:
        same = [s for s in live if s.account.email == email]
        return next((s for s in same if _same_folder(_folder_of(s), pref["folder"])), same[0] if same else None)
    return next((s for s in live if _same_folder(_folder_of(s), pref["folder"])), None)


def preference_problem(found: list[SignIn]) -> str | None:
    """Why the customer's saved choice is NOT the one in use, in plain words, or None if it is fine/unset."""
    pref = claude_cli.load_preference()
    if pref is None or _match_preference(found, pref) is not None:
        return None
    who = pref.get("email") or "the sign-in you chose"
    there = next((s for s in found if _same_folder(_folder_of(s), pref["folder"])), None)
    if there is not None and there.account is None:
        why = "could not be checked just now"
    elif there is not None and there.account is not None and there.account.logged_in:
        # The folder is still there but a DIFFERENT account is signed in to it. That is not "signed out".
        why = "is no longer in that place"
    elif there is not None:
        why = "is signed out"
    else:
        why = "is no longer on this Mac"
    return f"You chose {who}, but that sign-in {why}. "


def remember_choice(s_account: ClaudeAccount | None, config_dir: str | None) -> None:
    """Persist an explicit choice. The folder is the CLI's own `configDirectory` where it gave one."""
    folder = (s_account.config_directory if s_account and s_account.config_directory else None) \
        or config_dir or _standard_dir()
    claude_cli.save_preference(s_account.email if s_account else None, folder)


def describe(found: list[SignIn], installed: bool = True) -> dict:
    """The reply for the AI screen. `notice` is written for a person, and is set whenever the sign-in in
    use is not the Mac's standard one -- being surprised by that was the whole complaint."""
    if not installed:
        return {"installed": False, "in_use": None, "sign_ins": [],
                "notice": "Claude Code is not installed on this Mac, so there is no Claude sign-in to use.",
                "headline": "Claude is not installed", "sign_in_pending": pending_login_active()}
    using = next((s for s in found if s.in_use), None)
    standard = next((s for s in found if s.is_standard), None)
    notice: str | None = None
    if using is None or not (using.account and using.account.logged_in):
        headline = "Not signed in to Claude"
        notice = "No Claude sign-in on this Mac is working. Sign in below and AI will start working."
        using = None
    else:
        a = using.account
        plan = _plan_name(a.plan)
        headline = f"Signed in as {_who(a)}" + (f" ({plan})" if plan else "")
        if not using.is_standard:
            std = ("signed out" if standard and standard.account and not standard.account.logged_in
                   else f"signed in as {_who(standard.account)}"
                   if standard and standard.account else "could not be checked")
            verb = "" if std == "could not be checked" else "is "
            notice = (f"PrinterPilot is using a different sign-in from this Mac's standard Claude one. "
                      f"It is using {(w := using.to_dict()['where'])[:1].lower() + w[1:]}, signed in as {_who(a)}. "
                      f"This Mac's standard Claude sign-in {verb}{std}. "
                      f"Whatever PrinterPilot asks Claude counts against that account's subscription. "
                      f"If that is not the one you want, use or sign in to your own below.")
    lost = preference_problem(found)
    if lost:
        notice = lost + ("PrinterPilot is using another sign-in for now. " if using else
                         "No other sign-in works either. ") + "Sign in again to go back to it." \
            + (f" {notice}" if notice else "")
    return {"installed": True, "in_use": using.id if using else None,
            "sign_ins": [s.to_dict() for s in found], "notice": notice, "headline": headline,
            "sign_in_pending": pending_login_active()}


async def status_payload() -> dict:
    try:
        ClaudeCLIProvider._binary()
    except Exception:
        return describe([], installed=False)
    return describe(await sign_ins())


def resolve_target(raw: Any) -> tuple[bool, str | None]:
    """(ok, config_dir) for an id sent by the app. Only a sign-in the hub already knows about is
    accepted -- never an arbitrary path -- so this cannot be aimed at a directory nobody chose."""
    if raw is None or raw == STANDARD_ID:
        return True, None
    if isinstance(raw, str) and raw in [c for c in config_dir_candidates() if c is not None]:
        return True, raw
    return False, None


# ---- phone-driven sign-in: two steps, the code is pasted from the phone -------------------------------------
def extract_url(line: str) -> str | None:
    """The reference app's `extract_url`. The CLI wraps its link in an OSC-8 hyperlink, so a control
    character ends it too -- without that the escape terminator and the duplicate plain-text copy are
    swallowed into one giant "link"."""
    start = line.find("https://")
    if start < 0:
        return None
    tail = line[start:]
    m = re.search(r"[\s\"')]|[\x00-\x1f\x7f]", tail)
    return tail[: m.start()] if m else tail


@dataclass
class StartOutcome:
    """The reference app's `StartOutcome`: either a link to open, or "already signed in"."""
    url: str | None = None
    already: ClaudeAccount | None = None


@dataclass
class LoginResult:
    ok: bool
    account: ClaudeAccount = field(default_factory=ClaudeAccount)
    error: str | None = None


class LoginError(Exception):
    """A refusal whose text is already safe to show a customer."""

    def __init__(self, reason: str, fix: str = "", status: int = 422):
        super().__init__(reason)
        self.reason, self.fix, self.status = reason, fix, status


@dataclass
class _Pending:
    proc: Any
    target: str | None
    started: float
    drains: list = field(default_factory=list)
    timer: Any = None                  # the reaper; cancelled whenever the slot is taken


_pending: _Pending | None = None
_reapers: set = set()
# Created lazily: a Lock built at import time can bind the wrong event loop.
_lock: asyncio.Lock | None = None


def _slot_lock() -> asyncio.Lock:
    global _lock
    if _lock is None:
        _lock = asyncio.Lock()
    return _lock


def pending_login_active() -> bool:
    return _pending is not None and time.monotonic() - _pending.started <= LOGIN_TIMEOUT_S


async def _reap(p: _Pending) -> None:
    """A parked sign-in nobody finished. Without this it would sit until the NEXT attempt replaced it, and
    we do not know that the real CLI gives up waiting on stdin by itself."""
    global _pending
    async with _slot_lock():
        mine = _pending is p
        if mine:
            _pending = None
    if mine:
        await _kill(p)


async def _kill(p: _Pending) -> None:
    if p.timer is not None:
        p.timer.cancel()
    for t in p.drains:
        t.cancel()
    try:
        if p.proc.returncode is None:
            hostos.kill_child(p.proc)
        await p.proc.wait()
    except ProcessLookupError:
        pass
    finally:
        hostos.release(p.proc)


def _login_env(config_dir: str | None) -> dict[str, str]:
    env = ClaudeCLIProvider._env(config_dir)
    # PHONE-ONLY. The CLI's convenience auto-open of the MAC's browser is the opposite of what we want
    # (Owlka: "it opened Claude on the MacBook, not the phone"). Best effort, fail-open, as Owlka's: a
    # stray Mac tab is harmless and the sign-in still completes from the phone.
    if sys.platform == "win32":
        # W6. Windows has no /usr/bin/true. Same intent, same fail-open: a program that is always in System32 and does nothing
        # with the link, so no tab opens on the PC. Not found: the PC's own browser may open one, which is harmless.
        stand_in = claude_locate.browser_stand_in()
        if stand_in:
            env["BROWSER"] = stand_in
        return env
    env["BROWSER"] = "/usr/bin/true"
    env["DISPLAY"] = ""
    return env


async def start_phone_login(config_dir: str | None) -> StartOutcome:
    """Step 1: spawn `claude auth login --claudeai`, scrape the link it prints, park the live child.

    The child is parked because its PKCE verifier lives in-process: the code must reach the SAME process
    that minted the challenge. Ports the reference app's `start_phone_login`.
    """
    global _pending
    try:
        binary = ClaudeCLIProvider._binary()
    except Exception:
        raise LoginError("Claude Code is not installed on this Mac.",
                         "Install Claude Code on the Mac, then try again.", 409) from None

    # Don't disrupt an already-authed dir -- report it as connected.
    try:
        acct = await account_for(config_dir)
        if acct.logged_in:
            return StartOutcome(already=acct)
    except Exception:
        pass                               # unreadable is not a reason to refuse; the login may still work

    try:
        proc = await claude_cli.spawn(
            *claude_locate.launch_argv(binary, "auth", "login", "--claudeai"), stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            env=_login_env(config_dir), cwd=os.path.expanduser("~"))
    except OSError:
        raise LoginError("Claude sign-in could not be started.", "Try again.", 503) from None

    loop = asyncio.get_running_loop()
    got: asyncio.Future[str] = loop.create_future()

    async def drain(stream) -> None:
        # Both streams are drained to EOF even after the link is found, so the child's pipes never fill
        # and block it while the customer approves on the phone. Nothing read is kept or logged.
        try:
            while True:
                line = await stream.readline()
                if not line:
                    return
                u = extract_url(line.decode("utf-8", "replace"))
                if u and not got.done():
                    got.set_result(u)
        except asyncio.CancelledError:
            raise
        except Exception:
            return

    drains = [asyncio.ensure_future(drain(proc.stdout)), asyncio.ensure_future(drain(proc.stderr))]
    cand = _Pending(proc=proc, target=config_dir, started=time.monotonic(), drains=drains)
    try:
        url = await asyncio.wait_for(asyncio.shield(got), timeout=URL_WAIT_S)
    except asyncio.TimeoutError:
        # Killed here while still owned locally, so the slot -- and any healthy login parked in it -- is
        # never touched.
        await _kill(cand)
        raise LoginError("Could not start the Claude sign-in.", "Please try again.", 503) from None
    except BaseException:
        await _kill(cand)
        raise

    def _fire() -> None:
        # HELD in a module set: the loop keeps only a weak reference to a task, so an unreferenced reaper
        # could be garbage-collected before it ran and the parked login would never be reaped.
        t = asyncio.ensure_future(_reap(cand))
        _reapers.add(t)
        t.add_done_callback(_reapers.discard)

    cand.timer = loop.call_later(LOGIN_TIMEOUT_S, _fire)
    async with _slot_lock():
        old, _pending = _pending, cand
    if old is not None:
        await _kill(old)
    log.info("Claude sign-in started from the phone.")      # no link, no code
    return StartOutcome(url=url)


async def complete_phone_login(code: str) -> LoginResult:
    """Step 2: deliver the pasted code to the parked child, wait for the exchange, then re-read `claude
    auth status` as the source of truth. Ports the reference app's `complete_phone_login`."""
    global _pending
    code = (code or "").strip()
    if not _CODE_RE.match(code):
        return LoginResult(False, error="That does not look like a sign-in code. Copy it again from the page.")
    async with _slot_lock():
        p, _pending = _pending, None
    if p is None:
        return LoginResult(False, error="No Claude sign-in is in progress. Tap Sign in and try again.")
    if p.timer is not None:
        p.timer.cancel()
    if time.monotonic() - p.started > LOGIN_TIMEOUT_S:
        await _kill(p)
        return LoginResult(False, error="Sign-in took too long. Tap Sign in to start again.")
    # The slot is already empty, so if the phone drops the connection and this handler is cancelled
    # mid-delivery or mid-wait, nothing else will ever kill the child. Same rule as `start_phone_login`.
    try:
        try:
            p.proc.stdin.write(f"{code}\n".encode())
            await p.proc.stdin.drain()
            p.proc.stdin.close()           # EOF, so the CLI proceeds with the exchange
        except (BrokenPipeError, ConnectionResetError, OSError):
            await _kill(p)
            return LoginResult(False, error="Could not deliver the code. Tap Sign in to try again.")
        try:
            await asyncio.wait_for(p.proc.wait(), timeout=EXCHANGE_WAIT_S)
        except asyncio.TimeoutError:
            await _kill(p)
            return LoginResult(False, error="Sign-in did not finish in time. Try again.")
    except BaseException:
        await _kill(p)
        raise
    for t in p.drains:
        t.cancel()
    hostos.release(p.proc)
    try:
        acct = await account_for(p.target)
    except Exception:
        # The exchange finished but we cannot READ the result. Not claimed as success (we cannot see it),
        # and not claimed as failure either: the customer may well be signed in.
        return LoginResult(False, error="The sign-in finished, but the Mac could not confirm it. "
                                        "Pull down to refresh to check.")
    if not acct.logged_in:
        return LoginResult(False, error="That code did not complete the sign-in. Tap Sign in to try again.")
    # The customer just signed in on purpose, so this is the one to use -- and the "nothing answered"
    # memory, which would otherwise keep saying no for a few seconds, is cleared.
    remember_config_dir(p.target)
    remember_choice(acct, p.target)
    claude_cli._failed_sweep_at = None
    autodetect._reset_cache()
    return LoginResult(True, account=acct)


async def use_sign_in(config_dir: str | None) -> None:
    """Switch to a sign-in the hub already knows about, if it is signed in. Raises `LoginError` if not."""
    try:
        acct = await account_for(config_dir)
    except Exception:
        raise LoginError("That sign-in could not be checked.", "Try again in a moment.", 503) from None
    if not acct.logged_in:
        raise LoginError("That sign-in is signed out.", "Sign in to it first, then switch to it.", 409)
    remember_config_dir(config_dir)
    remember_choice(acct, config_dir)
    claude_cli._failed_sweep_at = None
    autodetect._reset_cache()
    log.info("AI switched to a different Claude sign-in at the customer's request.")
