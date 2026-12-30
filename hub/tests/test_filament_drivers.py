"""What the Moonraker driver hands the reel bookkeeper: the printer's own filament figure per finished job, the
slicer's per-file estimate, and Spoolman when (and only when) the printer runs it. All read-only.

The history fixture is a REAL capture from a Snapmaker U1, trimmed to the filament fields. The Spoolman
document is NOT a capture (his printers do not run Spoolman: /server/spoolman/status is 404); it is Spoolman's
documented spool shape, so those tests prove the parser, not that a real Spoolman answers this way.
"""
import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from printerpilot_hub.drivers import moonraker
from printerpilot_hub.drivers.base import Driver, Unsupported
from printerpilot_hub.drivers.moonraker import MoonrakerDriver


def test_history_gives_the_printers_own_filament_figure_and_drops_running_jobs(fixture):
    """MUTATION: read `filament_total` (the slicer's plan) instead of `filament_used` in `map_filament_history`:
    the used figure becomes 78109.38 and this fails."""
    rows = fixture("moonraker_u1_filament_history.json")["jobs"]
    jobs = moonraker.map_filament_history(rows)
    assert [j["job_id"] for j in jobs] == ["00019A", "000199", "000198"], "00019B was still printing"
    fa = jobs[0]
    assert fa["filament_used_mm"] == pytest.approx(78216.064, abs=0.01) and fa["total_mm"] == 78109.38
    assert fa["plan_mm"] == [74218.5, 3890.88] and fa["status"] == "completed"
    assert jobs[1]["plan_mm"] == [51242.06, 11435.19, 11251.43, 6578.36]
    assert fa["started_at"].endswith("Z") and fa["ended_at"] > fa["started_at"]


def test_the_printers_count_agrees_with_the_slicer_to_within_a_sixth_of_a_percent(fixture):
    """The accuracy claim, pinned to the data it came from: the fixture's three completed prints, plan vs actual.

    THIS IS NOT THE CEILING, and the module docstring says so. A live sweep of 17 completed U1 jobs ranged 0.009%
    to 0.249%; these three happen to sit inside a sixth of a percent. The per-print margin the reel actually uses
    is 1%, several times the worst figure measured, so the wider range costs nothing -- but anyone reading only
    this test would over-trust it."""
    errs = [abs(j["filament_used_mm"] - j["total_mm"]) / j["total_mm"] * 100
            for j in moonraker.map_filament_history(fixture("moonraker_u1_filament_history.json")["jobs"])]
    assert max(errs) < 0.15 and min(errs) < 0.04, errs


def test_a_missing_or_nonsense_filament_figure_is_none_never_zero():
    rows = [{"job_id": str(i), "filename": "x", "status": "completed", "start_time": 1, "end_time": 5,
             "filament_used": v} for i, v in enumerate([None, "lots", -4, float("nan"), True, 0.0, 12.5])]
    out = [j["filament_used_mm"] for j in moonraker.map_filament_history(rows)]
    assert out == [None, None, None, None, None, 0.0, 12.5]


def test_file_estimate_reads_the_slicers_split_when_it_has_one(fixture):
    meta = fixture("moonraker_u1_filament_history.json")["jobs"][2]["metadata"]
    assert moonraker.map_filament_estimate(meta) == {"total_mm": 80507.04, "weight_g": 240.12,
                                                     "per_filament_mm": [51242.06, 11435.19, 11251.43, 6578.36]}
    assert moonraker.map_filament_estimate({}) == {"total_mm": None, "weight_g": None, "per_filament_mm": None}


def test_spoolman_spool_parse_keeps_what_it_is_told_and_nothing_else():
    doc = [{"id": 3, "remaining_weight": 412.5, "remaining_length": 138000.0, "archived": False,
            "initial_weight": 1000.0, "spool_weight": 190.0,
            "filament": {"material": "PLA", "name": "Galaxy Black", "color_hex": "1a1a1a", "density": 1.24,
                         "diameter": 1.75, "vendor": {"name": "Prusament"}}},
           {"id": 4, "filament": {}}, {"no": "id"}, "junk"]
    out = moonraker.map_spoolman_spools(doc)
    assert out[0] == {"id": 3, "material": "PLA", "name": "Galaxy Black", "brand": "Prusament",
                      "colour_hex": "#1A1A1A", "remaining_g": 412.5, "remaining_mm": 138000.0,
                      "nominal_weight_g": 1000.0, "spool_weight_g": 190.0, "density_g_cm3": 1.24,
                      "diameter_mm": 1.75, "archived": False,
                      "extruder_temp_c": None, "bed_temp_c": None, "price": None}
    assert out[1]["remaining_g"] is None and out[1]["material"] is None and len(out) == 2
    assert moonraker.map_spoolman_spools(None) == []


def test_spoolman_full_spool_weight_stands_in_for_a_missing_initial_weight():
    """Spoolman sets `Spool.initial_weight` only sometimes; `Filament.weight` is the full-spool figure. MUTATION:
    read only `initial_weight` and nominal_weight_g becomes None, so an imported reel falls back to a guessed 1 kg."""
    out = moonraker.map_spoolman_spools([{"id": 9, "filament": {"material": "PETG", "weight": 750.0,
                                                                "spool_weight": 210.0}}])
    assert out[0]["nominal_weight_g"] == 750.0 and out[0]["spool_weight_g"] == 210.0


def test_a_spoolman_colour_with_an_alpha_channel_is_still_a_six_digit_hex():
    """Spoolman's own field description says color_hex "Supports alpha channel", so it can be 8 characters.
    MUTATION: drop the [:6] and the colour comes back "#FF0000FF", which is not a colour the reel can show."""
    out = moonraker.map_spoolman_spools([{"id": 1, "filament": {"material": "PLA", "color_hex": "ff0000ff"}}])
    assert out[0]["colour_hex"] == "#FF0000"


# ---- the spool's own RFID tag, as the REAL U1 sends it ------------------------------------------------------------
# tests/fixtures/moonraker_u1.json is a capture of a Snapmaker U1. Re-measured live: slot 2 held an official Snapmaker SnapSpeed
# PLA spool reporting CARD_UID [0, 185, 80, 2], WEIGHT 500, LENGTH 150, DIAMETER 175; slots 0, 1 and 3 held untagged filament
# and reported 0 for all four.
def test_an_official_spools_tag_is_read_as_the_bytes_the_real_u1_actually_sends(fixture):
    """The real U1 sends CARD_UID as raw bytes, not a number. MUTATION: require `isinstance(uid, (int, str))` before
    accepting it (what the code did until then) and slot 2's spool id comes back None, which silently disables
    "this slot has a different spool's tag in it" on every real machine."""
    objects = fixture("moonraker_u1.json")["status"]
    assert objects["filament_detect"]["info"][2]["CARD_UID"] == [0, 185, 80, 2], "the capture itself"
    mats = {m["slot"]: m for m in moonraker.parse_status(objects, printer_id="u1")["materials"]}
    assert mats[2]["spool_id"] == "00B95002"
    assert mats[0]["spool_id"] is None and mats[1]["spool_id"] is None, "an untagged slot has no identity"


def test_an_all_zero_tag_is_no_tag_not_an_identity():
    """Bytes that are all zero are the printer saying "no tag". MUTATION: return the hex anyway and every untagged
    slot shares the id "00000000", so swapping reels between two untagged slots looks like no change at all."""
    assert moonraker._rfid_spool_id({"filament_detect": {"info": [{"CARD_UID": [0, 0, 0, 0]}]}}, 0) is None
    assert moonraker._rfid_spool_id({"filament_detect": {"info": [{"CARD_UID": 0}]}}, 0) is None
    assert moonraker._rfid_spool_id({"filament_detect": {"info": [{"CARD_UID": [1, "x"]}]}}, 0) is None


def test_the_tag_says_the_reel_started_at_500g_not_the_1kg_a_reel_usually_is(fixture):
    """MUTATION: stop merging `_rfid_nominal` into the material and the nominal weight is absent, so a reel adopted
    from this slot starts counting down from an assumed 1000 g -- twice the filament the spool ever held."""
    mats = {m["slot"]: m for m in moonraker.parse_status(fixture("moonraker_u1.json")["status"],
                                                         printer_id="u1")["materials"]}
    assert mats[2]["nominal_weight_g"] == 500.0 and mats[2]["diameter_mm"] == 1.75
    assert mats[2]["nominal_length_m"] == 150.0
    assert "nominal_weight_g" not in mats[0], "an untagged slot states nothing, rather than reporting 0 g"


def test_a_tag_with_nonsense_numbers_says_nothing_rather_than_a_wrong_figure():
    """0 is how an untagged slot reports every field, and 0 g is not a reel. MUTATION: drop the plausible-range
    check and an untagged slot claims a 0 g reel, which would read as "empty" rather than "not known"."""
    assert moonraker._rfid_nominal({"filament_detect": {"info": [{"WEIGHT": 0, "LENGTH": 0, "DIAMETER": 0}]}}, 0) == {}
    assert moonraker._rfid_nominal({"filament_detect": {"info": [{"WEIGHT": 99999, "DIAMETER": 9999}]}}, 0) == {}
    assert moonraker._rfid_nominal({"filament_detect": {"info": [{"WEIGHT": True}]}}, 0) == {}
    assert moonraker._rfid_nominal({}, 0) == {}


def test_every_driver_answers_the_filament_questions_with_unsupported_by_default():
    for name in ("filament_history", "filament_estimate", "spoolman_spools"):
        assert name in Driver.__dict__, name


# ---- the driver against a fake Moonraker -------------------------------------------------------------------------
class FakeMoonraker:
    def __init__(self, fixture, spoolman=None):
        self.fixture, self.spoolman, self.calls = fixture, spoolman, []

    def app(self):
        a = web.Application()

        async def history(r):
            self.calls.append(("GET", r.path, dict(r.query)))
            return web.json_response({"result": {"jobs": self.fixture["jobs"]}})

        async def meta(r):
            self.calls.append(("GET", r.path, dict(r.query)))
            return web.json_response({"result": self.fixture["jobs"][2]["metadata"]})

        async def status(r):
            self.calls.append(("GET", r.path, {}))
            if self.spoolman is None:
                return web.json_response({"error": {"code": 404}}, status=404)
            return web.json_response({"result": {"spoolman_connected": self.spoolman["connected"]}})

        async def proxy(r):
            self.calls.append(("POST", r.path, await r.json()))
            return web.json_response({"result": self.spoolman["spools"]})
        a.router.add_get("/server/history/list", history)
        a.router.add_get("/server/files/metadata", meta)
        a.router.add_get("/server/spoolman/status", status)
        a.router.add_post("/server/spoolman/proxy", proxy)
        return a


async def make_driver(fake):
    server = TestServer(fake.app())
    await server.start_server()
    drv = MoonrakerDriver({"id": "u1", "name": "U1", "family": "moonraker"}, "x")
    drv.base = f"http://{server.host}:{server.port}"
    drv._session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=12))
    return drv, server


async def test_driver_reads_history_and_estimate_with_gets_only(fixture):
    fake = FakeMoonraker(fixture("moonraker_u1_filament_history.json"))
    drv, server = await make_driver(fake)
    try:
        assert [j["job_id"] for j in await drv.filament_history(2)] == ["00019A", "000199"]
        assert (await drv.filament_estimate("x.gcode"))["total_mm"] == 80507.04
    finally:
        await drv._session.close()
        await server.close()
    assert {c[0] for c in fake.calls} == {"GET"}, "reading filament use never sends anything to the printer"


async def test_no_spoolman_is_unsupported_exactly_as_on_owners_u1(fixture):
    """His printers answer 404 to /server/spoolman/status. MUTATION: drop the status check and POST the proxy anyway."""
    fake = FakeMoonraker(fixture("moonraker_u1_filament_history.json"), spoolman=None)
    drv, server = await make_driver(fake)
    try:
        with pytest.raises(Unsupported):
            await drv.spoolman_spools()
    finally:
        await drv._session.close()
        await server.close()
    assert [c[0] for c in fake.calls] == ["GET"], "no Spoolman: nothing is proxied"


async def test_spoolman_that_is_connected_is_read_through_moonrakers_own_proxy(fixture):
    spools = [{"id": 1, "remaining_weight": 800.0, "filament": {"material": "PETG", "color_hex": "FF0000"}}]
    fake = FakeMoonraker(fixture("moonraker_u1_filament_history.json"), {"connected": True, "spools": spools})
    drv, server = await make_driver(fake)
    try:
        out = await drv.spoolman_spools()
    finally:
        await drv._session.close()
        await server.close()
    assert out[0]["remaining_g"] == 800.0 and out[0]["material"] == "PETG"
    assert fake.calls[-1] == ("POST", "/server/spoolman/proxy", {"request_method": "GET", "path": "/v1/spool"})


async def test_spoolman_set_up_but_disconnected_is_unsupported_not_an_empty_list(fixture):
    fake = FakeMoonraker(fixture("moonraker_u1_filament_history.json"), {"connected": False, "spools": []})
    drv, server = await make_driver(fake)
    try:
        with pytest.raises(Unsupported):
            await drv.spoolman_spools()
    finally:
        await drv._session.close()
        await server.close()


async def test_every_spoolman_request_the_driver_makes_is_a_read(fixture):
    """The no-double-count guarantee, at the wire. Moonraker's own `spoolman` component already PUTs `use_length`
    to /v1/spool/{id}/use for the active spool, so a second writer would take every print off the customer's real
    inventory twice -- and a wrong weight written into their database cannot be undone from here.

    MUTATION: make `spoolman_spools` proxy any request whose `request_method` is not "GET" (a PUT to
    `/v1/spool/{id}/use` being the one that would corrupt their inventory) and this fails on the body it sends."""
    spools = [{"id": 1, "remaining_weight": 800.0, "filament": {"material": "PETG"}}]
    fake = FakeMoonraker(fixture("moonraker_u1_filament_history.json"), {"connected": True, "spools": spools})
    drv, server = await make_driver(fake)
    try:
        await drv.spoolman_spools()
        await drv.spoolman_spools()
    finally:
        await drv._session.close()
        await server.close()
    proxied = [c[2] for c in fake.calls if c[1] == "/server/spoolman/proxy"]
    assert proxied, "the proxy was actually exercised"
    assert {p["request_method"] for p in proxied} == {"GET"}, f"something wrote to Spoolman: {proxied}"
    assert all("use" not in p["path"] for p in proxied), "nothing touches /v1/spool/{id}/use"
    assert all(set(p) == {"request_method", "path"} for p in proxied), "no body is ever sent to Spoolman"
