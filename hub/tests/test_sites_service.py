"""The sites service and its routes with FAKE transports: courtesy (pacing, cap, backoff, robots), caches, offline
copies, the 409 fetch-via-client round trip, and adding a file to the Library. No test reaches a real site.

Each test names the MUTATION that must turn it red.
"""
import asyncio
import json
import time
from pathlib import Path

import pytest
from aiohttp.test_utils import TestClient, TestServer

from printerpilot_hub.audit import AuditLog
from printerpilot_hub.auth import TokenStore
from printerpilot_hub.camera import CameraHub
from printerpilot_hub.credentials import MemoryStore
from printerpilot_hub.executor import Executor
from printerpilot_hub.library import LibraryStore
from printerpilot_hub.manager import Manager
from printerpilot_hub.recorder import RecordingStore
from printerpilot_hub.search_index.live import Courtesy
from printerpilot_hub.server import Context, build_app
from printerpilot_hub.sites import FetchViaClient, SiteRefused, SitesService
from printerpilot_hub.sites import service
from printerpilot_hub.sites.keys import KEYED_SITES, SiteKeys
from printerpilot_hub.sites.service import OFF_FILE, sites_switched_off

F = Path(__file__).parent / "fixtures" / "sites"
HIS = [{"id": "sv08-max", "name": "SV08 Max", "brand": "Sovol", "model": "SV08 Max", "nozzle_mm": 0.4},
       {"id": "bambu-a1", "name": "Bambu A1", "brand": "Bambu Lab", "model": "A1", "nozzle_mm": 0.4}]
FILAMENT = [{"material": "PLA", "colour": "#FFFFFF", "printer_id": "bambu-a1"}]


def load(name):
    return json.loads((F / name).read_text())


class Clock:
    def __init__(self):
        self.t = 1_800_000_000.0

    def __call__(self):
        return self.t


class Net:
    """Every fake site the service can reach, with a log of what was asked."""

    def __init__(self):
        self.calls: list[str] = []
        self.post_status = 200
        self.json_status = 200
        self.raise_on_post: Exception | None = None
        self.robots = {"https://www.printables.com/robots.txt": (200, "User-agent: *\nAllow: /\nDisallow: /world/\n"),
                       "https://api.printables.com/robots.txt": (404, ""),
                       "https://makerworld.com/robots.txt": (200, (F / "makerworld_robots.txt").read_text())}
        self.download_link = "https://files.printables.com/media/prints/2435/stls/benchy.stl?x=1"
        self.file_bytes = b"solid benchy\n" + b"x" * 4000
        self.chrome: object | None = None

    async def post(self, body):
        op = body.get("operationName")
        self.calls.append(f"post:{op}")
        if self.raise_on_post:
            raise self.raise_on_post
        if self.post_status != 200:
            return self.post_status, None, None
        data = {"Printers": "printables_printers.json", "ModelDetail": "printables_detail.json",
                "ModelComments": "printables_comments.json", "SearchModels": "printables_search.json",
                "ModelList": "printables_list.json", "Categories": "printables_categories.json",
                "Licenses": "printables_licenses.json", "Materials": "printables_materials.json",
                "UserProfile": "printables_user.json"}.get(op)
        if op == "GetDownloadLink":
            return 200, {"data": {"getDownloadLink": {"ok": True, "errors": [], "output": {"link": self.download_link, "ttl": 60}}}}, None
        d = load(data)
        if op == "ModelDetail":                                  # one recorded page, served under the id asked for
            d["data"]["print"]["id"] = str(body["variables"]["id"])
        return 200, d, None

    async def text(self, url):
        self.calls.append(f"robots:{url}")
        s, t = self.robots[url]
        return s, t, None

    async def get_json(self, url):
        self.calls.append(f"get:{url}")
        if self.json_status != 200:
            return self.json_status, None, None
        return 200, load("makerworld_design_148368.json"), None

    async def get_fetcher(self):
        return self.chrome

    async def download(self, url, dest, cap):
        self.calls.append(f"download:{url}")
        if len(self.file_bytes) > cap:
            return 200, {"bytes": len(self.file_bytes), "too_big": True}, None
        dest.write_bytes(self.file_bytes)
        return 200, {"bytes": len(self.file_bytes), "content_type": "application/octet-stream"}, None


class Chrome:
    def __init__(self, net):
        self.net = net
        self.answers = {}
        self.status = 200

    async def fetch_json(self, path):
        self.net.calls.append(f"chrome:{path}")
        if self.status != 200:
            return self.status, None
        for prefix, name in (("/api/v1/search-service/", "makerworld_search_trending.json"),
                             ("/api/v1/comment-service/", "makerworld_comments_148368.json"),
                             ("/api/v1/user-service/", "makerworld_profile_9000000015.json"),
                             ("/api/v1/design-service/published/", "makerworld_published_9000000015.json")):
            if path.startswith(prefix):
                return 200, load(name)
        return 404, None

    async def close(self):
        pass


@pytest.fixture
def world(tmp_path):
    clock = Clock()
    net = Net()
    sleeps = []

    async def sleep(s):
        sleeps.append(round(s, 3))
        clock.t += s

    c = Courtesy(tmp_path / "sites-courtesy.json", delay=1.0, daily_cap=2000, clock=clock, sleep=sleep)

    async def printers():
        return [dict(p) for p in HIS]

    async def filaments():
        return [dict(f) for f in FILAMENT]

    svc = SitesService(tmp_path, printers=printers, filaments=filaments, courtesy=c, post=net.post, text=net.text,
                       get_json=net.get_json, get_fetcher=net.get_fetcher, download=net.download, clock=clock,
                       keys=SiteKeys({s: MemoryStore() for s in KEYED_SITES}))     # never the real Keychain
    return svc, net, clock, sleeps, c


# ---------------------------------------------------------------------------------------------- courtesy
async def test_every_request_is_paced_one_second_apart_and_robots_comes_first(world):
    """MUTATION: build the service with a Courtesy of delay 0, or call the transport outside `Courtesy.request` -> red."""
    svc, net, clock, sleeps, c = world
    await svc.model("printables", "2435")
    assert net.calls[:2] == ["robots:https://www.printables.com/robots.txt", "robots:https://api.printables.com/robots.txt"]
    n = c.requests["printables"]
    assert n == len([x for x in net.calls]) and n >= 5          # robots x2, Printers, detail, comments
    assert len(sleeps) == n - 1 and all(s >= 1.0 for s in sleeps)


async def test_the_daily_cap_refuses_with_the_sites_own_page(world):
    """MUTATION: drop the cap check -> red."""
    svc, net, clock, sleeps, c = world
    c.daily_cap = 3
    with pytest.raises(SiteRefused) as e:
        await svc.models("printables", {"q": "vase"})
    assert e.value.status == 503 and e.value.fallback_url == "https://www.printables.com/search/models?q=vase"
    assert "requests to Printables today" in e.value.reason
    assert c.requests["printables"] == 3


async def test_429_backs_the_site_off_and_says_where_to_go_instead(world):
    """MUTATION: treat 429 as a clean answer, or forget the backoff -> red."""
    svc, net, clock, sleeps, c = world
    await svc._robots("printables")
    net.post_status = 429
    with pytest.raises(SiteRefused) as e:
        await svc.models("printables", {"chip": "trending"})
    assert e.value.status == 503 and e.value.fallback_url == "https://www.printables.com/model"
    asked = len(net.calls)
    with pytest.raises(SiteRefused):
        await svc.models("printables", {"chip": "newest"})
    assert len(net.calls) == asked                                   # backed off: nothing was sent
    clock.t += 901
    net.post_status = 200
    assert (await svc.models("printables", {"chip": "newest"}))["items"]


async def test_a_check_shown_to_the_hub_hands_the_call_to_the_client_and_is_not_retried(world):
    """403 = a bot check. The hub never retries it; the client's own session may be clear, so it gets a 409.
    MUTATION: retry on 403, or answer 503 so the client has no way through -> red."""
    svc, net, clock, sleeps, c = world
    await svc._robots("printables")
    net.post_status = 403
    with pytest.raises(FetchViaClient) as e:
        await svc.models("printables", {"q": "vase"})
    call = e.value.payload["fetch_via_client"]
    assert call["method"] == "POST" and call["path"] == "/graphql/" and call["body"]["operationName"] == "SearchModels"
    assert e.value.payload["kind"] == "cards"
    asked = len(net.calls)
    with pytest.raises(FetchViaClient):
        await svc.models("printables", {"q": "boat"})
    assert len(net.calls) == asked
    assert c.site_state("printables")["needs_a_person"] is True


async def test_robots_disallowing_a_path_family_stops_before_any_data_request(world):
    """MUTATION: skip one of the path families in the robots check -> red."""
    svc, net, clock, sleeps, c = world
    net.robots["https://makerworld.com/robots.txt"] = (200, "User-agent: *\nDisallow: /api/v1/comment-service/\n")
    with pytest.raises(SiteRefused) as e:
        await svc.model("makerworld", "148368")
    assert e.value.status == 503 and "comment-service" in e.value.reason
    assert not any(x.startswith("get:") for x in net.calls)


async def test_a_deleted_model_is_a_404_and_does_not_back_the_site_off(world):
    """MUTATION: let a 404 reach Courtesy as a failure (it would stop MakerWorld for 6 hours) -> red."""
    svc, net, clock, sleeps, c = world
    net.json_status = 404
    with pytest.raises(SiteRefused) as e:
        await svc.model("makerworld", "999")
    assert e.value.status == 404 and e.value.fallback_url == "https://makerworld.com/en/models/999"
    assert c.stand_down("makerworld") is None
    net.json_status = 200
    assert (await svc.model("makerworld", "148368"))["title"] == "Sample dragon 02"


# ---------------------------------------------------------------------------------------------- caches and offline
async def test_listing_cache_lasts_ten_minutes(world):
    """MUTATION: no cache, or a cache that never expires -> red."""
    svc, net, clock, sleeps, c = world
    a = await svc.models("printables", {"q": "planter"})
    n = len(net.calls)
    assert await svc.models("printables", {"q": "planter"}) == a and len(net.calls) == n
    clock.t += 601
    await svc.models("printables", {"q": "planter"})
    assert len(net.calls) == n + 1
    assert len(a["items"]) == 10 and a["cursor"] is None        # fewer than a page (30): no next page is claimed


async def test_a_viewed_model_opens_offline_marked_stale(world):
    """MUTATION: drop the recently-viewed fallback, or forget `stale: true` -> red."""
    svc, net, clock, sleeps, c = world
    page = await svc.model("printables", "2435")
    assert page["stale"] is False
    clock.t += 3601
    net.raise_on_post = OSError("network is down")
    again = await svc.model("printables", "2435")
    assert again["stale"] is True and again["title"] == "Sample benchy 01"
    assert svc.recent_cards()["items"][0]["id"] == "2435"
    with pytest.raises(SiteRefused):                                 # never viewed: no copy to give
        await svc.model("printables", "4242")


async def test_profile_matches_his_printer_and_filament(world):
    svc, net, clock, sleeps, c = world
    page = await svc.model("makerworld", "148368")
    first = page["profiles"][0]                                       # made for P1S, also lists A1
    assert first["matches"] == {"printer_id": "bambu-a1", "filament": True, "fits": []}    # no beds known: no fit claimed


# ---------------------------------------------------------------------------------------------- 409 + normalise
async def test_no_chrome_means_the_client_fetches_and_normalise_gives_the_same_cards(world):
    """MUTATION: answer 503 instead of 409 with no browser, or normalise differently from a hub fetch -> red."""
    svc, net, clock, sleeps, c = world
    with pytest.raises(FetchViaClient) as e:
        await svc.models("makerworld", {"chip": "category:400", "printers": "sv08-max"})
    p = e.value.payload
    call = p["fetch_via_client"]
    assert call["site"] == "makerworld" and call["origin"] == "https://makerworld.com" and call["method"] == "GET"
    assert call["path"].startswith("/api/v1/search-service/select/design2?") and "categories=400" in call["path"]
    assert "isPrintable=true" in call["path"] and "nozzleDiameters=0.4" in call["path"]
    assert p["fallback_url"] == "https://makerworld.com/en/3d-models/household"
    got = await svc.normalise("makerworld", p["kind"], load("makerworld_search_trending.json"), p["context"])
    assert len(got["items"]) == 6 and got["items"][0]["id"] == "3719311"
    assert got["notes"] == ["MakerWorld has no SV08 Max profiles; showing models with a print profile PrinterPilot can adapt."]
    # ...and through the hub's own browser the same answer parses identically.
    net.chrome = Chrome(net)
    hub = await svc.models("makerworld", {"chip": "category:400", "printers": "sv08-max"})
    assert hub["items"] == got["items"]


async def test_normalise_refuses_what_is_not_a_site_answer(world):
    svc, net, clock, sleeps, c = world
    with pytest.raises(SiteRefused) as e:
        await svc.normalise("makerworld", "cards", "<html>Just a moment...</html>", {})
    assert e.value.status == 422 and "check" in e.value.reason


async def test_mine_is_always_the_clients_call(world):
    svc, net, clock, sleeps, c = world
    with pytest.raises(FetchViaClient) as e:
        await svc.mine("makerworld", "likes", "")
    assert e.value.payload["fetch_via_client"]["path"].startswith("/api/v1/design-service/my/design/like")
    with pytest.raises(FetchViaClient) as e:
        await svc.mine("printables", "likes", "")
    assert "liked: true" in e.value.payload["fetch_via_client"]["body"]["query"]
    assert net.calls == []


async def test_mw_collections_ask_for_the_folders_not_the_liked_models(world):
    """MUTATION: point `collections` back at favorites/v2/like (the LIKED designs list) -> red."""
    svc, net, clock, sleeps, c = world
    with pytest.raises(FetchViaClient) as e:
        await svc.mine("makerworld", "collections", "")
    call = e.value.payload["fetch_via_client"]
    assert call["path"] == "/api/v1/design-service/my/favorites/listlite" and e.value.payload["kind"] == "collections"
    with pytest.raises(FetchViaClient) as e:
        await svc.mine("makerworld", "collections", "20", collection="778899")
    call = e.value.payload["fetch_via_client"]
    assert call["path"] == "/api/v1/design-service/favorites/778899/designs?offset=20&limit=20"
    assert e.value.payload["kind"] == "cards" and e.value.payload["context"] == {"offset": 20, "mine": "collection"}
    with pytest.raises(SiteRefused) as e:                                   # an id from the phone is never spliced into a path unchecked
        await svc.mine("makerworld", "collections", "", collection="1/../../x")
    assert e.value.status == 404
    assert net.calls == []


async def test_mw_collection_folders_are_named_counted_and_covered(world):
    """MUTATION: drop `collections` from normalise (or read `count` from the wrong key) -> red."""
    svc, net, clock, sleeps, c = world
    listlite = {"total": 3, "hits": [
        {"id": 11, "title": "Benchy tests", "designCnt": 7, "status": 1, "isDefault": True, "cover": "https://makerworld.bblmw.com/a.jpg"},
        {"id": 12, "title": "Secret", "titleTranslated": "Secret box", "designCnt": 0, "status": 2},
        {"id": 13, "name": "Gridfinity", "designCnt": 41, "coverUrls": ["https://makerworld.bblmw.com/picture_cd0aa9.jpg"]}]}
    got = await svc.normalise("makerworld", "collections", listlite, {"mine": "collections"})
    assert [(f["id"], f["title"], f["count"]) for f in got["collections"]] == [("11", "Benchy tests", 7), ("12", "Secret box", 0), ("13", "Gridfinity", 41)]
    assert got["collections"][0]["image"].startswith("https://makerworld.bblmw.com/a.jpg")
    assert got["collections"][1]["private"] is True and got["collections"][1]["image"] is None
    assert got["collections"][2]["image"].startswith("https://makerworld.bblmw.com/picture_cd0aa9.jpg")
    assert got["items"] == [] and got["total"] == 3
    empty = await svc.normalise("makerworld", "collections", {"hits": []}, {})
    assert empty["collections"] == []                                         # signed in with none: empty, not an error


async def test_mw_collections_answer_that_is_models_or_junk_is_refused_not_shown(world):
    svc, net, clock, sleeps, c = world
    models = {"hits": [{"id": 5, "title": "A model", "designCreator": {"uid": 1, "name": "x"}, "likeCount": 3}]}
    with pytest.raises(SiteRefused) as e:
        await svc.normalise("makerworld", "collections", models, {})
    assert e.value.status == 422
    with pytest.raises(SiteRefused):
        await svc.normalise("makerworld", "collections", "<html>Just a moment...</html>", {})
    with pytest.raises(SiteRefused):
        await svc.normalise("printables", "collections", {"hits": []}, {})


async def test_mw_one_collection_lists_its_models(world):
    svc, net, clock, sleeps, c = world
    answer = {"total": 1, "hits": [{"id": 3719311, "title": "Benchy", "designCreator": {"uid": 9, "name": "Ann"}, "likeCount": 4,
                                    "cover": "https://makerworld.bblmw.com/b.jpg"}]}
    got = await svc.normalise("makerworld", "cards", answer, {"offset": 0, "mine": "collection"})
    assert [c_["id"] for c_ in got["items"]] == ["3719311"] and got["cursor"] is None


# ---------------------------------------------------------------------------------------------- adding a file
async def test_printables_add_downloads_into_the_library_with_its_origin(world):
    """MUTATION: drop the origin fields, or slice after adding -> red."""
    svc, net, clock, sleeps, c = world
    lib = LibraryStore()
    view, created = await svc.add("printables", "2435", {"file_id": "stl:" + load("printables_detail.json")["data"]["print"]["stls"][0]["id"]}, lib)
    assert created is True
    e = lib.entry(view["id"])
    assert e["source_site"] == "Printables" and e["source_url"] == "https://www.printables.com/model/2435-3d-benchy"
    assert e["author"] == "Prusa Research" and e["license"] == "CC0" and e["thumbnail_url"].startswith("https://media.printables.com/")
    assert Path(lib.file_path(e)).read_bytes() == net.file_bytes
    assert any(x.startswith("download:https://files.printables.com/") for x in net.calls)
    again, created = await svc.add("printables", "2435", {"file_id": e["client_id"].split(":", 3)[3]}, lib)
    assert created is False and again["id"] == view["id"]
    assert sum(x.startswith("download:") for x in net.calls) == 1    # the second add did not download again


async def test_a_download_link_off_the_sites_own_hosts_is_refused_before_it_is_fetched(world):
    """MUTATION: drop `host_allowed` -> red."""
    svc, net, clock, sleeps, c = world
    net.download_link = "https://evil.example/benchy.stl"
    with pytest.raises(SiteRefused) as e:
        await svc.add("printables", "2435", {}, LibraryStore())
    assert e.value.status == 422 and "evil.example" in e.value.reason
    assert not any(x.startswith("download:") for x in net.calls)
    net.download_link = "http://files.printables.com/benchy.stl"     # right host, not https
    with pytest.raises(SiteRefused):
        await svc.add("printables", "2435", {}, LibraryStore())


async def test_a_file_over_the_size_cap_is_not_kept(world):
    """MUTATION: ignore `too_big` -> red."""
    svc, net, clock, sleeps, c = world
    svc.max_download = 1000
    lib = LibraryStore()
    with pytest.raises(SiteRefused) as e:
        await svc.add("printables", "2435", {}, lib)
    assert e.value.status == 413
    assert lib.entries() == [] and list(lib.staging_dir().iterdir()) == []


async def test_makerworld_add_needs_the_clients_signed_link_and_checks_its_host(world):
    svc, net, clock, sleeps, c = world
    with pytest.raises(FetchViaClient) as e:
        await svc.add("makerworld", "148368", {"profile_id": "381359"}, LibraryStore())
    assert e.value.payload["fetch_via_client"]["path"] == "/api/v1/design-service/instance/381359/f3mf?type=download"
    assert e.value.payload["kind"] == "download"
    with pytest.raises(SiteRefused) as e:
        await svc.add("makerworld", "148368", {"profile_id": "381359", "download_url": "https://bucket.oss-cn-x.aliyuncs.com/a.3mf"}, LibraryStore())
    assert e.value.status == 422 and e.value.extra["host"] == "bucket.oss-cn-x.aliyuncs.com"
    lib = LibraryStore()
    view, created = await svc.add("makerworld", "148368", {"profile_id": "381359",
                                                           "download_url": "https://makerworld.bblmw.com/makerworld/model/x/a.3mf?sig=1"}, lib)
    e = lib.entry(view["id"])
    assert created and e["source_site"] == "MakerWorld" and e["license"] == "Standard Digital File License"
    assert e["file"].endswith(".3mf")


async def test_makerworld_add_with_no_profile_says_none_was_chosen_not_that_it_is_missing(world):
    """938881: the page had not decoded, the app sent no profile, and the hub answered "That print profile is not on this model's
    page" five times. MUTATION: drop the empty-pick branch -> the 404 sentence comes back -> red."""
    svc, net, clock, sleeps, c = world
    with pytest.raises(SiteRefused) as e:
        await svc.add("makerworld", "148368", {}, LibraryStore())
    assert e.value.status == 422 and "did not say which print profile" in e.value.reason
    assert "not on this model's page" not in e.value.reason
    with pytest.raises(SiteRefused) as e:
        await svc.add("makerworld", "148368", {"profile_id": "999"}, LibraryStore())
    assert e.value.status == 404 and "not on this model's page" in e.value.reason


def test_a_saved_page_from_before_the_photo_fix_is_served_flat(tmp_path):
    """A page saved while `photo` was {url, by} is the copy served when MakerWorld cannot be asked; it must come back in the
    shape the app decodes. MUTATION: return the row unflattened -> red."""
    from printerpilot_hub.sites.service import RecentStore
    r = RecentStore(tmp_path / "recent.sqlite")
    r.put({"site": "makerworld", "id": "938881", "title": "Globe",
           "profiles": [{"id": "1", "photo": {"url": "https://makerworld.bblmw.com/a.jpg", "by": "Coffee & TV"}},
                        {"id": "2", "photo": {"by": "x"}}, {"id": "3"}]})
    got = r.get("makerworld", "938881")["profiles"]
    assert got[0]["photo"] == "https://makerworld.bblmw.com/a.jpg" and got[0]["photo_by"] == "Coffee & TV"
    assert "photo" not in got[1] and "photo" not in got[2]


async def test_a_refused_file_link_does_not_back_the_site_off(world):
    svc, net, clock, sleeps, c = world

    async def refused(url, dest, cap):
        return 403, None, None
    svc._download = refused
    with pytest.raises(SiteRefused) as e:
        await svc.add("printables", "2435", {}, LibraryStore())
    assert e.value.status == 502 and c.stand_down("printables") is None


# ---------------------------------------------------------------------------------------------- routes
@pytest.fixture
async def hub(isolated_dirs, world):
    svc, net, clock, sleeps, c = world
    store = RecordingStore(min_free_bytes=1)
    mgr = Manager(MemoryStore(), store=store)
    ctx = Context(manager=mgr, executor=Executor(mgr.get_driver, AuditLog()), cameras=CameraHub(mgr.driver_for_camera),
                  store=store, tokens=TokenStore(), started=time.time())
    ctx.sites = svc
    token = ctx.tokens.create("test")
    cl = TestClient(TestServer(build_app(ctx)))
    await cl.start_server()
    cl.h = {"Authorization": f"Bearer {token}"}
    cl.ctx, cl.net = ctx, net
    yield cl
    await ctx.cameras.close()
    await cl.close()
    store.close()


async def test_routes_answer_the_contract_shapes(hub):
    r = await hub.get("/v1/sites", headers=hub.h)
    body = await r.json()
    assert r.status == 200 and [s["site"] for s in body["sites"]] == ["makerworld", "printables", "thingiverse", "myminifactory"]
    assert {p["id"]: p["printables"] for p in body["my_printers"]} == {"sv08-max": "790", "bambu-a1": "711"}
    assert body["sites"][0]["why_not"]                               # no Chrome in the test: says so
    r = await hub.get("/v1/sites/makerworld/browse", headers=hub.h)
    b = await r.json()
    assert [c["title"] for c in b["chips"][:3]] == ["Trending", "Household", "Toys & Games"]
    r = await hub.get("/v1/sites/makerworld/models?chip=trending", headers=hub.h)
    assert r.status == 409 and (await r.json())["fetch_via_client"]["method"] == "GET"
    r = await hub.get("/v1/sites/printables/models/2435", headers=hub.h)
    assert r.status == 200 and (await r.json())["licence"]["code"] == "CC0"
    r = await hub.get("/v1/sites/recent", headers=hub.h)
    assert (await r.json())["items"][0]["id"] == "2435"
    r = await hub.post("/v1/sites/printables/models/2435/add", json={}, headers=hub.h)
    assert r.status == 201 and (await r.json())["item"]["name"] == "Sample benchy 01"
    assert hub.ctx.slicer is None                                     # adding never slices
    r = await hub.get("/v1/sites/nowhere/browse", headers=hub.h)
    b = await r.json()
    assert r.status == 404 and b["fallback_url"] and b["error"]


async def test_a_backed_off_site_answers_503_with_a_fallback(hub):
    hub.net.post_status = 500
    r = await hub.get("/v1/sites/printables/models?q=vase", headers=hub.h)
    b = await r.json()
    assert r.status == 503 and b["fallback_url"] == "https://www.printables.com/search/models?q=vase" and b["error"] and b["fix"]


# ------------------------------------------------------------------------- opening Online models is not slow
async def test_browse_warms_the_default_feed_and_the_apps_own_request_shares_that_one_trip(world):
    """Opening MakerWorld/Printables was laggy. The first page took 2-11 s because nothing started it until the screen asked. `browse`
    (the app calls it on opening) now starts it; the screen's request shares the same fetch.
    MUTATION: drop the `warm_default_feed` call in `browse` -> the first assertion goes red; drop the in-flight sharing in
    `_models_shared` -> the second goes red."""
    svc, net, clock, sleeps, c = world
    await svc.browse("printables")
    await svc._warm_task
    assert net.calls.count("post:ModelList") == 1, f"browse should have fetched the default feed: {net.calls}"
    # Now the SHARING: a fresh service, a warm-up begun, and the app's request arriving while it is still running.
    clock.t += 601
    svc.warm_default_feed("printables")
    page = await svc.models("printables", {})
    await svc._warm_task
    assert page["items"]
    assert net.calls.count("post:ModelList") == 2, f"one trip for the second round, not two: {net.calls}"


async def test_warming_is_polite_once_cached_and_once_in_flight_and_swallows_failure(world):
    """MUTATION: warm again when the page is cached, or let a failed warm-up raise out of `browse` -> red."""
    svc, net, clock, sleeps, c = world
    await svc.models("printables", {})
    n = len(net.calls)
    svc.warm_default_feed("printables")
    assert svc._warm_task is None and not svc._warming, "a cached default feed starts nothing"
    assert len(net.calls) == n
    clock.t += 601
    net.raise_on_post = OSError("network is down")
    svc.warm_default_feed("printables")
    svc.warm_default_feed("printables")                           # a second call while one runs starts nothing
    await svc._warm_task                                          # and a failed warm-up must not raise
    assert not svc._warming, "a failed warm-up leaves nothing running"


async def test_naming_the_trending_chip_is_the_same_listing_as_naming_nothing(world):
    """The Mac selects its first chip ("trending"), the phone selects none; both mean the default feed.
    MUTATION: drop the `chip == "trending"` normalisation in `models` -> the second call fetches again -> red."""
    svc, net, clock, sleeps, c = world
    a = await svc.models("printables", {})
    n = net.calls.count("post:ModelList")
    b = await svc.models("printables", {"chip": "trending"})
    assert net.calls.count("post:ModelList") == n and a["items"] == b["items"]
    await svc.models("printables", {"chip": "newest"})            # a different feed is still a different fetch
    assert net.calls.count("post:ModelList") == n + 1


async def test_a_mine_list_of_things_that_are_not_models_is_not_reported_as_nothing(world):
    """MakerWorld "Mine: Collections" said "Nothing here" though he has collections. The listing parser drops any row that is not a
    model, so a list of FOLDERS became zero cards. Rows that are not models are now a sentence of their own; a genuinely empty list is
    still empty.
    MUTATION: delete the `not items and rows` branch in `normalise` -> the first assertion is red (it returns an empty page)."""
    svc, net, clock, sleeps, c = world
    folders = {"hits": [{"id": 11, "name": "Gridfinity", "count": 40}, {"id": 12, "name": "Fidgets", "count": 9}], "total": 2}
    with pytest.raises(SiteRefused) as e:
        await svc.normalise("makerworld", "cards", folders, {"mine": "collections"})
    assert e.value.status == 422 and "your collections" in e.value.reason and "2 things" in e.value.reason
    empty = await svc.normalise("makerworld", "cards", {"hits": [], "total": 0}, {"mine": "collections"})
    assert empty["items"] == []
    ok = await svc.normalise("makerworld", "cards", {"hits": [{"id": 5, "title": "Benchy"}], "total": 1}, {"mine": "likes"})
    assert [i["id"] for i in ok["items"]] == ["5"]


async def test_the_mine_instruction_names_which_list_it_is(world):
    """So the refusal above can say 'your collections'. MUTATION: drop `"mine": which` from the context -> red."""
    svc, net, clock, sleeps, c = world
    with pytest.raises(FetchViaClient) as e:
        await svc.mine("makerworld", "collections", "")
    assert e.value.payload["context"]["mine"] == "collections"


# ---------------------------------------------------------------------------------------------- the chat's hand-over to the app
# The chat's add_model_to_library answered every MakerWorld download with "go and do it yourself". It now hands the one signed
# request to a connected app.
from printerpilot_hub.chat import sites_tool                                     # noqa: E402
from printerpilot_hub.chat.tools import ChatToolContext                          # noqa: E402
from printerpilot_hub.sites.client_fetch import ClientFetchBroker, NoAnswer, NoClient   # noqa: E402

SIGNED = "https://makerworld.bblmw.com/makerworld/model/x/a.3mf?sig=1"


async def _app(broker, answer, seen=None):
    """A fake Mac app: one long-poll, then the given answer for whatever it was handed."""
    job = await broker.next(frozenset({"makerworld"}), 5)
    if seen is not None:
        seen.append(job)
    broker.answer(job["id"], answer)


async def _poll_once(broker):
    """An app that has asked for work recently and is waiting again (so `reachable` is true)."""
    assert await broker.next(frozenset({"makerworld"}), 0) is None


async def test_the_chat_downloads_makerworld_through_the_apps_own_session(world):
    """MUTATION: put the old `_site_err` bounce back for FetchViaClient in `_add` -> nothing is added -> red."""
    svc, net, clock, sleeps, c = world
    lib = LibraryStore()
    await _poll_once(svc.client_fetch)
    seen = []
    app = asyncio.create_task(_app(svc.client_fetch, {"status": 200, "type": "application/json",
                                                       "text": json.dumps({"url": SIGNED, "name": "a.3mf"})}, seen))
    r = await sites_tool._add(ChatToolContext(printers=None, executor=None, sites=svc, library=lib),
                              {"site": "makerworld", "model_id": "148368", "profile_id": "381359"})
    await app
    assert r.ok, r.message
    assert seen[0]["fetch_via_client"]["path"] == "/api/v1/design-service/instance/381359/f3mf?type=download"
    assert lib.entry(r.data["library_id"])["source_site"] == "MakerWorld"


async def test_no_signed_in_app_is_said_plainly_and_nothing_is_added(world):
    """MUTATION: drop the `reachable` check -> the chat waits for an app that is not there -> NoAnswer, not NoClient -> red."""
    svc, net, clock, sleeps, c = world
    lib = LibraryStore()
    r = await sites_tool._add(ChatToolContext(printers=None, executor=None, sites=svc, library=lib),
                              {"site": "makerworld", "model_id": "148368", "profile_id": "381359"})
    assert not r.ok and r.data["needs"] == "signed_in_app" and "no PrinterPilot app signed in" in r.message
    assert lib.list_models() == []


async def test_a_sign_in_or_a_bot_check_is_handed_to_the_person_never_answered(world):
    """A 403, or a page that is not data (a check), is "sign in" in words and is not retried.
    MUTATION: drop `_needs_person` -> the html page reaches json.loads and says "error" -> red."""
    svc, net, clock, sleeps, c = world
    for answer in ({"status": 403, "type": "application/json", "text": "{}"},
                   {"status": 200, "type": "text/html", "text": "<html>Verify you are human</html>"}):
        lib = LibraryStore()
        await _poll_once(svc.client_fetch)
        seen = []
        app = asyncio.create_task(_app(svc.client_fetch, answer, seen))
        r = await sites_tool._add(ChatToolContext(printers=None, executor=None, sites=svc, library=lib),
                                  {"site": "makerworld", "model_id": "148368", "profile_id": "381359"})
        await app
        assert not r.ok and r.data["needs"] == "sign_in" and len(seen) == 1
        assert lib.list_models() == []


async def test_a_link_off_makerworlds_hosts_from_the_app_is_still_refused(world):
    """The app's answer goes through the same host allowlist as everything else. MUTATION: skip normalise -> red."""
    svc, net, clock, sleeps, c = world
    lib = LibraryStore()
    await _poll_once(svc.client_fetch)
    app = asyncio.create_task(_app(svc.client_fetch, {"status": 200, "type": "application/json",
                                                       "text": json.dumps({"url": "https://evil.example/a.3mf"})}))
    r = await sites_tool._add(ChatToolContext(printers=None, executor=None, sites=svc, library=lib),
                              {"site": "makerworld", "model_id": "148368", "profile_id": "381359"})
    await app
    assert not r.ok and "evil.example" in r.message and lib.list_models() == []


async def test_the_broker_hands_one_job_to_one_app_and_gives_up_on_a_silent_one():
    t = [0.0]
    b = ClientFetchBroker(clock=lambda: t[0])
    with pytest.raises(NoClient):
        await b.request({"site": "makerworld", "path": "/x"}, timeout=1)
    await _poll_once(b)
    t[0] += 61                                        # the app last asked for work over a minute ago
    with pytest.raises(NoClient):
        await b.request({"site": "makerworld", "path": "/x"}, timeout=1)
    await _poll_once(b)
    taker = asyncio.create_task(b.next(frozenset({"makerworld"}), 5))
    with pytest.raises(NoAnswer):                     # taken, never answered
        await b.request({"site": "makerworld", "path": "/x"}, timeout=0.2)
    job = await taker
    assert job["fetch_via_client"]["path"] == "/x"
    assert b.answer(job["id"], {"status": 200}) is False          # too late: the chat has moved on
    assert await b.next(frozenset({"makerworld"}), 0) is None     # and it is not handed out again


async def test_client_fetch_routes(hub):
    r = await hub.get("/v1/sites/client-fetch/next?wait=0", headers=hub.h)
    assert r.status == 422
    r = await hub.get("/v1/sites/client-fetch/next?sites=makerworld&wait=0", headers=hub.h)
    assert r.status == 204
    broker = hub.ctx.sites.client_fetch
    asked = asyncio.create_task(broker.request({"site": "makerworld", "method": "GET", "path": "/api/x"}, timeout=5))
    await asyncio.sleep(0)
    r = await hub.get("/v1/sites/client-fetch/next?sites=makerworld&wait=5", headers=hub.h)
    job = await r.json()
    assert r.status == 200 and job["fetch_via_client"]["path"] == "/api/x"
    r = await hub.post(f"/v1/sites/client-fetch/{job['id']}", headers=hub.h,
                       json={"status": 200, "type": "application/json", "text": "{}"})
    assert r.status == 200
    assert (await asked)["status"] == 200
    r = await hub.post("/v1/sites/client-fetch/nope", headers=hub.h, json={"status": 200})
    assert r.status == 404
    r = await hub.get("/v1/sites/client-fetch/next?sites=makerworld&wait=0")
    assert r.status == 401


# ---- switching a site off ------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("text, off", [("makerworld\n", {"makerworld"}), ("# mine\n Printables  # not this one\n\nthingiverse", {"printables", "thingiverse"}),
                                       ("", set()), ("makerwrld\nprintables\n", {"printables"})])
def test_the_off_file_names_the_sites_to_switch_off(tmp_path, text, off, caplog):
    """MUTANT: compare names without `.lower()`, or drop the comment strip. A misspelt name is logged."""
    (tmp_path / OFF_FILE).write_text(text)
    assert sites_switched_off(tmp_path) == off
    assert ("makerwrld" in caplog.text) == ("makerwrld" in text)


def test_no_off_file_means_every_site_is_on_and_an_unreadable_one_means_none_is(tmp_path):
    """MUTANT: answer `frozenset()` for a file that cannot be read: someone switched a site off and it would still be asked."""
    assert sites_switched_off(tmp_path) == frozenset()
    (tmp_path / OFF_FILE).write_bytes(b"\xff\xfe\x00maker")
    assert sites_switched_off(tmp_path) == set(service.SITES)


@pytest.mark.parametrize("site, mid", [("makerworld", "148368"), ("printables", "2435")])
async def test_a_site_switched_off_is_not_listed_and_never_asked_for_anything(world, site, mid):
    """MUTANT: check the switch in `sites()` only, or drop the check in `_printables` (the MakerWorld screens and the site list
    ask Printables for its printer names)."""
    svc, net, *_ = world
    net.chrome = Chrome(net)
    svc.switched_off = lambda: frozenset({site})
    assert site not in [r["site"] for r in (await svc.sites())["sites"]]
    for call in (lambda: svc.browse(site), lambda: svc.models(site, {"q": "box"}), lambda: svc.model(site, mid),
                 lambda: svc.comments(site, mid, ""), lambda: svc.designer(site, "9000000015", ""), lambda: svc.fits(site, mid),
                 lambda: svc.mine(site, "likes", ""), lambda: svc.normalise(site, "cards", {}, None),
                 lambda: svc.add(site, mid, {}, None)):
        with pytest.raises(SiteRefused) as e:
            await call()
        assert e.value.status == 404 and "switched off" in e.value.reason
    marks = {"makerworld": ("makerworld", "chrome:"), "printables": ("post:", "printables")}[site]
    assert not [c for c in net.calls if any(m in c for m in marks)], net.calls
