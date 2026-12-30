"""MyMiniFactory, natively, through its published API with PrinterPilot's OWN key. Fixtures are built from the published OpenAPI schema,
not a live answer: no key existed when this was written.

No test reaches a real site or reads the real Keychain. Each test names the MUTATION that must turn it red.
"""
import json
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest

from printerpilot_hub.credentials import MemoryStore
from printerpilot_hub.library import LibraryStore
from printerpilot_hub.search_index.live import Courtesy
from printerpilot_hub.sites import SiteRefused, SitesService
from printerpilot_hub.sites import myminifactory as mmf
from printerpilot_hub.sites.keys import ACCOUNT, SiteKeys
from printerpilot_hub.sites.service import Unmeasurable

F = Path(__file__).parent / "fixtures" / "sites"
KEY = "mmf-key-0123456789"


def load(name):
    return json.loads((F / name).read_text())


class Net:
    def __init__(self):
        self.calls: list[tuple[str, dict | None]] = []
        self.status: dict[str, int] = {}
        # The real file: a permissive group, then a later `*` group disallowing /api/.
        self.robots = (200, "User-agent: *\nContent-Signal: search=yes,ai-train=no,use=reference\nAllow: /\n\n"
                            "User-agent: *\nDisallow: /api/\nDisallow: /tag/\n")

    async def text(self, url):
        self.calls.append((f"robots:{url}", None))
        return self.robots[0], self.robots[1], None

    async def get_json(self, url, headers=None):
        self.calls.append((url, headers))
        path = urlparse(url).path.replace("/api/v2", "")
        for prefix, status in self.status.items():
            if path.startswith(prefix):
                return status, ({"status": status, "error": "access_denied"} if status in (401, 403, 404) else None), None
        if path == "/search":
            return 200, load("myminifactory_search.json"), None
        if path.endswith("/files"):
            return 200, load("myminifactory_files.json"), None
        if path.endswith("/comments"):
            return 200, load("myminifactory_comments.json"), None
        if path.startswith("/objects/"):
            return 200, load("myminifactory_object.json"), None
        if path.startswith("/users/") and path.endswith("/objects"):
            return 200, load("myminifactory_search.json"), None
        if path.startswith("/users/"):
            return 200, load("myminifactory_user.json"), None
        if path == "/categories":
            return 200, load("myminifactory_categories.json"), None
        return 404, {"error": "no"}, None

    async def download(self, url, dest, cap, headers=None):
        self.calls.append((f"download:{url}", headers))
        raise AssertionError("MyMiniFactory files never come through the hub")

    async def post(self, body):
        self.calls.append((f"printables:{body.get('operationName')}", None))
        return 503, None, None

    async def get_fetcher(self):
        return None


async def _none():
    return []


async def _nosleep(_):
    return None


class Clock:
    t = 1_800_000_000.0

    def __call__(self):
        return self.t


def service(tmp_path, net, *, key=KEY):
    store = MemoryStore()
    if key is not None:
        store.data[ACCOUNT] = {"key": key}
    clock = Clock()
    c = Courtesy(tmp_path / "c.json", delay=1.0, daily_cap=2000, clock=clock, sleep=_nosleep)
    return SitesService(tmp_path, printers=_none, filaments=_none, courtesy=c, post=net.post, text=net.text,
                        get_json=net.get_json, get_fetcher=net.get_fetcher, download=net.download, clock=clock,
                        keys=SiteKeys({"myminifactory": store}))


def api_calls(net):
    return [u for u, _ in net.calls if u.startswith(mmf.API)]


# ------------------------------------------------------------------------------------------------ pure parsers
def test_cards_read_the_published_object_shape():
    """MUTANT: ignore the `store` licence (a paid model shown as free), or keep a row with no id."""
    items, nxt, total = mmf.cards_from(load("myminifactory_search.json"), 1)
    assert [c["id"] for c in items] == ["78219", "600"] and total == 2 and nxt is None
    d = items[0]
    assert d["url"] == "https://www.myminifactory.com/object/3d-print-dragon-planter-78219" and d["likes"] == 321
    assert d["image"] == "https://dl4.myminifactory.com/object-assets/1/thumb.jpg"       # the PRIMARY image, not the first
    assert d["designer"]["id"] == "sample_maker" and d["badges"] == ["featured"] and d["paid"] is False
    assert items[1]["paid"] is True and items[1]["image"] is None


def test_the_model_page_keeps_the_licence_flags_and_only_the_sites_own_images():
    """MUTANT: drop the `commercial-use` flag, or accept an image from another host."""
    page = mmf.model_page(load("myminifactory_object.json"), load("myminifactory_files.json"))
    assert page["licence"]["commercial_ok"] is False and page["licence"]["remix_ok"] is True
    assert [(f["id"], f["kind"], f["size"]) for f in page["files"]] == [("file:991", "stl", 2048000), ("file:992", "other", 100)]
    assert all(f["download"] == "site" for f in page["files"])
    assert all("evil" not in json.dumps(i) for i in page["images"]) and page["images"][0]["url"].endswith("/std.jpg")
    assert page["designer"]["url"] == "https://www.myminifactory.com/users/sample_maker" and page["category"] == "Home"
    text = json.dumps(page["description"])
    assert "dragon" in text and "<" not in text and "iframe" not in text


def test_search_paths():
    assert mmf.search_path("dragon planter", page=2, sort="relevant") == "/search?page=2&per_page=30&q=dragon%20planter"
    assert mmf.search_path("", page=1, sort="popularity", category="7", featured=True) == \
        "/search?page=1&per_page=30&sort=popularity&order=desc&cat=7&featured=1"


# ------------------------------------------------------------------------------------------------ the service
async def test_with_no_key_it_is_listed_with_a_reason_and_nothing_is_asked(tmp_path):
    net = Net()
    svc = service(tmp_path, net, key=None)
    listed = {s["site"]: s for s in (await svc.sites())["sites"]}
    assert listed["myminifactory"]["why_not"].startswith("MyMiniFactory needs PrinterPilot's own MyMiniFactory API key")
    # MUTATION: drop `needs_key` from the overview -> Make shows a site this hub cannot search -> red.
    assert listed["myminifactory"]["needs_key"] is True and listed["printables"]["needs_key"] is False
    with pytest.raises(SiteRefused) as e:
        await svc.models("myminifactory", {"q": "dragon"})
    assert e.value.status == 503 and e.value.fallback_url == "https://www.myminifactory.com/search/?query=dragon"
    assert api_calls(net) == []


async def test_search_puts_the_key_in_the_call_only_after_robots_and_never_in_the_answer(tmp_path):
    """Robots is NOT read for the keyed API (official API with an issued key; the real robots.txt disallows /api/ for `*`).
    MUTANT: drop `myminifactory` from ROBOTS_EXEMPT_KEYED_API (every search is refused), or drop the `key` parameter."""
    net = Net()
    svc = service(tmp_path, net)
    out = await svc.models("myminifactory", {"q": "dragon"})
    assert [c["id"] for c in out["items"]] == ["78219", "600"]
    assert not any(c[0].startswith("robots:") for c in net.calls)
    [url] = api_calls(net)
    q = parse_qs(urlparse(url).query)
    assert urlparse(url).path == "/api/v2/search" and q["key"] == [KEY] and q["q"] == ["dragon"]
    assert KEY not in json.dumps(out)
    assert not any(c[0].startswith("printables:") for c in net.calls)


async def test_a_refused_key_is_said_plainly_and_does_not_back_the_site_off(tmp_path):
    net = Net()
    net.status["/search"] = 401
    svc = service(tmp_path, net)
    with pytest.raises(SiteRefused) as e:
        await svc.models("myminifactory", {"q": "dragon"})
    assert "refused PrinterPilot's own key" in e.value.reason and KEY not in json.dumps(e.value.body())
    assert svc.c.stand_down("myminifactory") is None


async def test_browse_feeds_categories_and_the_popular_default(tmp_path):
    net = Net()
    svc = service(tmp_path, net)
    b = await svc.browse("myminifactory")
    assert [c["id"] for c in b["chips"]] == ["popular", "newest", "featured", "category:7", "category:9"]
    await svc.models("myminifactory", {"chip": "newest"})
    await svc.models("myminifactory", {"chip": "category:9"})
    paths = [urlparse(u).path + "?" + "&".join(p for p in urlparse(u).query.split("&") if not p.startswith("key="))
             for u in api_calls(net) if "/search" in u]
    for want in ("/api/v2/search?page=1&per_page=30&sort=date&order=desc",              # Newest
                 "/api/v2/search?page=1&per_page=30&sort=popularity&order=desc&cat=9"):  # a category, popular first
        assert want in paths, paths


async def test_model_page_comments_and_designer(tmp_path):
    net = Net()
    svc = service(tmp_path, net)
    page = await svc.model("myminifactory", "78219")
    assert page["title"] == "Sample dragon 03" and page["comments_preview"][0]["is_make"] is True
    d = await svc.designer("myminifactory", "sample_maker", "")
    assert d["designer"]["followers"] == 5000 and d["designer"]["bio"] == "Minis for all" and d["items"][0]["id"] == "78219"


async def test_adding_sends_him_to_the_sites_page_to_download_it_himself(tmp_path):
    """A key cannot download (the spec: download_url is "Available ONLY with Oauth connected User"). The hub never tries.
    MUTANT: route MyMiniFactory into the Printables/Thingiverse download branch."""
    net = Net()
    svc = service(tmp_path, net)
    with pytest.raises(SiteRefused) as e:
        await svc.add("myminifactory", "78219", {"file_id": "file:991"}, LibraryStore(tmp_path / "lib"))
    assert e.value.status == 403 and e.value.fallback_url == "https://www.myminifactory.com/object/3d-print-dragon-planter-78219"
    assert e.value.extra.get("kind") == "sign_in" and not any(c[0].startswith("download:") for c in net.calls)
    with pytest.raises(Unmeasurable):
        await svc.measure_file("myminifactory", "78219")


async def test_his_lists_and_client_fetches_are_not_offered(tmp_path):
    svc = service(tmp_path, Net())
    with pytest.raises(SiteRefused) as e:
        await svc.mine("myminifactory", "likes", "")
    assert e.value.status == 404
    with pytest.raises(SiteRefused) as e:
        await svc.normalise("myminifactory", "cards", {}, None)
    assert e.value.status == 422
