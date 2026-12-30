"""MakerWorld, natively: the paths the hub asks for and the PURE parsers that turn each answer into the contract's shapes
(docs/HUB-API-CONTRACT.md, "Model sites, native").

WHAT IS CALLED, all under `https://makerworld.com/api/v1`, the paths makerworld.com's own pages call (read from its
JavaScript and checked live from the Mac mini). It is not a published API.
  * `design-service/design/{id}`: answers a PLAIN client with an honest User-Agent (200 JSON). The only one that does.
  * everything else answers a plain client with a Cloudflare challenge, so it goes through a browser a PERSON cleared:
    `search-service/select/design2` (lists and search; `categories=<id>` for a category, `orderBy=`, and the filters
    named in `FILTER_PARAMS`), `comment-service/commentandrating?designId=&limit=&offset=` (comments and ratings
    together, paged by `offset`), `design-service/published/{uid}/design?offset=&limit=` (a designer's models) and
    `user-service/user/profile/{uid}` (the profile; a HANDLE there is a 400, measured, so it is the numeric uid).
  * downloads: `design-service/instance/{id}/f3mf?type=download` needs the person's sign-in (unsigned: 403 "Please log
    in to download models."), so the hub never calls it; the client does, in its own session.

The search filter schema (sorts, printers, nozzle, colour, time, weight, licence, tag) is MakerWorld's own
`searchConfig` from the `__NEXT_DATA__` of https://makerworld.com/en/search/models, recorded. Its printer list is
Bambu Lab's plus some others, with NO Sovol and NO Snapmaker. The categories are its `categoryTree` from
https://makerworld.com/en/3d-models, same day; it contains no "Laser & Cut" (that lives under a separate 2D section),
and the parser drops one by name anyway in case it appears.

THREAT MODEL: accidents (a field renamed, a list absent, a number given as a string). Every parser tolerates a missing
field by leaving it out or null; none invents a count.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlencode

from ..search_index.makerworld import ORIGIN, THUMB_SUFFIX
from .common import classify_licence, count, description_blocks, num, plain_text

SITE = "makerworld"
TITLE = "MakerWorld"
WEB = ORIGIN + "/en"
API = "/api/v1"
DETAIL = API + "/design-service/design/"
LIST = API + "/search-service/select/design2"
COMMENTS = API + "/comment-service/commentandrating"
PUBLISHED = API + "/design-service/published/{uid}/design"
PROFILE = API + "/user-service/user/profile/{uid}"
F3MF = API + "/design-service/instance/{iid}/f3mf?type=download"
#: Read from MakerWorld's own page scripts, not guessed. `collections` is the site's `listlite` (the list its "add to
#: collection" dialog shows: each folder with `id`, `title`, `designCnt`, `status`, `isDefault`). It was `favorites/v2/like`
#: before, which is the LIKED DESIGNS list, so "Collections" showed models or nothing. A folder's models are
#: `COLLECTION_DESIGNS` (the site's `/favorites/{id}/designs`, answering `{total, hits}`). The shape of a signed-in answer was
#: first seen live through a signed-in Chrome on the Mini: listlite is `{total, hits: [{id, title, titleTranslated, status,
#: cover, designCover: [urls], isDefault, designCnt}], default: {same}}` and a folder's designs are `{total, hits: [{id,
#: title, cover, slug, ...}]}` (fixtures in tests/test_lists_import.py). Parsing stays tolerant and logs.
MINE = {"likes": API + "/design-service/my/design/like", "downloads": API + "/design-service/my/favorites/download/designs",
        "collections": API + "/design-service/my/favorites/listlite"}
COLLECTION_DESIGNS = API + "/design-service/favorites/{cid}/designs"
IMAGE_HOSTS = ("makerworld.bblmw.com", "public-cdn.bblmw.com", "public-cdn.bambulab.com")
GALLERY_SUFFIX = "?x-oss-process=image/resize,w_1200/format,webp"
PAGE = 20
#: Robots path families: the hub reads robots.txt for each before its first call of a day (see the contract).
PATH_FAMILIES = (API + "/design-service/", API + "/search-service/", API + "/comment-service/", API + "/user-service/")

SORTS = [("hotScore", "Trending"), ("boosts", "Boosts"), ("newUploads", "Newest"), ("downloadCount", "Downloads"),
         ("likeCount", "Likes"), ("random", "Random")]
SEARCH_SORTS = [("score", "Relevance")] + SORTS[:-1]

#: The site's top-level categories in the order the apps show them, ids from its own `categoryTree`.
CATEGORIES = [("400", "Household", "household"), ("800", "Toys & Games", "toys-and-games"), ("700", "Tools", "tools"),
              ("300", "Hobby & DIY", "hobby-and-diy"), ("900", "3D Printer", "3d-printer"), ("100", "Art", "art"),
              ("600", "Miniatures", "miniatures"), ("1000", "Props & Cosplays", "props-and-cosplays"),
              ("200", "Fashion", "fashion"), ("2000", "Generative 3D Model", "generative-3d-model"),
              ("500", "Education", "education")]
EXCLUDED_CATEGORIES = {"laser & cut", "laser and cut", "laser"}

_CONFIG_FILE = Path(__file__).with_name("makerworld_searchconfig.json")


def search_config() -> dict[str, Any]:
    """MakerWorld's own filter schema, recorded from the site (see the module doc)."""
    try:
        return json.loads(_CONFIG_FILE.read_text())
    except (OSError, ValueError):
        return {}


def bambu_printers(config: dict[str, Any] | None = None) -> list[dict[str, str]]:
    """`[{"code": "N2S", "name": "A1"}, ...]`: the printers MakerWorld's printer filter offers in its Bambu group."""
    cfg = config if config is not None else search_config()
    out = []
    for f in ((cfg.get("filter") or {}).get("design") or []):
        for ch in f.get("children") or []:
            if ch.get("name") == "devModelNames":
                for o in ch.get("option") or []:
                    if isinstance(o, dict) and o.get("value") and o.get("displayName") and str(o.get("group") or "") == "Bambu":
                        out.append({"code": str(o["value"]), "name": str(o["displayName"])})
    return out


def model_url(mid: Any, slug: Any = "") -> str:
    return f"{WEB}/models/{mid}" + (f"-{slug}" if slug else "")


def sized(url: Any, suffix: str = THUMB_SUFFIX) -> str | None:
    u = str(url or "")
    if not u.startswith("https://"):
        return None
    return u if "?" in u else u + suffix


def _designer(c: Any) -> dict[str, Any]:
    c = c if isinstance(c, dict) else {}
    uid = c.get("uid")
    handle = str(c.get("handle") or "")
    return {"id": str(uid) if uid else None, "name": str(c.get("name") or ""),
            "avatar": c.get("avatar") if isinstance(c.get("avatar"), str) and c["avatar"].startswith("https://") else None,
            "url": f"{WEB}/@{handle}" if handle else None}


def card(h: dict[str, Any]) -> dict[str, Any] | None:
    try:
        mid, title = str(h["id"]), str(h.get("titleTranslated") or h["title"]).strip()
    except (KeyError, TypeError):
        return None
    if not mid or not title:
        return None
    d = _designer(h.get("designCreator"))
    badges = [b for b, on in (("featured", h.get("isStaffPicked")), ("exclusive", h.get("isExclusive")),
                              ("official", h.get("is_official") or h.get("isOfficial"))) if on]
    paid = bool((h.get("paidSetting") or {}).get("isPaid")) if isinstance(h.get("paidSetting"), dict) else False
    return {"site": SITE, "id": mid, "title": title, "url": model_url(mid, h.get("slug")),
            "image": sized(h.get("cover") or h.get("coverUrl")),
            "designer": {"id": d["id"], "name": d["name"], "avatar": d["avatar"]},
            "likes": count(h.get("likeCount")), "downloads": count(h.get("downloadCount")), "prints": count(h.get("printCount")),
            "rating": None, "multicolour": None, "paid": paid, "badges": badges}


def cards_from(data: Any, offset: int = 0, page: int = PAGE) -> tuple[list[dict[str, Any]], str | None, int | None] | None:
    """A `design2` or `published/.../design` or `my/...` answer -> (cards, next cursor, total). None when it is neither."""
    if not isinstance(data, dict):
        return None
    hits = data.get("hits")
    if hits is None and isinstance(data.get("list"), list):
        hits = data["list"]
    if not isinstance(hits, list):
        return None
    cards = [c for c in (card(h) for h in hits if isinstance(h, dict)) if c]
    total = count(data.get("total"))
    nxt = offset + len(hits)
    more = len(hits) >= page and (total is None or nxt < total)
    return cards, (str(nxt) if more else None), total


def _cover_of(row: dict[str, Any]) -> str | None:
    for key in ("cover", "coverUrl", "coverImage", "thumbnail", "image"):
        got = sized(row.get(key))
        if got:
            return got
    for key in ("designCover", "coverUrls", "covers", "images"):        # `designCover`: listlite, seen live
        seq = row.get(key)
        if isinstance(seq, list):
            for e in seq:
                url = e if isinstance(e, str) else ((e.get("url") or e.get("coverUrl")) if isinstance(e, dict) else None)
                got = sized(url)
                if got:
                    return got
    return None


def collection_row(h: dict[str, Any]) -> dict[str, Any] | None:
    """One of the person's collection folders: `{id, title, count, image, private}`. None for a row that is a MODEL (it has a
    designer and no design count) or has no id or name."""
    if "designCreator" in h and "designCnt" not in h:
        return None
    cid = h.get("id")
    title = str(h.get("titleTranslated") or h.get("title") or h.get("name") or "").strip()
    if cid in (None, "") or isinstance(cid, bool) or not title:
        return None
    n = count(h.get("designCnt") if h.get("designCnt") is not None else h.get("designCount"))
    private = True if (h.get("status") == 2 or h.get("isPrivate") is True) else None
    return {"id": str(cid), "title": title, "count": n, "image": _cover_of(h), "private": private}


def collections_from(data: Any) -> list[dict[str, Any]] | None:
    """The `listlite` answer -> folders. None when the answer is not a list of folders at all."""
    rows: Any = data
    if isinstance(data, dict):
        rows = next((data[k] for k in ("hits", "list", "favorites", "items") if isinstance(data.get(k), list)), None)
    if not isinstance(rows, list):
        return None
    raw = [r for r in rows if isinstance(r, dict)]
    out = [c for c in (collection_row(r) for r in raw) if c]
    if raw and not out:
        return None
    return out


def rows_in(data: Any) -> list[dict[str, Any]]:
    """The raw rows of a listing answer, whatever they turn out to be (so a caller can tell "an empty list" from "rows that
    are not models"). `[]` when the answer has no list at all."""
    if not isinstance(data, dict):
        return []
    hits = data.get("hits")
    if hits is None:
        hits = data.get("list")
    return [h for h in hits if isinstance(h, dict)] if isinstance(hits, list) else []


def _profile(i: dict[str, Any], *, design_creator: str) -> dict[str, Any]:
    mi = ((i.get("extention") or {}).get("modelInfo") or {}) if isinstance(i.get("extention"), dict) else {}
    compat = mi.get("compatibility") if isinstance(mi.get("compatibility"), dict) else {}
    others = [o for o in mi.get("otherCompatibility") or [] if isinstance(o, dict)]
    plates = mi.get("plates")
    secs = num(i.get("prediction"))
    colours = [{"material": str(f.get("type") or "") or None, "colour": str(f.get("color") or "") or None}
               for f in i.get("instanceFilaments") or [] if isinstance(f, dict)]
    row: dict[str, Any] = {
        "id": str(i.get("id")), "title": str(i.get("titleTranslated") or i.get("title") or ""),
        "printer": str(compat.get("devProductName") or "") or None, "nozzle_mm": num(compat.get("nozzleDiameter")),
        "also_for": [str(o.get("devProductName")) for o in others if o.get("devProductName")],
        "seconds": int(secs) if secs else None, "grams": num(i.get("weight")) or None,
        "plates": len(plates) if isinstance(plates, list) else None, "colours": colours,
        "needs_ams": i.get("needAms") if isinstance(i.get("needAms"), bool) else None,
        "matches": {"printer_id": None, "filament": None},
        "downloads": count(i.get("downloadCount")), "prints": count(i.get("printCount")),
    }
    by = str(((i.get("instanceCreator") or {}).get("name")) or "").strip()
    for p in i.get("pictures") or []:
        if isinstance(p, dict) and p.get("isRealLifePhoto") == 1 and by:
            u = sized(p.get("url"))
            if u and u.startswith("https://makerworld.bblmw.com/"):
                # THE CONTRACT'S SHAPE: `photo` is the picture's address, a string, as Snapmaker's rows and both apps read it. It was
                # an object {url, by} and every iPhone build failed to decode the WHOLE model page whenever one profile had a
                # real-life photo (938881). Who took it is its own field.
                row["photo"] = u
                row["photo_by"] = by
                break
    if by and by != design_creator:
        row["by"] = by
    return row


def model_page(d: Any, *, comments: list[dict[str, Any]] | None = None) -> dict[str, Any] | None:
    """A `design/{id}` answer -> ModelPage. Each instance is a print profile; each profile downloads as its own 3MF."""
    if not isinstance(d, dict) or d.get("id") is None or not isinstance(d.get("instances", []), list):
        return None
    mid = str(d["id"])
    insts = [i for i in d.get("instances") or [] if isinstance(i, dict)]
    default = d.get("defaultInstanceId")
    insts.sort(key=lambda i: 0 if i.get("id") == default else 1)
    designer = _designer(d.get("designCreator"))
    pics = ((d.get("designExtension") or {}).get("design_pictures") or []) if isinstance(d.get("designExtension"), dict) else []
    images = []
    for p in [{"url": d.get("coverUrl")}] + list(pics):
        u = p.get("url") if isinstance(p, dict) else None
        if isinstance(u, str) and u.startswith("https://") and all(not x["url"].startswith(u) for x in images):
            images.append({"url": sized(u, GALLERY_SUFFIX), "thumb": sized(u)})
    lic = classify_licence(d.get("license"))
    desc = description_blocks(d.get("summaryTranslated") or d.get("summary"), IMAGE_HOSTS)
    profiles = [_profile(i, design_creator=designer["name"]) for i in insts]
    files = [{"id": f"profile:{p['id']}", "name": f"{p['title'] or 'Print profile'}.3mf", "kind": "3mf", "size": None,
              "printer": p["printer"], "seconds": p["seconds"], "grams": p["grams"], "needs_sign_in": True} for p in profiles]
    paid = bool((d.get("paidSetting") or {}).get("isPaid")) if isinstance(d.get("paidSetting"), dict) else False
    return {"site": SITE, "id": mid, "title": str(d.get("titleTranslated") or d.get("title") or "").strip(),
            "url": model_url(mid, d.get("slug")), "images": images, "designer": designer, "description": desc,
            "licence": lic,
            "stats": {"likes": count(d.get("likeCount")), "downloads": count(d.get("downloadCount")),
                      "prints": count(d.get("printCount")), "makes": None, "rating": None, "ratings": None,
                      "comments": count(d.get("commentCount"))},
            "profiles": profiles, "files": files, "comments_preview": list(comments or [])[:3],
            "tags": [str(t) for t in (d.get("tagsTranslated") or d.get("tags") or []) if isinstance(t, str)],
            "category": " / ".join(str(c.get("name")) for c in d.get("categories") or [] if isinstance(c, dict) and c.get("name")),
            "paid": paid, "stale": False, "source": {"site": SITE, "url": model_url(mid, d.get("slug")), "id": mid}}


def comment(h: dict[str, Any]) -> dict[str, Any] | None:
    """One `commentandrating` hit: `type` 1 is a comment, 2 is a rating (a "make" with stars and usually photos)."""
    if not isinstance(h, dict):
        return None
    if h.get("type") == 2 and isinstance(h.get("ratingItem"), dict):
        r = h["ratingItem"]
        u = r.get("creator") if isinstance(r.get("creator"), dict) else {}
        score = count(r.get("score"))
        cid, text, images, created, is_make = r.get("id"), r.get("contentTranslated") or r.get("content"), r.get("images"), r.get("createTime"), True
    elif isinstance(h.get("comment"), dict):
        c = h["comment"]
        u = c.get("user") if isinstance(c.get("user"), dict) else {}
        score = None
        cid, text, images, created, is_make = c.get("id"), c.get("contentTranslated") or c.get("content"), c.get("images"), c.get("createTime"), False
    else:
        return None
    if cid is None:
        return None
    return {"id": str(cid), "author": {"name": str(u.get("name") or ""),
                                       "avatar": u.get("avatar") if isinstance(u.get("avatar"), str) and u["avatar"].startswith("https://") else None},
            "text": plain_text(text), "rating": score if score else None, "is_make": is_make,
            "images": [x for x in (sized(i) for i in images or [] if isinstance(i, str)) if x],
            "created": str(created or "") or None}


def comments_from(data: Any, offset: int = 0, page: int = 10) -> tuple[list[dict[str, Any]], str | None] | None:
    if not isinstance(data, dict) or not isinstance(data.get("hits"), list):
        return None
    hits = data["hits"]
    items = [c for c in (comment(h) for h in hits) if c]
    nxt = offset + len(hits)
    total = count(data.get("total"))
    return items, (str(nxt) if len(hits) >= page and (total is None or nxt < total) else None)


def designer_from(data: Any) -> dict[str, Any] | None:
    if not isinstance(data, dict) or not data.get("uid"):
        return None
    d = _designer(data)
    mw = data.get("MWCount") if isinstance(data.get("MWCount"), dict) else {}
    bio = ((data.get("personal") or {}).get("bio")) if isinstance(data.get("personal"), dict) else None
    return {**d, "followers": count(data.get("fanCount")), "models_count": count(mw.get("designCount")),
            "bio": plain_text(bio, 1000) or None}


def category_chips(tree: Any) -> list[dict[str, str]]:
    """The site's `categoryTree` -> chips, Laser & Cut dropped. Used when a fresher tree is posted to normalise."""
    rows = (tree or {}).get("children") if isinstance(tree, dict) else None
    out = []
    for c in rows or []:
        if isinstance(c, dict) and c.get("id") and c.get("name") and str(c["name"]).strip().lower() not in EXCLUDED_CATEGORIES:
            out.append({"id": f"category:{c['id']}", "title": str(c["name"]), "kind": "category", "slug": str(c.get("slug") or "")})
    return out


def list_path(params: dict[str, Any]) -> str:
    return LIST + "?" + urlencode({k: v for k, v in params.items() if v not in (None, "")}, quote_via=quote, safe=",-")
