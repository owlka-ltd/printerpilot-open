"""`MoonrakerDriver.fetch_job_range` against a real HTTP server.

It had two bugs that no test would have caught, both of which quietly undermine every ownership verdict built
on the sample: a single `read(length)` returns only what is already BUFFERED, and a server that ignores the
`Range` header answers 200 with the START of the file while the caller labels it as the part still to print.
"""
from __future__ import annotations

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from printerpilot_hub.drivers.base import DriverError
from printerpilot_hub.drivers.moonraker import MoonrakerDriver

# Big enough that it cannot arrive in one buffered chunk, which is what the first bug depended on.
BODY = ("".join(f"G1 X{i % 200}.000 Y10.000 E0.1 F18000\n" for i in range(80_000))).encode()


async def _driver(handler) -> tuple[MoonrakerDriver, TestServer]:
    """A real aiohttp server plus a driver pointed at it. `TestServer` directly rather than the
    `aiohttp_server` fixture: pytest-aiohttp is not installed here and the rest of this suite does the same."""
    app = web.Application()
    app.router.add_get("/server/files/gcodes/{name:.*}", handler)
    server = TestServer(app)
    await server.start_server()
    d = MoonrakerDriver({"id": "sv08-max", "family": "moonraker"}, f"127.0.0.1:{server.port}")
    # The session directly rather than `connect()`: connect probes /printer/info and subscribes to objects,
    # none of which this method touches. Giving it only the session keeps the test about the byte range.
    d._session = aiohttp.ClientSession()
    d._state = {"print_stats": {"filename": "job.gcode", "state": "printing"}}
    return d, server


async def _range_handler(request: web.Request) -> web.Response:
    """Honours `Range` the way Moonraker's static file handler does."""
    rng = request.headers.get("Range", "")
    if not rng.startswith("bytes="):
        return web.Response(body=BODY)
    lo, _, hi = rng[6:].partition("-")
    start = int(lo)
    end = int(hi) if hi else len(BODY) - 1
    chunk = BODY[start:end + 1]
    return web.Response(body=chunk, status=206,
                        headers={"Content-Range": f"bytes {start}-{start + len(chunk) - 1}/{len(BODY)}"})


async def test_it_returns_every_byte_asked_for_not_just_what_was_buffered():
    """A single `read(length)` returned whatever had arrived so far -- typically tens of KB of a 2 MB request.
    Every "the file never sets this again in the next 2 MB" verdict then rested on a fraction of that."""
    d, server = await _driver(_range_handler)
    try:
        want = 1_000_000
        got = await d.fetch_job_range(500_000, want)
        assert len(got.encode()) == want, f"asked for {want} bytes, got {len(got.encode())}"
        assert got.encode() == BODY[500_000:500_000 + want]
    finally:
        await d._session.close()
        await server.close()


async def test_a_short_file_is_truncated_at_its_end_not_padded():
    d, server = await _driver(_range_handler)
    try:
        got = await d.fetch_job_range(len(BODY) - 100, 5_000)
        assert len(got.encode()) == 100
    finally:
        await d._session.close()
        await server.close()


async def test_a_server_that_ignores_the_range_is_refused_not_mislabelled():
    """Answering 200 with the whole file means the caller gets the START -- the start-up macro, which has
    already run -- while labelling it as the remainder. Truncating would be worse than failing: it is exactly
    the mislabel the ownership check exists to prevent."""
    async def ignores_range(request: web.Request) -> web.Response:
        return web.Response(body=BODY)

    d, server = await _driver(ignores_range)
    try:
        with pytest.raises(DriverError) as e:
            await d.fetch_job_range(26_000_000, 2_000_000)
        assert "ignored the byte range" in str(e.value.reason)
        # Asking from byte 0 is not a mislabel, so it is allowed.
        assert len((await d.fetch_job_range(0, 1_000)).encode()) == 1_000
    finally:
        await d._session.close()
        await server.close()


async def test_it_refuses_when_the_printer_is_not_printing_a_file():
    d, server = await _driver(_range_handler)
    try:
        d._state = {"print_stats": {"filename": "", "state": "standby"}}
        with pytest.raises(Exception):
            await d.fetch_job_range(0, 1_000)
    finally:
        await d._session.close()
        await server.close()
