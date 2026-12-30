"""Where the conversation lives, and what happens when the hub restarts in the middle of one.

WHY ON DISK. Ledger W's worked example is five steps in which each one corrects the one before: the speed
factor was exhausted, then it was not thermal, then not dwell, then feedrates were fine, then the answer was
junction velocity. A conversation that forgets the last measurement cannot run that -- it would reach for
speed again. So the thread is the product, not a cache.

THERE IS NO PROVIDER-SIDE SESSION TO LEAN ON. `claude -p` is one process per call and the HTTP providers are
stateless too, so the transcript has to be replayed into the prompt every turn. That is a cost, and it is
why the transcript is TRIMMED rather than unbounded: tool results are the bulky part and the oldest ones are
summarised down to their first line, while every OBSERVATION survives in full (`facts.py` refs must stay
resolvable, or a later finding citing `o3` gets demoted for a reason that is the hub's fault, not the
model's).

LIFETIME. A thread lives until the customer deletes it, the hub is more than `KEEP_DAYS` past its last turn,
or it falls out of the newest `KEEP_THREADS`. Pruning is by last activity, so an old conversation someone is
still using is not thrown away for being old.

RESTART MID-CONVERSATION, which is the question that has a wrong answer. The thread survives, because it is
flushed after every completed step -- not at the end of a turn. A running JOB does not survive, because a
job is a subprocess and a loop in memory. So a thread reloaded with a turn still marked running is marked
`interrupted` and carries what it had already measured. The customer is told "I was interrupted after X;
ask again and I will carry on from there", which is true, instead of polling a job id that will never
finish. A spinner that never stops is the failure mode this exists to refuse.
"""
from __future__ import annotations

import json
import logging
import os
import secrets
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import osops

log = logging.getLogger("claude_tab.thread")

KEEP_THREADS = 40
KEEP_DAYS = 30
MAX_MESSAGE = 4000             # what a PERSON may send in one message (the routes refuse longer); never a cut on a reply
# THE LONGEST TURN KEPT ("full replies"). Every turn used to be cut at MAX_MESSAGE, so a
# normal long reply lost its end with no sign it had. This is only a bound against runaway output: a page of the
# transcript (PAGE_BYTES) still carries one such turn whole, even escaped, under the relay's ~1 MiB sealed frame.
MAX_TURN_TEXT = 40_000
CUT_NOTE = "\n\n(The rest of this reply was cut: it was longer than {n:,} characters.)"
MAX_TURNS_REPLAYED = 40
FULL_TOOL_RESULTS = 8          # the most recent N tool results are replayed whole; older ones, first line
MAX_TITLE = 80
# A page of the transcript, in raw JSON bytes. The relay refuses an answer over ~1,040,384 bytes SEALED, and sealing a
# JSON body makes it about 1.33 times larger (measured), so 500,000 raw is ~670,000 sealed: room for the envelope, and
# for a single turn that is itself large.
PAGE_BYTES = 500_000

ROLE_CUSTOMER = "customer"
ROLE_ASSISTANT = "assistant"
ROLE_TOOL = "tool"

RUNNING = "running"
INTERRUPTED = "interrupted"


def new_id() -> str:
    return secrets.token_urlsafe(9)


def clip_turn(text: str, cap: int = MAX_TURN_TEXT) -> str:
    """``text`` whole when it fits; otherwise cut at ``cap`` and SAID to be cut, never silently."""
    if len(text) <= cap:
        return text
    note = CUT_NOTE.format(n=cap)
    return text[: max(0, cap - len(note))] + note


@dataclass
class Turn:
    role: str
    at: float
    text: str = ""
    tool: str = ""
    payload: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {"role": self.role, "at": round(self.at, 1)}
        if self.text:
            d["text"] = self.text
        if self.tool:
            d["tool"] = self.tool
        if self.payload:
            d["payload"] = self.payload
        return d

    @classmethod
    def from_dict(cls, d: Any) -> "Turn | None":
        if not isinstance(d, dict) or d.get("role") not in (ROLE_CUSTOMER, ROLE_ASSISTANT, ROLE_TOOL):
            return None
        return cls(d["role"], float(d.get("at") or 0.0), str(d.get("text") or "")[:MAX_TURN_TEXT],
                   str(d.get("tool") or "")[:64],
                   d.get("payload") if isinstance(d.get("payload"), dict) else {})


@dataclass
class Thread:
    id: str
    created: float
    updated: float
    title: str = ""
    turns: list[Turn] = field(default_factory=list)
    observations: list[dict[str, Any]] = field(default_factory=list)   # every Observation ever made here
    status: str = "idle"                 # idle | running | interrupted | needs_answer
    pending_question: dict[str, Any] | None = None
    # A conversation made by a SCRATCH caller (a token from `pair-app --scratch`: a live proof, an eval). It never
    # appears in anyone else's conversation list, so a test run against the real hub cannot land in the owner's chat.
    scratch: bool = False
    # A chat TAB's Claude Code session (session.py): its id (minted here, so the hub can --resume it), whether Claude has
    # ever been given it (then it is resumed, never re-created), whether a process is alive for it right now, and the job
    # a running conversation belongs to, so a client that comes back re-attaches to it.
    session_id: str | None = None
    session_started: bool = False
    session_live: bool = False
    job_id: str | None = None
    # THE TAB'S NAME: Haiku names it from what the person asked, and renames it as the topic moves (`titles.py`). A name
    # the person typed (`rename`) is LOCKED and no automatic name ever replaces it.
    title_locked: bool = False
    title_bucket: int = -1                # the last bucket of messages Haiku named it from; -1 = never
    # The reference app's status block, set fresh on every read by the service (`TabService.thread`/`list`). Never
    # saved: a stored "working" would be a lie after a restart.
    activity: dict[str, Any] | None = None

    # ---- writing ------------------------------------------------------------------------------------
    def say(self, role: str, text: str, *, tool: str = "", payload: dict[str, Any] | None = None) -> None:
        self.turns.append(Turn(role, time.time(), clip_turn(text), tool, payload or {}))
        self.updated = time.time()
        if not self.title and role == ROLE_CUSTOMER:
            self.title = text.strip().splitlines()[0][:MAX_TITLE] if text.strip() else ""

    def rename(self, title: str) -> None:
        """The person named this tab. Theirs for good: Haiku never renames it again."""
        self.title = title.strip().splitlines()[0][:MAX_TITLE] if title.strip() else ""
        self.title_locked = bool(self.title)
        self.updated = time.time()

    def customer_messages(self) -> list[str]:
        return [t.text for t in self.turns if t.role == ROLE_CUSTOMER and t.text.strip()]

    def record(self, rows: list[Any]) -> None:
        """Rows the product's tools measured (anything with ``to_dict()`` and a ``ref``), kept with the conversation."""
        self.observations.extend(o.to_dict() for o in rows)
        self.updated = time.time()

    def observation_count(self) -> int:
        return len(self.observations)

    # ---- reading ------------------------------------------------------------------------------------
    def transcript(self) -> list[dict[str, Any]]:
        """What the model is replayed. Trimmed by SIZE, never by dropping an observation."""
        recent = self.turns[-MAX_TURNS_REPLAYED:]
        tool_turns = [i for i, t in enumerate(recent) if t.role == ROLE_TOOL]
        keep_whole = set(tool_turns[-FULL_TOOL_RESULTS:])
        out = []
        for i, t in enumerate(recent):
            d = t.to_dict()
            if t.role == ROLE_TOOL and i not in keep_whole:
                d.pop("payload", None)
                d["text"] = (t.text.splitlines() or [""])[0][:200]
                d["trimmed"] = True
            out.append(d)
        return out

    def to_dict(self, *, full: bool = True) -> dict[str, Any]:
        d: dict[str, Any] = {"thread_id": self.id, "created": round(self.created, 1),
                             "updated": round(self.updated, 1), "title": self.title,
                             "status": self.status, "turns": len(self.turns),
                             "measurements": len(self.observations)}
        if self.pending_question:
            d["pending_question"] = self.pending_question
        if self.scratch:
            d["scratch"] = True
        if self.session_id:
            d["session_id"] = self.session_id
            d["session_started"] = self.session_started
            d["session"] = "live" if self.session_live else "resting"
        if self.job_id and self.status == "running":
            d["job_id"] = self.job_id
        if self.title_locked:
            d["title_locked"] = True
        if self.title_bucket >= 0:
            d["title_bucket"] = self.title_bucket
        if self.activity is not None:
            d["activity"] = self.activity
        if full:
            d["transcript"] = [t.to_dict() for t in self.turns]
            d["measured"] = list(self.observations)
        return d

    def page(self, from_turn: int = 0, from_measured: int = 0, budget: int = PAGE_BYTES) -> dict[str, Any]:
        """ONE PAGE of the whole transcript, cut by SIZE, for a caller that cannot take it all at once (the relay refuses any
        answer over about 1 MiB sealed; measured: four maximum-size file reads, or about forty tool results of 20 KB, are
        enough). Nothing is dropped and nothing is thinned: the caller asks again from ``next_from`` and
        ``next_measured_from`` until both are null, and the pages joined are exactly the full answer.

        The cut is by bytes and not by count because one tool result can be 200 KB. A page always holds at least one turn
        when there is one left, so a single huge turn is still sent on its own instead of wedging the walk.
        Turns first, then measurements, so the first pages carry the conversation.
        """
        head = self.to_dict(full=False)
        head["transcript_total"], head["measured_total"] = len(self.turns), len(self.observations)
        used = len(json.dumps(head, separators=(",", ":")))
        turns: list[dict[str, Any]] = []
        i = max(0, int(from_turn))
        while i < len(self.turns):
            d = self.turns[i].to_dict()
            n = len(json.dumps(d, separators=(",", ":"))) + 1
            if turns and used + n > budget:
                break
            turns.append(d)
            used += n
            i += 1
        measured: list[dict[str, Any]] = []
        j = max(0, int(from_measured))
        while i >= len(self.turns) and j < len(self.observations):
            n = len(json.dumps(self.observations[j], separators=(",", ":"))) + 1
            if measured and used + n > budget:
                break
            measured.append(self.observations[j])
            used += n
            j += 1
        head["transcript"], head["measured"] = turns, measured
        head["from"], head["measured_from"] = max(0, int(from_turn)), max(0, int(from_measured))
        head["next_from"] = i if i < len(self.turns) else None
        head["next_measured_from"] = j if (i >= len(self.turns) and j < len(self.observations)) else None
        if i < len(self.turns):
            head["next_measured_from"] = max(0, int(from_measured))     # not started: turns come first
        return head

    @classmethod
    def from_dict(cls, d: Any) -> "Thread | None":
        if not isinstance(d, dict) or not isinstance(d.get("thread_id"), str):
            return None
        turns = [t for t in (Turn.from_dict(x) for x in (d.get("transcript") or [])) if t is not None]
        obs = [o for o in (d.get("measured") or []) if isinstance(o, dict)]
        # STATUS IS READ BACK VERBATIM, INCLUDING `running`. An earlier version converted `running` to
        # `interrupted` HERE, which was wrong in the ordinary case and a reviewer's probe caught it:
        # `from_dict` runs on every read, so polling the transcript DURING a live turn told the phone
        # the turn had been interrupted while it was still going. Only something that knows whether a
        # loop is actually alive can make that call, and that is `ChatService.thread()`. See its
        # docstring and the module docstring above.
        status = str(d.get("status") or "idle")
        q = d.get("pending_question")
        sid = d.get("session_id")
        t = cls(d["thread_id"], float(d.get("created") or 0.0), float(d.get("updated") or 0.0),
                str(d.get("title") or "")[:MAX_TITLE], turns, obs, status,
                q if isinstance(q, dict) else None, d.get("scratch") is True)
        t.session_id = sid if isinstance(sid, str) and sid else None
        t.session_started = d.get("session_started") is True
        jid = d.get("job_id")
        t.job_id = jid if isinstance(jid, str) and jid else None
        t.title_locked = d.get("title_locked") is True
        tb = d.get("title_bucket")
        t.title_bucket = tb if isinstance(tb, int) and not isinstance(tb, bool) else -1
        return t


class ThreadStore:
    """One JSON file per thread, under the hub's data directory. Atomic and private, as llm.json is."""

    thread_cls: type = Thread             # a product's Thread subclass, so a read gives back its own class

    def __init__(self, directory: Path, clock: Any = time.time) -> None:
        self.dir = Path(directory)
        self._clock = clock

    def _path(self, thread_id: str) -> Path:
        return self.dir / f"{thread_id}.json"

    def create(self) -> Thread:
        now = self._clock()
        t = self.thread_cls(new_id(), now, now)
        self.save(t)
        self.prune()
        return t

    def get(self, thread_id: Any) -> Thread | None:
        if not isinstance(thread_id, str) or not thread_id or "/" in thread_id or thread_id.startswith("."):
            return None
        try:
            raw = json.loads(self._path(thread_id).read_text())
        except (OSError, ValueError):
            return None
        t = self.thread_cls.from_dict(raw)
        if t is not None and t.id != thread_id:
            return None                 # a file whose contents name a different thread is not that thread
        return t

    def save(self, t: Thread) -> bool:
        """Flushed after every completed step. False on failure, and the caller carries on in memory --
        losing the transcript is bad; losing the answer the customer is waiting for is worse."""
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
            tmp = self._path(t.id).with_suffix(".tmp")
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w") as fh:
                d = t.to_dict(full=True)
                d.pop("activity", None)          # live facts, never stored
                json.dump(d, fh)
            osops.make_private(tmp)
            os.replace(tmp, self._path(t.id))
            return True
        except OSError as e:
            log.warning("Could not save chat thread %s (%s); it will be lost at the next restart.",
                        t.id, e.strerror or "write failed")
            return False

    def delete(self, thread_id: str) -> bool:
        try:
            self._path(thread_id).unlink()
            return True
        except OSError:
            return False

    def list(self) -> list[Thread]:
        out: list[Thread] = []
        try:
            names = sorted(self.dir.glob("*.json"))
        except OSError:
            return out
        for p in names:
            t = self.get(p.stem)
            if t is not None:
                out.append(t)
        out.sort(key=lambda t: t.updated, reverse=True)
        return out

    def prune(self) -> int:
        """Oldest-by-last-activity first, and anything past KEEP_DAYS. Never touches the newest."""
        rows = self.list()
        cutoff = self._clock() - KEEP_DAYS * 86400
        doomed = [t for t in rows[KEEP_THREADS:]] + [t for t in rows[:KEEP_THREADS] if t.updated < cutoff]
        n = 0
        for t in doomed:
            n += 1 if self.delete(t.id) else 0
        return n
