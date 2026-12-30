"""Thingiverse, natively, through its published API with PrinterPilot's OWN app key. Fixtures are built from the published OpenAPI schema
(thing, file, user, comment), not a live answer: no key existed when this was written.

No test reaches a real site, and none reads the real Keychain (`SiteKeys` gets a `MemoryStore`). Each test names the MUTATION
that must turn it red.
"""
import json
from pathlib import Path

import pytest

from printerpilot_hub.credentials import MemoryStore
from printerpilot_hub.library import LibraryStore
from printerpilot_hub.search_index.live import Courtesy
from printerpilot_hub.sites import SiteRefused, SitesService
from printerpilot_hub.sites import thingiverse as tv
from printerpilot_hub.sites.keys import ACCOUNT, SiteKeys

F = Path(__file__).parent / "fixtures" / "sites"
KEY = "tv-app-token-0123456789"


def load(name):
    return json.loads((F / name).read_text())


class Clock:
    def __init__(self):
        self.t = 1_800_000_000.0

    def __call__(self):
        return self.t


class Net:
    def __init__(self):
        self.calls: list[tuple[str, dict | None]] = []
        self.status: dict[str, int] = {}
        self.robots = (200, "User-agent: *\nDisallow: /*/zip\nDisallow: /download:*\nDisallow: /login*\n")
        self.file_bytes = b"solid benchy\n" + b"x" * 4000

    async def text(self, url):
        self.calls.append((f"robots:{url}", None))
        return self.robots[0], self.robots[1], None

    async def get_json(self, url, headers=None):
        self.calls.append((url, headers))
        path = url.replace(tv.API, "")
        for prefix, status in self.status.items():
            if path.startswith(prefix):
                return status, ({"error": "no", "code": status} if status in (401, 404) else None), None
        if path.startswith("/search/"):
            return 200, load("thingiverse_search.json"), None
        if path.startswith("/things/") and path.endswith("/files"):
            return 200, load("thingiverse_files.json"), None
        if "/root-comments" in path:
            return 200, load("thingiverse_comments.json"), None
        if path.startswith("/things/"):
            return 200, load("thingiverse_thing.json"), None
        if path.startswith("/users/") and "/things" in path:
            return 200, [load("thingiverse_thing.json")], None
        if path.startswith("/users/"):
            return 200, load("thingiverse_user.json"), None
        if path.startswith("/categories"):
            return 200, load("thingiverse_categories.json"), None
        return 404, {"error": "no"}, None

    async def download(self, url, dest, cap, headers=None):
        self.calls.append((f"download:{url}", headers))
        dest.write_bytes(self.file_bytes)
        return 200, {"bytes": len(self.file_bytes), "content_type": "application/octet-stream"}, None

    async def post(self, body):
        # Printables answers only `sites()`'s printer-list lookup (his printers, matched by name); nothing Thingiverse does
        # may reach it.
        self.calls.append((f"printables:{body.get('operationName')}", None))
        return 503, None, None

    async def get_fetcher(self):
        return None


async def _none():
    return []


def service(tmp_path, net, *, key: str | None = KEY):
    store = MemoryStore()
    if key is not None:
        store.data[ACCOUNT] = {"key": key}
    clock = Clock()
    c = Courtesy(tmp_path / "c.json", delay=1.0, daily_cap=2000, clock=clock, sleep=_nosleep)
    return SitesService(tmp_path, printers=_none, filaments=_none, courtesy=c, post=net.post, text=net.text,
                        get_json=net.get_json, get_fetcher=net.get_fetcher, download=net.download, clock=clock,
                        keys=SiteKeys({"thingiverse": store}))


async def _nosleep(_):
    return None


# ------------------------------------------------------------------------------------------------ pure parsers
def test_cards_read_the_published_thing_shape_and_drop_what_is_not_a_model():
    """MUTANT: read `like_count` from the wrong key, or keep a hit with no id."""
    items, nxt, total = tv.cards_from(load("thingiverse_search.json"), 1)
    assert [c["id"] for c in items] == ["504114", "1104802"] and total == 2 and nxt is None
    b = items[0]
    assert b["url"] == "https://www.thingiverse.com/thing:504114" and b["likes"] == 80855 and b["downloads"] == 3169879
    assert b["designer"] == {"id": "CreativeTools", "name": "CreativeTools",
                             "avatar": "https://cdn.thingiverse.com/renders/b3/a5/0c/45/3f/CT_thumb_medium.jpg"}
    assert b["image"].endswith("_thumb_large.JPG") and b["badges"] == ["featured"] and b["paid"] is False
    assert items[1]["likes"] == 12 and items[1]["image"] == "https://cdn.thingiverse.com/renders/aa/planter_thumb.jpg"


def test_a_full_page_offers_the_next_page():
    rows = [{"id": i, "name": f"m{i}"} for i in range(tv.PAGE)]
    assert tv.cards_from({"total": 100, "hits": rows}, 1)[1] == "2"
    assert tv.cards_from({"total": 30, "hits": rows}, 1)[1] is None
    assert tv.cards_from({"nope": 1}, 1) is None


def test_the_model_page_lists_every_file_by_its_own_name_and_keeps_the_licence():
    """MUTANT: drop `allows_derivatives` from the licence, or call a .pdf an STL."""
    page = tv.model_page(load("thingiverse_thing.json"), load("thingiverse_files.json"))
    assert page["licence"]["code"] == "BY-ND" and page["licence"]["remix_ok"] is False
    assert [(f["id"], f["kind"]) for f in page["files"]] == [("file:7633413", "stl"), ("file:1223855", "other"),
                                                             ("file:1223856", "3mf")]
    assert page["profiles"] == [] and page["designer"]["url"] == "https://www.thingiverse.com/CreativeTools"
    assert page["stats"]["makes"] == 4518 and page["tags"] == ["benchy", "calibration"]
    assert all(i["url"].startswith("https://cdn.thingiverse.com/") for i in page["images"]) and len(page["images"]) == 2
    text = json.dumps(page["description"])
    assert "Creative Tools" in text and "alert" not in text and "<" not in text


def test_search_paths_are_the_documented_ones():
    assert tv.search_path("benchy boat", page=2, sort="relevant") == \
        "/search/benchy%20boat/?type=things&page=2&per_page=30&sort=relevant"
    assert tv.search_path("", page=1, sort="popular", category="73", featured=True) == \
        "/search/?type=things&page=1&per_page=30&sort=popular&category_id=73&is_featured=1"
    assert tv.search_path("a/b", page=1, sort="relevant").startswith("/search/a%2Fb/")


# ------------------------------------------------------------------------------------------------ the service
async def test_with_no_key_the_site_is_listed_with_a_reason_and_nothing_is_asked(tmp_path):
    """The customer is never asked for a key: the site says why it is not native and opens on the web.
    MUTANT: drop the `NO_KEY` branch in `sites()` or in `_tv`."""
    net = Net()
    svc = service(tmp_path, net, key=None)
    listed = {s["site"]: s for s in (await svc.sites())["sites"]}
    assert listed["thingiverse"]["why_not"].startswith("Thingiverse needs PrinterPilot's own Thingiverse app key")
    # MUTATION: drop `needs_key` from the overview -> Make shows a site this hub cannot search -> red.
    assert listed["thingiverse"]["needs_key"] is True and listed["printables"]["needs_key"] is False
    with pytest.raises(SiteRefused) as e:
        await svc.models("thingiverse", {"q": "benchy"})
    assert e.value.status == 503 and e.value.fallback_url.startswith("https://www.thingiverse.com/search?q=benchy")
    assert not any(tv.API in c[0] for c in net.calls)


async def test_search_sends_the_key_only_to_the_api_after_robots(tmp_path):
    """MUTANT: skip `_robots("thingiverse")`, or send the request without the Authorization header."""
    net = Net()
    svc = service(tmp_path, net)
    out = await svc.models("thingiverse", {"q": "benchy"})
    assert [c["id"] for c in out["items"]] == ["504114", "1104802"]
    assert not any(c[0].startswith("printables:") for c in net.calls), "a Thingiverse search asks Printables nothing"
    assert net.calls[0][0] == "robots:https://api.thingiverse.com/robots.txt"
    url, headers = net.calls[1]
    assert url == "https://api.thingiverse.com/search/benchy/?type=things&page=1&per_page=30&sort=relevant"
    assert headers == {"Authorization": f"Bearer {KEY}"}
    assert KEY not in json.dumps(out)


async def test_robots_disallowing_search_stops_it(tmp_path):
    net = Net()
    net.robots = (200, "User-agent: *\nDisallow: /search/\n")
    svc = service(tmp_path, net)
    with pytest.raises(SiteRefused) as e:
        await svc.models("thingiverse", {"q": "benchy"})
    assert "robots.txt" in e.value.reason and not any(c[0].startswith(tv.API + "/search") for c in net.calls)


async def test_a_refused_key_is_said_plainly_and_does_not_back_the_site_off(tmp_path):
    """MUTANT: let a 401 reach Courtesy, which reads it as a bot check and backs off for a day."""
    net = Net()
    net.status["/search/"] = 401
    svc = service(tmp_path, net)
    with pytest.raises(SiteRefused) as e:
        await svc.models("thingiverse", {"q": "benchy"})
    assert "refused PrinterPilot's own key" in e.value.reason and KEY not in e.value.reason
    assert svc.c.stand_down("thingiverse") is None


async def test_browse_offers_feeds_and_categories(tmp_path):
    net = Net()
    b = await service(tmp_path, net).browse("thingiverse")
    assert [c["id"] for c in b["chips"]] == ["popular", "newest", "featured", "category:73", "category:63"]
    assert {s["id"] for s in b["search_sorts"]} == {"relevant", "popular", "newest", "makes"}


async def test_a_feed_chip_and_a_category_reach_the_search(tmp_path):
    net = Net()
    svc = service(tmp_path, net)
    await svc.models("thingiverse", {"chip": "featured"})
    await svc.models("thingiverse", {"chip": "category:73", "sort": "newest"})
    asked = [u for u, _ in net.calls if u.startswith(tv.API + "/search")]
    assert asked == [tv.API + "/search/?type=things&page=1&per_page=30&sort=popular&is_featured=1",
                     tv.API + "/search/?type=things&page=1&per_page=30&sort=newest&category_id=73"]


async def test_the_model_page_and_designer(tmp_path):
    net = Net()
    svc = service(tmp_path, net)
    page = await svc.model("thingiverse", "504114")
    assert page["title"].startswith("Sample model 01") and len(page["files"]) == 3
    assert [c["author"]["name"] for c in page["comments_preview"]] == ["maker1"]       # the deleted one is gone
    d = await svc.designer("thingiverse", "CreativeTools", "")
    assert d["designer"]["followers"] == 9828 and d["designer"]["bio"] == "We make tools." and d["items"][0]["id"] == "504114"
    with pytest.raises(SiteRefused):
        await svc.designer("thingiverse", "../etc", "")


async def test_a_deleted_thing_is_a_404_not_a_backoff(tmp_path):
    net = Net()
    net.status["/things/"] = 404
    svc = service(tmp_path, net)
    with pytest.raises(SiteRefused) as e:
        await svc.model("thingiverse", "1")
    assert e.value.status == 404 and svc.c.stand_down("thingiverse") is None


async def test_adding_a_file_uses_the_tracked_api_download_with_the_key(tmp_path):
    """MUTANT: download from the CDN's direct_url (its robots.txt disallows it), or drop the key from the download."""
    net = Net()
    svc = service(tmp_path, net)
    lib = LibraryStore(tmp_path / "lib")
    item, created = await svc.add("thingiverse", "504114", {"file_id": "file:7633413"}, lib)
    assert created and item["id"]
    dl = [(u, h) for u, h in net.calls if u.startswith("download:")]
    assert dl == [("download:https://api.thingiverse.com/files/7633413/download", {"Authorization": f"Bearer {KEY}"})]
    again, created2 = await svc.add("thingiverse", "504114", {"file_id": "file:7633413"}, lib)
    assert not created2 and len([u for u, _ in net.calls if u.startswith("download:")]) == 1


async def test_with_no_file_named_it_adds_the_first_model_file(tmp_path):
    net = Net()
    svc = service(tmp_path, net)
    await svc.add("thingiverse", "504114", {}, LibraryStore(tmp_path / "lib"))
    assert ("download:https://api.thingiverse.com/files/7633413/download",
            {"Authorization": f"Bearer {KEY}"}) in net.calls


async def test_his_own_lists_are_not_offered_and_the_client_never_fetches_thingiverse(tmp_path):
    svc = service(tmp_path, Net())
    with pytest.raises(SiteRefused) as e:
        await svc.mine("thingiverse", "likes", "")
    assert e.value.status == 404
    with pytest.raises(SiteRefused) as e:
        await svc.normalise("thingiverse", "cards", {}, None)
    assert e.value.status == 422


def test_the_key_is_cached_and_a_new_one_replaces_it():
    store = MemoryStore()
    t = [0.0]
    keys = SiteKeys({"thingiverse": store}, clock=lambda: t[0])
    assert keys.get("thingiverse") is None
    keys.put("thingiverse", "  abc  ")
    assert keys.get("thingiverse") == "abc"
    store.data[ACCOUNT] = {"key": "changed-behind-its-back"}
    assert keys.get("thingiverse") == "abc"                  # cached
    t[0] += 61
    assert keys.get("thingiverse") == "changed-behind-its-back"
    assert keys.clear("thingiverse") and keys.get("thingiverse") is None


async def test_measuring_fetches_the_model_file_through_the_tracked_download(tmp_path):
    """The fit check downloads ONE model file, the same way as an add. MUTANT: route Thingiverse through `_printables_link`."""
    from printerpilot_hub.sites.service import Unmeasurable
    net = Net()
    svc = service(tmp_path, net)
    try:
        await svc.measure_file("thingiverse", "504114")
    except Unmeasurable:
        pass                                       # the fake bytes are not a real mesh; which URL was fetched is the point
    dl = [(u, h) for u, h in net.calls if u.startswith("download:")]
    assert dl and dl[0] == ("download:https://api.thingiverse.com/files/7633413/download", {"Authorization": f"Bearer {KEY}"})


def test_the_owner_sets_the_key_from_standard_input_never_an_argument(monkeypatch, capsys):
    """MUTANT: accept a key with spaces, or echo the key back."""
    import argparse
    import io
    from printerpilot_hub import __main__ as cli
    from printerpilot_hub.sites import keys as keymod
    store = MemoryStore()
    monkeypatch.setattr(keymod, "default_store", lambda service: store)
    ok = cli._site_key(argparse.Namespace(site="thingiverse", status=False, clear=False), io.StringIO(KEY + "\n"))
    out = capsys.readouterr()
    assert ok == 0 and store.data[ACCOUNT] == {"key": KEY} and KEY not in out.out + out.err
    assert cli._site_key(argparse.Namespace(site="thingiverse", status=False, clear=False), io.StringIO("two words\n")) == 2
    assert store.data[ACCOUNT] == {"key": KEY}


def test_a_size_off_the_cdn_is_skipped_not_the_whole_picture():
    """Measured on thing 585580: the large display size is not on cdn.thingiverse.com, and the page showed NO picture.
    MUTANT: take the first size whatever its host, then refuse it."""
    im = {"url": "https://cdn.thingiverse.com/renders/c1/picture_99b47c.png",
          "sizes": [{"type": "display", "size": "large", "url": "https://resize.thingiverse.com/?url=x"},
                    {"type": "thumb", "size": "large", "url": "https://cdn.thingiverse.com/renders/c1/picture_99b47c.png"}]}
    big, small = tv._image(im)
    assert big == "https://cdn.thingiverse.com/renders/c1/picture_99b47c.png" and small == big
    page = tv.model_page({"id": 1, "name": "x", "default_image": im}, [])
    assert len(page["images"]) == 1
