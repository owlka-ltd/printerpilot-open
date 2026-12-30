"""Printables, natively: the GraphQL documents the hub sends and the PURE parsers that turn each answer into the
contract's shapes (docs/HUB-API-CONTRACT.md, "Model sites, native").

WHAT IS CALLED. `POST https://api.printables.com/graphql/`, the endpoint printables.com's own pages call. It is not a
published API. The query and field names below were read from the site's own JavaScript and checked against the live
endpoint (introspection is disabled there). Measured facts this module depends on:
  * `searchPrints3` needs a non-empty query ("Invalid input." otherwise); a listing with no words uses `morePrints`,
    whose `ordering` is a STRING ("trending", "-first_publish", "-likes_count", ...), not the search enum.
  * the search enum `SearchChoicesEnum` is best_match / latest / popular / rating / makes_count.
  * `IntervalObject` is `{intervalFrom, intervalTo}`; print duration is in HOURS, weight in grams. The site sends
    `filesType: [GCODE]` with them, because both are properties of a sliced G-code, and so do we.
  * the printer filter (`printerIds`) matches models carrying a G-code made for that printer, which is rare:
    "box" + Bambu Lab A1 gave 4 models; the trending list for the SV08 Max (790) gave none. The response says so.
  * `getDownloadLink` answers anonymously with a `https://files.printables.com/...` link.

THREAT MODEL: accidents (a field renamed, a list absent, a number given as a string). Every parser tolerates a
missing field by leaving it out or null; none invents a count.
"""
from __future__ import annotations

from typing import Any

from ..search_index.printables import ENDPOINT, USER_AGENT, thumb_variant  # noqa: F401  (re-exported for the service)
from .common import classify_licence, count, description_blocks, num, plain_text

SITE = "printables"
TITLE = "Printables"
WEB = "https://www.printables.com"
MEDIA = "https://media.printables.com/"
IMAGE_HOSTS = ("media.printables.com",)
DOWNLOAD_HOSTS = ("files.printables.com",)
PAGE = 30

_CARD = """id name slug ratingAvg likesCount downloadCount datePublished dateFeatured mmu club: premium price
  image { filePath } user { id handle publicUsername avatarFilePath }"""

SEARCH = """query SearchModels($query: String!, $limit: Int, $cursor: Int, $categoryId: ID, $materialIds: [Int],
  $printerIds: [Int], $featured: Boolean, $printDuration: IntervalObject, $weight: IntervalObject,
  $nozzleDiameters: [Float], $filesType: [FilterPrintFilesTypeEnum], $licenses: [ID], $paid: PaidEnum,
  $ordering: SearchChoicesEnum) {
  result: searchPrints3(query: $query, printType: print, limit: $limit, offset: $cursor, categoryId: $categoryId,
    materialIds: $materialIds, printerIds: $printerIds, featured: $featured, printDuration: $printDuration,
    weight: $weight, nozzleDiameters: $nozzleDiameters, filesType: $filesType, licenses: $licenses, paid: $paid,
    ordering: $ordering) {
    totalCount
    items { %s }
  }
}""" % _CARD

LIST = """query ModelList($limit: Int!, $cursor: String, $categoryId: ID, $materialIds: [Int], $userId: ID,
  $printerIds: [Int], $licenses: [ID], $ordering: String, $nozzleDiameters: [Float], $weight: IntervalObject,
  $printDuration: IntervalObject, $featured: Boolean, $filesType: [FilterPrintFilesTypeEnum], $paid: PaidEnum) {
  models: morePrints(limit: $limit, cursor: $cursor, categoryId: $categoryId, materialIds: $materialIds,
    userId: $userId, printerIds: $printerIds, licenses: $licenses, ordering: $ordering,
    nozzleDiameters: $nozzleDiameters, weight: $weight, printDuration: $printDuration, featured: $featured,
    filesType: $filesType, paid: $paid) {
    cursor
    items { %s }
  }
}""" % _CARD

DETAIL = """query ModelDetail($id: ID!) {
  print(id: $id) {
    id name slug summary description excludeCommercialUsage club: premium price
    ratingAvg ratingCount likesCount downloadCount makesCount commentCount mmu
    category { path { nameEn } }
    tags { name }
    image { filePath }
    images { filePath }
    license { id name abbreviation disallowRemixing }
    user { id handle publicUsername avatarFilePath }
    materials { id name }
    stls { id name fileSize }
    gcodes { id name fileSize printDuration weight nozzleDiameter printer { id name } }
    slas { id name fileSize }
    otherFiles { id name fileSize }
  }
}"""

COMMENTS = """query ModelComments($id: ID!, $limit: Int, $offset: Int) {
  comments: printComments(printId: $id, limit: $limit, offset: $offset) {
    id created text isMake rating deleted
    author { handle publicUsername avatarFilePath }
    images { filePath }
  }
}"""

USER = """query UserProfile($id: ID!) {
  user(id: $id) { id handle publicUsername avatarFilePath followersCount publishedModelsCount: publishedPrintsCount bio }
}"""

PRINTERS = "query Printers { printers { id name } }"
CATEGORIES = "query Categories { categories { id name level path { id name } } }"
LICENSES = "query Licenses { licenses { id name abbreviation disallowRemixing } }"
MATERIALS = "query Materials { materials { id name } }"
DOWNLOAD = """mutation GetDownloadLink($id: ID!, $modelId: ID!, $fileType: DownloadFileTypeEnum!, $source: DownloadSourceEnum!) {
  getDownloadLink(id: $id, printId: $modelId, fileType: $fileType, source: $source) {
    ok errors { field messages } output { link ttl }
  }
}"""

#: Browse orderings (morePrints) and search orderings (searchPrints3), as the site's own menus offer them.
BROWSE_SORTS = [("trending", "Trending", "trending"), ("newest", "Newest", "-first_publish"),
                ("liked", "Likes", "-likes_count"), ("downloads", "Downloads", "-download_count"),
                ("makes", "Makes", "-makes_count"), ("rating", "Top rated", "-rating_avg"), ("random", "Random", "random")]
SEARCH_SORTS = [("best_match", "Relevance", "best_match"), ("latest", "Newest", "latest"), ("popular", "Popular", "popular"),
                ("rating", "Top rated", "rating"), ("makes_count", "Makes", "makes_count")]
FEEDS = [("trending", "Trending"), ("newest", "Newest"), ("featured", "Featured")]
NOZZLES = ["0.25", "0.4", "0.6", "0.8"]


def model_url(mid: Any, slug: Any = "") -> str:
    return f"{WEB}/model/{mid}" + (f"-{slug}" if slug else "")


def image_url(file_path: Any) -> str | None:
    fp = str(file_path or "").lstrip("/")
    return MEDIA + fp if fp.startswith("media/") else None


def avatar_url(file_path: Any) -> str | None:
    return image_url(file_path)


def _user(u: Any) -> dict[str, Any]:
    u = u if isinstance(u, dict) else {}
    handle = str(u.get("handle") or "")
    # The numeric user id, because both `user(id:)` and `morePrints(userId:)` take it (measured: id 16 = Prusa3D).
    return {"id": str(u["id"]) if u.get("id") is not None else (handle or None),
            "name": str(u.get("publicUsername") or handle or ""),
            "avatar": avatar_url(u.get("avatarFilePath")),
            "url": f"{WEB}/@{handle}" if handle else None}


def card(raw: dict[str, Any]) -> dict[str, Any] | None:
    try:
        mid, title = str(raw["id"]), str(raw["name"]).strip()
    except (KeyError, TypeError):
        return None
    if not mid or not title:
        return None
    fp = (raw.get("image") or {}).get("filePath") if isinstance(raw.get("image"), dict) else None
    d = _user(raw.get("user"))
    paid = bool(raw.get("club")) or (num(raw.get("price")) or 0) > 0
    rating = num(raw.get("ratingAvg"))
    return {"site": SITE, "id": mid, "title": title, "url": model_url(mid, raw.get("slug")),
            "image": thumb_variant(fp or "") or image_url(fp),
            "designer": {"id": d["id"], "name": d["name"], "avatar": d["avatar"]},
            "likes": count(raw.get("likesCount")), "downloads": count(raw.get("downloadCount")), "prints": None,
            "rating": rating if rating else None,
            "multicolour": raw.get("mmu") if isinstance(raw.get("mmu"), bool) else None,
            "paid": paid, "badges": ["featured"] if raw.get("dateFeatured") else []}


def cards_from(data: Any) -> tuple[list[dict[str, Any]], str | None, int | None] | None:
    """Either a search answer or a list answer -> (cards, next cursor, total). None when it is neither shape."""
    d = (data or {}).get("data") if isinstance(data, dict) else None
    if not isinstance(d, dict):
        return None
    if isinstance(d.get("result"), dict) and isinstance(d["result"].get("items"), list):
        rows, total = d["result"]["items"], count(d["result"].get("totalCount"))
        nxt = None
        return [c for c in (card(r) for r in rows if isinstance(r, dict)) if c], nxt, total
    if isinstance(d.get("models"), dict) and isinstance(d["models"].get("items"), list):
        rows = d["models"]["items"]
        cur = d["models"].get("cursor")
        return [c for c in (card(r) for r in rows if isinstance(r, dict)) if c], (str(cur) if cur else None), None
    return None


def _file_kind(name: str, default: str) -> str:
    """What a file IS, by its own name. The bucket Printables filed it under (`default`) is only the fallback for a name with
    no extension at all. A `stls` bucket row is NOT necessarily an STL: designers drop a Fusion archive (`Pegboard
    parametric.f3d`), a zip or a .scad in there, and calling those "stl" made the fit check download an archive, fail to
    read it, and answer "not an STL the hub can read" for the whole model (Pegboard)."""
    low = name.lower()
    for ext, k in ((".3mf", "3mf"), (".stl", "stl"), (".step", "step"), (".stp", "step"), (".gcode", "gcode"),
                   (".bgcode", "gcode"), (".obj", "other")):
        if low.endswith(ext):
            return k
    if default == "stl" and "." in low.rsplit("/", 1)[-1]:
        return "other"
    return default


def model_page(data: Any, *, comments: list[dict[str, Any]] | None = None) -> dict[str, Any] | None:
    """`print(id)` answer -> ModelPage. Printables has no MakerWorld-style print profiles: each sliced G-code the designer
    uploaded IS a profile (its printer, nozzle, time, weight), and every file is listed under `files`."""
    raw = ((data or {}).get("data") or {}).get("print") if isinstance(data, dict) else None
    if not isinstance(raw, dict) or raw.get("id") is None:
        return None
    mid = str(raw["id"])
    lic = raw.get("license") if isinstance(raw.get("license"), dict) else {}
    licence = classify_licence(lic.get("abbreviation") or lic.get("name"), exclude_commercial=bool(raw.get("excludeCommercialUsage")),
                               disallow_remixing=lic.get("disallowRemixing") if isinstance(lic.get("disallowRemixing"), bool) else None,
                               name=lic.get("name"))
    images = []
    for im in [raw.get("image")] + list(raw.get("images") or []):
        if isinstance(im, dict):
            u = image_url(im.get("filePath"))
            if u and all(u != x["url"] for x in images):
                images.append({"url": u, "thumb": thumb_variant(im.get("filePath") or "") or u})
    files, profiles = [], []
    for key, kind in (("stls", "stl"), ("gcodes", "gcode"), ("slas", "other"), ("otherFiles", "other")):
        for f in raw.get(key) or []:
            if not isinstance(f, dict) or f.get("id") is None:
                continue
            name = str(f.get("name") or "")
            row: dict[str, Any] = {"id": f"{key[:-1] if key != 'otherFiles' else 'other'}:{f['id']}", "name": name,
                                   "kind": _file_kind(name, kind), "size": count(f.get("fileSize"))}
            if key == "gcodes":
                pr = (f.get("printer") or {}).get("name") if isinstance(f.get("printer"), dict) else None
                hours, grams = num(f.get("printDuration")), num(f.get("weight"))
                row.update({"printer": pr, "seconds": int(hours * 3600) if hours else None, "grams": grams or None})
                profiles.append({"id": row["id"], "title": name, "printer": pr, "nozzle_mm": num(f.get("nozzleDiameter")),
                                 "seconds": row["seconds"], "grams": row["grams"], "plates": None, "colours": [],
                                 "needs_ams": None, "matches": {"printer_id": None, "filament": None}})
            files.append(row)
    cats = [str(p.get("nameEn")) for p in ((raw.get("category") or {}).get("path") or []) if isinstance(p, dict) and p.get("nameEn")]
    tags = [str(t.get("name")) for t in raw.get("tags") or [] if isinstance(t, dict) and t.get("name")]
    rating = num(raw.get("ratingAvg"))
    return {"site": SITE, "id": mid, "title": str(raw.get("name") or "").strip(), "url": model_url(mid, raw.get("slug")),
            "images": images, "designer": _user(raw.get("user")),
            "description": ([{"type": "p", "text": plain_text(raw.get("summary"), 1000)}] if raw.get("summary") else [])
            + description_blocks(raw.get("description"), IMAGE_HOSTS),
            "licence": licence,
            "stats": {"likes": count(raw.get("likesCount")), "downloads": count(raw.get("downloadCount")), "prints": None,
                      "makes": count(raw.get("makesCount")), "rating": rating if rating else None,
                      "ratings": count(raw.get("ratingCount")), "comments": count(raw.get("commentCount"))},
            "profiles": profiles, "files": files, "comments_preview": list(comments or [])[:3],
            "tags": tags or cats, "category": " / ".join(cats),
            "materials": [str(m.get("name")) for m in raw.get("materials") or [] if isinstance(m, dict) and m.get("name")],
            "paid": bool(raw.get("club")) or (num(raw.get("price")) or 0) > 0, "stale": False,
            "source": {"site": SITE, "url": model_url(mid, raw.get("slug")), "id": mid}}


def comment(raw: dict[str, Any]) -> dict[str, Any] | None:
    if not isinstance(raw, dict) or raw.get("id") is None or raw.get("deleted"):
        return None
    a = raw.get("author") if isinstance(raw.get("author"), dict) else {}
    rating = count(raw.get("rating"))
    return {"id": str(raw["id"]), "author": {"name": str(a.get("publicUsername") or a.get("handle") or ""),
                                             "avatar": avatar_url(a.get("avatarFilePath"))},
            "text": plain_text(raw.get("text")), "rating": rating if rating else None, "is_make": bool(raw.get("isMake")),
            "images": [u for u in (image_url(i.get("filePath")) for i in raw.get("images") or [] if isinstance(i, dict)) if u],
            "created": str(raw.get("created") or "") or None}


def comments_from(data: Any) -> list[dict[str, Any]] | None:
    rows = ((data or {}).get("data") or {}).get("comments") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        return None
    return [c for c in (comment(r) for r in rows) if c]


def designer_from(data: Any) -> dict[str, Any] | None:
    u = ((data or {}).get("data") or {}).get("user") if isinstance(data, dict) else None
    if not isinstance(u, dict):
        return None
    d = _user(u)
    return {**d, "user_id": str(u.get("id")) if u.get("id") is not None else None,
            "followers": count(u.get("followersCount")), "models_count": count(u.get("publishedModelsCount")),
            "bio": plain_text(u.get("bio"), 1000) or None}


def printers_from(data: Any) -> list[dict[str, str]] | None:
    rows = ((data or {}).get("data") or {}).get("printers") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        return None
    return [{"id": str(p["id"]), "name": str(p["name"])} for p in rows if isinstance(p, dict) and p.get("id") and p.get("name")]


def top_categories(data: Any) -> list[dict[str, str]] | None:
    rows = ((data or {}).get("data") or {}).get("categories") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        return None
    out = []
    for c in rows:
        if isinstance(c, dict) and c.get("id") and c.get("name") and (c.get("level") in (0, 1, None)) and len(c.get("path") or []) <= 1:
            out.append({"id": str(c["id"]), "title": str(c["name"])})
    return out


def licences_from(data: Any) -> list[dict[str, Any]] | None:
    rows = ((data or {}).get("data") or {}).get("licenses") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        return None
    out = []
    for r in rows:
        if isinstance(r, dict) and r.get("id"):
            c = classify_licence(r.get("abbreviation") or r.get("name"), name=r.get("name"),
                                 disallow_remixing=r.get("disallowRemixing") if isinstance(r.get("disallowRemixing"), bool) else None)
            out.append({"site_id": str(r["id"]), "code": c["code"], "title": str(r.get("abbreviation") or r.get("name") or "")})
    return out


def materials_from(data: Any) -> list[dict[str, str]] | None:
    rows = ((data or {}).get("data") or {}).get("materials") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        return None
    return [{"id": str(m["id"]), "name": str(m["name"])} for m in rows if isinstance(m, dict) and m.get("id") and m.get("name")]


def download_link(data: Any) -> str | None:
    g = ((data or {}).get("data") or {}).get("getDownloadLink") if isinstance(data, dict) else None
    if not isinstance(g, dict) or not g.get("ok"):
        return None
    link = (g.get("output") or {}).get("link")
    return str(link) if isinstance(link, str) else None
