"""The build plate's size for the model viewer. Unknown must stay unknown: a plate of the wrong size makes a
model look like it fits when it does not."""
import pytest

from printerpilot_hub import catalogue
from printerpilot_hub.drivers.moonraker import bed_from_axes

from test_server import hub  # noqa: F401  (fixture)


def test_klipper_axes_become_a_bed():
    assert bed_from_axes([0, 0, 0, 0], [500, 500, 500, 0]) == (500.0, 500.0)
    # a negative minimum is clipped to zero, matching the object-skip map
    assert bed_from_axes([-5, -5], [300, 250]) == (300.0, 250.0)


@pytest.mark.parametrize("lo,hi", [(None, None), ([0, 0], [0, 0]), ([0], [100]), (["x", 0], [10, 10]), ([0, 0], [100, -1])])
def test_unreadable_axes_are_not_a_bed(lo, hi):
    assert bed_from_axes(lo, hi) is None


def test_catalogue_publishes_known_beds_and_not_unknown_ones():
    assert catalogue.bed_mm("bambu", "bambu", "a1-mini") == (180.0, 180.0)
    assert catalogue.bed_mm("bambu", "bambu", "h2d") == (350.0, 320.0)
    assert catalogue.bed_mm("moonraker", "sovol", "sv08-max") == (500.0, 500.0)
    assert catalogue.bed_mm("moonraker", "voron", "voron-2-4") is None      # configurable: never guessed
    assert catalogue.bed_mm("moonraker", None, None) is None               # "any model of the family" is a guess
    assert catalogue.bed_mm("moonraker", "nobody", "nothing") is None


ORCA = "/Applications/OrcaSlicer.app/Contents/Resources/profiles"


def _orca_area(path, index):
    """(w, d) of a profile's printable_area, following `inherits` through the installed profiles."""
    import json
    d = json.loads(path.read_text())
    seen = 0
    while "printable_area" not in d:
        parent = d.get("inherits")
        assert parent in index, f"{path.name}: no printable_area and parent {parent!r} is not installed"
        d = index[parent]
        seen += 1
        assert seen < 12
    pts = [tuple(float(v) for v in p.split("x")) for p in d["printable_area"]]
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return [max(xs) - min(xs), max(ys) - min(ys)]


def test_every_recorded_bed_matches_the_orca_profile_it_names():
    """ALL of them, not a sample. A missing profile file fails the test when Orca is installed; the test is skipped,
    loudly, only when Orca is not installed at all."""
    import json, re
    from pathlib import Path
    root = Path(ORCA)
    if not root.exists():
        pytest.skip("OrcaSlicer is not installed here, so the recorded beds cannot be re-checked")
    index = {}
    for f in root.glob("**/machine/**/*.json"):
        try:
            index[json.loads(f.read_text()).get("name")] = json.loads(f.read_text())
        except ValueError:
            pass
    total = checked = 0
    for b in catalogue.load()["brands"]:
        for m in b["models"]:
            if "bed_mm" not in m:
                continue
            total += 1
            src = re.search(r"profile: (.*\.json) \(printable_area\)", m["bed_source"])
            assert src, (b["id"], m["id"], m["bed_source"])
            f = root / src.group(1)
            # A model no Orca ships yet (the H3C) names Bambu Studio's profile and a committed copy of it.
            copy = re.search(r"copy in (tests/fixtures/\S+\.json)", m["bed_source"])
            if m["bed_source"].startswith("Bambu Studio") and copy:
                f = Path(__file__).parent.parent / copy.group(1)
                assert f.exists(), f"{b['id']}/{m['id']}: {f} is named as the source and is not there"
                assert _orca_area(f, index) == m["bed_mm"], (b["id"], m["id"])
                checked += 1
                continue
            assert f.exists(), f"{b['id']}/{m['id']}: {f} is named as the source and is not there"
            assert _orca_area(f, index) == m["bed_mm"], (b["id"], m["id"])
            checked += 1
    assert total > 0 and checked == total, (checked, total)


def test_a_bed_with_no_source_is_refused_by_the_validator():
    cat = {"brands": [{"id": "x", "name": "X", "models": [
        {"id": "m", "name": "M", "family": "moonraker", "shape": "corexy_enclosed", "tier_hint": "watch",
         "validated": False, "fields": ["host"], "bed_mm": [220, 220],
         "pairing_steps": [{"text": "t", "image_key": "k"}]}]}]}
    assert any("bed_source" in e for e in catalogue.validate(cat))


def test_validator_rejects_a_nonsense_bed():
    for bad in ([0, 0], [100], "256", [True, 200], [5000, 5000]):
        cat = {"brands": [{"id": "x", "name": "X", "models": [
            {"id": "m", "name": "M", "family": "moonraker", "shape": "corexy_enclosed", "tier_hint": "watch",
             "validated": False, "fields": ["host"], "bed_mm": bad, "bed_source": "x",
             "pairing_steps": [{"text": "t", "image_key": "k"}]}]}]}
        assert any("bed_mm" in e for e in catalogue.validate(cat)), bad


async def test_route_prefers_the_printer_then_the_catalogue_then_admits_it_does_not_know(hub):  # noqa: F811
    async def get():
        r = await hub.get("/v1/printers/sv08-max/bed", headers=hub.h)
        assert r.status == 200
        return await r.json()

    entry = hub.ctx.manager.entries["sv08-max"]
    # nothing live, nothing in the catalogue
    assert (await get()) == {"known": False, "width": None, "depth": None, "source": "unknown",
                             "reason": "This printer's bed size isn't recorded yet, so the plate can't be drawn to scale."}
    entry.update(family="moonraker", brand="sovol", model="sv08-max")
    assert (await get()) == {"known": True, "width": 500.0, "depth": 500.0, "source": "catalogue"}

    async def live():
        return (351.5, 349.0)
    hub.drv.bed_size = live
    assert (await get()) == {"known": True, "width": 351.5, "depth": 349.0, "source": "printer"}


async def test_unknown_printer_is_a_404(hub):  # noqa: F811
    r = await hub.get("/v1/printers/nope/bed", headers=hub.h)
    assert r.status == 404
    assert (await hub.get("/v1/printers/sv08-max/bed")).status == 401
