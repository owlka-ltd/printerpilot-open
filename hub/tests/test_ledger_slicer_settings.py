"""A print records the slicer settings it was sliced with, read from the sliced file's own embedded config block.

THE BUG: `Ledger.start_attempt(settings=...)` existed and nothing passed it. 0 of 216 live attempts had settings and the
AI tuning tool refused every filament. This file pins the whole path: the parser against a REAL Orca file tail, the
driver's tail read against a real HTTP server, the recorder at print start, the ledger columns, and the tuning tool
getting evidence out of a ledger the recorder filled.

Interpreter: the hub's (`hub/.venv/bin/python`). No printer is touched: the 'printer' is a local aiohttp server.
MUTATIONS are named on the tests that pin a rule."""
import asyncio
import os
import sqlite3
from pathlib import Path

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from printerpilot_hub import gcode_settings as GS
from printerpilot_hub.drivers.base import DriverError, PrinterOffline, Unsupported
from printerpilot_hub.drivers.moonraker import MoonrakerDriver
from printerpilot_hub.ledger import Ledger, SETTINGS_STATES
from printerpilot_hub.recorder import Recorder

from test_ledger import Sim, lg, T0  # noqa: F401  (fixtures)

TAIL = (Path(__file__).parent / "fixtures" / "orca_u1_gcode_tail.txt").read_text(errors="replace")
REAL_FILES = [Path.home() / "Documents/PrinterPilot/2x_Wyverns_60pct_107mm_U1.gcode",
              Path.home() / "Documents/PrinterPilot/Turnip_PLA_5h22m.gcode"]


# ------------------------------------------------------------------------------------------------ the parser
def test_a_real_orca_tail_parses_to_the_slicers_own_values():
    """REAL data: the last 40 KB of a sliced Snapmaker U1 file. Values are kept as written, including the macro
    bodies that are full of '=' and ';'."""
    s = GS.parse_config_block(TAIL)
    assert len(s) > 400
    assert s["layer_height"] == "0.2" and s["sparse_infill_pattern"] == "crosshatch"
    assert s["print_settings_id"] == "0.28 Extra Draft @Snapmaker U1 (0.4 nozzle)"
    assert s["filament_type"] == "PLA" and s["nozzle_temperature"] == "200"
    assert s["change_filament_gcode"].startswith(";===== date:")
    assert not any(k.startswith(";") or " " in k for k in s)


def test_only_the_last_block_counts():
    t = ("; CONFIG_BLOCK_START\n; layer_height = 0.1\n; CONFIG_BLOCK_END\nG1 X1\n"
         "; CONFIG_BLOCK_START\n; layer_height = 0.3\n; CONFIG_BLOCK_END\n")
    assert GS.parse_config_block(t) == {"layer_height": "0.3"}


def test_the_prusa_style_block_is_read_too():
    t = "G1 X1\n; prusaslicer_config = begin\n; layer_height = 0.15\n; prusaslicer_config = end\n"
    assert GS.parse_config_block(t) == {"layer_height": "0.15"}


@pytest.mark.parametrize("text,status", [
    ("G1 X1\nG1 X2\n", "no_block"),                                               # a file with no config at all
    ("", "no_block"),
    ("; CONFIG_BLOCK_START\n; layer_height = 0.2\n", "failed"),                    # cut short: never ends
    ("; layer_height = 0.2\n; CONFIG_BLOCK_END\n", "failed"),                      # longer than the window we read
    ("; CONFIG_BLOCK_START\n; CONFIG_BLOCK_END\n", "failed"),                      # a block holding nothing
    ("; CONFIG_BLOCK_START\nnot a comment\n; just words\n; CONFIG_BLOCK_END\n", "failed"),
])
def test_a_missing_or_malformed_block_is_named_never_guessed(text, status):
    """MUTATION: return `{}` instead of raising for an empty block; the 'failed' rows go red."""
    with pytest.raises(GS.SettingsError) as e:
        GS.parse_config_block(text)
    assert e.value.status == status and e.value.status in SETTINGS_STATES and e.value.detail


# ------------------------------------------------------------------------------------------------ cost: the tail only
def test_a_huge_file_is_read_by_its_end_only(tmp_path, monkeypatch):
    """A 300 MB sparse file with the real block at its end. The read must touch TAIL_BYTES, not the file.
    MUTATION: in `read_settings_from_file` drop the `seek` (read from 0); the byte count goes red."""
    f = tmp_path / "big.gcode"
    with open(f, "wb") as o:
        o.truncate(300 * 1024 * 1024)
        o.seek(300 * 1024 * 1024)
        o.write(TAIL.encode())
    seen = []
    real_open = open

    class Spy:
        def __init__(self, fh):
            self.fh = fh

        def __enter__(self):
            return self

        def __exit__(self, *a):
            self.fh.close()

        def seek(self, *a):
            return self.fh.seek(*a)

        def tell(self):
            return self.fh.tell()

        def read(self, *a):
            b = self.fh.read(*a)
            seen.append(len(b))
            return b
    monkeypatch.setattr("builtins.open", lambda p, m="r", *a, **k: Spy(real_open(p, m, *a, **k)) if str(p) == str(f) else real_open(p, m, *a, **k))
    s = GS.read_settings_from_file(f)
    assert s["layer_height"] == "0.2" and sum(seen) <= GS.TAIL_BYTES


@pytest.mark.skipif(not all(p.exists() for p in REAL_FILES), reason="the real sliced files are on Home Mac only")
@pytest.mark.parametrize("path", REAL_FILES, ids=lambda p: p.name)
def test_real_sliced_files_of_48_and_57_mb(path):
    s = GS.read_settings_from_file(path)
    assert len(s) > 400 and "layer_height" in s and "filament_type" in s


# ------------------------------------------------------------------------------------------------ the driver read
BODY = (b"G1 X1 Y1 E0.1\n" * 200_000) + TAIL.encode()      # ~2.8 MB; the block is its last 40 KB


async def _driver(handler, *, size=len(BODY), state_size=True):
    app = web.Application()
    app.router.add_get("/server/files/gcodes/{name:.*}", handler)

    async def meta(request):
        return web.json_response({"result": {"size": size}})
    app.router.add_get("/server/files/metadata", meta)
    server = TestServer(app)
    await server.start_server()
    d = MoonrakerDriver({"id": "u1", "family": "moonraker"}, f"127.0.0.1:{server.port}")
    d._session = aiohttp.ClientSession()
    d._state = {"print_stats": {"filename": "job.gcode", "state": "printing"},
                "virtual_sdcard": {"file_size": size} if state_size else {}}
    return d, server


def _ranged(body):
    async def h(request):
        rng = request.headers.get("Range", "")
        if not rng.startswith("bytes="):
            return web.Response(body=body)
        lo, _, hi = rng[6:].partition("-")
        start = int(lo)
        end = int(hi) if hi else len(body) - 1
        chunk = body[start:end + 1]
        h.served.append(len(chunk))
        return web.Response(body=chunk, status=206)
    h.served = []
    return h


async def _close(d, server):
    await d._session.close()
    await server.close()


async def test_the_driver_asks_for_the_end_of_the_file_and_only_that():
    """MUTATION: in `fetch_job_tail` set `start = 0`; the server then serves the whole 2.8 MB (and the parse would
    find the START of the file, not the block): both asserts go red."""
    h = _ranged(BODY)
    d, server = await _driver(h)
    try:
        text = await d.fetch_job_tail(GS.TAIL_BYTES)
        assert h.served == [GS.TAIL_BYTES] and len(BODY) > 10 * GS.TAIL_BYTES
        assert GS.parse_config_block(text)["layer_height"] == "0.2"
    finally:
        await _close(d, server)


async def test_size_falls_back_to_the_files_metadata_when_the_status_has_none():
    d, server = await _driver(_ranged(BODY), state_size=False)
    try:
        assert GS.parse_config_block(await d.fetch_job_tail(GS.TAIL_BYTES))["layer_height"] == "0.2"
    finally:
        await _close(d, server)


async def test_a_server_that_ignores_range_is_refused_and_not_read_to_the_end():
    sent = []

    async def ignores(request):
        resp = web.StreamResponse()
        await resp.prepare(request)
        try:
            for _ in range(2000):                       # 2000 x 64 KB = 128 MB on offer
                await resp.write(b"x" * 65536)
                sent.append(1)
        except (ConnectionResetError, aiohttp.ClientError):
            pass
        return resp
    d, server = await _driver(ignores, size=300 * 1024 * 1024)
    try:
        with pytest.raises(DriverError) as e:
            await d.fetch_job_tail(GS.TAIL_BYTES)
        assert "ignored the byte range" in e.value.reason
        assert len(sent) < 200                          # it hung up; it did not drain 128 MB
    finally:
        await _close(d, server)


async def test_a_file_smaller_than_the_window_is_read_whole():
    small = TAIL.encode()[-30000:]

    async def whole(request):
        return web.Response(body=small)                 # 200: the range covers the whole file
    d, server = await _driver(whole, size=len(small))
    try:
        assert "CONFIG_BLOCK_END" in await d.fetch_job_tail(GS.TAIL_BYTES)
    finally:
        await _close(d, server)


async def test_no_size_no_file_or_no_range_support_are_driver_errors_not_guesses():
    d, server = await _driver(_ranged(BODY), size=0, state_size=False)
    try:
        with pytest.raises(DriverError):
            await d.fetch_job_tail(GS.TAIL_BYTES)
        d._state = {"print_stats": {"filename": ""}}
        with pytest.raises(DriverError):
            await d.fetch_job_tail(GS.TAIL_BYTES)
    finally:
        await _close(d, server)


async def test_a_driver_with_no_tail_read_is_unsupported_not_silent():
    from printerpilot_hub.drivers.base import Driver
    with pytest.raises(Unsupported):
        await Driver.fetch_job_tail(object(), 10)


# ------------------------------------------------------------------------------------------------ the recorder
def _rec(sim, lg, isolated_dirs, fn):
    from test_recorder import make_store
    store, _ = make_store(isolated_dirs, 1, 10 ** 12)

    async def snap(cid):
        return b""
    return Recorder(store, sim.sources, snap, clock=lambda: sim.t, ledger=lg, file_tail=fn), store


async def test_a_print_records_the_settings_it_was_sliced_with(lg, isolated_dirs):
    """THE TEST OF THE BUG. MUTATION (the fix reverted): remove `**await self._capture_settings(pid)` from the
    recorder's start-of-attempt capture; `settings_sha256` is None again and this goes red."""
    sim, calls = Sim(), []

    async def fn(pid):
        calls.append(pid)
        return TAIL
    rec, store = _rec(sim, lg, isolated_dirs, fn)
    try:
        sim.p.update(state="printing", job={"file": "a.gcode", "layer": 1})
        for _ in range(4):
            await rec.tick()
        [a] = lg.attempts()
        assert calls == ["sv08-max"], "read once at start, never per tick"
        assert a["settings_status"] == "captured" and a["settings_sha256"]
        blob = lg.settings_blob(a["settings_sha256"])
        assert blob["layer_height"] == "0.2" and blob == GS.parse_config_block(TAIL)
    finally:
        store.close()


@pytest.mark.parametrize("exc,status", [(Unsupported("job file tail", "no"), "unsupported"),
                                        (PrinterOffline("down"), "unreachable"),
                                        (RuntimeError("boom"), "failed"),
                                        (DriverError("no size"), "failed")])
async def test_a_failed_read_never_stops_the_print_and_records_why(lg, isolated_dirs, exc, status):
    """MUTATION: change the `except Exception` arm to re-raise; the attempt is lost and `len(a) == 1` goes red."""
    sim = Sim()

    async def fn(pid):
        raise exc
    rec, store = _rec(sim, lg, isolated_dirs, fn)
    try:
        sim.p.update(state="printing", job={"file": "a.gcode", "layer": 1})
        await rec.tick()
        a = lg.attempts()
        assert len(a) == 1 and a[0]["settings_status"] == status and a[0]["settings_sha256"] is None
    finally:
        store.close()


@pytest.mark.parametrize("text,status", [("G1 X1\n", "no_block"), ("; CONFIG_BLOCK_START\n; a = 1\n", "failed"),
                                         (None, "failed")])
async def test_a_file_without_a_readable_block_records_why(lg, isolated_dirs, text, status):
    sim = Sim()

    async def fn(pid):
        return text                                  # None: the driver returned a non-string
    rec, store = _rec(sim, lg, isolated_dirs, fn)
    try:
        sim.p.update(state="printing", job={"file": "a.gcode", "layer": 1})
        await rec.tick()
        [a] = lg.attempts()
        assert a["settings_status"] == status and a["settings_sha256"] is None
    finally:
        store.close()


async def test_a_hung_read_times_out_and_the_attempt_still_opens(lg, isolated_dirs, monkeypatch):
    import printerpilot_hub.recorder as R
    monkeypatch.setattr(R, "SETTINGS_CAPTURE_TIMEOUT_S", 0.05)
    sim = Sim()

    async def fn(pid):
        await asyncio.sleep(30)
    rec, store = _rec(sim, lg, isolated_dirs, fn)
    try:
        sim.p.update(state="printing", job={"file": "a.gcode", "layer": 1})
        await rec.tick()
        assert lg.attempts()[0]["settings_status"] == "unreachable"
    finally:
        store.close()


async def test_a_recorder_with_no_file_tail_reads_back_not_recorded(lg, isolated_dirs):
    sim = Sim()
    rec, store = _rec(sim, lg, isolated_dirs, None)
    try:
        sim.p.update(state="printing", job={"file": "a.gcode", "layer": 1})
        await rec.tick()
        assert lg.attempts()[0]["settings_status"] == "not_recorded"
    finally:
        store.close()


# ------------------------------------------------------------------------------------------------ the ledger
def test_two_prints_with_the_same_config_share_one_stored_blob(lg):
    s = GS.parse_config_block(TAIL)
    a, b = lg.start_attempt("p", settings=s), lg.start_attempt("p", settings=dict(s))
    assert lg.attempt(a)["settings_sha256"] == lg.attempt(b)["settings_sha256"]
    assert lg._conn().execute("SELECT COUNT(*) FROM settings_blobs").fetchone()[0] == 1


@pytest.mark.parametrize("settings,status", [({}, "failed"), ("nope", "failed"), ([1], "failed")])
def test_malformed_settings_open_the_attempt_as_failed_not_lose_it(lg, settings, status):
    a = lg.start_attempt("p", settings=settings)
    assert a and lg.attempt(a)["settings_status"] == status and lg.attempt(a)["settings_sha256"] is None


@pytest.mark.parametrize("bad", ["captured", "banana", 7])
def test_a_status_that_names_no_reason_opens_the_attempt_as_failed(lg, bad):
    a = lg.start_attempt("p", settings_status=bad)
    assert a and lg.attempt(a)["settings_status"] == "failed"


def test_a_ledger_written_before_the_column_migrates_and_old_rows_read_not_recorded(tmp_path):
    db = tmp_path / "old.sqlite"
    led = Ledger(db)
    old = led.start_attempt("p")
    led.close()
    c = sqlite3.connect(db)
    c.execute("ALTER TABLE attempts DROP COLUMN settings_status")
    c.commit()
    c.close()
    led = Ledger(db)
    try:
        assert led.attempt(old)["settings_status"] == "not_recorded"
        assert led.start_attempt("p", settings={"layer_height": "0.2"})
    finally:
        led.close()


# ------------------------------------------------------------------------------------------------ the tool gets evidence
async def test_the_tuning_tool_gets_evidence_from_a_ledger_the_recorder_filled(lg, isolated_dirs):
    """End to end: five prints through the real recorder, each reading its own file's tail; the tuning tool then
    proposes where, on a ledger the recorder had not filled, it refused. Settings differ only in outer_wall_speed."""
    from test_ask_tuning import call
    from printerpilot_hub.ask.tuning_evidence import LedgerEvidence
    sim = Sim()
    cur = {}

    async def fn(pid):
        return cur["tail"]
    rec, store = _rec(sim, lg, isolated_dirs, fn)
    try:
        for i, (speed, end) in enumerate([("60", "complete"), ("80", "complete"), ("200", "error"), ("220", "error")], 1):
            cur["tail"] = TAIL.replace("; outer_wall_speed = 60", f"; outer_wall_speed = {speed}")
            sim.p.update(state="printing", job={"file": f"f{i}.gcode", "layer": 1})
            await rec.tick()
            sim.t += 3600
            sim.p.update(state=end, job={"file": f"f{i}.gcode", "layer": 5})
            await rec.tick()
            sim.p.update(state="idle", job=None)
            sim.t += 60
            await rec.tick()
        ev = LedgerEvidence(lg).prints("sv08-max", 50)
        assert len(ev) == 4 and all(e.settings for e in ev)
        r = await call(ev, printer={"id": "sv08-max"})
        assert r.data["status"] == "proposals", r.data
        assert [(c["key"], c["from"], c["to"]) for c in r.data["proposals"]] == [("outer_wall_speed", "220", "80")]
    finally:
        store.close()
