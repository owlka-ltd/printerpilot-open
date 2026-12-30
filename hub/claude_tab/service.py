"""The conversations and their jobs: one ``TabService`` per product process.

A message is a JOB, not a held request: ``202`` with a job id, polled, because a turn can run for many minutes and a phone
that is backgrounded loses a held request. A tab's session takes follow-ups while it works (as a reference app tab does): the
message is saved first, written into the running session, and joins the job already running, which ends only when every
message is answered. Three endings: ``answer``, ``question`` (the job ends ``needs_answer``) and ``refusal``.

THE SEAMS (override in a subclass): ``session_class``, ``context_for(session, message)`` (the product's per-message context),
``message_for(text, context, attached_file, history, observations)``, ``engine_wanted(provider)``, ``restarted_note()``,
``_answer_now`` (PrinterPilot re-measures its budgets there), and ``_run`` (PrinterPilot keeps its step loop for other AI
providers; the default here is the session only).
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .thread import INTERRUPTED as THREAD_INTERRUPTED
from .thread import ROLE_ASSISTANT, ROLE_CUSTOMER
from .thread import RUNNING as THREAD_RUNNING
from .thread import MAX_TURN_TEXT, clip_turn, new_id

log = logging.getLogger("claude_tab.service")

KEEP_JOBS = 30
MAX_MESSAGE = 4000                     # a person's message; the routes refuse a longer one
# A REPLY IS NEVER CUT SHORT ("full replies"): answers and questions were clipped at 6,000 and
# 4,000 characters, silently. Now only the runaway bound `thread.MAX_TURN_TEXT`, and a cut says so (`clip_reply`).
MAX_TEXT = MAX_TURN_TEXT
ANSWER, QUESTION, REFUSAL = "answer", "question", "refusal"
QUEUED, RUNNING, DONE, FAILED, NEEDS_ANSWER = "queued", "running", "done", "failed", "needs_answer"
OWLKA_ASKER = "Owlka"                  # ChatJob.who of a resume turn the app starts after an approved card (not a person)


class ChatBusy(Exception):
    """This conversation already has a turn running that cannot take a follow-up. Answered as 409."""

    def __init__(self, thread_id: str) -> None:
        super().__init__(thread_id)
        self.thread_id = thread_id


@dataclass
class ChatJob:
    id: str
    thread_id: str
    created: float
    state: str = QUEUED
    note: str = ""
    steps: list[dict[str, Any]] = field(default_factory=list)
    result: dict[str, Any] | None = None
    task: Any = None
    developer: bool = False            # PrinterPilot: the route cleared this caller for its self-development tools
    live_text: str = ""                # a session's reply as it is being written
    who: str = ""                      # the person who sent the message (another app: Alex or Robin)
    client_id: str = ""                # the phone's id for the message that started it (a retry is the same message)
    activity: Any = None               # () -> The reference app's status block facts; set by the session that runs this job

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {"job_id": self.id, "thread_id": self.thread_id, "state": self.state,
                             "note": self.note, "elapsed_s": round(time.time() - self.created, 1),
                             "steps": list(self.steps)}
        if self.result is not None:
            d["result"] = self.result
        if self.live_text and self.state == RUNNING:
            d["live_text"] = self.live_text
        if callable(self.activity):
            try:
                a = self.activity()
            except Exception:                  # noqa: BLE001 - the status block never costs the poll its answer
                a = None
            if a is not None:
                d["activity"] = a
        return d


# SEVERAL FILES ON ONE MESSAGE, as a reference app message can carry (the phone stages them and sends once). Carried
# through the engine as the FIRST file's descriptor with the whole list under ``ALL_FILES``, so every product's
# ``attached_file`` seam (a dict) keeps working unchanged; the saved message and the context block spell it out as
# ``attached_files`` (all) and ``attached_file`` (the first, for a client or prompt that knows only one).
ALL_FILES = "attached_files"


def _file_key(f: dict[str, Any]) -> tuple[str, str] | None:
    """One file's identity: its upload id, else its path. None for a file with neither (kept as it is)."""
    for k in ("attachment_id", "path"):
        v = f.get(k)
        if isinstance(v, str) and v:
            return k, v
    return None


def bundle_files(files: list[dict[str, Any]] | None) -> dict[str, Any] | None:
    # THE SAME FILE ONCE. The shared chat composer (ClaudeTabCore `API.send`) sends the first file as `file` AND inside
    # `files`, for an older server; a server that joined the two saved it twice and every photo was drawn twice. A
    # repeated upload id or path is dropped here: the first is kept, order is kept.
    seen: set[tuple[str, str]] = set()
    kept: list[dict[str, Any]] = []
    for f in files or []:
        if not isinstance(f, dict) or not f:
            continue
        key = _file_key(f)
        if key is not None:
            if key in seen:
                continue
            seen.add(key)
        kept.append(f)
    files = kept
    if not files:
        return None
    if len(files) == 1:
        return dict(files[0])
    return dict(files[0], **{ALL_FILES: [dict(f) for f in files]})


def files_of(attached_file: dict[str, Any] | None) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    """-> (the first file without the bundle key, every file). (None, []) for none."""
    if not attached_file:
        return None, []
    rest = attached_file.get(ALL_FILES)
    first = {k: v for k, v in attached_file.items() if k != ALL_FILES}
    if isinstance(rest, list) and rest:
        return first, [dict(f) for f in rest if isinstance(f, dict)]
    return first, [first]


def clip(v: Any, cap: int) -> str:
    return v.strip()[:cap] if isinstance(v, str) else ""


def clip_reply(v: Any) -> str:
    """A reply or a question, whole up to the runaway bound; a cut is said, never silent."""
    return clip_turn(v.strip()) if isinstance(v, str) else ""


class TabService:
    """Holds the threads (on disk) and the in-flight jobs and sessions (in memory, by design)."""

    session_class: Any = None              # a ClaudeSession subclass
    product = "the app"
    context_tag = "context"                # the per-message block is <context_tag>...</context_tag>

    def __init__(self, ctx_factory: Any, store: Any) -> None:
        self._ctx_factory = ctx_factory    # () -> the tools' context, fresh per conversation
        self.threads = store
        self.jobs: dict[str, ChatJob] = {}
        # The threads with a LIVE loop behind them, by id: the only thing that knows "a turn is running" from "a turn was
        # running when the process died", which is why the running-to-interrupted decision lives here.
        self._live: dict[str, Any] = {}
        self.sessions: dict[str, Any] = {}
        self._watcher: Any = None
        self._stopping = False
        # (thread id, client id) -> job id, for a retry that lands before the message is on disk; the durable record is
        # the `client_id` on the saved message itself (`duplicate`).
        self._client_jobs: dict[tuple[str, str], str] = {}
        # Messages that arrived while their conversation's session was still STARTING, in order, per thread (`_queue`).
        self._queued: dict[str, list[tuple[Any, ...]]] = {}
        self._drainers: dict[str, Any] = {}
        self._owlka_watcher: Any = None
        self._owlka_resumes: dict[str, ChatJob] = {}
        from .titles import HaikuTitler, Namer
        self.title_provider: Any = None    # the provider the last turn was started with: the tabs' own sign-in
        # Owlka's Haiku tab names (titles.py), run with the SAME binary and environment the tab sessions use
        # (`title_launch`); a test hands it a fake titler, and a product may replace the titler (another app
        # does).
        self.namer = Namer(HaikuTitler(launch=self.title_launch))

    # ---- seams -------------------------------------------------------------------------------------------------
    def registry(self, **kw: Any) -> Any:
        raise NotImplementedError

    def system(self) -> str:
        return ""

    async def context_for(self, session: Any, message: str) -> dict[str, Any]:
        return {}

    def message_for(self, text: str, context: dict[str, Any], attached_file: dict[str, Any] | None,
                    history: list[dict[str, Any]] | None = None,
                    observations: list[dict[str, Any]] | None = None) -> str:
        ctx: dict[str, Any] = {"now": time.strftime("%Y-%m-%d %H:%M:%S %Z"), "today": time.strftime("%A %d %B %Y"),
                               **{k: v for k, v in context.items() if k not in ("now", "today")}}
        first, every = files_of(attached_file)
        if first:
            ctx["attached_file"] = first
        if len(every) > 1:
            ctx[ALL_FILES] = every
        if history:
            ctx["conversation_before_this_session"] = history
        if observations:
            ctx["measurements_you_may_cite"] = observations
        return (text.strip() + f"\n\n<{self.context_tag}>\n" + json.dumps(ctx, separators=(",", ":"), default=str)
                + f"\n</{self.context_tag}>")

    def engine_wanted(self, provider: Any) -> bool:
        return True

    def restarted_note(self) -> str:
        from .session import restarted_note
        return restarted_note(self.product)

    def brief(self, session: Any, thread: Any) -> None:
        from . import gate
        gate.write_brief(session.gdir, thread.transcript(), asked_by=self.asked_by(thread),
                         thread_title=getattr(thread, "title", "") or "")

    def asked_by(self, thread: Any) -> str:
        """Who sent the latest message, as the card should name them (empty: the owner). Another app records
        `who`."""
        for turn in reversed(getattr(thread, "turns", None) or []):
            if turn.role == ROLE_CUSTOMER:
                who = str((turn.payload or {}).get("who") or "").strip()
                return "" if who.lower() == self.owner.lower() else who
        return ""

    # ---- reading a thread --------------------------------------------------------------------------------------
    def thread(self, thread_id: Any) -> Any:
        """The thread, and the ONE object representing it while a turn is running. A thread whose file says `running`
        with no live loop behind it was interrupted by a restart, and that is said here."""
        if isinstance(thread_id, str) and thread_id in self._live:
            t = self._live[thread_id]
            t.activity = self.activity_for(t)
            return t
        t = self.threads.get(thread_id)
        if t is not None and t.status == THREAD_RUNNING:
            t.status = THREAD_INTERRUPTED
        if t is not None:
            self._mark_live(t)
        return t

    def _mark_live(self, t: Any) -> None:
        s = self.sessions.get(t.id)
        t.session_live = bool(s is not None and s.alive)
        t.activity = self.activity_for(t)

    def activity_for(self, t: Any) -> dict[str, Any]:
        """The reference app's status block for a tab: its session's live facts, or (no session in this process) only
        when it last replied and was last written to. A field this tab cannot know is absent, never zero."""
        s = self.sessions.get(t.id)
        d: dict[str, Any] | None = None
        if s is not None:
            try:
                d = s.activity()
            except Exception:                           # noqa: BLE001 - never costs a read its answer
                log.exception("chat activity failed")
        if d is None:
            from .session import thread_times
            d = thread_times(t)
            d["working"] = t.id in self._live
        waiting = self.owlka_waiting(t.id)
        if waiting:
            d["owlka_waiting"] = waiting               # the phone's one line: "Waiting for the owner in Owlka: ..."
        jobs = self.owlka_jobs(t.id)
        if jobs:
            d["owlka_jobs"] = jobs                     # the job cards: Sent -> Picked up -> Working -> Waiting -> Done
        return d

    def owlka_resend(self, thread_id: str, job_id: str) -> str:
        """Send again, from a job card that sat at Sent for 30 minutes. The same request, never a second one."""
        from . import owlka_tasks
        d = self.gate_dir_for(thread_id)
        if d is None:
            return "unknown"
        return owlka_tasks.resend(d, job_id, self.owlka())

    def owlka_jobs(self, thread_id: str) -> list[dict[str, Any]]:
        """Every hand-off from this conversation as a job card (owlka_tasks.job_cards). Read-only."""
        from . import owlka_cards, owlka_tasks
        d = self.gate_dir_for(thread_id)
        if d is None:
            return []
        try:
            return owlka_tasks.job_cards(d, cards_waiting=bool(owlka_cards.waiting(d)))
        except OSError:
            return []

    # ---- cards go to the user through Owlka -------------------------------------
    # The app has no card of its own. The gate posts a card to Owlka and holds the step for his answer; after its hold,
    # `owlka_cards` follows the card, resumes the conversation on a late Approve, and says a decline in the chat. The phone
    # sees one line, `activity.owlka_waiting`.
    owner = "the owner"                          # every card goes to him, whoever asked

    def gate_base(self) -> Path | None:
        """The folder holding every conversation's gate folder (``gate.thread_dir(base, id)``). None: no watch."""
        return None

    def gate_dir_for(self, thread_id: str) -> Path | None:
        from . import gate
        base = self.gate_base()
        if base is None:
            return None
        d = Path(base) / gate.safe_id(thread_id)
        return d if d.is_dir() else None

    def owlka_waiting(self, thread_id: str) -> list[dict[str, Any]]:
        from . import owlka_cards, owlka_tasks
        d = self.gate_dir_for(thread_id)
        try:
            return [*owlka_cards.waiting(d), *owlka_tasks.waiting(d)] if d is not None else []
        except OSError:
            return []

    def owlka(self) -> Any:
        """Owlka's card server (a test hands in its own)."""
        from . import owlka_cards
        return owlka_cards.Owlka()

    def background_provider(self) -> Any:
        """The provider a resume turn runs on when no request brought one: the one the last turn ran on."""
        return self.title_provider

    def owlka_say(self, thread_id: str, text: str, payload: dict[str, Any]) -> None:
        """A line in the conversation from the app, about a card in Owlka (declined, approved, Owlka paused)."""
        t = self.thread(thread_id)
        if t is None:
            return
        t.say(ROLE_ASSISTANT, text, payload=payload)
        self.threads.save(t)

    def owlka_resume(self, thread_id: str, text: str) -> bool:
        """A running session takes it as a follow-up; an idle conversation gets a turn of its own. The words are the app's, so
        they are not saved as the person's message. -> False when the conversation cannot take it right now (retried)."""
        t = self.thread(thread_id)
        provider = self.background_provider()
        if t is None or provider is None:
            return False
        s = self.sessions.get(thread_id)
        if thread_id in self._live:
            if s is not None and s.busy and s.job is not None:
                asyncio.ensure_future(self._feed(s, s.job, t, text, None))
                self._owlka_resumes[thread_id] = s.job
                return True
            return False
        job = ChatJob(new_id(), thread_id, time.time(), who=OWLKA_ASKER)
        job.note = f"{self.owner} approved a step in Owlka: running it."
        self.jobs[job.id] = job
        self._live[thread_id] = t
        job.task = asyncio.ensure_future(self._run(job, t, text, provider, None, resumed=True))
        self._owlka_resumes[thread_id] = job
        return True

    def owlka_resume_running(self, thread_id: str) -> bool:
        j = self._owlka_resumes.get(thread_id)
        return j is not None and j.state in (QUEUED, RUNNING)

    async def owlka_round(self) -> None:
        """One watch round over every conversation with a gate folder. Owlka is read off the event loop (a slow card
        server never freezes the chat); what the round says or starts is done back on the loop."""
        loop = asyncio.get_running_loop()
        await asyncio.to_thread(self._owlka_round_blocking, loop)

    def _on_loop(self, loop: Any, fn: Any, *a: Any) -> Any:
        async def call() -> Any:
            return fn(*a)
        return asyncio.run_coroutine_threadsafe(call(), loop).result(timeout=60)

    def _owlka_round_blocking(self, loop: Any) -> None:
        from . import gate, owlka_cards, owlka_tasks
        base = self.gate_base()
        if base is None or not Path(base).is_dir():
            return
        owlka = self.owlka()
        person = getattr(getattr(self.session_class, "MCP_CLASS", None), "person", "the customer")
        for t in self.threads.list():
            d = Path(base) / gate.safe_id(t.id)
            if not d.is_dir() or not any((d / f).is_dir() for f in ("asks", "outbox", "notes", owlka_tasks.TASKS)):
                continue
            tid = t.id
            act = owlka_cards.Actions(
                say=lambda text, payload, tid=tid: self._on_loop(loop, self.owlka_say, tid, text, payload),
                resume=lambda text, tid=tid: bool(self._on_loop(loop, self.owlka_resume, tid, text)),
                resume_running=lambda tid=tid: bool(self._on_loop(loop, self.owlka_resume_running, tid)),
                owner=self.owner, person=person)
            try:
                owlka_cards.round_for(d, owlka, act)
            except Exception:                               # noqa: BLE001 - one conversation never stops the others
                log.exception("following a conversation's Owlka cards failed")
            try:
                owlka_tasks.round_for(d, owlka, act)        # work handed to Owlka: its outcome, said here once
            except Exception:                               # noqa: BLE001
                log.exception("following a conversation's Owlka tasks failed")

    def watch_owlka(self) -> None:
        if self._owlka_watcher is None or self._owlka_watcher.done():
            self._owlka_watcher = asyncio.ensure_future(self._owlka_loop())

    async def _owlka_loop(self) -> None:
        from . import owlka_cards
        while not self._stopping:
            try:
                await self.owlka_round()
            except Exception:                               # noqa: BLE001 - the watch must outlive one bad round
                log.exception("the Owlka card watch failed")
            await asyncio.sleep(self.owlka_every_s or owlka_cards.WATCH_EVERY_S)

    owlka_every_s: float = 0.0                              # 0 = owlka_cards.WATCH_EVERY_S; a test makes it quick

    # ---- naming a tab --------------------------------------------------------------------
    def rename(self, thread_id: Any, title: str) -> Any:
        """The person named the tab: theirs for good. -> the thread, or None if there is no such conversation."""
        t = self.thread(thread_id)
        if t is None:
            return None
        t.rename(title)
        if not t.title:                                 # cleared: Haiku names it again from the next message
            t.title_locked, t.title_bucket = False, -1
        self.threads.save(t)
        return t

    def title_launch(self) -> tuple[str | None, dict[str, str]] | None:
        """How the tab sessions start ``claude``: ``(binary, env)`` from the provider the last turn ran on (one with
        ``binary()`` and ``env()``, as ``llm.SessionProvider`` has), so a tab's NAME is asked as the tab itself is signed in.
        None (no turn yet, or a provider without them): the titler's default. A product overrides this when its provider
        spells it differently (PrinterPilot's ``ChatService``)."""
        p = self.title_provider
        binary, env = getattr(p, "binary", None), getattr(p, "env", None)
        if callable(binary) and callable(env):
            return binary(), env()
        return None

    def name_soon(self, thread: Any) -> None:
        """A message was saved: let Haiku (re)name the tab in the background if the reference app's rules say
        it is due."""
        if not self.namer.due(thread):
            return
        if type(self.namer.titler).__name__ == "HaikuTitler" and os.environ.get("PYTEST_CURRENT_TEST"):
            return                                      # a test never spends the subscription; it injects a titler
        asyncio.ensure_future(self.namer.name(thread, self.threads.save))

    def is_running(self, thread_id: Any) -> bool:
        return isinstance(thread_id, str) and thread_id in self._live

    def list(self) -> list[Any]:
        rows = {t.id: t for t in self.threads.list()}
        for tid, live in self._live.items():
            rows[tid] = live
        for t in rows.values():
            if t.id not in self._live and t.status == THREAD_RUNNING:
                t.status = THREAD_INTERRUPTED
            self._mark_live(t)
        return sorted(rows.values(), key=lambda t: t.updated, reverse=True)

    def job(self, job_id: Any) -> ChatJob | None:
        return self.jobs.get(job_id) if isinstance(job_id, str) else None

    # ---- starting a turn ---------------------------------------------------------------------------------------
    def start(self, thread: Any, message: str, provider: Any, attached_file: dict | None = None,
              developer: bool = False, who: str = "", client_id: str = "") -> ChatJob:
        """Begin a turn. Raises `ChatBusy` only for a provider with no session (PrinterPilot's step loop for other AI
        providers) while a turn is running. Claiming the slot is the first thing done and nothing before it awaits, so a
        double tap cannot start two.

        THE SAME MESSAGE TWICE IS ONE MESSAGE (`client_id`): a phone that retries a send it never
        heard back about gets the job its first send started, and nothing is saved or answered twice. Durable: the id is
        saved on the message, so this holds across a restart.

        A MESSAGE DURING START-UP IS QUEUED, never refused: the turn before it has claimed the conversation but its session
        is not yet taking messages (reading context, starting `claude`). It is saved now and given to the session the
        moment it is (`_queue`). It used to be ChatBusy, a 409 the phone showed as "Didn't send"."""
        self.title_provider = provider
        cid = client_id.strip()[:200] if isinstance(client_id, str) else ""
        dup = self.duplicate(thread, cid, provider)
        if dup is not None:
            return dup
        if self._queued.get(thread.id) and self.engine_wanted(provider):
            # Messages are already waiting: this one goes behind them, never ahead.
            starting = self._running_job(thread.id) or self._turn_for_queued_head(thread)
            return self._remember(cid, self._queue(thread, message, attached_file, who, provider, cid, starting))
        if thread.id in self._live:
            s = self.sessions.get(thread.id)
            if s is not None and s.busy:
                return self._remember(cid, self._follow_up(s, thread, message, attached_file, who, cid))
            if s is None or not s.alive:
                starting = self._running_job(thread.id)
                if starting is None or not self.engine_wanted(provider):
                    raise ChatBusy(thread.id)
                return self._remember(cid, self._queue(thread, message, attached_file, who, provider, cid, starting))
        job = ChatJob(new_id(), thread.id, time.time(), developer=developer, who=who, client_id=cid)
        self.jobs[job.id] = job
        self._live[thread.id] = thread
        for old in sorted(self.jobs.values(), key=lambda j: j.created)[:-KEEP_JOBS]:
            if old.state in (DONE, FAILED, NEEDS_ANSWER):
                self.jobs.pop(old.id, None)
        job.task = asyncio.ensure_future(self._run(job, thread, message, provider, attached_file))
        return self._remember(cid, job)

    # ---- one message once (client_id) --------------------------------------------------------------------------
    def _remember(self, cid: str, job: ChatJob) -> ChatJob:
        if cid:
            self._client_jobs[(job.thread_id, cid)] = job.id
            if len(self._client_jobs) > 2000:          # the saved message is the durable record; this is the fast path
                for k in list(self._client_jobs)[:1000]:
                    self._client_jobs.pop(k, None)
        return job

    def duplicate(self, thread: Any, client_id: str, provider: Any = None) -> ChatJob | None:
        """The job for a message this conversation already has under ``client_id``, or None if it is new. A message still
        being worked on gives the job working on it now; one whose job went with a restart and that HAS an answer gives a
        finished stand-in, so the phone stops waiting and reads the conversation, where the message and its answer are.

        A RETRY OF A MESSAGE THAT WAS NEVER ANSWERED IS ANSWERED NOW (never lose a message). The case: the first message
        of a brand-new conversation, saved, then the product restarted before its session started, so
        `resume_interrupted` skips it (`session_started` is false) and nothing else ever would. With ``provider`` (from
        `start`), it gets a turn of its own, as a resume, saved once. Without one (a route checking before it has a
        provider), None, so the route carries on to `start`, which does it."""
        cid = client_id.strip()[:200] if isinstance(client_id, str) else ""
        if not cid or thread is None:
            return None
        jid = self._client_jobs.get((thread.id, cid))
        if jid is None:
            for turn in reversed(getattr(thread, "turns", None) or []):
                p = turn.payload or {}
                if turn.role == ROLE_CUSTOMER and p.get("client_id") == cid:
                    jid = str(p.get("job_id") or "")
                    break
            else:
                return None
        now = self._running_job(thread.id)
        if now is not None:
            return now
        job = self.jobs.get(jid or "")
        if job is not None:
            return job
        waiting = self.unanswered(thread)
        if any((t.payload or {}).get("client_id") == cid for t in waiting):
            if provider is None:
                return None
            last = waiting[-1].payload or {}
            job = ChatJob(new_id(), thread.id, time.time(), who=str(last.get("who") or ""), client_id=cid)
            self.jobs[job.id] = job
            self._live[thread.id] = thread
            job.task = asyncio.ensure_future(self._run(job, thread, self.resume_note(thread, waiting), provider, None,
                                                       resumed=True))
            return self._remember(cid, job)
        return self._stand_in(thread, cid)

    def _stand_in(self, thread: Any, cid: str) -> ChatJob:
        job = ChatJob(new_id(), thread.id, time.time(), state=DONE, note="Already received.", client_id=cid)
        self.jobs[job.id] = job
        return self._remember(cid, job)

    def _running_job(self, thread_id: str) -> ChatJob | None:
        """The job working on this conversation right now, if any (the newest)."""
        if thread_id not in self._live:
            return None
        live = [j for j in self.jobs.values() if j.thread_id == thread_id and j.state in (QUEUED, RUNNING)]
        return max(live, key=lambda j: j.created) if live else None

    def customer_payload(self, attached_file: dict | None, who: str, client_id: str = "",
                         job_id: str = "") -> dict | None:
        p: dict[str, Any] = {}
        first, every = files_of(attached_file)
        if first:
            p["attached_file"] = first
        if len(every) > 1:
            p[ALL_FILES] = every
        if who:
            p["who"] = who
        if client_id:                                   # the job too, so a retry after a restart finds it
            p["client_id"] = client_id
            if job_id:
                p["job_id"] = job_id
        return p or None

    def _follow_up(self, s: Any, thread: Any, message: str, attached_file: dict | None, who: str = "",
                   client_id: str = "") -> ChatJob:
        job = s.job
        thread.say(ROLE_CUSTOMER, message, payload=self.customer_payload(attached_file, who, client_id, job.id))
        if thread.pending_question:
            thread.pending_question = None
        self.threads.save(thread)                       # saved BEFORE it is written to the session: never lost
        self.name_soon(thread)
        asyncio.ensure_future(self._feed(s, job, thread, message, attached_file))
        return job

    # ---- a message while the session is starting -----------------------------------------------------------------
    def _queue(self, thread: Any, message: str, attached_file: dict | None, who: str, provider: Any, client_id: str,
               starting: ChatJob) -> ChatJob:
        """Saved now (never lost), handed to the session in arrival order by `_drain` once it takes messages. -> the job
        that is starting, which the message joins (as any follow-up joins the running job)."""
        thread.say(ROLE_CUSTOMER, message, payload=self.customer_payload(attached_file, who, client_id, starting.id))
        if thread.pending_question:
            thread.pending_question = None
        self.threads.save(thread)
        self.name_soon(thread)
        self._queued.setdefault(thread.id, []).append((message, attached_file, who, provider, starting))
        d = self._drainers.get(thread.id)
        if d is None or d.done():
            self._drainers[thread.id] = asyncio.ensure_future(self._drain(thread))
        return starting

    def _turn_for_queued_head(self, thread: Any) -> ChatJob:
        """The turn that was starting ended before its session took messages (it could not start, or it was over at
        once): the oldest queued message gets a turn of its own, at once, so nothing can overtake it. It is already saved,
        so the turn does not save it again (`resumed`). -> that turn's job."""
        message, attached_file, who, provider, old = self._queued[thread.id].pop(0)
        job = ChatJob(new_id(), thread.id, time.time(), developer=old.developer, who=who)
        self.jobs[job.id] = job
        self._live[thread.id] = thread
        job.task = asyncio.ensure_future(self._run(job, thread, message, provider, attached_file, resumed=True))
        return job

    async def _drain(self, thread: Any) -> None:
        tid = thread.id
        try:
            while self._queued.get(tid) and not self._stopping:
                s = self.sessions.get(tid)
                if s is not None and s.busy:
                    message, attached_file, _who, _provider, _job = self._queued[tid].pop(0)
                    await self._feed(s, s.job, thread, message, attached_file)
                    continue
                if tid not in self._live:
                    self._turn_for_queued_head(thread)
                await asyncio.sleep(0.05)
        except Exception:                               # noqa: BLE001 - saved, so a resume finds them after the next restart
            log.exception("handing queued chat messages to the session failed")
        finally:
            if not self._queued.get(tid):
                self._queued.pop(tid, None)

    async def _feed(self, s: Any, job: ChatJob, thread: Any, message: str, attached_file: dict | None) -> None:
        async with s.order:
            try:
                context = await self.context_for(s, message)
            except Exception as e:                      # noqa: BLE001 - the message matters more than the context
                log.warning("chat context failed: %s", type(e).__name__)
                context = {}
            self.brief(s, thread)
            target = s.job
            if target is None:
                # The job this follow-up joined ended while its context was being read: it gets a job of its own.
                target = ChatJob(new_id(), thread.id, time.time(), developer=job.developer, who=job.who)
                target.state, target.note = RUNNING, "Working on it."
                self.jobs[target.id] = target
                self._live[thread.id] = thread
                thread.status = THREAD_RUNNING
                target.task = asyncio.ensure_future(self._hold_live(s, target, thread))
            await s.send(target, self.message_for(message, context, attached_file))

    def _continue_session(self, s: Any, old: ChatJob | None) -> None:
        """The session still has messages to answer after `old` ended, or started a turn by itself: a new job, which the
        client re-attaches to through the thread's `job_id`."""
        thread = s.thread
        job = ChatJob(new_id(), thread.id, time.time(), developer=getattr(old, "developer", False),
                      who=getattr(old, "who", ""))
        job.state, job.note = RUNNING, ("Working on your follow-up." if old is not None else
                                        "Carrying on with work it started in the background.")
        self.jobs[job.id] = job
        self._live[thread.id] = thread
        thread.status = THREAD_RUNNING
        s.job = None
        s._begin(job)
        self.threads.save(thread)
        job.task = asyncio.ensure_future(self._hold_live(s, job, thread))
        self._job_started_by_itself(job, thread, old)

    def _job_started_by_itself(self, job: ChatJob, thread: Any, old: ChatJob | None) -> None:
        """Hook: Another app tells the phone when a tab carries on by itself."""

    async def _hold_live(self, s: Any, job: ChatJob, thread: Any) -> None:
        try:
            while s.job is not job and job.state == RUNNING:
                await asyncio.sleep(0.05)
            if s.done is not None:
                await asyncio.shield(s.done)
        finally:
            if (s.job is None or s.job is job) and self._live.get(thread.id) is thread:
                self._live.pop(thread.id, None)

    async def stop(self, thread_id: Any) -> ChatJob | None:
        """The reference app's Stop: the session's interrupt, or a step-loop turn's cancel. None when nothing
        is running."""
        s = self.sessions.get(thread_id) if isinstance(thread_id, str) else None
        if s is not None and s.busy:
            job = s.job
            await s.interrupt()
            return job
        if isinstance(thread_id, str) and thread_id in self._live:
            for j in self.jobs.values():
                if j.thread_id == thread_id and j.state == RUNNING and j.task is not None:
                    j.task.cancel()
                    return j
        return None

    async def close_session(self, thread_id: str) -> None:
        s = self.sessions.pop(thread_id, None)
        if s is not None:
            await s.shutdown()

    async def shutdown(self) -> None:
        """Process stopping: end every session's process tree. A conversation mid-task stays `running` on disk and is
        resumed by `resume_interrupted` when the process starts again."""
        self._stopping = True
        for w in (self._watcher, self._owlka_watcher):
            if w is not None:
                w.cancel()
        for s in list(self.sessions.values()):
            try:
                await s.shutdown()
            except Exception:                           # noqa: BLE001
                log.exception("closing a chat session failed")

    async def _make_room(self, starting: Any) -> None:
        from .session import MAX_LIVE
        live = [x for x in self.sessions.values() if x is not starting and x.alive]
        if len(live) < MAX_LIVE:
            return
        idle = sorted((x for x in live if not x.busy), key=lambda x: x.last_active)
        for x in idle:
            if not await x.has_background_work() and not x.busy:
                await x.close()
                return
        # Every one is busy or has background work: start anyway (a soft cap; never refuse).

    async def quiet(self) -> dict[str, Any]:
        """Can the process restart now without cutting any chat work off?"""
        busy: list[dict[str, Any]] = []
        for tid, t in list(self._live.items()):
            busy.append({"thread_id": tid, "title": t.title or "a conversation", "why": "working"})
        for tid, s in list(self.sessions.items()):
            if tid in self._live or not s.alive:
                continue
            if await s.has_background_work():
                busy.append({"thread_id": tid, "title": s.thread.title or "a conversation",
                             "why": "running something in the background"})
        return {"quiet": not busy, "busy": busy}

    def _session_idle(self, s: Any) -> None:
        """A session's job ended. `_live` is released by the job's own loop (`_run`)."""

    def _watch(self) -> None:
        if self._watcher is None or self._watcher.done():
            self._watcher = asyncio.ensure_future(self._watch_loop())
        self.watch_owlka()

    async def _watch_loop(self) -> None:
        from . import session as S
        while True:
            await asyncio.sleep(S.WATCH_EVERY_S)
            now = time.time()
            for s in list(self.sessions.values()):
                try:
                    if s.stalled(now):
                        log.warning("chat session %s silent with nothing in flight; ending it", s.thread.id)
                        s.err_tail.append("it said nothing for 20 minutes")
                        await s.close(kill=True, ends_job=True)
                    elif (s.alive and not s.busy and now - s.last_active > S.IDLE_CLOSE_S
                          and not await s.has_background_work() and not s.busy):
                        await s.close()
                except Exception:                       # noqa: BLE001 - the watch must outlive one bad session
                    log.exception("chat session watch failed")

    async def resume_interrupted(self, provider: Any, developer: bool = False) -> int:
        """After a restart: a conversation that was mid-task (on disk as `running`, with a started session) less than
        `RESUME_WINDOW_S` ago is resumed and told to check what it already did, and handed EVERY message that has no
        answer yet (`unanswered`), not only the last: messages sent while it worked used to be dropped here.

        First, any `claude` this product left running when it stopped is ended (`reap_leftovers`), so a resumed session
        is never a second process on the same session id."""
        from .session import MAX_RESUMED, RESUME_WINDOW_S
        self.title_provider = provider
        self.watch_owlka()                              # a card answered while the product was down still lands
        try:
            await asyncio.to_thread(self.reap_leftovers)
        except Exception:                               # noqa: BLE001 - a failed sweep must not stop the resume
            log.exception("ending leftover chat sessions failed")
        if not self.engine_wanted(provider):
            return 0
        now, n = time.time(), 0
        for t in self.threads.list():
            if n >= MAX_RESUMED:
                break
            if (t.status != THREAD_RUNNING or not t.session_id or not t.session_started or t.id in self._live
                    or now - t.updated > RESUME_WINDOW_S):
                continue
            waiting = self.unanswered(t)
            job = ChatJob(new_id(), t.id, time.time(), developer=developer,
                          who=str(((waiting[-1].payload or {}).get("who") or "")) if waiting else "")
            self.jobs[job.id] = job
            self._live[t.id] = t
            job.task = asyncio.ensure_future(self._run(job, t, self.resume_note(t, waiting), provider, None,
                                                       resumed=True))
            n += 1
        return n

    MAX_RESUME_MESSAGES = 20

    def unanswered(self, thread: Any) -> list[Any]:
        """The person's messages after the last FINAL answer, oldest first. A final answer is the one a job ends with
        (answer, question or refusal); an answer to part of a job (`partial`, or an older one carrying a `job_id` and no
        `measured`) and progress notes do not count, so a message is never left out for having been answered in part.
        Errs towards including: the resumed session is told not to answer one twice."""
        out: list[Any] = []
        for turn in reversed(getattr(thread, "turns", None) or []):
            p = turn.payload or {}
            if turn.role == ROLE_ASSISTANT and p.get("kind") in (ANSWER, QUESTION, REFUSAL):
                partial = p.get("partial") is True or ("job_id" in p and "measured" not in p)
                if not partial:
                    break
            if turn.role == ROLE_CUSTOMER and (turn.text or "").strip():
                out.append(turn)
        return list(reversed(out))

    def resume_file(self, thread: Any, f: dict[str, Any]) -> dict[str, Any]:
        """How a file on an unanswered message is named to the resumed session. Another app adds its path on this
        Mac."""
        return f

    def resume_note(self, thread: Any, waiting: list[Any]) -> str:
        note = self.restarted_note()
        if not waiting:
            return note
        rows: list[dict[str, Any]] = []
        for turn in waiting[-self.MAX_RESUME_MESSAGES:]:
            row: dict[str, Any] = {"at": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(turn.at)), "text": turn.text}
            p = turn.payload or {}
            every = p.get(ALL_FILES) if isinstance(p.get(ALL_FILES), list) else (
                [p["attached_file"]] if isinstance(p.get("attached_file"), dict) else [])
            every = [f for f in every if isinstance(f, dict)]
            if every:
                row["attached_files"] = [self.resume_file(thread, f) for f in every]
            rows.append(row)
        more = len(waiting) - len(rows)
        return (note + "\n\nThese messages from them have no answer from you yet, oldest first" +
                (f" (and {more} earlier ones, which are in the conversation)" if more > 0 else "") +
                ". Answer every one you have not already answered; do not answer one twice.\n<unanswered_messages>\n"
                + json.dumps(rows, ensure_ascii=False, default=str) + "\n</unanswered_messages>")

    # ---- leftover `claude` processes (no orphans) ----------------------------------------------------------------
    def process_dir(self) -> Path:
        """Where each tab's running `claude` is written down (pid, process group, session id), one file per thread."""
        return Path(self.threads.dir) / "processes"

    def record_process(self, thread_id: str, pid: int, session_id: str) -> None:
        from . import osops
        try:
            pgid = os.getpgid(pid)
        except (OSError, AttributeError):
            pgid = pid
        d = self.process_dir()
        try:
            d.mkdir(parents=True, exist_ok=True)
            f = d / f"{thread_id}.json"
            tmp = f.with_suffix(".tmp")
            tmp.write_text(json.dumps({"pid": pid, "pgid": pgid, "session_id": session_id, "thread_id": thread_id,
                                       "at": time.time()}), encoding="utf-8")
            osops.make_private(tmp)
            os.replace(tmp, f)
        except OSError as e:
            log.warning("could not record a chat session's process (%s)", e.strerror or "write failed")

    def forget_process(self, thread_id: str, pid: int) -> None:
        f = self.process_dir() / f"{thread_id}.json"
        try:
            if json.loads(f.read_text(encoding="utf-8")).get("pid") == pid:
                f.unlink()
        except (OSError, ValueError, AttributeError):
            pass

    def reap_leftovers(self, thread_id: str | None = None) -> int:
        """End every `claude` this product started and did not stop (it died, or a version that never shut its tabs
        down was restarted), from what `record_process` wrote down. NEVER BY NAME: a recorded pid is ended only if that
        process is still the one recorded, i.e. its command line carries the recorded session id (pids are reused) and
        it still leads the recorded process group; then its whole group goes. A session of this process that is live is
        never touched. Blocking (`ps`): call it off the event loop. ``thread_id``: that tab only. -> how many ended."""
        from . import osops
        d = self.process_dir()
        files = [d / f"{thread_id}.json"] if thread_id else (sorted(d.glob("*.json")) if d.is_dir() else [])
        files = [f for f in files if f.is_file()]
        if not files:
            return 0
        table = osops.processes()
        if table is None:
            log.warning("could not list processes; leftover chat sessions are left for the next start")
            return 0
        mine = {s.proc.pid for s in list(self.sessions.values()) if getattr(s, "proc", None) is not None and s.alive}
        n = 0
        for f in files:
            try:
                rec = json.loads(f.read_text(encoding="utf-8"))
                pid, sid = int(rec["pid"]), str(rec.get("session_id") or "")
                pgid = int(rec.get("pgid") or pid)
            except (OSError, ValueError, KeyError, TypeError):
                f.unlink(missing_ok=True)
                continue
            if pid in mine:
                continue
            row = table.get(pid)
            if row is not None and sid and sid in row[1] and row[0] == pgid and pgid == pid:
                log.warning("ending a leftover chat session (thread %s, pid %d) before it is resumed",
                            rec.get("thread_id"), pid)
                osops.kill_tree(pgid)
                if not osops.wait_gone(pid):
                    log.warning("leftover chat session pid %d did not end; kept on record", pid)
                    continue
                n += 1
            f.unlink(missing_ok=True)
        return n

    # ---- the session turn --------------------------------------------------------------------------------------
    def session_for(self, thread: Any, provider: Any, ctx: Any, reg: Any, system: str) -> Any:
        s = self.sessions.get(thread.id)
        if s is None:
            ctx.thread_id = thread.id
            ctx.provider = provider
            s = self.session_class(self, thread, provider, ctx, reg, system)
            self.sessions[thread.id] = s
            self._watch()
        s._bind(thread)
        return s

    async def run_session_turn(self, job: ChatJob, thread: Any, ctx: Any, reg: Any, context: dict[str, Any],
                               provider: Any, system: str, message: str = "",
                               attached_file: dict[str, Any] | None = None) -> None:
        """Give this message to the tab's session and wait for the job to end. Follow-ups that arrive meanwhile join the
        SAME job, so this returns only when every one is answered."""
        s = self.session_for(thread, provider, ctx, reg, system)
        async with s.order:
            self.brief(s, thread)
            history = None
            if not thread.session_started:
                earlier = thread.transcript()[:-1]        # everything before the message this turn just saved
                history = earlier or None
            text = self.message_for(message, context, attached_file, history,
                                    thread.observations if history else None)
            await s.send(job, text)
        while s.job is job and s.done is not None and not s.done.done():
            await asyncio.shield(s.done)

    async def _run(self, job: ChatJob, thread: Any, message: str, provider: Any,
                   attached_file: dict | None = None, resumed: bool = False) -> None:
        """A session-only product's turn: save the message, build the context, hand it to the tab."""
        job.state, job.note = RUNNING, "Thinking about what you asked."
        thread.status = THREAD_RUNNING
        try:
            if not resumed:
                thread.say(ROLE_CUSTOMER, message, payload=self.customer_payload(attached_file, job.who, job.client_id,
                                                                                 job.id))
            if thread.pending_question:
                thread.pending_question = None
            self.threads.save(thread)
            if not resumed:
                self.name_soon(thread)
            ctx = self._ctx_factory()
            ctx.thread_id = thread.id
            ctx.provider = provider
            reg = self.registry()
            s = self.session_for(thread, provider, ctx, reg, self.system())     # bound first: the context names its owner
            try:
                context = await self.context_for(s, message)
            except Exception as e:                      # noqa: BLE001
                log.warning("chat context failed: %s", type(e).__name__)
                context = {}
            return await self.run_session_turn(job, thread, ctx, reg, context, provider, self.system(), message,
                                               attached_file)
        except asyncio.CancelledError:
            job.state, job.note = FAILED, "Interrupted."
            if not self._stopping:
                thread.status = THREAD_INTERRUPTED
                self.threads.save(thread)
            raise
        except Exception as e:                          # never leave a job polling forever
            log.exception("chat turn failed: %s", type(e).__name__)
            from .session import _NoObserver
            return self._fail(job, thread, _NoObserver(), "Something went wrong working that out.", "Try asking again.")
        finally:
            s = self.sessions.get(thread.id)
            if s is None or s.job is None or s.job is job:
                if self._live.get(thread.id) is thread:
                    self._live.pop(thread.id, None)

    # ---- the three endings -------------------------------------------------------------------------------------
    def _proposals(self, thread: Any) -> list[dict[str, Any]]:
        """Every card a tool raised during this turn, for the phone to offer."""
        out = []
        for t in reversed(thread.turns):
            if t.role == ROLE_CUSTOMER:
                break
            p = (t.payload or {}).get("needs_the_customer")
            if isinstance(p, dict):
                out.append(p)
        return list(reversed(out))

    def _finish(self, job: ChatJob, thread: Any, obs: Any, state: str, result: dict[str, Any]) -> None:
        result["measured"] = obs.to_list()
        job.result, job.state = result, state
        thread.status = NEEDS_ANSWER if state == NEEDS_ANSWER else "idle"
        thread.say(ROLE_ASSISTANT, clip_reply(result.get("text")) or clip_reply(result.get("question")),
                   payload=result)
        self.threads.save(thread)
        self._alert_reply(job, thread, result)
        self._finished(job, thread)

    def _finished(self, job: ChatJob, thread: Any) -> None:
        """Hook: a job ended, after the reply-ready push was decided (``reply_alert``)."""

    # ---- the reply-ready push (claude_tab/reply_alert.py) -----------------------------------
    # A product sets ``reply_alerts`` to a ``ReplyAlerts`` with its own push sender; its routes call ``seen`` on every
    # chat read from a phone, which is how "they are looking at that conversation" is known. None: no pushes.
    reply_alerts: Any = None

    def seen(self, thread_id: Any = None, who: str = "") -> None:
        """A phone read the chat: ``thread_id`` (or the list, None) as ``who`` (empty: the owner). Never raises."""
        if self.reply_alerts is None:
            return
        try:
            self.reply_alerts.seen(who or self.owner, str(thread_id) if thread_id else None)
        except Exception:                               # noqa: BLE001 - a read never costs its answer
            log.exception("recording a chat read failed")

    def reply_person(self, job: ChatJob, thread: Any) -> str:
        """Who a finished reply is for: the person who sent the message, else the conversation's owner, else the owner. A resume turn
        after the user approved a card (``who == OWLKA_ASKER``) is the conversation's own person's reply: so it is not pushed while
        they are looking, and it shares their unread state rather than starting one for."""
        who = job.who if job.who != OWLKA_ASKER else ""
        return who or str(getattr(thread, "owner", "") or "") or self.owner

    def _alert_reply(self, job: ChatJob, thread: Any, result: dict[str, Any]) -> None:
        if self.reply_alerts is None or getattr(thread, "scratch", False):
            return                                      # a scratch conversation (a live proof) never buzzes a phone
        try:
            text = result.get("text") or result.get("question") or ""
            self.reply_alerts.finished(self.reply_person(job, thread), thread.id, str(text))
        except Exception:                               # noqa: BLE001 - the reply is saved; a push is a courtesy
            log.exception("reply-ready push not sent")

    async def _answer_now(self, job: ChatJob, thread: Any, obs: Any, ctx: Any, ans: dict[str, Any]) -> None:
        self._finish(job, thread, obs, DONE, {"kind": ANSWER, "text": clip_reply(ans.get("text")),
                                              "findings": ans.get("findings") or [], "proposals": self._proposals(thread)})

    def _ask(self, job: ChatJob, thread: Any, obs: Any, q: dict[str, Any]) -> None:
        opts = [clip(o, 120) for o in (q.get("options") or []) if clip(o, 120)][:6]
        payload = {"kind": QUESTION, "question": clip_reply(q.get("question")),
                   "why_i_need_it": clip_reply(q.get("why_i_need_it")), "options": opts,
                   "proposals": self._proposals(thread)}
        thread.pending_question = {"question": payload["question"], "why_i_need_it": payload["why_i_need_it"],
                                   "options": opts}
        job.note = "Waiting for your answer."
        self._finish(job, thread, obs, NEEDS_ANSWER, payload)

    def _fail(self, job: ChatJob, thread: Any, obs: Any, reason: str, fix: str) -> None:
        self._finish(job, thread, obs, FAILED, {"kind": REFUSAL, "text": reason, "fix": fix, "findings": [],
                                                "proposals": self._proposals(thread)})
