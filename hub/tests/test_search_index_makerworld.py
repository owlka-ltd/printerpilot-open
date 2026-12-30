"""The MakerWorld source: profiles are the unit, the browser is behind an interface, and any bot check stops the run."""

import pytest

from search_index_helpers import NOW
from printerpilot_hub.search_index import LocalIndex, makerworld as mw

ROBOTS = "User-agent: *\nAllow: /\nDisallow: /sign-up\nDisallow: /my\nDisallow: /*/my\nDisallow: /policies\n"


def hit(i, title="Thing", **kw):
    return {"id": i, "title": title, "slug": "thing", "cover": f"https://makerworld.bblmw.com/x/picture_1285a0.png", "likeCount": 5,
            "downloadCount": 50 + i, "score": 4.5, "createTime": "2026-01-01T00:00:00Z", "designCreator": {"name": "alice"}, **kw}


def test_robots_is_read_with_wildcards_and_the_longest_match_wins():
    assert mw.robots_allows(ROBOTS, "/api/v1/search-service/select/design2")
    assert not mw.robots_allows(ROBOTS, "/en/my/uploads") and not mw.robots_allows(ROBOTS, "/policies/x")
    assert mw.robots_allows("User-agent: *\nDisallow: /api/\nAllow: /api/v1/search", "/api/v1/search-service") is True
    assert not mw.robots_allows("User-agent: *\nDisallow: /api/", "/api/v1/x")
    assert mw.robots_allows("User-agent: googlebot\nDisallow: /", "/anything")           # not our group


def test_a_design_not_yet_read_is_not_described_as_having_no_listed_time():
    """MUTATION: remove the `not self.detail_at` branch and an unread design claims the designer listed no time."""
    from dataclasses import replace
    from search_index_helpers import item
    unread = replace(item("1", "x"), detail_at="")
    assert unread.time_note.startswith("Print time not read yet") and "No print time listed" not in unread.time_note
    assert item("2", "y").time_note.startswith("No print time listed")


# ---------------------------------------------------------------------------------------------------- review round 2
def test_dropping_a_designer_we_have_not_indexed_yet_still_keeps_them_out(tmp_path):
    """MUTATION: write the block only for sources found among deleted rows (the old code) and this brings alice back."""
    idx = LocalIndex(tmp_path / "i.sqlite")
    assert idx.drop(designer="alice") == 0
    idx.upsert([mw.to_item(hit(1), NOW), mw.to_item({**hit(2), "designCreator": {"name": "bob"}}, NOW)])
    assert idx.get("makerworld:1") is None and idx.get("makerworld:2") is not None
    assert idx.is_blocked("makerworld", "alice") and idx.is_blocked("printables", "alice") and not idx.is_blocked("makerworld", "bob")


def test_a_designer_block_is_not_a_whole_site_block(tmp_path):
    idx = LocalIndex(tmp_path / "i.sqlite")
    idx.drop(designer="alice")
    assert not idx.is_blocked("makerworld") and not idx.is_blocked("printables", "")


class _WS:
    """A DevTools socket that never answers (or that is closed), to prove the crawl cannot hang in silence."""
    def __init__(self, closed=False):
        self.closed = closed

    async def send_str(self, s):
        pass

    async def receive(self):
        import aiohttp
        if self.closed:
            return type("M", (), {"type": aiohttp.WSMsgType.CLOSED, "data": None})()
        await __import__("asyncio").sleep(3600)


async def test_a_browser_that_never_answers_times_out_instead_of_hanging_the_run():
    """MUTATION: remove the asyncio.wait_for in ChromeFetcher._eval and this test hangs until the suite's own timeout."""
    f = mw.ChromeFetcher(timeout=0.2)
    f._ws = _WS()
    with pytest.raises(TimeoutError):
        await f.fetch_json("/api/v1/x")


async def test_a_closed_browser_raises_instead_of_waiting():
    f = mw.ChromeFetcher(timeout=5)
    f._ws = _WS(closed=True)
    with pytest.raises(ConnectionError):
        await f.fetch_json("/api/v1/x")


def test_the_chosen_profile_sentence_has_no_double_full_stop():
    from printerpilot_hub.search_index import Profile
    from printerpilot_hub.server import _chosen_profile
    from types import SimpleNamespace
    for prof in (Profile("1", "x", 3600, 10.0, "A1"), Profile("2", "y")):
        note = _chosen_profile(SimpleNamespace(profile=prof))["time_note"]
        assert ".." not in note and ". ." not in note, note


def test_a_failing_schema_setup_closes_the_connection_instead_of_leaking_it(tmp_path, monkeypatch):
    """MUTATION: remove the try/except in LocalIndex._connect and the connection stays open."""
    import sqlite3
    made = []
    real = sqlite3.connect

    class Wrapped:
        def __init__(self, c):
            self.c, self.closed = c, False

        def execute(self, sql, *a):
            if "CREATE TABLE IF NOT EXISTS profiles" in sql:
                raise sqlite3.OperationalError("disk I/O error")
            return self.c.execute(sql, *a)

        def close(self):
            self.closed = True
            self.c.close()

        row_factory = None

    def fake_connect(*a, **k):
        w = Wrapped(real(*a, **k))
        made.append(w)
        return w

    monkeypatch.setattr(sqlite3, "connect", fake_connect)
    with pytest.raises(sqlite3.OperationalError):
        LocalIndex(tmp_path / "i.sqlite").upsert([mw.to_item(hit(1), NOW)])
    assert made and all(w.closed for w in made)
