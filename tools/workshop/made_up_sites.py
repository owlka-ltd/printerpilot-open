"""Made-up MakerWorld and Printables for the hub's native "Online models" screens (browse, models, model pages).

The hub's `SitesService` takes its five transports as constructor arguments (`post`, `text`, `get_json`, `get_fetcher`,
`download`), which is how its own `test_sites_service.py` fakes the sites. `install()` makes every `SitesService` the hub
builds use the transports below, so the REAL parsers, caches, courtesy and routes run on a catalogue (`fake_sites.CATALOGUE`)
that never leaves loopback. Pictures are the workshop's own (`fake_sites.SITES_PORT`): the hub's parsers only accept the
sites' own https image hosts, so the made-up answers use those hosts with a `madeup` path and `install()` rewrites that
prefix to the loopback picture server in what the hub returns (models/model/comments/designer).
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from . import fake_sites

PR_MEDIA = "https://media.printables.com/media/madeup/"
MW_MEDIA = "https://makerworld.bblmw.com/madeup/"
ROBOTS = "User-agent: *\nAllow: /\n"


def _rows(source: str, words: set[str]):
    for row in fake_sites.CATALOGUE:
        src, sid, title, kind, colours, cat, likes, dls = row
        if src != source:
            continue
        if words and not (words & set(re.findall(r"[a-z0-9]+", title.lower()))):
            continue
        yield src, sid, title, kind, cat, likes, dls


def _words(q: Any) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", str(q or "").lower()) if len(w) > 2}


# ---- Printables: one GraphQL POST ----------------------------------------------------------------------------------
def _pr_user() -> dict[str, Any]:
    return {"id": "424242", "handle": "madeup_maker", "publicUsername": "Madeup Maker", "avatarFilePath": "media/madeup/picture_87bbe8.png"}


def _pr_card(sid: str, title: str, likes: int, dls: int) -> dict[str, Any]:
    return {"id": sid, "name": title, "slug": re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-"), "ratingAvg": 4.7,
            "likesCount": likes, "downloadCount": dls, "datePublished": "2026-09-01T00:00:00Z", "dateFeatured": None,
            "mmu": False, "club": False, "price": 0, "image": {"filePath": f"media/madeup/picture_214ed7.png"}, "user": _pr_user()}


async def post(body: dict[str, Any]):
    op, v = body.get("operationName"), body.get("variables") or {}
    if op in ("ModelList", "SearchModels"):
        words = _words(v.get("query")) if op == "SearchModels" else set()
        items = [_pr_card(sid, t, lk, d) for _s, sid, t, _k, _c, lk, d in _rows("printables", words)]
        if op == "SearchModels":
            return 200, {"data": {"result": {"items": items, "totalCount": len(items)}}}, None
        return 200, {"data": {"models": {"items": items, "cursor": None}}}, None
    if op == "ModelDetail":
        sid = str(v.get("id"))
        for _s, rid, title, kind, cat, likes, dls in _rows("printables", set()):
            if rid == sid:
                card = _pr_card(rid, title, likes, dls)
                return 200, {"data": {"print": {
                    **card, "summary": f"A made-up {kind} for the workshop. Prints without supports at 0.2 mm.",
                    "description": "".join(f"<p>Made-up paragraph {n} about this {kind}: it prints in place and needs no supports.</p>" for n in range(1, 6)),
                    "images": [card["image"], {"filePath": f"media/madeup/picture_0adf1f.png"}], "license": {"name": "Creative Commons Attribution", "abbreviation": "CC BY",
                                                                           "disallowRemixing": False},
                    "excludeCommercialUsage": False, "makesCount": 12, "ratingCount": 9, "commentCount": 1,
                    "stls": [{"id": f"{rid}1", "name": f"{kind}.stl", "fileSize": 1200000}],
                    "gcodes": [], "slas": [], "otherFiles": [], "tags": [{"name": kind}, {"name": "madeup"}],
                    "category": {"path": [{"nameEn": cat}]}, "materials": [{"name": "PLA"}]}}}, None
        return 200, {"data": {"print": None}}, None
    if op == "ModelComments":
        return 200, {"data": {"comments": [{"id": "1", "text": "Lovely print, made-up comment.", "rating": 5, "isMake": False,
                                            "created": "2026-09-02T10:00:00Z", "author": _pr_user(), "images": []}]}}, None
    if op == "GetDownloadLink":
        return 200, {"data": {"getDownloadLink": {"ok": True, "errors": [], "output": {
            "link": f"https://files.printables.com/madeup/{v.get('modelId')}-{v.get('id')}.stl"}}}}, None
    if op == "Categories":
        return 200, {"data": {"categories": [{"id": "1", "name": "Toys", "level": 0, "path": []},
                                             {"id": "2", "name": "Seasonal", "level": 0, "path": []},
                                             {"id": "3", "name": "Tools", "level": 0, "path": []}]}}, None
    if op == "Licenses":
        return 200, {"data": {"licenses": [{"id": "1", "name": "Creative Commons Attribution", "abbreviation": "CC BY", "disallowRemixing": False}]}}, None
    if op == "Materials":
        return 200, {"data": {"materials": [{"id": 1, "name": "PLA"}, {"id": 2, "name": "PETG"}]}}, None
    if op == "Printers":
        return 200, {"data": {"printers": [{"id": "1", "name": "Snapmaker U1"}, {"id": "2", "name": "Sovol SV08 Max"}]}}, None
    if op == "UserProfile":
        return 200, {"data": {"user": {**_pr_user(), "followersCount": 10, "publishedModelsCount": 4, "bio": "A made-up maker."}}}, None
    return 404, None, None


async def text(url: str):
    return 200, ROBOTS, None


# ---- MakerWorld: the plain client's design detail, the Chrome's lists and comments ----------------------------------
def _mw_hit(sid: str, title: str, likes: int, dls: int) -> dict[str, Any]:
    return {"id": int(sid), "title": title, "slug": re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-"),
            "cover": f"{MW_MEDIA}{sid}.png", "likeCount": likes, "downloadCount": dls, "printCount": dls // 10,
            "designCreator": {"uid": 424242, "name": "Madeup Maker", "handle": "madeup_maker", "avatar": f"{MW_MEDIA}avatar.png"}}


async def get_json(url: str, headers=None):
    m = re.search(r"/design-service/design/(\d+)", url)
    if not m:
        return 404, None, None
    for _s, sid, title, kind, cat, likes, dls in _rows("makerworld", set()):
        if sid == m.group(1):
            return 200, {**_mw_hit(sid, title, likes, dls), "coverUrl": f"{MW_MEDIA}{sid}.png",
                         "summary": f"A made-up {kind} for the workshop.", "license": "Standard Digital File License",
                         "commentCount": 1, "categories": [{"name": cat}], "tags": [kind, "madeup"], "defaultInstanceId": int(sid) * 10,
                         "designExtension": {"design_pictures": [{"url": f"{MW_MEDIA}{sid}-2.png"}]},
                         "instances": [{"id": int(sid) * 10, "title": f"{title} (0.2 mm)", "prediction": 7200, "weight": 40,
                                        "needAms": False, "instanceFilaments": [{"type": "PLA", "color": "#2E7D32"}],
                                        "extention": {"modelInfo": {"compatibility": {"devProductName": "Bambu Lab A1", "nozzleDiameter": 0.4},
                                                                    "plates": [{}]}}},
                                       {"id": int(sid) * 10 + 1, "title": f"{title} (0.4 mm draft)", "prediction": 3600, "weight": 30,
                                        "needAms": False, "instanceFilaments": [{"type": "PLA", "color": "#C62828"}],
                                        "extention": {"modelInfo": {"compatibility": {"devProductName": "Bambu Lab A1", "nozzleDiameter": 0.4},
                                                                    "plates": [{}]}}}]}, None
    return 404, None, None


class Chrome:
    async def fetch_json(self, path: str):
        from urllib.parse import parse_qs, urlparse
        u = urlparse(path)
        if "/search-service/" in u.path:
            words = _words(parse_qs(u.query).get("keyword", [""])[0])
            hits = [_mw_hit(sid, t, lk, d) for _s, sid, t, _k, _c, lk, d in _rows("makerworld", words)]
            return 200, {"hits": hits, "total": len(hits)}
        if "/comment-service/" in u.path:
            return 200, {"hits": [{"type": 1, "comment": {"id": 1, "content": "Lovely print, made-up comment.", "createTime": "2026-09-02",
                                                           "user": {"name": "Madeup Fan"}}}], "total": 1}
        if "/user-service/" in u.path:
            return 200, {"uid": 424242, "name": "Madeup Maker", "handle": "madeup_maker", "fanCount": 10, "MWCount": {"designCount": 4}}
        if "/published/" in u.path:
            hits = [_mw_hit(sid, t, lk, d) for _s, sid, t, _k, _c, lk, d in _rows("makerworld", set())]
            return 200, {"hits": hits, "total": len(hits)}
        return 404, None

    async def close(self) -> None:
        pass


async def get_fetcher():
    return Chrome()


def _cube_stl(name: str = "madeup", size: float = 30.0) -> bytes:
    """A real 30 mm cube as an ASCII STL (12 triangles), so a "download" in the workshop is a model the hub can read."""
    h = size / 2
    v = [(-h, -h, 0), (h, -h, 0), (h, h, 0), (-h, h, 0), (-h, -h, size), (h, -h, size), (h, h, size), (-h, h, size)]
    tris = [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4), (1, 2, 6), (1, 6, 5), (2, 3, 7), (2, 7, 6),
            (3, 0, 4), (3, 4, 7)]
    out = [f"solid {name}"]
    for a, b, c in tris:
        out.append("facet normal 0 0 0\n outer loop")
        out += [f"  vertex {v[i][0]} {v[i][1]} {v[i][2]}" for i in (a, b, c)]
        out.append(" endloop\nendfacet")
    out.append(f"endsolid {name}")
    return ("\n".join(out) + "\n").encode()


async def download(url: str, dest: Path, cap: int, headers=None):
    """The workshop's file server: any model file link gives a small real cube STL. Nothing leaves loopback."""
    data = _cube_stl()
    Path(dest).write_bytes(data)
    return 200, {"bytes": len(data), "content_type": "model/stl"}, None


# ---- wiring ------------------------------------------------------------------------------------------------------
def _loopback(obj: Any) -> Any:
    base = f"http://127.0.0.1:{fake_sites.SITES_PORT}/img/"
    if isinstance(obj, str):
        for prefix, src in ((PR_MEDIA, "printables"), (MW_MEDIA, "makerworld")):
            if obj.startswith(prefix):
                m = re.match(r"(\d+)", obj[len(prefix):])          # "9001.png", "7001-2.png?x-oss...", "avatar.png"
                sid = m.group(1) if m else ("9001" if src == "printables" else "7001")
                return f"{base}{src}/{sid}.png"
        return obj
    if isinstance(obj, list):
        return [_loopback(x) for x in obj]
    if isinstance(obj, dict):
        return {k: _loopback(v) for k, v in obj.items()}
    return obj


def _maybe_fail(site: Any) -> None:
    """A test makes ONE site fail by writing its name (`printables` or `makerworld`, one per line) into `$PP_WORKSHOP_OUT/site_fail`
    and deleting the file again: the hub then answers that site with its own "outage" sentence (503), as a real outage would."""
    import os
    f = os.environ.get("PP_WORKSHOP_OUT")
    if not f or not site:
        return
    try:
        names = (Path(f) / "site_fail").read_text().split()
    except OSError:
        return
    if str(site) in names:
        raise service_mod().SiteRefused(503, f"{site} is not answering right now (made-up workshop outage).",
                                        "https://makerworld.com/en" if site == "makerworld" else "https://www.printables.com",
                                        kind="outage")


def service_mod():
    from printerpilot_hub.sites import service
    return service


def install() -> None:
    from printerpilot_hub.search_index.live import Courtesy
    from printerpilot_hub.sites import service
    orig_init = service.SitesService.__init__

    def init(self, data_dir, **kw):
        kw.update(post=post, text=text, get_json=get_json, get_fetcher=get_fetcher, download=download)
        kw.setdefault("courtesy", Courtesy(Path(data_dir) / "sites-courtesy.json", delay=0.05, daily_cap=service.DAILY_CAP))
        orig_init(self, data_dir, **kw)
    service.SitesService.__init__ = init

    def wrap(name: str) -> None:
        orig = getattr(service.SitesService, name)

        async def run(self, *a, **k):
            _maybe_fail(a[0] if a else k.get("site"))
            return _loopback(await orig(self, *a, **k))
        setattr(service.SitesService, name, run)
    # `designer` too: a designer's page lists their models with the made-up covers, which must be rewritten to loopback like
    # every other list, or the phone asks the real picture host for them (refused by the fence, failing the test).
    for n in ("models", "model", "comments", "designer"):
        wrap(n)


# ---- the in-app browser's made-up WEB pages (served by the workshop's picture server, `fake_sites.SITES_PORT`) ---------------------
# Under UI tests the app points its web view at `<base>/web/<site>/...` instead of the real site (SiteWebTestBase in the app), so the
# real in-app browser code runs: navigation, search, a download control, a zip, a sign-in page with an OAuth-style pop-up. Nothing
# here is a real MakerWorld or Printables page; there is no account, and a "sign-in" is a cookie.
NAMES = {"makerworld": "MakerWorld", "printables": "Printables"}


def _page(title: str, body: str, script: str = "") -> str:
    return ("<!doctype html><html><head><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
            f"<title>{title}</title></head><body style='font-family:-apple-system;font-size:18px;padding:12px'>{body}"
            f"<script>{script}</script></body></html>")


def _rows_for(site: str, q: str = ""):
    return list(_rows(site, _words(q)))


def _zip_bytes() -> bytes:
    import io
    import zipfile
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("cube_a.stl", _cube_stl("cube_a", 30.0))
        z.writestr("cube_b.stl", _cube_stl("cube_b", 20.0))
    return buf.getvalue()


def web_routes(app) -> None:
    from aiohttp import web

    def site_of(req) -> str:
        return req.match_info["site"] if req.match_info["site"] in NAMES else "makerworld"

    async def home(req):
        site = site_of(req)
        items = "".join(f"<li><a href='model/{sid}'>{title}</a></li>" for _s, sid, title, *_ in _rows_for(site))
        body = (f"<h1>{NAMES[site]} (made-up)</h1><p id=status>Not signed in</p>"
                "<form action='search' method='get'><input type='search' name='q' placeholder='Search models' "
                "aria-label='Search models'><button type='submit'>Search</button></form>"
                f"<ul>{items}</ul><p><a href='login'>Sign in</a></p>")
        return web.Response(text=_page(f"{NAMES[site]} (made-up)", body), content_type="text/html")

    async def search(req):
        site = site_of(req)
        q = req.query.get("q", "")
        rows = _rows_for(site, q)
        items = "".join(f"<li><a href='model/{sid}'>{title}</a></li>" for _s, sid, title, *_ in rows)
        body = (f"<h1>Results for {q}</h1><p>{len(rows)} made-up models</p><ul>{items}</ul>"
                "<p><a href='./'>Back to the front page</a></p>")
        return web.Response(text=_page(f"Search: {q}", body), content_type="text/html")

    async def model(req):
        site = site_of(req)
        sid = req.match_info["sid"]
        row = next((r for r in _rows_for(site) if r[1] == sid), None)
        title = row[2] if row else f"Made-up model {sid}"
        body = (f"<h1>{title}</h1><p>An invented model page for the PrinterPilot workshop.</p>"
                f"<p><a href='../file/{sid}.stl'>Download STL file</a></p>"
                f"<p><a href='../file/{sid}.zip'>Download all model files (zip)</a></p>"
                "<p><a href='bambulab://handy/open'>Open in Bambu Handy</a></p>"
                "<p><a href='https://bambulab.com/en/handy'>Get the Bambu Handy app</a></p>"
                "<p><a href='./../'>Back to the front page</a></p>")
        return web.Response(text=_page(f"{title} - Free 3D print model | {NAMES[site]}", body), content_type="text/html")

    async def login(req):
        site = site_of(req)
        body = (f"<h1>Sign in to {NAMES[site]}</h1><p id=status>Not signed in</p>"
                "<button id=g onclick=\"window.open('oauth','pp_oauth','width=420,height=520')\">Continue with Google</button>"
                "<p><a href='./'>Back to the site</a></p>")
        script = ("function show(){document.getElementById('status').textContent='Signed in as Madeup Maker';}"
                  "window.addEventListener('message',function(e){if(e.data==='madeup-signed-in'){show();}});"
                  "if(document.cookie.indexOf('madeup_session=1')>=0){show();}")
        return web.Response(text=_page(f"Sign in - {NAMES[site]}", body, script), content_type="text/html")

    async def oauth(req):
        # The pop-up stays up for 6 s before it closes itself, as a real sign-in's does while the person reads it: at 0.8 s it
        # had opened and closed before the UI test could look at it, so the test could not tell "in the app" from "never shown".
        body = "<h1>Authorising with Google (made-up)</h1><p>This window closes by itself.</p>"
        script = ("document.cookie='madeup_session=1; path=/';"
                  "if(window.opener){window.opener.postMessage('madeup-signed-in','*');}"
                  "setTimeout(function(){window.close();},6000);")
        return web.Response(text=_page("Authorising", body, script), content_type="text/html")

    async def file(req):
        name = req.match_info["name"]
        if name.endswith(".zip"):
            data, ctype = _zip_bytes(), "application/zip"
        else:
            data, ctype = _cube_stl(name.rsplit(".", 1)[0]), "application/octet-stream"
        fname = {"zip": "All_model_files.zip"}.get(name.rsplit(".", 1)[-1], f"Made_up_{name}")
        return web.Response(body=data, content_type=ctype, headers={"Content-Disposition": f'attachment; filename="{fname}"'})

    app.router.add_get("/web/{site}/", home)
    app.router.add_get("/web/{site}/search", search)
    app.router.add_get("/web/{site}/model/{sid}", model)
    app.router.add_get("/web/{site}/login", login)
    app.router.add_get("/web/{site}/oauth", oauth)
    app.router.add_get("/web/{site}/file/{name}", file)
