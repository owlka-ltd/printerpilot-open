"""Claude through the `claude` command on the customer's own Mac, on their own subscription.

This one asks for nothing: if the customer has Claude Code signed in on the Mac that runs the hub, the app's AI
features work, and no key is ever typed, stored or transmitted.

THIS REUSES THE REFERENCE APP'S RULES RATHER THAN INVENTING ITS OWN. He was right, and the first version of
this file was measurably worse for not doing it. The reference app solved the same problem in
`owlka-desktop/src-tauri/crates/owlka-llm-spawn`, and two things came straight from there:

  * `STRIP_ENV` is the reference app's `strip_env_names()`, all TEN names. Stripping the API key alone -- which
    is what this file did first -- is NOT ENOUGH: `ANTHROPIC_BASE_URL`, `ANTHROPIC_API_URL`,
    `CLAUDE_CODE_USE_BEDROCK` and `CLAUDE_CODE_USE_VERTEX` each divert the CLI off the subscription and onto a
    metered path with no key present at all. That is the promise "your API tokens are never read or used"
    actually being kept, and it took a real incident to learn.
  * `FALLBACK_LADDER` is Owlka's `allowance::exhaustion_fallback_models`. When the subscription's
    allowance is used up, `claude` fails -- and without this the whole feature simply stops working for
    the rest of the window. The ladder retries DOWN the cost chain (Opus -> Sonnet -> Haiku) and never
    up, so running out can never silently move work onto a more expensive model.

`tests/test_llm_claude_cli_matches_owlka.py` reads the reference app's Rust source and fails if these
drift apart.

HOW IT IS KEPT LEAN. A bare `claude -p` loads the project's CLAUDE.md, rules and MCP servers: measured at
10,594 cache-creation plus 10,177 cache-read tokens to answer "reply with {\"a\":1}". With `--restricted`
(no project or local settings), `--strict-mcp-config`, `--exclude-dynamic-system-prompt-sections` and an
explicit `--system-prompt`, the same question costs 439 input tokens. Both measured on this Mac. It also
means the answer does not depend on whatever happens to be in the hub's working directory.

VISION GOES THROUGH THE READ TOOL, because `-p` takes text on stdin and has no image argument. The image
is written to a private temporary directory, `Read` is the ONLY tool allowed, and `--add-dir` scopes it to
that directory. Measured working end to end: a 64x64 red PNG, answer "Red", two turns. The file is deleted
whether or not the call succeeds.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import sys
import tempfile
import time
from datetime import datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any

from ... import hostos
from .. import claude_locate
from ..errors import NotConfigured, OutputError, ProviderError, ProviderExhausted  # noqa: F401  (re-exported: it lived here first)
from .base import Provider, image_mime, json_instruction, parse_json_object

log = logging.getLogger(__name__)


# The command, and the flags that make it predictable. Not configurable: these are not preferences, they
# are what makes one call cost 439 tokens instead of 20,771 and makes the answer independent of the cwd.
COMMAND = "claude"
BASE_FLAGS = ("-p", "--restricted", "--strict-mcp-config",
              "--exclude-dynamic-system-prompt-sections", "--output-format", "json")
TIMEOUT_S = 300.0

# The reference app's `strip_env_names()`, ported. Three jobs, and only the first is the obvious one:
#   (a) auth-bearing vars -- a token in any of these bills the API account instead of the subscription;
#   (b) endpoint and provider overrides -- these need no key at all to divert the CLI onto a metered
#       path, which is why stripping the key alone is not enough;
#   (c) session and telemetry markers inherited from a parent Claude session.
# STRIP_ENV and FALLBACK_LADDER are the reference app's, kept in ONE Python copy in the shared tab engine
# (claude_tab/llm.py), so the apps that share it cannot drift apart; tests/test_llm_claude_cli_matches_owlka.py pins
# them to the reference app's Rust.
from claude_tab.llm import _FAMILIES, FALLBACK_LADDER, STRIP_ENV, family_of, fallback_models, is_exhausted  # noqa: E402,F401
from claude_tab.llm import subscription_env  # noqa: E402
from claude_tab.llm import _EXHAUSTED_MARKERS, _HIT_LIMIT_RE  # noqa: E402,F401
from claude_tab.llm import SESSION_FLAGS as _TAB_SESSION_FLAGS, SESSION_STREAM_LIMIT as _TAB_STREAM_LIMIT  # noqa: E402

# WHICH SIGN-IN. One Mac can hold SEVERAL Claude Code sign-ins, and only some of them work.
#
# Claude Code keeps its state in a config directory -- `~/.claude` unless `CLAUDE_CONFIG_DIR` says
# otherwise -- and its OAuth credentials are filed in the login keychain under a service name DERIVED
# FROM THAT DIRECTORY. So two config dirs are two independent sign-ins: one can be live while the other
# is long expired, with no shared state and nothing on screen to say so.
#
# MEASURED ON THE USER'S MAC, inside the hub's own launchd session: ~/.claude -> exit 1, "Failed to
#   authenticate: OAuth session expired and
#                                     could not be refreshed"
#   .../com.owlka.desktop/claude-config -> exit 0, "OK"
# The keychain was never the problem: `security find-generic-password -s "Claude Code-credentials" -w`
# decrypted 297 bytes under launchd, rc 0, with no prompt. The hub was asking the one config dir on
# that Mac whose token had expired, and faithfully reporting what it was told.
#
# THE THREAT MODEL, stated so this is not reviewed against one it never claimed: this defends against
# the ACCIDENT of probing a signed-out config dir while a signed-in one sits beside it. It is not a
# security boundary. Every directory considered is readable by the same Unix user the hub already runs
# as, so this grants the hub no reach it did not already have.
CONFIG_DIR_ENV = "CLAUDE_CONFIG_DIR"

# A Claude Code config directory is identified by the state file Claude Code itself writes there. That
# is a product-neutral marker: it names no app, and an app that hosts Claude Code this way is found by
# the shape of what it leaves behind rather than by being on a list. Hardcoding one vendor's path here
# would fix exactly one Mac, which is the trap this comment exists to refuse.
# Either marker is enough. `.claude.json` is Claude Code's state file; `.credentials.json` is the
# file-based credential store it uses where the keychain is not available. A directory carrying
# either is a Claude Code config dir. Note the DEFAULT dir's state file canonically lives at
# `~/.claude.json`, beside `~/.claude` rather than inside it -- which costs nothing here, because
# the default is candidate `None` and is excluded by name regardless.
CONFIG_DIR_MARKERS = (".claude.json", ".credentials.json")

# One word in, one word out: the cheapest question that proves a sign-in works. Shared with the
# settings probe in `autodetect`, so discovery asks exactly one thing however it is reached.
DISCOVERY_PROMPT = "Reply with exactly: OK"
DISCOVERY_TIMEOUT_S = 45.0


def config_dir_candidates() -> list[str | None]:
    """Config dirs to try, best first. `None` means "leave the environment alone".

    `None` IS FIRST AND THAT IS THE WHOLE SAFETY PROPERTY. For virtually every customer it means
    `~/.claude`, it is signed in, it answers, and discovery stops there -- same one spawn as before,
    no extra cost and no behaviour change. The alternatives are reached only on a Mac where the
    ordinary answer has already failed, which is a Mac with no AI at all right now.
    """
    out: list[str | None] = [None]
    home = Path.home()
    # What `None` already resolves to, so it is never probed twice.
    seen = {os.environ.get(CONFIG_DIR_ENV) or str(home / ".claude")}
    roots = [home / ".claude", home / ".config/claude"]
    try:
        roots += sorted((home / "Library/Application Support").glob("*/claude-config"))
    except OSError:
        pass                                   # unreadable Application Support is not a reason to fail
    for cand in roots:
        s = str(cand)
        if s not in seen and any((cand / m).is_file() for m in CONFIG_DIR_MARKERS):
            seen.add(s)
            out.append(s)
    return out


# The config dir that last ANSWERED, as opposed to the one that ought to work. `_UNSET` is distinct
# from `None` because `None` is itself a valid answer ("the environment's own dir works").
_UNSET: Any = object()
_chosen_config_dir: Any = _UNSET

# WHEN THE LAST SWEEP FOUND NOTHING. A sweep costs one spawn per config dir, so without this a Mac
# with several signed-out dirs would re-sweep on EVERY request and turn one clear error into a slow
# one at scale. Held briefly on purpose, mirroring `autodetect._FAILURE_CACHE_S`: a failure is the
# answer we most want to stop being true, so the customer who signs in must not be told "no" for long.
_FAILED_SWEEP_HOLD_S = 15.0
_failed_sweep_at: float | None = None


def chosen_config_dir() -> Any:
    return _chosen_config_dir


def remember_config_dir(d: str | None) -> None:
    global _chosen_config_dir
    _chosen_config_dir = d


# WHOSE SIGN-IN IS THIS, IN WORDS. An app that hosts Claude Code keeps its sign-in at
# `~/Library/Application Support/<bundle id>/claude-config`, and a bundle id is not an answer to "whose
# account is this". Naming is a courtesy, not a gate: an id not listed here is still used, and is shown
# under its raw id, so this table can never stop the AI working -- it can only make the sentence kinder.
_APP_NAMES = {"com.owlka.desktop": "Owlka"}
_APP_DIR_RE = re.compile(r"/Library/Application Support/([^/]+)/claude-config/?$")


def owning_app(config_dir: str | None) -> str | None:
    """The app a config dir belongs to ("Owlka"), or its raw id if unknown, or None if it is not an app's."""
    m = _APP_DIR_RE.search(config_dir or "")
    return (_APP_NAMES.get(m.group(1), m.group(1))) if m else None


# What the log last said, so a choice is announced when it CHANGES and not on every request. `_UNSET` means
# nothing has been said yet.
_announced: Any = _UNSET


def announce_choice(d: str | None, *, candidates: int, how: str) -> None:
    """Say, in the log, which sign-in the hub is using. Once per change of choice.

    Before this the only trace was a warning from the discovery sweep, which named a path and not a count,
    and which a sign-in restored from the customer's saved choice never wrote at all. WARNING for any sign-in
    that is not the Mac's own: using someone else's subscription is exactly what must be easy to find later.
    """
    global _announced
    if d == _announced:
        return
    _announced = d
    if d is None:
        log.info("Claude sign-in in use: this Mac's own (%s). %d candidate sign-in(s) considered; %s.",
                 os.environ.get(CONFIG_DIR_ENV) or "~/.claude", candidates, how)
        return
    app = owning_app(d)
    whose = f"the one kept by {app}" if app else "a separate one"
    log.warning("Claude sign-in in use: %s, in %s, NOT this Mac's own. Its usage is billed to whichever "
                "Claude account that sign-in belongs to. %d candidate sign-in(s) considered; %s.",
                whose, d, candidates, how)


# ---- OWLKA'S ACCOUNTS ---------------------------------------------------------------------
# When the sign-in in use is OWLKA'S folder, a bare folder login is not enough: Owlka's folder can be signed out (its
# keychain item removed) while the accounts Owlka manages (``~/.claude/owlka_claude_accounts.json``, one long-lived
# subscription token each in the Keychain) work fine. So every ``claude`` the hub starts against that folder runs as an
# ACCOUNT, in Owlka's order, and moves to the next one on a usage limit or a lapsed login.
# All of the account logic is ``claude_tab.signin``; this file only says WHEN it applies.
# A customer Mac with no Owlka keeps the sweep above, unchanged: any other folder (or None) never gets a token.
# Subscription only: ``signin.env_for`` adds ``CLAUDE_CODE_OAUTH_TOKEN`` on top of an environment that has had every API
# key stripped; a token is never logged.
from contextvars import ContextVar  # noqa: E402
from claude_tab import signin as _signin  # noqa: E402

# The account the CURRENT call runs as. Set around a call by the account loops below; ``_env`` reads it.
_ACCOUNT: ContextVar[str | None] = ContextVar("printerpilot_claude_account", default=None)


def uses_owlka_accounts(config_dir: Any) -> bool:
    """Is ``config_dir`` Owlka's sign-in folder (so its accounts apply)?"""
    return isinstance(config_dir, str) and owning_app(config_dir) == "Owlka"


def accounts_in_play() -> bool:
    """Do calls with the hub's chosen sign-in run on Owlka's accounts?"""
    _restore_preference_once()
    return uses_owlka_accounts(_chosen_config_dir)


def accounts_to_try() -> list[str]:
    """The accounts for one call: Owlka's order without the capped ones; but when no ADDED account is left (all capped, an
    hour ago or by Owlka's note), every one again, since a cap may be per model or already over, and the alternative is the
    signed-out folder alone."""
    live, every = account_order(), account_order(include_capped=True)
    has = lambda ids: any(a != _signin.DEFAULT_ID for a in ids)  # noqa: E731
    return live if has(live) or not has(every) else every


def account_order(include_capped: bool = False) -> list[str]:
    """Owlka's account ids in the order to try them (capped ones left out unless ``include_capped``)."""
    return _signin.order(include_capped=include_capped)


# ---- THE CUSTOMER'S CHOICE OF SIGN-IN, kept across restarts -----------------------------------------------
# He picked an account and the hub must still be using it tomorrow. A choice held only in memory made a restart fall
# back to "the first that answers", which is "I told it and it ignored me".
#
# STORED AS AN IDENTITY, WITH A PATH AS A HINT. `email` is who the customer chose; `folder` is where it was
# when they chose it. A folder can move or be re-used by a different account, an email says what was meant,
# so claude_login matches on both and prefers the email. `folder` earns its place because it is the only
# thing that can be applied at start-up WITHOUT spawning `claude` to ask who is signed in where.
#
# Written only by an explicit act (switching, or signing in from the phone), NEVER by discovery: a sweep
# that moved the hub because the chosen account was signed out must not overwrite what the customer chose,
# or the choice would be lost the first time a token expired.
_restored = False


def load_preference() -> dict | None:
    import json
    from ... import paths
    try:
        v = json.loads(paths.claude_signin_path().read_text())
    except (OSError, ValueError):
        return None
    if not isinstance(v, dict) or not isinstance(v.get("folder"), str):
        return None
    email = v.get("email")
    return {"email": email if isinstance(email, str) and email else None, "folder": v["folder"]}


def save_preference(email: str | None, folder: str) -> None:
    """Atomic and private, as llm.json is. Best effort: failing to remember must not fail the sign-in."""
    import json
    from ... import paths
    p = paths.claude_signin_path()
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as fh:
            json.dump({"email": email, "folder": folder}, fh)
        # Explicit chmod, as llm.json does: the 0o600 above only applies when the file is CREATED, so a stale
        # .tmp with looser permissions would otherwise keep them.
        hostos.make_private(tmp)
        os.replace(tmp, p)
    except OSError:
        log.warning("Could not save which Claude sign-in was chosen; it will be forgotten at the next restart.")


def _restore_preference_once() -> None:
    """Apply the saved choice, no spawn. Once per process: after a failed sweep `forget_config_dir` must
    not hand control straight back to the dir that just failed."""
    global _restored, _chosen_config_dir
    if _restored:
        return
    _restored = True
    pref = load_preference()
    if pref is None or _chosen_config_dir is not _UNSET:
        return
    # DELIBERATELY APPLIED WITHOUT CHECKING THE EMAIL (reviewed, intended): checking would cost a spawn at
    # start-up on every Mac. `claude_login.sign_ins()` verifies the identity on the first status read and then
    # either corrects the hub -- when the chosen email turns up in another folder -- or SAYS SO, when the email
    # is gone and this folder now holds a different signed-in account. It is never silent, which is the property
    # that matters; it is not always a correction, which is why this comment no longer claims one.
    folder = os.path.realpath(pref["folder"])
    default = os.path.realpath(os.environ.get(CONFIG_DIR_ENV) or str(Path.home() / ".claude"))
    cands = config_dir_candidates()
    if folder == default:
        _chosen_config_dir = None
        announce_choice(None, candidates=len(cands), how="the customer's saved choice")
        return
    for c in cands:
        if c is not None and os.path.realpath(c) == folder:
            _chosen_config_dir = c
            announce_choice(c, candidates=len(cands), how="the customer's saved choice")
            return


def _reset_discovery() -> None:
    """Tests only. Named so that calling it in shipped code reads as the mistake it would be.

    BOTH globals, together. The failed-sweep memo leaking between tests made
    `test_an_ordinary_failure_is_not_retried` pass on another test's state while failing in
    isolation -- a green that pinned nothing.
    """
    global _chosen_config_dir, _failed_sweep_at, _restored, _announced
    _announced = _UNSET
    _chosen_config_dir = _UNSET
    _failed_sweep_at = None
    _restored = False


def forget_config_dir() -> None:
    """Re-open the question. Called when a remembered dir stops authenticating -- a token does expire
    eventually, and a cached choice that has gone stale must not outlive a hub that runs for weeks."""
    global _chosen_config_dir
    _chosen_config_dir = _UNSET


# The CLI's own wording, recorded from real sessions on this Mac (2026-09 to 2026-10):
#   You've hit your weekly limit · resets 5pm (Europe/London)
#   You've hit your weekly limit · resets Oct 18 at 2am (Europe/London)
#   You've hit your session limit · resets 6:30pm (Europe/London)
#   You've hit your session limit · resets 12:50am            (no zone)
# Nothing else has been seen, so nothing else is parsed: an unrecognised wording yields None and the
# caller says nothing about WHEN, which is better than a wrong day.
_RESET_RE = re.compile(
    r"\bresets (?:(?P<mon>[A-Z][a-z]{2}) (?P<day>\d{1,2}) at )?"
    r"(?P<h>\d{1,2})(?::(?P<m>\d{2}))?(?P<ap>am|pm)\b(?: \((?P<tz>[^)]*)\))?")
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def parse_reset(raw: str, now: datetime | None = None) -> datetime | None:
    """When the CLI says the allowance comes back, as an aware datetime in the Mac's local zone, or None.

    Pure. The time is read in the zone the CLI NAMED (falling back to the Mac's own when it names none),
    then converted to local. A bare time means its next occurrence after `now`; "Oct 18 at 2am" has no
    year, so it is the next such date, never one in the past. Anything that does not match exactly,
    including an unknown zone or an impossible clock time, is None.
    """
    m = _RESET_RE.search(raw)
    if not m:
        return None
    now = (now or datetime.now().astimezone())
    if now.tzinfo is None:
        now = now.astimezone()
    try:
        from zoneinfo import ZoneInfo
        # A parenthetical must resolve as a zone ("Europe/London", "UTC") or the time is not read at all:
        # skipping it would read someone else's clock as the Mac's, which is a silently wrong time.
        zone = ZoneInfo(m["tz"]) if m["tz"] is not None else now.tzinfo
        h, minute = int(m["h"]), int(m["m"] or 0)
        if not (1 <= h <= 12 and 0 <= minute <= 59):
            return None
        h = h % 12 + (12 if m["ap"] == "pm" else 0)
        here = now.astimezone(zone)
        if m["mon"]:
            if m["mon"] not in _MONTHS:
                return None
            at = here.replace(month=_MONTHS.index(m["mon"]) + 1, day=int(m["day"]), hour=h, minute=minute,
                              second=0, microsecond=0)
            if at <= here:
                at = at.replace(year=at.year + 1)
        else:
            at = here.replace(hour=h, minute=minute, second=0, microsecond=0)
            if at <= here:
                at += timedelta(days=1)
        return at.astimezone(now.tzinfo)
    except (ValueError, KeyError, OSError):      # bad date (Feb 30), unknown zone, no tz database
        return None


def describe_reset(at: datetime, now: datetime | None = None) -> str:
    """"at 3pm", "tomorrow at 2am", "Sunday at 2am", or "Sunday 25 Oct at 2am" -- the day is always
    named once it is not today, because a bare "2am" is the ambiguity this exists to remove. Days are
    counted on the Mac's local calendar."""
    now = now or datetime.now().astimezone()
    at = at.astimezone(now.tzinfo)
    clock = f"{(at.hour % 12) or 12}{'' if at.minute == 0 else f':{at.minute:02d}'}{'am' if at.hour < 12 else 'pm'}"
    days = (at.date() - now.date()).days
    if days <= 0:
        return f"at {clock}"
    if days == 1:
        return f"tomorrow at {clock}"
    if days < 7:
        return f"{at.strftime('%A')} at {clock}"
    return f"{at.strftime('%A')} {at.day} {_MONTHS[at.month - 1]} at {clock}"


async def spawn(*argv: str, **kw: Any) -> Any:
    """``asyncio.create_subprocess_exec`` on a Mac and Linux, exactly as before. On Windows the child goes into a Job Object
    (``hostos.spawn``), so a timeout or a cancelled turn ends Claude AND the tools and hooks it started."""
    if hostos._use_jobs():
        return await hostos.spawn(*argv, group=False, **kw)
    return await asyncio.create_subprocess_exec(*argv, **kw)


class ClaudeCLIProvider(Provider):
    """Claude via the local CLI. `base_url` and `key` are accepted and ignored -- there is no endpoint
    to point at and no key to hold, and the Provider constructor is shared with the HTTP providers."""

    kind = "claude_cli"
    needs_key = False
    needs_endpoint = False

    @staticmethod
    def _env(config_dir: Any = _UNSET, account: Any = _UNSET) -> dict[str, str]:
        # Subscription-only (all of STRIP_ENV), HOME, and the binary folders appended to PATH: the ONE copy in
        # ``claude_tab.llm.subscription_env`` (why PATH matters under launchd is written out below).
        env = subscription_env()

        # WHICH SIGN-IN TO USE. Default is whatever discovery settled on; pass `config_dir` explicitly
        # to probe one particular dir. `None` means leave the inherited environment untouched, which is
        # what a normal customer gets and what keeps `~/.claude` the answer for them.
        if config_dir is _UNSET:
            _restore_preference_once()
        chosen = _chosen_config_dir if config_dir is _UNSET else config_dir
        if chosen is not _UNSET and chosen is not None:
            env[CONFIG_DIR_ENV] = str(chosen)
        # RUN AS AN OWLKA ACCOUNT when the folder is Owlka's: the call's own account (an account loop set it, or the caller
        # passed ``account``), else the first in Owlka's order. An explicit ``config_dir`` with no ``account`` (the
        # sign-in screen's status and login probes) stays the bare folder: those ask about the FOLDER's login.
        if account is _UNSET:
            account = _ACCOUNT.get() if config_dir is _UNSET else None
            if account is None and config_dir is _UNSET and accounts_in_play():
                order = account_order()
                account = order[0] if order else None
        if account is not None and uses_owlka_accounts(chosen if chosen is not _UNSET else None):
            with_account = _signin.env_for(account, env)
            if with_account is not None:
                env = with_account
        # launchd starts the hub with no HOME, and `claude` finds the signed-in credentials under it: set by
        # ``subscription_env``.

        # AND IT NEEDS A USABLE PATH, which is what actually broke AI on the user's Mac.
        #
        # Measured on the live hub: launchd gives it `/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin` and
        # nothing else. Inheriting that, `claude` does NOT behave as it does from a terminal -- it exits
        # non-zero, or returns an envelope with no answer in it at all. The probe then reported "Claude Code
        # is installed but did not answer" and every AI feature was unavailable, on a Mac where `claude`
        # works perfectly in a shell.
        #
        # Finding the binary was not enough: `_binary()` already located it at ~/.local/bin/claude, and
        # it still failed. The CLI needs its own tools reachable once it is running, so the directories
        # go on PATH as well as being searched for the binary.
        #
        # Appended, never replaced: whatever launchd or a customer's setup provides stays first, and
        # only missing directories are added. A customer with an unusual install keeps it.
        # (``subscription_env`` does exactly that.)
        parts = [p for p in env.get("PATH", "").split(os.pathsep) if p]
        if sys.platform == "win32":
            # W6. The Mac's directories above are harmless here and name nothing; these are where Claude Code and the tools
            # it needs actually are on Windows. Appended, never replaced, for the same reason. The gate's reviewer (Owlka's
            # code) finds `claude` through this variable, and a hook inherits the CLI's environment, so setting it here is
            # how the Windows hook reaches it without a shell prefix.
            for extra in (str(Path.home() / ".local" / "bin"), str(Path(env.get("APPDATA", "")) / "npm")
                          if env.get("APPDATA") else ""):
                if extra and extra not in parts:
                    parts.append(extra)
            env["PATH"] = os.pathsep.join(p for p in parts if p)
            found = claude_locate.tool_dirs(claude_locate.windows_candidates())
            if found:
                env.setdefault("OWLKA_EXTRA_BIN_DIRS", found)
        return env

    @staticmethod
    def _candidates() -> list[str]:
        """Every `claude` on this Mac, official installer FIRST.

        ORDER MATTERS AND COST A WHOLE FEATURE. This Mac has two: ~/.local/bin/claude at 2.1.288 and
        /opt/homebrew/bin/claude at 2.1.233. The hub runs under launchd with
        PATH=/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin, so `shutil.which` -- which this used to
        consult first -- found the HOMEBREW one. That build does not know `--restricted`, so every call
        died with `error: unknown option '--restricted'`, and the probe reported "Claude Code is
        installed but did not answer" on a Mac where `claude` works perfectly in a terminal.
        ~/.local/bin is the official installer's default and is therefore tried first; `which` is last,
        for a customer whose install is somewhere else entirely.
        """
        if sys.platform == "win32":
            return claude_locate.windows_candidates()
        seen: list[str] = []
        for p in (Path.home() / ".local/bin" / COMMAND, Path("/opt/homebrew/bin") / COMMAND,
                  Path("/usr/local/bin") / COMMAND):
            if p.is_file() and os.access(p, os.X_OK) and str(p) not in seen:
                seen.append(str(p))
        found = shutil.which(COMMAND)
        if found and found not in seen:
            seen.append(found)
        return seen

    @staticmethod
    @lru_cache(maxsize=8)
    def _supports_restricted(binary: str) -> bool:
        """Does this build know the flags we rely on?

        Cached: it spawns `--help`, and the answer cannot change without the binary changing.
        """
        try:
            out = hostos.run(claude_locate.launch_argv(binary, "--help"), capture_output=True, timeout=20,
                             env=ClaudeCLIProvider._env())
            return b"--restricted" in out.stdout + out.stderr
        except Exception:
            return False

    @staticmethod
    def _binary() -> str:
        """The best `claude` on this Mac, or a plain-English refusal.

        Prefers one that supports `--restricted`, because that is what keeps a call to 439 tokens
        instead of 20,771 and stops the answer depending on the hub's working directory. An older build
        still WORKS -- it just costs more -- so a Mac with only an old one is not refused; `_run_once`
        drops the flags that build does not know. Refusing would be the wrong trade: no AI at all is
        worse for the customer than AI that loads more context than it needs.
        """
        candidates = ClaudeCLIProvider._candidates()
        if not candidates:
            raise NotConfigured("Claude Code is not installed on this Mac.",
                                "Install Claude Code and sign in, then try again.")
        for c in candidates:
            if ClaudeCLIProvider._supports_restricted(c):
                return c
        return candidates[0]

    @staticmethod
    async def _ask_once(binary: str, config_dir: Any, prompt: str, timeout: float
                        ) -> tuple[int | None, str, str]:
        """One throwaway call, for discovery, against ``config_dir``. Returns (exit code, stdout, stderr).

        Against OWLKA'S folder it runs as Owlka's accounts in turn (a signed-out folder is not a dead end while an
        account works): the first that answers, else the FIRST failure (the diagnosis for the customer)."""
        if not uses_owlka_accounts(config_dir):
            return await ClaudeCLIProvider._ask_account(binary, config_dir, _UNSET, prompt, timeout)
        first: tuple[int | None, str, str] | None = None
        for acct in account_order():
            code, out, err = await ClaudeCLIProvider._ask_account(binary, config_dir, acct, prompt, timeout)
            if ClaudeCLIProvider._answered(code, out):
                return code, out, err
            if first is None:
                first = (code, out, err)
            if _signin.is_usage_limit(err + out):
                _signin.mark_capped(acct)
        return first or await ClaudeCLIProvider._ask_account(binary, config_dir, _UNSET, prompt, timeout)

    @staticmethod
    async def _ask_account(binary: str, config_dir: Any, account: Any, prompt: str, timeout: float
                           ) -> tuple[int | None, str, str]:
        """One call as one account (``_UNSET``: none).

        Deliberately separate from `_run_once`: that one raises typed errors a customer sees, and
        discovery needs to look at a failure without turning it into one.
        """
        flags = [f for f in BASE_FLAGS
                 if ClaudeCLIProvider._supports_restricted(binary)
                 or f not in ("--restricted", "--exclude-dynamic-system-prompt-sections")]
        proc = await spawn(
            *claude_locate.launch_argv(binary, *flags, "--system-prompt", "Answer in one word.", prompt),
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=ClaudeCLIProvider._env(config_dir, account), cwd=tempfile.gettempdir())
        try:
            out, err = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        except asyncio.TimeoutError:
            hostos.kill_child(proc)
            await proc.wait()                  # reaped, or a hub running for weeks collects zombies
            raise
        finally:
            hostos.release(proc)
        return (proc.returncode, out.decode("utf-8", "replace"), err.decode("utf-8", "replace"))

    @staticmethod
    def _answered(code: int | None, out: str) -> bool:
        """Did that call carry a real answer?

        THE EXIT CODE IS NOT ENOUGH and nor is well-formed JSON -- the CLI reports a refusal inside a
        valid envelope with `is_error` set, so a run that "succeeded" can still carry no answer. This is
        `_result`'s test, as a predicate rather than an exception, and it is the same three checks.
        """
        if code != 0:
            return False
        try:
            data = json.loads(out)
        except ValueError:
            return False
        return (isinstance(data, dict) and not data.get("is_error")
                and isinstance(data.get("result"), str) and bool(data["result"].strip()))

    @staticmethod
    async def discover_config_dir(prompt: str, timeout: float) -> tuple[bool, int | None, str]:
        """Find a sign-in on this Mac that ANSWERS, and remember it. Returns (ok, code, text).

        The returned code and text are always the FIRST candidate's, never a later one's, because the
        first is the one whose diagnosis is right for the customer reading it: "sign in" is the useful
        thing to say about `~/.claude`, and a stray signed-out directory belonging to some other app is
        not something they should ever be told about.

        Answering is the only test, as it has to be. There is no file on disk that honestly says "this
        sign-in works" -- a credential can be present and expired, which is exactly the case this
        method was written for.
        """
        binary = ClaudeCLIProvider._binary()
        started_from = _chosen_config_dir     # for the compare-and-clear at the end
        candidates = config_dir_candidates()
        first: tuple[int | None, str] | None = None
        for d in candidates:
            try:
                code, out, err = await ClaudeCLIProvider._ask_once(binary, d, prompt, timeout)
            except asyncio.TimeoutError:
                if first is None:
                    first = (None, "__timeout__")
                continue
            except OSError as e:
                if first is None:
                    first = (None, f"__oserror__{e.strerror or e}")
                continue
            if first is None:
                first = (code, err + out)
            if ClaudeCLIProvider._answered(code, out):
                remember_config_dir(d)
                # SAID OUT LOUD, because using a sign-in other than the default is a surprising thing
                # to do silently. Names the directory, whose it is, and how many were considered.
                announce_choice(d, candidates=len(candidates), how="the first that answered")
                return True, code, err + out
        # Nothing answered. Leave the choice OPEN rather than remembering a failure: the customer is
        # about to be told to sign in, and the next probe must look again at whatever they signed into.
        #
        # ONLY IF NOBODY ELSE FOUND ONE WHILE WE LOOKED. Two requests can sweep concurrently, and a
        # sweep that started earlier can finish LAST: clearing unconditionally would wipe a good
        # choice another sweep had just recorded, and then hold the "nothing works" answer for the
        # full 15 s. Compare-and-clear, so a losing sweep cannot undo a winning one.
        global _failed_sweep_at
        if _chosen_config_dir is started_from:
            forget_config_dir()
            _failed_sweep_at = time.monotonic()
            log.warning("No Claude Code sign-in on this Mac answered (%d tried).", len(candidates))
        return (False, *(first or (None, "")))

    async def _run(self, prompt: str, system: str, *, extra: tuple[str, ...] = (),
                   cwd: str | None = None, timeout: float | None = None) -> str:
        """Ask Claude, falling DOWN the model ladder if the subscription's allowance is used up.

        WITHOUT THIS, hitting the cap stops every AI feature in the app until the window resets, and the
        customer is told only that Claude "could not answer" -- which is true and useless. The reference app
        learnt this the same way and the ladder here is its one.

        The retry is attempted ONLY on an exhaustion, never on an ordinary failure: a signed-out Claude
        or a crash would otherwise be retried three times over, turning one clear error into a slow one.
        """
        # Read when CALLED, not when this file loads: a default of TIMEOUT_S froze the 300 s value, so lowering it (in a test,
        # or a setting) did nothing and test_a_timeout_kills_and_reaps_the_process really waited 5 minutes.
        timeout = TIMEOUT_S if timeout is None else timeout
        try:
            return await self._ladder(prompt, system, extra=extra, cwd=cwd, timeout=timeout)
        except NotConfigured:
            # THIS SIGN-IN DOES NOT AUTHENTICATE -- but another on this Mac might, and that is the whole
            # defect being fixed here. Look for one and retry, ONCE.
            #
            # DELIBERATELY LAZY, and that is the measured trade. Discovering up-front would spawn an
            # extra `claude` before the first real call on EVERY Mac, including the overwhelming
            # majority whose default config dir works perfectly -- a cost paid by everyone to fix a
            # minority. Doing it here costs exactly nothing until a call has already failed, and a
            # call that has already failed has nothing left to lose.
            #
            # It is also the self-healing path for a token that expires mid-life: a hub that has run
            # for weeks on a remembered dir re-opens the question the moment that dir stops working,
            # rather than holding a dead choice until someone restarts it.
            # NOTHING ELSE TO TRY, SO DO NOT SPEND A SPAWN FINDING THAT OUT. On a Mac with one config
            # dir -- which is nearly every Mac -- the sweep would re-ask the dir that just failed and
            # reach the same answer. A signed-out Claude must stay ONE clear error, not a slow one;
            # `test_an_ordinary_failure_is_not_retried` pins exactly that.
            if len(config_dir_candidates()) <= 1:
                raise
            # A sweep that just came back empty is not worth repeating per request.
            if _failed_sweep_at is not None and time.monotonic() - _failed_sweep_at < _FAILED_SWEEP_HOLD_S:
                raise
            forget_config_dir()
            ok, _, _ = await self.discover_config_dir(DISCOVERY_PROMPT, DISCOVERY_TIMEOUT_S)
            if not ok:
                raise                          # no sign-in on this Mac answers; the original error stands
            return await self._ladder(prompt, system, extra=extra, cwd=cwd, timeout=timeout)

    async def _ladder(self, prompt: str, system: str, *, extra: tuple[str, ...] = (),
                      cwd: str | None = None, timeout: float = TIMEOUT_S) -> str:
        """The model ladder itself, with no sign-in retry -- so `_run` can retry the WHOLE ladder
        against a different sign-in without the two retries nesting into each other."""
        tried: list[str] = []
        last: Exception | None = None
        exhausted: list[ProviderExhausted] = []
        # THE ACCOUNTS, READ ONCE FOR THE WHOLE LADDER. An account that hits its limit on the first model is marked capped, and
        # reading the order again for the next model would find none left and fall back to the signed-out folder. If every
        # account was already capped when we started, try them all anyway (a cap may be per model, and Owlka's note may be old).
        accts = accounts_to_try() if accounts_in_play() else None
        for model in (self.model, *fallback_models(self.model)):
            tried.append(model)
            try:
                return await self._run_once_on_accounts(prompt, system, model=model, extra=extra, cwd=cwd,
                                                        timeout=timeout, accounts=accts)
            except ProviderExhausted as e:
                last = e
                exhausted.append(e)
                continue
        # Every rung exhausted. Say so plainly -- this is a wait, not a fault, and the difference is the
        # whole point of naming it.
        # WHEN, only if the CLI told us and we could read it. The earliest across rungs, because that is
        # the first moment anything works again. No parse, no sentence about time.
        resets = [e.reset_at for e in exhausted if e.reset_at is not None]
        # A ProviderExhausted, not a bare ProviderError: it IS-A ProviderError so no existing caller changes, but a caller
        # that must tell "the allowance is gone" from "one call failed" (the AI search) can now do so without reading prose.
        raise ProviderExhausted(
            "Claude has used up this Mac's allowance for now.",
            ("It will work again " + describe_reset(min(resets)) + ". " if resets
             else "It will work again when the allowance resets. ")
            + (f"Tried {', '.join(tried)}." if len(tried) > 1 else ""),
            reset_at=min(resets) if resets else None) from last

    async def _run_once_on_accounts(self, prompt: str, system: str, *, model: str,
                                    extra: tuple[str, ...] = (), cwd: str | None = None,
                                    timeout: float = TIMEOUT_S, accounts: list[str] | None = None) -> str:
        """``_run_once`` as Owlka's accounts in turn when the sign-in is Owlka's folder; otherwise exactly ``_run_once``.

        An account that has hit its limit, or whose login has lapsed, hands over to the next one (Owlka's order; the one
        it hit is left out for an hour). Account BEFORE model, as Owlka does: the ladder only steps down once every account
        is out. Every other failure is final, as a different account would not change it. If every account was out, the
        error is the limit one when any account was merely capped (so the model ladder still runs), else the sign-in one."""
        if not accounts_in_play():
            return await self._run_once(prompt, system, model=model, extra=extra, cwd=cwd, timeout=timeout)
        capped: ProviderExhausted | None = None
        lapsed: NotConfigured | None = None
        for acct in (accounts if accounts is not None else accounts_to_try()):
            token = _ACCOUNT.set(acct)
            try:
                return await self._run_once(prompt, system, model=model, extra=extra, cwd=cwd, timeout=timeout)
            except ProviderExhausted as e:
                capped = capped or e
                _signin.mark_capped(acct)
            except NotConfigured as e:
                lapsed = lapsed or e
                _signin.mark_capped(acct)
            finally:
                _ACCOUNT.reset(token)
        if capped is not None:
            raise capped
        if lapsed is not None:
            raise lapsed
        return await self._run_once(prompt, system, model=model, extra=extra, cwd=cwd, timeout=timeout)   # no accounts at all

    async def _run_once(self, prompt: str, system: str, *, model: str,
                        extra: tuple[str, ...] = (), cwd: str | None = None, timeout: float = TIMEOUT_S) -> str:
        binary = self._binary()
        # DROP THE FLAGS THIS BUILD DOES NOT KNOW rather than failing. An older `claude` (2.1.233 is
        # on this Mac via Homebrew) rejects `--restricted` and `--exclude-dynamic-system-prompt-sections`
        # outright with "unknown option", which is a dead feature instead of a slower one. Without them
        # the call loads the project's context and costs more tokens -- worse, but working.
        flags = list(BASE_FLAGS)
        if not self._supports_restricted(binary):
            flags = [f for f in flags
                     if f not in ("--restricted", "--exclude-dynamic-system-prompt-sections")]
        argv = [binary, *flags, "--model", model]
        # An empty --system-prompt is not the same as no flag: the flag REPLACES Claude Code's own
        # system prompt, which is what keeps the call lean and on-topic. Always passed.
        argv += ["--system-prompt", system or "You are a helpful assistant inside a 3D-printing app. "
                                              "Answer briefly and plainly."]
        argv += [*extra, prompt]
        try:
            argv = claude_locate.launch_argv(*argv)
        except claude_locate.LauncherUnsafe as e:
            raise ProviderError("Claude could not be started on this PC.", str(e)) from None
        try:
            proc = await spawn(
                *argv, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE, env=self._env(), cwd=cwd or tempfile.gettempdir())
        except OSError:
            raise ProviderError("Claude could not be started on this Mac.",
                                "Check that Claude Code runs in a terminal, then try again.") from None
        try:
            out, err = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        except asyncio.TimeoutError:
            hostos.kill_child(proc)
            # Reaped so a killed call cannot leave a zombie behind on a hub that runs for weeks.
            await proc.wait()
            raise ProviderError("Claude took too long to answer.", "Try again, or ask something smaller.") from None
        finally:
            hostos.release(proc)                # Windows: closes the Job Object, ending anything Claude left running
        return self._result(proc.returncode, out, err)

    @staticmethod
    def _result(code: int | None, out: bytes, err: bytes) -> str:
        """The answer text, or a refusal that says which way it failed.

        THE EXIT CODE IS NOT ENOUGH, and nor is the presence of JSON. The CLI reports a refusal inside a
        well-formed envelope with `is_error`, so a run that "succeeded" can still carry no answer. All
        three are therefore checked, and an empty answer is a failure rather than an empty string handed
        on to a caller that will treat it as content.
        """
        text = out.decode("utf-8", "replace").strip()
        if code != 0:
            raw = err.decode("utf-8", "replace") + text
            # ALLOWANCE EXHAUSTION IS NOT A FAULT, and is the one failure worth retrying: the caller
            # drops to the next model down rather than giving up on the feature for the rest of the day.
            if is_exhausted(raw):
                raise ProviderExhausted("Claude's allowance is used up.", "Trying a smaller model.",
                                        reset_at=parse_reset(raw))
            # THE REASON CAN ARRIVE ON STDOUT, INSIDE THE JSON, AND THAT COST A LIVE RESTART.
            # `claude` reports an auth failure as exit 1 with an EMPTY STDERR and the text in the
            # envelope's `result` field:
            #   {"is_error":true,"result":"Failed to authenticate: OAuth session expired and could
            #    not be refreshed","subtype":"success",...}
            # Reading only stderr left `hint` empty, so a signed-out Claude was classified as the
            # generic "Claude could not answer" -- losing the one piece of information the customer
            # can act on, and (once sign-in discovery existed) never triggering the fall-through to a
            # sign-in that works. Measured on the live hub: a cold restart answered "Claude could not
            # answer" while a second config dir on the same Mac answered fine.
            detail = err.decode("utf-8", "replace").strip().splitlines()
            hint = detail[-1][:160] if detail else ""
            try:
                envelope = json.loads(text)
            except ValueError:
                envelope = None
            if isinstance(envelope, dict) and isinstance(envelope.get("result"), str):
                hint = envelope["result"].strip()[:160] or hint
            # Not signed in is the one failure worth naming, because the fix is specific and the
            # customer can do it. Anything else stays generic rather than guessing. Classified over
            # BOTH streams, so it does not matter which one carried the reason.
            low = (hint + " " + err.decode("utf-8", "replace")).lower()
            if "login" in low or "authenticat" in low or "not signed in" in low:
                raise NotConfigured("Claude Code is not signed in on this Mac.",
                                    "Sign in to Claude from the AI screen in PrinterPilot, then try again.")
            raise ProviderError("Claude could not answer." + (f" {hint}" if hint else ""),
                                "Check that Claude Code works in a terminal on this Mac.")
        try:
            data: Any = json.loads(text)
        except ValueError:
            raise OutputError("Claude's answer could not be understood.", "Try again.") from None
        # THE SAME LESSON AS THE AUTH FAILURE ABOVE: a limit can arrive as a well-formed envelope with
        # `is_error` and exit 0. Without this the ladder and the reset time are dead on that path.
        if (isinstance(data, dict) and data.get("is_error") and isinstance(data.get("result"), str)
                and is_exhausted(data["result"])):
            raise ProviderExhausted("Claude's allowance is used up.", "Trying a smaller model.",
                                    reset_at=parse_reset(data["result"]))
        if not isinstance(data, dict) or data.get("is_error"):
            raise ProviderError("Claude declined to answer that.", "Try rewording it.")
        answer = data.get("result")
        if not isinstance(answer, str) or not answer.strip():
            raise OutputError("Claude sent an empty answer.", "Try again.")
        return answer

    # ---- the three things a provider can do ---------------------------------------------------
    #
    # `max_tokens` IS IGNORED ON THIS ROUTE, and that is written here rather than hidden. The CLI has no
    # equivalent flag. Turning it into a "keep it under N tokens" instruction was the obvious move and is
    # deliberately not done: it would be a request, not a limit, and a caller that passed 200 would get
    # 2,000 while believing it had capped anything. The callers here use it as a cost ceiling on a metered
    # API, and this route is not metered.
    async def complete(self, system: str, user: str, *, max_tokens: int = 1024) -> str:
        return await self._run(user, system)

    async def complete_json(self, system: str, user: str, schema: dict, *, max_tokens: int = 2048) -> dict:
        return parse_json_object(await self._run(f"{user}\n\n{json_instruction(schema)}", system))

    async def run_agent(self, prompt: str, *, system: str, extra: tuple[str, ...], cwd: str, timeout: float) -> str:
        """A call with tools, for the chat's web lookup (``chat/web_tool.py``) and agent turns. The CALLER supplies the tool
        list and any hub-written hook settings or MCP config in ``extra``; this module adds none of them itself, so the
        flags that could load a memory tree stay out of this file (``test_assistant_memory``, which also names the only
        modules allowed to pass them). Same subscription path as every other call here (``STRIP_ENV``, the ladder,
        ``--restricted``); only the time allowed differs, because a turn may wait on a slice or a long measurement."""
        return await self._run(prompt, system, extra=extra, cwd=cwd, timeout=timeout)

    # A chat TAB's session (chat/session.py): ONE long-lived `claude` in the reference app's headless shape, fed messages
    # on stdin. The reference app's argv (`owlka-desktop/src-tauri/src/rpc_engine/agent/launch.rs` `HeadlessLaunch::argv`),
    # ported flag for flag. NOT `BASE_FLAGS`: no `--restricted` (it removes Bash/WebFetch and confines the file tools to
    # the working directories, which a reference app tab does not have) and no replaced system prompt (a reference app tab
    # keeps Claude Code's own and appends). `--replay-user-messages` is the one addition: it is how the hub knows a message
    # written mid-turn was taken in.
    SESSION_FLAGS = _TAB_SESSION_FLAGS          # one copy, in the shared tab engine (claude_tab/llm.py)
    SESSION_STREAM_LIMIT = _TAB_STREAM_LIMIT     # one stream-json line carries a whole tool result

    async def open_session(self, *, model: str, extra: tuple[str, ...], cwd: str, account: str | None = None) -> Any:
        """Start a tab's `claude` and hand back the process (stdin, stdout and stderr are pipes). Same sign-in, STRIP_ENV
        and PATH as every other call here, so a tab is subscription-only exactly as a one-shot call is. Its own process
        group (`hostos.spawn`), so stopping a tab ends what it started too. The CALLER (`chat/session.py`, and only it,
        see `test_assistant_memory`) passes the session id, settings and MCP config in `extra`."""
        binary = self._binary()
        argv = [binary, *self.SESSION_FLAGS, "--model", model, *extra]
        try:
            argv = claude_locate.launch_argv(*argv)
        except claude_locate.LauncherUnsafe as e:
            raise ProviderError("Claude could not be started on this PC.", str(e)) from None
        try:
            return await hostos.spawn(*argv, group=True, stdin=asyncio.subprocess.PIPE,
                                      stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                                      env=self._env(account=account) if account else self._env(),
                                      cwd=cwd, limit=self.SESSION_STREAM_LIMIT)
        except OSError:
            raise ProviderError("Claude could not be started on this Mac.",
                                "Check that Claude Code runs in a terminal, then try again.") from None

    async def describe_image(self, image: bytes, prompt: str, *, system: str = "",
                             max_tokens: int = 1024) -> str:
        image_mime(image)                      # refuse a non-image before spawning anything
        with tempfile.TemporaryDirectory(prefix="printerpilot-vision-") as d:
            # Written inside the directory that is then the ONLY one Claude may read, and removed with it
            # on every path out of this block, including a timeout or a refusal.
            path = Path(d) / "image"
            path.write_bytes(image)
            return await self._run(
                f"Read the image at {path} and then answer this about it: {prompt}", system,
                extra=("--allowed-tools", "Read", "--add-dir", d,
                       "--permission-mode", "acceptEdits"), cwd=d)


