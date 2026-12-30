"""The model page's preset search: `process` and `filament` on POST /v1/adapt/apply name the print and filament profiles HE
chose. Through the real routes against the fake Orca; no OrcaSlicer, no printer. Choosing never slices."""
from adapt_helpers import four_colour_cfg, make_3mf
from test_adapt_server import hub, post, settle   # noqa: F401  (the fixture is the point)


async def _listed(hub, kind):
    r = await hub.get("/v1/slicer/presets?printer=u1", headers=hub.h)
    assert r.status == 200
    return [e["name"] for e in (await r.json())[kind]]


async def _prepare(hub, name, **extra):
    f = make_3mf(hub.tmp / name, four_colour_cfg())
    r = await post(hub, "/v1/adapt/apply", {"path": str(f), "printer": "u1", "slice": False, **extra})
    assert r.status == 202, await r.text()
    return await settle(hub, (await r.json())["job_id"])


# MUTATION: ignore `process` in resolve_target (or in the route) -> the hub's own choice comes back -> red.
async def test_the_print_profile_he_chose_is_the_one_prepared_and_it_says_so(hub):
    default = (await _prepare(hub, "a.3mf"))["result"]["slice_setup"]["process"]
    others = [n for n in await _listed(hub, "process") if n != default]
    assert others, "the fixture lists more than one print profile for the U1"
    done = await _prepare(hub, "b.3mf", process=others[0])
    res = done["result"]
    assert res["status"] == "prepared" and res["slice_setup"]["process"] == others[0]
    assert any("you chose" in (c.get("text") or "") for c in res["changes"]), res["changes"]
    assert hub.ctx.slicer.jobs == {}, "choosing a profile slices nothing"


# MUTATION: ignore `filament` in _adapt -> each slot keeps the hub's own choice -> red.
async def test_the_filament_profile_he_chose_is_used_for_every_slot(hub):
    default = (await _prepare(hub, "c.3mf"))["result"]["slice_setup"]["filament"]
    names = await _listed(hub, "filament")
    pick = next(n for n in names if n not in default)
    res = (await _prepare(hub, "d.3mf", filament=pick))["result"]
    assert res["status"] == "prepared"
    assert res["slice_setup"]["filament"] == [pick] * len(default)


async def test_a_profile_this_printer_does_not_list_is_refused_in_words_and_nothing_is_prepared(hub):
    done = await _prepare(hub, "e.3mf", process="Not A Real Profile")
    res = done["result"]
    assert res["status"] == "cannot" and not res["ok"]
    assert res["reason"] == "Not A Real Profile is not a print profile your U1 can use, so nothing was prepared. Choose another."
    f = make_3mf(hub.tmp / "f.3mf", four_colour_cfg())
    assert (await post(hub, "/v1/adapt/apply", {"path": str(f), "printer": "u1", "slice": False, "process": 3})).status == 422
