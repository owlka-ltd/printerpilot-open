"""The index file carries a schema version, checks it on every open, and a wrong or missing one means REBUILD, never read."""
import sqlite3

import pytest

from search_index_helpers import ITEMS, item, make_index
from printerpilot_hub.search_index import LocalIndex, images, local
from printerpilot_hub.server import CTX
from ask_helpers import SeqProvider, install
from test_slicer_server import hub                                   # noqa: F401


def stamp(path):
    c = sqlite3.connect(path)
    try:
        return c.execute("PRAGMA user_version").fetchone()[0]
    finally:
        c.close()


def set_stamp(path, v):
    c = sqlite3.connect(path)
    c.execute(f"PRAGMA user_version = {v}")
    c.commit()
    c.close()


def test_a_new_index_is_stamped_with_the_current_version(tmp_path):
    """MUTATION: remove the `PRAGMA user_version = ...` write and the file is unstamped, so it reads as stale."""
    idx = make_index(tmp_path)
    assert stamp(idx.path) == local.SCHEMA_VERSION and local.SCHEMA_VERSION >= 1
    assert not idx.is_stale() and idx.status().items == len(ITEMS)


def test_an_unstamped_file_reads_as_stale_not_as_empty_and_not_as_current(tmp_path):
    """MUTATION: treat user_version 0 as current and the legacy file is read as if it were this shape."""
    idx = make_index(tmp_path)
    set_stamp(idx.path, 0)                                           # what every file written before the stamp looks like
    assert idx.is_stale() and idx.status().stale and idx.status().items == 0
    assert idx.query(["dragon"], 10) == [] and idx.get("printables:1") is None


def test_a_file_from_another_schema_version_reads_as_stale(tmp_path):
    idx = make_index(tmp_path)
    set_stamp(idx.path, local.SCHEMA_VERSION + 7)
    assert idx.is_stale() and idx.status().stale and idx.query(["dragon"], 10) == []


def test_a_missing_file_is_not_stale_it_is_just_not_built(tmp_path):
    idx = LocalIndex(tmp_path / "nope.sqlite")
    assert not idx.is_stale() and not idx.status().stale and idx.status().items == 0


def test_the_next_write_discards_a_stale_file_and_starts_clean(tmp_path):
    """MUTATION: skip _discard() and the old rows (in the old shape) are carried into the new file."""
    idx = make_index(tmp_path)
    set_stamp(idx.path, 0)
    idx.upsert([item("fresh", "Fresh Thing")])
    assert not idx.is_stale() and stamp(idx.path) == local.SCHEMA_VERSION
    assert idx.status().items == 1 and idx.get("printables:1") is None and idx.get("printables:fresh") is not None


def test_a_rebuild_does_not_forget_who_asked_to_be_dropped(tmp_path):
    """MUTATION: drop the _carry_blocks step and a version bump brings a dropped designer's items back."""
    idx = make_index(tmp_path)
    idx.drop(designer="alice")
    idx.drop(source="makerworld")
    set_stamp(idx.path, 0)
    idx.upsert([item("1", "Flexi Dragon", designer="alice"), item("2", "x", designer="bob"),
                item("3", "y", source="makerworld", designer="bob")])
    assert idx.get("printables:1") is None and idx.get("printables:2") is not None and idx.get("makerworld:3") is None


def test_a_file_that_is_not_a_database_is_stale_not_a_crash(tmp_path):
    p = tmp_path / "i.sqlite"
    p.write_bytes(b"this is not sqlite" * 50)
    idx = LocalIndex(p)
    assert idx.is_stale() and idx.status().stale and idx.query(["x"], 5) == []


async def test_the_route_says_the_index_is_old_not_that_it_was_never_built(hub, tmp_path):
    idx = make_index(tmp_path)
    set_stamp(idx.path, 0)
    hub.server.app[CTX].search_index = idx
    p = install(hub.server.app[CTX], SeqProvider({"terms": ["x"]}))
    j = await (await hub.post("/v1/ask/ai-search", headers=hub.h, json={"description": "a dragon"})).json()
    assert j["curated"] is False and "older version" in j["reason"] and "not been built" not in j["reason"]
    assert j["index"]["stale"] is True and p.calls == []


# ---------------------------------------------------------------------------------------------------- usable counts and images
from search_index_helpers import make_webp


async def test_the_real_http_image_reader_raises_with_what_came_back_for_a_page_not_a_picture():
    """MUTATION: drop the Content-Type check in http_image and an HTML check page comes back as an 'image' body."""
    from aiohttp import web
    from aiohttp.test_utils import TestServer

    async def handler(request):
        return web.Response(text="<html>Just a moment...</html>", content_type="text/html")

    app = web.Application()
    app.router.add_get("/i.webp", handler)
    server = TestServer(app)
    await server.start_server()
    try:
        with pytest.raises(images.NotAnImage) as e:
            await images.http_image(str(server.make_url("/i.webp")))
    finally:
        await server.close()
    assert e.value.status == 200 and e.value.content_type.startswith("text/html") and "Just a moment" in e.value.head


async def test_the_real_http_image_reader_reads_the_whole_body_not_one_chunk():
    """MUTATION: go back to `await r.content.read(MAX_IMAGE_BYTES + 1)` and a body that arrives in pieces comes back cut off."""
    from aiohttp import web
    from aiohttp.test_utils import TestServer
    body = make_webp(60_000)

    async def handler(request):
        resp = web.StreamResponse(headers={"Content-Type": "image/webp"})
        await resp.prepare(request)
        for i in range(0, len(body), 5000):
            await resp.write(body[i:i + 5000])
            await __import__("asyncio").sleep(0.01)
        return resp

    app = web.Application()
    app.router.add_get("/i.webp", handler)
    server = TestServer(app)
    await server.start_server()
    try:
        status, got = await images.http_image(str(server.make_url("/i.webp")))
    finally:
        await server.close()
    assert status == 200 and got == body


# ---------------------------------------------------------------------------------------------------- images through the browser


# ---------------------------------------------------------------------------------------------------- unlabelled binary (a .jfif cover)
async def _serve_one(content_type, body):
    from aiohttp import web
    from aiohttp.test_utils import TestServer

    async def handler(request):
        return web.Response(body=body, content_type=content_type) if "/" in content_type else web.Response(body=body)

    app = web.Application()
    app.router.add_get("/c.jfif", handler)
    server = TestServer(app)
    await server.start_server()
    return server


async def test_text_html_is_still_a_page_even_when_served_with_a_200():
    server = await _serve_one("text/html", b"<html>Verify you are human</html>")
    try:
        with pytest.raises(images.NotAnImage):
            await images.http_image(str(server.make_url("/c.jfif")))
    finally:
        await server.close()


# ---------------------------------------------------------------------------------------------------- final nits
@pytest.mark.parametrize("label", ["binary/octet-stream; charset=utf-8", "Binary/Octet-Stream", "APPLICATION/OCTET-STREAM ; x=y", "Image/WebP; q=1"])
async def test_a_header_variant_of_an_accepted_type_does_not_halt_the_run(label):
    """MUTATION: compare the raw header instead of the lowercased text before ';' and these variants raise NotAnImage and halt."""
    good = make_webp(120)
    from aiohttp import web
    from aiohttp.test_utils import TestServer

    async def handler(request):
        return web.Response(body=good, headers={"Content-Type": label})

    app = web.Application()
    app.router.add_get("/c.jfif", handler)
    srv = TestServer(app)
    await srv.start_server()
    try:
        status, got = await images.http_image(str(srv.make_url("/c.jfif")))
    finally:
        await srv.close()
    assert status == 200 and got == good


