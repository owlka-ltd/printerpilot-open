"""ETA / speed analytics, read from the Mac mini printer daemon (a DATA SOURCE ADAPTER, not a reimplementation).

The old app got its ETA, ETA history and speed graph from the daemon through the conversation server's
`GET /printer-status`. The hub reads that same output and re-shapes it into docs/HUB-API-EXTENSIONS.md:

  1. `GET <PRINTERPILOT_DAEMON_URL>/printer-status` (default http://localhost:8081/printer-status), with
     `Authorization: Bearer <PRINTERPILOT_DAEMON_TOKEN>` when that variable is set. Read-only.
  2. Fallback: the daemon's own output file `/tmp/printer_status/status.json` (override
     `PRINTERPILOT_DAEMON_FILE`).
  3. Neither: everything degrades. `analytics` returns empty lists, jobs keep the hub's own pace ETA.

The daemon is NOT the only source of `eta_history`. The hub samples its own (eta_history.py) for every printer
it can see, and GET /v1/printers/<id>/analytics (server.get_analytics) serves those samples when this adapter
returns none. Precedence: the daemon's series wins whenever it has one; the two are never merged. The daemon's
`speed_graph` and `alpha` win when it has them; after it, the driver's own graph, and last the hub's reading of its
kept copy of the job file (`layer_profile.py`, wired in `server.get_analytics`).

Whatever the daemon does not provide is simply absent. The daemon output carries `eta_*` and `eta_history` for the
Snapmaker U1 but no `speed_graph` and no `alpha` for any printer, so those stay empty/absent until the daemon adds
them (a list under `speed_graph` and a number under `alpha` are passed straight through when it does).
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable

import aiohttp

from . import eta_blend, pools
from .models import fmt_eta, iso

log = logging.getLogger("printerpilot.analytics")

DEFAULT_URL = "http://localhost:8081/printer-status"
DEFAULT_FILE = "/tmp/printer_status/status.json"
TTL_S = 5.0            # daemon data is refreshed about every 30 s; the stream asks every second
FAIL_TTL_S = 20.0      # after a failure do not hammer a daemon that is not there

# Which daemon key describes which printer, by words in the hub's brand/model. Newest daemon output first.
DAEMON_KEYS = (("u1", ("snapmaker_u1", "snapmaker")), ("a1", ("a1", "bambu")),
               ("sv08", ("sv08", "sovol")))
CONF_LABELS = ("high", "medium", "low")


def daemon_keys_for(identity: dict[str, Any]) -> tuple[str, ...]:
    if identity.get("daemon_key"):
        return (str(identity["daemon_key"]),)
    text = f"{identity.get('brand', '')} {identity.get('model', '')} {identity.get('id', '')}".lower()
    for needle, keys in DAEMON_KEYS:
        if needle in text.replace("-", ""):
            return keys
    return ()


def normalise(raw: dict[str, Any]) -> dict[str, Any]:
    """Shape one printer's daemon block into the analytics contract (+ the scalars the job overlay uses)."""
    hist = []
    for h in raw.get("eta_history") or []:
        if not isinstance(h, dict):
            continue
        hist.append({"elapsed_h": h.get("elapsed_h"), "finish_str": h.get("finish_str"),
                     "finish_ts": h.get("finish_ts"), "progress": h.get("progress"),
                     "remaining_h": h.get("remaining_h")})
    graph = []
    for g in raw.get("speed_graph") or []:
        if isinstance(g, dict) and g.get("layer") is not None:
            st = g.get("status") if g.get("status") in ("past", "current", "future") else "future"
            graph.append({"layer": g["layer"], "alpha": g.get("alpha"), "optimal_pct": g.get("optimal_pct"),
                          "status": st})
    return {"speed_graph": graph, "eta_history": hist}


class DaemonSource:
    """Cached, failure-tolerant reader. `fetch` and `clock` are injectable for tests."""

    def __init__(self, fetch: Callable[[], Awaitable[dict[str, Any] | None]] | None = None,
                 clock: Callable[[], float] = time.monotonic):
        self._fetch = fetch or self._fetch_default
        self._clock = clock
        self._data: dict[str, Any] | None = None
        self._at = -1e9
        self._lock = asyncio.Lock()

    async def _fetch_default(self) -> dict[str, Any] | None:
        url = os.environ.get("PRINTERPILOT_DAEMON_URL") or DEFAULT_URL
        headers = {}
        if os.environ.get("PRINTERPILOT_DAEMON_TOKEN"):
            headers["Authorization"] = "Bearer " + os.environ["PRINTERPILOT_DAEMON_TOKEN"]
        try:
            async with aiohttp.ClientSession(headers=headers, timeout=aiohttp.ClientTimeout(total=2)) as s:
                async with s.get(url) as r:
                    if r.status == 200:
                        data = await r.json()
                        if isinstance(data, dict):
                            return data
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
            pass
        return await pools.reads(self._read_file)

    @staticmethod
    def _read_file() -> dict[str, Any] | None:
        try:
            with open(os.environ.get("PRINTERPILOT_DAEMON_FILE") or DEFAULT_FILE, encoding="utf-8") as fh:
                doc = json.load(fh)
        except (OSError, ValueError):
            return None
        # status.json nests the printers under "printers" with the daemon's own names
        blocks = doc.get("printers") if isinstance(doc, dict) else None
        if not isinstance(blocks, dict):
            return None
        return {("a1" if k == "bambu" else "sv08" if k == "sovol" else k): v for k, v in blocks.items()
                if isinstance(v, dict)}

    async def _all(self) -> dict[str, Any] | None:
        async with self._lock:
            now = self._clock()
            if now - self._at < (TTL_S if self._data is not None else FAIL_TTL_S):
                return self._data
            try:
                self._data = await self._fetch()
            except Exception:   # an adapter must never break a status call
                self._data = None
            self._at = now
            return self._data

    async def for_printer(self, identity: dict[str, Any]) -> dict[str, Any] | None:
        data = await self._all()
        if not data:
            return None
        for k in daemon_keys_for(identity):
            block = data.get(k)
            if isinstance(block, dict) and block.get("online", True) and not block.get("error"):
                return block
        return None

    async def analytics(self, identity: dict[str, Any]) -> dict[str, Any]:
        block = await self.for_printer(identity)
        return normalise(block) if block else {"speed_graph": [], "eta_history": []}


def _same_job(job_file: str, daemon_file: str | None) -> bool:
    """The daemon truncates file names to 30 characters, so compare on the shorter one."""
    a, b = (job_file or "").lower(), (daemon_file or "").lower()
    n = min(len(a), len(b))
    return n >= 8 and a[:n] == b[:n]


def parse_duration(text: Any) -> int | None:
    """The daemon's "15h 59m" / "41m" / "2d 3h" strings -> seconds."""
    if not isinstance(text, str):
        return None
    parts = re.findall(r"(\d+)\s*([dhms])", text)
    if not parts:
        return None
    unit = {"d": 86400, "h": 3600, "m": 60, "s": 1}
    return sum(int(n) * unit[u] for n, u in parts)


def short_eta(text: Any) -> str | None:
    """The daemon's "Tue 10 Jun 14:14" -> the contract's "Tue 14:14". Anything else is passed through."""
    if not isinstance(text, str) or not text:
        return None
    m = re.fullmatch(r"(\w{3}) \d{1,2} \w{3} (\d{1,2}:\d{2})", text.strip())   # keep the daemon's own weekday
    return f"{m.group(1)} {m.group(2)}" if m else text


def _conf(v: Any) -> Any:
    return v if (isinstance(v, str) and v in CONF_LABELS) or (isinstance(v, (int, float)) and not isinstance(v, bool)) else None


_last_unreadable: tuple[Any, Any] | None = None


def _warn_unreadable(file: Any, remaining_str: Any) -> None:
    """Say so when the daemon's ETA cannot be used, once per distinct case: the status path runs every second."""
    global _last_unreadable
    if _last_unreadable != (file, remaining_str):
        _last_unreadable = (file, remaining_str)
        log.warning("daemon ETA for %s has no usable finish time (remaining_str=%r); keeping the hub's own ETA",
                    file, remaining_str)


def _daemon_finish_is_sane(job: dict[str, Any], remaining_s: float) -> bool:
    """The two tests a finish time from anywhere but the hub's own blend must pass before it is shown.

    1. NOT IN THE FIRST `PACE_ONLY_FLOOR` OF THE PRINT. With no slicer figure and no history the hub itself
       says nothing below 5%, because the early layers are a large share of the clock and a small share of the
       work; the daemon's first-5% figures were off by a median 71% and up to 397%. A foreign number does not
       get a privilege the hub's own is denied.
    2. NOT WILDLY OUTSIDE WHAT THE FILE CLAIMS (`eta_blend.within_the_files_claim`), when the file claims
       anything.

    A job with no usable progress fails the first test: we cannot tell where in the print it is.
    """
    prog = job.get("progress")
    if isinstance(prog, bool) or not isinstance(prog, (int, float)) or prog < eta_blend.PACE_ONLY_FLOOR:
        return False
    clock = job.get("print_duration_s")
    if isinstance(clock, bool) or not isinstance(clock, (int, float)):
        clock = job.get("elapsed_s")
    clock = clock if isinstance(clock, (int, float)) and not isinstance(clock, bool) else 0.0
    return eta_blend.within_the_files_claim(clock + remaining_s, job.get("slicer_estimate_s"), float(prog))


def _last_history(block: dict[str, Any]) -> dict[str, Any] | None:
    hist = [h for h in (block.get("eta_history") or []) if isinstance(h, dict)]
    return hist[-1] if hist else None


def _daemon_finish(block: dict[str, Any], now: float) -> float | None:
    """The daemon's predicted finish as a unix time, or None if it gave nothing we can read as one.

    Newest `eta_history` point's `finish_ts` first (else its `remaining_h` from now), else the live
    `remaining_str` ("7h 42m") from now. Never the formatted `eta_str`: it carries no year and no seconds, and
    it is not needed once there is a number to work from."""
    last = _last_history(block)
    if last:
        if isinstance(last.get("finish_ts"), (int, float)) and not isinstance(last["finish_ts"], bool):
            return float(last["finish_ts"])
        if isinstance(last.get("remaining_h"), (int, float)) and not isinstance(last["remaining_h"], bool):
            return now + last["remaining_h"] * 3600
    rem = parse_duration(block.get("remaining_str"))
    return None if rem is None else now + rem


def overlay(printer: dict[str, Any], block: dict[str, Any] | None, now: float | None = None) -> None:
    """Fold the daemon's ETA (and alpha) into a Printer dict, in place. No-op if there is no matching data.

    Only an active job is touched, and only if the daemon is talking about the same file. The daemon's ETA
    replaces the hub's own pace estimate WHOLE or not at all: eta_at, eta_str and remaining_s all come from one
    daemon finish time (see `_daemon_finish`), then method `daemon`, its confidence label, and elapsed from the
    newest `eta_history` entry when it has one. If the daemon's ETA cannot be read as a time, none of it is taken
    and the job keeps the hub's own consistent estimate. `now` (unix seconds) is injectable for tests.
    """
    if not block:
        return
    cur = None
    graph = block.get("speed_graph") or []
    for g in graph:
        if isinstance(g, dict) and g.get("status") == "current":
            cur = g
    if isinstance(block.get("alpha"), (int, float)):
        printer["alpha"] = block["alpha"]
    elif cur and isinstance(cur.get("alpha"), (int, float)):
        printer["alpha"] = cur["alpha"]
    job = printer.get("job")
    if not job or printer.get("state") not in ("printing", "paused"):
        return
    if not _same_job(job.get("file", ""), block.get("filename") or block.get("subtask_name")):
        return
    if job.get("elapsed_s") is None and parse_duration(block.get("duration_str")) is not None:
        job["elapsed_s"] = parse_duration(block.get("duration_str"))
    # A daemon that only relays the printer's own estimate (the A1) adds nothing: keep the hub's `gcode` method.
    if not (block.get("eta_history") or block.get("eta_method") or block.get("eta_confidence")):
        return
    # THE HUB'S OWN ESTIMATE STANDS, and this is the wiring gap behind the lock screen's absurd finish times.
    #
    # `eta_blend` was built, backtested and wired into the driver -- and then this function threw its answer away
    # whenever the speed daemon had one, which on the user's machines was nearly always: 3,769 of the 4,913 finish times
    # the hub recorded as published (`eta_history.sqlite`) were the daemon's. Scored against how those prints really
    # ended (`scripts/eta_backtest.py --part published`, 13 completed U1 / SV08 prints), the daemon's first-5% figures
    # were off by up to 39 hours and by a median 11% of the print's length; the same instants under the rule below are
    # off by at most 0.8 hours (and 137 of 228 are withheld as "estimating"). Over every band the worst miss fell from
    # 39.0 h to 11.4 h and the median from 6.6% to 2.5% of the print. So the daemon is now a FALLBACK for a print the
    # hub could not estimate at all, and even then it has to pass the two tests the hub's own answer does
    # (`_daemon_finish_is_sane`).
    #
    # The daemon's alpha and speed graph above are untouched; only whose FINISH TIME wins has changed.
    if job.get("eta_at"):
        return
    finish = _daemon_finish(block, now if now is not None else time.time())
    if finish is None:
        # The daemon has an ETA label but nothing we can turn into a time. Taking only its `eta_str` would put two
        # different finish times in one payload and call both the daemon's, so take NONE of it: the job keeps the
        # hub's own consistent eta_at / eta_str / remaining_s, and its method and confidence.
        _warn_unreadable(job.get("file"), block.get("remaining_str"))
        return
    now_ts = now if now is not None else time.time()
    # A FINISH TIME IN THE PAST IS NOT AN ANSWER, it is a wrong answer with a clock on it.
    #
    # The hub's own pace estimate had correctly REFUSED (it needs progress above 1%), so there was nothing to show;
    # this overlay then supplied a finish instant that had already passed and the screen printed it. `remaining_s` was
    # clamped with `max(0, ...)` and so read zero, but `eta_at` and `eta_str` were not clamped by anything, which is
    # how the two disagreed.
    #
    # Clamping the TIME would be worse: it would say "finishing about now" of a print with six hours left.
    # So take none of it, exactly as for an unreadable one above -- the job keeps whatever the hub itself could
    # honestly say, which for a print this young is nothing at all.
    if finish <= now_ts:
        _warn_unreadable(job.get("file"), block.get("remaining_str"))
        return
    if not _daemon_finish_is_sane(job, finish - now_ts):
        _warn_unreadable(job.get("file"), block.get("remaining_str"))
        return
    when = datetime.fromtimestamp(finish, timezone.utc)
    # eta_at, eta_str and remaining_s are all derived from the ONE finish instant, so they cannot disagree.
    job["eta_at"] = iso(when)
    job["eta_str"] = fmt_eta(when)
    job["remaining_s"] = max(0, round(finish - now_ts))
    last = _last_history(block)
    if last and isinstance(last.get("elapsed_h"), (int, float)):
        job["elapsed_s"] = round(last["elapsed_h"] * 3600)
    c = _conf(block.get("eta_confidence"))
    if c is not None:
        job["eta_confidence"] = c
    job["eta_method"] = "daemon"
    # `eta_basis` and `eta_sources` are `eta_blend`'s own account of the number we have just thrown away --
    # which weights it used, which instruments corroborated it, the "running at 300% speed" caveat. The
    # daemon's finish time was produced by none of that, so leaving them would put a sentence on the
    # customer's screen describing arithmetic that did not make the time above it. Same reasoning as the
    # `eta_note` rewrite below, and the same answer: say nothing rather than something untrue. The app then
    # falls back to its own sentence for `daemon`, which is the only honest thing anyone here can say about
    # the daemon's estimate. NOT replaced with a basis invented here: a second author of this sentence is
    # exactly how the two would drift.
    job.pop("eta_basis", None)
    job.pop("eta_sources", None)
    if job.get("eta_note"):
        # The hub's skipped-objects correction was in the number we just replaced. The daemon's finish time is
        # not known to include it, so do not leave a note claiming the time was adjusted.
        job["eta_note"] = "Some objects were skipped; this finish time comes from the speed daemon's estimate and may not reflect that"
