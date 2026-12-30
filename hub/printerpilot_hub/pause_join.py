"""The pause count on the HISTORY LIST comes from the same place as the one on the job detail: the hub's ledger.

Previously, the list row counted `printing -> paused` flags off the camera recording while the detail screen used the
ledger's count. They are different stores that can disagree (the recording is cut at every hub restart; the ledger
carries one open pause across it), so a row saying "Paused 2 times" could sit above a detail saying "3 times". `GET
/v1/printers/{id}/prints` now carries the ledger's `pauses` / `paused_s` / blind-spot fields on each print and the
clients read THOSE, falling back to flags only when the hub sent none.

The join mirrors the clients' `JobDetailMatch.attempts` rule exactly (an attempt that names its recording belongs to
the print that recording is part of; one that does not is placed by its start time) so the two screens pick the same
attempts. A print the ledger has no certain match for gets NO pause fields: absence, never a zero."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

#: Mirrors `JobDetailMatch.startSlack` on both clients.
START_SLACK_S = 10


def _t(v: Any) -> float | None:
    try:
        return datetime.fromisoformat(str(v).replace("Z", "+00:00")).astimezone(timezone.utc).timestamp()
    except (ValueError, TypeError):
        return None


def attempts_for(print_row: dict[str, Any], attempts: list[dict[str, Any]], now: float) -> list[dict[str, Any]]:
    seg_ids = {s["job_id"] for s in print_row.get("segments") or []} | {print_row["print_id"]}
    begin = _t(print_row["started_at"])
    end = _t(print_row["ended_at"]) if print_row.get("ended_at") else now
    if begin is None or end is None:
        return []
    out = []
    for a in attempts:
        rec = a.get("recording_id")
        if rec:
            if rec in seg_ids:
                out.append(a)
            continue
        s = _t(a.get("started_at"))
        if s is not None and begin - START_SLACK_S <= s < end:
            out.append(a)
    return out


def attach_pauses(prints: list[dict[str, Any]], attempts: list[dict[str, Any]], now: float) -> list[dict[str, Any]]:
    """Adds `pauses`, `paused_s`, `paused_unwatched_s`, `paused_has_blind_spot` to each print that has a ledger
    record. Mutates and returns `prints`."""
    for p in prints:
        mine = attempts_for(p, attempts, now)
        counts = [a["pauses"] for a in mine if a.get("pauses") is not None]
        if not counts:
            continue
        p["pauses"] = sum(counts)
        p["paused_s"] = sum(a.get("paused_s") or 0 for a in mine)
        p["paused_unwatched_s"] = sum(a.get("paused_unwatched_s") or 0 for a in mine)
        p["paused_has_blind_spot"] = any(a.get("paused_has_blind_spot") for a in mine)
    return prints
