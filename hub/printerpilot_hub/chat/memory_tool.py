"""`remember`, `recall` and `forget`: the assistant's memory across conversations (`memory.py`).

None of the three reaches a printer, a file or the network. They read and write ONE SQLite file in the hub's own data
folder. The conversation id comes from the hub (`ctx.thread_id`), never from the model, and is stored only so the customer
can see which conversation a note came from.
"""
from __future__ import annotations

from .memory import MAX_NOTE_CHARS, MemoryRefused
from .tools import ChatTool, ChatToolContext, ChatToolResult, register


def _store(ctx: ChatToolContext):
    return ctx.memory


async def _remember(ctx: ChatToolContext, args: dict) -> ChatToolResult:
    if _store(ctx) is None:
        return ChatToolResult(False, "This hub has no memory store, so I cannot keep that.")
    try:
        note = _store(ctx).remember(args.get("note"), args.get("topic", ""), ctx.thread_id or "")
    except MemoryRefused as e:
        return ChatToolResult(False, e.reason)
    return ChatToolResult(True, f"Remembered (note {note['id']}). It is kept on this Mac and the customer can delete it.",
                          {"id": note["id"]})


async def _recall(ctx: ChatToolContext, args: dict) -> ChatToolResult:
    if _store(ctx) is None:
        return ChatToolResult(False, "This hub has no memory store.")
    rows = _store(ctx).recall(args.get("query", ""), args.get("limit", 10))
    if not rows:
        return ChatToolResult(True, "Nothing I remember matches that.", {"notes": []})
    return ChatToolResult(True, f"{len(rows)} note(s) from earlier conversations.",
                          {"notes": [{"id": n["id"], "note": n["text"], "topic": n["topic"]} for n in rows]})


async def _forget(ctx: ChatToolContext, args: dict) -> ChatToolResult:
    if _store(ctx) is None:
        return ChatToolResult(False, "This hub has no memory store.")
    nid = args.get("id")
    if _store(ctx).forget(nid):
        return ChatToolResult(True, f"Forgotten (note {nid}).")
    return ChatToolResult(False, f"There is no note {nid}. Use recall to see the ids.")


REMEMBER = ChatTool(
    "remember",
    "Keep ONE durable fact about this customer's printing so a later, separate conversation knows it: a printer's quirk, "
    "a filament they use, a setting they prefer, how they like answers, a decision they made. Use it when they ask you "
    f"to remember something, or when they tell you something they would be annoyed to repeat. Write it as a complete "
    f"sentence under {MAX_NOTE_CHARS} characters. Do NOT keep passwords or keys, the live state of a print, or anything "
    "they asked you not to keep. Check with recall first so you do not keep it twice.",
    {"type": "object", "properties": {"note": {"type": "string"}, "topic": {"type": "string"}}, "required": ["note"]},
    _remember)

RECALL = ChatTool(
    "recall",
    "Search what you remember from EARLIER conversations. The newest notes and ones matching the customer's message are "
    "already in your context as what_i_remember; use this to look further, or with an empty query to list the newest. "
    "Matching is by words, so try a few phrasings.",
    {"type": "object", "properties": {"query": {"type": "string"}, "limit": {"type": "integer"}}},
    _recall)

FORGET = ChatTool(
    "forget",
    "Delete one remembered note by its id. Use it when the customer asks you to forget something, or a note is out of "
    "date. Never delete a note the customer has not asked about unless you are replacing it with a corrected one.",
    {"type": "object", "properties": {"id": {"type": "integer"}}, "required": ["id"]},
    _forget)

for _t in (REMEMBER, RECALL, FORGET):
    register(_t)
