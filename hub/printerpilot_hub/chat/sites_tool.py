"""MakerWorld, Printables, Thingiverse and MyMiniFactory, and the Library, from the conversation: search, read a model's page, add it to the Library.

AN ADAPTER, NOTHING MORE. Every call goes through the hub's one ``SitesService`` -- the object behind the Find screens
(``GET /v1/sites/{site}/models``, ``.../{id}``, ``POST .../{id}/add``) -- so the chat inherits its politeness (one
request a second, a daily cap, robots honoured), its cache and its host allowlist for downloads. Adding uses the same
``LibraryStore.add`` the share sheet uses. Nothing here talks to a site directly.

ADDING NEVER SLICES AND NEVER PRINTS. ``SitesService.add`` downloads one file into the Library; that is reversible (the
Library row can be deleted), so it runs without a card (the card bar).

MAKERWORLD DOWNLOADS GO THROUGH THE CUSTOMER'S OWN SIGNED-IN APP. MakerWorld only hands a file to a signed-in browser session,
which the hub does not have, so ``add`` raises ``FetchViaClient`` there. The tool no longer bounces that back to the customer: it
hands the one request to a connected PrinterPilot app (``sites/client_fetch.py``), which makes it in its own MakerWorld session,
reads the signed link out of the answer and calls ``add`` again with it, so the hub downloads the file through its usual host
allowlist. No password is seen or stored; a sign-in or bot check the site asks for is said in words, never answered. When no
signed-in app is reachable it says so plainly, with the page link.

NO PRINTER IS REACHED: no driver import, no ``ctx.executor``.
"""
from __future__ import annotations

import logging
from typing import Any

import json

from ..sites.client_fetch import NoAnswer, NoClient
from ..sites.service import FetchViaClient, SiteRefused
from .tools import ChatTool, ChatToolContext, ChatToolResult, register

log = logging.getLogger("printerpilot.chat.sites")

SITES = ("makerworld", "printables", "thingiverse", "myminifactory")
MAX_RESULTS = 8


def _named_site(want: Any) -> str | None:
    """The site the conversation named, when it is one of `SITES`."""
    key = str(want or "").strip().lower()
    return key if key in SITES else None


def _site_err(e: Exception) -> ChatToolResult:
    if isinstance(e, FetchViaClient):
        url = e.payload.get("fallback_url") or ""
        return ChatToolResult(False, f"{e.payload.get('reason') or e} The hub cannot do this one on its own. Tell the "
                                     f"customer to open it in the app (Find) or on the site: {url}",
                              {"open_in_app": url})
    if isinstance(e, SiteRefused):
        return ChatToolResult(False, f"{e.reason} {e.fix}".strip() + (f" Page: {e.fallback_url}" if e.fallback_url else ""))
    return ChatToolResult(False, f"The site could not be reached just now ({type(e).__name__}). Say so; do not invent results.")


def _sites(ctx: ChatToolContext) -> Any:
    return ctx.sites


def _slim_card(c: dict[str, Any]) -> dict[str, Any]:
    keep = ("site", "id", "title", "url", "likes", "downloads", "rating", "multicolour", "paid")
    out = {k: c.get(k) for k in keep if c.get(k) is not None}
    d = c.get("designer") or {}
    if d.get("name"):
        out["designer"] = d["name"]
    if c.get("fits") is not None:
        out["fits"] = c.get("fits")
    return out


async def _search(ctx: ChatToolContext, args: dict[str, Any]) -> ChatToolResult:
    svc = _sites(ctx)
    if svc is None:
        return ChatToolResult(False, "Model search is not available in this conversation.")
    q = str(args.get("query") or "").strip()
    if not q:
        return ChatToolResult(False, "query is required: the words to search for.")
    named = _named_site(args.get("site"))
    sites = (named,) if named else tuple(s for s in SITES if s in svc.site_ids())       # a site switched off is not asked
    if not sites:
        return ChatToolResult(False, "Every model site is switched off on this hub.")
    n = max(1, min(int(args.get("limit") or MAX_RESULTS), 20))
    found: dict[str, Any] = {}
    notes: list[str] = []
    for s in sites:
        try:
            page = await svc.models(s, {"q": q})
        except (SiteRefused, FetchViaClient) as e:
            notes.append(f"{s}: {_site_err(e).message}")
            continue
        except Exception as e:                       # one site down must not hide the other's results
            log.warning("chat site search %s failed: %s", s, type(e).__name__)
            notes.append(f"{s}: could not be reached ({type(e).__name__}).")
            continue
        found[s] = [_slim_card(c) for c in (page.get("items") or [])[:n]]
    if not found:
        return ChatToolResult(False, "No site could be searched. " + " ".join(notes))
    total = sum(len(v) for v in found.values())
    msg = f"{total} result(s) for {q!r}." + (" " + " ".join(notes) if notes else "")
    return ChatToolResult(True, msg, {"results": found})


def _summary_of_page(p: dict[str, Any]) -> dict[str, Any]:
    desc = " ".join(str(b.get("text") or "") for b in (p.get("description") or []) if isinstance(b, dict))[:1500]
    return {"site": p.get("site"), "id": p.get("id"), "title": p.get("title"), "url": p.get("url"),
            "designer": (p.get("designer") or {}).get("name"), "licence": p.get("licence"), "stats": p.get("stats"),
            "description": desc, "tags": p.get("tags"), "materials": p.get("materials"),
            "files": [{k: f.get(k) for k in ("id", "name", "kind", "size")} for f in (p.get("files") or [])[:30]],
            "profiles": [{k: x.get(k) for k in ("id", "title", "printer", "nozzle_mm", "seconds", "grams", "plates")}
                         for x in (p.get("profiles") or [])[:20]]}


async def _details(ctx: ChatToolContext, args: dict[str, Any]) -> ChatToolResult:
    svc = _sites(ctx)
    if svc is None:
        return ChatToolResult(False, "Model search is not available in this conversation.")
    site, mid = _named_site(args.get("site")), str(args.get("model_id") or "").strip()
    if site is None:
        return ChatToolResult(False, f"site must be one of {', '.join(SITES)}.")
    try:
        page = await svc.model(site, mid)
    except Exception as e:
        return _site_err(e)
    return ChatToolResult(True, f"{page.get('title')} on {site}.", _summary_of_page(page))


async def _add(ctx: ChatToolContext, args: dict[str, Any]) -> ChatToolResult:
    svc, lib = _sites(ctx), ctx.library
    if svc is None or lib is None:
        return ChatToolResult(False, "Adding to the Library is not available in this conversation.")
    site, mid = _named_site(args.get("site")), str(args.get("model_id") or "").strip()
    if site is None:
        return ChatToolResult(False, f"site must be one of {', '.join(SITES)}.")
    body: dict[str, Any] = {}
    if args.get("file_id"):
        body["file_id"] = str(args["file_id"])
    if args.get("profile_id"):
        body["profile_id"] = str(args["profile_id"])
    try:
        view, created = await svc.add(site, mid, body, lib)
    except FetchViaClient as e:
        got = await _via_app(svc, e)
        if isinstance(got, ChatToolResult):
            return got
        try:
            view, created = await svc.add(site, mid, {**body, "download_url": got}, lib)
        except Exception as e2:
            return _site_err(e2)
    except Exception as e:
        return _site_err(e)
    name = view.get("name") or "the model"
    head = f"Added {name} to the Library." if created else f"{name} was already in the Library."
    return ChatToolResult(True, head + " Nothing was sliced or sent to a printer.",
                          {"library_id": view.get("id"), "name": name, "path": view.get("path"), "created": created})


def _needs_person(answer: dict[str, Any]) -> bool:
    """A 401/403, or an answer that is not data (a sign-in page, a bot check): the site wants a PERSON, never this code."""
    if answer.get("status") in (401, 403):
        return True
    return answer.get("status") == 200 and "json" not in str(answer.get("type") or "").lower() and \
        not str(answer.get("text") or "").lstrip().startswith(("{", "["))


async def _via_app(svc: Any, e: FetchViaClient) -> str | ChatToolResult:
    """The signed download link for a `FetchViaClient` download, fetched by a connected app in the customer's own session.
    Returns the link, or a ChatToolResult saying in words why not (no app, signed out, a bot check, no file)."""
    p = e.payload
    call, url = p.get("fetch_via_client") or {}, p.get("fallback_url") or ""
    site = str(call.get("site") or "")
    title = {"makerworld": "MakerWorld"}.get(site, site or "The site")
    broker = getattr(svc, "client_fetch", None)
    if p.get("kind") != "download" or broker is None or site != "makerworld":
        return _site_err(e)
    try:
        answer = await broker.request(call)
    except NoClient:
        return ChatToolResult(False, f"{title} only gives files to a signed-in account, and no PrinterPilot app signed in to "
                                     f"{title} is open right now (the Mac app on the hub's computer does it). Say that plainly: "
                                     f"open PrinterPilot on the Mac, then ask again, or add it from the page: {url}",
                              {"open_in_app": url, "needs": "signed_in_app"})
    except NoAnswer:
        return ChatToolResult(False, f"The PrinterPilot app took the {title} download but did not answer in time. Nothing was "
                                     f"added. Try once more; if it happens again, add it from the page: {url}", {"open_in_app": url})
    if answer.get("error") or not answer.get("status"):
        return ChatToolResult(False, f"The PrinterPilot app could not reach {title}: {answer.get('error') or 'no answer'}. "
                                     f"Nothing was added.", {"open_in_app": url})
    if _needs_person(answer):
        return ChatToolResult(False, f"{title} wants the customer signed in (or is showing a check only a person can answer) "
                                     f"before it gives this file. Tell them: in the PrinterPilot Mac app, open {title} and sign "
                                     f"in once, then ask again. Nothing was added. Page: {url}",
                              {"open_in_app": url, "needs": "sign_in"})
    try:
        raw = json.loads(str(answer.get("text") or ""))
    except ValueError:
        raw = None
    if raw is None or not 200 <= int(answer.get("status") or 0) < 300:
        return ChatToolResult(False, f"{title} answered the download with an error ({answer.get('status')}). Nothing was added. "
                                     f"Page: {url}", {"open_in_app": url})
    try:
        link = (await svc.normalise(site, "download", raw, p.get("context") or {})).get("download_url")
    except Exception as e2:
        return _site_err(e2)
    if not isinstance(link, str) or not link.startswith("https://"):
        return ChatToolResult(False, f"{title} did not give a file for that print profile. Nothing was added. Page: {url}",
                              {"open_in_app": url})
    return link


async def _library(ctx: ChatToolContext, args: dict[str, Any]) -> ChatToolResult:
    lib = ctx.library
    if lib is None:
        return ChatToolResult(False, "The Library is not available in this conversation.")
    try:
        models = lib.list_models()
    except Exception as e:
        return ChatToolResult(False, f"The Library could not be read just now ({type(e).__name__}).")
    q = str(args.get("query") or "").strip().lower()
    if q:
        models = [m for m in models if q in str(m.get("name", "")).lower()]
    rows = [{k: m.get(k) for k in ("id", "name", "path", "source_url", "kind", "bookmark") if m.get(k) is not None}
            for m in models[:100]]
    return ChatToolResult(True, f"{len(models)} model(s) in the Library" + (f" matching {q!r}." if q else "."),
                          {"models": rows, "shown": len(rows)})


_S = {"type": "string"}
SEARCH_MODELS = ChatTool(
    "search_models",
    "Search MakerWorld, Printables, Thingiverse and MyMiniFactory for 3D models to print. Give the words; optionally site "
    "(makerworld, printables, thingiverse or myminifactory). Every result names its site. Returns titles, ids, links and popularity. Use find_model_details for one model's files and licence.",
    {"type": "object", "properties": {"query": _S, "site": _S, "limit": {"type": "integer"}}, "required": ["query"]},
    _search)
MODEL_DETAILS = ChatTool(
    "find_model_details",
    "Read one model's page on MakerWorld, Printables, Thingiverse or MyMiniFactory: description, licence, designer, its "
    "files (Printables, Thingiverse, MyMiniFactory) and print profiles (MakerWorld), with the ids add_model_to_library takes.",
    {"type": "object", "properties": {"site": _S, "model_id": _S}, "required": ["site", "model_id"]}, _details)
ADD_MODEL = ChatTool(
    "add_model_to_library",
    "Download a model into the customer's Library (and so their PrinterPilot folder). Give a file_id (Printables, "
    "Thingiverse; otherwise the first STL/3MF) or profile_id (MakerWorld). It slices nothing and prints nothing. "
    "MakerWorld downloads are fetched through the customer's own signed-in PrinterPilot app automatically and can take up to "
    "a minute or two. If it says no signed-in app is open, or that MakerWorld wants them signed in, tell them exactly that. "
    "MyMiniFactory files need the customer's own sign-in on its site: give them the link to the page.",
    {"type": "object", "properties": {"site": _S, "model_id": _S, "file_id": _S, "profile_id": _S},
     "required": ["site", "model_id"]}, _add)
LIST_LIBRARY = ChatTool(
    "list_library",
    "List the models in the customer's Library, optionally filtered by words in the name. Each has a path on the hub "
    "that slice_model can use.",
    {"type": "object", "properties": {"query": _S}}, _library)

for _t in (SEARCH_MODELS, MODEL_DETAILS, ADD_MODEL, LIST_LIBRARY):
    register(_t)
