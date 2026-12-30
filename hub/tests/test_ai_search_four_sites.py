"""AI search and the chat's model tools cover all four sites. Each docstring names the MUTATION that must turn it red. No test reaches a
real site."""
import pytest

from printerpilot_hub.chat import sites_tool
from printerpilot_hub.search_index.live import SiteStopped
from printerpilot_hub.sites.live_keyed import KeyedSiteLive, to_item
from printerpilot_hub.sites.service import SiteRefused


class FakeSites:
    def __init__(self, exc=None):
        self.exc, self.asked, self.on = exc, [], ("makerworld", "printables", "thingiverse", "myminifactory")

    def site_ids(self):
        return self.on

    async def models(self, site, q):
        self.asked.append((site, q))
        if self.exc:
            raise self.exc
        return {"items": [{"site": site, "id": "585580", "title": "Cable clip", "url": "https://www.thingiverse.com/thing:585580",
                           "image": "https://cdn.thingiverse.com/picture_2d7116.png", "designer": {"name": "sample_maker"}, "likes": 1061,
                           "downloads": None, "rating": None, "paid": False},
                          {"site": site, "id": "", "title": "no id"}]}


async def test_a_keyed_site_search_returns_index_rows_attributed_to_their_site():
    """MUTANT: build the row with a fixed source, or keep a card with no id."""
    s = FakeSites()
    got = await KeyedSiteLive(s, "thingiverse").search("cable clip 6mm")
    assert [(i.source, i.source_id, i.title, i.designer) for i in got] == [("thingiverse", "585580", "Cable clip", "sample_maker")]
    assert s.asked == [("thingiverse", {"q": "cable clip 6mm"})]


async def test_a_refusal_is_a_site_stopped_the_loop_reports():
    """MUTANT: let SiteRefused escape (the whole AI search would fail instead of saying one site was not searched)."""
    e = SiteRefused(503, "MyMiniFactory needs PrinterPilot's own key.", "https://www.myminifactory.com", kind="no_key")
    with pytest.raises(SiteStopped) as got:
        await KeyedSiteLive(FakeSites(e), "myminifactory").search("x")
    assert "MyMiniFactory was not searched" in got.value.reason and got.value.kind == "no_key"


def test_the_chat_tools_know_all_four_sites():
    """MUTANT: drop thingiverse or myminifactory from chat SITES."""
    assert set(sites_tool.SITES) == {"makerworld", "printables", "thingiverse", "myminifactory"}


async def test_the_live_search_fans_out_to_all_four_sites(monkeypatch, isolated_dirs):
    """MUTANT: leave the two keyed sites out of `_live_sites_and_budget`."""
    from printerpilot_hub import server
    from printerpilot_hub.credentials import MemoryStore
    from printerpilot_hub.manager import Manager

    class Ctx:
        live_search = None
        live_sites_factory = None
        sites = FakeSites()
        manager = Manager(MemoryStore())
    sites, _ = await server._live_sites_and_budget(Ctx)
    assert set(sites) == {"makerworld", "printables", "thingiverse", "myminifactory"}
    assert isinstance(sites["thingiverse"], KeyedSiteLive) and sites["myminifactory"].name == "myminifactory"

    Ctx.sites.on = ("thingiverse",)                        # MUTANT: search a site the person switched off
    assert set((await server._live_sites_and_budget(Ctx))[0]) == {"thingiverse"}


def test_to_item_tolerates_missing_counts():
    i = to_item({"site": "myminifactory", "id": "1", "title": "t", "designer": None, "likes": None}, "2026-10-30T00:00:00+00:00")
    assert i.likes == 0 and i.designer == "" and i.key == "myminifactory:1"
