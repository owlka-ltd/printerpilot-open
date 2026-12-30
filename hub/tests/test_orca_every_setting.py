"""A SETTING THE CUSTOMER CHANGED REACHES THE SLICED G-CODE, proved against the real OrcaSlicer.

These tests are the end of that sentence -- not "the screen accepted it" but "Orca sliced with it".

They drive the HUB'S OWN RUNNER, the same code path an override from the phone takes, and they use settings
that were NOT editable before this change:

  ``printable_area``  a ``coPoints``, withheld as "type coPoints is not rendered generically". The proof is a
                      TOOLPATH change: Orca centres the object on the bed, so a smaller bed moves every
                      printing move. A header echo would prove only that Orca copied our value back.
  ``brim_ears``       a plain bool that upstream files in none of the ``s_Preset_*_options`` lists, so the
                      runner had nowhere to write it and refused the whole slice. Reachable now through the
                      measured scope in ``schema._MEASURED_SCOPES``.

Both also assert the hub's own ``override_effects``, which is read back from Orca's ``--export-settings``:
that is Orca stating what it resolved, not us restating what we sent.
"""
from __future__ import annotations

import os
import re
import struct
from pathlib import Path

import pytest

from printerpilot_hub.slicer import runner
from printerpilot_hub.slicer.profiles import ProfileStore, default_root, has_vendor
from printerpilot_hub.slicer.schema import load_schema
from printerpilot_hub.slicer.service import bundled_schema_path

ORCA = runner.orca_binary()
pytestmark = pytest.mark.skipif(
    not (os.path.isfile(ORCA) and os.access(ORCA, os.X_OK) and has_vendor(default_root(), "Snapmaker")),
    reason="needs the real OrcaSlicer app and its bundled profiles (measured on 2.4.2, re-run on 2.5.1)")

U1 = {"machine": "Snapmaker U1 (0.4 nozzle)",
      "process": "0.20 Standard @Snapmaker U1 (0.4 nozzle)",
      "filament": "Snapmaker PLA @U1"}


def cube_stl(path: Path, side: float = 20.0) -> Path:
    v = [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), (0, 0, 1), (1, 0, 1), (1, 1, 1), (0, 1, 1)]
    tris = [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4), (1, 2, 6), (1, 6, 5), (2, 3, 7),
            (2, 7, 6), (3, 0, 4), (3, 4, 7)]
    with path.open("wb") as f:
        f.write(b"\0" * 80 + struct.pack("<I", len(tris)))
        for t in tris:
            f.write(struct.pack("<3f", 0, 0, 0))
            for i in t:
                f.write(struct.pack("<3f", *[c * side for c in v[i]]))
            f.write(b"\0\0")
    return path


def gcode_setting(gcode: Path, key: str) -> str | None:
    """What Orca wrote into the G-code's own configuration block for one setting."""
    m = re.search(rf"^; {re.escape(key)} = (.*)$", gcode.read_text(errors="replace"), re.M)
    return m.group(1) if m else None


def printing_move_x_span(gcode: Path) -> tuple[float, float]:
    """The X span of every move that EXTRUDES, which is where the object physically sits on the bed."""
    xs = []
    for line in gcode.read_text(errors="replace").splitlines():
        if line.startswith("G1 ") and " E" in line:
            m = re.search(r"\bX(-?\d+(?:\.\d+)?)", line)
            if m:
                xs.append(float(m.group(1)))
    assert xs, "no extruding moves in the G-code at all"
    return min(xs), max(xs)


@pytest.fixture(scope="module")
def store():
    """A ProfileStore with scopes wired exactly as ``SlicerService`` wires them on every request: the schema's
    per-key scope is what lets the runner write a setting no preset mentions into the right file."""
    s = ProfileStore()
    schema = load_schema(bundled_schema_path())
    s.scopes = {k: d.scope for k, d in schema.keys.items() if d.scope}
    s.scopes_from = schema.tag
    return s


@pytest.fixture(scope="module")
def cube(tmp_path_factory):
    return cube_stl(tmp_path_factory.mktemp("model") / "cube20.stl")


async def slice_with(store, cube, tmp_path, overrides, tag="job"):
    m = store.resolve("Snapmaker", "machine", U1["machine"])
    p = store.resolve("Snapmaker", "process", U1["process"])
    f = store.resolve("Snapmaker", "filament", U1["filament"])
    return await runner.slice(cube, m, p, [f], overrides, {}, store=store, workdir=tmp_path / tag,
                              datadir=tmp_path / "orca-data", timeout_s=300)


@pytest.mark.asyncio
async def test_a_changed_point_setting_moves_the_actual_toolpath(store, cube, tmp_path):
    """THE BAR: `printable_area` is a `coPoints` and was shown view-only. Change it and the G-code must be
    DIFFERENT G-CODE, not just a different comment at the top.

    REVERT: put `coPoints` back outside `schema._KNOWN_TYPES` and the app marks it `editable: false`, so the
    screen never offers the edit this test performs. Revert the app's point editor and the value can be typed
    but not saved, because the single-point pattern rejects a list of them."""
    before = await slice_with(store, cube, tmp_path, {}, "before")
    assert before.ok, before.error
    base_span = printing_move_x_span(Path(before.gcode_path))

    smaller = ["0x0", "200x0", "200x200", "0x200"]
    after = await slice_with(store, cube, tmp_path, {"printable_area": smaller}, "after")
    assert after.ok, after.error

    # 1. Orca's own statement of what it resolved, read back from --export-settings by the runner.
    effect = after.override_effects["printable_area"]
    assert effect["applied"] is True, effect
    assert effect["resolved"] == smaller, effect
    assert effect["preset"] == "machine", "a bed outline belongs to the printer preset"

    # 2. and the toolpath moved, because Orca centres the object on the bed it was told about.
    moved_span = printing_move_x_span(Path(after.gcode_path))
    base_centre = sum(base_span) / 2
    moved_centre = sum(moved_span) / 2
    assert abs(base_centre - moved_centre) > 10, (
        f"the object did not move: {base_centre} -> {moved_centre}. A settings screen that writes to a dead "
        f"field is worse than no screen.")
    assert moved_span[1] <= 200, "and it is inside the bed it was given"


@pytest.mark.asyncio
async def test_a_setting_no_preset_list_holds_is_written_into_the_right_file_and_honoured(store, cube, tmp_path):
    """THE BAR: `brim_ears` is a real print setting that upstream files in none of its own preset option
    lists. The runner used to refuse the WHOLE SLICE for it ("not a printer, print or filament setting"), so
    it could not be changed at all. With the measured scope it is written into the process preset and Orca
    honours it.

    Note what the baseline proves: Orca writes this setting into the G-code ONLY once it is set, so its
    absence before and presence after is the change itself, not an echo of a value that was always there.

    REVERT: remove `brim_ears` from `schema._MEASURED_SCOPES` and this fails at `after.ok` with
    profile_error "Setting 'brim_ears' is not a printer, print or filament setting that a slice can change"."""
    before = await slice_with(store, cube, tmp_path, {}, "plain")
    assert before.ok, before.error
    assert gcode_setting(Path(before.gcode_path), "brim_ears") is None, "not set, so Orca does not write it"

    after = await slice_with(store, cube, tmp_path, {"brim_ears": "1"}, "ears")
    assert after.ok, after.error
    effect = after.override_effects["brim_ears"]
    assert effect["applied"] is True, effect
    assert effect["resolved"] == "1", effect
    assert effect["preset"] == "process", "upstream lists it nowhere, so the scope came from measurement"
    assert gcode_setting(Path(after.gcode_path), "brim_ears") == "1"


@pytest.mark.asyncio
async def test_the_runner_still_refuses_a_setting_that_really_has_nowhere_to_go(store, cube, tmp_path):
    """The other side of the same rule, so the fix is not a blanket amnesty. `tree_support_with_infill` was
    probed against the real binary and Orca DROPS it wherever it is written, so it has no measured scope and
    the runner must still refuse rather than pretend."""
    res = await slice_with(store, cube, tmp_path, {"tree_support_with_infill": "1"}, "nope")
    assert not res.ok
    assert res.error.kind == "profile_error"
    assert "tree_support_with_infill" in res.error.message
