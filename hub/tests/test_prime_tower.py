"""The prime tower without a slicer: the command, the preset files, which colours count, and where the tower stands.
The same things in real slices: ``test_prime_tower_real.py``."""
import json
import zipfile
from pathlib import Path

import pytest

from adapt_helpers import four_colour_cfg, make_3mf
from printerpilot_hub.adapt import layout, packing
from printerpilot_hub.adapt import tower as T
from printerpilot_hub.slicer import bambu_cli, prime_tower, project_repair, runner
from printerpilot_hub.slicer.profiles import ProfileStore
from slicer_helpers import make_fake_orca, make_profiles, pillar_gcode
from test_prime_tower_real import blocks

BED = packing.UsableBed([(0, 0), (200, 0), (200, 200), (0, 200)], [], "the Test")
ON = {"enable_prime_tower": "1", "filament_colour": ["#f00", "#00f"], "prime_tower_width": "35", "prime_tower_brim_width": "3",
      "wipe_tower_x": ["15"], "wipe_tower_y": ["150"]}
APART = [(80, 80, 20, 20, 5, 1), (110, 80, 20, 20, 5, 2)]


def plan(path, cfg=None, loaded=2, bed=BED, arrange=False, **kw):
    return prime_tower.plan(path, {**ON, **(cfg or {})}, loaded, bed, arrange=arrange, **kw)


def square(p) -> tuple:
    margin = T.footprint(ON, 2, 5.0)[2]
    return (p.at[0] - margin, p.at[1] - margin, p.at[0] - margin + p.size[0], p.at[1] - margin + p.size[1])


# ------------------------------------------------------------------------------------ which colours count
@pytest.mark.parametrize("boxes, expected", [([(80, 80, 20, 20, 5, 3)], False), ([*APART], True),
                                             ([(80, 80, 20, 20, 5, 4), (110, 80, 20, 20, 5, 4)], False)])
def test_only_colours_the_print_uses_count(tmp_path, boxes, expected):
    assert plan(blocks(tmp_path / "m.3mf", ON, boxes), loaded=4).expected is expected


@pytest.mark.parametrize("paint, used", [("4", {1}), ("8", {1, 2}), ("0C", {1, 3}), ("1C", {1, 4}), ("843", {1, 2})])
def test_painted_colours_are_read_from_the_paint(tmp_path, paint, used):
    src = make_3mf(tmp_path / "p.3mf", four_colour_cfg(), extruder=1, paint=paint)
    assert T.used_filaments(src) == used


def test_unreadable_paint_is_not_called_one_colour(tmp_path):
    assert T.used_filaments(make_3mf(tmp_path / "p.3mf", four_colour_cfg(), extruder=1, paint="C")) is None


def test_a_support_filament_counts_only_when_there_is_support(tmp_path):
    src = blocks(tmp_path / "s.3mf", ON, [(80, 80, 20, 20, 5, 1)])
    assert not plan(src, {"support_filament": "2", "enable_support": "0"}).expected
    assert plan(src, {"support_filament": "2", "enable_support": "1"}).expected
    own = tmp_path / "own.3mf"                   # the same, written on the object itself
    with zipfile.ZipFile(src) as z, zipfile.ZipFile(own, "w") as out:
        for n in z.namelist():
            out.writestr(n, z.read(n).replace(b'<part ', b'<metadata key="support_filament" value="2"/><part ')
                         if n.endswith("model_settings.config") else z.read(n))
    assert not plan(own, {"enable_support": "0"}).expected and plan(own, {"enable_support": "1"}).expected


def test_a_mixed_colour_is_the_filaments_it_is_mixed_from(tmp_path):
    src = blocks(tmp_path / "m.3mf", ON, [(80, 80, 20, 20, 5, 3)])
    mix = {"filament_is_mixed": ["0", "0", "1"], "filament_mixed_components": ["", "", "1,2"]}
    assert plan(src, mix, loaded=3).expected


def test_off_means_off_and_asking_for_one_on_one_colour_is_answered(tmp_path):
    src = blocks(tmp_path / "m.3mf", ON, APART)
    assert plan(src, {"enable_prime_tower": "0"}) == prime_tower.Plan()
    one = blocks(tmp_path / "o.3mf", ON, [APART[0]])
    assert plan(one).notes == []
    assert "one filament" in plan(one, asked={"enable_prime_tower"}).notes[0]


def test_one_object_at_a_time_says_there_is_no_tower(tmp_path):
    got = plan(blocks(tmp_path / "m.3mf", ON, APART), {"print_sequence": "by object"})
    assert not got.expected and "one object at a time" in got.notes[0]


# ------------------------------------------------------------------------------------ where it stands
def test_the_files_spot_is_kept_when_it_is_clear(tmp_path):
    assert plan(blocks(tmp_path / "m.3mf", ON, APART)).at == (15, 150)


@pytest.mark.parametrize("arrange", [False, True])
def test_a_spot_off_the_bed_or_on_a_no_go_area_is_moved(tmp_path, arrange):
    src = blocks(tmp_path / "m.3mf", ON, APART)
    no_go = packing.UsableBed(BED.poly, [packing.KeepOut(packing.rect_poly((0, 140, 60, 200)), "the wiper")], "the Test")
    off_bed, off_no_go = plan(src, {"wipe_tower_y": ["220"]}, arrange=arrange), plan(src, bed=no_go, arrange=arrange)
    for got in (off_bed, off_no_go):
        assert got.refusal is None and min(square(got)) >= 0 and max(square(got)) <= 200
    assert not packing.overlap(packing.rect_poly(square(off_no_go)), no_go.keep_out[0].poly)


def test_a_part_on_the_spot_moves_the_tower_and_the_customers_own_spot_is_answered(tmp_path):
    src = blocks(tmp_path / "m.3mf", ON, [(10, 145, 40, 40, 5, 1), (110, 80, 20, 20, 5, 2)])
    got = plan(src, asked={"wipe_tower_x"})
    assert not packing.overlap(packing.rect_poly(square(got)), packing.rect_poly((7, 142, 53, 188)))
    assert "moved" in got.notes[0] and plan(src).notes == []


def test_a_tower_can_stand_inside_a_frame(tmp_path):
    """Four bars saved as one object: its outline is the whole bed, its middle is empty."""
    bars = [(4, 4, 192, 10, 5, 1), (4, 186, 192, 10, 5, 1), (4, 16, 10, 168, 5, 2), (186, 16, 10, 168, 5, 2)]
    src = as_one_object(blocks(tmp_path / "bars.3mf", ON, bars), tmp_path / "frame.3mf")
    assert len(layout.object_footprints(src)[0]) == 1
    got = plan(src)
    assert got.refusal is None and min(square(got)) >= 17 - 1 and max(square(got)) <= 183 + 1, got


def as_one_object(src: Path, dst: Path) -> Path:
    import re
    with zipfile.ZipFile(src) as z, zipfile.ZipFile(dst, "w") as out:
        for n in z.namelist():
            data = z.read(n)
            if n == "3D/3dmodel.model":
                xml = data.decode()
                parts = re.findall(r'<item objectid="(\d+)" transform="([^"]*)"', xml)
                group = ('<object id="99" type="model"><components>'
                         + "".join(f'<component objectid="{i}" transform="{t}"/>' for i, t in parts) + "</components></object>")
                xml = xml.replace("</resources>", group + "</resources>")
                data = re.sub(r"<build>.*</build>", '<build><item objectid="99"/></build>', xml).encode()
            out.writestr(n, data)
    return dst


@pytest.mark.parametrize("arrange", [False, True])
def test_no_room_is_refused_in_words(tmp_path, arrange):
    got = plan(blocks(tmp_path / "m.3mf", ON, [(5, 5, 190, 190, 5, 1), (5, 5, 5, 5, 6, 2)]), arrange=arrange)
    assert got.expected and "no room on the Test's bed" in got.refusal and "switch Prime tower off" in got.refusal


def test_a_file_that_does_not_say_its_colours_is_never_refused(tmp_path):
    src = blocks(tmp_path / "m.3mf", ON, [(5, 5, 190, 190, 5, 1)])
    bare = tmp_path / "bare.3mf"
    with zipfile.ZipFile(src) as z, zipfile.ZipFile(bare, "w") as out:
        for n in z.namelist():
            if "model_settings" not in n:
                out.writestr(n, z.read(n))
    assert plan(bare).refusal is None


def test_parts_off_the_bed_are_put_on_it_before_the_slicer_arranges(tmp_path):
    src = blocks(tmp_path / "m.3mf", ON, [(80, 80, 20, 20, 5, 1), (300, 300, 20, 30, 5, 2)])
    before = src.read_bytes()
    out = prime_tower.on_the_plate(src, tmp_path / "on.3mf", BED)
    hulls, _ = layout.object_footprints(out)
    for h, size in zip(hulls, ((20, 20), (20, 30))):
        x0, y0, x1, y1 = packing.bbox(h)
        assert (x1 - x0, y1 - y0) == size and ((x0 + x1) / 2, (y0 + y1) / 2) == (100, 100)
    assert src.read_bytes() == before
    assert prime_tower.on_the_plate(blocks(tmp_path / "ok.3mf", ON, APART), tmp_path / "no.3mf", BED) is None


# ------------------------------------------------------------------------------------ how big
def test_a_tower_grows_with_height_and_with_colours():
    for cfg in (ON, {**ON, "printer_model": "Bambu Lab A1", "filament_prime_volume": ["30"] * 4}):
        low, tall, many = (T.footprint(cfg, n, h)[0] for n, h in ((2, 5), (2, 250), (4, 5)))
        assert low < tall and low < many


@pytest.mark.parametrize("model, filaments, height, extra, real", [
    ("Snapmaker U1", 2, 3, dict(prime_volume="45", prime_tower_brim_width="5", wipe_tower_extra_rib_length="8",
                                initial_layer_print_height="0.25"), 35.5),
    ("Bambu Lab A1", 2, 3, dict(filament_prime_volume=["30", "30"], filament_adhesiveness_category=["100", "100"]), 25.8),
    ("Bambu Lab H3C", 2, 3, dict(filament_prime_volume=["30", "30"], filament_adhesiveness_category=["100", "100"],
                                 prime_tower_width="60"), 28.1)])
def test_the_size_matches_towers_that_were_printed(model, filaments, height, extra, real):
    """``real`` is the longer side of the tower measured in a real slice, first-layer brim included."""
    w, _d, margin = T.footprint({**ON, "printer_model": model, "initial_layer_print_height": "0.2", **extra}, filaments, height)
    assert real <= w + 2 * margin <= real + 4


# ------------------------------------------------------------------------------------ the preset files and the command
def _files(tmp_path, names):
    out = []
    for i, n in enumerate(names):
        f = tmp_path / f"filament-{i}.json"
        f.write_text(json.dumps({"name": n, "filament_id": "GFA00", "inherits": "x"}))
        out.append(f)
    return out


def test_one_shared_name_becomes_several_and_the_real_one_is_put_back(tmp_path):
    fs = _files(tmp_path, ['PLA "Silk" @U1'] * 3)
    assert prime_tower.own_names(fs) == ["--filament-settings-id", ";".join(['"PLA \\"Silk\\" @U1"'] * 3)]
    docs = [json.loads(f.read_text()) for f in fs]
    assert len({d["name"] for d in docs}) == 3 and all(d["filament_id"] == "GFA00" and d["inherits"] == "x" for d in docs)


@pytest.mark.parametrize("names", [["PLA"], ["PLA", "PETG"]])
def test_names_that_already_differ_or_one_filament_are_left_alone(tmp_path, names):
    fs = _files(tmp_path, names)
    assert prime_tower.own_names(fs) == [] and [json.loads(f.read_text())["name"] for f in fs] == names


class Env:
    def __init__(self, tmp_path, monkeypatch):
        self.tmp, self.record = tmp_path, tmp_path / "argv.jsonl"
        monkeypatch.setenv("FAKE_ORCA_GCODE", str(pillar_gcode(tmp_path / "plate.gcode", wide=True)))
        monkeypatch.setenv("FAKE_ORCA_RECORD", str(self.record))
        monkeypatch.delenv("FAKE_ORCA_MODE", raising=False)
        self.fake = str(make_fake_orca(tmp_path / "fake-orca"))
        self.store = ProfileStore(make_profiles(tmp_path / "profiles"), rename_map={"enable_wipe_tower": "enable_prime_tower"})
        self.store.scopes = {**dict(self.store.scopes), "wipe_tower_x": "process", "wipe_tower_y": "process"}

    async def slice(self, src, arrange=False, **overrides):
        machine = dict(self.store.resolve("Acme", "machine", "Acme A1 (0.4 nozzle)").settings,
                       name="Acme A1 (0.4 nozzle)", printable_area=["0x0", "200x0", "200x200", "0x200"])
        r = await runner.slice(src, machine, self.store.resolve("Acme", "process", "0.20 Standard @A1"),
                               [self.store.resolve("Acme", "filament", "Acme PLA")] * 2, overrides, {"arrange": arrange},
                               store=self.store, orca_path=self.fake, timeout_s=20)
        argv = json.loads(self.record.read_text().splitlines()[-1]) if self.record.exists() else None
        return r, argv


@pytest.fixture
def env(tmp_path, monkeypatch):
    return Env(tmp_path, monkeypatch)


def _loaded(argv, flag):
    return [json.loads(Path(p).read_text()) for p in argv[argv.index(flag) + 1].split(";")]


async def test_a_two_colour_slice_is_sent_with_names_that_differ_and_a_place_for_the_tower(env):
    src = blocks(env.tmp / "m.3mf", None, APART)
    r, argv = await env.slice(src)
    assert r.ok, r.error
    assert [d["name"] for d in _loaded(argv, "--load-filaments")] == ["Acme PLA #1", "Acme PLA #2"]
    assert argv[argv.index("--filament-settings-id") + 1] == '"Acme PLA";"Acme PLA"'
    assert argv.index("--filament-settings-id") < len(argv) - 1 and "--filament-colour" not in argv
    process = next(d for d in _loaded(argv, "--load-settings") if d.get("type") == "process")
    x, y = float(process["wipe_tower_x"][0]), float(process["wipe_tower_y"][0])
    assert 0 < x < 200 and 0 < y < 200, "220 mm, the slicer's own default, is off this 200 mm bed"


async def test_an_arranged_plate_starts_with_every_part_on_it(env):
    src = blocks(env.tmp / "m.3mf", None, [APART[0], (300, 300, 20, 20, 5, 2)])
    r, argv = await env.slice(src, arrange=True)
    assert r.ok and argv[-1] != str(src)
    assert all(0 <= v <= 200 for h in layout.object_footprints(Path(argv[-1]))[0] for q in h for v in q)


@pytest.mark.parametrize("boxes, overrides", [([APART[0]], {}), (APART, {"enable_prime_tower": "0"})])
async def test_one_colour_or_off_is_sent_exactly_as_before(env, boxes, overrides):
    r, argv = await env.slice(blocks(env.tmp / "m.3mf", None, boxes), **overrides)
    assert r.ok and "--filament-settings-id" not in argv
    assert [d["name"] for d in _loaded(argv, "--load-filaments")] == ["Acme PLA"] * 2


async def test_no_room_stops_before_the_slicer_starts(env):
    r, argv = await env.slice(blocks(env.tmp / "m.3mf", None, [(5, 5, 190, 190, 5, 1), (5, 5, 5, 5, 6, 2)]))
    assert r.error.kind == prime_tower.NO_ROOM and argv is None


def test_a_file_that_changes_filament_without_a_tower_is_noticed(tmp_path):
    g = tmp_path / "g.gcode"
    for text, missing in ((";TYPE:Outer wall\nT0\nT1 ; x\n", True), ("T0\n;TYPE:Prime tower\nT1\n", False),
                          ("T0\n; FEATURE: Prime tower\nT1\n", False), ("T0\nG1 X1\n", False)):
        g.write_text(text)
        assert prime_tower.missing_from(g) is missing


def test_the_slicers_own_refusal_of_a_tower_is_explained():
    said = "The prime tower requires that all objects have the same layer heights"
    kind, msg, rec = runner.classify_failure(200, "", "", f"x\n{said}\ny")
    assert kind == "prime_tower_refused" and "switch Prime tower off" in msg and rec == said
    assert prime_tower.refused_by_slicer("Prime tower is too close to others, and collisions may be caused.") is None


# ------------------------------------------------------------------------------------ Bambu Studio's crash
def test_missing_preset_names_are_filled_in_on_a_copy(tmp_path):
    src = blocks(tmp_path / "m.3mf", {"filament_colour": ["#f00", "#00f"], "print_settings_id": "Mine"}, APART)
    before = src.read_bytes()
    m, p = tmp_path / "m.json", tmp_path / "p.json"
    m.write_text(json.dumps({"name": "The H3C", "nozzle_diameter": ["0.6"], "printable_height": "325"}))
    p.write_text(json.dumps({"name": "0.2"}))
    out = project_repair.complete_ids(src, tmp_path / "out.3mf", m, p, _files(tmp_path, ["PLA"]))
    with zipfile.ZipFile(out) as z:
        cfg = json.loads(z.read("Metadata/project_settings.config"))
    assert cfg == {"filament_colour": ["#f00", "#00f"], "print_settings_id": "Mine", "printer_settings_id": "The H3C",
                   "filament_settings_id": ["PLA", "PLA"], "nozzle_diameter": ["0.6"], "printable_height": "325"}
    assert src.read_bytes() == before
    assert project_repair.complete_ids(out, tmp_path / "again.3mf", m, p, _files(tmp_path, ["PLA"])) is None
    assert project_repair.complete_ids(blocks(tmp_path / "plain.3mf", None, APART), tmp_path / "x.3mf", m, p, []) is None


async def test_bambu_studio_gets_the_same_treatment(tmp_path, monkeypatch):
    seen = {}

    async def spawn(*cmd, **_kw):
        seen["cmd"] = list(cmd)
        raise OSError("stop here")
    monkeypatch.setattr(bambu_cli.hostos, "spawn", spawn)
    install = bambu_cli.Install(tmp_path, tmp_path / "BambuStudio", tmp_path, "02.09.01.70")
    machine = {"name": "H", "printer_model": "Bambu Lab H3C", "printable_area": ["0x0", "200x0", "200x200", "0x200"]}
    fil = {"name": "Bambu PLA", "filament_id": ["GFA00"]}
    src = blocks(tmp_path / "m.3mf", {"filament_colour": ["#f00", "#00f"]}, APART)
    await bambu_cli.slice(src, machine, {"name": "P", "enable_prime_tower": "1"}, [fil, dict(fil)], {}, {"arrange": False},
                          engine={}, store=object(), install=install, workdir=tmp_path / "w")
    cmd = seen["cmd"]
    assert [d["name"] for d in _loaded(cmd, "--load-filaments")] == ["Bambu PLA (PrinterPilot) #1", "Bambu PLA (PrinterPilot) #2"]
    assert cmd[cmd.index("--filament-settings-id") + 1] == '"Bambu PLA (PrinterPilot)";"Bambu PLA (PrinterPilot)"'
    assert cmd[-1] != str(src), "the project names no presets, so a completed copy is what is sliced"
    assert "wipe_tower_x" in _loaded(cmd, "--load-settings")[1]


# ---------------------------------------------------------------------------------- every filament key, and the bed's edge
@pytest.mark.parametrize("settings, used", [
    ({"top_surface_filament_id": "3"}, {1, 3}),                                     # OrcaSlicer 2.5's own names
    ({"wipe_tower_filament": "2"}, {1}),
    ({"support_filament": "2", "enable_support": "1"}, {1, 2}),
    ({"support_filament": "2", "enable_support": "0"}, {1}),
    ({"support_filament": "2", "enable_support": None}, {1, 2}),                    # not said: assume it can
    ({"wall_filament": "second"}, None),
])
def test_every_setting_that_picks_a_filament_counts(tmp_path, settings, used):
    base = {k: v for k, v in four_colour_cfg().items() if k != "enable_support" and "filament" not in k}
    src = make_3mf(tmp_path / "p.3mf", {**base, **settings}, extruder=1)
    assert T.used_filaments(src) == used


def test_a_tower_bambu_studio_would_push_inwards_is_planned_where_it_will_really_stand(tmp_path):
    """Laying the plate out itself, Bambu Studio moves a tower nearer the edge than 15 mm; with a fixed layout it does not."""
    machine = {"printable_area": ["0x0", "330x0", "330x320", "0x320"]}
    src = make_3mf(tmp_path / "p.3mf", four_colour_cfg(), extruder=1, paint="8",
                   item_transform="1 0 0 0 1 0 0 0 1 200 200 0")
    cfg = {**four_colour_cfg(), "enable_prime_tower": "1", "wipe_tower_x": ["6"], "wipe_tower_y": ["6"]}
    h3c = packing.usable_bed({**machine, "printer_model": "Bambu Lab H3C"})
    moved = prime_tower.plan(src, cfg, 4, h3c, arrange=True)
    assert min(moved.at) >= 15 and prime_tower.plan(src, cfg, 4, h3c, arrange=False).at == (6.0, 6.0)
    u1 = packing.usable_bed({**machine, "printer_model": "Snapmaker U1"})
    assert prime_tower.plan(src, cfg, 4, u1, arrange=True).at == (6.0, 6.0)
