"""Made-up MakerWorld and Printables for the hub's NATIVE site screens (`/v1/sites/...`: browse, search, model pages,
designers, comments, fits, add to Library), so the Mac and iPhone Sites screens can be clicked through with no site
reached.

The hub's `SitesService` takes its transports as constructor arguments (`post`, `text`, `get_json`, `get_fetcher`,
`download`, `courtesy`, `keys`): the SAME seam `hub/tests/test_sites_service.py` drives with its `Net`. This module is
that `Net`, over the same recorded answers (`hub/tests/fixtures/sites/*.json`), and `install()` hands it to every
`SitesService` the hub builds. Nothing in `hub/printerpilot_hub` is modified.

What it serves:
  * Printables GraphQL (`post`): search, list, model page (any id, served as the recorded page under the id asked for),
    comments, designer, printers, categories, licences, materials, and a download link on `files.printables.com`.
    Model **374873** ("Dragon Scales Pot") is served as **non-commercial** (CC BY-NC), so the personal-use question can
    be asked.
  * MakerWorld: the design page (`get_json`) and, through a fake hub browser (`get_fetcher`), search, comments, a
    designer's profile and models.
  * robots.txt for every site: allow all.
  * Downloads (`download`): a small real STL (a 20 mm block) written to the hub's staging file; nothing is fetched.
  * Thingiverse / MyMiniFactory: no key (an in-memory key store), so they say so in words.
  * Courtesy pacing without the wait (the pacing logic runs; its sleep is instant), so a page opens at once.

Every request is appended to `<PP_WORKSHOP_OUT>/site_calls.jsonl`. Pictures stay the sites' own CDN addresses: the
sweep's browser refuses every non-loopback request (desktop/sweep), so none is fetched.
"""
from __future__ import annotations

import json
import os
import struct
from pathlib import Path
from typing import Any

FIX = Path(__file__).resolve().parents[2] / "hub" / "tests" / "fixtures" / "sites"
NON_COMMERCIAL_PRINTABLES = "374873"


def _load(name: str) -> Any:
    return json.loads((FIX / name).read_text())


def _log(kind: str, what: str) -> None:
    out = os.environ.get("PP_WORKSHOP_OUT")
    if out:
        with (Path(out) / "site_calls.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps({"kind": kind, "what": what}) + "\n")


def block_stl(size: float = 20.0) -> bytes:
    """A closed 20 mm cube as a binary STL (12 triangles): a real model the Library and the slicer accept."""
    s = size
    v = [(0, 0, 0), (s, 0, 0), (s, s, 0), (0, s, 0), (0, 0, s), (s, 0, s), (s, s, s), (0, s, s)]
    faces = [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4), (1, 2, 6), (1, 6, 5), (2, 3, 7), (2, 7, 6),
             (3, 0, 4), (3, 4, 7)]
    out = bytearray(b"PrinterPilot workshop block".ljust(80, b" "))
    out += struct.pack("<I", len(faces))
    for a, b, c in faces:
        out += struct.pack("<3f", 0, 0, 0)
        for i in (a, b, c):
            out += struct.pack("<3f", *v[i])
        out += struct.pack("<H", 0)
    return bytes(out)


class FakeBrowser:
    """The hub's MakerWorld browser (`fetch_json(path)`), answering from the recorded pages."""

    async def fetch_json(self, path: str) -> tuple[int, Any]:
        _log("makerworld-browser", path)
        for prefix, name in (("/api/v1/search-service/", "makerworld_search_trending.json"),
                             ("/api/v1/comment-service/", "makerworld_comments_148368.json"),
                             ("/api/v1/user-service/", "makerworld_profile_9000000015.json"),
                             ("/api/v1/design-service/published/", "makerworld_published_9000000015.json")):
            if path.startswith(prefix):
                return 200, _load(name)
        return 404, None

    async def close(self) -> None:
        pass


def _titles() -> dict[str, str]:
    """Every Printables card's own title, so a model page opened from a card is that model (the recorded page is one
    model, served under whichever id is asked for)."""
    out: dict[str, str] = {}

    def walk(x: Any) -> None:
        if isinstance(x, dict):
            if {"id", "name", "slug"} <= x.keys():
                out[str(x["id"])] = str(x["name"])
                return
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
    for f in ("printables_search.json", "printables_list.json"):
        walk(_load(f))
    return out


class Net:
    def __init__(self) -> None:
        self.titles = _titles()

    async def post(self, body: dict[str, Any]) -> tuple[int, Any, None]:
        op = body.get("operationName")
        _log("printables", f"{op} {json.dumps(body.get('variables') or {}, sort_keys=True)}")
        if op == "GetDownloadLink":
            fid = str((body.get("variables") or {}).get("id") or "file")
            return 200, {"data": {"getDownloadLink": {"ok": True, "errors": [], "output": {
                "link": f"https://files.printables.com/media/prints/workshop/stls/{fid}.stl", "ttl": 60}}}}, None
        name = {"Printers": "printables_printers.json", "ModelDetail": "printables_detail.json",
                "ModelComments": "printables_comments.json", "SearchModels": "printables_search.json",
                "ModelList": "printables_list.json", "Categories": "printables_categories.json",
                "Licenses": "printables_licenses.json", "Materials": "printables_materials.json",
                "UserProfile": "printables_user.json"}.get(str(op))
        if name is None:
            return 404, None, None
        d = _load(name)
        if op == "ModelDetail":
            mid = str((body.get("variables") or {}).get("id"))
            d["data"]["print"]["id"] = mid
            if mid in self.titles:
                d["data"]["print"]["name"] = self.titles[mid]
            if mid == NON_COMMERCIAL_PRINTABLES:
                d["data"]["print"]["excludeCommercialUsage"] = True
                d["data"]["print"]["license"] = {"id": "2", "name": "Creative Commons — Attribution — Noncommercial",
                                                 "abbreviation": "CC BY-NC", "disallowRemixing": False}
        return 200, d, None

    async def text(self, url: str) -> tuple[int, str, None]:
        _log("robots", url)
        return 200, "User-agent: *\nAllow: /\n", None

    async def get_json(self, url: str, headers: dict[str, str] | None = None) -> tuple[int, Any, None]:
        _log("get", url)
        if "makerworld.com" in url:
            return 200, _load("makerworld_design_148368.json"), None
        return 404, None, None

    async def get_fetcher(self) -> FakeBrowser:
        return FakeBrowser()

    async def download(self, url: str, dest: Path, cap: int, headers: dict[str, str] | None = None) -> tuple[int, Any, None]:
        _log("download", url)
        data = block_stl()
        Path(dest).write_bytes(data)
        return 200, {"bytes": len(data), "content_type": "application/octet-stream"}, None


def install() -> None:
    """Every `SitesService` the hub builds gets the fake transports, an instant Courtesy and an empty key store."""
    from printerpilot_hub import server
    from printerpilot_hub.credentials import MemoryStore
    from printerpilot_hub.search_index.live import Courtesy
    from printerpilot_hub.sites.keys import KEYED_SITES, SiteKeys
    from printerpilot_hub.sites.service import SitesService

    net = Net()

    async def no_wait(_s: float) -> None:
        return None

    class WorkshopSites(SitesService):
        def __init__(self, data_dir, **kw):
            kw.update(post=net.post, text=net.text, get_json=net.get_json, get_fetcher=net.get_fetcher,
                      download=net.download,
                      keys=SiteKeys({s: MemoryStore() for s in KEYED_SITES}),
                      courtesy=Courtesy(Path(data_dir) / "sites-courtesy.json", delay=1.0, daily_cap=100000, sleep=no_wait))
            super().__init__(data_dir, **kw)

    server.SitesService = WorkshopSites
