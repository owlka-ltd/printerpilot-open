"""Preview's numbers: grams per colour and the bed the sliced file heats to, on the adapt result's `numbers`. Read from
the slice the hub just made; never a share of the total worked out here. No OrcaSlicer, no printer."""
from adapt_helpers import four_colour_cfg, make_3mf
from printerpilot_hub.slicer import compare
from test_adapt_server import hub, post, settle   # noqa: F401  (the fixture is the point)


def test_grams_per_filament_are_orcas_own_and_missing_is_none(tmp_path):
    g = tmp_path / "a.gcode"
    g.write_text("M140 S60\nM190 S60\nG1 X1\nM140 S55\n; filament used [mm] = 100, 20\n; filament used [g] = 96.1, 22.42\n")
    assert compare.grams_per_filament(g) == [96.1, 22.42]
    assert compare.lowest_bed_c(g) == 55
    one = tmp_path / "b.gcode"
    one.write_text("M140 S0\n; total filament used [g] = 3.0\n")
    assert compare.grams_per_filament(one) is None, "a total alone is not split into colours"
    assert compare.lowest_bed_c(one) is None, "a bed set to 0 only is not a bed temperature"
    assert compare.grams_per_filament(tmp_path / "missing.gcode") is None
    assert compare.grams_per_filament(None) is None


# MUTATION: drop the two keys from `numbers` in adapt/engine.py -> red.
async def test_a_sliced_adapt_result_carries_grams_per_colour_and_its_bed(hub):
    f = make_3mf(hub.tmp / "n.3mf", four_colour_cfg())
    j = await (await post(hub, "/v1/adapt/apply", {"path": str(f), "printer": "u1"})).json()
    n = (await settle(hub, j["job_id"]))["result"]["numbers"]
    assert "grams_per_filament" in n and "bed_c" in n
    gcode = (await settle(hub, j["job_id"]))["result"]["gcode_path"]
    assert n["grams_per_filament"] == compare.grams_per_filament(gcode)
    assert n["bed_c"] == compare.lowest_bed_c(gcode)
