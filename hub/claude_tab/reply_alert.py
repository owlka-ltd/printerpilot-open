"""THE REPLY-READY PUSH, once, for every product: when a chat tab's reply is in, the person who asked is told on their
phone, unless they are looking at that conversation right now ("a reply-ready push").

WHY IT IS HERE. Another app pushed a finished reply (its own ``ChatHQ.on_finished``: any job over 20 s, subject to the
person's "chat replies" setting); PrinterPilot pushed nothing, so a long printing job that finished with the app closed sat
unseen. One implementation now, in the engine; each product supplies only HOW to push (``send``) and, optionally, whether
this person wants chat-reply pushes at all (``wants``).

WHAT IT FOLLOWS: the reference app's desktop ``rpc_engine/reply_alert.rs``, adapted where an app is
not a desktop:
  * ONE PUSH PER UNREAD STATE, per person. A reply pushes; a second reply before they come back does not; coming back (any
    chat read from their phone: the list, a conversation, a job) clears it and the next reply pushes again. The reference
    app keeps one unread state per app rather than per tab so three busy tabs overnight are one buzz, not three; the same
    here. Unlike the reference app's, the unread state lapses after ``UNREAD_MAX_S``: a phone that never opens chat again
    (a dismissed push) must not silence every later reply for good.
  * Their setting OFF: no push and no unread state left behind, so the first reply after they turn it back on still pushes.
  * In memory, not on disk: a restart costs at most one extra buzz, never a stuck silence.
  * NOT WHEN THEY ARE LOOKING (an app can tell, a desktop window could not): the phones read an open conversation every 3 s
    while it works (``ComposerModel.watchEvery``), so a read of THAT conversation within ``LOOKING_S`` means it is on their
    screen and the reply is already in front of them. This replaces another app's "under 20 s, no push" guess.

A push that fails is the sender's to log; it is never retried here and never costs the reply, which is already saved in
the conversation before this runs (``TabService._finish``).

THREAT MODEL: accidents (a buzz for a reply on screen, a reply that arrives silently). Nothing here is a security boundary.
"""
from __future__ import annotations

import asyncio
import inspect
import logging
import threading
import time
from typing import Any, Callable, Optional

log = logging.getLogger("claude_tab.reply_alert")

LOOKING_S = 10.0          # a read of the conversation this recently = it is on their screen (the phones read every 3 s)
UNREAD_MAX_S = 30 * 60    # an unanswered push stops holding back later ones after this long
SEND_TIMEOUT_S = 60.0
PREVIEW = 180             # characters of the reply in the push


def step(unread_since: Optional[float], looked_at: Optional[float], enabled: bool, now: float) -> tuple[bool, bool]:
    """THE DECISION, pure: (push now?, unread after). ``unread_since``: when we last pushed and they have not been back
    (None: up to date). ``looked_at``: their last read of THIS conversation (None: never)."""
    if not enabled:
        return False, unread_since is not None and now - unread_since < UNREAD_MAX_S
    if looked_at is not None and now - looked_at < LOOKING_S:
        return False, unread_since is not None          # on screen: no push, and nothing new to be unread about
    if unread_since is not None and now - unread_since < UNREAD_MAX_S:
        return False, True                              # already told them; they have not been back
    return True, True


class ReplyAlerts:
    """One per product process. ``send(who, thread_id, title, body)`` pushes (sync or async; its result is ignored, its
    failure logged); ``wants(who)`` is the person's own setting (default: yes)."""

    def __init__(self, send: Callable[..., Any], *, wants: Optional[Callable[[str], bool]] = None, title: str = "",
                 clock: Callable[[], float] = time.time) -> None:
        self.send = send
        self.wants = wants
        self.title = title
        self.clock = clock
        self._lock = threading.Lock()
        self._unread: dict[str, float] = {}               # person -> when we pushed
        self._looked: dict[tuple[str, str], float] = {}   # (person, thread id) -> last read

    # ---- what the routes report ---------------------------------------------------------------------------------------
    def seen(self, who: str, thread_id: Optional[str] = None) -> None:
        """``who`` read their chat (``thread_id``: that conversation; None: the list). Clears their unread state."""
        now = self.clock()
        with self._lock:
            self._unread.pop(who, None)
            if thread_id:
                self._looked[(who, str(thread_id))] = now

    # ---- a reply is in ------------------------------------------------------------------------------------------------
    def finished(self, who: str, thread_id: str, text: str, loop: Any = None) -> None:
        """Decide and push off the caller's thread (a setting read or a push can block). Never raises."""
        body = " ".join(str(text or "").split())[:PREVIEW] or "Your answer is ready."
        try:
            loop = loop or asyncio.get_running_loop()
        except RuntimeError:
            loop = None
        if loop is None:
            threading.Thread(target=self._run, args=(who, thread_id, body, None), daemon=True).start()
        else:
            loop.run_in_executor(None, self._run, who, thread_id, body, loop)

    def decide(self, who: str, thread_id: str) -> bool:
        """Apply ``step`` to this person's live state; True = push. The setting is read OUTSIDE the lock (it may block)."""
        enabled = True
        if self.wants is not None:
            try:
                enabled = bool(self.wants(who))
            except Exception:                           # noqa: BLE001 - an unreadable setting: tell them (fail towards telling)
                log.exception("reading %s's chat-reply setting failed", who)
        now = self.clock()
        with self._lock:
            # A read older than LOOKING_S decides nothing any more: drop it, so the map holds only conversations on a screen
            # now, not every conversation ever opened.
            for k in [k for k, t in self._looked.items() if now - t >= LOOKING_S]:
                del self._looked[k]
            push, unread = step(self._unread.get(who), self._looked.get((who, str(thread_id))), enabled, now)
            if push:
                self._unread[who] = now
            elif not unread:
                self._unread.pop(who, None)
            return push

    def _run(self, who: str, thread_id: str, body: str, loop: Any) -> None:
        try:
            if not self.decide(who, thread_id):
                return
            out = self.send(who, thread_id, self.title, body)
            if inspect.isawaitable(out):
                if loop is None or not loop.is_running():
                    asyncio.run(out)
                else:
                    asyncio.run_coroutine_threadsafe(out, loop).result(SEND_TIMEOUT_S)
        except Exception:                               # noqa: BLE001 - the reply is in the chat whatever happens here
            log.exception("reply-ready push to %s failed", who)
