"""The cache of listings a live search already fetched, so "More like this" works on streamed results.

Not a crawl: nothing here makes a request. Every test names the MUTATION that turns it red; results are in the commit message.
The store is always under the per-test temporary data dir (conftest `isolated_dirs`), never the live ~/.local/share/printerpilot.
"""
import asyncio
import sqlite3
from pathlib import Path

import pytest

from ask_helpers import SeqProvider, install
from search_index_helpers import ITEMS, NOW, item, make_index
from test_agentic_search import DRAGONS_M, DRAGONS_P, FakeSite, Router, mk, route_sites, sse, types   # noqa: F401
from test_slicer_server import hub                                                                    # noqa: F401
from printerpilot_hub import paths
from printerpilot_hub.ask import agentic as ag
from printerpilot_hub.search_index import LocalIndex
from printerpilot_hub.search_index import local as local_mod
from printerpilot_hub.server import CTX


def fetched(n, at, **kw):
    """A listing as a live search returns it (list fields only, no detail)."""
    import dataclasses
    i = item(str(n), f"Dragon number {n}", **kw)
    return dataclasses.replace(i, fetched_at=at, detail_at="", description="")


async def run_stream(hub, router=None, **site_kw):
    ctx = hub.server.app[CTX]
    install(ctx, SeqProvider({}))
    ctx.llm.default_provider = lambda: router or Router()
    ctx.live_sites_factory = route_sites()[0]
    r = await hub.post("/v1/ask/ai-search/stream", headers=hub.h, json={"description": "a bendy dragon"})
    return r, sse(await r.text())


# ---------------------------------------------------------------------------------------------- the defect itself
async def test_an_item_found_by_a_streaming_run_is_afterwards_retrievable_by_get(hub):
    """MUTATION: drop `remember=remember` from the ask_agentic.search call in ask_ai_search_stream and idx.get returns None."""
    r, evs = await run_stream(hub)
    assert r.status == 200 and "find" in types(evs)
    idx = LocalIndex(paths.data_dir() / "search-index.sqlite")
    got = idx.get("printables:1")
    assert got is not None and got.title == "Flexi Dragon"
    assert idx.get("makerworld:11") is not None
    assert idx.get("printables:3") is not None, "a listing that was fetched but not judged good is kept too"


async def test_more_like_this_on_a_streaming_result_returns_picks_not_a_404(hub):
    """MUTATION: as above (no remember): the stage-2 call 404s. Also red if idx.around stops seeing cached neighbours."""
    await run_stream(hub)
    install(hub.server.app[CTX], SeqProvider({"overview": "Same family.", "picks": [{"id": "printables:2", "reason": "A smaller egg."}]}))
    r = await hub.post("/v1/ask/ai-search/similar", headers=hub.h, json={"description": "a bendy dragon", "id": "printables:1"})
    j = await r.json()
    assert r.status == 200 and j["curated"] is True and [p["id"] for p in j["picks"]] == ["printables:2"]


async def test_the_store_used_is_under_the_data_dir_the_test_isolated(hub):
    """Guards the harness, not the code: the cache writes only under the isolated data dir. (It stays green if _search_index is
    repointed at a fixed path while that path happens to be the test dir, so it is NOT a mutation-pinned test; the other tests'
    isolation rests on conftest's `isolated_dirs`.)"""
    await run_stream(hub)
    assert (paths.data_dir() / "search-index.sqlite").exists()
    assert "tmp" in str(paths.data_dir()).lower() or "pytest" in str(paths.data_dir())


async def test_an_abandoned_run_still_leaves_what_was_shown_reachable(tmp_path):
    """The customer leaves after the first find. MUTATION: call remember after the loop (or only for finds at the summary)
    instead of when each listing arrives, and nothing has been written when the generator is closed."""
    idx = LocalIndex(tmp_path / "i.sqlite")

    async def remember(items):
        idx.remember(items)
    gen = ag.search(Router(), "a bendy dragon", {"printables": FakeSite("printables", default=DRAGONS_P)}, remember=remember)
    async for ev in gen:
        if ev["type"] == "find":
            break
    await gen.aclose()
    assert idx.get(ev["item"]["id"]) is not None


async def test_a_cache_write_that_fails_does_not_fail_the_search_and_is_logged(hub, monkeypatch, caplog):
    """MUTATION: remove the try/except around `await remember(...)` in agentic.search: the stream dies before 'done'.
    MUTATION 2: swallow with a bare `pass` instead of log.exception: the log assertion goes red."""
    def boom(self, items, **kw):
        raise sqlite3.OperationalError("database is locked")
    monkeypatch.setattr(LocalIndex, "remember", boom)
    with caplog.at_level("ERROR", logger="printerpilot.agentic"):
        r, evs = await run_stream(hub)
    assert r.status == 200 and types(evs)[-2:] == ["summary", "done"] and "find" in types(evs)
    assert any("could not keep" in rec.getMessage() and rec.exc_info for rec in caplog.records)


# ---------------------------------------------------------------------------------------------- the bound
def test_the_cache_is_bounded_and_the_newest_survive(tmp_path):
    """MUTATION: delete the eviction block in LocalIndex.remember: the count is 30, not 10."""
    idx = LocalIndex(tmp_path / "i.sqlite")
    for batch in range(3):
        idx.remember([fetched(batch * 10 + k, f"2025-05-31T10:{batch:02d}:{k:02d}+00:00") for k in range(10)], cap=10)
    st = idx.status()
    assert st.items == 10
    assert idx.get("printables:29") is not None and idx.get("printables:0") is None
    db = sqlite3.connect(tmp_path / "i.sqlite")
    assert db.execute("SELECT COUNT(*) FROM search_fts").fetchone()[0] == 10, "evicted rows leave no search text behind"


def test_a_listing_seen_again_is_refreshed_so_it_outlives_one_seen_once(tmp_path):
    """MUTATION: drop fetched_at from the ON CONFLICT update: the old, re-seen row is evicted as the oldest."""
    idx = LocalIndex(tmp_path / "i.sqlite")
    idx.remember([fetched(1, "2025-05-31T10:36:00+00:00"), fetched(2, "2025-05-31T10:36:01+00:00")], cap=3)
    idx.remember([fetched(1, "2025-05-31T11:36:00+00:00")], cap=3)            # met again
    idx.remember([fetched(3, "2025-05-31T11:36:01+00:00"), fetched(4, "2025-05-31T11:36:02+00:00")], cap=3)
    assert idx.get("printables:1") is not None and idx.get("printables:2") is None


def test_eviction_never_touches_a_row_the_crawler_wrote(tmp_path):
    """MUTATION: make the eviction/ON CONFLICT clauses ignore the cache tag: crawled rows are deleted or overwritten."""
    idx = make_index(tmp_path)                         # 7 crawled, detail-read rows
    crawled_title = idx.get("printables:1").title
    clash = fetched(1, "2030-01-01T00:00:00+00:00")
    import dataclasses
    idx.remember([dataclasses.replace(clash, title="CHANGED BY CACHE")] + [fetched(100 + k, f"2025-05-31T10:36:{k:02d}+00:00") for k in range(5)], cap=2)
    assert idx.status().items == 7 + 2
    kept = idx.get("printables:1")
    assert kept.title == crawled_title and kept.detail_at == NOW, "a crawled row keeps its own data and its detail"
    assert all(idx.get(i.key) is not None for i in ITEMS)


def test_a_file_from_another_schema_version_is_not_wiped_by_a_search(tmp_path):
    """MUTATION: remove the is_stale() guard: _connect(create=True) discards the file and the original bytes are gone."""
    p = tmp_path / "i.sqlite"
    c = sqlite3.connect(p)
    c.execute("PRAGMA user_version = 99")
    c.execute("CREATE TABLE precious (x)")
    c.commit(); c.close()
    before = p.read_bytes()
    with pytest.raises(RuntimeError):
        LocalIndex(p).remember([fetched(1, "2025-05-31T10:36:00+00:00")])
    assert p.read_bytes() == before


def test_a_blocked_designer_is_not_brought_back_by_the_cache(tmp_path):
    """MUTATION: remove the _blocked() check in remember."""
    idx = LocalIndex(tmp_path / "i.sqlite")
    idx.drop(designer="someone")
    assert idx.remember([fetched(1, "2025-05-31T10:36:00+00:00")]) == 0 and idx.get("printables:1") is None


# ---------------------------------------------------------------------------------------------- the honest message
async def test_more_like_this_on_something_truly_absent_says_so_in_plain_english(hub):
    """MUTATION: put the old wording ('That one is no longer in the search index.') back and the jargon assertions go red."""
    install(hub.server.app[CTX], SeqProvider({"overview": "", "picks": []}))
    r = await hub.post("/v1/ask/ai-search/similar", headers=hub.h, json={"description": "x", "id": "printables:424242"})
    j = await r.json()
    assert r.status == 404
    text = " ".join(str(v) for v in j.values())
    assert "can't find that one" in text and "index" not in text.lower()
