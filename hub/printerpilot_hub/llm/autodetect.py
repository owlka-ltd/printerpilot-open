"""AI that works without anyone setting anything up.

He was right, and the cause was not a bug. His hub had no `llm.json` at all, and the ONLY way to get one in the
shipped app was to paste an API key -- which is the exact thing he had already ruled out So every AI feature was
unreachable by anyone who took him at his word, including him.

The fix is not a better settings screen. It is not needing one. If the Mac running the hub has Claude Code
installed and signed in, that is a working AI, and the app should use it without asking. This module is
the detection, and `ensure_default()` is the one call that turns a detected Claude into a configured
provider.

WHAT IT WILL NOT DO:
  * It never overwrites a choice. If any provider is already configured, this does nothing at all -- a
    customer who set up their own key keeps it, and a customer who deliberately switched Claude off stays
    switched off (the entry survives, so `configured_count()` is non-zero).
  * It never writes a key, because this route has none.
  * It never claims Claude is there when it is not. A missing binary and a signed-out one are different
    answers and are reported differently, because the fix is different and "it does not work" is not a
    useful thing to tell someone who only has to sign in.

WHY THE CHECK COSTS A SUBPROCESS. There is no file on disk that honestly answers "is Claude Code signed
in": a credentials file can exist and hold an expired token. The only true answer is to ask it something,
so this asks for the cheapest possible answer and caches the result -- see `_PROBE_PROMPT` and `_CACHE_S`.
"""
from __future__ import annotations

import asyncio
import logging
import os
import time
from dataclasses import dataclass

from .providers.claude_cli import ClaudeCLIProvider

log = logging.getLogger(__name__)

# The id and kind the auto-detected route is filed under. `claude` rather than `anthropic` because they
# are different things to the customer: this one asks for nothing, that one asks for a key and bills it.
PROVIDER_ID = "claude"
PROVIDER_KIND = "claude_cli"

# One word in, one word out. A longer probe would cost more and prove no more.
_PROBE_PROMPT = "Reply with exactly: OK"
_PROBE_TIMEOUT_S = 45.0
# Re-probed at most this often. A signed-in Claude does not become signed-out between two screens, and
# a settings screen that spawned a subprocess on every refresh would be its own bug.
_CACHE_S = 300.0

# A FAILURE IS CACHED FOR MUCH LESS TIME, and the asymmetry is the point. A review caught this file
# promising that AI "starts working the moment they install or sign in" while caching a failure for five
# minutes -- so the customer signs in, comes straight back to the screen, is still told they are not
# signed in, and has no way to make it look again. A success can be held for a long time because it does
# not go stale in a way that hurts; a failure is exactly the answer we want to stop being true.
_FAILURE_CACHE_S = 15.0


@dataclass(frozen=True)
class Availability:
    """What we know about Claude on this Mac, and what to tell the customer."""

    usable: bool
    reason: str = ""
    fix: str = ""

    def to_dict(self) -> dict:
        return {"usable": self.usable, "reason": self.reason, "fix": self.fix}


# Set to any value to switch auto-setup off completely. Two callers need it and both are real:
#   * the test suite, which must not depend on whether the machine running it happens to have a
#     signed-in Claude -- it DID, and three unrelated route tests failed because this module quietly
#     configured a provider underneath them;
#   * a customer who wants nothing configured for them, which is a reasonable thing to want.
DISABLE_ENV = "PRINTERPILOT_NO_AI_AUTOSETUP"


def disabled() -> bool:
    return os.environ.get(DISABLE_ENV) not in (None, "")


_cached: tuple[float, Availability] | None = None


def _reset_cache() -> None:
    """Tests only. Named so that calling it in shipped code reads as the mistake it would be.

    Also cancels a probe still in flight. Without this the background task outlives the test that
    started it, and Python prints "Task was destroyed but it is pending!" at the end of every run --
    noise in the one place a real problem would have to be noticed.
    """
    global _cached, _inflight
    _cached = None
    if _inflight is not None and not _inflight.done():
        _inflight.cancel()
    _inflight = None


# A probe in flight, so the second caller waits on the first instead of spawning another.
_inflight: "asyncio.Task | None" = None

#: What the screen is told while the first probe is still running.
CHECKING = Availability(False, "Checking whether this Mac has Claude...",
                        "This takes a moment the first time.")


async def probe_nonblocking() -> Availability:
    """The answer if we have one, otherwise CHECKING -- but never a wait.

    WHY THIS EXISTS. `llm_list` awaited `probe()`, which spawns `claude` and waits up to 45 s.
    Measured on the live hub: opening the AI screen took 12 SECONDS, and before the binary-selection
    fix it simply timed out and the phone got nothing at all. A settings screen that hangs is broken
    whatever it eventually says. The probe now runs in the background and the screen renders at once
    with an honest "checking", resolving on the next refresh.
    """
    global _inflight
    if disabled() or _cached is not None:
        return await probe()
    if _inflight is None or _inflight.done():
        _inflight = asyncio.create_task(probe())
        # Swallow a cancellation at shutdown, but let a real error reach the log rather than
        # vanishing into an unobserved task.
        _inflight.add_done_callback(_note_probe_finished)
    return CHECKING


def _note_probe_finished(task: "asyncio.Task") -> None:
    if task.cancelled():
        return
    exc = task.exception()
    if exc is not None:
        log.warning("the background Claude probe failed: %s: %s", type(exc).__name__, exc)


async def probe(force: bool = False) -> Availability:
    """Is there a Claude on this Mac that will actually answer?

    Answers from cache unless `force`, because this spawns a process. Prefer `probe_nonblocking`
    anywhere a customer is waiting on the reply.
    """
    global _cached
    # BEFORE the cache, not after. The cache is module-global and outlives any one caller, so checking
    # the switch second meant a probe taken while auto-setup was ON kept being served after it was
    # switched OFF -- which is exactly how this leaked across tests and configured a provider inside
    # three route tests that had switched it off.
    if disabled():
        return Availability(False, "Automatic AI setup is switched off on this Mac.",
                            f"Unset {DISABLE_ENV} to let PrinterPilot find Claude by itself.")
    now = time.monotonic()
    if not force and _cached is not None:
        age, held = now - _cached[0], _cached[1]
        if age < (_CACHE_S if held.usable else _FAILURE_CACHE_S):
            return held
    result = await _probe_now()
    _cached = (now, result)
    return result


async def _probe_now() -> Availability:
    if disabled():
        return Availability(False, "Automatic AI setup is switched off on this Mac.",
                            f"Unset {DISABLE_ENV} to let PrinterPilot find Claude by itself.")
    # EVERY SIGN-IN ON THIS MAC, NOT JUST THE DEFAULT ONE. Claude Code's credentials belong to a config
    # directory, and one Mac can hold several -- so a signed-out `~/.claude` next to a signed-in one is an
    # ordinary state, not a corner case. Measured on the user's Mac: `~/.claude` answered "Failed to
    # authenticate: OAuth session expired and could not be refreshed" while a second config dir answered
    # "OK", from the same launchd session, with the keychain reading fine in both. The hub was asking the one
    # that had expired and reporting exactly what it was told.
    #
    # The ordinary customer is unaffected and pays nothing: the default is tried first and answers, and
    # the rest of the list is never reached. See `config_dir_candidates`.
    try:
        ClaudeCLIProvider._binary()
    except Exception:
        # The binary is absent. NOT an error worth logging as one: most customers will never have
        # installed Claude Code, and this is simply the answer "no" for them. Caught broadly on
        # purpose -- this path's whole job is to answer "no", and any reason the binary cannot be
        # resolved is that answer.
        return Availability(False, "Claude Code is not installed on this Mac.",
                            "Install Claude Code and sign in, or add an API key for another AI.")
    ok, code, text = await ClaudeCLIProvider.discover_config_dir(_PROBE_PROMPT, _PROBE_TIMEOUT_S)
    if ok:
        return Availability(True)

    if text == "__timeout__":
        return Availability(False, "Claude Code did not answer in time.",
                            "Open Claude Code on this Mac, sign in if it asks, then try again.")
    if text.startswith("__oserror__"):
        return Availability(False, "Claude Code could not be started.",
                            f"Check it runs in a terminal. ({text[len('__oserror__'):]})")
    if code == 0:
        return Availability(False, "Claude Code answered in a way PrinterPilot did not understand.",
                            "Open Claude Code on this Mac, sign in if it asks, then try again.")

    # SIGNED OUT IS THE ONE WORTH NAMING. It is the likeliest failure on a Mac that HAS Claude Code, and
    # unlike the others the customer can fix it in a minute -- so saying "it does not work" instead would
    # waste the one piece of information we have.
    low = text.lower()
    if "login" in low or "authenticat" in low or "not signed in" in low:
        return Availability(False, "Claude Code is installed but not signed in.",
                            "Sign in to Claude from the AI screen in PrinterPilot.")
    return Availability(False, "Claude Code is installed but did not answer.",
                        "Open Claude Code on this Mac, sign in if it asks, then try again.")


async def ensure_default(store) -> bool:
    """Configure the subscription route if nothing is configured and Claude is usable.

    Returns True only when it actually wrote a provider. Deliberately returns False, quietly, in the
    ordinary cases -- something is already set up, or there is no Claude here -- because neither is a
    problem and neither deserves a log line on every start.
    """
    try:
        if store.configured_count() > 0:
            return False                       # never overwrite a choice, including the choice to switch off
        # NON-BLOCKING HERE TOO. This is called before the response is built, so awaiting the real
        # probe held the whole AI screen for 9 seconds even after `claude_on_this_mac` stopped
        # waiting -- the slow call had simply moved one line earlier. If the answer is not known
        # yet, do nothing and configure on the next refresh, which is moments away.
        if not (await probe_nonblocking()).usable:
            return False
        store.put(PROVIDER_ID, {"kind": PROVIDER_KIND, "default": True})
        log.info("AI set up automatically: Claude on this Mac's own subscription, no key needed.")
        return True
    except Exception:
        # Auto-setup is a convenience. If it fails, the customer can still configure a provider by hand,
        # and taking the hub down over it would turn a missing nicety into an outage.
        log.exception("could not set up Claude automatically; AI settings still work by hand")
        return False
