"""Small persisted state the app asked for: the alert list, notification preferences, APNs device tokens,
Live Activity push tokens, and the record of pushes that failed to send.

One JSON file (`hub_state.json` in the data dir, mode 0600: it holds device tokens), written atomically.
Nothing here talks to a printer. **Sending pushes lives in `push.py`** (it used to live nowhere at all, which is
why registration worked and no notification ever arrived); `push_allowed()` is the single place that sender asks
whether the user switched that kind of push off, and `forget_device()` is how it drops a token Apple says is dead.
"""
from __future__ import annotations

import json
import logging
import os
import threading
from typing import Any, Callable

from . import alert_state, hostos, paths
from .kept_text import KeptText
from .models import now_iso

log = logging.getLogger("printerpilot.state")

MAX_ALERTS = 50
# Enough to explain a recent silence without the state file growing without bound. See
# `record_push_sent`: before it existed, nothing recorded a push that SUCCEEDED, so "was it
# delivered?" was permanently unanswerable and the absence of a failure was indistinguishable from
# never having tried.
MAX_PUSH_SENT = 50
# Enough to see a pattern in /health without the state file growing without bound.
MAX_PUSH_FAILURES = 20
# The id of the one notice that says notifications are not working. It is never stored as an alert: `HubState`
# keeps one `push_outcome` row (the failure standing now) and the manager adds it, on one printer, after the persisted
# list is merged. It can be dismissed (its card's Dismiss, or a Clear on the printer that shows it) and then stays
# hidden until something ELSE fails, or anything fails after a push has got through. It goes away by itself when:
# an alert push reaches a phone or a new phone registers (any failure); any accepted push, a Live Activity included
# (the send never completed); or a connection to Apple succeeds (it never connected at all).
PUSH_TROUBLE_ID = "push-trouble"
#: How `push.py` begins the reason when it never got a connection to Apple (no name, no route, no handshake).
NO_ANSWER_FROM_APPLE = "could not reach Apple"
#: And when a send broke for any other reason: reaching Apple proves nothing about it.
SEND_DID_NOT_FINISH = "sending to Apple failed"


def _is_network(detail: Any) -> bool:
    return str(detail or "").startswith(NO_ANSWER_FROM_APPLE)


def _is_transport(detail: Any) -> bool:
    """A failure between this computer and Apple, as opposed to Apple or the setup refusing: an accepted push ends it."""
    return str(detail or "").startswith((NO_ANSWER_FROM_APPLE, SEND_DID_NOT_FINISH))


def _push_failure_key(row: dict[str, Any]) -> tuple[str, str]:
    """What makes a failure the same one again. ConnectTimeout and ConnectError are one outage."""
    detail = str(row.get("detail") or "")
    for kind in (NO_ANSWER_FROM_APPLE, SEND_DID_NOT_FINISH):
        if detail.startswith(kind):
            detail = kind
    return (detail, str(row.get("event") or ""))


# Conditions rather than events: they describe "right now" and must vanish when the condition does.
TRANSIENT_ALERT_PREFIXES = ("offline", "driver-error")

#: Which rows a Clear removes. See `HubState.clear_alerts`.
CLEAR_SCOPES = ("live", "resolved", "all")

# A PAUSE THAT THE PRINTER ITSELF HAS GIVEN UP ON. Synthesised by `print_notices`, never reported by
# a driver, and a CONDITION in the same sense as the two above: it is true for as long as it is true
# and it vanishes when the printer is picked up again. Kept separate from `TRANSIENT_ALERT_PREFIXES`
# because those two mean "the hub cannot see the printer" and this one means the opposite -- the hub
# can see it perfectly well and does not like what it sees.
PAUSE_CONDITION_PREFIX = "pause-abandoned"

# THE BUILD PLATE LOOKS EMPTY WHILE THE PRINTER SAYS IT IS PRINTING. Synthesised by `plate_watch` from the camera
# frames the recorder already writes; never reported by a driver. A condition like the two above: true while it is
# true. ALERT ONLY -- nothing in the hub acts on it.
PLATE_CONDITION_PREFIX = "plate-empty"   # == alert_state.PLATE_ALERT_PREFIX; a test pins it

# THE HUB HAS STOPPED RECORDING A LIVE PRINT. Synthesised by `recorder.Recorder.watch_once`, never reported by a
# driver. A condition like the three above: true while it is true, told once per episode.
STRAIN_CONDITION_PREFIX = "host-strain"   # == host_watch.STRAIN_PREFIX; a test pins it
RECORDING_CONDITION_PREFIX = "recording-stopped"   # == alert_state.RECORDING_ALERT_PREFIX; a test pins it

# HOW LONG THE HUB MUST HAVE BEEN UNABLE TO REACH A PRINTER BEFORE THE CUSTOMER IS TOLD.
#
# THE SAME 180 SECONDS AS `PrintWatch.lostTrackGrace` IN THE APP, and they have to agree. Both
# answer one question — "is this the hub being briefly away, or the printer having stopped?" — on two
# channels that reach the same phone: the lock-screen card the app draws, and this notification. Two
# different numbers would mean the card and the buzz disagreed about whether anything was wrong, and
# the shorter one would reintroduce the false alarm the longer one exists to remove. Pinned from the
# app side by `testTheHubWaitsExactlyAsLongAsTheAppBeforeCallingAPrinterStopped`.
#
# Measured: a hub restart to deploy was back in five seconds, and the recorder logged `offline ->
# printing` for printers that never stopped three times, once per restart.
CONNECTION_GRACE_S = 180

# THE FLOOR BETWEEN TWO ATTEMPTS AT THE SAME CONDITION, once one has failed.
#
# A failed send is retried (`untell_condition`), and without a floor it is retried on EVERY tick for
# as long as the outage and the failure both last. The common failure is a hub with no Apple key in
# the Keychain, where `PushSender.send` raises on every call -- so a new customer with one offline
# printer would write two state-file records per tick, for ever, and fill the log. Sixty seconds is
# well inside the three-minute hold, so a real outage is still announced within seconds of APNs
# coming back; it only stops the hammering. Raised by review.
CONDITION_RETRY_GAP_S = 60

PREF_EVENTS = ("print_started", "print_complete", "print_paused", "print_error", "print_cancelled",
               "custom_watches", "ai_failure", "eta_method_change", "connection",
               # Wave 3.
               "first_layer_done", "ams_humidity")
# Which switch governs which push `event` (HUB-API-EXTENSIONS section 2). print_resumed rides with the
# pause switch: the contract has no switch of its own for it.
EVENT_TO_PREF = {
    "print_started": "print_started", "print_complete": "print_complete", "print_paused": "print_paused",
    "print_resumed": "print_paused", "pause_forecast": "print_paused", "print_error": "print_error", "print_cancelled": "print_cancelled",
    "watch_triggered": "custom_watches", "ai_failure": "ai_failure", "eta_method_change": "eta_method_change",
    "connection_lost": "connection", "connection_restored": "connection",
    "first_layer_done": "first_layer_done", "ams_damp": "ams_humidity", "ams_dried": "ams_humidity",
    # The run-out pause coming: the same switch as the pause itself, like `pause_forecast` (spec (d)).
    "reel_runs_out": "print_paused",
    # The auto-recovery outcome ("could not be restarted, the bed is cooling" / "restarted, bed back"): its own event so it
    # never reads as a repeat of the shutdown push, governed by the same "print errors" switch.
    "printer_recovery": "print_error",
}

#: Wave 3 cards whose Dismiss / "I've dried it" / "Done" ride the existing one-card Clear
#: (`DELETE /v1/printers/{id}/alerts?scope=live&id=<alert>`), so no app needs a new route. They are not stored alerts:
#: `clear_alerts` hands these ids to `notice_clear` (`print_notices` owns the bookkeeping) and touches nothing else.
NOTICE_CARD_PREFIXES = ("ams-damp-", "ams-dried-", "reel-runs-out-")


class PrefsError(ValueError):
    pass


def validate_prefs(body: Any) -> dict[str, Any]:
    """`{events:{<name>: bool}, ai_check_interval_s:{printer_id: seconds}}`; unknown event names are refused."""
    if not isinstance(body, dict):
        raise PrefsError("The body must be an object.")
    events = body.get("events", {})
    if not isinstance(events, dict):
        raise PrefsError("events must be an object of true/false switches.")
    clean_events: dict[str, bool] = {}
    for k, v in events.items():
        if k not in PREF_EVENTS:
            raise PrefsError(f"Unknown notification type {k!r}.")
        if not isinstance(v, bool):
            raise PrefsError(f"{k} must be true or false.")
        clean_events[k] = v
    intervals = body.get("ai_check_interval_s", {})
    if not isinstance(intervals, dict):
        raise PrefsError("ai_check_interval_s must map a printer id to seconds.")
    clean_iv: dict[str, float] = {}
    for k, v in intervals.items():
        # 0 means the AI check is switched off for that printer (the app's "Off" option).
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not (v == 0 or 10 <= v <= 86400):
            raise PrefsError(f"The check interval for {k} must be 0 (off) or 10 to 86400 seconds.")
        clean_iv[str(k)] = v
    return {"events": clean_events, "ai_check_interval_s": clean_iv}


class HubState:
    def __init__(self, path=None):
        self._path = path
        self._text = KeptText()
        self._lock = threading.Lock()
        # THE CONDITION CLOCKS, IN MEMORY, AND WHY THEY ARE NOT ONLY ON DISK. `_save` raises on
        # `OSError`, and a full disk has happened on this machine. If the clock lived only in the
        # file, an unwritable file meant `first` was never recorded, every poll restarted the three
        # minutes, and a printer that had stopped was NEVER announced -- silence, out of a disk
        # problem, on the one notification that exists because it must not be missed.
        #
        # So memory decides and disk only remembers across a restart. A failed save degrades this to "he may
        # be told again after a hub restart", which is a repeat; the alternative was never being told at all.
        # Seeded from the file on first use, so a restart mid-outage still does not re-announce it. Found by
        # review.
        self._cond: dict[str, dict[str, dict[str, Any]]] | None = None
        #: Wave 3 hooks, set by `print_notices` / the server at start-up. None: the hub behaves as before wave 3.
        #: `notice_clear(printer_id, alert_id) -> bool` handles a wave 3 card's Dismiss / done; `picture_for_alert(
        #: printer_id, alert_id) -> url | None` gives an alert row the picture its notification carried.
        self.notice_clear: Any = None
        self.picture_for_alert: Any = None

    @property
    def path(self):
        return self._path or (paths.data_dir() / "hub_state.json")

    # ---- file ---------------------------------------------------------------------------
    def _load(self) -> dict[str, Any]:
        try:
            doc = json.loads(self._text.read(self.path))
            return doc if isinstance(doc, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save(self, doc: dict[str, Any]) -> None:
        p = self.path
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(doc, fh, indent=1)
        hostos.make_private(tmp, created_private=True)
        os.replace(tmp, p)

    # ---- alerts -------------------------------------------------------------------------------
    def merge_alerts(self, printer_id: str, live: list[dict[str, Any]], *,
                     printer_state: str | None = None, job: Any = None,
                     now: float | None = None) -> list[dict[str, Any]]:
        """`_merge_alerts`, plus the picture its notification carried on any row that has one (wave 3: an optional
        `picture_url`, the same frozen picture as the push; an older app ignores the key)."""
        rows = self._merge_alerts(printer_id, live, printer_state=printer_state, job=job, now=now)
        look = self.picture_for_alert
        if look is None:
            return rows
        out = []
        for a in rows:
            try:
                url = look(printer_id, str(a.get("id") or ""))
            except Exception:                                 # a picture is a nicety; it must never hide an alert
                url = None
            out.append({**a, "picture_url": url} if url else a)
        return out

    # ---- wave 3 notice bookkeeping (first layer, AMS damp, reel runs out) ----------------------------------
    def notice_get(self, key: str) -> Any:
        """A small piece of `print_notices` bookkeeping that must survive a hub restart, or None."""
        return (self._load().get("notices") or {}).get(key)

    def notice_set(self, key: str, value: Any) -> None:
        """Store it. Raises OSError on a full disk, like every save here; callers keep their own copy in memory."""
        with self._lock:
            doc = self._load()
            notes = doc.setdefault("notices", {})
            if notes.get(key) == value:
                return
            notes[key] = value
            self._save(doc)

    def _merge_alerts(self, printer_id: str, live: list[dict[str, Any]], *,
                      printer_state: str | None = None, job: Any = None,
                      now: float | None = None) -> list[dict[str, Any]]:
        """Fold what the driver reports right now into the persisted list and return the LIVE list to show.

        **IT USED TO ACCUMULATE, AND THAT WOKE THE USER AT MIDNIGHT.** Every non-transient alert was kept until a human
        pressed Clear, so the list was a history of everything that had ever been true, served as the printer's present
        condition. Six hours-old Bambu codes decoded into "a jammed filament in AMS lite slot 3" and he got out of bed;
        the A1 had been printing fine the whole time. Separately, HMS `0300400C` ("The task was canceled") from a print
        that ended at 19:13:58 was shown beside a different, healthy job that started at 19:32:34.

        An alert is now LIVE only while the printer is still reporting it, in the job it belongs to.
        **`alert_state` owns that lifecycle and every one of its judgement calls, including the three
        separate reasons a resolved alert is NOT retired** (never served, served within the keep period, a
        fault that killed the print). Read that file before changing anything here. Retired alerts go
        to `history`, which `alert_history()` serves and which keeps `at`, `resolved_at` and the job.

        `printer_state` and `job` are the rest of the status read this call belongs to, and they are what the user
        asked for Both default to None so a caller that has only the alerts still works — and that default FAILS
        TOWARDS SHOWING, since with no job every row binds to the printer and nothing retires for belonging to an old
        print.

        New alert ids are added (keeping the time first seen). Condition alerts (offline,
        driver-error) are never persisted at all and show only while they are true. An alert that was
        still being reported when the user cleared it stays hidden until the printer stops reporting
        it, so a standing condition does not come straight back; if it later recurs it shows again.

        **A KNOWN ALERT'S TEXT IS REFRESHED; ITS TIMESTAMP IS NOT.** This used to `continue` on a known id, so the
        first sentence an alert was ever raised with was the sentence it kept for ever. That made a whole class of fix
        invisible to the person it was written for: decoding Bambu's `print_error` table changed the words for
        `print-error-05008057`, and a Bambu A1 had been raising that exact id for hours, so he would have gone on
        reading `The printer reported error code 05008057.` until the error cleared on its own. Clearing it on the
        phone does not help either -- a cleared id stays suppressed while the printer keeps reporting it.

        The same staleness bites without any code change at all: an alert first seen while Bambu's
        description endpoint was unreachable keeps its "no description" wording permanently, even though the
        table arrives a minute later. Found by the independent reviewer of the decode change, which is
        exactly the kind of defect no test of that change could see.

        `at` deliberately still means FIRST SEEN, because that is what the list is sorted by and what the customer
        reads as "when did this start". `text`, `kind` and `level` are refreshed. `level` is a pure function of the id,
        but that function can change with a fix (the Bambu refused-command HMS), and a stored row must follow it.

        **THIS WAS A SECOND, SEPARATE BUG, AND IT WAS NOT A BAMBU ONE: KLIPPER HAS BEEN SHOWING THE FIRST MESSAGE IT
        EVER SENT.** Moonraker's `print-error` and `print-message` ids are CONSTANT while their text carries
        `ps["message"]` -- one id covering many different messages. So on an SV08 Max and a Snapmaker U1, a Klipper
        message that changed was frozen at whichever one happened to arrive first, for the life of the alert. That is a
        wrong sentence on his phone about a printer that is telling us something else, and it predates the Bambu work
        entirely; it was found only because the reviewer of that work was asked whether this function was safe for the
        other drivers.

        A no-op for the stubs, whose text is fixed. Transient alerts (offline, driver-error) never reach
        this branch at all: they are filtered above and never persisted. No alert kind was found where
        keeping the original wording was the intention rather than an accident -- a persisted alert's job
        is to say what is wrong NOW.
        """
        import time as _time
        stamp = now if now is not None else _time.time()
        with self._lock:
            doc = self._load()
            al = doc.setdefault("alerts", {}).setdefault(printer_id, {"items": [], "suppressed": []})
            # ONE STABLE IDENTITY PER PRINT: a Moonraker `started_at` wobbles by seconds on every read, and
            # the fingerprint is part of every alert's key. See `alert_state.JOB_DRIFT_S`.
            current_job = alert_state.canonical_job(alert_state.job_fingerprint(job), alert_state.known_jobs(al))
            history = al.setdefault("history", [])
            live_ids = {str(a["id"]) for a in live}
            changed = False

            # **A HUB THAT CANNOT SEE THE PRINTER HAS NOT BEEN TOLD ANYTHING CLEARED.** Raised by the independent
            # reviewer. When a driver is not connected, `_printer_raw` and `BambuDriver.status` return ONLY the
            # transient `offline` / `driver-error` alert, with state `idle` and no job -- so every stored row looks
            # absent, and without this guard the hub would stamp them all `no_longer_reported` and tell him none of
            # them were being reported any more. That is a false claim about the printer, and it would fire on
            # every Wi-Fi stutter and every deploy: `CONNECTION_GRACE_S` records THREE hub restarts in one day,
            # each of which serves `offline` for a few seconds.
            #
            # Silence is not evidence. Nothing is advanced, nothing is resolved, nothing is retired
            # and NO SUPPRESSION IS PRUNED until the printer is answering again and has had its say.
            # The pruning is deliberately below this return for the same reason as the rest: it
            # drops a suppression once the printer stops reporting the thing he cleared, and an
            # unreachable printer is not reporting anything, so an offline blip would otherwise put
            # every alert he had dismissed straight back on his screen.
            # THE TEST IS "NOTHING BUT A TRANSIENT", NOT "A TRANSIENT IS PRESENT". Today the two are
            # the same -- `manager._printer_raw` and `BambuDriver.status` both return early with the
            # transient alert as the WHOLE list -- but a guard that keys on mere presence would stop
            # persisting a real alert the moment some future driver reported one alongside an
            # `offline`, which is a worse failure than the one this guard prevents. If a driver IS
            # telling us about a fault, it is not blind, whatever else is in the list.
            transient = [a for a in live if str(a.get("id") or "").startswith(TRANSIENT_ALERT_PREFIXES)]
            if transient and len(transient) == len(live):
                persisted = alert_state.one_row_per_alert([alert_state.served(r, now=stamp) for r in al["items"]])
                shown = persisted + [a for a in live
                                     if str(a["id"]).startswith(TRANSIENT_ALERT_PREFIXES)]
                return sorted(shown, key=lambda a: a["at"], reverse=True)

            sup = [i for i in al["suppressed"]
                   if alert_state.suppression_still_true(i, live_ids, current_job)]
            if sup != al["suppressed"]:
                al["suppressed"], changed = sup, True
            sup_set = set(al["suppressed"])

            # A ROW WRITTEN BEFORE THIS RULE HAS NO `job`, and a row whose alert was raised while the
            # printer was idle has `job` None. Either must ADOPT the job it is now being reported in
            # rather than be left behind while a duplicate row opens beside it -- one fault, two
            # lines on his phone, which is its own false story. A row bound to a DIFFERENT, non-None
            # job never adopts: that is the `0300400C` case and the whole point of `row_key`.
            for row in al["items"]:
                if row.get("job") in (None, "") and str(row.get("id")) in live_ids and current_job:
                    row["job"] = current_job
                    changed = True

            known: dict[str, dict[str, Any]] = {}
            for row in al["items"]:
                known[alert_state.row_key(str(row.get("id")), row.get("job"))] = row
            reported = {alert_state.row_key(str(a["id"]), current_job): a for a in live
                        if not str(a["id"]).startswith(TRANSIENT_ALERT_PREFIXES)}

            kept: list[dict[str, Any]] = []
            for row in al["items"]:
                key = alert_state.row_key(str(row.get("id")), row.get("job"))
                here = reported.get(key)
                if here is not None:
                    # The text is refreshed and `at` is not: see the paragraphs above. Preserved
                    # exactly, because it is what makes the decoded Bambu wording reach the phone.
                    text = here.get("text")
                    if text and row.get("text") != text:
                        row["text"] = text
                        changed = True
                    # `kind` likewise: a Bambu error first seen while the printer was still PREPARING gains
                    # `print_failed` when the printer says FAILED a second later.
                    kind = here.get("kind")
                    if kind and row.get("kind") != kind:
                        row["kind"] = kind
                        changed = True
                    # `level` likewise. It is still a function of the id, but the FUNCTION changed: Bambu's HMS
                    # 0500_0500_0001_0007 is a refused command, now "info", and a row stored as "error" before that fix
                    # would otherwise keep reading as a fatal fault on a print that is fine.
                    level = here.get("level")
                    if level and row.get("level") != level:
                        row["level"] = level
                        changed = True
                    # `body` and `pill` likewise: the "restarted for you" notice rewrites both when the bed stops being
                    # held, and a stored row kept saying "held at 65°C" after it no longer was.
                    for k in ("body", "pill"):
                        v = here.get(k)
                        if v and row.get(k) != v:
                            row[k] = v
                            changed = True
                # `last_state` IS IN THIS TUPLE AND LEAVING IT OUT COST A WHOLE RULE. It is the only
                # record of whether a print DIED while this alert was true, and a read in which the
                # alert was unchanged otherwise is exactly the read that observes `printing ->
                # error`. Without it that read set `last_state` on a dict loaded from disk, saved
                # nothing, and threw it away -- so `print_failed` was never reached and a fault that
                # killed a print retired like any other. Caught by
                # `test_a_fault_that_killed_the_print_survives_the_print_ending`.
                before = alert_state.lifecycle_fields(row)
                verdict = alert_state.advance(row, present=here is not None, current_job=current_job,
                                              printer_state=printer_state, now=stamp)
                if alert_state.lifecycle_fields(row) != before:
                    changed = True
                if verdict == "live":
                    kept.append(row)
                else:
                    history.append(row)
                    changed = True

            for key, a in reported.items():
                if key in known or alert_state.is_suppressed(sup_set, str(a["id"]), current_job):
                    continue
                row = dict(a)
                row["job"] = current_job
                row["live"] = True
                if printer_state:
                    row["last_state"] = str(printer_state)
                kept.append(row)
                changed = True

            if len(kept) > MAX_ALERTS:
                # **THE CAP USED TO DELETE, AND IT PREFERRED THE OLDEST, WHICH IS THE ONE HE HAS LEAST LIKELY SEEN.**
                # `kept[-MAX_ALERTS:]` dropped the front of the list on the floor -- including, now that an
                # undelivered alert stays live indefinitely, an alert nobody had ever been shown. Raised by the
                # independent reviewer; it was true before this change too, which is why it is fixed here rather than
                # left as the one silent loss in a file about not losing things.
                #
                # Two changes, both in the "keep telling him" direction: an evicted row goes to
                # HISTORY rather than nowhere, and rows he has already been shown are evicted FIRST,
                # so the undelivered ones are the last to go.
                over = len(kept) - MAX_ALERTS
                # Then, among those, RESOLVED notes before still-live conditions: a resolved note now
                # lives a week, so a full list is mostly notes, and a still-reported fault that was
                # evicted would only be re-raised as a new row on the next read.
                order = sorted(range(len(kept)),
                               key=lambda i: (not isinstance(kept[i].get("delivered_at"), (int, float)),
                                              not kept[i].get("resolved_at"), i))
                drop = set(order[:over])
                for i in order[:over]:
                    row = kept[i]
                    row["live"] = False
                    row.setdefault("resolution", "evicted")
                    row.setdefault("resolved_at", alert_state.iso_at(stamp))
                    history.append(row)
                kept = [r for i, r in enumerate(kept) if i not in drop]
                changed = True
            al["items"] = kept
            if len(history) > alert_state.MAX_ALERT_HISTORY:
                del history[:-alert_state.MAX_ALERT_HISTORY]
                changed = True
            if changed:
                self._save(doc)
            persisted = alert_state.one_row_per_alert([alert_state.served(r, now=stamp) for r in kept])
        shown = persisted + [a for a in live if str(a["id"]).startswith(TRANSIENT_ALERT_PREFIXES)]
        return sorted(shown, key=lambda a: a["at"], reverse=True)

    def alert_history(self, printer_id: str, *, now: float | None = None) -> list[dict[str, Any]]:
        """WHAT HAPPENED AND WHEN, newest first. Retired alerts, which are no longer in `alerts`.

        THIS IS THE OTHER HALF OF THE FIX AND IT IS NOT OPTIONAL. Auto-retiring without somewhere for
        the retired to go would delete the record of his evening, which is the never-lose-a-message
        rule broken from the other end. Every row keeps `at` (first seen), `resolved_at`, the job it
        belonged to and why it ended, and `alert_state.served` puts its age into its own sentence, so
        it reads as history rather than as now.
        """
        import time as _time
        stamp = now if now is not None else _time.time()
        rows = ((self._load().get("alerts") or {}).get(printer_id) or {}).get("history") or []
        # `relative=False`: a history row's sentence must be STABLE. See `alert_state.served` -- a
        # recomputed age would change the printer dict, and so send an SSE/relay update once a minute
        # for ever, over decoration (it does NOT cause an Apple push: those come only from a percent or
        # layer change and the offline/driver-error/pause conditions, never from alert text).
        # `at` and `resolved_at` are on the row for the app to render.
        out = []
        for r in rows:
            if not isinstance(r, dict) or not r.get("id"):
                continue
            entry = alert_state.served(r, now=stamp, relative=False)
            if r.get("dismissed"):
                entry["dismissed"] = True          # he pressed Clear; see `clear_alerts`
            out.append(entry)
        return sorted(out, key=lambda a: str(a.get("resolved_at") or a.get("at") or ""), reverse=True)

    def mark_alerts_surfaced(self, printer_id: str, alert_ids: list[str] | set[str],
                             *, now: float | None = None) -> None:
        """POSITIVE EVIDENCE THAT AN ALERT WENT OUT TO A CLIENT. Nothing retires without it.

        WHY DELIVERY HAS TO BE RECORDED SEPARATELY FROM THE MERGE. `merge_alerts` runs on every
        recorder tick, several times a second, for its own bookkeeping -- nobody is being told
        anything. If the merge counted as delivery, every alert would be "delivered" the instant it
        was raised and auto-retiring would become the message-loss it is built to avoid. So this is
        called ONLY from the handlers that serve a printer to a real client, and the recorder's
        ticks deliberately do not call it.

        **AN HTTP 200 MEANS SERVED, NEVER SEEN.** The same honesty as `record_push_sent`: the phone
        may be in a pocket, the app may be in the background, the request may be the desktop mirror.
        It is the best evidence that exists on this side of the wire, and it is why retiring then
        waits `alert_state.RESOLVED_NOTE_KEEP_S` on top rather than firing on the next poll.

        Only the FIRST delivery is recorded, so the dwell measures from the first chance he had to
        see **the resolved form** — `alert_state.advance` clears this stamp the moment an alert
        resolves, so a delivery made while it was still live never counts towards retiring it. Only
        a row that is currently live is stamped, so this can never resurrect a retired one. Writes
        at most once per alert, not once per poll.
        """
        ids = {str(i) for i in alert_ids}
        if not ids:
            return
        import time as _time
        stamp = now if now is not None else _time.time()
        with self._lock:
            doc = self._load()
            rows = ((doc.get("alerts") or {}).get(printer_id) or {}).get("items") or []
            changed = False
            for row in rows:
                if (str(row.get("id")) in ids and row.get("live")
                        and not isinstance(row.get("delivered_at"), (int, float))):
                    row["delivered_at"] = stamp
                    changed = True
            if not changed:
                return
            try:
                self._save(doc)
            except OSError as e:
                # FAILS TOWARDS SHOWING: an unrecorded delivery means the alert is never retired,
                # which is a repeat rather than a silence. The opposite default would let a full
                # disk retire alerts he had never been shown.
                log.warning("could not record that alerts were served (%s)", e)

    def due_conditions(self, printer_id: str, live: list[dict[str, Any]], *,
                       now: float | None = None, grace_s: float = CONNECTION_GRACE_S,
                       prefixes: tuple[str, ...] = TRANSIENT_ALERT_PREFIXES) -> list[dict[str, Any]]:
        """Which CONDITION alerts are due a notification right now. At most one per condition per episode.

        WHY THIS EXISTS AT ALL. `PrintNotices.notify_alert` was written to send these and had NO PRODUCTION
        CALLER — only `hub/tests/test_print_notices.py`. So from the day it was written until then a printer
        that stopped answering notified the customer of nothing: no push, no buzz, and with the app closed
        no lock-screen card either. The hub knew, `/v1/printers` said so, and nobody was told. This is the
        decision half of wiring it up; `print_notices` sends. # TWO THINGS HAVE TO BE TRUE AT ONCE, which is
        why this is a method on the state store rather than a flag in the sender: #
        1. **A BLIP IS NOT AN OUTAGE.** `manager._printer_raw` serves `state: "offline"` with an
           `offline` alert from the moment the hub starts until each driver connects, so every hub
           restart, every Mac reboot and every network stutter raises this condition for a few
           seconds. Nothing is announced until it has stood for `grace_s`.
        2. **AN OUTAGE IS ONE PIECE OF NEWS, NOT ONE PER POLL.** The condition is re-minted on every status
           read with a fresh `now_iso()`, so "a new alert id" cannot be the test — the id is a CONSTANT
           (`offline`, `driver-error`). Told once, it is not told again until the printer answers and later
           stops answering: a second episode. And the record is ON DISK, so a hub restart mid-outage does
           not re-announce an outage the customer already knows about — the lesson, where one verdict
           repeated 135 times across twelve branches filled a digest with 1,620 identical lines.
        #
        Returns the alert dicts as the driver reported them, so the caller words the notification from
        the printer's own text rather than inventing one.
        """
        import time as _time
        stamp = now if now is not None else _time.time()
        live_conditions = [a for a in live if str(a.get("id") or "").startswith(prefixes)]
        with self._lock:
            book = self._conditions_locked()
            seen = book.setdefault(printer_id, {})
            live_ids = {str(a["id"]) for a in live_conditions}
            # THE EPISODE IS OVER FOR ANYTHING NO LONGER TRUE, and forgetting it is what makes the
            # NEXT episode news. A condition that is still true keeps its clock, so an outage already
            # announced is not announced again.
            changed = False
            # ONLY THIS CLASS OF CONDITION. Two callers share this book -- the connection one and
            # the abandoned-pause one -- and each sees only its own prefixes as live. Pruning
            # everything absent would mean each call deleted the other's episode, so an outage and
            # an abandoned pause at once would re-announce each other for ever.
            for gone in [k for k in seen if k.startswith(prefixes) and k not in live_ids]:
                del seen[gone]
                changed = True
            due: list[dict[str, Any]] = []
            for a in live_conditions:
                aid = str(a["id"])
                row = seen.setdefault(aid, {"first": stamp, "told": False})
                if not isinstance(row.get("first"), (int, float)):
                    row["first"] = stamp          # a row written by an older hub, or a hand-edited file
                    changed = True
                if row.get("told"):
                    continue
                if stamp - float(row["first"]) < grace_s:
                    changed = True
                    continue
                # A PREVIOUS ATTEMPT FAILED AND IS NOT YET DUE AGAIN. See
                # `CONDITION_RETRY_GAP_S`: the news is still owed, it is simply not re-attempted on
                # every tick while whatever broke is still broken.
                retry_at = row.get("retry_at")
                if isinstance(retry_at, (int, float)) and stamp < retry_at:
                    continue
                row["told"] = True
                changed = True
                due.append(a)
            if not seen:
                book.pop(printer_id, None)
            if changed:
                self._persist_conditions_locked()
        return due

    def untell_condition(self, printer_id: str, alert_id: str, *, now: float | None = None) -> None:
        """Put a condition back to "not yet announced", because the notification did not go.

        WITHOUT THIS A FAILED SEND LOSES THE OUTAGE FOR GOOD. `due_conditions` marks a condition told BEFORE
        the push is attempted -- it has to, or two overlapping ticks would both send -- so a transient APNs
        error, or no registered device at the moment the hold expired, meant that outage was never announced
        at all. The row keeps its `first`, so the retry happens on the very next tick and is still at most
        one attempt per tick. Found by review.
        """
        import time as _time
        stamp = now if now is not None else _time.time()
        with self._lock:
            row = self._conditions_locked().get(printer_id, {}).get(alert_id)
            if row is None or not row.get("told"):
                return
            row["told"] = False
            row["retry_at"] = stamp + CONDITION_RETRY_GAP_S
            self._persist_conditions_locked()

    def _conditions_locked(self) -> dict[str, dict[str, dict[str, Any]]]:
        """The in-memory condition clocks, seeded from the file once. Call with the lock held."""
        if self._cond is None:
            raw = self._load().get("conditions")
            book: dict[str, dict[str, dict[str, Any]]] = {}
            if isinstance(raw, dict):
                for pid, rows in raw.items():
                    if isinstance(rows, dict):
                        book[str(pid)] = {str(k): dict(v) for k, v in rows.items() if isinstance(v, dict)}
            self._cond = book
        return self._cond

    def _persist_conditions_locked(self) -> None:
        """Best effort, and deliberately so: see `__init__`. A file we cannot write must not be able
        to silence a printer that has stopped."""
        try:
            doc = self._load()
            doc["conditions"] = self._cond or {}
            self._save(doc)
        except OSError as e:
            log.warning("could not record the condition clocks (%s); they are still held in memory", e)

    def record_push_sent(self, event: str, *, recipients: int, statuses: list[Any],
                         kind: str = "alert") -> None:
        """Write down that a push WENT. Nothing did this before, and the gap was not cosmetic.

        WHY IT MATTERS, from a real silence. Once a Snapmaker U1 stood paused for 4.59 hours with its
        heaters off (ledger `attempt_events` 01:09:14 -> 05:44:40 UTC, layer 57) and the user says nothing
        told him. `print_paused` was switched on, `recorder._fire` does send it, and `hub_state.json`
        carried no `push_failures` entry at all -- so nothing raised, nothing came back non-ok, and nothing
        reached zero recipients. And that is as far as the records go, because the only trace a successful
        push left was the ABSENCE of a failure, which is indistinguishable from never having tried. The
        silence could not be explained.

        **AN APNs 200 MEANS ACCEPTED, NEVER DISPLAYED.** Apple accepting a push says nothing about
        whether iOS showed it: notification permission can be off, a Focus mode can swallow it, the
        token can belong to an app build that is no longer installed. So this is evidence that the
        hub did its part, and it must never be read as evidence that he saw anything. Same trap as
        `merge_alerts` on the Bambu side: correct code, nothing on the phone.

        NO TOKENS ARE STORED. `push.py` is explicit that a token must never reach a log or a repr;
        the count and the statuses are what explain a silence, and neither identifies a device.
        """
        try:                                   # any push Apple accepted, a Live Activity included, proves the way there
            self._clear_push_trouble_if(_is_transport)
        except OSError as e:
            log.warning("could not clear the notifications notice (%s)", e)
        row = {"at": now_iso(), "event": event, "kind": kind, "recipients": int(recipients),
               "statuses": [s for s in statuses][:8]}
        with self._lock:
            doc = self._load()
            sent = doc.setdefault("push_sent", [])
            sent.append(row)
            if len(sent) > MAX_PUSH_SENT:
                del sent[:-MAX_PUSH_SENT]
            try:
                self._save(doc)
            except OSError as e:
                log.warning("could not record a delivered push (%s)", e)

    def mark_snapshot_surfaced(self, printers: Any, *, now: float | None = None) -> None:
        """A WHOLE `/v1/printers` BODY WENT TO A PHONE. Record every alert in it as served.

        The relay's subscription channel pushes this list over its WebSocket and never touches the HTTP route,
        so this is the only evidence that exists when the phone is outside the house -- which is how the user
        uses it. Wired in `hub._start_relay` and called by `RelayClient._push` only after a frame has actually
        been sealed and sent to a paired peer.

        Tolerant of anything, deliberately: it is handed a decoded wire body and a surprise in it
        must not be able to break a phone's subscription.

        **THE KNOWN SOFT SPOT, AND IT IS SAID PLAINLY RATHER THAN HIDDEN (independent review).**
        `RelayClient._push` calls this once a frame has been sealed and sent to a subscribed peer — which
        proves it reached the RELAY, not that it reached the phone. If the app is suspended but its
        subscription has not yet dropped, a fault that appears and clears overnight can be stamped as shown and
        retired ten minutes later; it is then in `alert_history` and, until the app renders that, invisible. It
        takes the user being asleep with a live subscription held by a suspended app, and the same weakness
        sits under every APNs `record_push_sent` on this hub, where it is spelt out in the same words: ACCEPTED
        IS NOT DISPLAYED. The honest fix is an acknowledgement from the phone, which the wire protocol does not
        have; it is not worth inventing one before the app renders history, because that is the change that
        makes this soft spot cost nothing.
        """
        if not isinstance(printers, list):
            return
        for p in printers:
            if not isinstance(p, dict) or not p.get("id"):
                continue
            self.mark_alerts_surfaced(str(p["id"]), [str(a["id"]) for a in (p.get("alerts") or [])
                                                     if isinstance(a, dict) and a.get("id")],
                                      now=now)

    def pushes_sent(self) -> list[dict[str, Any]]:
        """The recent successful pushes, newest last. What `/health` reports."""
        return list(self._load().get("push_sent") or [])

    def forget_conditions(self, printer_id: str) -> None:
        """Drop a printer's condition bookkeeping, so the next outage is news.

        CALLED WHEN A PRINTER IS REMOVED (`Manager.remove`). Without that call the docstring was a false
        claim and the row outlived the printer: removed while an outage was already announced, re-added
        still unreachable, and he would have been told nothing until it answered once. Found by review.
        """
        with self._lock:
            if self._conditions_locked().pop(printer_id, None) is not None:
                self._persist_conditions_locked()

    def clear_alerts(self, printer_id: str, live: list[dict[str, Any]] | None = None,
                     job: Any = None, scope: str = "all", only_id: str | None = None,
                     carries_notice: bool = False) -> int:
        """He pressed Clear. Returns how many rows left the list.

        **`scope` SAYS WHICH CLEAR BUTTON THIS WAS.** The app has two, and until this parameter existed the
        hub received the identical request from both and could not tell them apart. The one on a "Needs you"
        card means "I have dealt with this PROBLEM"; the one in the bell means "empty my notifications".
        Pressing the first also swept that printer's RESOLVED notes out of the bell -- notes he had never
        asked to dismiss, and may never have read. A record vanishing is always worse than one shown twice.

        * `live`     -- only conditions still standing (no `resolved_at`). Resolved notes stay put.
          This is what a "Needs you" Clear sends.
        * `resolved` -- only resolved notes. Nothing is suppressed, because nothing here is still
          being reported.
        * `all`      -- everything, as before. The default, so an app build that predates `scope`
          (and its bell Clear, which MEANS everything) behaves exactly as it always did. An old
          build's Needs-you Clear still sweeps the notes; the only fix for that is the new build.

        Empty the list selected by `scope`.

        **CLEARED IS NOT DELETED ANY MORE.** Every cleared alert is moved to `history`, not dropped.
        Dismissing something off the front screen is not a decision to destroy the record of it, and
        with auto-retiring now in place history is where every other finished alert goes too -- it
        would be strange, and a message-loss, for the one he acknowledged to be the one erased.

        Suppression is unchanged in intent and now job-scoped (`alert_state.row_key`): an alert still
        being reported stays hidden until the printer stops reporting it, so a standing condition
        does not bounce straight back, and clearing a fault during one print does not silence the
        same fault during the next.
        """
        if scope not in CLEAR_SCOPES:
            raise ValueError(f"unknown clear scope {scope!r}; expected one of {CLEAR_SCOPES}")
        if only_id == PUSH_TROUBLE_ID:
            return int(self._dismiss_push_trouble(True))
        # A Clear on the printer that shows the notice (the bell's Clear reaches it) takes it too. A Clear anywhere
        # else was not about it: he was not looking at it there.
        dismissed = int(carries_notice and only_id is None and scope != "resolved" and self._dismiss_push_trouble(True))
        if only_id is not None and only_id.startswith(NOTICE_CARD_PREFIXES):
            # A wave 3 card (AMS damp, reel runs out): not a stored alert, so nothing in the list is touched.
            hook = self.notice_clear
            return 1 if hook is not None and hook(printer_id, only_id) else 0
        with self._lock:
            doc = self._load()
            al = doc.setdefault("alerts", {}).setdefault(printer_id, {"items": [], "suppressed": []})
            # The SAME canonical identity the merge uses, or the suppression written here would be spelled
            # differently from the one the next read looks up, and the alert would come straight back.
            current_job = alert_state.canonical_job(alert_state.job_fingerprint(job), alert_state.known_jobs(al))
            history = al.setdefault("history", [])
            # A row is a resolved NOTE once the lifecycle has stamped `resolved_at` on it
            # (`alert_state.advance`); until then it is a condition the printer is still reporting.
            def wanted(row: dict[str, Any]) -> bool:
                if only_id is not None and str(row.get("id")) != only_id:
                    return False       # one card's Dismiss: that alert and nothing else
                return scope == "all" or bool(row.get("resolved_at")) == (scope == "resolved")
            if only_id is not None:
                live = [a for a in (live or []) if str(a.get("id")) == only_id]
            going = [r for r in al["items"] if wanted(r)]
            staying = [r for r in al["items"] if not wanted(r)]
            if scope != "resolved":
                # WHAT HE CLEARED BEFORE STAYS CLEARED. This used to REPLACE the set on every Clear but a one-card
                # Dismiss, on the theory that the live read re-creates the key of anything still reported. It does not
                # always: `live` is the driver's RAW read, and its job can differ from the one `merge_alerts` keys on
                # (a Klipper in `error` reports no `started_at`; the manager adds it from the recording), so the
                # re-created key never matches and the next read prunes it. A Needs-you Clear on a faulted printer
                # followed by the bell's Clear all brought the fault straight back. Kept suppressions cost nothing:
                # the merge drops each one the moment the printer stops reporting it (`suppression_still_true`).
                al["suppressed"] = sorted(
                    {alert_state.row_key(str(a["id"]), current_job) for a in (live or [])
                     if not str(a["id"]).startswith(TRANSIENT_ALERT_PREFIXES)}
                    | {alert_state.row_key(str(a["id"]), a.get("job")) for a in going}
                    | set(al.get("suppressed") or []))
            for row in going:
                row["live"] = False
                row.setdefault("resolution", "cleared_by_hand")
                row.setdefault("resolved_at", now_iso())
                # WHY HE MOVED IT, kept apart from `resolution` (which says why it ENDED and is worth
                # keeping). A client that draws `alert_history` needs to tell "aged out of the list"
                # from "he pressed Clear", or a note he just dismissed reappears under "Earlier".
                row["dismissed"] = True
                history.append(row)
            # **"EARLIER" IS CLEARED TOO.** Clear used to touch `items` only, so a note that had aged into
            # `history` could never be dismissed: the bell still drew it under "EARLIER" and the Clear button was
            # disabled because the live list was empty. Nothing is deleted -- history rows are marked
            # `dismissed`, which is the flag the app already hides -- and a `live`-only clear (the Needs-you
            # card) still leaves history alone, since it is about a problem, not the record.
            hidden = 0
            if scope != "live" and only_id is None:
                for row in history:
                    if isinstance(row, dict) and not row.get("dismissed"):
                        row["dismissed"] = True
                        hidden += 1
            if len(history) > alert_state.MAX_ALERT_HISTORY:
                del history[:-alert_state.MAX_ALERT_HISTORY]
            al["items"] = staying
            self._save(doc)
            return len(going) + hidden + dismissed

    def restore_alert(self, printer_id: str, alert_id: str) -> bool:
        """UNDO ON "IT'S FINE" / DISMISS (redesign, section 3: "The bell row for it keeps Undo and Look again").

        Lifts this alert's suppression so the next read shows it again IF THE PRINTER IS STILL REPORTING IT. Nothing is
        invented: a condition that has gone stays gone. The cleared row stays in history as the record of the clear.
        -> True when a suppression was lifted."""
        if alert_id == PUSH_TROUBLE_ID:
            return self._dismiss_push_trouble(False)
        with self._lock:
            doc = self._load()
            al = (doc.get("alerts") or {}).get(printer_id)
            if not al:
                return False
            before = list(al.get("suppressed") or [])
            keep = [k for k in before if not k.startswith(alert_state.row_key(alert_id, ""))]
            if len(keep) == len(before):
                return False
            al["suppressed"] = keep
            self._save(doc)
            return True

    # ---- notification prefs -------------------------------------------------------------------------
    def prefs(self) -> dict[str, Any]:
        stored = self._load().get("notification_prefs") or {}
        events = {k: True for k in PREF_EVENTS}
        events.update({k: v for k, v in (stored.get("events") or {}).items() if k in PREF_EVENTS})
        return {"events": events, "ai_check_interval_s": dict(stored.get("ai_check_interval_s") or {})}

    def set_prefs(self, body: Any) -> dict[str, Any]:
        clean = validate_prefs(body)
        with self._lock:
            doc = self._load()
            now = self.prefs()
            # Merge per printer id over what is stored (as events always were): a whole-copy PUT from a phone
            # that does not know a printer must not delete that printer's saved value.
            doc["notification_prefs"] = {"events": {**now["events"], **clean["events"]},
                                         "ai_check_interval_s": {**now["ai_check_interval_s"],
                                                                 **clean["ai_check_interval_s"]}}
            self._save(doc)
        return self.prefs()

    def set_ai_check(self, printer_id: str, seconds: Any) -> dict[str, Any]:
        """Set ONE printer's AI-check value, leaving every other printer and every event switch alone.
        Validated exactly as the whole-copy PUT validates it (0 = off, else 10..86400)."""
        validate_prefs({"ai_check_interval_s": {printer_id: seconds}})
        return self.set_prefs({"ai_check_interval_s": {printer_id: seconds}})

    def ai_check_on(self, printer_id: str) -> bool:
        """Is the AI failure check on for this printer? Only a stored 0 means off; no stored value means ON.

        DESIGN (decided): the setting is Off/On. "How often" is deliberately NOT honoured: the check is cheap and
        runs about every 5 s whatever the value, so 60/300/900/3600 from an existing phone all mean On. Read live
        (cached on the file's mtime and size, so a per-frame call costs one stat), so a change applies without a
        restart."""
        try:
            st = self.path.stat()
            key = (st.st_mtime_ns, st.st_size)
        except OSError:
            key = None
        cached = getattr(self, "_ai_cache", None)
        if cached is None or cached[0] != key:
            cached = (key, dict(self.prefs()["ai_check_interval_s"]))
            self._ai_cache = cached
        return cached[1].get(printer_id) != 0

    def push_allowed(self, event: str) -> bool:
        """Should a push carrying this `event` be sent? Unknown event names are allowed (fail towards telling him)."""
        key = EVENT_TO_PREF.get(event)
        return True if key is None else bool(self.prefs()["events"].get(key, True))

    # ---- devices ------------------------------------------------------------------------------------
    def register_device(self, token: str, bundle_id: str, apns_environment: str | None = None) -> int:
        """Store an APNs device token (once per token); returns how many devices are registered.

        `apns_environment` is "production" or "sandbox": which Apple host this token is valid on (see
        `PushSender.host_for`). Omitted means the phone did not say, and nothing is recorded -- the sender then
        uses its default rather than the hub inventing a claim.

        A token the hub has not held before CLEARS the "notifications are not reaching you" notice
        (`push_trouble`), because it is a fresh chance. Re-registering the SAME token does not: the app does that
        on every launch, and opening the app to read the notice must not make the notice disappear."""
        with self._lock:
            doc = self._load()
            is_new = not any(d.get("device_token") == token for d in doc.get("devices", []))
            devs = [d for d in doc.get("devices", []) if d.get("device_token") != token]
            row = {"device_token": token, "bundle_id": bundle_id, "registered_at": now_iso()}
            if apns_environment:
                row["apns_environment"] = apns_environment
            devs.append(row)
            doc["devices"] = devs
            if is_new:
                doc.pop("push_outcome", None)
            self._save(doc)
            return len(devs)

    def forget_device(self, token: str) -> bool:
        """Drop a device token. True if one went.

        This exists for APNs answering **410**, which means the phone is no longer registered with Apple -- it was
        wiped, or the app was deleted. Without this the hub pushes to a token that can never work again, for as
        long as the hub lives. See `push.PushSender._post`."""
        with self._lock:
            doc = self._load()
            devs = [d for d in doc.get("devices", []) if d.get("device_token") != token]
            if len(devs) == len(doc.get("devices", [])):
                return False
            doc["devices"] = devs
            self._save(doc)
            return True

    def devices(self) -> list[dict[str, Any]]:
        return list(self._load().get("devices", []))

    # ---- Live Activity push tokens ------------------------------------------------------------------
    #
    # A DIFFERENT TOKEN FROM THE DEVICE TOKEN, and not interchangeable. A device token addresses the
    # app; an activity token addresses ONE running Live Activity, is minted by ActivityKit when the
    # activity starts, dies when it ends, and only works against the `.push-type.liveactivity` topic.
    # Sending an activity update to a device token is answered `TopicDisallowed`.

    # THE RESERVED ID A FLEET ACTIVITY'S TOKEN IS FILED UNDER.
    #
    # The app runs ONE Live Activity carrying every running print (`PrintActivityShape.current` is `.fleet`),
    # because iOS only draws the Dynamic Island's compact presentation when a single activity is active --
    # with one per print the user's three prints could never produce it. That activity is about every printer
    # and so about no single one, but this registry is keyed on a printer and the route refuses an unknown
    # id. Hence a reserved key rather than a new table: everything that already works --
    # replace-on-reregister, `drop_activity` when the activity ends, the 410 handling -- keeps working
    # unchanged.
    #
    # THE STRING IS SHARED WITH THE APP: `PrintActivityShape.fleetActivityId` in
    # `PrinterPilot/Shared/PrintActivityAttributes.swift`, and a Swift test reads THIS file to check
    # they agree. Get it wrong and the handover 404s, the hub has nothing to push to, and the tile
    # silently stops updating whenever the app is not running.
    FLEET_ACTIVITY_ID = "__fleet__"

    def register_activity(self, printer_id: str, token: str, *, activity_id: str | None = None,
                          now: float | None = None) -> int:
        """Store the push token for the Live Activity watching this printer's current print.

        Keyed on the PRINTER, because there is one activity per print and a new print replaces the
        old one's token. Replacing rather than accumulating is what stops a day of finished prints
        leaving a day of dead tokens behind.

        `started_ts` IS WHEN THIS TOKEN WAS FIRST SEEN, AND A RE-POST KEEPS IT. iOS ends every Live Activity
        eight hours after it started, and the hub retires the card itself just before that
        (`PrintNotices._retire_expiring_cards`), so it needs the activity's age. The app re-posts the SAME
        token on every relaunch (it reattaches to the running activity), and overwriting the time on each
        re-post would make an activity look young for ever.

        THE CLOCK IS THE CARD'S, NOT THE TOKEN'S (review nit on #606). iOS may REISSUE an activity's token
        mid-activity. The app now sends ActivityKit's own `activity_id` with the token, so a new token for
        the SAME activity keeps the card's start time; without it the card would look hours younger than it
        is and iOS would end it before the hub retired it. A new token with a different (or no) activity id
        is a new card and gets a new clock.

        A FLEET CARD THE HUB ITSELF STARTED (push-to-start) is dated from when the hub sent the start,
        not from when the phone got round to posting its token: the older of the two is the safe
        side, because retiring a card a little early costs a flicker and retiring it late costs the
        frozen card #606 was about. Registering a fleet token also ends the "start pending" window.
        """
        import time as _time
        stamp = float(now) if now is not None else _time.time()
        with self._lock:
            doc = self._load()
            old = doc.get("activities", [])

            def _same_card(a: dict[str, Any]) -> bool:
                if a.get("printer_id") != printer_id:
                    return False
                if a.get("token") == token:
                    return True
                return bool(activity_id) and a.get("activity_id") == activity_id

            started = next((a.get("started_ts") for a in old
                            if _same_card(a) and isinstance(a.get("started_ts"), (int, float))), None)
            if started is None and printer_id == self.FLEET_ACTIVITY_ID:
                pending = doc.get("activity_start_pending")
                sent = (pending or {}).get("sent_ts") if isinstance(pending, dict) else None
                if isinstance(sent, (int, float)) and 0 <= stamp - float(sent) < 8 * 3600:
                    started = min(float(sent), stamp)
            if printer_id == self.FLEET_ACTIVITY_ID:
                doc.pop("activity_start_pending", None)
            acts = [a for a in old if a.get("printer_id") != printer_id and a.get("token") != token]
            rec: dict[str, Any] = {"printer_id": printer_id, "token": token, "registered_at": now_iso(),
                                   "started_ts": float(started) if started is not None else stamp}
            if activity_id:
                rec["activity_id"] = activity_id
            acts.append(rec)
            doc["activities"] = acts
            self._save(doc)
            return len(acts)

    # ---- Live Activity PUSH-TO-START tokens ------------------------------------------
    #
    # A THIRD KIND OF TOKEN. ActivityKit's `pushToStartTokenUpdates` (iOS 17.2+) gives the app a token
    # that lets the hub START a lock-screen card with the app closed. It belongs to the app install, not
    # to any card, so it is kept per phone (`device`, the app's own install id when it sends one) and
    # replaced when the phone reissues it. A handful at most: one per phone signed in to this hub.
    START_TOKENS_KEPT = 4

    def register_start_token(self, token: str, *, device: str | None = None,
                             apns_environment: str | None = None, reports_channel_cards: bool = False) -> int:
        """`reports_channel_cards`: this app version tells the hub when a card is listening on a channel, so a card
        that never reports in may be restarted (`PrintNotices` `CHANNEL_CARD_CONFIRM_S`). An older app cannot, and
        is never restarted on silence: that would flicker its card every cycle."""
        with self._lock:
            doc = self._load()
            old = [t for t in doc.get("activity_start_tokens", []) if isinstance(t, dict)]
            keep = [t for t in old if t.get("token") != token and not (device and t.get("device") == device)]
            rec: dict[str, Any] = {"token": token, "registered_at": now_iso()}
            if reports_channel_cards:
                rec["reports_channel_cards"] = True
            if device:
                rec["device"] = device
            if apns_environment in ("production", "sandbox"):
                rec["apns_environment"] = apns_environment
            keep.append(rec)
            doc["activity_start_tokens"] = keep[-self.START_TOKENS_KEPT:]
            self._save(doc)
            return len(doc["activity_start_tokens"])

    def start_tokens(self) -> list[dict[str, Any]]:
        return [dict(t) for t in self._load().get("activity_start_tokens", [])
                if isinstance(t, dict) and t.get("token")]

    def drop_start_token(self, token: str) -> bool:
        """Apple said this start token is dead (410). The phone posts a fresh one when iOS issues it."""
        with self._lock:
            doc = self._load()
            old = doc.get("activity_start_tokens", [])
            keep = [t for t in old if not (isinstance(t, dict) and t.get("token") == token)]
            if len(keep) == len(old):
                return False
            doc["activity_start_tokens"] = keep
            self._save(doc)
            return True

    def mark_start_sent(self, *, now: float | None = None) -> None:
        """The hub has asked the phone to start a fleet card and is waiting for its token. Saved, so a
        hub restart inside the window cannot send a second start (two cards for one fleet)."""
        import time as _time
        with self._lock:
            doc = self._load()
            doc["activity_start_pending"] = {"sent_ts": float(now) if now is not None else _time.time()}
            self._save(doc)

    def start_pending_since(self) -> float | None:
        p = self._load().get("activity_start_pending")
        ts = p.get("sent_ts") if isinstance(p, dict) else None
        return float(ts) if isinstance(ts, (int, float)) else None

    def clear_start_pending(self) -> None:
        with self._lock:
            doc = self._load()
            if doc.pop("activity_start_pending", None) is not None:
                self._save(doc)

    def activities_older_than(self, age_s: float, *, now: float | None = None) -> list[dict[str, Any]]:
        """Activity records whose token was first seen at least `age_s` ago. A record with no `started_ts`
        (registered before this change) has an unknown age and is NOT returned: retiring a card on a guess
        would take a live, updatable card off the lock screen."""
        import time as _time
        stamp = float(now) if now is not None else _time.time()
        return [a for a in self.activities()
                if isinstance(a.get("started_ts"), (int, float)) and stamp - float(a["started_ts"]) >= age_s]

    def activities(self) -> list[dict[str, Any]]:
        return list(self._load().get("activities", []))

    # ---- Live Activity BROADCAST CHANNELS -------------------------------------------------
    #
    # A card started with a channel listens on it, so the hub can update and end it with no token from the app
    # (`push.CHANNEL_MANAGE_HOSTS` has the why). Per APNs environment, because a channel is valid in only one.
    #
    # `la_channels[env]`: `current` {id, created_ts} is the channel the next card listens on; `retired` lists old
    # ones until they are deleted at Apple; `failed` {ts, reason} says creating one was refused, so the hub does not
    # ask again for a while and keeps using per-card tokens. `la_channel_card[env]`: the ONE card the hub believes
    # is listening: {channel, started_ts, by ("hub"/"app"), confirmed, recovered}. `started_ts` is the hub's own
    # clock for a card it started, so iOS's eight-hour limit is never mis-dated again (the frozen card was dated
    # from when its token arrived, not when it began).
    CHANNELS_RETIRED_KEPT = 20

    def _channels(self, doc: dict[str, Any], env: str) -> dict[str, Any]:
        all_ = doc.setdefault("la_channels", {})
        if not isinstance(all_, dict):
            all_ = doc["la_channels"] = {}
        rec = all_.setdefault(env, {})
        if not isinstance(rec, dict):
            rec = all_[env] = {}
        return rec

    def channel_current(self, env: str) -> str | None:
        rec = (self._load().get("la_channels") or {}).get(env) or {}
        cur = rec.get("current") if isinstance(rec, dict) else None
        return str(cur["id"]) if isinstance(cur, dict) and cur.get("id") else None

    def set_channel_current(self, env: str, channel_id: str, *, now: float | None = None) -> None:
        """A new channel becomes current; the old current one is retired (kept for deletion)."""
        import time as _time
        stamp = float(now) if now is not None else _time.time()
        with self._lock:
            doc = self._load()
            rec = self._channels(doc, env)
            old = rec.get("current")
            retired = [r for r in rec.get("retired", []) if isinstance(r, dict)]
            if isinstance(old, dict) and old.get("id") and old.get("id") != channel_id:
                retired.append({"id": old["id"], "retired_ts": stamp})
            rec["retired"] = retired[-self.CHANNELS_RETIRED_KEPT:]
            rec["current"] = {"id": channel_id, "created_ts": stamp}
            rec.pop("failed", None)
            self._save(doc)

    def retire_channel(self, env: str, channel_id: str, *, now: float | None = None) -> None:
        """This channel is finished with (its card ended, or Apple says it is gone). Kept until deleted at Apple."""
        import time as _time
        stamp = float(now) if now is not None else _time.time()
        with self._lock:
            doc = self._load()
            rec = self._channels(doc, env)
            cur = rec.get("current")
            if isinstance(cur, dict) and cur.get("id") == channel_id:
                rec.pop("current", None)
            retired = [r for r in rec.get("retired", []) if isinstance(r, dict) and r.get("id") != channel_id]
            retired.append({"id": channel_id, "retired_ts": stamp})
            rec["retired"] = retired[-self.CHANNELS_RETIRED_KEPT:]
            self._save(doc)

    def channels_to_delete(self, older_than_s: float, *, now: float | None = None) -> list[tuple[str, str]]:
        import time as _time
        stamp = float(now) if now is not None else _time.time()
        out: list[tuple[str, str]] = []
        for env, rec in (self._load().get("la_channels") or {}).items():
            for r in (rec or {}).get("retired", []) if isinstance(rec, dict) else []:
                if isinstance(r, dict) and r.get("id") and stamp - float(r.get("retired_ts") or 0) >= older_than_s:
                    out.append((str(env), str(r["id"])))
        return out

    def forget_channel(self, env: str, channel_id: str) -> None:
        with self._lock:
            doc = self._load()
            rec = self._channels(doc, env)
            rec["retired"] = [r for r in rec.get("retired", []) if isinstance(r, dict) and r.get("id") != channel_id]
            self._save(doc)

    def channel_failed(self, env: str) -> dict[str, Any] | None:
        rec = (self._load().get("la_channels") or {}).get(env) or {}
        f = rec.get("failed") if isinstance(rec, dict) else None
        return dict(f) if isinstance(f, dict) else None

    def mark_channel_failed(self, env: str, reason: str, *, now: float | None = None) -> None:
        import time as _time
        with self._lock:
            doc = self._load()
            self._channels(doc, env)["failed"] = {"ts": float(now) if now is not None else _time.time(),
                                                  "reason": str(reason)[:300]}
            self._save(doc)

    def channel_card(self, env: str) -> dict[str, Any] | None:
        c = (self._load().get("la_channel_card") or {}).get(env)
        return dict(c) if isinstance(c, dict) and c.get("channel") else None

    def channel_cards(self) -> dict[str, dict[str, Any]]:
        return {str(e): dict(c) for e, c in (self._load().get("la_channel_card") or {}).items()
                if isinstance(c, dict) and c.get("channel")}

    def set_channel_card(self, env: str, channel_id: str, *, started_ts: float, by: str,
                         confirmed: bool = False, recovered: bool = False) -> None:
        with self._lock:
            doc = self._load()
            cards = doc.setdefault("la_channel_card", {})
            if not isinstance(cards, dict):
                cards = doc["la_channel_card"] = {}
            cards[env] = {"channel": channel_id, "started_ts": float(started_ts), "by": by,
                          "confirmed": bool(confirmed), "recovered": bool(recovered)}
            self._save(doc)

    def clear_channel_card(self, env: str) -> None:
        with self._lock:
            doc = self._load()
            cards = doc.get("la_channel_card")
            if isinstance(cards, dict) and cards.pop(env, None) is not None:
                self._save(doc)

    def report_channel_card(self, env: str, channel_id: str, *, started_ts: float | None = None,
                            now: float | None = None) -> bool:
        """THE APP SAYS A CARD IS LISTENING ON `channel_id` (it adopted the hub's card, or started its own).

        Confirms the hub's card. For a card the app started itself the OLDER start time is kept, so the hub retires
        it before iOS's limit (retiring a little early costs a flicker; late costs a frozen card). A report for a
        channel that is not current is refused (False): that card is from an old cycle the hub has already ended."""
        import time as _time
        stamp = float(now) if now is not None else _time.time()
        with self._lock:
            doc = self._load()
            cur = (self._channels(doc, env).get("current") or {})
            if not isinstance(cur, dict) or cur.get("id") != channel_id:
                return False
            cards = doc.setdefault("la_channel_card", {})
            if not isinstance(cards, dict):
                cards = doc["la_channel_card"] = {}
            card = cards.get(env)
            began = min(float(started_ts), stamp) if isinstance(started_ts, (int, float)) else stamp
            if isinstance(card, dict) and card.get("channel") == channel_id:
                card["confirmed"] = True
                card["started_ts"] = min(float(card.get("started_ts") or began), began)
            else:
                cards[env] = {"channel": channel_id, "started_ts": began, "by": "app",
                              "confirmed": True, "recovered": False}
            self._save(doc)
            return True

    def activity_environment(self, token: str) -> str | None:
        """The APNs environment this Live Activity token has been PROVEN to work in, or None if not yet known.
        Learned by `PushSender.send_live_activity`; see `set_activity_environment`."""
        for a in self.activities():
            if a.get("token") == token and a.get("apns_environment") in ("production", "sandbox"):
                return str(a["apns_environment"])
        return None

    def set_activity_environment(self, token: str, env: str) -> bool:
        """Record which APNs environment a Live Activity token belongs to, once Apple has ACCEPTED a push to it there.

        The phone states its environment for its DEVICE token (`register_device`) but not for an activity token,
        and an activity token is valid in exactly one environment. Without this every tile push from a Debug
        (sandbox) install went to production and was refused `BadDeviceToken`: 20 in a row, including the one that
        should have taken a cancelled A1 print off the lock screen."""
        if env not in ("production", "sandbox"):
            return False
        with self._lock:
            doc = self._load()
            hit = False
            for a in doc.get("activities", []):
                if a.get("token") == token:
                    a["apns_environment"] = env
                    hit = True
            if hit:
                self._save(doc)
            return hit

    def activity_tokens(self, printer_id: str) -> list[str]:
        return [str(a["token"]) for a in self.activities()
                if a.get("printer_id") == printer_id and a.get("token")]

    def drop_activity(self, token: str) -> bool:
        """Forget an activity token. Normal and expected: an activity's token dies with the print."""
        with self._lock:
            doc = self._load()
            acts = doc.get("activities", [])
            keep = [a for a in acts if a.get("token") != token]
            if len(keep) == len(acts):
                return False
            doc["activities"] = keep
            self._save(doc)
            return True

    # ---- pushes that did not get sent ---------------------------------------------------------------
    #
    # NEVER LOSE AN ALERT SILENTLY. A send that failed is not a delivery, and "it was lost in the
    # network" is not an answer. Every failure is logged at ERROR and recorded here, where `/health`
    # reports it, so a hub whose pushes have stopped working says so instead of going quiet.

    def record_push_failure(self, kind: str, detail: str, event: str = "") -> None:
        with self._lock:
            doc = self._load()
            fails = doc.get("push_failures", [])
            fails.append({"at": now_iso(), "kind": kind, "detail": detail[:300], "event": event})
            doc["push_failures"] = fails[-MAX_PUSH_FAILURES:]
            self._save(doc)

    # ---- is the customer being told? --------------------------------------------------------------
    #
    # THE DEFECT THIS ANSWERS: a hub whose pushes all failed for days said so in a log nobody reads, and nowhere
    # else. `push_failures` and `/health` were right and unread. This is the one-bit summary that is shown to
    # him: did the LAST print notification reach anybody? It is deliberately about the outcome, not the devices:
    # one dead token beside one live phone is housekeeping, not an alert.

    def record_push_outcome(self, ok: bool, detail: str = "", event: str = "") -> None:
        """The last ordinary (non Live Activity) notification either reached a phone or reached nobody."""
        with self._lock:
            doc = self._load()
            if ok:
                if "push_outcome" not in doc:
                    return
                doc.pop("push_outcome")
            else:
                prev = doc.get("push_outcome")
                new = {"at": now_iso(), "detail": detail[:200], "event": event}
                if prev and not prev.get("dismissed") and _is_network(detail) and not _is_network(prev.get("detail")):
                    return           # or reaching Apple again would take down a fault it says nothing about
                if prev and prev.get("dismissed"):
                    if _push_failure_key(prev) == _push_failure_key(new):
                        return       # he dismissed this one; only something else failing brings the notice back
                elif prev and prev.get("detail") == detail[:200]:
                    return           # same trouble again: keep the ORIGINAL time, so the notice text is stable
                doc["push_outcome"] = new
            self._save(doc)

    def has_network_push_trouble(self) -> bool:
        """Is the standing failure one that reaching Apple again would end? (Dismissed or not.)"""
        row = self._load().get("push_outcome")
        return isinstance(row, dict) and _is_network(row.get("detail"))

    def clear_network_push_trouble(self) -> None:
        """Apple can be reached again. Only a failure to connect is ended by that."""
        self._clear_push_trouble_if(_is_network)

    def _clear_push_trouble_if(self, ends: Callable[[Any], bool]) -> None:
        with self._lock:
            doc = self._load()
            row = doc.get("push_outcome")
            if isinstance(row, dict) and ends(row.get("detail")):
                doc.pop("push_outcome")
                self._save(doc)

    def _dismiss_push_trouble(self, dismissed: bool) -> bool:
        """Hide or show the standing notice. True when that changed anything."""
        with self._lock:
            doc = self._load()
            row = doc.get("push_outcome")
            if not isinstance(row, dict) or bool(row.get("dismissed")) == dismissed:
                return False
            row["dismissed"] = dismissed
            self._save(doc)
            return True

    def push_trouble(self) -> dict[str, Any] | None:
        """The notice to show him, as a printer alert, or None while notifications are working.

        Plain words, no jargon and no promise: it says what failed and the one thing he can do."""
        row = self._load().get("push_outcome")
        if not isinstance(row, dict) or row.get("dismissed"):
            return None
        detail = str(row.get("detail") or "")
        if _is_network(detail):
            return {"id": PUSH_TROUBLE_ID, "at": row.get("at") or now_iso(), "level": "warn",
                    "text": ("Print notifications are not reaching your phone: your Mac could not reach Apple. Check the "
                             "Mac's internet connection. This goes away by itself once Apple can be reached again.")}
        if detail.startswith(SEND_DID_NOT_FINISH):
            return {"id": PUSH_TROUBLE_ID, "at": row.get("at") or now_iso(), "level": "warn",
                    "text": ("Print notifications are not reaching your phone: your Mac's message to Apple did not go "
                             "through. This goes away when the next one gets through.")}
        if detail.startswith("No phone has registered") or "nowhere to send" in detail:
            why = "no phone is registered with your Mac for notifications"
        elif "BadDeviceToken" in detail or "Unregistered" in detail or "TopicDisallowed" in detail:
            why = "Apple refused the phone's registration (" + detail + ")"
        else:
            why = detail or "the last one failed"
        why = why.rstrip(". ")       # a detail that is already a sentence must not end in ".." on his screen
        return {"id": PUSH_TROUBLE_ID, "at": row.get("at") or now_iso(), "level": "warn",
                "text": ("Print notifications are not reaching your phone: " + why + ". Open PrinterPilot on the "
                         "phone so it registers again; if this stays, update the app.")}

    def push_failures(self) -> list[dict[str, Any]]:
        return list(self._load().get("push_failures", []))

    def clear_push_failures(self) -> int:
        with self._lock:
            doc = self._load()
            n = len(doc.get("push_failures", []))
            doc["push_failures"] = []
            self._save(doc)
            return n
