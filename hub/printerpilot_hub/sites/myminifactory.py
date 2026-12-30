"""MyMiniFactory, natively: the documented API's addresses and the PURE parsers that turn each answer into the contract's shapes
(docs/HUB-API-CONTRACT.md, "Model sites, native"). After Thingiverse, "MyMiniFactory, the same way".

WHAT IS CALLED. `https://www.myminifactory.com/api/v2`, MyMiniFactory's PUBLISHED API (OpenAPI at
myminifactory.github.io/api-documentation/myminifactory-api.yaml, read):
  * reading (search, objects, files, comments, users, categories) takes an API key as the `key` query parameter.
    PrinterPilot holds ITS OWN key (`sites/keys.py`), registered by the owner on MyMiniFactory. A customer is never asked
    for one (signing in is all a customer does); with no key the site is listed with a plain `why_not` and opens on the web.
  * DOWNLOADS ARE NOT AVAILABLE WITH A KEY. The spec says of `File.download_url` and `Object.archive_download_url`:
    "Available ONLY with Oauth connected User. Not with API key." So the file comes from HIS OWN MyMiniFactory session:
    "Add" answers 403 with the model's page as `fallback_url`, the app opens it in its web view, he signs in and taps
    Download there, and the web view's existing download capture puts the file in the Library. Nothing here holds his
    password or a token of his. For the same reason the fit check cannot measure a model before he downloads it.
MEASURED from the Mac mini: a plain aiohttp client reaches /api/v2 (401 JSON "Authentication required" without a key, not a bot
check). Its robots.txt ends with a `User-agent: *` group that disallows `/api/`; the hub's keyed API calls are exempt by decision
(`service.ROBOTS_EXEMPT_KEYED_API`: an official API with an issued key, robots.txt applies to crawlers).

FIELD NAMES come from the published schema (Object, File, User, Image, License, Comment, Category). NOT YET CHECKED against
a live keyed answer (no key existed when this was written); every parser tolerates a missing field by leaving it out or
null, and none invents a count.

THREAT MODEL: accidents (a field renamed, a list absent, a number given as a string). Not a hostile site. The key travels in
the query string, so no URL built here is ever logged or returned: `service.py` adds the key at the moment of the call.
"""
from __future__ import annotations

import re
from typing import Any
from urllib.parse import quote

from .common import classify_licence, count, description_blocks, plain_text

SITE = "myminifactory"
TITLE = "MyMiniFactory"
WEB = "https://www.myminifactory.com"
API = WEB + "/api/v2"
IMAGE_HOSTS = ("myminifactory.com",)
ROBOTS = (WEB + "/robots.txt", ("/api/v2/",))
PAGE = 30

FEEDS = [("popular", "Popular"), ("newest", "Newest"), ("featured", "Featured")]
SEARCH_SORTS = [("relevant", "Relevance"), ("popularity", "Popular"), ("date", "Newest"), ("visits", "Most viewed")]
BROWSE_SORTS = [("popularity", "Popular"), ("date", "Newest"), ("visits", "Most viewed")]
_USERNAME = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")


def model_url(mid: Any) -> str:
    return f"{WEB}/object/{mid}"            # measured: redirects to /object/3d-print-<slug>-<id>


def designer_url(username: Any) -> str | None:
    return f"{WEB}/users/{quote(str(username))}" if username else None


def is_username(s: str) -> bool:
    return bool(_USERNAME.match(s or ""))


def search_path(words: str, *, page: int, sort: str, category: str = "", featured: bool = False) -> str:
    """`/search?...` for every listing. With no words the API lists everything in that order. `relevant` is our word for
    "no sort" (the API's default ranking for a query)."""
    q = f"/search?page={page}&per_page={PAGE}"
    if words.strip():
        q += f"&q={quote(words.strip())}"
    if sort and sort != "relevant":
        q += f"&sort={quote(sort)}&order=desc"
    if category.isdigit():
        q += f"&cat={category}"
    if featured:
        q += "&featured=1"
    return q


def _https_on_site(u: Any) -> str | None:
    if not isinstance(u, str) or not u.startswith("https://"):
        return None
    host = u[8:].split("/", 1)[0].lower()
    return u if host == "myminifactory.com" or host.endswith(".myminifactory.com") else None


def _image(im: Any) -> tuple[str | None, str | None]:
    """(large, thumb) from an Image `{original, standard, thumbnail: {url}}`."""
    if not isinstance(im, dict):
        return None, None

    def url(k: str) -> str | None:
        v = im.get(k)
        return _https_on_site(v.get("url")) if isinstance(v, dict) else None
    large = url("standard") or url("original") or url("thumbnail")
    return large, url("thumbnail") or large


def _primary(images: Any) -> dict[str, Any] | None:
    rows = [i for i in images or [] if isinstance(i, dict)]
    return next((i for i in rows if i.get("is_primary") is True), rows[0] if rows else None)


def _user(u: Any) -> dict[str, Any]:
    u = u if isinstance(u, dict) else {}
    username = str(u.get("username") or "")
    return {"id": username or None, "name": str(u.get("name") or username),
            "avatar": _https_on_site(u.get("avatar_thumbnail_url")) or _https_on_site(u.get("avatar_url")),
            "url": designer_url(username)}


def _licence_flags(raw: Any) -> dict[str, bool]:
    return {str(x.get("type")): x["value"] for x in raw or [] if isinstance(x, dict) and isinstance(x.get("value"), bool)}


def _paid(obj: dict[str, Any]) -> bool:
    return _licence_flags(obj.get("licenses")).get("store") is True


def card(raw: dict[str, Any]) -> dict[str, Any] | None:
    try:
        mid, title = str(int(raw["id"])), str(raw["name"]).strip()
    except (KeyError, TypeError, ValueError):
        return None
    if not title:
        return None
    _, thumb = _image(_primary(raw.get("images")))
    d = _user(raw.get("designer"))
    return {"site": SITE, "id": mid, "title": title, "url": _https_on_site(raw.get("url")) or model_url(mid), "image": thumb,
            "designer": {"id": d["id"], "name": d["name"], "avatar": d["avatar"]},
            "likes": count(raw.get("likes")), "downloads": None, "prints": None, "rating": None, "multicolour": None,
            "paid": _paid(raw), "badges": ["featured"] if raw.get("featured") is True else []}


def cards_from(data: Any, page: int) -> tuple[list[dict[str, Any]], str | None, int | None] | None:
    """`{total_count, items}` (search, a user's objects) -> (cards, next page, total)."""
    if not isinstance(data, dict) or not isinstance(data.get("items"), list):
        return None
    rows, total = data["items"], count(data.get("total_count"))
    cards = [c for c in (card(r) for r in rows if isinstance(r, dict)) if c]
    more = len(rows) >= PAGE and (total is None or page * PAGE < total)
    return cards, (str(page + 1) if more else None), total


def _file_kind(name: str) -> str:
    low = name.lower()
    for ext, k in ((".3mf", "3mf"), (".stl", "stl"), (".step", "step"), (".stp", "step"), (".gcode", "gcode")):
        if low.endswith(ext):
            return k
    return "other"


def model_page(obj: Any, files: Any, *, comments: list[dict[str, Any]] | None = None) -> dict[str, Any] | None:
    """`/objects/{id}` + `/objects/{id}/files` -> ModelPage. No print profiles; files are listed by name for him to see what
    is in it, but are fetched from his own MyMiniFactory session (see the module docstring), so `download` is "site"."""
    if not isinstance(obj, dict) or obj.get("id") is None:
        return None
    try:
        mid = str(int(obj["id"]))
    except (TypeError, ValueError):
        return None
    flags = _licence_flags(obj.get("licenses"))
    licence = classify_licence(obj.get("license"), name=str(obj.get("license") or "") or None,
                               exclude_commercial=flags.get("commercial-use") is False,
                               disallow_remixing=(not flags["remix"]) if "remix" in flags else None)
    images: list[dict[str, str]] = []
    rows = [i for i in obj.get("images") or [] if isinstance(i, dict)]
    rows.sort(key=lambda i: i.get("is_primary") is not True)
    for im in rows:
        big, small = _image(im)
        if big and all(big != x["url"] for x in images):
            images.append({"url": big, "thumb": small or big})
    out_files = []
    frows = files.get("items") if isinstance(files, dict) else None
    if not isinstance(frows, list):
        frows = obj.get("files") if isinstance(obj.get("files"), list) else []
    for f in frows:
        if not isinstance(f, dict) or f.get("id") is None:
            continue
        name = str(f.get("filename") or "")
        out_files.append({"id": f"file:{f['id']}", "name": name, "kind": _file_kind(name), "size": count(f.get("size")),
                          "download": "site"})
    cats = [str(c.get("name")) for c in obj.get("categories") or [] if isinstance(c, dict) and c.get("name")]
    tags = [str(t) for t in obj.get("tags") or [] if isinstance(t, str) and t]
    desc = description_blocks(obj.get("description_html"), IMAGE_HOSTS) or (
        [{"type": "p", "text": plain_text(obj.get("description"), 4000)}] if obj.get("description") else [])
    page_url = _https_on_site(obj.get("url")) or model_url(mid)
    return {"site": SITE, "id": mid, "title": str(obj.get("name") or "").strip(), "url": page_url,
            "images": images, "designer": _user(obj.get("designer")), "description": desc, "licence": licence,
            "stats": {"likes": count(obj.get("likes")), "downloads": None, "prints": None, "makes": None, "rating": None,
                      "ratings": None, "comments": None, "views": count(obj.get("views"))},
            "profiles": [], "files": out_files, "comments_preview": list(comments or [])[:3],
            "tags": tags or cats, "category": " / ".join(cats), "materials": [], "paid": _paid(obj), "stale": False,
            "source": {"site": SITE, "url": page_url, "id": mid}}


def comment(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict) or raw.get("id") is None:
        return None
    u = _user(raw.get("user"))
    imgs = [b for b in (_image(a)[0] for a in raw.get("attachments") or []) if b]
    return {"id": str(raw["id"]), "author": {"name": u["name"], "avatar": u["avatar"]}, "text": plain_text(raw.get("comment")),
            "rating": None, "is_make": raw.get("is_print") is True, "images": imgs,
            "created": str(raw.get("date_posted") or "") or None}


def comments_from(data: Any) -> list[dict[str, Any]] | None:
    rows = data.get("items") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        return None
    return [c for c in (comment(r) for r in rows) if c]


def designer_from(data: Any) -> dict[str, Any] | None:
    if not isinstance(data, dict) or not data.get("username"):
        return None
    d = _user(data)
    return {**d, "user_id": d["id"], "followers": count(data.get("followers")), "models_count": count(data.get("objects")),
            "bio": plain_text(data.get("bio"), 1000) or None}


def categories_from(data: Any) -> list[dict[str, str]] | None:
    rows = data.get("items") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        return None
    out = [{"id": str(c["id"]), "title": str(c["name"])} for c in rows
           if isinstance(c, dict) and c.get("id") is not None and c.get("name")]
    return out or None


# ---------------------------------------------------------------------------------------------- the service's paths
def default_order(words: bool, chip: str) -> str:
    return "relevant" if words else ("date" if chip == "newest" else "popularity")


def model_paths(mid: str) -> tuple[str, str]:
    return f"/objects/{mid}", f"/objects/{mid}/files"


def comments_path(mid: str, page: int) -> str:
    return f"/objects/{mid}/comments?page={page}&per_page=20"


def user_paths(username: str, page: int) -> tuple[str, str]:
    u = quote(username)
    return f"/users/{u}", f"/users/{u}/objects?page={page}&per_page={PAGE}"


def web_search(words: str) -> str:
    return f"{WEB}/search/?query={quote(words)}" if words else WEB
