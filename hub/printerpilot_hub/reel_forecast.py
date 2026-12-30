"""When will a reel run out? (wave 3 feature d). PURE: no printer, no network, no clock of its own.

Two horizons, each given ONLY when it is honest:

  this print   "runs out at about 74% of this print (around 03:40)". Needs the grams left on the reel and the grams the
               rest of this print needs from that slot. Verdicts reuse `FilamentService._judge`'s three-way honesty:
               fine / tight (the margins overlap) / will_run_out, and `unknown` when a figure is missing.
  usual rate   "about 2 weeks at your usual rate (3 prints)". Needs at least MIN_PRINTS prints and MIN_DAYS days of
               history. Under that it is None: never "0 days", never a rate built from one print.

THE ARITHMETIC OF THIS PRINT. Filament is assumed to be used evenly over the print (the slicer's plan gives no
per-layer split), so:

    need_g     = plan_g * (1 - progress)          what the rest of the print takes from this slot
    left_now_g = grams left on the reel RIGHT NOW (a counted reel is only drawn down when a print ends, so the
                 caller takes the print's own used-so-far off it; a printer-reported percentage is already live)
    at_progress = progress + left_now_g / plan_g  where the reel hits zero, as a fraction of the whole print
    at          = now + remaining_s * (at_progress - progress) / (1 - progress)

Both are guesses and are labelled so on the wire (`basis`). Taking the margins of the reel and of the slicer's
estimate into account is what makes `tight` possible.

THE USUAL RATE is a guess drawn from the reel's own history: settled draws (Klipper, U1) or one remaining-percent
sample per day (a Bambu RFID reel, which keeps no job history). The sample store resets when the slot's spool id
changes, so a new reel never inherits an old reel's pace.

THREAT MODEL: accidents in ordinary use (a reel swapped without telling us, a missing figure). Not adversarial input.
"""
from __future__ import annotations

import copy
import json
import logging
import math
import os
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from . import hostos, paths
from .models import iso

log = logging.getLogger("printerpilot.reel_forecast")

# The slicer's estimate of what a file needs, same figure as `filament.NEED_MARGIN_FRAC` (kept in step by a test).
NEED_MARGIN_FRAC = 0.01
MIN_PRINTS = 3          # the spec's floor for the usual rate
MIN_DAYS = 7.0          # ... and the history it must span
WINDOW_DAYS = 30.0      # the usual rate looks at the last 30 days
MAX_DAYS_SHOWN = 365    # a "usual rate" run-out beyond a year is not a forecast, it is noise
DONE_PROGRESS = 0.995   # a print this far along has nothing left to forecast

BASIS_COUNTED = "from the slicer's plan for this file and the reel's counted weight"
BASIS_REPORTED = "from the slicer's plan for this file and the percentage the printer reports for the reel"


def _ts(v: Any) -> float | None:
    if not isinstance(v, str) or not v:
        return None
    try:
        return datetime.fromisoformat(v.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _finite(x: Any) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def judge_this_print(*, left_now_g: float | None, margin_g: float | None, plan_g: float | None, progress: float | None,
                     remaining_s: float | None, now_ts: float, basis: str = BASIS_COUNTED) -> dict[str, Any]:
    """Will this reel last to the end of the print that is running? Pure.

    Returns {verdict, at_progress, at, grams_short, basis}. `unknown` (with None figures) when any input is missing
    or the print is as good as over. `left_now_g` is grams on the reel now; `plan_g` is the slicer's grams for this
    slot over the WHOLE print."""
    unknown = {"verdict": "unknown", "at_progress": None, "at": None, "grams_short": None, "basis": basis}
    if not (_finite(left_now_g) and _finite(margin_g) and _finite(plan_g) and _finite(progress)):
        return unknown
    if plan_g <= 0 or not 0 <= progress < DONE_PROGRESS:
        return unknown
    left_now_g = max(float(left_now_g), 0.0)
    need = plan_g * (1.0 - progress)
    lo, hi = left_now_g - margin_g, left_now_g + margin_g
    if need * (1 + NEED_MARGIN_FRAC) <= lo:
        verdict = "fine"
    elif need * (1 - NEED_MARGIN_FRAC) > hi:
        verdict = "will_run_out"
    else:
        verdict = "tight"
    if verdict == "fine":
        return {"verdict": "fine", "at_progress": None, "at": None, "grams_short": None, "basis": basis}
    at_progress = min(progress + left_now_g / plan_g, 1.0)
    at = None
    if _finite(remaining_s) and remaining_s >= 0:
        secs = remaining_s * (at_progress - progress) / (1.0 - progress)
        at = iso(datetime.fromtimestamp(now_ts + secs, tz=timezone.utc))
    return {"verdict": verdict, "at_progress": round(at_progress, 3), "at": at,
            "grams_short": round(max(need - left_now_g, 0.0), 1), "basis": basis}


def runs_out_of(this_print: dict[str, Any] | None) -> dict[str, Any] | None:
    """The short form that rides on the printer payload's `materials[]`. Only a reel that runs out, or might."""
    if not this_print or this_print.get("verdict") not in ("will_run_out", "tight"):
        return None
    out = {"during_this_print": this_print["verdict"] == "will_run_out", "at": this_print.get("at"),
           "verdict": this_print["verdict"]}
    if this_print.get("at_progress") is not None:      # 0..1: how far through the print the reel empties; omitted if unknown
        out["at_progress"] = this_print["at_progress"]
    return out


def _usual(*, grams_left: float | None, per_day_g: float | None, prints: int, history_days: float,
           since: str | None, basis: str) -> dict[str, Any] | None:
    if not (_finite(grams_left) and _finite(per_day_g)) or grams_left <= 0 or per_day_g <= 0:
        return None
    if prints < MIN_PRINTS or history_days < MIN_DAYS:
        return None
    days = grams_left / per_day_g
    if days > MAX_DAYS_SHOWN:
        return None
    return {"days": max(1, round(days)), "per_day_g": round(per_day_g, 1), "prints": prints, "since": since,
            "basis": basis}


def usual_from_draws(draws: list[dict[str, Any]], *, anchor_at: str | None, grams_left: float | None,
                     now_ts: float) -> dict[str, Any] | None:
    """The usual rate from a reel's settled draws (a printer that keeps job history). Last 30 days, and nothing from
    before the reel was last set. None under 3 prints or 7 days."""
    floor = max(now_ts - WINDOW_DAYS * 86400, _ts(anchor_at) or 0.0)
    mine = [(t, d) for d in draws if d.get("state") == "applied" and _finite(d.get("grams"))
            and (t := _ts(d.get("started_at"))) is not None and floor <= t <= now_ts]
    if not mine:
        return None
    first = min(t for t, _ in mine)
    days = (now_ts - first) / 86400
    return _usual(grams_left=grams_left, per_day_g=(sum(d["grams"] for _, d in mine) / days) if days > 0 else None,
                  prints=len(mine), history_days=days, since=iso(datetime.fromtimestamp(first, tz=timezone.utc)),
                  basis=f"from the {len(mine)} prints counted on this reel in the last {int(WINDOW_DAYS)} days")


def usual_from_samples(rec: dict[str, Any] | None, *, start_g: float | None, grams_left: float | None,
                       now_ts: float) -> dict[str, Any] | None:
    """The usual rate from daily remaining-percent samples (a Bambu RFID reel). Only the unbroken run of falling
    percentages ending at the newest sample counts: a percentage that rose means the reel was swapped or refilled."""
    if not rec or not _finite(start_g) or start_g <= 0:
        return None
    floor = now_ts - WINDOW_DAYS * 86400
    samples = [(t, s["pct"]) for s in rec.get("samples") or [] if _finite(s.get("pct"))
               and (t := _ts(s.get("at"))) is not None and floor <= t <= now_ts + 86400]
    samples.sort()
    if len(samples) < 2:
        return None
    run = [samples[-1]]
    for t, pct in reversed(samples[:-1]):
        if pct < run[0][1]:        # older reading LOWER than the newer one: it went up, so a new reel
            break
        run.insert(0, (t, pct))
    (t0, p0), (t1, p1) = run[0], run[-1]
    days = (t1 - t0) / 86400
    prints = sum(1 for j in rec.get("jobs") or [] if (jt := _ts(j.get("at"))) is not None and jt >= t0 - 86400)
    if days <= 0 or p0 <= p1:
        return None
    return _usual(grams_left=grams_left, per_day_g=(p0 - p1) / 100.0 * start_g / days, prints=prints,
                  history_days=days, since=iso(datetime.fromtimestamp(t0, tz=timezone.utc)),
                  basis=f"from the printer's own percentage for this reel, read once a day since "
                        f"{datetime.fromtimestamp(t0, tz=timezone.utc):%-d %b}")


# ------------------------------------------------------------------------------------------------ the sample store
class ReelSamples:
    """`reel_samples.json`: one remaining-percent sample per slot per day, plus the jobs seen on that slot. One
    atomic JSON file (mode 0600), cached in memory (this process is its only writer). Keyed by printer and slot, and
    RESET when the slot's spool id (or reel) changes, so a new reel starts with no history. A damaged file is left
    alone and answers "no history" (a forecast is a nicety; losing it must never stop a print or a read)."""

    KEEP_DAYS = 35
    MAX_JOBS = 60

    def __init__(self, path: Path | None = None):
        self._path = path
        self._lock = threading.RLock()
        self._doc: dict[str, Any] | None = None
        self.damaged = False

    @property
    def path(self) -> Path:
        return self._path or (paths.data_dir() / "reel_samples.json")

    def _load(self) -> dict[str, Any]:
        if self._doc is not None:
            return self._doc
        try:
            doc = json.loads(self.path.read_text(encoding="utf-8"))
            if not (isinstance(doc, dict) and isinstance(doc.get("slots"), dict)):
                raise ValueError("wrong shape")
        except FileNotFoundError:
            doc = {"version": 1, "slots": {}}
        except (OSError, ValueError) as e:      # UnicodeDecodeError is a ValueError
            log.warning("reel_samples.json is unreadable and is being left alone: %s", e)
            self.damaged = True
            doc = {"version": 1, "slots": {}}
        self._doc = doc
        return doc

    def _save(self, doc: dict[str, Any]) -> None:
        if self.damaged:
            return                              # never overwrite a file we could not read
        p = self.path
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(doc, fh, indent=1)
        hostos.make_private(tmp, created_private=True)
        os.replace(tmp, p)

    @staticmethod
    def key(pid: str, slot: Any) -> str:
        return f"{pid}:{slot}"

    def get(self, pid: str, slot: Any) -> dict[str, Any] | None:
        with self._lock:
            return copy.deepcopy(self._load()["slots"].get(self.key(pid, slot)))

    def record(self, pid: str, slot: Any, *, spool_id: str | None, reel_id: str | None, pct: int | None,
               job_key: str | None, now_ts: float) -> bool:
        """Note this slot's percentage (once per UTC day) and the job printing on it (once). True if anything was
        written. The slot's record is replaced when its spool id or reel changes."""
        with self._lock:
            doc = self._load()
            k = self.key(pid, slot)
            rec = doc["slots"].get(k)
            changed = False
            if rec is None or rec.get("spool_id") != spool_id or rec.get("reel_id") != reel_id:
                rec = {"spool_id": spool_id, "reel_id": reel_id, "samples": [], "jobs": []}
                changed = True
            at = iso(datetime.fromtimestamp(now_ts, tz=timezone.utc))
            day = at[:10]
            if _finite(pct) and 0 <= pct <= 100:
                last = rec["samples"][-1] if rec["samples"] else None
                if last is None or last["day"] != day:
                    rec["samples"].append({"day": day, "at": at, "pct": int(pct)})
                    changed = True
                elif last["pct"] != int(pct):
                    last["pct"], last["at"] = int(pct), at       # the day's latest reading wins
                    changed = True
            if job_key and all(j["key"] != job_key for j in rec["jobs"]):
                rec["jobs"].append({"key": job_key, "at": at})
                changed = True
            if not changed:
                return False
            cut = iso(datetime.fromtimestamp(now_ts, tz=timezone.utc) - timedelta(days=self.KEEP_DAYS))
            rec["samples"] = [s for s in rec["samples"] if s["at"] >= cut]
            rec["jobs"] = [j for j in rec["jobs"] if j["at"] >= cut][-self.MAX_JOBS:]
            new = copy.deepcopy(doc)
            new["slots"][k] = rec
            self._save(new)
            self._doc = new
            return True
