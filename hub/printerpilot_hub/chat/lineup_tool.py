"""`add_to_queue` and `add_to_list`: putting a model on one of his queues or lists from the conversation.

Add to a queue or a list "from anywhere a file/model appears", chat included.

NEITHER TOOL REACHES A PRINTER. A queue entry is a line in the hub's queue file, and the queue never starts a print by
itself (`print_queue.py`); a list item is a reference in `lists.py`. Both are undone by removing the row, so they run
without a card -- a card here would be asking him to approve a reversible edit to his own to-do list.

What can be added is what the hub can name without guessing: a Library model by its name (exactly one match, else
the tool says which ones and asks), or a MakerWorld / Printables page by its address.

THREAT MODEL: a model picking the wrong file or the wrong queue by accident; the row says what was added, where, and
removing it is one swipe.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from ..lists import ListError, item_from_body
from ..print_queue import FILE_SUFFIXES, QueueError, display_name
from .tools import ChatTool, ChatToolContext, ChatToolResult, register

NOT_STARTED = "Nothing was started; a queue only ever asks before a print begins."


def _pick_model(ctx: ChatToolContext, wanted: str) -> tuple[dict[str, Any] | None, str | None]:
    lib = ctx.library
    if lib is None:
        return None, "The Library is not available in this conversation."
    try:
        models = lib.list_models()
    except Exception:                                   # noqa: BLE001 - say so rather than fail the conversation
        return None, "The Library could not be read just now."
    low = wanted.strip().lower()
    hits = [m for m in models if str(m.get("name", "")).strip().lower() in (low, low.rsplit(".", 1)[0])]
    if not hits:
        hits = [m for m in models if low and low in str(m.get("name", "")).lower()]
    if len(hits) == 1:
        return hits[0], None
    if not hits:
        return None, f"No model in the Library is called {wanted!r}. Ask which one they mean."
    names = ", ".join(sorted({str(m.get("name")) for m in hits})[:8])
    return None, f"Several Library models match {wanted!r}: {names}. Ask which one."


def _named(items: list[dict[str, Any]], wanted: str | None, what: str) -> tuple[dict[str, Any] | None, str | None]:
    if not wanted:
        return None, None
    low = wanted.strip().lower()
    hit = [x for x in items if str(x.get("name", "")).strip().lower() == low]
    if len(hit) == 1:
        return hit[0], None
    names = ", ".join(str(x.get("name")) for x in items)
    return None, f"There is no {what} called {wanted!r}. His {what}s are: {names}."


async def _add_to_queue(ctx: ChatToolContext, args: dict) -> ChatToolResult:
    store = ctx.queue
    if store is None:
        return ChatToolResult(False, "The queue is not available in this conversation.")
    try:
        queues = store.queues()
        q, why = _named(queues, args.get("queue"), "queue")
        if why:
            return ChatToolResult(False, why)
        if q is None:
            q = next((x for x in queues if x.get("printers") == "all"), None)
        url = args.get("url")
        if isinstance(url, str) and url.strip():
            it = item_from_body({"url": url.strip(), "title": args.get("title")}, ctx.library)
            e = store.add_reference("link", name=it["title"], queue_id=q["id"] if q else None,
                                    fields={"url": it["url"], "site": it["site"], "thumbnail_url": None})
        else:
            m, why = _pick_model(ctx, str(args.get("model") or ""))
            if why:
                return ChatToolResult(False, why)
            path = m.get("path")
            if path and Path(path).suffix.lower() in FILE_SUFFIXES:
                pf = None
                printers = q.get("printers") if q else None
                if isinstance(printers, list) and len(printers) == 1:
                    entry = ctx.printers.entries.get(printers[0]) or {}
                    pf = {"printer_id": printers[0], "name": entry.get("name") or printers[0],
                          "brand": entry.get("brand", ""), "model": entry.get("model", "")}
                if pf is None:
                    return ChatToolResult(False, f"{m.get('name')} is a G-code file; say which printer's queue it "
                                                 "goes in, because G-code is written for one machine.")
                e = store.add(Path(path), name=display_name(Path(path).name), prepared_for=pf,
                              queue_id=q["id"] if q else None, extra={"library_id": m["id"]})
            else:
                e = store.add_reference("model", name=str(m.get("name") or "Model"),
                                        queue_id=q["id"] if q else None,
                                        fields={"library_id": m["id"], "source_url": m.get("source_url"),
                                                "thumbnail_url": m.get("thumbnail_url")})
    except (QueueError, ListError) as e:
        return ChatToolResult(False, f"{e.reason} {e.fix}".strip())
    where = q.get("name") if q else "the queue"
    note = "" if e.get("kind") == "file" else " It needs preparing before it can print; its row offers Prepare."
    return ChatToolResult(True, f"Added {e['name']} to {where}.{note} {NOT_STARTED}",
                          {"entry_id": e["id"], "queue": where, "kind": e.get("kind")})


async def _add_to_list(ctx: ChatToolContext, args: dict) -> ChatToolResult:
    store = ctx.lists
    if store is None:
        return ChatToolResult(False, "Lists are not available in this conversation.")
    try:
        lists = store.all()
        lst, why = _named(lists, args.get("list"), "list")
        if why:
            return ChatToolResult(False, why)
        lst = lst or next(x for x in lists if x.get("default"))
        url = args.get("url")
        if isinstance(url, str) and url.strip():
            item = item_from_body({"url": url.strip(), "title": args.get("title")}, ctx.library)
        else:
            m, why = _pick_model(ctx, str(args.get("model") or ""))
            if why:
                return ChatToolResult(False, why)
            item = item_from_body({"library_id": m["id"]}, ctx.library)
        it, created = store.add_item(lst["id"], item)
    except ListError as e:
        return ChatToolResult(False, f"{e.reason} {e.fix}".strip())
    return ChatToolResult(True, (f"Added it to {lst['name']}." if created else f"It was already on {lst['name']}."),
                          {"list": lst["name"], "item_id": it["id"]})


ADD_TO_QUEUE = ChatTool(
    "add_to_queue",
    "Put a Library model (by name) or a MakerWorld/Printables page (url) on one of the customer's print queues, by "
    "the queue's name; no queue named means All printers. It starts nothing: a queue asks the customer when a "
    "printer is free. A model that is not prepared goes on as 'needs preparing'; you never slice.",
    {"type": "object", "properties": {"model": {"type": "string"}, "url": {"type": "string"},
                                      "title": {"type": "string"}, "queue": {"type": "string"}}},
    _add_to_queue)

ADD_TO_LIST = ChatTool(
    "add_to_list",
    "Put a Library model (by name) or a MakerWorld/Printables page (url) on one of the customer's lists (To print, "
    "Christmas, ...), by the list's name; no list named means their default list. Lists never print anything.",
    {"type": "object", "properties": {"model": {"type": "string"}, "url": {"type": "string"},
                                      "title": {"type": "string"}, "list": {"type": "string"}}},
    _add_to_list)

register(ADD_TO_QUEUE)
register(ADD_TO_LIST)
