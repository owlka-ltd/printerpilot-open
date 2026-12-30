"""The tuning tool's evidence, read from the Print Ledger and the how-was-it ratings. READ ONLY.

It calls ``Ledger.attempts`` / ``Ledger.settings_blob`` and ``AskStore.recent`` and nothing else: no insert, no
supersede, no delete, no driver. (Both stores are handed in; this module imports neither, so it cannot reach for a
write path or a printer.)

WHAT IS AND IS NOT THERE TODAY (measured on a COPY of the live ledger, 216 attempts): the material is recorded
(``materials``) and so is how each print ended, but ``settings_sha256`` is NULL on every attempt and ``settings_blobs``
is empty. The live recorder opens an attempt without passing the settings the print was sliced with. So against today's
ledger this source returns prints with ``settings=None`` and the tool answers "not enough evidence" for every filament.
That is the right answer and not a defect of the tool: it will not guess. The gap is upstream (the recorder must write
``settings`` at ``start_attempt``), and ``settings_for`` is the seam for another source of the same facts, such as the
config block Orca embeds at the end of the sliced file.
"""
from __future__ import annotations

from typing import Any, Callable

from .tuning import PrintEvidence


class LedgerEvidence:
    def __init__(self, ledger: Any, asks: Any | None = None,
                 settings_for: Callable[[dict[str, Any]], dict[str, Any] | None] | None = None):
        self._ledger, self._asks, self._settings_for = ledger, asks, settings_for

    def _ratings(self, printer_id: str) -> dict[str, str]:
        """attempt_id -> the customer's answer (great | ok | poor | failed). Dismissed and unanswered are absent."""
        out: dict[str, str] = {}
        if self._asks is None:
            return out
        try:
            for ask in self._asks.recent(printer_id, 500):
                if ask.get("rating") in ("great", "ok", "poor", "failed"):
                    for aid in ask.get("attempts", []):
                        out[aid] = ask["rating"]
        except Exception:                     # ratings are extra evidence; their absence must not hide the ledger
            return {}
        return out

    def prints(self, printer_id: str, limit: int) -> list[PrintEvidence]:
        ratings = self._ratings(printer_id)
        out = []
        for a in self._ledger.attempts(printer_id, limit):
            settings = None
            if self._settings_for is not None:
                settings = self._settings_for(a)
            if settings is None and a.get("settings_sha256"):
                settings = self._ledger.settings_blob(a["settings_sha256"])
            aid = a["attempt_id"]
            # A folded print's ratings may be keyed on a fragment; the head carries the fragments' ids.
            rating = ratings.get(aid) or next((ratings[f] for f in a.get("fragments", []) if f in ratings), None)
            out.append(PrintEvidence(
                attempt_id=aid, printer_id=a["printer_id"], when=str(a.get("started_at") or ""),
                materials=tuple(str(m.get("type")) for m in a.get("materials", []) if m.get("type")),
                settings=settings or None, outcome=a.get("outcome"), end_state=a.get("end_state"), rating=rating,
                last_layer=(self._ledger.print_info(aid) or {}).get("last_layer"), pauses=int(a.get("pauses") or 0)))
        return out
