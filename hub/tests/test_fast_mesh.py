"""The fast model reader (``hub/mesh``, Rust) gives the picture the Python path gives, and the Python path takes over when it
cannot. The program is built from this checkout, so what is tested is what is in it.

Each test names the change that turns it red."""
import json
import os
import shutil
import subprocess
import time
import zipfile
import zlib
from pathlib import Path

import pytest

from printerpilot_hub import fast_mesh, measured, preview3mf as p

from test_preview_heavy import _two_object_3mf
from test_preview_prepared import BLUE, FULL, RED, fresh, mesh_of, open_edges, torus, two_plates, write_3mf  # noqa: F401

CRATE = Path(__file__).resolve().parents[1] / "mesh"
CUBE_V = [(x, y, z) for x in (0, 10) for y in (0, 10) for z in (0, 10)]
CUBE_T = [(0, 1, 3), (0, 3, 2), (4, 6, 7), (4, 7, 5), (0, 4, 5), (0, 5, 1), (2, 3, 7), (2, 7, 6), (0, 2, 6), (0, 6, 4),
          (1, 5, 7), (1, 7, 3)]


@pytest.fixture(scope="module")
def binary() -> str:
    cargo = shutil.which("cargo") or str(Path.home() / ".cargo/bin/cargo")
    if not os.path.exists(cargo):
        pytest.skip("no Rust toolchain here, so the fast reader cannot be built")
    r = subprocess.run([cargo, "build", "--release", "--locked", "-j4", "--message-format=json"], cwd=CRATE,
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-2000:]
    built = [json.loads(line).get("executable") for line in r.stdout.splitlines() if line.startswith("{")]
    return next(b for b in built if b)


def fast(path, target, plate, binary, monkeypatch, container=False):
    with monkeypatch.context() as m:
        m.setenv(fast_mesh.ENV_BIN, binary)
        source = p._Source(path)
        try:
            reply = source.preview(target, plate)
            assert source.engine is not None, "it was read in Python"
            return p._container(reply) if container else reply
        finally:
            source.close()


def same(a, b):
    """The two replies hold the same colours and triangles in the same order, vertices to a millionth."""
    assert {k: v for k, v in a.items() if k not in ("parts", "bounds")} == {k: v for k, v in b.items() if k not in ("parts", "bounds")}
    for side in ("min", "max"):
        assert a["bounds"][side] == pytest.approx(b["bounds"][side], abs=1e-9)
    one, two = mesh_of(a), mesh_of(b)
    assert [c for c, _v, _t in one] == [c for c, _v, _t in two]
    for (_c, v1, t1), (_d, v2, t2) in zip(one, two):
        assert t1 == t2 and len(v1) == len(v2)
        assert all(abs(x - y) < 1e-4 for a1, b1 in zip(v1, v2) for x, y in zip(a1, b1))


def project(path, compress=zipfile.ZIP_DEFLATED, model_edit=lambda s: s):
    """A slicer project: meshes in a file of their own, placed through components with a turn and a scale, a part whose filament
    is its own, a painted part (whole faces, a split face, an unknown filament), a modifier and a support shape that must not be
    drawn, a triangle naming a vertex that is not there, inches, and two items of one object."""
    paints = [None, "4", "8", "0C", "8", "421", "4", "zz", None, "8", "4", "1C"]

    def mesh(tris, paint=None):
        return ("<mesh>\n<vertices>\n" + "".join(f'<vertex x="{x}" y="{y}.25" z="{z}e-1"/>\n' for x, y, z in CUBE_V) + "</vertices>\n<triangles>\n"
                + "".join(f'  <triangle v1="{a}" v2="{b}" v3="{c}"' + (f' paint_supports="4" paint_color="{paint[i]}"' if paint and paint[i] else "")
                          + "/>\n" for i, (a, b, c) in enumerate(tris)) + "</triangles>\n</mesh>")
    ns = ('xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02" '
          'xmlns:p="http://schemas.microsoft.com/3dmanufacturing/production/2015/06"')
    parts = (f'<?xml version="1.0"?><model unit="millimeter" {ns}><resources>'
             f'<object id="1" type="model">{mesh(CUBE_T)}</object><object id="2" type="model">{mesh(CUBE_T, paints)}</object>'
             f'<object id="3" type="model">{mesh(CUBE_T)}</object><object id="4" type="support">{mesh(CUBE_T)}</object>'
             f'<object id="5" type="model">{mesh(CUBE_T + [(0, 1, 8), (-1, 0, 1)])}</object></resources><build/></model>')
    c = '<component p:path="/3D/Objects/parts.model" objectid="{}" transform="{}"/>'
    root = (f'<model unit="inch" {ns}><resources><object id="9" type="model"><components>'
            + c.format(1, "0 1 0 -1 0 0 0 0 1 3 4 5") + c.format(2, "2 0 0 0 2 0 0 0 0.5 20 0 0") + c.format(3, "1 0 0 0 1 0 0 0 1 9 9 9")
            + c.format(4, "1 0 0 0 1 0 0 0 1 9 9 9") + c.format(5, "1 0 0 0 1 0 0 0 1 0 0 30") + '</components></object></resources>'
            '<build><item objectid="9" transform="1 0 0 0 1 0 0 0 1 100 100 0"/><item objectid="9"/></build></model>')
    config = ('<config><object id="9"><metadata key="extruder" value="1"/><part id="1" subtype="normal_part"><metadata key="extruder" '
              'value="3"/></part><part id="3" subtype="modifier_part"/></object></config>')
    with zipfile.ZipFile(path, "w", compress) as z:
        z.writestr("3D/Objects/parts.model", model_edit(parts))
        z.writestr("3D/3dmodel.model", root)
        z.writestr("Metadata/model_settings.config", config)
        z.writestr("Metadata/project_settings.config", json.dumps({"filament_colour": ["#112233", "#445566FF", "#778899"]}))
    return path


@pytest.mark.parametrize("compress", [zipfile.ZIP_DEFLATED, zipfile.ZIP_STORED])
def test_a_project_of_parts_paint_and_turned_components_reads_the_same(tmp_path, monkeypatch, binary, compress):
    """MUTATIONS: ignore ``paint_color`` in read.rs; take ``place``'s matrix the other way round; count a triangle whose vertex
    is not there; number the selectors per piece instead of per file."""
    path = project(tmp_path / "p.3mf", compress)
    slow = p.build_preview(path, p.PREVIEW_TARGET_TRIANGLES)
    assert slow["triangle_count"] == 72 and len(slow["colours"]) == 3, "the file is not what this test thinks"
    same(fast(path, p.PREVIEW_TARGET_TRIANGLES, None, binary, monkeypatch), slow)
    # and as the packed container a full-detail reply is kept in
    blob = fast(path, FULL, None, binary, monkeypatch, container=True)
    assert zlib.decompress(blob, -15) == p.pack_reply(slow)


@pytest.mark.parametrize("plate", [None, 1, 2])
def test_each_plate_reads_the_same(tmp_path, monkeypatch, binary, plate):
    """MUTATION: draw ``self.visits`` whatever ``visits`` says in ``_FastScene.reply``."""
    path = two_plates(tmp_path / "plates.3mf")
    scene = p.read_scene(path)
    same(fast(path, p.PREVIEW_TARGET_TRIANGLES, plate, binary, monkeypatch), p._preview_of_scene(scene, p.PREVIEW_TARGET_TRIANGLES, plate))


def test_a_plate_that_is_not_there_is_refused_in_the_same_words(tmp_path, monkeypatch, binary):
    path = two_plates(tmp_path / "plates.3mf")
    with pytest.raises(p.PreviewError, match="no plate 7"):
        fast(path, FULL, 7, binary, monkeypatch)


def test_a_simplified_painted_model_is_as_clean_and_its_colours_as_right(tmp_path, monkeypatch, binary):
    """MUTATION: ``finish`` gives every triangle the first one's colour; or drop the flip check in collapse.rs."""
    verts, tris = torus(inner=4.0)
    paint = [0 if sum(verts[i][2] for i in t) > 0 else 1 for t in tris]
    path = write_3mf(tmp_path / "paint.3mf", [(verts, tris, paint), (CUBE_V, CUBE_T, None)],
                     items='<item objectid="2"/><item objectid="2" transform="1 0 0 0 1 0 0 0 1 100 0 0"/><item objectid="3"/>')
    f, s = fast(path, 16_000, None, binary, monkeypatch), p.build_preview(path, 16_000)
    assert f["bounds"]["min"] == pytest.approx(s["bounds"]["min"]) and f["bounds"]["max"] == pytest.approx(s["bounds"]["max"])
    assert f["decimated_from"] == s["decimated_from"] == 2 * len(tris) + 12
    assert abs(f["triangle_count"] - s["triangle_count"]) <= 0.02 * s["triangle_count"]
    assert open_edges(f) == 0 and f["colours"] == s["colours"] == sorted([RED, BLUE])
    wrong = 0
    for colour, v, t in mesh_of(f):
        for tri in t:
            if max(v[i][0] for i in tri) < 45 and max(v[i][0] for i in tri) - min(v[i][0] for i in tri) < 9.9:
                z = sum(v[i][2] for i in tri) / 3
                wrong += (colour == RED) != (z > 0) and abs(z) > 0.5
    assert wrong / f["triangle_count"] < 0.01, wrong


def test_a_big_mesh_cut_into_slabs_still_joins(tmp_path, monkeypatch, binary):
    """MUTATION: ``hold_border`` false for the slabs, or skip ``weld`` -> open edges along every cut."""
    ask = fast_mesh.Engine.ask
    monkeypatch.setattr(fast_mesh.Engine, "ask", lambda self, op, **w: ask(self, op, **w, **({"slab": 7_000} if op == "draw" else {})))
    verts, tris = torus()
    r = fast(write_3mf(tmp_path / "ring.3mf", [(verts, tris, None)]), 8_000, None, binary, monkeypatch)
    assert 7_000 < r["triangle_count"] <= 8_100 and open_edges(r) == 0


def test_a_mesh_that_will_not_collapse_is_clustered(tmp_path, monkeypatch, capfd, binary):
    """Every triangle on its own, so every edge is a border: real files of loose pieces do this, and they are among the
    heaviest. MUTATION: return the uncollapsed mesh, or ``unusual``, from ``cut`` instead of clustering."""
    verts, tris = torus()
    loose = [verts[i] for t in tris for i in t]
    soup = [(i, i + 1, i + 2) for i in range(0, len(loose), 3)]
    path = write_3mf(tmp_path / "loose.3mf", [(loose, soup, [int(loose[t[0]][2] > 0) for t in soup])])
    f, s = fast(path, 8_000, None, binary, monkeypatch), p.build_preview(path, 8_000)
    assert abs(f["triangle_count"] - s["triangle_count"]) < 0.1 * s["triangle_count"] and f["colours"] == s["colours"]
    assert "clustering instead" in capfd.readouterr().err


def test_the_same_file_always_gives_the_same_bytes(tmp_path, monkeypatch, binary):
    """The phone keeps chunks by the fingerprint of the whole. MUTATION: size the slabs or the deflate blocks by core count."""
    verts, tris = torus()
    path = write_3mf(tmp_path / "ring.3mf", [(verts, tris, [i % 2 for i in range(len(tris))])])
    monkeypatch.setattr(p, "PREVIEW_TARGET_TRIANGLES", 5_000)
    got = []
    for threads in ("1", "7"):
        monkeypatch.setenv("RAYON_NUM_THREADS", threads)
        got.append(fast(path, 20_000, None, binary, monkeypatch, container=True))
    assert got[0] == got[1]
    assert open_edges(p.unpack_reply(zlib.decompress(got[0], -15))) == 0


def test_too_many_triangles_is_refused_in_the_same_words(tmp_path, monkeypatch, binary):
    monkeypatch.setattr(p, "MAX_SCENE_TRIANGLES", 1_000)
    path = write_3mf(tmp_path / "ring.3mf", [(*torus(60, 30), None)])
    with pytest.raises(p.PreviewError) as slow:
        p.build_preview(path)
    with pytest.raises(p.PreviewError) as quick:
        fast(path, FULL, None, binary, monkeypatch)
    assert (quick.value.reason, quick.value.fix) == (slow.value.reason, slow.value.fix)


BROKEN = {
    "a mesh that never ends": lambda s: s[:s.index("</triangles>")],
    "a tag that closes nothing": lambda s: s.replace("</resources>", "</oops>"),
    "a vertex with no position": lambda s: s.replace('x="0"', 'x="left"', 1),
}
UNUSUAL = {  # valid, but not the lines a slicer writes
    "single quotes": lambda s: s.replace('<vertex x="0" ', "<vertex x='0' ", 1),
    "a comment among the triangles": lambda s: s.replace("<triangles>\n", "<triangles>\n<!-- note -->", 1),
    "a closing tag of its own": lambda s: s.replace('<triangle v1="0" v2="1" v3="3"/>', '<triangle v1="0" v2="1" v3="3"></triangle>', 1),
    "a prefixed mesh": lambda s: s.replace("<model ", '<model xmlns:m="http://schemas.microsoft.com/3dmanufacturing/core/2015/02" ')
    .replace("<vertices>", "<m:vertices>").replace("</vertices>", "</m:vertices>"),
}


@pytest.mark.parametrize("what", [*BROKEN, *UNUSUAL])
def test_what_it_cannot_read_is_read_in_python_and_the_log_says_so(tmp_path, monkeypatch, caplog, binary, what):
    """A damaged file is refused in the Python path's words; an unusual one is drawn. MUTATION: let read.rs skip what it does not
    know, or drop the ``except`` in ``_Source.preview``."""
    path = project(tmp_path / "odd.3mf", model_edit={**BROKEN, **UNUSUAL}[what])
    monkeypatch.setenv(fast_mesh.ENV_BIN, binary)
    if what in BROKEN:
        with pytest.raises(p.PreviewError) as slow:
            p.build_preview(path)
        with pytest.raises(p.PreviewError) as quick:
            p._Source(path).preview(150_000, None)
        assert (quick.value.reason, quick.value.fix) == (slow.value.reason, slow.value.fix)
    else:
        same(p._Source(path).preview(150_000, None), p.build_preview(path, 150_000))
    assert "doing it in Python" in caplog.text


def test_a_damaged_zip_is_not_drawn(tmp_path, monkeypatch, binary):
    """MUTATION: drop the checksum in read.rs -> one changed digit is drawn as if it were the model."""
    path = project(tmp_path / "bad.3mf", zipfile.ZIP_STORED)
    raw = path.read_bytes()
    path.write_bytes(raw.replace(b'<vertex x="10"', b'<vertex x="90"', 1))
    monkeypatch.setenv(fast_mesh.ENV_BIN, binary)
    with pytest.raises(p.PreviewError, match="not readable"):
        p._Source(path).preview(150_000, None)


SPEAKS = f'#!/bin/sh\necho \'{{"protocol":{fast_mesh.PROTOCOL}}}\'\n'


@pytest.mark.skipif(os.name == "nt", reason="the stand-in programs are shell scripts")
@pytest.mark.parametrize("program", [None, "#!/bin/sh\nexit 1\n", '#!/bin/sh\necho \'{"protocol":0}\'\ncat >/dev/null\n', SPEAKS + "read x\nkill -9 $$\n",
                                     SPEAKS + "read x\necho hello\n", SPEAKS + 'read x\necho \'{"payload": 99}\'\n'],
                         ids=["missing", "ends at once", "another version", "killed", "talks nonsense", "stops half way"])
def test_without_a_working_program_the_preview_is_made_in_python_and_said(tmp_path, monkeypatch, caplog, program):
    """MUTATION: drop the ``except`` in ``_Source.preview``, or the length check in ``Engine.ask``."""
    exe = tmp_path / "reader"
    if program:
        exe.write_text(program)
        exe.chmod(0o755)
    monkeypatch.setenv(fast_mesh.ENV_BIN, str(exe))
    path = project(tmp_path / "p.3mf")
    same(p._Source(path).preview(150_000, None), p.build_preview(path, 150_000))
    assert "doing it in Python" in caplog.text


@pytest.mark.skipif(os.name == "nt", reason="the stand-in programs are shell scripts")
@pytest.mark.parametrize("program", ["#!/bin/sh\nexec sleep 60\n", SPEAKS + "read x\nexec sleep 60\n",
                                     SPEAKS + 'read x\nprintf \'{"payload": 99}\\nhalf\'\nexec sleep 60\n'],
                         ids=["never speaks", "never answers", "half an answer"])
def test_a_program_that_hangs_is_ended_in_time_for_python_to_do_the_work(tmp_path, monkeypatch, caplog, program):
    """MUTATION: drop ``_in_time`` from ``Engine`` -> this waits the program's whole minute, and a real one for ever."""
    assert fast_mesh.ANSWER_TIMEOUT_S <= measured.CHILD_TIMEOUT_S / 5
    monkeypatch.setattr(fast_mesh, "ANSWER_TIMEOUT_S", 0.5)
    exe = tmp_path / "reader"
    exe.write_text(program)
    exe.chmod(0o755)
    monkeypatch.setenv(fast_mesh.ENV_BIN, str(exe))
    path = project(tmp_path / "p.3mf")
    started = time.monotonic()
    same(p._Source(path).preview(150_000, None), p.build_preview(path, 150_000))
    assert time.monotonic() - started < 30
    assert "no answer in 0.5 s" in caplog.text and "doing it in Python" in caplog.text


@pytest.mark.parametrize("installed", [True, False])
def test_the_preview_process_uses_it_and_the_hub_logs_when_it_could_not(tmp_path, monkeypatch, caplog, binary, installed):
    """From the hub's side: every size prepared from one read, the phone's chunks readable, and the child's warning in the hub's
    own log. MUTATION: drop the ``text.strip()`` lines from ``previews_in_child``."""
    monkeypatch.setenv(fast_mesh.ENV_BIN, binary if installed else str(tmp_path / "nowhere"))
    path = _two_object_3mf(tmp_path / "big.3mf", 212)
    assert measured.previews_in_child(path, list(measured.preview_targets())) is True
    assert ("doing it in Python" in caplog.text) is (not installed)
    assert all(p.has_preview(path, t) for t in measured.preview_targets())
    full = p.build_preview_for(path, FULL)
    assert full["triangle_count"] == 179_776 and p.build_preview_for(path, 30_000)["decimated_from"] == 179_776
    assert p.build_preview_chunk(path, FULL, 0)["bytes"] == len(p._disk_bytes(p.preview_key(path, FULL)))
