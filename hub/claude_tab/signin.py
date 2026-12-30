"""THE ONE WAY a product starts ``claude`` signed in: the sign-in folder, its settings env, the account to run as.

Standard library only, so it is safe for another app's nightly job (Homebrew python3, no aiohttp), which imports
it.

WHY THIS MODULE EXISTS. The same setup was written out in four places and they drifted:
  * another app's own copies of the sign-in env and of Owlka's account order and switching;
  * the engine's ``session.signin_env`` / ``signin_mcp_servers`` (what PrinterPilot's tabs read).
Tab names broke twice for one reason: the default titler ran with no sign-in folder. Everything about "signed in as whom" now lives here, once. 

THE RULE FOR ``config_dir``: a path means "run signed in with that folder" (``CLAUDE_CONFIG_DIR`` is stated); ``None`` means
"inherit the Mac's own sign-in" and ``CLAUDE_CONFIG_DIR`` is NEVER set. PrinterPilot's customer path depends on ``None`` leaving
``~/.claude`` alone. WHICH folder to use is the product's question (PrinterPilot sweeps candidates in
``llm/providers/claude_cli.py``; another app uses the reference app's); this module answers "given a folder, what environment".

ACCOUNTS follow Owlka's desktop (``src-tauri/src/claude_accounts.rs``), read-only: ``~/.claude/owlka_claude_accounts.json`` holds
the accounts, the active one and the ones Owlka saw capped; an ADDED account's long-lived subscription token is in the login
Keychain as ``OWLKA_CLAUDE_OAUTH_TOKEN.<id>`` and is handed to ``claude`` as ``CLAUDE_CODE_OAUTH_TOKEN``; ``default`` is the
folder's own login (no variable). Moved here verbatim from another app's ``accounts.py``. Never an API key, and a token is never
printed or logged. This module never WRITES Owlka's state.

ONE SHARED CAPS FILE ("one account-rotation function with a shared caps file"). Previously, a cap hit by the
hub, another app or the safety check (``printerpilot-gate``, ``hub/gate/src/accounts.rs``) was remembered in that one process
only, so each of them walked into the same capped account for itself. A cap is now also written to ``caps_path()``
(``~/.claude/claude_tab_account_caps.json``, owned by this module: ``{"capped_until": {id: epoch seconds}}``), and ``order`` reads
it, as the gate does. Written under an exclusive lock on ``<file>.lock`` and swapped in whole, owner-only; an unwritable file is
logged and the cap still holds in this process. ``CAPS_ENV`` points it elsewhere (tests, the e2e harness). Moving off an account
is ``next_account``, the one function both apps call.

Threat model: accidents (a call signed in as the wrong account, an API key leaking into a child). Not a boundary against code that
already runs as the user.
"""
from __future__ import annotations

try:
    import fcntl
except ImportError:                     # Windows: no Owlka accounts there; the swap is still atomic, just unlocked
    fcntl = None  # type: ignore[assignment]
import json
import logging
import os
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Callable, Optional

from . import llm

OWLKA_CONFIG_DIR = llm.OWLKA_CONFIG_DIR
CONFIG_DIR_ENV = "CLAUDE_CONFIG_DIR"

STATE_PATH = os.path.expanduser("~/.claude/owlka_claude_accounts.json")
TOKEN_SERVICE = "OWLKA_CLAUDE_OAUTH_TOKEN"
TOKEN_ENV = "CLAUDE_CODE_OAUTH_TOKEN"
# The account's NAME, not a secret. Claude Code does not pass TOKEN_ENV on to its hooks, so the safety check
# (``printerpilot-gate``, ``hub/gate/src/accounts.rs``) reads this and signs its own reviewer in as the same account.
ACCOUNT_ENV = "OWLKA_CLAUDE_ACCOUNT_ID"
DEFAULT_ID = "default"
CAP_SECONDS = 3600                  # how long WE skip an account after the CLI said it is capped (Owlka's unknown-reset default)
LIMIT_MARKERS = ("weekly limit", "usage limit", "hit your limit", "limit · resets", "limit reached", "rate limit",
                 "rate_limit", "quota", "credit balance is too low", "overloaded_error",
                 # a login that has lapsed is unusable just the same: try the other account rather than stop
                 "not logged in", "please run /login", "authentication_error", "token has expired", "invalid bearer",
                 # a token the CLI refuses outright (measured: "Failed to authenticate. API Error: 401 OAuth access token is ...")
                 "failed to authenticate", "oauth access token", "oauth session expired")

CAPS_ENV = "CLAUDE_TAB_CAPS_PATH"
CAPS_NAME = "claude_tab_account_caps.json"      # in ~/.claude; the gate reads the same (``accounts.rs`` ``caps_path``)

log = logging.getLogger("claude_tab.signin")
_lock = threading.Lock()
_capped_until: dict[str, float] = {}


def caps_path() -> Path:
    """The shared caps file: ``$CLAUDE_TAB_CAPS_PATH``, else ``~/.claude/claude_tab_account_caps.json``. Read at every call."""
    p = os.environ.get(CAPS_ENV, "").strip()
    return Path(p) if p else Path.home() / ".claude" / CAPS_NAME


def _caps_in(text: str, now: float) -> dict[str, float]:
    try:
        d = json.loads(text)
    except ValueError:
        return {}
    m = d.get("capped_until") if isinstance(d, dict) else None
    if not isinstance(m, dict):
        return {}
    return {str(k): float(v) for k, v in m.items() if isinstance(v, (int, float)) and not isinstance(v, bool) and v > now}


def read_caps(now: Optional[float] = None, path: Optional[Path] = None) -> dict[str, float]:
    """Accounts the shared caps file says are capped right now (id -> until). Missing or unreadable: none."""
    now = time.time() if now is None else now
    try:
        return _caps_in((path or caps_path()).read_text(encoding="utf-8"), now)
    except OSError:
        return {}


def _write_cap(account_id: str, until: float, now: float, path: Optional[Path] = None) -> None:
    """Add one cap to the shared file: locked read-modify-write, expired entries dropped, atomic swap, mode 0600."""
    p = path or caps_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(str(p) + ".lock", "a") as lk:
        os.chmod(lk.name, 0o600)
        if fcntl is not None:
            fcntl.flock(lk.fileno(), fcntl.LOCK_EX)
        try:
            try:
                caps = _caps_in(p.read_text(encoding="utf-8"), now)
            except OSError:
                caps = {}
            caps[account_id] = max(until, caps.get(account_id, 0.0))
            tmp = p.with_name(f".{p.name}.{os.getpid()}.tmp")
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump({"capped_until": caps}, fh)
            os.replace(tmp, p)
        finally:
            if fcntl is not None:
                fcntl.flock(lk.fileno(), fcntl.LOCK_UN)


# ---------------------------------------------------------------- the sign-in folder
def folder(config_dir: str | os.PathLike | None) -> Path:
    """The folder whose files describe a sign-in: ``config_dir``, or the Mac's own ``~/.claude`` for None."""
    return Path(config_dir) if config_dir else Path.home() / ".claude"


def settings_env(config_dir: str | os.PathLike | None) -> dict[str, str]:
    """The ``env`` block of the folder's settings.json, scalars only, booleans as Claude Code writes them ("true"). A tab
    starts with ``--setting-sources ""``, so Claude Code would not apply it by itself. Unreadable: none."""
    try:
        e = json.loads((folder(config_dir) / "settings.json").read_text(encoding="utf-8")).get("env") or {}
    except (OSError, ValueError, AttributeError):
        return {}
    if not isinstance(e, dict):
        return {}
    return {str(k): (str(v).lower() if isinstance(v, bool) else str(v)) for k, v in e.items()
            if isinstance(v, (str, int, float))}


def mcp_servers(config_dir: str | os.PathLike | None, skip: tuple[str, ...] = ()) -> dict[str, dict[str, Any]]:
    """The MCP servers a Claude Code session signed in with ``config_dir`` loads by itself (its ``.claude.json`` ``mcpServers``; on
    the user's Mac, Owlka's: memory, Gmail, Drive, Calendar, link fetch). These ARE Owlka's connectors: a product's tab reaches
    them this way rather than carrying its own. ``skip`` names the product's own server, which always wins. Only plain names
    (letters, digits, ``-``, ``_``): a name becomes part of ``mcp__<name>__*``. Unreadable: none."""
    try:
        d = json.loads((folder(config_dir) / ".claude.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    servers = d.get("mcpServers") if isinstance(d, dict) else None
    if not isinstance(servers, dict):
        return {}
    return {str(k): v for k, v in servers.items()
            if isinstance(v, dict) and k not in skip and str(k).replace("_", "").replace("-", "").isalnum()}


def default_model(config_dir: str | os.PathLike | None = None) -> str:
    """The model a reference app tab starts on (the folder's settings.json ``model``, else the reference
    app's, else Opus)."""
    return llm.owlka_default_model(config_dir)


def base_env(config_dir: str | os.PathLike | None, base: dict[str, str] | None = None) -> dict[str, str]:
    """The whole environment for a one-shot ``claude`` signed in with ``config_dir``: subscription-only (``llm.STRIP_ENV``
    removed, also from the folder's own settings env), HOME and the binary folders on PATH, the folder's settings env, and
    ``CLAUDE_CONFIG_DIR`` stated. ``None``: the Mac's own sign-in, untouched (no folder stated, no settings env added).
    An account's token is added by ``env_for``."""
    env = llm.subscription_env(base)
    if config_dir is None:
        return env
    env.update(settings_env(config_dir))
    for k in llm.STRIP_ENV:
        env.pop(k, None)
    env[CONFIG_DIR_ENV] = str(config_dir)
    return env


def session_env_extra(config_dir: str | os.PathLike | None, token: Optional[str] = None,
                      account_id: Optional[str] = None) -> dict[str, Optional[str]]:
    """What a tab's ``llm.SessionProvider(env_extra=...)`` adds on top of ``subscription_env`` (a value of None REMOVES the
    variable): the folder's settings env, the folder, the account's token (None removes an inherited one), no API key,
    and the account's name (``ACCOUNT_ENV``, only alongside its token) so the safety check's reviewer runs as it too."""
    out: dict[str, Optional[str]] = dict(settings_env(config_dir)) if config_dir is not None else {}
    for k in llm.STRIP_ENV:
        out[k] = None
    if config_dir is not None:
        out[CONFIG_DIR_ENV] = str(config_dir)
    out[TOKEN_ENV] = token
    out[ACCOUNT_ENV] = account_id if (token and account_id and account_id != DEFAULT_ID) else None
    return out


# ---------------------------------------------------------------- the accounts (Owlka's), tried in turn
def is_usage_limit(text: str) -> bool:
    """Did the CLI fail because this account is capped or logged out (so another account may work)?"""
    low = (text or "").lower()
    return any(m in low for m in LIMIT_MARKERS)


def order(path: Optional[str] = None, now: Optional[float] = None, include_capped: bool = False) -> list[str]:
    """Account ids in the order to try them. Owlka's active account first (that is the one it judged best), then the
    rest; any Owlka marked capped, any capped in the shared caps file (by either app or the gate), or this process marked
    capped moments ago, left out. No state file: just the sign-in."""
    now = time.time() if now is None else now
    try:
        with open(path or STATE_PATH) as fh:
            st = json.load(fh)
    except (OSError, ValueError):
        st = {}
    if not isinstance(st, dict):
        st = {}
    owlka_caps = st.get("capped_until") if isinstance(st.get("capped_until"), dict) else {}
    capped = {k for k, v in owlka_caps.items() if isinstance(v, (int, float)) and v > now}
    capped |= set(read_caps(now))
    with _lock:
        capped |= {k for k, v in _capped_until.items() if v > now}
    if include_capped:                 # every account, capped or not: for a caller that must try them all once more
        capped = set()
    ids = [str(a.get("id")) for a in (st.get("accounts") or []) if isinstance(a, dict) and a.get("id")] + [DEFAULT_ID]
    active = st.get("active_id") or DEFAULT_ID
    out, seen = [], set()
    for i in [active] + ids:
        if i not in seen and i not in capped:
            seen.add(i)
            out.append(i)
    return out


def mark_capped(account_id: str, seconds: float = CAP_SECONDS, now: Optional[float] = None) -> None:
    """This account is capped (or its login lapsed) for ``seconds``: remembered here AND in the shared caps file, so the
    other app and the safety check skip it too. A file that cannot be written is logged; the cap still holds here."""
    now = time.time() if now is None else now
    with _lock:
        _capped_until[account_id] = now + seconds
    try:
        _write_cap(account_id, now + seconds, now)
    except OSError as e:
        log.warning("could not share the cap on Claude account %s (%s): only this process will skip it",
                    account_id, type(e).__name__)


def reset() -> None:
    """Forget this process's caps (tests). The shared file is not touched: it expires by itself."""
    with _lock:
        _capped_until.clear()


def next_account(current: Optional[str], *, path: Optional[str] = None,
                 token_reader: Optional[Callable[[str], Optional[str]]] = None, mark: bool = True) -> Optional[str]:
    """THE ONE account switch, for every product (PrinterPilot's tabs, another app's tabs). ``current`` hit its limit or
    its login lapsed: mark it capped (shared, unless ``mark`` is False) and return the next account in ``order`` that is
    not ``current`` and can be used (its token is in the Keychain), or None when there is none. ``mark=False`` only asks
    "is there another account?" and changes nothing."""
    if mark and current:
        mark_capped(current)
    for a in order(path):
        if a != current and env_for(a, {}, token_reader) is not None:
            return a
    return None


def read_token(account_id: str) -> Optional[str]:
    """An added account's token from the Keychain. Never printed. None if it is not there."""
    try:
        proc = subprocess.Popen(["security", "find-generic-password", "-s", f"{TOKEN_SERVICE}.{account_id}", "-w"],
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    except OSError:
        return None
    try:
        out, _ = proc.communicate(timeout=20)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.communicate()
        return None
    return (out or "").strip() or None if proc.returncode == 0 else None


def env_for(account_id: str, base: dict, token_reader: Optional[Callable[[str], Optional[str]]] = None) -> Optional[dict]:
    """``base`` (already subscription-only) set up to run as this account, or None when the account cannot be used (its
    token is not in the Keychain). The default sign-in must not inherit a token."""
    env = dict(base)
    env.pop(TOKEN_ENV, None)
    env.pop(ACCOUNT_ENV, None)
    if account_id == DEFAULT_ID:
        return env
    tok = (token_reader or read_token)(account_id)
    if not tok:
        return None
    env[TOKEN_ENV] = tok
    env[ACCOUNT_ENV] = account_id
    return env


def run_with_fallback(attempt: Callable[[dict], "tuple[bool, object]"], base_env: dict, *, path: Optional[str] = None,
                      token_reader: Optional[Callable[[str], Optional[str]]] = None) -> object:
    """Call ``attempt(env)`` on each account in turn. ``attempt`` returns (ok, value-or-error-text). An error that says
    the account is capped moves on to the next account; any other failure is final (a different account would not
    change a malformed reply). Raises RuntimeError with the last error if every account is capped or unusable."""
    last = "no Claude account could be used"
    for acct in order(path):
        env = env_for(acct, base_env, token_reader)
        if env is None:
            last = f"account {acct}: no token in the Keychain"
            continue
        ok, val = attempt(env)
        if ok:
            return val
        if not is_usage_limit(str(val)):
            raise RuntimeError(str(val))
        mark_capped(acct)
        last = f"account {acct} is at its usage limit"
    raise RuntimeError(last)
