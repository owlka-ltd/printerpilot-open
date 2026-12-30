"""``hand_to_owlka``: system work an app's chat must not do goes to Owlka, as a visible Owlka tab.

An app's chat does the app's own job. Code, builds,
TestFlight, deploys and changes to the Mac are SYSTEM work: the chat calls ``hand_to_owlka``, which posts the request to Owlka's local
card server (``POST /task``). Owlka opens a new tab the user can open, watch and steer, gives it the request, and that tab works the
normal Owlka way (branch, independent review, merge, deploy; the release is an Owlka card to the user). No card is raised here: code
work from Alex or Robin starts with none.

THE WAY BACK. The tab writes a report file where Owlka's brief tells it to, and Owlka keeps it. The app's existing Owlka watch
(``TabService._owlka_round_blocking``, every 15 s) reads ``GET /task/<id>`` and says each report in the conversation that
asked, once. Owlka holds no app credential, and a report made while the app is closed is said when it comes back.

FILES (the conversation's gate folder, beside ``owlka_cards``'s):
  tasks/<task_id>.json         a task Owlka took: the request, who asked, and what has been said about it;
  tasks/outbox/<id>.json       a hand-off Owlka could not be reached for, posted again every round until it takes it.

THREAT MODEL: accidents. A hand-off is never lost silently (the outbox, and a plain "not passed on yet"), never opens two tabs
(the request id rides every retry, and Owlka dedupes on it), and every state it can end in is said in the chat once.
"""
from __future__ import annotations

import json
import logging
import os
import time
from pathlib import Path
from typing import Any

from .owlka_cards import Actions, Owlka, _read, _write

log = logging.getLogger("claude_tab.owlka_tasks")

TASKS = "tasks"
FINAL = ("done", "failed")


class OwlkaPaused(Exception):
    """Owlka's kill switch is on: it will not start work now."""


def post_task(owlka: Owlka, body: dict[str, Any]) -> dict[str, Any]:
    """-> Owlka's answer (`task_id`, `created`). Raises OwlkaPaused, or OSError when it cannot be reached / did not take it."""
    try:
        code, v = owlka._call("POST", "/task", body)                     # noqa: SLF001 - the same client, one more route
    except (OSError, ValueError) as e:
        raise OSError(f"could not reach Owlka ({type(e).__name__})") from e
    if code == 503 and v.get("paused"):
        raise OwlkaPaused(str(v.get("error") or "Owlka is paused"))
    if code not in (200, 202) or v.get("ok") is not True or not str(v.get("task_id") or "").startswith("task-"):
        raise OSError(f"Owlka did not take the task ({code}: {v.get('error') or ''})")
    return v


def get_task(owlka: Owlka, task_id: str) -> dict[str, Any] | None:
    """-> the task with its reports; None when Owlka says it has no such task. Raises OSError when it cannot be reached."""
    try:
        code, v = owlka._call("GET", "/task/" + task_id)                 # noqa: SLF001
    except (OSError, ValueError) as e:
        raise OSError(f"could not reach Owlka ({type(e).__name__})") from e
    if code == 404:
        return None
    if code != 200 or not isinstance(v.get("task"), dict):
        raise OSError(f"Owlka answered {code}")
    return v["task"]


def _safe(task_id: str) -> bool:
    return task_id.startswith("task-") and len(task_id) <= 45 and all(c.isalnum() or c == "-" for c in task_id)


def new_request_id() -> str:
    return f"h-{int(time.time())}-{os.urandom(6).hex()}"


def task_body(request: str, attachments: list[str], *, app: str, thread_id: str, asker: str, cwd: str | None,
              label: str = "", request_id: str | None = None) -> dict[str, Any]:
    return {"prompt": request.strip(), "cwd": cwd or "", "label": label.strip()[:40], "attachments": list(attachments),
            "origin": {"app": app, "thread_id": thread_id, "asker": asker, "request_id": request_id or new_request_id()}}


def record_task(d: Path, task_id: str, body: dict[str, Any]) -> None:
    if not _safe(task_id):
        return
    p = Path(d) / TASKS / f"{task_id}.json"
    if _read(p) is not None:
        return                                          # the same hand-off, retried: Owlka gave back the same task
    o = body.get("origin") or {}
    _write(p, {"task_id": task_id, "request": str(body.get("prompt") or "")[:300], "asker": o.get("asker"),
               "request_id": o.get("request_id"), "created": time.time(), "said": [], "done": False,
               "body": body})                     # kept so Send again re-posts the SAME request (Owlka dedupes on its id)


def hand_to_owlka(d: Path, body: dict[str, Any], owlka: Owlka) -> tuple[str, str]:
    """Post one hand-off. -> ("sent", task id) | ("outbox", outbox id) | ("paused", "")."""
    try:
        v = post_task(owlka, body)
    except OwlkaPaused:
        return "paused", ""
    except OSError as e:
        log.info("a hand-off to Owlka is waiting to be sent (%s)", e)
        oid = str((body.get("origin") or {}).get("request_id") or new_request_id())
        _write(Path(d) / TASKS / "outbox" / f"{oid}.json",
               {"id": oid, "body": body, "created": time.time(), "request": str(body.get("prompt") or "")[:300]})
        return "outbox", oid
    record_task(d, str(v["task_id"]), body)
    return "sent", str(v["task_id"])


def outbox(d: Path) -> list[dict[str, Any]]:
    folder = Path(d) / TASKS / "outbox"
    rows = [r for r in (_read(p) for p in sorted(folder.glob("*.json"))) if r] if folder.is_dir() else []
    return sorted(rows, key=lambda r: float(r.get("created") or 0))


def tasks(d: Path) -> list[dict[str, Any]]:
    folder = Path(d) / TASKS
    rows = [r for r in (_read(p) for p in sorted(folder.glob("task-*.json"))) if r] if folder.is_dir() else []
    return sorted(rows, key=lambda r: float(r.get("created") or 0))


def waiting(d: Path) -> list[dict[str, Any]]:
    """For the chat's one status line: every hand-off not yet passed to Owlka. A task Owlka has is not "waiting": it is
    working, in a tab the user can see, and the chat is silent until its outcome."""
    return [{"id": str(r.get("id") or ""), "title": f"Passing to Owlka: {r.get('request') or ''}"[:200],
             "delivered": False, "kind": "task"} for r in outbox(d)]


# ---------------------------------------------------------------------------------------------------- the job card
#: The five stages the chat's job card shows (redesign), in order. A card only says
#: what is TRUE: "sent" when posted (or waiting in the outbox to be posted), "picked_up" when Owlka has a tab for it,
#: "working" once that tab has reported, "waiting_for_you" while an Owlka card from this conversation waits for the
#: user when the tab reported done. "failed" ends it early and is said as such.
STAGES = ("sent", "picked_up", "working", "waiting_for_you", "done")
#: Stuck at Sent this long and the card says so and offers Send again (which re-posts the SAME request; Owlka dedupes).
STALL_S = 30 * 60
#: A finished job's card goes from the chat after this long: the outcome was said in the conversation (the transcript keeps it),
#: and a card that never leaves fills the screen. Unfinished, failed and unreachable ones never age out.
DONE_CARD_S = 24 * 3600


def _note_stage(rec: dict[str, Any], stage: str, now: float) -> bool:
    """Record the first time a task reached `stage`. -> True when that is new."""
    at = rec.setdefault("stage_at", {})
    if stage in at:
        return False
    at[stage] = now
    return True


def _ago(secs: float) -> str:
    h = int(secs // 3600)
    return f"{h // 24} days" if h >= 48 else f"{h} hours" if h >= 2 else "a while"


def _line(stage: str, stalled: bool, failed: str | None, *, age: float = 0.0, gone: bool = False) -> str:
    if failed:
        return f"It did not go through: {failed}"
    if gone:
        return ("Owlka no longer has this task, so nothing more will come back here about it. "
                "Send it again if you still want it done.")
    if stalled and age >= 24 * 3600:
        return (f"Sent {_ago(age)} ago and Owlka never picked it up. "
                "Send it again to ask once more, or ignore it if it no longer matters.")
    if stalled:
        return "Nothing has picked this up yet. Send it again to ask Owlka once more."
    return {"sent": "Passed to Owlka. Waiting for a tab to pick it up.",
            "picked_up": "An Owlka tab has it and is starting.",
            "working": "Owlka is working on it.",
            "waiting_for_you": "Owlka is waiting for your OK. Open it in Owlka to answer.",
            "done": "Done."}[stage]


def job_cards(d: Path | None, *, cards_waiting: bool = False, now: float | None = None) -> list[dict[str, Any]]:
    """Every hand-off from this conversation as a job card (title, stage, when each stage was reached, one line).
    Reads only the conversation's own files. Never raises for one bad file."""
    if d is None:
        return []
    now = time.time() if now is None else now
    out: list[dict[str, Any]] = []
    for row in outbox(d):
        created = float(row.get("created") or now)
        stalled = now - created > STALL_S
        out.append({"id": str(row.get("id") or ""), "title": _short(row.get("request"), 200), "stage": "sent",
                    "stage_at": {"sent": created}, "stalled": stalled, "failed": None,
                    "line": _line("sent", stalled, None), "resend": stalled, "task_id": None})
    live = [r for r in tasks(d)]
    newest_open = next((r for r in reversed(live) if not r.get("done")), None)
    for rec in live:
        at = dict(rec.get("stage_at") or {})
        at.setdefault("sent", float(rec.get("created") or now))
        stage = next((s for s in reversed(STAGES) if s in at), "sent")
        failed = rec.get("failed")
        gone = bool(rec.get("gone"))
        if rec.get("done") and not failed and not gone:
            # A hand-off Owlka finished is Done, whatever stage times were kept: records written before stages were tracked
            # (and every task finished by a report) have `done` but no `stage_at`, and sat at "Sent" forever.
            stage = "done"
            at.setdefault("done", float(rec.get("done_at") or _mtime(d, rec) or rec.get("created") or now))
            if now - at["done"] > DONE_CARD_S:
                continue
        if (cards_waiting and rec is newest_open and not failed and stage != "done"):
            stage = "waiting_for_you"
            at.setdefault("waiting_for_you", now)
        stalled = gone or (stage == "sent" and not failed and now - at["sent"] > STALL_S)
        out.append({"id": str(rec.get("task_id") or ""), "title": _short(rec.get("request"), 200), "stage": stage,
                    "stage_at": at, "stalled": stalled, "failed": failed,
                    "line": _line(stage, stalled, failed, age=now - at["sent"], gone=gone),
                    "resend": stalled, "task_id": rec.get("task_id")})
    return out


def _mtime(d: Path, rec: dict[str, Any]) -> float | None:
    """When a finished task's file last changed: the best record of when it finished, for files with no `done_at`."""
    try:
        return (Path(d) / TASKS / f"{rec.get('task_id')}.json").stat().st_mtime
    except OSError:
        return None


def resend(d: Path, job_id: str, owlka: Owlka) -> str:
    """Send again from a stalled job card. -> "sent" | "outbox" | "paused" | "unknown".

    It asks about the SAME request: the request id rides the post, and Owlka dedupes on it, so this never opens a second
    tab or creates a second job (section 7: "Send again asks about the same request; it does not create a second one")."""
    d = Path(d)
    row = next((r for r in outbox(d) if str(r.get("id")) == job_id), None)
    body = (row or {}).get("body")
    if body is None:
        rec = _read(d / TASKS / f"{job_id}.json") if _safe(job_id) else None
        body = (rec or {}).get("body")
    if not isinstance(body, dict):
        return "unknown"
    try:
        v = post_task(owlka, body)
    except OwlkaPaused:
        return "paused"
    except OSError:
        return "outbox"
    record_task(d, str(v["task_id"]), body)
    if row is not None:
        (d / TASKS / "outbox" / f"{row.get('id')}.json").unlink(missing_ok=True)
    return "sent"


def _payload(event: str, task_id: str, **extra: Any) -> dict[str, Any]:
    return {"kind": "owlka_task", "event": event, "task_id": task_id, **extra}


def _short(s: Any, n: int = 120) -> str:
    s = " ".join(str(s or "").split())
    return s if len(s) <= n else s[: n - 1] + "…"


def drain_outbox(d: Path, owlka: Owlka, act: Actions) -> int:
    """Post every hand-off Owlka could not take before. -> how many it took. Each stays until Owlka takes it."""
    n = 0
    for row in outbox(d):
        body = row.get("body")
        if not isinstance(body, dict):
            continue
        try:
            v = post_task(owlka, body)
        except OwlkaPaused:
            act.say(f"Owlka is paused (its kill switch is on), so this was not passed to it: {_short(row.get('request'))}",
                    _payload("paused", ""))
            (Path(d) / TASKS / "outbox" / f"{row.get('id')}.json").unlink(missing_ok=True)
            continue
        except OSError as e:
            log.info("a hand-off to Owlka is still waiting to be sent (%s)", e)
            break                                       # Owlka is down: the rest wait for the next round
        record_task(d, str(v["task_id"]), body)
        (Path(d) / TASKS / "outbox" / f"{row.get('id')}.json").unlink(missing_ok=True)
        act.say(f"Owlka has it now and is working on it in a new tab: {_short(row.get('request'))}",
                _payload("passed", str(v["task_id"])))
        n += 1
    return n


def round_for(d: Path, owlka: Owlka, act: Actions) -> None:
    """One watch round for one conversation: send what is waiting, then say each new report once. Each thing said is
    recorded in the task file right after, so a later round or a restart does not say it again."""
    d = Path(d)
    drain_outbox(d, owlka, act)
    for rec in tasks(d):
        if rec.get("done"):
            continue
        tid = str(rec.get("task_id") or "")
        p = d / TASKS / f"{tid}.json"
        try:
            t = get_task(owlka, tid)
        except OSError as e:
            log.info("could not read an Owlka task (%s)", e)
            return                                      # Owlka down: nothing else this round
        if t is None:
            act.say(f"Owlka no longer has this task, so its outcome will not come back here: {_short(rec.get('request'))}",
                    _payload("gone", tid))
            rec.update(done=True, gone=True, done_at=time.time())
            _write(p, rec)
            continue
        state = str(t.get("state") or "")
        now = time.time()
        changed = False
        if state in ("open", "briefed", "not_briefed"):
            changed |= _note_stage(rec, "picked_up", now)
        if state == "not_opened" and not rec.get("failed"):
            rec["failed"] = "Owlka could not open a tab for it"
            changed = True
        if changed:
            _write(p, rec)
        if state == "not_opened":
            act.say(f"Owlka could not open a tab for this ({_short(t.get('error'), 160)}), so it has not started: "
                    f"{_short(rec.get('request'))}", _payload("not_opened", tid))
            rec.update(done=True, done_at=time.time())
            _write(p, rec)
            continue
        if state == "not_briefed" and not rec.get("not_briefed_said"):
            act.say(f"Owlka opened a tab for this but could not give it the request. Open the new tab in Owlka and ask "
                    f"there: {_short(rec.get('request'))}", _payload("not_briefed", tid))
            rec.update(not_briefed_said=time.time())
            _write(p, rec)
        said = set(rec.get("said") or [])
        for r in t.get("reports") or []:
            rid = str(r.get("id") or "")
            if not rid or rid in said:
                continue
            outcome = str(r.get("outcome") or "progress")
            _note_stage(rec, "picked_up", time.time())
            _note_stage(rec, "working", time.time())
            if outcome == "done":
                _note_stage(rec, "done", time.time())
            elif outcome == "failed":
                rec["failed"] = _short(r.get("text"), 160) or "the Owlka tab could not do it"
            # Said, THEN recorded: a crash between the two says it twice, which is better than never (reply-style:
            # a message vanishing is always worse than one shown twice).
            act.say(str(r.get("text") or "").strip()[:4000] or f"Owlka finished: {_short(rec.get('request'))}",
                    _payload(outcome, tid, report_id=rid))
            said.add(rid)
            rec["said"] = sorted(said)
            if outcome in FINAL:
                rec["done"] = True
                rec.setdefault("done_at", time.time())
            _write(p, rec)
            if outcome in FINAL:
                break
