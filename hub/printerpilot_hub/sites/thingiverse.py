"""Thingiverse, natively: the documented REST API's addresses and the PURE parsers that turn each answer into the contract's shapes
(docs/HUB-API-CONTRACT.md, "Model sites, native"). Thingiverse search and import "alongside the existing native MakerWorld and
Printables integration".

WHAT IS CALLED. `https://api.thingiverse.com`, Thingiverse's PUBLISHED developer API (OpenAPI spec at
www.thingiverse.com/swagger/docs/openapi.yaml, read). Unlike the other two sites, this is an official door:
  * every request needs a bearer token ("All API requests require authentication for now"). PrinterPilot holds ITS OWN
    app token (`sites/keys.py`), registered by the owner at thingiverse.com/apps/create. A customer is NEVER asked for one
    (signing in is all a customer does); with no token the site is listed with a plain `why_not` and opens on the web.
  * rate limit: 300 requests per 5 minutes. The courtesy pacing (1 s end-to-start) can never exceed it.
  * an unapproved app is limited to 10 users, which matches "own use now".
  * guidelines: show the licence and respect it (`classify_licence`, `allows_derivatives`), do not redistribute the files.
MEASURED from the Mac mini: a plain aiohttp client reaches api.thingiverse.com (401 JSON without a token, not a bot check) and its
robots.txt; curl gets a Cloudflare check on every host. robots.txt on api.thingiverse.com allows `/search/`, `/things/`,
`/users/`, `/categories` and `/files/` for `*`; cdn.thingiverse.com disallows everything but images, so model files are fetched
through the API's own tracked download (`/files/{id}/download`), never from the CDN directly.

FIELD NAMES come from the published schema (thing_schema, file_schema, user_summary_schema, comment_schema). NOT YET
CHECKED against a live authenticated answer (no token existed when this was written); every parser tolerates a missing
field by leaving it out or null, and none invents a count.

THREAT MODEL: accidents (a field renamed, a list absent, a number given as a string). Not a hostile site.
"""
from __future__ import annotations

import re
from typing import Any
from urllib.parse import quote

from .common import classify_licence, count, description_blocks, plain_text

SITE = "thingiverse"
TITLE = "Thingiverse"
WEB = "https://www.thingiverse.com"
API = "https://api.thingiverse.com"
IMAGE_HOSTS = ("cdn.thingiverse.com",)
DOWNLOAD_HOSTS = ("api.thingiverse.com",)
#: robots.txt is checked on the API host for every path family called.
ROBOTS = (API + "/robots.txt", ("/search/", "/things/", "/users/", "/categories", "/files/"))
PAGE = 30

FEEDS = [("popular", "Popular"), ("newest", "Newest"), ("featured", "Featured")]
SEARCH_SORTS = [("relevant", "Relevance"), ("popular", "Popular"), ("newest", "Newest"), ("makes", "Makes")]
BROWSE_SORTS = [("popular", "Popular"), ("newest", "Newest"), ("makes", "Makes")]
_USERNAME = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")


def model_url(mid: Any) -> str:
    return f"{WEB}/thing:{mid}"


def designer_url(username: Any) -> str | None:
    return f"{WEB}/{quote(str(username))}" if username else None


def is_username(s: str) -> bool:
    return bool(_USERNAME.match(s or ""))


def search_path(words: str, *, page: int, sort: str, category: str = "", featured: bool = False) -> str:
    """`/search/{term}/?type=things...`: ONE shape for every listing (a search, a feed, a category), so one parser reads all
    of them. An empty term is allowed by the spec ("term ... required: false") and lists everything in that order."""
    q = f"?type=things&page={page}&per_page={PAGE}&sort={quote(sort)}"
    if category.isdigit():
        q += f"&category_id={category}"
    if featured:
        q += "&is_featured=1"
    term = quote(words.strip(), safe="") if words.strip() else ""
    return f"/search/{term}/{q}" if term else f"/search/{q}"


def _image(im: Any) -> tuple[str | None, str | None]:
    """(large, thumb) https addresses on the CDN from an image summary, or (None, None)."""
    if not isinstance(im, dict):
        return None, None
    sizes = [s for s in im.get("sizes") or [] if isinstance(s, dict) and isinstance(s.get("url"), str)]

    ok = lambda u: u if isinstance(u, str) and u.startswith("https://cdn.thingiverse.com/") else None   # noqa: E731

    def pick(*wants: tuple[str, str]) -> str | None:
        """The first wanted size whose address is on the CDN. Measured: some sizes point elsewhere, and taking the first
        size regardless (then refusing it) left real model pages with no pictures at all."""
        for kind, size in wants:
            u = next((ok(s["url"]) for s in sizes if s.get("type") == kind and s.get("size") == size and ok(s["url"])), None)
            if u:
                return u
        return None
    large = pick(("display", "large"), ("preview", "large"), ("preview", "featured")) or ok(im.get("url"))
    thumb = pick(("thumb", "large"), ("preview", "medium"), ("thumb", "medium")) or large
    return large, thumb


def _user(u: Any) -> dict[str, Any]:
    u = u if isinstance(u, dict) else {}
    name = str(u.get("name") or "")
    shown = " ".join(x for x in (u.get("first_name"), u.get("last_name")) if isinstance(x, str) and x.strip()).strip()
    avatar = u.get("thumbnail") if isinstance(u.get("thumbnail"), str) and u["thumbnail"].startswith("https://") else None
    # The designer route takes the USERNAME (`/users/{username}`), so that is the id.
    return {"id": name or None, "name": name or shown, "avatar": avatar, "url": designer_url(name)}


def card(raw: dict[str, Any]) -> dict[str, Any] | None:
    try:
        mid, title = str(int(raw["id"])), str(raw["name"]).strip()
    except (KeyError, TypeError, ValueError):
        return None
    if not title:
        return None
    _, thumb = _image(raw.get("default_image"))
    if thumb is None and isinstance(raw.get("thumbnail"), str) and raw["thumbnail"].startswith("https://cdn.thingiverse.com/"):
        thumb = raw["thumbnail"]
    d = _user(raw.get("creator"))
    return {"site": SITE, "id": mid, "title": title, "url": model_url(mid), "image": thumb,
            "designer": {"id": d["id"], "name": d["name"], "avatar": d["avatar"]},
            "likes": count(raw.get("like_count")), "downloads": count(raw.get("download_count")), "prints": None,
            "rating": None, "multicolour": None, "paid": False,
            "badges": ["featured"] if raw.get("is_featured") is True else []}


def cards_from(data: Any, page: int) -> tuple[list[dict[str, Any]], str | None, int | None] | None:
    """A search answer `{total, hits}` (or a bare list, which `/users/{u}/things` gives) -> (cards, next page, total)."""
    if isinstance(data, dict) and isinstance(data.get("hits"), list):
        rows, total = data["hits"], count(data.get("total"))
    elif isinstance(data, dict) and isinstance(data.get("items"), list):    # a bare list, wrapped by the transport
        rows, total = data["items"], None
    else:
        return None
    cards = [c for c in (card(r) for r in rows if isinstance(r, dict)) if c]
    more = len(rows) >= PAGE and (total is None or page * PAGE < total)
    return cards, (str(page + 1) if more else None), total


def _file_kind(name: str) -> str:
    low = name.lower()
    for ext, k in ((".3mf", "3mf"), (".stl", "stl"), (".step", "step"), (".stp", "step"), (".gcode", "gcode"),
                   (".bgcode", "gcode")):
        if low.endswith(ext):
            return k
    return "other"


def model_page(thing: Any, files: Any, *, comments: list[dict[str, Any]] | None = None) -> dict[str, Any] | None:
    """`/things/{id}` + `/things/{id}/files` -> ModelPage. Thingiverse has no print profiles: `profiles` is empty and every
    file is listed under `files` (mostly STL, which PrinterPilot slices)."""
    if not isinstance(thing, dict) or thing.get("id") is None:
        return None
    try:
        mid = str(int(thing["id"]))
    except (TypeError, ValueError):
        return None
    allows = thing.get("allows_derivatives")
    licence = classify_licence(thing.get("license"), name=str(thing.get("license") or "") or None,
                               disallow_remixing=(not allows) if isinstance(allows, bool) else None)
    images: list[dict[str, str]] = []

    def add_image(im: Any) -> None:
        big, small = _image(im)
        if big and all(big != x["url"] for x in images):
            images.append({"url": big, "thumb": small or big})
    add_image(thing.get("default_image"))
    out_files = []
    rows = files.get("items") if isinstance(files, dict) else files
    for f in rows if isinstance(rows, list) else []:
        if not isinstance(f, dict) or f.get("id") is None:
            continue
        name = str(f.get("name") or "")
        out_files.append({"id": f"file:{f['id']}", "name": name, "kind": _file_kind(name), "size": count(f.get("size"))})
        add_image(f.get("default_image"))
    tags = [str(t.get("name")) for t in thing.get("tags") or [] if isinstance(t, dict) and t.get("name")]
    desc = description_blocks(thing.get("description_html"), IMAGE_HOSTS) or (
        [{"type": "p", "text": plain_text(thing.get("description"), 4000)}] if thing.get("description") else [])
    return {"site": SITE, "id": mid, "title": str(thing.get("name") or "").strip(), "url": model_url(mid),
            "images": images, "designer": _user(thing.get("creator")),
            "description": desc, "licence": licence,
            "stats": {"likes": count(thing.get("like_count")), "downloads": count(thing.get("download_count")), "prints": None,
                      "makes": count(thing.get("make_count")), "rating": None, "ratings": None,
                      "comments": count(thing.get("comment_count"))},
            "profiles": [], "files": out_files, "comments_preview": list(comments or [])[:3],
            "tags": tags, "category": "", "materials": [], "paid": False, "stale": False,
            "source": {"site": SITE, "url": model_url(mid), "id": mid}}


def comment(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict) or raw.get("id") is None or raw.get("is_deleted"):
        return None
    u = _user(raw.get("user"))
    text = plain_text(raw.get("body_html")) if raw.get("body_html") else plain_text(raw.get("body"))
    return {"id": str(raw["id"]), "author": {"name": u["name"], "avatar": u["avatar"]}, "text": text, "rating": None,
            "is_make": False, "images": [], "created": str(raw.get("added") or "") or None}


def comments_from(data: Any) -> list[dict[str, Any]] | None:
    rows = data.get("items") if isinstance(data, dict) else data
    if not isinstance(rows, list):
        return None
    return [c for c in (comment(r) for r in rows) if c]


def designer_from(data: Any) -> dict[str, Any] | None:
    if not isinstance(data, dict) or not data.get("name"):
        return None
    d = _user(data)
    return {**d, "user_id": str(data.get("id")) if data.get("id") is not None else None,
            "followers": count(data.get("count_of_followers")), "models_count": count(data.get("count_of_designs")),
            "bio": plain_text(data.get("bio_html") or data.get("bio"), 1000) or None}


def categories_from(data: Any) -> list[dict[str, str]] | None:
    rows = data.get("items") if isinstance(data, dict) else data
    if not isinstance(rows, list):
        return None
    out = []
    for c in rows:
        if isinstance(c, dict) and c.get("name"):
            cid = c.get("id")
            if cid is None:
                continue
            out.append({"id": str(cid), "title": str(c["name"])})
    return out or None


# ---------------------------------------------------------------------------------------------- the service's paths
def default_order(words: bool, chip: str) -> str:
    return "relevant" if words else ("newest" if chip == "newest" else "popular")


def model_paths(mid: str) -> tuple[str, str]:
    return f"/things/{mid}", f"/things/{mid}/files"


def comments_path(mid: str, page: int) -> str:
    return f"/things/{mid}/root-comments?page={page}&per_page=20"


def user_paths(username: str, page: int) -> tuple[str, str]:
    u = quote(username)
    return f"/users/{u}", f"/users/{u}/things?page={page}&per_page={PAGE}"


def web_search(words: str) -> str:
    return f"{WEB}/search?q={quote(words)}&type=things" if words else WEB
