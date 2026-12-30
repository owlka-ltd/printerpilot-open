"""Lists: his own named collections of models he means to print one day (docs/HUB-API-CONTRACT.md, "Lists").

A QUEUE is what a printer prints next (`print_queue.py`); a LIST is a wish list -- "To print", "Christmas", "Gifts" -- of
models from his Library and links to MakerWorld / Printables pages. A list never prints anything; "Queue this" on an item is an
ordinary `POST /v1/queue`.

An item is a REFERENCE, never a copy: `{kind: "library", library_id}` or `{kind: "link", url, title, thumbnail_url}`.
Deleting an item, or a whole list, deletes no model and no file. A Library model deleted later stays on the list and
says so, rather than vanishing from it.

There is always one default list, "To print", made the first time lists are read. It can be renamed and not deleted:
"Add to list" from anywhere in the apps needs a list that is certainly there.

Storage is `print_queue.py`'s: one JSON file, written atomically, mode 0600, and a damaged file is an ERROR, never an
empty set of lists (the next write would replace his lists with nothing).

THREAT MODEL: ordinary mistakes -- a double tap, a stale phone, a damaged file. Not a hostile caller.
"""
from __future__ import annotations

import json
import os
import re
import threading
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from . import hostos, paths
from .ledger import new_ulid
from .models import now_iso

DEFAULT_NAME = "To print"
MAX_LISTS = 100
MAX_ITEMS = 1000
MAX_NAME = 60
MAX_TITLE = 200
KIND_LIBRARY, KIND_LINK = "library", "link"


class ListError(Exception):
    def __init__(self, status: int, reason: str, fix: str = ""):
        super().__init__(reason)
        self.status, self.reason, self.fix = status, reason, fix


def site_of(url: str) -> str:
    """"https://makerworld.com/en/models/123" -> "MakerWorld". A host it does not know is the host itself."""
    host = (urlparse(url).hostname or "").lower().removeprefix("www.")
    if host.endswith("makerworld.com"):
        return "MakerWorld"
    if host.endswith("printables.com"):
        return "Printables"
    if host.endswith("thingiverse.com"):
        return "Thingiverse"
    return host


def clean_name(raw: Any) -> str:
    if not isinstance(raw, str) or not raw.strip():
        raise ListError(422, "A list needs a name.", "Give it a short name, like Christmas.")
    name = re.sub(r"\s+", " ", raw).strip()
    if len(name) > MAX_NAME:
        raise ListError(422, f"That name is longer than {MAX_NAME} characters.", "Use a shorter name.")
    return name


def _web(raw: Any) -> str | None:
    return raw if isinstance(raw, str) and re.match(r"^https?://", raw) and len(raw) <= 2000 else None


class ListStore:
    def __init__(self, path: Path | None = None):
        self._path = path
        self._lock = threading.RLock()

    @property
    def path(self) -> Path:
        return self._path or (paths.data_dir() / "lists.json")

    # ---- file ------------------------------------------------------------------------------------
    def _load(self) -> list[dict[str, Any]]:
        try:
            raw = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return []
        except OSError as e:
            raise ListError(503, "The hub could not read your lists.", "Check the hub's disk and try again.") from e
        try:
            doc = json.loads(raw)
            lists = doc["lists"]
            if not isinstance(lists, list) or not all(
                    isinstance(x, dict) and x.get("id") and isinstance(x.get("items"), list) for x in lists):
                raise ValueError("lists has the wrong shape")
        except (ValueError, KeyError, TypeError) as e:
            raise ListError(503, "The lists file on the hub is damaged, so the hub has left it alone.",
                            f"Your lists are still in {self.path.name}. Ask for help rather than adding to them.") from e
        return lists

    def _save(self, lists: list[dict[str, Any]]) -> None:
        p = self.path
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_suffix(".tmp")
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump({"version": 1, "lists": lists}, fh, indent=1)
            hostos.make_private(tmp, created_private=True)
            os.replace(tmp, p)
        except OSError as e:
            raise ListError(503, "The hub could not save your lists.",
                            "Check the hub's disk has room and try again. Nothing was changed.") from e

    def _loaded(self) -> list[dict[str, Any]]:
        """The lists, with the default "To print" made if there is none. Writes only when it had to make it."""
        lists = self._load()
        if not any(x.get("default") for x in lists):
            lists.insert(0, {"id": new_ulid(), "name": DEFAULT_NAME, "default": True, "created_at": now_iso(),
                             "items": []})
            self._save(lists)
        return lists

    @staticmethod
    def _find(lists: list[dict[str, Any]], list_id: str) -> dict[str, Any]:
        hit = next((x for x in lists if x["id"] == list_id), None)
        if hit is None:
            raise ListError(404, "That list is not there any more.", "Pull down to refresh your lists.")
        return hit

    # ---- lists ------------------------------------------------------------------------------------
    def all(self) -> list[dict[str, Any]]:
        with self._lock:
            return self._loaded()

    def create(self, name: str) -> dict[str, Any]:
        with self._lock:
            lists = self._loaded()
            if len(lists) >= MAX_LISTS:
                raise ListError(422, f"You already have {MAX_LISTS} lists.", "Delete one you no longer use first.")
            new = {"id": new_ulid(), "name": name, "default": False, "created_at": now_iso(), "items": []}
            self._save(lists + [new])
            return new

    def rename(self, list_id: str, name: str) -> dict[str, Any]:
        with self._lock:
            lists = self._loaded()
            hit = self._find(lists, list_id)
            hit["name"] = name
            self._save(lists)
            return hit

    def delete(self, list_id: str) -> None:
        """Deletes the list and its items, which are only references: no model and no file is touched."""
        with self._lock:
            lists = self._loaded()
            hit = self._find(lists, list_id)
            if hit.get("default"):
                raise ListError(409, f"{hit['name']} is your default list, so it stays.",
                                "Rename it if you like, or remove its items. Every other list can be deleted.")
            self._save([x for x in lists if x["id"] != list_id])

    def order(self, ids: list[str]) -> list[dict[str, Any]]:
        with self._lock:
            lists = self._loaded()
            by_id = {x["id"]: x for x in lists}
            if len(ids) != len(set(ids)) or set(ids) != set(by_id):
                raise ListError(409, "Your lists changed while you were reordering them.",
                                "Pull down to refresh, then drag again. Nothing was changed.")
            ordered = [by_id[i] for i in ids]
            self._save(ordered)
            return ordered

    # ---- items ------------------------------------------------------------------------------------
    def add_item(self, list_id: str, item: dict[str, Any]) -> tuple[dict[str, Any], bool]:
        """(item, created). The same model or link already on THAT list is returned as it is (created False): a
        second tap on Add must not make a second row."""
        with self._lock:
            lists = self._loaded()
            hit = self._find(lists, list_id)
            for it in hit["items"]:
                if (item["kind"] == KIND_LIBRARY and it.get("library_id") == item.get("library_id")) or \
                        (item["kind"] == KIND_LINK and it.get("url") == item.get("url")):
                    return it, False
            if len(hit["items"]) >= MAX_ITEMS:
                raise ListError(422, f"{hit['name']} already has {MAX_ITEMS} items.", "Make another list.")
            new = {"id": new_ulid(), "added_at": now_iso(), **item}
            hit["items"].append(new)
            self._save(lists)
            return new, True

    def remove_item(self, list_id: str, item_id: str) -> None:
        with self._lock:
            lists = self._loaded()
            hit = self._find(lists, list_id)
            kept = [it for it in hit["items"] if it["id"] != item_id]
            if len(kept) == len(hit["items"]):
                raise ListError(404, "That item is not on the list any more.", "Pull down to refresh.")
            hit["items"] = kept
            self._save(lists)

    def move_item(self, list_id: str, item_id: str, to_list: str) -> dict[str, Any]:
        """Move an item to another list (to its end). Already there: it is just taken off this one."""
        with self._lock:
            lists = self._loaded()
            src, dst = self._find(lists, list_id), self._find(lists, to_list)
            it = next((i for i in src["items"] if i["id"] == item_id), None)
            if it is None:
                raise ListError(404, "That item is not on the list any more.", "Pull down to refresh.")
            src["items"] = [i for i in src["items"] if i["id"] != item_id]
            dup = any((it.get("library_id") and i.get("library_id") == it.get("library_id")) or
                      (it.get("url") and i.get("url") == it.get("url")) for i in dst["items"])
            if src is dst or not dup:
                dst["items"].append(it)
            self._save(lists)
            return it

    def order_items(self, list_id: str, ids: list[str]) -> None:
        with self._lock:
            lists = self._loaded()
            hit = self._find(lists, list_id)
            by_id = {i["id"]: i for i in hit["items"]}
            if len(ids) != len(set(ids)) or set(ids) != set(by_id):
                raise ListError(409, "The list changed while you were reordering it.",
                                "Pull down to refresh, then drag again. Nothing was changed.")
            hit["items"] = [by_id[i] for i in ids]
            self._save(lists)

    def item(self, list_id: str, item_id: str) -> dict[str, Any] | None:
        with self._lock:
            lists = self._load()
        lst = next((x for x in lists if x["id"] == list_id), None)
        return next((i for i in (lst or {}).get("items", []) if i["id"] == item_id), None)


def item_from_body(body: dict[str, Any], library: Any) -> dict[str, Any]:
    """What to store for `POST /v1/lists/{id}/items`: `{library_id}` or `{url, title?, thumbnail_url?}`."""
    lib_id = body.get("library_id")
    if lib_id is not None:
        entry = library.entry(lib_id) if isinstance(lib_id, str) else None
        if entry is None:
            raise ListError(404, "That model is not in your Library any more.", "Pull down to refresh the Library.")
        v = library.view(entry)
        if v.get("bookmark") and v.get("source_url"):
            # A Library BOOKMARK is a link: kept as the link, so it still says where to get the model.
            return {"kind": KIND_LINK, "url": v["source_url"], "title": v.get("name") or "",
                    "thumbnail_url": _web(v.get("thumbnail_url")), "site": site_of(v["source_url"]),
                    "library_id": entry["id"]}
        return {"kind": KIND_LIBRARY, "library_id": entry["id"]}
    url = _web(body.get("url"))
    if url is None:
        raise ListError(422, "Say which model: a Library model, or a web address.",
                        "Send library_id, or url (a MakerWorld or Printables page).")
    title = body.get("title") if isinstance(body.get("title"), str) else ""
    return {"kind": KIND_LINK, "url": url, "title": title.strip()[:MAX_TITLE] or site_of(url),
            "thumbnail_url": _web(body.get("thumbnail_url")), "site": site_of(url)}


def view(lists: list[dict[str, Any]], library: Any) -> list[dict[str, Any]]:
    """Every list as the apps read it. A Library item carries the model's CURRENT name, kind and path (so "Queue this"
    and the 3D view can use it), or `missing` when the model has gone from the Library."""
    by_id = {}
    try:
        for e in library.entries():
            by_id[e.get("id")] = e
    except Exception:                                     # noqa: BLE001 - lists still show, with what they stored
        by_id = {}
    out = []
    for lst in lists:
        items = []
        for it in lst["items"]:
            v: dict[str, Any] = {"id": it["id"], "kind": it.get("kind"), "added_at": it.get("added_at"),
                                 "picture_url": f"/v1/lists/{lst['id']}/items/{it['id']}/picture"}
            if it.get("kind") == KIND_LIBRARY:
                lib = by_id.get(it.get("library_id"))
                v["library_id"] = it.get("library_id")
                if lib is None:
                    v.update({"title": it.get("title") or "A model no longer in your Library", "missing": True,
                              "detail": "This model was removed from your Library. Remove it here too, or add it again."})
                else:
                    lv = library.view(lib)
                    v.update({"title": lv.get("name"), "detail": lv.get("detail"), "path": lv.get("path"),
                              "source_url": lv.get("source_url"), "missing": False})
            else:
                v.update({"title": it.get("title") or it.get("site") or "Saved link", "url": it.get("url"),
                          "site": it.get("site") or site_of(it.get("url") or ""), "missing": False,
                          "detail": f"A link to {it.get('site') or 'a site'}. Not downloaded yet.",
                          "library_id": it.get("library_id")})
            items.append(v)
        row = {"id": lst["id"], "name": lst.get("name") or DEFAULT_NAME, "default": bool(lst.get("default")),
               "items": items}
        out.append(row)
    return out
